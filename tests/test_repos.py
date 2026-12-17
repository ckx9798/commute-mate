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
    assert {s.line for s in found} == {"01호선", "02호선", "02호선 신정지선"}  # 2단계: 신도림은 신정지선 갈림역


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
            "수원": [{"STATION_CD": "1713", "STATION_NM": "수원", "LINE_NUM": "01호선", "FR_CODE": "P155"},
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
    assert [s.line for s in await d.find("수원")] == ["01호선", "수인분당선"]  # 2단계: 1호선 경부선 구간 지원
    assert await d.unsupported_lines("수원") == []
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


# ---- 2단계: 갈라지는 노선(연결 데이터), 2호선 지선(별도 노선), 저장 확인, 캐시 보호 ----
from commute_mate.domain.lines import line_graph  # noqa: E402


def graph_rows(line: str, line_num: str | None = None) -> list[dict]:
    out, seen = [], set()
    for seg in line_graph()[line]["segments"]:
        for cd, name in seg:
            if cd not in seen:
                seen.add(cd)
                out.append({"STATION_CD": cd, "STATION_NM": name, "LINE_NUM": line_num or line, "FR_CODE": "?"})
    return out


def gcd(line: str, name: str) -> str:
    return next(r["STATION_CD"] for r in graph_rows(line) if r["STATION_NM"] == name)


class BranchClient(FakeClient):
    def __init__(self, tt=None):
        super().__init__()
        self.tt = tt or {}

    async def line_stations(self, line):
        self.calls.append(("line", line))
        if line == "02호선":  # 본선 두 역 + 두 지선(갈림역 신도림·성수는 본선 코드 그대로)
            rows = [{"STATION_CD": "0233", "STATION_NM": "대림", "LINE_NUM": line, "FR_CODE": "233"},
                    {"STATION_CD": "0234", "STATION_NM": "신도림", "LINE_NUM": line, "FR_CODE": "234"}]
            for v in ("02호선 성수지선", "02호선 신정지선"):
                rows += [r for r in graph_rows(v, "02호선") if r["STATION_CD"] not in {x["STATION_CD"] for x in rows}]
            return rows
        return graph_rows(line)

    async def station_timetable(self, cd, week, inout):
        self.calls.append(("tt", cd, week, inout))
        return self.tt.get((cd, inout), [])


def branch_dir(tt=None, kric=None):
    c, st0 = BranchClient(tt), Store(":memory:")
    t = CachedTimetables(st0, c, kric=kric)
    return c, st0, StationDirectory(c, t, st0, kric_enabled=kric is not None)


async def test_station_missing_from_line_graph_is_reported(caplog):
    # 리뷰 미룬 것: 서울시에 새 역이 생기면 연결 데이터를 다시 만들기 전까지 조용히 빠졌다. 로그와 dropped로 알린다
    class NewStationClient(BranchClient):
        async def line_stations(self, line):
            rows = await super().line_stations(line)
            return rows + [{"STATION_CD": "9998", "STATION_NM": "새역", "LINE_NUM": line, "FR_CODE": "P999"}] if line == "01호선" else rows

    c, st0 = NewStationClient(), Store(":memory:")
    d = StationDirectory(c, CachedTimetables(st0, c), st0)
    with caplog.at_level("WARNING"):
        names = [s.name for s in await d.stations("01호선")]
    assert "새역" not in names and d.dropped == {"01호선": ["새역(9998)"]}
    assert any("새역(9998)" in str(getattr(r, "stations", "")) for r in caplog.records)
    await d.stations("02호선")
    assert d.dropped == {"01호선": ["새역(9998)"]}  # 지선까지 다 받은 2호선은 빠진 역 없음


def test_parse_keeps_graph_codes_in_graph_order():
    from commute_mate.domain.stations import parse_line_stations
    rows = [{"STATION_CD": "1713", "STATION_NM": "수원", "LINE_NUM": "01호선", "FR_CODE": "P155"},
            {"STATION_CD": "9999", "STATION_NM": "없는역", "LINE_NUM": "01호선", "FR_CODE": "P999"},
            {"STATION_CD": "1919", "STATION_NM": "연천", "LINE_NUM": "01호선", "FR_CODE": "100-3"}]
    assert [s.name for s in parse_line_stations(rows)] == ["연천", "수원"]


def test_parse_adds_spur_line_station_for_junction_and_spur():
    from commute_mate.domain.stations import parse_line_stations
    rows = [{"STATION_CD": "0211", "STATION_NM": "성수", "LINE_NUM": "02호선", "FR_CODE": "211"},
            {"STATION_CD": "0244", "STATION_NM": "용답", "LINE_NUM": "02호선", "FR_CODE": "211-1"},
            {"STATION_CD": "0222", "STATION_NM": "강남", "LINE_NUM": "02호선", "FR_CODE": "222"}]
    got = {(s.cd, s.line) for s in parse_line_stations(rows)}
    assert got == {("0211", "02호선"), ("0211", "02호선 성수지선"), ("0244", "02호선 성수지선"), ("0222", "02호선")}


async def test_spur_line_stations_include_junction_and_share_fetch():
    c, _, d = branch_dir()
    spur = await d.stations("02호선 신정지선")
    main = await d.stations("02호선")
    assert [s.name for s in spur] == ["신도림", "도림천", "양천구청", "신정네거리", "까치산"]
    assert {s.line for s in spur} == {"02호선 신정지선"} and [s.name for s in main] == ["대림", "신도림"]
    assert [x for x in c.calls if x[0] == "line"] == [("line", "02호선")]


async def test_line_map_for_branch_line():
    _, _, d = branch_dir()
    m = await d.line_map("01호선")
    assert [s.name for s in m.neighbors(gcd("01호선", "구로"))] == ["신도림", "구일", "가산디지털단지"]


async def test_inout_kric_branch_line_by_up_ends():
    _, _, d = branch_dir(kric=FakeKric())
    g = lambda n: gcd("경의선", n)  # noqa: E731
    assert await d.inout("경의선", g("가좌"), g("디지털미디어시티")) == 1  # 문산 쪽 = 상행
    assert await d.inout("경의선", g("가좌"), g("신촌")) == 2  # 서울역 갈래 = 하행(12/16 실시간: 문산→서울 updnLine 1)
    assert await d.inout("경의선", g("가좌"), g("홍대입구")) == 2  # 용산·덕소 쪽 = 하행
    assert await d.inout("경의선", g("서울역"), g("신촌")) == 1
    assert await d.inout("경의선", g("가좌"), g("서강대")) is None  # 이웃이 아님
    c = lambda n: gcd("경춘선", n)  # noqa: E731
    assert await d.inout("경춘선", c("상봉"), c("광운대")) == 1
    assert await d.inout("경춘선", c("상봉"), c("중랑")) == 1
    assert await d.inout("경춘선", c("상봉"), c("망우")) == 2


def tt_row(no, arr, dep):
    return {"TRAIN_NO": no, "ARRIVETIME": arr, "LEFTTIME": dep}


async def test_has_trains_seoul_branch_line_no_through_train():
    bp, sw = gcd("01호선", "부평"), gcd("01호선", "수원")
    _, _, d = branch_dir({(bp, 1): [tt_row("K100", "08:00:00", "08:00:30")], (sw, 1): [tt_row("K200", "08:40:00", "08:40:30")]})
    m = await d.line_map("01호선")  # 부평 → 구로 → 수원은 실제 운행 경로가 아니라 온보딩이 만들지 않지만, 확인도 막는다
    path = [s.cd for s in m.path(bp, gcd("01호선", "부개"), gcd("01호선", "구로"))] + [s.cd for s in m.path(gcd("01호선", "구로"), gcd("01호선", "가산디지털단지"), sw)][1:]
    assert await d.has_trains("01호선", path, inout=1) is False
    _, _, d2 = branch_dir({(bp, 1): [tt_row("K100", "08:00:00", "08:00:30")], (sw, 1): [tt_row("K100", "08:40:00", "08:40:30")]})
    assert await d2.has_trains("01호선", path, inout=1) is True


async def test_has_trains_empty_timetable_is_unknown():
    # 12/16 16:50 서울시 1호선 시간표가 전 역 0건(장애). 열차 없음이 아니라 모름(잠시 뒤 다시)
    _, _, d = branch_dir()
    assert await d.has_trains("01호선", [gcd("01호선", "서울역"), gcd("01호선", "남영"), gcd("01호선", "수원")], inout=2) is None


class SeqClient(FakeClient):
    def __init__(self, answers):
        super().__init__()
        self.answers = list(answers)

    async def station_timetable(self, cd, week, inout):
        self.calls.append(("tt", cd, week, inout))
        return self.answers.pop(0)


def expire(store, days=10):
    """캐시를 만료시킨다(CACHE_DAYS 7일 넘김). 30일 안이면 빈 응답 때 예전 것을 쓴다."""
    from datetime import datetime, timedelta, timezone
    store.db.execute("UPDATE timetable_cache SET fetched_at=?", ((datetime.now(timezone.utc) - timedelta(days=days)).isoformat(),))


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


async def test_empty_answer_keeps_old_cache():
    c, st = SeqClient([[tt_row("A", "08:00:00", "08:00:30")], []]), Store(":memory:")
    repo = CachedTimetables(st, c)
    assert [s.train_no for s in await repo.stops("0234", 1, 1)] == ["A"]
    expire(st)
    assert [s.train_no for s in await repo.stops("0234", 1, 1)] == ["A"]
    assert st.get_timetable("0234", 1, 1) == [tt_row("A", "08:00:00", "08:00:30")]


async def test_empty_answer_backs_off_before_asking_again():
    # 리뷰 미룬 것: 장애 동안 stops()마다 API를 다시 불렀다. 빈 응답 뒤 30분은 예전 캐시로 답하고 부르지 않는다
    clock = Clock()
    c, st = SeqClient([[tt_row("A", "08:00:00", "08:00:30")], [], [tt_row("B", "08:05:00", "08:05:30")]]), Store(":memory:")
    repo = CachedTimetables(st, c, now=clock)
    await repo.stops("0234", 1, 1)
    expire(st)
    assert [s.train_no for s in await repo.stops("0234", 1, 1)] == ["A"]
    assert [s.train_no for s in await repo.stops("0234", 1, 1)] == ["A"] and len(c.calls) == 2
    clock.t += 30 * 60 + 1
    assert [s.train_no for s in await repo.stops("0234", 1, 1)] == ["B"] and len(c.calls) == 3
    assert st.get_timetable("0234", 1, 1) == [tt_row("B", "08:05:00", "08:05:30")]


async def test_empty_answer_replaces_cache_older_than_30_days():
    # 리뷰 미룬 것: 정말 빈 시간표가 된 역이 예전 시간표를 끝없이 쓰던 것. 30일 넘게 묵은 캐시는 빈 응답으로 바꾼다
    c, st = SeqClient([[tt_row("A", "08:00:00", "08:00:30")], []]), Store(":memory:")
    repo = CachedTimetables(st, c)
    await repo.stops("0234", 1, 1)
    expire(st, days=31)
    assert await repo.stops("0234", 1, 1) == [] and st.get_timetable("0234", 1, 1) is None


async def test_kric_empty_answer_backs_off_before_asking_again():
    clock = Clock()
    k = FakeKric({("K226", "8"): [kr("K6056", "080000", "080030")]})
    c, st0 = NewLineClient(), Store(":memory:")
    t = CachedTimetables(st0, c, kric=k, now=clock)
    await t.stops(YATAP, 1, 1)
    expire(st0)
    k.rows = {}
    assert [s.train_no for s in await t.stops(YATAP, 1, 1)] == ["K6056"]
    n = len(k.calls)
    assert [s.train_no for s in await t.stops(YATAP, 1, 2)] == ["K6056"] and len(k.calls) == n


async def test_empty_answer_without_cache_is_not_stored():
    # 빈 응답을 7일 캐시하면 장애가 풀려도 일주일 동안 비어 있다(12/16 1호선 장애 중 처음 받은 역). 저장하지 않고 30분 뒤 다시
    clock = Clock()
    c, st = SeqClient([[], [tt_row("A", "08:00:00", "08:00:30")]]), Store(":memory:")
    repo = CachedTimetables(st, c, now=clock)
    assert await repo.stops("0234", 1, 1) == [] and st.get_timetable("0234", 1, 1) is None
    assert await repo.stops("0234", 1, 1) == [] and len(c.calls) == 1
    clock.t += 30 * 60 + 1
    assert [s.train_no for s in await repo.stops("0234", 1, 1)] == ["A"]


async def test_stored_empty_timetable_is_asked_again():
    # 예전 코드는 빈 응답도 7일 저장했다(운영 DB에 남아 있을 수 있음). 빈 캐시는 없는 것으로 보고 다시 묻는다
    c, st = SeqClient([[tt_row("A", "08:00:00", "08:00:30")]]), Store(":memory:")
    st.put_timetable("0234", 1, 1, [])
    assert [s.train_no for s in await CachedTimetables(st, c).stops("0234", 1, 1)] == ["A"] and len(c.calls) == 1


# ---- 서울시 1호선 시간표가 빈 응답일 때 KRIC 1호선으로 대신(12/17, data/kric_fallback.csv) ----
BUPYEONG = "1806"  # kric_fallback.csv: KR 1 152


async def test_line1_empty_answer_falls_back_to_kric_split_by_parity():
    # KRIC 1호선 번호는 서울시 시간표와 같은 형식이고 홀짝이 방향: 짝수 상행(inout 1), 홀수 하행(inout 2)
    k = FakeKric({("152", "8"): [kr("K1202", "080000", "080030"), kr("K1201", "080500", "080530"), kr("K1204", "", "003000")]})
    c, st = SeqClient([[], []]), Store(":memory:")
    repo = CachedTimetables(st, c, kric=k)
    up = await repo.stops(BUPYEONG, 1, 1)
    assert [(s.train_no, s.arr, s.dep) for s in up] == [("K1202", 8 * 3600, 8 * 3600 + 30), ("K1204", None, 24 * 3600 + 1800)]
    assert [s.train_no for s in await repo.stops(BUPYEONG, 1, 2)] == ["K1201"]
    assert st.get_timetable(BUPYEONG, 1, 1)[0] == {"TRAIN_NO": "K1202", "ARRIVETIME": "08:00:00", "LEFTTIME": "08:00:30"}
    assert k.calls[0] == ("KR", "1", "152", "8")


async def test_seoul_stale_cache_preferred_over_kric_fallback():
    # 반목표: 이미 저장된 경로(부평 → 소사)는 서울시 캐시가 30일 안이면 그대로 쓴다
    k = FakeKric({("152", "8"): [kr("K1202", "080000", "080030")]})
    c, st = SeqClient([[tt_row("A", "08:00:00", "08:00:30")], []]), Store(":memory:")
    repo = CachedTimetables(st, c, kric=k)
    await repo.stops(BUPYEONG, 1, 1)
    expire(st)
    assert [s.train_no for s in await repo.stops(BUPYEONG, 1, 1)] == ["A"] and k.calls == []


async def test_kric_fallback_down_is_unavailable():
    from commute_mate.seoul.errors import SeoulUnavailable
    k = FakeKric()
    k.down = True
    repo = CachedTimetables(Store(":memory:"), SeqClient([[]]), kric=k)
    with pytest.raises(SeoulUnavailable):
        await repo.stops(BUPYEONG, 1, 1)


async def test_no_kric_fallback_for_other_lines_or_without_key():
    k = FakeKric({("152", "8"): [kr("K1202", "080000", "080030")]})
    assert await CachedTimetables(Store(":memory:"), SeqClient([[]]), kric=k).stops("0234", 1, 1) == [] and k.calls == []
    assert await CachedTimetables(Store(":memory:"), SeqClient([[]])).stops(BUPYEONG, 1, 1) == []


async def test_kric_empty_answer_keeps_old_cache():
    k = FakeKric({("K226", "8"): [kr("K6056", "080000", "080030")]})
    _, st0, t, _ = new_dir(k)
    await t.stops(YATAP, 1, 1)
    expire(st0)
    k.rows = {}
    assert [s.train_no for s in await t.stops(YATAP, 1, 1)] == ["K6056"]


async def test_has_trains_branch_edge_limits():
    # 광명 셔틀: 신도림 → 광명 5정거장에 1050초(12/16 KRIC K7001). 정거장당 180초면 거절됐다
    names = ["신도림", "구로", "가산디지털단지", "독산", "금천구청", "광명"]
    path = [gcd("01호선", n) for n in names]
    _, _, d = branch_dir({(path[0], 2): [tt_row("K7001", "05:33:00", "05:33:30")], (path[-1], 2): [tt_row("K7001", "05:51:00", "05:51:30")]})
    assert await d.has_trains("01호선", path, inout=2) is True



async def test_inout_branch_kric_lines_review_cases():
    # 최종 리뷰 I1: 경춘 청량리·회기·중랑·광운대에서 춘천 쪽, 경의 문산 북쪽
    _, _, d = branch_dir(kric=FakeKric())
    c = lambda n: gcd("경춘선", n)  # noqa: E731
    for a, b, want in [("청량리", "회기", 2), ("회기", "중랑", 2), ("중랑", "상봉", 2), ("광운대", "상봉", 2), ("회기", "청량리", 1), ("상봉", "광운대", 1)]:
        assert await d.inout("경춘선", c(a), c(b)) == want, (a, b)
    g = lambda n: gcd("경의선", n)  # noqa: E731
    for a, b, want in [("문산", "운천", 1), ("운천", "문산", 2), ("파주", "문산", 1), ("운천", "임진강", 1)]:
        assert await d.inout("경의선", g(a), g(b)) == want, (a, b)


async def test_inout_every_adjacent_pair_on_branch_kric_lines_is_decided():
    # 이웃한 두 역이면 방향이 늘 정해지고, 반대로 가면 반대 태그
    _, _, d = branch_dir(kric=FakeKric())
    for line in ("경의선", "경춘선"):
        m = await d.line_map(line)
        for s in m.stations:
            for n in m.neighbors(s.cd):
                a, b = await d.inout(line, s.cd, n.cd), await d.inout(line, n.cd, s.cd)
                assert {a, b} == {1, 2}, (line, s.name, n.name, a, b)
