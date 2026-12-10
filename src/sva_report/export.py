from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from typing import Any, Iterable, Sequence

from .errors import ConfigurationError


IDENTIFIER_COLUMNS = {"LINEA", "PERIODO", "CICLO", "TARRIF"}
MAX_DATA_ROWS_PER_SHEET = 1_000_000
REFERENCE_WIDTHS = (5.6640625, 10.6640625, 11.1640625, 9, 7.1640625, 50, 8.83203125, 15.5, 14.83203125, 12)


def _safe_text(value: str) -> str:
    return "'" + value if value.startswith(("=", "+", "-", "@")) else value


def _excel_value(column: str, value: Any) -> Any:
    if value is None:
        return None
    if column in IDENTIFIER_COLUMNS:
        return _safe_text(str(value))
    if isinstance(value, str):
        return _safe_text(value)
    if isinstance(value, datetime):
        return value.replace(tzinfo=None) if value.tzinfo is not None else value
    if isinstance(value, (Decimal, int, float, date)):
        return value
    return _safe_text(str(value))


def create_report_xlsx(
    path: Path,
    columns: Sequence[str],
    rows: Iterable[Sequence[Any]],
    *,
    row_count: int,
    sql_statement: str,
) -> dict[str, Any]:
    try:
        from openpyxl import Workbook, load_workbook
        from openpyxl.cell import WriteOnlyCell
        from openpyxl.styles import Font
        from openpyxl.utils import get_column_letter
    except ImportError as exc:
        raise ConfigurationError("DEPENDENCIA_PENDIENTE: instale openpyxl") from exc

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    workbook = Workbook(write_only=True)
    font = Font(name="Calibri", size=9)
    header_font = Font(name="Calibri", size=9, bold=True)
    result_sheets: list[tuple[Any, int]] = []
    current_sheet = None
    rows_in_sheet = 0
    page = 0
    sequence = 0
    exported_columns = ["0", *columns]

    def new_result_sheet():
        nonlocal page, rows_in_sheet
        page += 1
        rows_in_sheet = 0
        name = "SQL Results" if page == 1 else f"SQL Results {page}"
        sheet = workbook.create_sheet(name)
        sheet.freeze_panes = "A2"
        sheet.sheet_view.showGridLines = True
        sheet.sheet_format.defaultRowHeight = 12
        for index, width in enumerate(REFERENCE_WIDTHS, start=1):
            sheet.column_dimensions[get_column_letter(index)].width = width
        header_cells = []
        for column in exported_columns:
            cell = WriteOnlyCell(sheet, column)
            cell.font = header_font
            header_cells.append(cell)
        sheet.append(header_cells)
        result_sheets.append((sheet, 0))
        return sheet

    current_sheet = new_result_sheet()
    for source_row in rows:
        if len(source_row) != len(columns):
            raise ConfigurationError("FILA_CON_NUMERO_DE_COLUMNAS_INVALIDO")
        if rows_in_sheet >= MAX_DATA_ROWS_PER_SHEET:
            result_sheets[-1] = (result_sheets[-1][0], rows_in_sheet)
            current_sheet = new_result_sheet()
        sequence += 1
        output_row = []
        for column, raw in zip(exported_columns, [sequence, *source_row]):
            cell = WriteOnlyCell(current_sheet, _excel_value(column, raw))
            cell.font = font
            output_row.append(cell)
        current_sheet.append(output_row)
        rows_in_sheet += 1
    result_sheets[-1] = (result_sheets[-1][0], rows_in_sheet)

    statement_sheet = workbook.create_sheet("SQL Statement")
    statement_sheet.sheet_view.showGridLines = True
    statement_sheet.sheet_format.defaultRowHeight = 12
    statement = WriteOnlyCell(statement_sheet, sql_statement)
    statement.font = font
    statement_sheet.append([statement])

    workbook.save(temporary)
    temporary.replace(path)

    check = load_workbook(path, read_only=True, data_only=False)
    try:
        expected = [sheet.title for sheet, _ in result_sheets] + ["SQL Statement"]
        if check.sheetnames != expected:
            raise ConfigurationError("VALIDACION_XLSX_FALLIDA: hojas inesperadas")
        serialized_header = next(check[expected[0]].iter_rows(min_row=1, max_row=1, values_only=True))
        if list(serialized_header) != exported_columns:
            raise ConfigurationError("VALIDACION_XLSX_FALLIDA: columnas inconsistentes")
        serialized_count = sum(
            max(sum(1 for _ in check[name].iter_rows(values_only=True)) - 1, 0)
            for name in expected[:-1]
        )
        if serialized_count != row_count:
            raise ConfigurationError("VALIDACION_XLSX_FALLIDA: recuento inconsistente")
        if check["SQL Statement"]["A1"].value != sql_statement:
            raise ConfigurationError("VALIDACION_XLSX_FALLIDA: consulta inconsistente")
    finally:
        check.close()

    return {
        "file": path.name,
        "sha256": sha256(path.read_bytes()).hexdigest(),
        "bytes": path.stat().st_size,
        "sheets": [{"name": sheet.title, "rows": count} for sheet, count in result_sheets]
        + [{"name": "SQL Statement", "rows": 1}],
    }
