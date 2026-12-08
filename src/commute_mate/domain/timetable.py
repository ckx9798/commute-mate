"""역별 시간표 파싱과 후보 열차 계산.

시각은 운행일 0시 기준 초(int). 04:00 이전 시각은 자정을 넘긴 운행으로 보고 +24시간.
시간표 API 표기: ARRIVETIME 00:00:00 = 시발(도착 없음), LEFTTIME 00:00:00 = 종착(출발 없음).
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date

import holidays

log = logging.getLogger(__name__)

_HMS = re.compile(r"^(\d{1,2}):(\d{2}):(\d{2})$")
SERVICE_DAY_START = 4 * 3600
SENTINEL = "00:00:00"
MAX_SEGMENT_S = 180  # 후보 판정: 하차역은 승차 후 역 수 × 3분 안

_KR_HOLIDAYS = holidays.country_holidays("KR")


def parse_hms(text: str) -> int | None:
    m = _HMS.match((text or "").strip())
    if not m:
        return None
    h, mi, s = (int(x) for x in m.groups())
    if h > 27 or mi > 59 or s > 59:
        return None
    secs = h * 3600 + mi * 60 + s
    if secs < SERVICE_DAY_START:
        secs += 24 * 3600
    return secs


@dataclass(frozen=True)
class TrainStop:
    train_no: str
    arr: int | None
    dep: int | None

    @property
    def ref(self) -> int:
        """정렬·비교용 대표 시각: 도착이 있으면 도착, 없으면 출발."""
        return self.arr if self.arr is not None else self.dep  # type: ignore[return-value]


def parse_station_timetable(rows: list[dict]) -> list[TrainStop]:
    stops: list[TrainStop] = []
    for r in rows:
        train = str(r.get("TRAIN_NO", "")).strip()
        a_raw, d_raw = str(r.get("ARRIVETIME", "")), str(r.get("LEFTTIME", ""))
        arr = None if a_raw == SENTINEL else parse_hms(a_raw)
        dep = None if d_raw == SENTINEL else parse_hms(d_raw)
        bad_arr = a_raw != SENTINEL and arr is None
        bad_dep = d_raw != SENTINEL and dep is None
        if not train or bad_arr or bad_dep or (arr is None and dep is None):
            log.warning("timetable row skipped", extra={"row": r})
            continue
        stops.append(TrainStop(train, arr, dep))
    stops.sort(key=lambda s: s.ref)
    return stops


def week_tag(d: date) -> int:
    """시간표 API WEEK_TAG: 평일 1, 토요일 2, 일요일·공휴일 3."""
    if d.weekday() == 6 or d in _KR_HOLIDAYS:
        return 3
    if d.weekday() == 5:
        return 2
    return 1


@dataclass(frozen=True)
class Candidate:
    train_no: str
    board_arr: int | None
    board_dep: int
    alight_arr: int

    @property
    def key(self) -> str:
        return f"{self.train_no}@{self.board_dep}"


def candidates(board: list[TrainStop], alight: list[TrainStop], n_segments: int) -> list[Candidate]:
    """승차역에서 출발하고, 같은 운행으로 하차역에 도착하는 열차들."""
    by_train: dict[str, list[TrainStop]] = {}
    for s in alight:
        if s.arr is not None:
            by_train.setdefault(s.train_no, []).append(s)
    limit = max(1, n_segments) * MAX_SEGMENT_S
    out: list[Candidate] = []
    for b in board:
        if b.dep is None:
            continue
        hits = [a.arr for a in by_train.get(b.train_no, []) if b.dep < a.arr <= b.dep + limit]  # type: ignore[operator]
        if hits:
            out.append(Candidate(b.train_no, b.arr, b.dep, min(hits)))  # type: ignore[type-var]
    out.sort(key=lambda c: c.board_dep)
    return out


def stop_for(stops: list[TrainStop], train_no: str, near_s: int, window_s: int = 3 * 3600) -> TrainStop | None:
    """같은 번호가 하루 여러 번 나올 수 있어 기준 시각에 가장 가까운 행을 고른다."""
    best: TrainStop | None = None
    for s in stops:
        if s.train_no != train_no:
            continue
        d = abs(s.ref - near_s)
        if d <= window_s and (best is None or d < abs(best.ref - near_s)):
            best = s
    return best
