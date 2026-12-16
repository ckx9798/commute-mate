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


# ---- 새 노선 1단계: KRIC 시간표, 지원 노선, 방향, 저장 전 후보 확인 ----
from commute_mate.kric import KricUnavailable  # noqa: E402

YATAP, IMAE, MORAN = "1854", "1860", "1853"  # 수인분당(코드 표의 서울시 STATION_CD)


class FakeKric:
    def __init__(self, rows=None):
        self.calls = []
        self.rows = rows or {}
        self.down = False

    async def station_timetable(self, op, ln, stin, day_cd):
        self.calls.append((op, ln, stin, day_cd))
        if self.down:
            raise KricUnavailable("30 등록되지 않은 서비스키")
        return self.rows.get((stin, day_cd), [])


def kr(no, arv, dpt):
    return {"trnNo": no, "arvTm": arv, "dptTm": dpt}


class NewLineClient(FakeClient):
    async def find_station(self, name):
        self.calls.append(("find", name))
        return {
            "야탑": [{"STATION_CD": YATAP, "STATION_NM": "야탑", "LINE_NUM": "수인분당선", "FR_CODE": "K226"}],
            "수원": [{"STATION_CD": "1712", "STATION_NM": "수원", "LINE_NUM": "01호선", "FR_CODE": "P155"},
                     {"STATION_CD": "1885", "STATION_NM": "수원", "LINE_NUM": "수인분당선", "FR_CODE": "K245"}],
            "홍대입구": [{"STATION_CD": "0239", "STATION_NM": "홍대입구", "LINE_NUM": "02호선", "FR_CODE": "239"},
                       {"STATION_CD": "1264", "STATION_NM": "홍대입구", "LINE_NUM": "경의선", "FR_CODE": "K314"}],
        }.get(name, [])

    async def line_stations(self, line):
        self.calls.append(("line", line))
        if line == "수인분당선":
            return [{"STATION_CD": c, "STATION_NM": n, "LINE_NUM": line, "FR_CODE": f} for c, n, f in ((MORAN, "모란", "K225"), (YATAP, "야탑", "K226"), (IMAE, "이매", "K227"))]
        if line == "우이신설경전철":
            return [{"STATION_CD": c, "STATION_NM": n, "LINE_NUM": line, "FR_CODE": f} for c, n, f in (("4706", "삼양", "946"), ("4707", "삼양사거리", "947"), ("4708", "솔샘", "948"))]
        return await super().line_stations(line)


def new_dir(kric=None):
    c, st0 = NewLineClient(), Store(":memory:")
    t = CachedTimetables(st0, c, kric=kric)
    return c, st0, t, StationDirectory(c, t, st0, kric_enabled=kric is not None)


async def test_kric_station_routes_to_kric_and_caches_both_directions():
    k = FakeKric({("K226", "8"): [kr("K6056", "080000", "080030"), kr("K6057", "080500", "080530")]})
    c, _, t, _ = new_dir(k)
    up = await t.stops(YATAP, 1, 1)
    down = await t.stops(YATAP, 1, 2)
    assert [s.train_no for s in up] == ["K6056", "K6057"] and up == down
    assert k.calls == [("KR", "K1", "K226", "8")] and not [x for x in c.calls if x[0] == "tt"]


async def test_kric_saturday_falls_back_to_holiday():
    k = FakeKric({("K226", "9"): [kr("K7001", "090000", "090030")]})
    _, _, t, _ = new_dir(k)
    assert [s.train_no for s in await t.stops(YATAP, 2, 1)] == ["K7001"]
    assert [x[3] for x in k.calls] == ["7", "9"]


async def test_kric_down_uses_stale_cache():
    k = FakeKric({("K226", "8"): [kr("K6056", "080000", "080030")]})
    _, st0, t, _ = new_dir(k)
    await t.stops(YATAP, 1, 1)
    st0.db.execute("UPDATE timetable_cache SET fetched_at='2026-01-01T00:00:00+00:00'")
    k.down = True
    assert [s.train_no for s in await t.stops(YATAP, 1, 1)] == ["K6056"]


async def test_kric_down_without_cache_raises():
    k = FakeKric()
    k.down = True
    _, _, t, _ = new_dir(k)
    with pytest.raises(KricUnavailable):
        await t.stops(YATAP, 1, 1)


async def test_seoul_station_untouched_by_kric():
    k = FakeKric()
    c, _, t, _ = new_dir(k)
    assert len(await t.stops("0234", 1, 1)) == 1
    assert k.calls == [] and ("tt", "0234", 1, 1) in c.calls


async def test_directory_without_kric_marks_new_lines_unsupported():
    _, _, _, d = new_dir(None)
    assert await d.find("야탑") == []
    assert await d.unsupported_lines("야탑역") == ["수인분당선"]


async def test_directory_with_kric_finds_new_line_station():
    _, _, _, d = new_dir(FakeKric())
    assert [(s.line, s.cd) for s in await d.find("야탑")] == [("수인분당선", YATAP)]
    assert await d.unsupported_lines("야탑") == []


async def test_unsupported_lines_lists_line1_letter_section_and_gyeongui():
    _, _, _, d = new_dir(FakeKric())
    assert [s.line for s in await d.find("수원")] == ["수인분당선"]
    assert await d.unsupported_lines("수원") == ["1호선"]
    assert await d.unsupported_lines("홍대입구") == []  # 경의중앙선은 2단계부터 KRIC 노선
    _, _, _, no_kric = new_dir(None)
    assert await no_kric.unsupported_lines("홍대입구") == ["경의중앙선"]


async def test_inout_for_kric_line_uses_order_and_up_end():
    _, _, t, d = new_dir(FakeKric())
    assert await d.inout("수인분당선", YATAP, IMAE) == 2  # 인천 쪽(코드 큰 쪽) = 하행
    assert await d.inout("수인분당선", YATAP, MORAN) == 1  # 청량리 쪽 = 상행
    assert await d.inout("우이신설경전철", "4707", "4708") == 1  # 우이신설은 신설동 쪽(코드 큰 쪽)이 상행


async def test_has_trains():
    k = FakeKric({("K226", "8"): [kr("K6056", "080000", "080030")], ("K227", "8"): [kr("K6056", "080230", "080300")]})
    c, _, _, d = new_dir(k)
    assert await d.has_trains("02호선", ["0234", "0233"]) is True and not [x for x in c.calls if x[0] == "tt"]
    assert await d.has_trains("수인분당선", [YATAP, IMAE]) is True
    assert await d.has_trains("수인분당선", [YATAP, MORAN]) is False
    k2 = FakeKric()
    k2.down = True
    _, _, _, d2 = new_dir(k2)
    assert await d2.has_trains("수인분당선", [YATAP, IMAE]) is None


async def test_has_trains_excludes_passing_train():
    # 최종 리뷰 C2: 야탑을 통과(출발 시각만)하는 K9는 저장 확인에서도 후보가 아니다. 앞 역 모란에 2분 전 같은 번호
    k = FakeKric({
        ("K225", "8"): [kr("K9", None, "075800")],
        ("K226", "8"): [kr("K9", None, "080000")],
        ("K227", "8"): [kr("K9", "080200", "080230")],
    })
    _, _, _, d = new_dir(k)
    assert await d.has_trains("수인분당선", [YATAP, IMAE]) is False


class SeoulStationClient(NewLineClient):
    async def find_station(self, name):
        self.calls.append(("find", name))
        return {
            "서울": [{"STATION_CD": "9005", "STATION_NM": "서울", "LINE_NUM": "GTX-A", "FR_CODE": "X106"}],
            "서울역": [{"STATION_CD": "0150", "STATION_NM": "서울역", "LINE_NUM": "01호선", "FR_CODE": "133"},
                      {"STATION_CD": "4201", "STATION_NM": "서울역", "LINE_NUM": "공항철도", "FR_CODE": "A01"},
                      {"STATION_CD": "1251", "STATION_NM": "서울역", "LINE_NUM": "경의선", "FR_CODE": "P313"}],
        }.get(name, [])


async def test_find_matches_names_with_or_without_station_suffix():
    # 최종 리뷰 I2: 서울시 자료는 공항철도·1·4호선이 '서울역', GTX-A가 '서울'. 서울시 검색은 이름이 정확히 같아야 나온다
    c, st0 = SeoulStationClient(), Store(":memory:")
    d = StationDirectory(c, CachedTimetables(st0, c, kric=FakeKric()), st0, kric_enabled=True)
    for q in ("서울역", "서울"):
        assert {s.line for s in await d.find(q)} == {"01호선", "공항철도", "GTX-A", "경의선"}
    assert await d.unsupported_lines("서울역") == []
