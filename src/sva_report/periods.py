from dataclasses import dataclass
from datetime import date, timedelta


@dataclass(frozen=True)
class PeriodWindow:
    start: str
    end: str

    @property
    def label(self) -> str:
        return f"{self.start}-{self.end}"


def _shift_month(year: int, month: int, delta: int) -> tuple[int, int]:
    index = year * 12 + (month - 1) + delta
    shifted_year, shifted_month = divmod(index, 12)
    return shifted_year, shifted_month + 1


def six_month_window(as_of: date) -> PeriodWindow:
    start_year, start_month = _shift_month(as_of.year, as_of.month, -5)
    return PeriodWindow(
        start=f"{start_year:04d}{start_month:02d}",
        end=f"{as_of.year:04d}{as_of.month:02d}",
    )


def is_month_end(day: date) -> bool:
    return (day + timedelta(days=1)).month != day.month

