"""시각은 전부 KST(aware). 운행일은 04:00에 바뀐다. tz 없는 now()/today()는 쓰지 않는다."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Protocol
from zoneinfo import ZoneInfo

KST = ZoneInfo("Asia/Seoul")
SERVICE_DAY_START = timedelta(hours=4)


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(KST)


class FakeClock:
    def __init__(self, start: datetime):
        self._now = start.astimezone(KST)

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)

    def set(self, dt: datetime) -> None:
        self._now = dt.astimezone(KST)


def service_date(dt: datetime) -> date:
    return (dt.astimezone(KST) - SERVICE_DAY_START).date()


def service_seconds(dt: datetime, sdate: date | None = None) -> int:
    k = dt.astimezone(KST)
    base = datetime.combine(sdate or service_date(k), datetime.min.time(), KST)
    return int((k - base).total_seconds())


def to_datetime(sdate: date, secs: int) -> datetime:
    return datetime.combine(sdate, datetime.min.time(), KST) + timedelta(seconds=secs)


def hhmm(secs: int) -> str:
    secs %= 86400
    return f"{secs // 3600:02d}:{secs % 3600 // 60:02d}"
