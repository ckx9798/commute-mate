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


def parse_kric_hms(text: str | None) -> int | None:
    """KRIC 시각 'HHMMSS'. 공백·'0'·빈 값은 시각 없음(시발·종착). 04:00 전은 자정을 넘긴 운행으로 +24시간."""
    t = (text or "").strip()
    if not t.isdigit() or int(t) == 0:
        return None
    t = t.zfill(6)
    h, mi, sec = int(t[:2]), int(t[2:4]), int(t[4:6])
    if len(t) != 6 or h > 27 or mi > 59 or sec > 59:
        return None
    secs = h * 3600 + mi * 60 + sec
    return secs + 24 * 3600 if secs < SERVICE_DAY_START else secs


def parse_kric_timetable(rows: list[dict]) -> list[TrainStop]:
    """KRIC 역별 시간표(trnNo, arvTm, dptTm). 한 역의 양방향이 한 목록으로 온다(설계 §4: 나누지 않는다)."""
    stops: list[TrainStop] = []
    for r in rows:
        train = str(r.get("trnNo") or "").strip()
        arr, dep = parse_kric_hms(r.get("arvTm")), parse_kric_hms(r.get("dptTm"))
        if not train or (arr is None and dep is None):
            continue
        stops.append(TrainStop(train, arr, dep))
    stops.sort(key=lambda s: s.ref)
    return stops


def kric_rows_as_seoul(rows: list[dict], inout: int) -> list[dict]:
    """KRIC 1호선 시간표 → 서울시 시간표 행(한 방향). KRIC는 양방향 한 벌이고 1호선은 번호 홀짝이 방향이다
    (짝수 상행 = inout 1, 홀수 하행 = inout 2; 12/17 아침 실시간 60건 대조). 번호는 서울시와 같은 형식(K959)."""
    want = 0 if inout == 1 else 1
    out: list[dict] = []
    for s in parse_kric_timetable(rows):
        digits = "".join(ch for ch in s.train_no if ch.isdigit())
        if digits and int(digits) % 2 == want:
            out.append({"TRAIN_NO": s.train_no, "ARRIVETIME": _hms(s.arr), "LEFTTIME": _hms(s.dep)})
    return out


def _hms(sec: int | None) -> str:
    return SENTINEL if sec is None else f"{sec // 3600 % 24:02d}:{sec % 3600 // 60:02d}:{sec % 60:02d}"


def kric_day_codes(week: int) -> list[str]:
    """week_tag → KRIC 요일 코드(평일 8, 토요일 7, 휴일 9). 토요일은 0건인 노선이 많아 휴일을 다음 후보로 둔다(12/16 조회)."""
    return {1: ["8"], 2: ["7", "9"]}.get(week, ["9"])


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


def _times(stops: list[TrainStop] | None, arrive: bool) -> dict[str, list[int]] | None:
    if stops is None:
        return None
    out: dict[str, list[int]] = {}
    for s in stops:
        t = (s.arr if s.arr is not None else s.dep) if arrive else (s.dep if s.dep is not None else s.arr)
        if t is not None:
            out.setdefault(s.train_no, []).append(t)
    return out


def candidates(
    board: list[TrainStop],
    alight: list[TrainStop],
    n_segments: int,
    seg_s: int = MAX_SEGMENT_S,
    nxt: list[TrainStop] | None = None,
    prev: list[TrainStop] | None = None,
    limit_s: int | None = None,
) -> list[Candidate]:
    """승차역에서 출발하고, 같은 운행으로 하차역에 도착하는 열차들. seg_s는 역당 한도(새 노선은 노선별, domain/lines.py).
    nxt·prev는 KRIC 노선(양방향이 한 목록)에서만 준다:
    - nxt(진행 방향 다음 역): 승차역을 떠나 seg_s 안에 닿는 열차만. 신분당처럼 같은 방향 회차마다 번호를 다시 쓰면
      반대 방향 열차가 다음 회차로 하차역 한도 안에 들 수 있다(12/16 최종 리뷰: 상현→강남 후보의 45%)
    - prev(진행 방향 바로 앞 역): 승차역 행에 도착 시각이 없고 앞 역을 seg_s 안에 방금 지났으면 통과(급행·직통)로 뺀다.
      앞 역에 없으면 시발역이라 남긴다
    limit_s: 하차역까지 한도(초). 주면 n_segments × seg_s 대신 쓴다(갈래 구간의 연결별 한도 합, domain/lines.path_limit_s)"""
    by_train: dict[str, list[TrainStop]] = {}
    for s in alight:
        if s.arr is not None:
            by_train.setdefault(s.train_no, []).append(s)
    reach, passed = _times(nxt, arrive=True), _times(prev, arrive=False)
    limit = limit_s if limit_s is not None else max(1, n_segments) * seg_s
    out: list[Candidate] = []
    for b in board:
        if b.dep is None:
            continue
        if passed is not None and b.arr is None and any(b.dep - seg_s <= t < b.dep for t in passed.get(b.train_no, [])):
            continue
        if reach is not None and not any(b.dep < t <= b.dep + seg_s for t in reach.get(b.train_no, [])):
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
