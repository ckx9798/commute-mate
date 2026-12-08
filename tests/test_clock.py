from datetime import datetime, timezone

from commute_mate.clock import KST, FakeClock, hhmm, service_date, service_seconds, to_datetime


def test_service_date_from_utc_late_evening_is_next_kst_day():
    dt = datetime(2026, 12, 8, 23, 10, tzinfo=timezone.utc)  # = 12/9 08:10 KST
    assert str(service_date(dt)) == "2026-12-09"
    assert service_seconds(dt) == 8 * 3600 + 10 * 60


def test_service_day_starts_at_4am():
    dt = datetime(2026, 12, 9, 2, 0, tzinfo=KST)
    assert str(service_date(dt)) == "2026-12-08"
    assert service_seconds(dt) == 26 * 3600


def test_roundtrip_and_format():
    c = FakeClock(datetime(2026, 12, 9, 8, 0, tzinfo=KST))
    c.advance(90)
    d = service_date(c.now())
    assert to_datetime(d, service_seconds(c.now())) == c.now()
    assert hhmm(8 * 3600 + 12 * 60 + 40) == "08:12"
    assert hhmm(24 * 3600 + 5 * 60) == "00:05"
