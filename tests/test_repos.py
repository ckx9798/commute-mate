import pytest

from commute_mate.seoul.repos import CachedTimetables, StationDirectory
from commute_mate.store import Store


class FakeClient:
    def __init__(self):
        self.calls = []

    async def station_timetable(self, cd, week, inout):
        self.calls.append(("tt", cd, week, inout))
        if cd == "0234":  # 신도림: 방향 1은 08:00 출발, 방향 2는 08:10 출발
            return [{"TRAIN_NO": "A", "ARRIVETIME": "08:00:00", "LEFTTIME": "08:00:30"}] if inout == 1 else [{"TRAIN_NO": "B", "ARRIVETIME": "08:10:00", "LEFTTIME": "08:10:30"}]
        if cd == "0233":  # 대림: A는 신도림 다음(08:02), B는 신도림 이전(08:08)
            return [{"TRAIN_NO": "A", "ARRIVETIME": "08:02:00", "LEFTTIME": "08:02:30"}] if inout == 1 else [{"TRAIN_NO": "B", "ARRIVETIME": "08:08:00", "LEFTTIME": "08:08:30"}]
        return []

    async def find_station(self, name):
        self.calls.append(("find", name))
        return [
            {"STATION_CD": "1007", "STATION_NM": "신도림", "LINE_NUM": "01호선", "FR_CODE": "140"},
            {"STATION_CD": "0234", "STATION_NM": "신도림", "LINE_NUM": "02호선", "FR_CODE": "234"},
        ] if name == "신도림" else []

    async def station_coords(self):
        self.calls.append(("coords",))
        return [{"BLDN_ID": "0234", "BLDN_NM": "신도림", "ROUTE": "2호선", "LAT": "37.508961", "LOT": "126.891084"}]

    async def line_stations(self, line):
        self.calls.append(("line", line))
        return [{"STATION_CD": "0233", "STATION_NM": "대림", "LINE_NUM": line, "FR_CODE": "233"},
                {"STATION_CD": "0234", "STATION_NM": "신도림", "LINE_NUM": line, "FR_CODE": "234"},
                {"STATION_CD": "0244", "STATION_NM": "용답", "LINE_NUM": line, "FR_CODE": "211-1"}]


async def test_timetable_cached_in_store():
    c, st = FakeClient(), Store(":memory:")
    repo = CachedTimetables(st, c)
    a = await repo.stops("0234", 1, 1)
    b = await repo.stops("0234", 1, 1)
    assert a == b and len(a) == 1 and sum(1 for x in c.calls if x[0] == "tt") == 1


async def test_find_strips_suffix_and_returns_lines():
    st0 = Store(":memory:")
    d = StationDirectory(FakeClient(), CachedTimetables(st0, FakeClient()), st0)
    found = await d.find("신도림역")
    assert {s.line for s in found} == {"01호선", "02호선"}


async def test_line_stations_main_line_only_and_cached():
    c, st0 = FakeClient(), Store(":memory:")
    d = StationDirectory(c, CachedTimetables(st0, c), st0)
    s1 = await d.stations("02호선")
    await d.stations("02호선")
    assert [s.name for s in s1] == ["대림", "신도림"] and sum(1 for x in c.calls if x[0] == "line") == 1


async def test_inout_from_adjacent_timetables():
    c, st0 = FakeClient(), Store(":memory:")
    d = StationDirectory(c, CachedTimetables(st0, c), st0)
    assert await d.inout("02호선", "0234", "0233") == 1


class FlakyClient(FakeClient):
    def __init__(self):
        super().__init__()
        self.down = False

    async def station_timetable(self, cd, week, inout):
        if self.down:
            from commute_mate.seoul.errors import SeoulUnavailable
            raise SeoulUnavailable("ERROR-500")
        return await super().station_timetable(cd, week, inout)

    async def line_stations(self, line):
        if self.down:
            from commute_mate.seoul.errors import SeoulUnavailable
            raise SeoulUnavailable("ERROR-500")
        return await super().line_stations(line)

    async def station_coords(self):
        if self.down:
            from commute_mate.seoul.errors import SeoulUnavailable
            raise SeoulUnavailable("ERROR-500")
        return await super().station_coords()


async def test_stale_timetable_cache_used_when_api_down():
    c, st = FlakyClient(), Store(":memory:")
    repo = CachedTimetables(st, c)
    await repo.stops("0234", 1, 1)
    st.db.execute("UPDATE timetable_cache SET fetched_at='2020-01-01T00:00:00+00:00'")
    c.down = True
    assert len(await repo.stops("0234", 1, 1)) == 1


async def test_line_stations_survive_restart_when_api_down():
    c, st = FlakyClient(), Store(":memory:")
    await StationDirectory(c, CachedTimetables(st, c), st).stations("02호선")
    c.down = True
    fresh = StationDirectory(c, CachedTimetables(st, c), st)  # 재시작: 메모리 캐시 없음
    assert [s.name for s in await fresh.stations("02호선")] == ["대림", "신도림"]


async def test_station_coords_fetched_once():
    c, st = FakeClient(), Store(":memory:")
    d = StationDirectory(c, CachedTimetables(st, c), st)
    assert await d.coords("0234") == (37.508961, 126.891084)
    assert await d.coords("9999") is None  # 좌표 데이터에 없는 역
    assert sum(1 for x in c.calls if x[0] == "coords") == 1


async def test_station_coords_survive_restart_when_api_down():
    c, st = FlakyClient(), Store(":memory:")
    await StationDirectory(c, CachedTimetables(st, c), st).coords("0234")
    c.down = True
    fresh = StationDirectory(c, CachedTimetables(st, c), st)
    assert await fresh.coords("0234") == (37.508961, 126.891084)


async def test_station_coords_unavailable_without_cache():
    from commute_mate.seoul.errors import SeoulUnavailable

    c, st = FlakyClient(), Store(":memory:")
    c.down = True
    with pytest.raises(SeoulUnavailable):
        await StationDirectory(c, CachedTimetables(st, c), st).coords("0234")
