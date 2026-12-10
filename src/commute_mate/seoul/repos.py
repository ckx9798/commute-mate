"""엔진·온보딩이 쓰는 저장소: 시간표 캐시(SQLite), 역 정보(메모리 캐시)."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from commute_mate.domain.onboarding import inout_from_timetables
from commute_mate.domain.stations import Station, parse_line_stations, parse_station_coords
from commute_mate.domain.timetable import TrainStop, parse_station_timetable
from commute_mate.seoul.errors import SeoulUnavailable

CACHE_DAYS = 7


class CachedTimetables:
    def __init__(self, store, client):
        self.store = store
        self.client = client

    async def stops(self, station_cd: str, week: int, inout: int) -> list[TrainStop]:
        rows = self._cached(station_cd, week, inout)
        if rows is None:
            try:
                rows = await self.client.station_timetable(station_cd, week, inout)
            except SeoulUnavailable:
                stale = self.store.get_timetable(station_cd, week, inout)  # 오래된 캐시라도 API 장애 땐 쓴다
                if stale is None:
                    raise
                return parse_station_timetable(stale)
            self.store.put_timetable(station_cd, week, inout, rows)
        return parse_station_timetable(rows)

    def _cached(self, cd: str, week: int, inout: int) -> list[dict] | None:
        r = self.store.db.execute(
            "SELECT rows, fetched_at FROM timetable_cache WHERE station_cd=? AND week_tag=? AND inout_tag=?", (cd, week, inout)
        ).fetchone()
        if not r:
            return None
        fetched = datetime.fromisoformat(r[1]) if r[1] else None
        if fetched is None or datetime.now(timezone.utc) - fetched > timedelta(days=CACHE_DAYS):
            return None
        return json.loads(r[0])


class StationDirectory:
    def __init__(self, client, timetables: CachedTimetables, store):
        self.client = client
        self.timetables = timetables
        self.store = store
        self._lines: dict[str, list[Station]] = {}
        self._coords: dict[str, tuple[float, float]] | None = None

    async def find(self, name: str) -> list[Station]:
        q = (name or "").strip()
        q = q[:-1] if q.endswith("역") and len(q) > 1 else q
        rows = await self.client.find_station(q)
        return [s for s in parse_line_stations(rows) if s.name == q]

    async def stations(self, line: str) -> list[Station]:
        """호선 역 목록. SQLite에도 저장해 재시작 직후 API가 안 돼도 쓴다."""
        if line not in self._lines:
            key = f"line:{line}"
            try:
                rows = await self.client.line_stations(line)
                self.store.kv_set(key, json.dumps(rows, ensure_ascii=False))
            except SeoulUnavailable:
                cached = self.store.kv_get(key)
                if cached is None:
                    raise
                rows = json.loads(cached)
            self._lines[line] = parse_line_stations(rows)
        return self._lines[line]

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
        week = 1  # 방향 판정은 평일 시간표로 충분
        board = {tag: await self.timetables.stops(board_cd, week, tag) for tag in (1, 2)}
        nxt = {tag: await self.timetables.stops(next_cd, week, tag) for tag in (1, 2)}
        return inout_from_timetables(board, nxt)
