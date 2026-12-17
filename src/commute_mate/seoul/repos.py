"""엔진·온보딩이 쓰는 저장소: 시간표 캐시(SQLite), 역 정보(메모리 캐시)."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timedelta, timezone

from commute_mate.domain.linemap import LineMap, build_line_map
from commute_mate.domain.lines import KRIC_LINES, base_line, graph_codes, line_graph, line_label, path_limit_s, seg_seconds, virtual_lines
from commute_mate.domain.onboarding import inout_from_timetables
from commute_mate.domain.stations import Station, bare_name, parse_line_stations, parse_station_coords
from commute_mate.domain.timetable import (
    TrainStop, candidates, kric_day_codes, kric_rows_as_seoul, parse_kric_timetable, parse_station_timetable,
)
from commute_mate.kric import kric_code, kric_fallback_code
from commute_mate.seoul.errors import SeoulUnavailable

log = logging.getLogger(__name__)

CACHE_DAYS = 7
STALE_DAYS = 30  # 빈 응답 때 예전 캐시를 쓰는 한도. 넘으면 정말 빈 역으로 보고 예전 캐시를 지운다
EMPTY_RETRY_S = 30 * 60  # 빈 응답 뒤 API를 다시 부르기까지(그동안 예전 캐시나 빈 목록으로 답한다)


class CachedTimetables:
    """역 시간표. 역 코드가 KRIC 코드 표에 있으면(새 노선) KRIC, 아니면 서울시. KRIC는 양방향 한 벌이라 inout 0으로 캐시한다.
    빈 응답(12/16 16:50부터 서울시 1호선이 전 역 0건)은 저장하지 않는다: 30일 안에 받은 캐시에 열차가 있으면 그것을,
    없고 1호선이면 KRIC 1호선 시간표(data/kric_fallback.csv)를 쓰고, 30분은 API를 다시 부르지 않는다."""

    def __init__(self, store, client, kric=None, now=time.monotonic):
        self.store = store
        self.client = client
        self.kric = kric
        self._now = now
        self._retry_at: dict[tuple[str, int, int], float] = {}

    async def stops(self, station_cd: str, week: int, inout: int) -> list[TrainStop]:
        code = kric_code(station_cd)
        if code is not None:
            return await self._kric_stops(station_cd, code, week)
        fallback = None
        fb = kric_fallback_code(station_cd) if self.kric is not None else None
        if fb is not None:
            async def fallback() -> list[dict]:
                return kric_rows_as_seoul(await self._kric_fetch(fb, week), inout)
        rows = await self._load(station_cd, week, inout, lambda: self.client.station_timetable(station_cd, week, inout), fallback)
        return parse_station_timetable(rows)

    async def _kric_fetch(self, code: tuple[str, str, str], week: int) -> list[dict]:
        if self.kric is None:
            raise SeoulUnavailable("KRIC 키 없음")
        rows: list[dict] = []
        for day in kric_day_codes(week):  # 토요일이 0건이면 휴일
            rows = await self.kric.station_timetable(*code, day)
            if rows:
                break
        return rows or []

    async def _kric_stops(self, cd: str, code: tuple[str, str, str], week: int) -> list[TrainStop]:
        return parse_kric_timetable(await self._load(cd, week, 0, lambda: self._kric_fetch(code, week)))

    async def _load(self, cd: str, week: int, inout: int, fetch, fallback=None) -> list[dict]:
        rows = self._cached(cd, week, inout)
        if rows is not None:
            return rows
        key = (cd, week, inout)
        stale = self._stale(cd, week, inout)
        if self._now() < self._retry_at.get(key, 0.0):
            return stale if stale is not None else []
        try:
            rows = await fetch()
            if not rows and stale is None and fallback is not None:
                rows = await fallback()
        except SeoulUnavailable:
            old = self.store.get_timetable(cd, week, inout)  # 오래된 캐시라도 API 장애 땐 쓴다
            if old is None:
                raise
            return old
        if not rows:
            self._retry_at[key] = self._now() + EMPTY_RETRY_S
            if stale is not None:
                return stale
            self.store.drop_timetable(cd, week, inout)  # 30일 넘게 묵은 시간표는 장애 때도 쓰지 않는다
            return []
        self._retry_at.pop(key, None)
        self.store.put_timetable(cd, week, inout, rows)
        return rows

    def _row(self, cd: str, week: int, inout: int) -> tuple[list[dict], datetime | None] | None:
        r = self.store.db.execute(
            "SELECT rows, fetched_at FROM timetable_cache WHERE station_cd=? AND week_tag=? AND inout_tag=?", (cd, week, inout)
        ).fetchone()
        if not r:
            return None
        return json.loads(r[0]), (datetime.fromisoformat(r[1]) if r[1] else None)

    def _cached(self, cd: str, week: int, inout: int) -> list[dict] | None:
        """7일 안에 받은 캐시. 빈 시간표는 없는 것으로 본다(예전 코드가 장애 중 빈 응답을 저장했을 수 있음)."""
        r = self._row(cd, week, inout)
        if r is None or not r[0] or r[1] is None or datetime.now(timezone.utc) - r[1] > timedelta(days=CACHE_DAYS):
            return None
        return r[0]

    def _stale(self, cd: str, week: int, inout: int) -> list[dict] | None:
        """만료됐어도 STALE_DAYS 안에 받은, 열차가 있는 캐시."""
        r = self._row(cd, week, inout)
        if r is None or not r[0] or r[1] is None or datetime.now(timezone.utc) - r[1] > timedelta(days=STALE_DAYS):
            return None
        return r[0]


class StationDirectory:
    """역 정보. kric_enabled(KRIC 키 있음)일 때만 새 노선(domain/lines.py)을 지원 노선으로 본다."""

    def __init__(self, client, timetables: CachedTimetables, store, kric_enabled: bool = False):
        self.client = client
        self.timetables = timetables
        self.store = store
        self.kric_enabled = kric_enabled
        self._lines: dict[str, list[Station]] = {}
        self._rows_cache: dict[str, list[dict]] = {}  # 서울시 LINE_NUM → 역 목록 행(본선과 지선이 한 번만 받게)
        self._coords: dict[str, tuple[float, float]] | None = None
        self._last: tuple[str, list[dict]] | None = None  # find 다음 unsupported_lines가 같은 검색을 다시 부르지 않게
        self.dropped: dict[str, list[str]] = {}  # 연결 데이터에 없어 뺀 서울시 역('이름(코드)'), 엔진이 개발자에게 알린다

    @staticmethod
    def _query(name: str) -> str:
        return bare_name(name)

    async def _rows(self, q: str) -> list[dict]:
        """서울시 검색은 이름이 정확히 같아야 나온다. 자료에 '서울역'(1·4호선·공항철도)과 '서울'(GTX-A)이 섞여 있어 둘 다 찾는다."""
        if self._last and self._last[0] == q:
            return self._last[1]
        rows = list(await self.client.find_station(q))
        seen = {str(r.get("STATION_CD")) for r in rows}
        rows += [r for r in await self.client.find_station(f"{q}역") if str(r.get("STATION_CD")) not in seen]
        self._last = (q, rows)
        return rows

    def _supported(self, s: Station) -> bool:
        return s.line not in KRIC_LINES or self.kric_enabled

    async def find(self, name: str) -> list[Station]:
        q = self._query(name)
        return [s for s in parse_line_stations(await self._rows(q)) if bare_name(s.name) == q and self._supported(s)]

    async def unsupported_lines(self, name: str) -> list[str]:
        """그 이름의 역이 있지만 지원하지 않는 노선들의 안내 이름(KRIC 키가 없을 때의 새 노선, 연결 데이터에 없는 서울시 새 역 등)."""
        q = self._query(name)
        rows = [r for r in await self._rows(q) if bare_name(str(r.get("STATION_NM", ""))) == q]
        ok = {(s.line, s.cd) for s in parse_line_stations(rows) if self._supported(s)}
        out: list[str] = []
        for r in rows:
            line = str(r.get("LINE_NUM", ""))
            label = line_label(line)
            if (line, str(r.get("STATION_CD"))) not in ok and label not in out and not any(line == s_line for s_line, _ in ok):
                out.append(label)
        return out

    async def stations(self, line: str) -> list[Station]:
        """호선 역 목록. SQLite에도 저장해 재시작 직후 API가 안 돼도 쓴다. 2호선 지선(별도 노선)은 02호선 목록에서 지선 역만."""
        if line not in self._lines:
            base = base_line(line)
            rows = self._rows_cache.get(base)
            if rows is None:
                key = f"line:{base}"
                try:
                    rows = await self.client.line_stations(base)
                    self.store.kv_set(key, json.dumps(rows, ensure_ascii=False))
                except SeoulUnavailable:
                    cached = self.store.kv_get(key)
                    if cached is None:
                        raise
                    rows = json.loads(cached)
                self._rows_cache[base] = rows
                self._check_dropped(base, rows)
            self._lines[line] = [s for s in parse_line_stations(rows) if s.line == line]
        return self._lines[line]

    def _check_dropped(self, base: str, rows: list[dict]) -> None:
        """갈라지는 노선(연결 데이터·지선이 있는 호선)에서 연결 데이터에 없어 빠진 역을 남긴다(서울시에 새 역이 생긴 경우)."""
        if not graph_codes(base) and not virtual_lines(base):
            return
        taken = {s.cd for s in parse_line_stations(rows)}
        miss = [f"{r.get('STATION_NM')}({r.get('STATION_CD')})" for r in rows if str(r.get("STATION_CD")) not in taken]
        if miss:
            log.warning("line graph misses stations", extra={"line": base, "stations": miss})
            self.dropped[base] = miss

    async def line_map(self, line: str) -> LineMap:
        return build_line_map(line, await self.stations(line))

    async def coords(self, cd: str) -> tuple[float, float] | None:
        """역 코드의 (위도, 경도). 데이터에 없는 역이면 None. 처음 한 번 전체를 받아 SQLite에도 둔다."""
        if self._coords is None:
            key = "station_coords"
            try:
                rows = await self.client.station_coords()
                self.store.kv_set(key, json.dumps(rows, ensure_ascii=False))
            except SeoulUnavailable:
                cached = self.store.kv_get(key)
                if cached is None:
                    raise
                rows = json.loads(cached)
            self._coords = parse_station_coords(rows)
        return self._coords.get(cd)

    async def inout(self, line: str, board_cd: str, next_cd: str) -> int | None:
        k = KRIC_LINES.get(line)
        if k is not None and k.up_ends:  # 갈라지는 KRIC 노선: 그 방향 운행의 끝 역이 상행 끝이면 상행
            ups = [e in k.up_ends for e in (await self.line_map(line)).ends_toward(board_cd, next_cd)]
            if not ups or len(set(ups)) > 1:
                return None
            return 1 if ups[0] else 2
        if k is not None:  # 새 노선: 역 순서와 노선 표의 상행 끝으로(KRIC 시간표는 방향이 섞여 온다)
            idx = {s.cd: i for i, s in enumerate(await self.stations(line))}
            if board_cd not in idx or next_cd not in idx:
                return None
            toward_low = idx[next_cd] < idx[board_cd]
            return 1 if toward_low == (k.up_end == "low") else 2
        week = 1  # 방향 판정은 평일 시간표로 충분
        board = {tag: await self.timetables.stops(board_cd, week, tag) for tag in (1, 2)}
        nxt = {tag: await self.timetables.stops(next_cd, week, tag) for tag in (1, 2)}
        return inout_from_timetables(board, nxt)

    async def has_trains(self, line: str, path_cds: list[str], inout: int = 0) -> bool | None:
        """저장 전에 평일 시간표로 후보 열차가 나오는지 본다. 시간표를 못 받으면 None.
        - 새 노선(KRIC): GTX-A 서울↔수서처럼 열차가 안 잇는 구간을 막는다. 갈림역 뒤 바로 앞 역이 둘이면 둘 다 통과 판정에 쓴다
        - 갈라지는 서울시 노선(1·5호선, 2호선 지선): 갈래를 바꿔 타는 경로(부평→수원)를 막는다. 방향 태그(inout)의 시간표가
          비어 오면(장애) 열차 없음이 아니라 None
        - 그 밖의 1~9호선은 확인하지 않고 True"""
        if line in KRIC_LINES:
            try:
                t = (await self.line_map(line)).travel(path_cds[0], path_cds[1], path_cds[-1], 1)
                board = await self.timetables.stops(path_cds[0], 1, 0)
                alight = await self.timetables.stops(path_cds[-1], 1, 0)
                nxt = alight if path_cds[1] == path_cds[-1] else await self.timetables.stops(path_cds[1], 1, 0)
                prev = [x for cd in (t.prev_cds if t else []) for x in await self.timetables.stops(cd, 1, 0)]
            except SeoulUnavailable:
                return None
            return bool(candidates(board, alight, len(path_cds) - 1, seg_seconds(line), nxt=nxt, prev=prev, limit_s=path_limit_s(line, path_cds)))
        if line not in line_graph():
            return True
        try:
            board = await self.timetables.stops(path_cds[0], 1, inout)
            alight = await self.timetables.stops(path_cds[-1], 1, inout)
        except SeoulUnavailable:
            return None
        if not board or not alight:
            return None
        return bool(candidates(board, alight, len(path_cds) - 1, limit_s=path_limit_s(line, path_cds)))
