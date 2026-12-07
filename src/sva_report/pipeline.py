from __future__ import annotations

from contextlib import closing
from datetime import date, datetime
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import logging
import sqlite3
import uuid

from . import __version__
from .audit import AuditStore
from .config import Settings
from .database import connect, iter_report_rows, report_sql
from .errors import AutomationError, DuplicateOperationError, SecurityError
from .export import create_report_xlsx
from .mail import MailResult, PreparedMail, SSHSendmailAdapter, prepare_email
from .model import decode_row, encode_row
from .periods import PeriodWindow, is_month_end, six_month_window


LOGGER = logging.getLogger("sva_report")


def _write_json(path: Path, payload: dict) -> None:
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=str),
        encoding="utf-8",
    )
    temporary.replace(path)


def _file_hash(path: Path) -> str:
    return sha256(path.read_bytes()).hexdigest()


def _rows_from_evidence(path: Path):
    with closing(sqlite3.connect(path)) as database:
        for (payload,) in database.execute("SELECT payload FROM report_rows ORDER BY seq"):
            yield decode_row(payload)


def _default_row_source(settings: Settings, window: PeriodWindow):
    with connect(settings.database) as connection:
        yield from iter_report_rows(
            connection,
            window.start,
            window.end,
            settings.database.batch_size,
        )


def generate_report(
    settings: Settings,
    audit: AuditStore,
    *,
    as_of: date,
    row_source=None,
    trigger: str = "manual",
) -> tuple[str, Path, dict]:
    if trigger not in {"manual", "scheduled"}:
        raise AutomationError("TIPO_DE_EJECUCION_INVALIDO")
    window = six_month_window(as_of)
    now = datetime.now(ZoneInfo(settings.timezone))
    run_id = f"{now:%Y%m%dT%H%M%S}_{window.start}_{window.end}_{uuid.uuid4().hex[:8]}"
    directory = settings.output_dir / run_id
    directory.mkdir(parents=True, exist_ok=False)
    audit.register_run(run_id, directory, window.start, window.end)
    evidence_path = directory / "evidencia.sqlite"
    excel_path = directory / f"reporte_sva_{window.start}_{window.end}.xlsx"
    manifest_path = directory / "manifest.json"
    query_hash = sha256(report_sql().encode("utf-8")).hexdigest()
    manifest = {
        "run_id": run_id,
        "state": "STARTED",
        "version": __version__,
        "period_start": window.start,
        "period_end": window.end,
        "as_of": as_of.isoformat(),
        "trigger": trigger,
        "timezone": settings.timezone,
        "started_at": now.isoformat(),
        "query_sha256": query_hash,
        "query_binds": {"period_start": window.start, "period_end": window.end},
        "source": "ODSCBIO",
        "mail": {"status": "pending", "recipient_count": 1},
    }
    _write_json(manifest_path, manifest)
    LOGGER.info("inicio de corrida", extra={"run_id": run_id, "stage": "query"})

    database: sqlite3.Connection | None = sqlite3.connect(evidence_path)
    try:
        database.execute("CREATE TABLE report_rows(seq INTEGER PRIMARY KEY, payload TEXT NOT NULL)")
        database.execute("CREATE TABLE metadata(name TEXT PRIMARY KEY, value TEXT NOT NULL)")
        source = row_source(window) if row_source is not None else _default_row_source(settings, window)
        iterator = iter(source)
        try:
            columns = [str(value).upper() for value in next(iterator)]
        except StopIteration as exc:
            raise AutomationError("CONSULTA_NO_DEVOLVIO_METADATOS") from exc
        if not columns or len(columns) != len(set(columns)):
            raise AutomationError("COLUMNAS_DE_CONSULTA_INVALIDAS")
        database.execute("INSERT INTO metadata VALUES('columns',?)", (json.dumps(columns),))
        count = 0
        batch = []
        for row in iterator:
            count += 1
            if len(row) != len(columns):
                raise AutomationError("FILA_CON_NUMERO_DE_COLUMNAS_INVALIDO")
            batch.append((count, encode_row(row)))
            if len(batch) >= 500:
                database.executemany("INSERT INTO report_rows VALUES(?,?)", batch)
                database.commit()
                batch.clear()
        if batch:
            database.executemany("INSERT INTO report_rows VALUES(?,?)", batch)
        database.commit()
        database.close()
        database = None

        excel = create_report_xlsx(
            excel_path,
            columns,
            _rows_from_evidence(evidence_path),
            period_start=window.start,
            period_end=window.end,
            generated_at=now,
            row_count=count,
            query_sha256=query_hash,
        )
        state = "COMPLETE" if count else "NO_DATA"
        manifest.update(
            state=state,
            row_count=count,
            columns=columns,
            excel=excel,
            evidence={
                "file": evidence_path.name,
                "sha256": _file_hash(evidence_path),
                "bytes": evidence_path.stat().st_size,
            },
        )
        audit.event(run_id, state, {"row_count": count})
        LOGGER.info(
            "reporte generado",
            extra={"run_id": run_id, "stage": "export", "status": state, "row_count": count},
        )
    except Exception as exc:
        if database is not None:
            database.rollback()
        manifest.update(state="INCOMPLETE", error_type=type(exc).__name__)
        audit.event(run_id, "INCOMPLETE", {"error_type": type(exc).__name__})
        LOGGER.error(
            "corrida incompleta",
            extra={"run_id": run_id, "stage": "query_or_export", "status": "INCOMPLETE"},
        )
        raise
    finally:
        if database is not None:
            database.close()
        manifest["finished_at"] = datetime.now(ZoneInfo(settings.timezone)).isoformat()
        _write_json(manifest_path, manifest)
    return run_id, directory, manifest


def load_manifest(audit: AuditStore, run_id: str) -> tuple[Path, dict]:
    directory, _ = audit.run(run_id)
    path = directory / "manifest.json"
    if not path.is_file():
        raise AutomationError("MANIFEST_NO_ENCONTRADO")
    return directory, json.loads(path.read_text(encoding="utf-8"))


def _verify_artifact(directory: Path, descriptor: dict) -> Path:
    path = directory / descriptor["file"]
    if not path.is_file() or _file_hash(path) != descriptor["sha256"]:
        raise AutomationError("EVIDENCIA_CAMBIO: genere una nueva corrida")
    return path


def _mail_key(settings: Settings, manifest: dict) -> str:
    mode = "test" if settings.mail.test_mode else "real"
    destination = settings.mail.test_recipient if settings.mail.test_mode else settings.report_recipient
    return ":".join(
        [
            "reporte-sva",
            manifest["period_start"],
            manifest["period_end"],
            destination.casefold(),
            mode,
            settings.report_version,
        ]
    )


def send_report(
    settings: Settings,
    audit: AuditStore,
    run_id: str,
    *,
    retry_failed: bool = False,
    adapter=None,
) -> MailResult:
    directory, manifest = load_manifest(audit, run_id)
    if manifest.get("state") not in {"COMPLETE", "NO_DATA"}:
        raise AutomationError("CORRIDA_NO_ENVIABLE")
    excel_path = _verify_artifact(directory, manifest["excel"])
    _verify_artifact(directory, manifest["evidence"])
    subject = f"Reporte mensual SVA {manifest['period_start']} a {manifest['period_end']}"
    body = (
        "Se adjunta el reporte mensual de trafico SVA obtenido de ODSCBIO.\n\n"
        f"Periodo inicial: {manifest['period_start']}\n"
        f"Periodo final: {manifest['period_end']}\n"
        f"Registros: {manifest['row_count']}\n"
        f"Identificador de corrida: {run_id}\n\n"
        "El servidor corporativo aceptara el mensaje para procesamiento; esta aceptacion no confirma "
        "la entrega final al buzon."
    )
    prepared = prepare_email(
        settings.mail,
        to=settings.report_recipient,
        subject=subject,
        text_body=body,
        attachment=excel_path,
    )
    idempotency_key = _mail_key(settings, manifest)
    audit.reserve_mail(
        idempotency_key,
        run_id,
        prepared.message_id,
        allow_retry_failed=retry_failed,
    )
    sender = adapter or SSHSendmailAdapter(settings.mail)
    try:
        result = sender.send(prepared)
    except SecurityError:
        audit.update_mail(idempotency_key, "cancelled", {"error_type": "SECURITY_ERROR"})
        manifest["mail"] = {
            "status": "cancelled",
            "message_id": prepared.message_id,
            "error_type": "SECURITY_ERROR",
        }
        _write_json(directory / "manifest.json", manifest)
        audit.event(run_id, "MAIL_CANCELLED", {"message_id": prepared.message_id})
        raise
    except Exception:
        audit.update_mail(idempotency_key, "failed", {"error_type": "ADAPTER_EXCEPTION"})
        manifest["mail"] = {
            "status": "failed",
            "message_id": prepared.message_id,
            "error_type": "ADAPTER_EXCEPTION",
        }
        _write_json(directory / "manifest.json", manifest)
        audit.event(run_id, "MAIL_FAILED", {"message_id": prepared.message_id})
        raise

    audit.update_mail(
        idempotency_key,
        result.status,
        {"exit_code": result.exit_code, "error_type": result.error_type},
    )
    manifest["mail"] = {
        "status": result.status,
        "message_id": result.message_id,
        "exit_code": result.exit_code,
        "duration_ms": result.duration_ms,
        "error_type": result.error_type,
        "test_mode": settings.mail.test_mode,
    }
    _write_json(directory / "manifest.json", manifest)
    stage = {
        "accepted_by_relay": "ACCEPTED_BY_RELAY",
        "failed": "MAIL_FAILED",
        "uncertain": "MAIL_UNCERTAIN",
    }[result.status]
    audit.event(run_id, stage, {"message_id": result.message_id, "exit_code": result.exit_code})
    LOGGER.info(
        "resultado de correo",
        extra={
            "run_id": run_id,
            "stage": "mail",
            "status": result.status,
            "duration_ms": result.duration_ms,
            "message_id": result.message_id,
        },
    )
    return result


def scheduled_run(
    settings: Settings,
    audit: AuditStore,
    *,
    today: date,
    row_source=None,
    adapter=None,
) -> dict:
    if not is_month_end(today):
        return {"status": "NOT_MONTH_END", "date": today.isoformat()}
    window = six_month_window(today)
    run_id = None
    existing = audit.latest_complete(window.start, window.end)
    if existing is not None:
        _, existing_manifest = load_manifest(audit, existing)
        if (
            existing_manifest.get("trigger") == "scheduled"
            and existing_manifest.get("as_of") == today.isoformat()
        ):
            run_id = existing
    if run_id is None:
        run_id, _, _ = generate_report(
            settings,
            audit,
            as_of=today,
            row_source=row_source,
            trigger="scheduled",
        )
    if not settings.mail.enabled:
        return {"status": "REPORT_READY_MAIL_DISABLED", "run_id": run_id}
    try:
        result = send_report(settings, audit, run_id, adapter=adapter)
        return {"status": result.status, "run_id": run_id, "message_id": result.message_id}
    except DuplicateOperationError as exc:
        return {"status": "NOT_RESENT", "run_id": run_id, "reason": str(exc)}


def send_test_email(
    settings: Settings,
    audit: AuditStore,
    adapter=None,
    *,
    retry_failed: bool = False,
) -> MailResult:
    if not settings.mail.test_mode:
        raise AutomationError("PRUEBA_BLOQUEADA: MAIL_TEST_MODE debe ser true")
    now = datetime.now(ZoneInfo(settings.timezone))
    prepared = prepare_email(
        settings.mail,
        to=settings.mail.test_recipient,
        subject=f"Prueba controlada de correo SVA {now:%Y-%m-%d %H:%M}",
        text_body=(
            "Esta es una prueba controlada del canal SSH/sendmail de la automatizacion SVA.\n"
            "No contiene datos de clientes ni adjuntos."
        ),
    )
    key = f"mail-test:{now:%Y%m%d%H}:{settings.mail.test_recipient.casefold()}"
    audit.reserve_mail(
        key,
        "MAIL_TEST",
        prepared.message_id,
        allow_retry_failed=retry_failed,
    )
    sender = adapter or SSHSendmailAdapter(settings.mail)
    try:
        result = sender.send(prepared)
    except Exception as exc:
        audit.update_mail(key, "failed", {"error_type": type(exc).__name__})
        raise
    audit.update_mail(key, result.status, {"exit_code": result.exit_code, "error_type": result.error_type})
    return result

