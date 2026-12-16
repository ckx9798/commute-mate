"""실시간 위치 관측으로 열차별 지연을 잰다.

지연 = 관측 기록 시각(recptnDt) − 그 역의 시간표 시각. 데이터가 늦게 전달돼도 기록 시각 기준이라 값은 유지된다.
- 열차 매칭은 번호가 같을 때만. 가까운 시각으로 대충 붙이지 않는다(배차 2~3분에서 늦은 열차를 다음 열차에 붙임).
  번호는 글자를 뗀 숫자로 비교한다: 시간표 'K53'·'C9039'·'3002K'를 실시간은 '0053'·'9039'·'3002'로 준다(12/16 실제 조회).
  숫자가 같은 열차가 둘이면(K46·S46) 관측 시각에 가까운 운행으로 본다.
- 상태 1(도착)·2(출발)만 쓴다. 0(진입)·3(전역출발)은 기준 시각이 모호해 지연 계산에서 뺀다(출발 판정에는 쓴다).
- 멈춘 열차: 다음 역 도착 예정이 지났는데 아직 안 보이면 지연을 늘린다(now − 90초 − 다음 역 시간표).
- 근거: rt2(서로 다른 역 2곳 이상, ±60초 일치) > rt1(1곳) > median(최근 10분 다른 열차 중앙값) > tt(시간표 그대로).
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass, replace
from datetime import date, datetime
from typing import Callable, Mapping

from commute_mate.domain.lines import realtime_train_no
from commute_mate.domain.stations import Station
from commute_mate.domain.timetable import TrainStop, stop_for

MIN_DELAY_S, MAX_DELAY_S = -120, 1200
AGREE_S = 60
FEED_LAG_S = 90
MEDIAN_WINDOW_S = 600
DWELL_FALLBACK_S = 30


@dataclass(frozen=True)
class Observation:
    train_no: str
    statn_cd: str
    status: int
    at: int  # 운행일 0시 기준 초


def _digits(train_no: str) -> str:
    """번호의 숫자만, 앞의 0 없이: 'K53'·'0053' → '53'."""
    return "".join(ch for ch in train_no if ch.isdigit()).lstrip("0")


class DelayModel:
    def __init__(self, schedules: Mapping[str, list[TrainStop]], next_station: Callable[[str], str | None]):
        self._sched = schedules
        self._next = next_station
        self._seen: dict[str, list[Observation]] = {}  # 시간표 번호 기준
        self._delays: dict[str, dict[str, tuple[int, int]]] = {}  # train -> statn -> (delay, at)
        self._by_digits: dict[str, set[str]] = {}
        for stops in schedules.values():
            for st in stops:
                self._by_digits.setdefault(_digits(st.train_no), set()).add(st.train_no)

    def _timetable_no(self, obs: Observation) -> str:
        """실시간 번호를 시간표 번호로. 그대로 있으면 그대로, 숫자가 같은 번호가 여럿이면 관측 시각에 가장 가까운 운행."""
        key = _digits(obs.train_no)
        names = self._by_digits.get(key) if key else None
        if not names or obs.train_no in names:
            return obs.train_no
        if len(names) == 1:
            return next(iter(names))
        pool = self._sched.get(obs.statn_cd) or [st for stops in self._sched.values() for st in stops]
        best = min((st for st in pool if st.train_no in names), key=lambda st: abs(st.ref - obs.at), default=None)
        return best.train_no if best is not None and abs(best.ref - obs.at) <= 3600 else obs.train_no

    def add(self, obs: Observation) -> None:
        obs = replace(obs, train_no=self._timetable_no(obs))
        seen = self._seen.setdefault(obs.train_no, [])
        if seen and (obs.at < seen[-1].at or any((o.statn_cd, o.status) == (obs.statn_cd, obs.status) for o in seen)):
            return
        seen.append(obs)
        d = self._obs_delay(obs)
        if d is not None:
            self._delays.setdefault(obs.train_no, {})[obs.statn_cd] = (d, obs.at)

    def _obs_delay(self, obs: Observation) -> int | None:
        if obs.status not in (1, 2):
            return None
        stop = stop_for(self._sched.get(obs.statn_cd, []), obs.train_no, obs.at, window_s=3600)
        if stop is None:
            return None
        if obs.status == 1:
            sched = stop.arr if stop.arr is not None else stop.dep
        else:
            sched = stop.dep if stop.dep is not None else stop.arr + DWELL_FALLBACK_S  # type: ignore[operator]
        d = obs.at - sched  # type: ignore[operator]
        return d if MIN_DELAY_S <= d <= MAX_DELAY_S else None

    def delay(self, train_no: str, near_s: int, now_s: int, feed_fresh: bool = True) -> tuple[int, str]:
        """feed_fresh=False(위치 조회가 최근에 성공하지 않음)이면 멈춘 열차 하한을 적용하지 않는다."""
        per = self._delays.get(train_no)
        if per:
            latest = sorted(per.values(), key=lambda x: x[1])
            d = latest[-1][0]
            basis = "rt2" if len(latest) >= 2 and abs(latest[-1][0] - latest[-2][0]) <= AGREE_S else "rt1"
            if feed_fresh:
                d = max(d, self._stuck_lower_bound(train_no, now_s))
            return d, basis
        med = self._median(now_s)
        if med is not None:
            return med, "median"
        return 0, "tt"

    def _stuck_lower_bound(self, train_no: str, now_s: int) -> int:
        seen = self._seen.get(train_no)
        if not seen:
            return MIN_DELAY_S
        nxt = self._next(seen[-1].statn_cd)
        if not nxt:
            return MIN_DELAY_S
        stop = stop_for(self._sched.get(nxt, []), train_no, seen[-1].at, window_s=3600)
        if stop is None or stop.arr is None:
            return MIN_DELAY_S
        return now_s - FEED_LAG_S - stop.arr

    def _median(self, now_s: int) -> int | None:
        recent = [max(v.values(), key=lambda x: x[1]) for v in self._delays.values()]
        vals = [d for d, at in recent if now_s - at <= MEDIAN_WINDOW_S]
        return int(statistics.median(vals)) if vals else None

    def departed(self, train_no: str, board_cd: str, downstream: list[str]) -> bool:
        for o in self._seen.get(train_no, []):
            if (o.statn_cd == board_cd and o.status == 2) or o.statn_cd in downstream:
                return True
        return False

    def arrived(self, train_no: str, alight_cd: str) -> bool:
        beyond = self._next(alight_cd)
        for o in self._seen.get(train_no, []):
            if (o.statn_cd == alight_cd and o.status in (1, 2)) or (beyond and o.statn_cd == beyond):
                return True
        return False

    def last_seen(self, train_no: str) -> Observation | None:
        seen = self._seen.get(train_no)
        return seen[-1] if seen else None


_STATION_ALIAS = {"서울역": "서울", "세종왕릉": "세종대왕릉"}  # 실시간 역 이름 → 서울시 역 목록 이름(12/16 확인)


def statn_cd_for(statn_id: str, statn_nm: str, stations: list[Station]) -> str | None:
    """실시간 statnId(예: 1002000233)를 시간표 STATION_CD로.
    1) 끝 6자리를 FR_CODE로(1~9호선) 2) 새 노선 FR_CODE(K226 등)의 숫자가 statnId 끝자리와 같은 역이 하나면 그 역
    3) 이름 4) 이름 별칭·끝의 '역' 차이."""
    tail = (statn_id or "")[-6:]
    if tail.isdigit():
        fr = str(int(tail))
        for s in stations:
            if s.fr == fr:
                return s.cd
        n = int(tail)
        hits = []
        for s in stations:
            d = "".join(ch for ch in s.fr if ch.isdigit())
            if d and not s.fr.isdigit() and n % 10 ** len(d) == int(d):
                hits.append(s)
        if len(hits) == 1:
            return hits[0].cd
    name = (statn_nm or "").strip()
    names = [name, _STATION_ALIAS.get(name), name[:-1] if name.endswith("역") else f"{name}역"]
    names += [k for k, v in _STATION_ALIAS.items() if v == name]
    for cand in names:
        for s in stations:
            if cand and s.name == cand:
                return s.cd
    squash = _squash(name)  # '4.19 민주묘지'(실시간) ↔ '4·19민주묘지'(서울시 목록), 12/16 우이신설
    for s in stations:
        if squash and _squash(s.name) == squash:
            return s.cd
    return None


def _squash(name: str) -> str:
    return (name or "").replace("·", ".").replace(" ", "").strip()


def service_seconds(text: str, service_date: date) -> int | None:
    try:
        dt = datetime.strptime(text.strip(), "%Y-%m-%d %H:%M:%S")
    except (ValueError, AttributeError):
        return None
    days = (dt.date() - service_date).days
    return days * 86400 + dt.hour * 3600 + dt.minute * 60 + dt.second


def observations_from_positions(rows: list[dict], stations: list[Station], updn_line: str, service_date: date, line: str | None = None) -> list[Observation]:
    """line을 주면 그 노선의 실시간 번호 규칙(domain/lines.realtime_train_no)으로 시간표 번호로 바꿔 둔다."""
    out = []
    for r in rows:
        if str(r.get("updnLine")) != updn_line:
            continue
        cd = statn_cd_for(str(r.get("statnId", "")), str(r.get("statnNm", "")), stations)
        at = service_seconds(str(r.get("recptnDt", "")), service_date)
        status = str(r.get("trainSttus", ""))
        if cd is None or at is None or not status.isdigit():
            continue
        no = str(r.get("trainNo", "")).strip()
        out.append(Observation(realtime_train_no(line, no) if line else no, cd, int(status), at))
    out.sort(key=lambda o: o.at)
    return out
