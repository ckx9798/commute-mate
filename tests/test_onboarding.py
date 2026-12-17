import pytest

from commute_mate.domain.onboarding import (
    MAX_HOME_M,
    home_distance,
    inout_from_timetables,
    parse_depart_time,
    parse_distance,
    parse_two_minutes,
    parse_weekdays,
    walk_run_from_distance,
)
from commute_mate.domain.stations import Station
from commute_mate.domain.timetable import TrainStop
from commute_mate.onboarding import Onboarding, Reply
from commute_mate.seoul.errors import SeoulUnavailable


@pytest.mark.parametrize("text,expected", [("8:10", "08:10"), ("08:10", "08:10"), ("8시 10분", "08:10"), ("8시", "08:00"), ("7:5", None), ("25:00", None), ("아침", None)])
def test_parse_depart_time(text, expected):
    assert parse_depart_time(text) == expected


@pytest.mark.parametrize("text,expected", [("650", 650), ("650m", 650), ("1km", 1000), ("0.8km", 800), ("1.2 km", 1200), ("멀어요", None), ("0", None)])
def test_parse_distance(text, expected):
    assert parse_distance(text) == expected


def test_walk_run_from_distance():
    # 600m: 걷기 600/72분 = 500초 + 승강장 120 = 620, 뛰기 600/150분 = 240초 + 90 = 330
    assert walk_run_from_distance(600) == (620, 330)


def test_home_distance_is_straight_line_times_detour():
    # 위도 0.0045° ≈ 500m. 걷는 길은 직선의 1.3배로 어림하고 둘 다 10m 단위
    assert home_distance((37.606448, 127.041518), (37.601948, 127.041518)) == (500, 650)
    # 경도 0.001°는 위도 37.6°에서 약 88m
    assert home_distance((37.6, 127.001), (37.6, 127.0)) == (90, 110)


def test_max_home_distance_matches_typed_limit():
    assert parse_distance(f"{MAX_HOME_M}m") == MAX_HOME_M and parse_distance(f"{MAX_HOME_M + 1}m") is None


def test_parse_two_minutes():
    assert parse_two_minutes("8 5") == (480, 300)
    assert parse_two_minutes("8분 5분") == (480, 300)
    assert parse_two_minutes("5 8") is None  # 뛰는 게 더 오래 걸릴 수 없다
    assert parse_two_minutes("8") is None


def test_parse_weekdays():
    assert parse_weekdays("월화수목금") == [0, 1, 2, 3, 4]
    assert parse_weekdays("월 수 금") == [0, 2, 4]
    assert parse_weekdays("없음") is None


def H(h, m):
    return h * 3600 + m * 60


def test_inout_from_timetables_picks_tag_where_next_comes_after_board():
    board = {1: [TrainStop("A", H(8, 0), H(8, 0) + 30)], 2: [TrainStop("B", H(8, 0), H(8, 0) + 30)]}
    nxt = {1: [TrainStop("A", H(8, 2), H(8, 2) + 30)], 2: [TrainStop("B", H(7, 58), H(7, 58) + 30)]}
    assert inout_from_timetables(board, nxt) == 1


def test_inout_none_when_no_common_train():
    assert inout_from_timetables({1: [], 2: []}, {1: [], 2: []}) is None


# ---- 대화 흐름 ----

LINE2 = [Station(f"0{fr}", n, str(fr), "02호선") for fr, n in [(232, "구로디지털단지"), (233, "대림"), (234, "신도림"), (235, "문래")]]
LINE1 = [Station("1006", "영등포", "139", "01호선"), Station("1007", "신도림", "140", "01호선"), Station("1701", "구로", "141", "01호선")]  # 실제 STATION_CD(1호선은 연결 데이터 노선)
LINE7 = [Station(f"2{fr}", n, str(fr), "07호선") for fr, n in [(741, "대림"), (742, "남구로"), (743, "가산디지털단지")]]


class FakeDirectory:
    def __init__(self):
        self.inout_calls = []
        self.coord_map = {"0234": (37.508961, 126.891084)}  # 신도림
        self.coords_down = False

    async def find(self, name):
        q = name.strip().removesuffix("역")
        return [s for s in LINE1 + LINE2 + LINE7 if s.name == q]

    async def stations(self, line):
        return {"02호선": LINE2, "01호선": LINE1, "07호선": LINE7}[line]

    async def inout(self, line, board_cd, next_cd):
        self.inout_calls.append((line, board_cd, next_cd))
        return 1

    async def coords(self, cd):
        if self.coords_down:
            raise SeoulUnavailable("ERROR-500")
        return self.coord_map.get(cd)

    async def unsupported_lines(self, name):
        return getattr(self, "unsupported", {}).get(name.strip().removesuffix("역"), [])

    async def has_trains(self, line, path_cds, inout=0):
        return getattr(self, "trains", True)


async def run(steps):
    ob = Onboarding(FakeDirectory())
    draft = ob.start()
    reply = None
    route = None
    for inp in steps:
        draft, reply, route = await ob.handle(draft, inp)
    return draft, reply, route


async def test_full_happy_path_on_line2():
    _, reply, route = await run([
        "신도림", "line:02호선", "dir:0233", "구로디지털단지", "dist:600", "times:ok", "8:10", "days:weekdays", "base:3-5", "save",
    ])
    assert route["board_cd"] == "0234" and route["next_cd"] == "0233" and route["alight_cd"] == "0232"
    assert route["line"] == "02호선" and route["inout_tag"] == 1 and route["updn_line"] == "0"
    assert route["walk_s"] == 620 and route["run_s"] == 330 and route["depart_time"] == "08:10"
    assert route["weekdays"] == [0, 1, 2, 3, 4] and route["baseline"] == "3-5"
    assert [s["cd"] for s in route["stations"]] == ["0234", "0233", "0232"]


async def test_unknown_station_asks_again():
    draft, reply, _ = await run(["없는역"])
    assert draft["step"] == "board" and "찾지 못했어요" in reply.text


async def test_single_line_station_skips_line_question():
    draft, reply, _ = await run(["구로"])  # 1호선만, 테스트 목록의 끝 역(순환 아님)
    assert draft["step"] == "direction"
    assert {b[1] for row in reply.buttons for b in row} == {"dir:1007"}


async def test_alight_far_side_of_loop_is_rejected():
    # 순환선에서 고른 방향으로 반 바퀴 넘게 돌아야 하면 반대 방향을 고르라고 한다
    draft, reply, _ = await run(["신도림", "line:02호선", "dir:0233", "문래"])
    assert draft["step"] == "alight" and "방향" in reply.text


async def test_alight_on_other_line_is_rejected():
    draft, reply, _ = await run(["신도림", "line:02호선", "dir:0233", "구로"])
    assert draft["step"] == "alight" and "2호선" in reply.text


async def test_custom_times():
    _, _, route = await run([
        "신도림", "line:02호선", "dir:0233", "대림", "dist:600", "times:edit", "9 6", "8:10", "days:weekdays", "base:0", "save",
    ])
    assert route["walk_s"] == 540 and route["run_s"] == 360


async def test_restart_from_summary():
    draft, reply, route = await run([
        "신도림", "line:02호선", "dir:0233", "대림", "dist:600", "times:ok", "8:10", "days:weekdays", "base:0", "restart",
    ])
    assert route is None and draft["step"] == "board"


async def test_unexpected_input_repeats_question():
    draft, reply, _ = await run(["신도림", "아무말"])
    assert draft["step"] == "line" and isinstance(reply, Reply)


# ---- 환승 ----

XFER = ["신도림", "line:02호선", "dir:0233", "가산디지털단지"]


async def test_typo_alight_is_not_called_other_line():
    draft, reply, _ = await run(["신도림", "line:02호선", "dir:0233", "가산디지털단"])
    assert draft["step"] == "alight" and "찾지 못했어요" in reply.text and "갈아타" not in reply.text


async def test_other_line_alight_offers_transfer_stations():
    draft, reply, _ = await run(XFER)
    assert draft["step"] == "transfer"
    assert "가산디지털단지까지는 갈아타야" in reply.text
    labels = [label for row in reply.buttons for label, _ in row]
    assert labels == ["대림에서 7호선 (1+2정거장)"]


async def test_transfer_route_is_saved_with_second_leg():
    _, reply, route = await run(XFER + ["xfer:0", "dist:600", "times:ok", "8:10", "days:weekdays", "base:0", "save"])
    assert route["line"] == "02호선" and route["alight_cd"] == "0233"
    assert [s["name"] for s in route["stations"]] == ["신도림", "대림"]
    leg2 = route["leg2"]
    assert leg2["line"] == "07호선" and leg2["board_cd"] == "2741" and leg2["next_cd"] == "2742" and leg2["alight_cd"] == "2743"
    assert [s["name"] for s in leg2["stations"]] == ["대림", "남구로", "가산디지털단지"]
    assert leg2["inout_tag"] == 1 and leg2["updn_line"] == "0"
    # 대림 2→7호선: 데이터 230초 + 60초. 픽스처 2호선은 네 역뿐이라(순환 반 바퀴 = 2역) 빠른 환승은 못 찾는다
    assert leg2["transfer_s"] == 290 and leg2["xfer_src"] == "data" and "fast_xfer" not in leg2


async def test_transfer_time_is_not_asked_when_data_has_it():
    draft, reply, _ = await run(XFER + ["xfer:0"])
    assert draft["step"] == "distance"


async def test_summary_shows_fast_transfer(monkeypatch):
    monkeypatch.setattr("commute_mate.onboarding.fast_transfer", lambda *a: "1-1")
    _, reply, _ = await run(XFER + ["xfer:0", "dist:600", "times:ok", "8:10", "days:weekdays", "base:0"])
    assert "(약 5분, 공개 데이터 기준 · 빠른 환승 1-1)" in reply.text


async def test_transfer_shows_in_summary_and_checks_both_directions():
    ob = Onboarding(FakeDirectory())
    d = ob.start()
    for inp in XFER + ["xfer:0", "dist:600", "times:ok", "8:10", "days:weekdays"]:
        d, reply, _ = await ob.handle(d, inp)
    d, reply, _ = await ob.handle(d, "base:0")
    assert "대림에서 7호선 갈아타기 (약 5분, 공개 데이터 기준) → 가산디지털단지 (남구로 방면, 2정거장)" in reply.text
    await ob.handle(d, "save")
    assert ob.dir.inout_calls == [("02호선", "0234", "0233"), ("07호선", "2741", "2742")]


async def test_transfer_minutes_typed(monkeypatch):
    monkeypatch.setattr("commute_mate.onboarding.transfer_seconds", lambda *a: None)  # 데이터에 없을 때만 묻는다
    draft, reply, _ = await run(XFER + ["xfer:0", "4분"])
    assert draft["step"] == "distance" and draft["leg2"]["transfer_s"] == 240 and draft["leg2"]["xfer_src"] == "user"
    draft, reply, _ = await run(XFER + ["xfer:0", "많이"])
    assert draft["step"] == "transfer_time"


async def test_transfer_station_behind_chosen_direction_asks_direction_again():
    draft, reply, _ = await run(["신도림", "line:02호선", "dir:0235", "가산디지털단지"])
    assert draft["step"] == "alight" and "방향" in reply.text


async def test_typing_another_station_at_transfer_step_restarts_alight():
    draft, _, _ = await run(XFER + ["대림"])
    assert draft["step"] == "distance" and "leg2" not in draft and draft["alight_cd"] == "0233"


async def test_transfer_options_skip_line_whose_station_list_fails():
    from commute_mate.seoul.errors import SeoulUnavailable

    class Flaky(FakeDirectory):
        async def find(self, name):
            found = await super().find(name)
            return found + [Station("K999", name.removesuffix("역"), "999", "경의선")] if found else found

        async def stations(self, line):
            if line == "경의선":
                raise SeoulUnavailable("ERROR-500")
            return await super().stations(line)

    ob = Onboarding(Flaky())
    d = ob.start()
    for inp in XFER:
        d, reply, _ = await ob.handle(d, inp)
    assert d["step"] == "transfer" and [l for row in reply.buttons for l, _ in row] == ["대림에서 7호선 (1+2정거장)"]


async def test_transfer_lookup_error_surfaces_when_every_line_fails():
    from commute_mate.seoul.errors import SeoulUnavailable

    class Down(FakeDirectory):
        async def stations(self, line):
            if line != "02호선":
                raise SeoulUnavailable("ERROR-500")
            return await super().stations(line)

    ob = Onboarding(Down())
    d = ob.start()
    for inp in XFER[:-1]:
        d, _, _ = await ob.handle(d, inp)
    with pytest.raises(SeoulUnavailable):
        await ob.handle(d, XFER[-1])


# ---- 거리를 위치로 ----

DIST_STEPS = ["신도림", "line:02호선", "dir:0233", "구로디지털단지"]
NEAR = (37.508961 + 0.0045, 126.891084)  # 신도림역에서 직선 500m
FAR = (37.55, 126.95)  # 신도림역에서 직선 약 6.9km


def _data(reply):
    return [d for row in reply.buttons for _, d in row]


async def test_distance_prompt_offers_location_button():
    draft, reply, _ = await run(DIST_STEPS)
    assert draft["step"] == "distance"
    assert "dist:loc" in _data(reply) and "dist:800" in _data(reply)
    assert not reply.ask_location


async def test_location_button_asks_for_location():
    draft, reply, _ = await run(DIST_STEPS + ["dist:loc"])
    assert draft["step"] == "distance_loc" and reply.ask_location and not reply.buttons


async def test_location_sets_distance_and_closes_keyboard():
    draft, _, _ = await run(DIST_STEPS + ["dist:loc"])
    draft, reply, route = await Onboarding(FakeDirectory()).location(draft, *NEAR)
    assert route is None
    assert draft["step"] == "confirm_times" and draft["distance_m"] == 650
    assert (draft["walk_s"], draft["run_s"]) == walk_run_from_distance(650)
    assert reply.close_kb == "📍 집 → 신도림역 약 650m로 잡았어요. (직선 500m, 걷는 길은 어림)"
    assert _data(reply) == ["times:ok", "times:edit"] and not reply.ask_location


async def test_location_sent_at_distance_step_without_button():
    draft, _, _ = await run(DIST_STEPS)  # 📎로 바로 보낸 위치
    draft, reply, _ = await Onboarding(FakeDirectory()).location(draft, *NEAR)
    assert draft["step"] == "confirm_times" and draft["distance_m"] == 650


async def test_far_location_is_not_used():
    draft, _, _ = await run(DIST_STEPS + ["dist:loc"])
    draft, reply, _ = await Onboarding(FakeDirectory()).location(draft, *FAR)
    assert draft["step"] == "distance_loc" and "distance_m" not in draft
    assert reply.ask_location
    assert reply.text == "신도림역에서 약 6.9km 떨어진 곳이에요. 집에서 다시 눌러 주세요. 거리를 직접 보내도 돼요."


async def test_cancel_location_goes_back_to_distance_buttons():
    draft, reply, _ = await run(DIST_STEPS + ["dist:loc", "취소"])
    assert draft["step"] == "distance" and reply.close_kb and not reply.ask_location
    assert "dist:800" in _data(reply)


async def test_typed_distance_while_waiting_for_location():
    draft, reply, _ = await run(DIST_STEPS + ["dist:loc", "700m"])
    assert draft["step"] == "confirm_times" and draft["distance_m"] == 700 and reply.close_kb


async def test_distance_button_while_waiting_for_location():
    draft, reply, _ = await run(DIST_STEPS + ["dist:loc", "dist:800"])
    assert draft["step"] == "confirm_times" and draft["distance_m"] == 800 and reply.close_kb


async def test_unreadable_text_while_waiting_keeps_location_keyboard():
    draft, reply, _ = await run(DIST_STEPS + ["dist:loc", "몰라요"])
    assert draft["step"] == "distance_loc" and reply.ask_location


async def test_station_without_coords_falls_back_to_distance_buttons():
    d = FakeDirectory()
    d.coord_map = {}
    draft, _, _ = await run(DIST_STEPS + ["dist:loc"])
    draft, reply, _ = await Onboarding(d).location(draft, *NEAR)
    assert draft["step"] == "distance" and reply.close_kb and "dist:800" in _data(reply)


async def test_coords_api_down_asks_again():
    d = FakeDirectory()
    d.coords_down = True
    draft, _, _ = await run(DIST_STEPS + ["dist:loc"])
    draft, reply, _ = await Onboarding(d).location(draft, *NEAR)
    assert draft["step"] == "distance_loc" and reply.ask_location


async def test_location_outside_distance_steps_changes_nothing():
    draft, _, _ = await run(["신도림"])
    after, reply, route = await Onboarding(FakeDirectory()).location(draft, *NEAR)
    assert after == draft and route is None and not reply.close_kb



# ---- 새 노선 1단계: 미지원 노선 안내, 저장 전 후보 확인, 노선 안내 이름 ----
async def run_with(directory, steps):
    ob = Onboarding(directory)
    draft, reply, route = ob.start(), None, None
    for inp in steps:
        draft, reply, route = await ob.handle(draft, inp)
    return draft, reply, route


async def test_new_line_station_without_kric_says_unsupported():
    d = FakeDirectory()
    d.unsupported = {"수원": ["1호선"]}
    _, reply, _ = await run_with(d, ["수원"])
    assert "수원역은 아직 지원하지 않는 노선이에요 (1호선)" in reply.text


async def test_unknown_name_still_says_not_found():
    _, reply, _ = await run_with(FakeDirectory(), ["없는역이름"])
    assert "역을 찾지 못했어요" in reply.text


async def test_alight_on_unsupported_line_says_unsupported():
    d = FakeDirectory()
    d.unsupported = {"홍대입구": ["경의중앙선"]}
    _, reply, _ = await run_with(d, ["신도림", "line:02호선", "dir:0233", "홍대입구"])
    assert "홍대입구역은 아직 지원하지 않는 노선이에요 (경의중앙선)" in reply.text


async def test_save_blocked_when_no_trains():
    d = FakeDirectory()
    d.trains = False
    draft, reply, route = await run_with(d, [
        "신도림", "line:02호선", "dir:0233", "구로디지털단지", "dist:600", "times:ok", "8:10", "days:weekdays", "base:3-5", "save",
    ])
    assert route is None and "바로 가는 열차가 없어요" in reply.text and draft["step"] != "done"


async def test_save_waits_when_trains_unknown():
    d = FakeDirectory()
    d.trains = None
    _, reply, route = await run_with(d, [
        "신도림", "line:02호선", "dir:0233", "구로디지털단지", "dist:600", "times:ok", "8:10", "days:weekdays", "base:3-5", "save",
    ])
    assert route is None and "잠시 뒤" in reply.text


async def test_kric_line_button_uses_label():
    gimpo = Station("4929", "신도림", "699", "김포도시철도")  # 같은 이름 역이 두 노선에 있는 경우(가짜)

    class TwoLines(FakeDirectory):
        async def find(self, name):
            return [s for s in LINE2 if s.name == "신도림"] + [gimpo]

    _, reply, _ = await run_with(TwoLines(), ["신도림"])
    assert ("김포골드라인", "line:김포도시철도") in reply.buttons[0] and ("2호선", "line:02호선") in reply.buttons[0]


# ---- 2단계: 갈라지는 노선(1호선 실데이터 연결), 2호선 지선 환승 ----
from commute_mate.domain.lines import line_graph  # noqa: E402
from commute_mate.onboarding import NO_DIRECT_TRAIN  # noqa: E402


def graph_stations(line: str) -> list[Station]:
    seen, out = set(), []
    for seg in line_graph()[line]["segments"]:
        for cd, name in seg:
            if cd not in seen:
                seen.add(cd)
                out.append(Station(cd, name, "", line))
    return out


G1 = graph_stations("01호선")
G2S = graph_stations("02호선 신정지선")
GGC = graph_stations("경춘선")
G2 = [Station(f"0{fr}", {234: "신도림", 233: "대림", 222: "강남", 235: "문래"}.get(fr, f"역{fr}"), str(fr), "02호선") for fr in range(201, 244)]
C1 = {s.name: s.cd for s in G1}


class BranchDirectory(FakeDirectory):
    def __init__(self):
        super().__init__()
        self.trains_calls = []

    async def find(self, name):
        from commute_mate.domain.stations import bare_name
        return [s for s in G1 + G2 + G2S + GGC if bare_name(s.name) == bare_name(name)]

    async def stations(self, line):
        return {"01호선": G1, "02호선": G2, "02호선 신정지선": G2S, "경춘선": GGC}[line]

    async def has_trains(self, line, path_cds, inout=0):
        self.trains_calls.append((line, path_cds[0], path_cds[-1], inout))
        return not (line == "01호선" and path_cds[0] == C1["부평"] and path_cds[-1] == C1["수원"])


SAVE_STEPS = ["dist:600", "times:ok", "8:10", "days:weekdays", "base:3-5", "save"]


async def test_junction_direction_buttons_show_ends():
    _, reply, _ = await run_with(BranchDirectory(), ["구로"])
    assert reply.buttons == [
        [("신도림 방면 (소요산)", f"dir:{C1['신도림']}")],  # 끝 역 연천은 낯설어 소요산으로
        [("구일 방면 (인천)", f"dir:{C1['구일']}")],
        [("가산디지털단지 방면 (신창)", f"dir:{C1['가산디지털단지']}")],
    ]


async def test_plain_station_direction_buttons_unchanged():
    _, reply, _ = await run_with(BranchDirectory(), ["남영"])
    assert reply.buttons == [[("서울역 방면", f"dir:{C1['서울역']}"), ("용산 방면", f"dir:{C1['용산']}")]]


async def test_branch_route_saved_with_path():
    d = BranchDirectory()
    _, reply, route = await run_with(d, ["서울역", "line:01호선", f"dir:{C1['남영']}", "수원"] + SAVE_STEPS)
    names = [x["name"] for x in route["stations"]]
    assert names[:2] == ["서울역", "남영"] and names[-1] == "수원"
    assert "구로" in names and "가산디지털단지" in names and "구일" not in names
    assert d.trains_calls == [("01호선", C1["서울역"], C1["수원"], 1)]  # 정한 방향 태그로 확인


async def test_cross_branch_alight_rejected_right_away():
    # 최종 리뷰 I2: 갈래를 바꿔 타는 하차역은 저장까지 가지 않고 하차역 단계에서 바로 안내
    draft, reply, route = await run_with(BranchDirectory(), ["부평", f"dir:{C1['부개']}", "수원"])
    assert route is None and draft["step"] == "alight"
    assert reply.text.startswith("부평에서 수원까지 바로 가는 열차가 없어요")


async def test_transfer_options_skip_cross_branch_legs():
    # 최종 리뷰 I2: 5호선 길동 → 강동 방면 → 송파나루: 올림픽공원(마천 갈래)에서 9호선 환승은 바로 가는 열차가 없어 후보가 아니다
    g5 = graph_stations("05호선")
    l9 = [Station("4135", "올림픽공원", "935", "09호선"), Station("4136", "한성백제", "936", "09호선"), Station("4137", "송파나루", "937", "09호선")]

    class D5(BranchDirectory):
        async def find(self, name):
            from commute_mate.domain.stations import bare_name
            return [s for s in g5 + l9 if bare_name(s.name) == bare_name(name)]

        async def stations(self, line):
            return {"05호선": g5, "09호선": l9}[line]

    c5 = {s.name: s.cd for s in g5}
    draft, reply, _ = await run_with(D5(), ["길동", f"dir:{c5['강동']}", "송파나루"])
    assert draft["step"] != "transfer" and not any("올림픽공원" in t for row in reply.buttons for t, _ in row)


async def test_spur_transfer_at_shindorim():
    d = BranchDirectory()
    kkachisan = next(s.cd for s in G2S if s.name == "까치산")
    draft, reply, _ = await run_with(d, ["까치산", f"dir:{next(s.cd for s in G2S if s.name == '신정네거리')}", "강남"])
    assert draft["step"] == "transfer" and reply.buttons[0][0][0].startswith("신도림에서 2호선 (4+")
    draft, reply, route = await run_with(d, ["까치산", f"dir:{next(s.cd for s in G2S if s.name == '신정네거리')}", "강남", "xfer:0"] + SAVE_STEPS)
    assert route["line"] == "02호선 신정지선" and route["board_cd"] == kkachisan
    assert route["leg2"]["line"] == "02호선" and route["leg2"]["xfer_src"] == "data" and route["leg2"]["transfer_s"] == 68 + 60


async def test_junction_hint_skipped_when_next_is_the_end():
    # 상봉(경춘): 광운대는 바로 끝 역이라 "광운대 방면 (광운대)"로 겹쳐 쓰지 않는다
    c = {s.name: s.cd for s in GGC}
    _, reply, _ = await run_with(BranchDirectory(), ["상봉"])
    assert reply.buttons == [[("중랑 방면 (청량리)", f"dir:{c['중랑']}")], [("망우 방면 (춘천)", f"dir:{c['망우']}")], [("광운대 방면", f"dir:{c['광운대']}")]]


async def test_main_line_alight_on_spur_switches_to_spur_line():
    # 리뷰 미룬 것: 신도림에서 '2호선'을 고르고 까치산을 보내면 환승 길을 못 찾던 것. 같은 2호선 지선으로 바꿔 이어 간다
    c2s = {s.name: s.cd for s in G2S}
    draft, reply, _ = await run_with(BranchDirectory(), ["신도림", "line:02호선", "dir:0233", "까치산"])
    assert draft["line"] == "02호선 신정지선" and draft["board_cd"] == c2s["신도림"] and draft["next_cd"] == c2s["도림천"]
    assert [x["name"] for x in draft["stations"]] == ["신도림", "도림천", "양천구청", "신정네거리", "까치산"]
    assert draft["step"] == "distance" and reply.text.startswith("까치산역은 2호선 신정지선 역이라 2호선 신정지선으로 바꿨어요.")


async def test_spur_line_alight_on_main_switches_to_main_line():
    c2s = {s.name: s.cd for s in G2S}
    draft, reply, _ = await run_with(BranchDirectory(), ["신도림", "line:02호선 신정지선", f"dir:{c2s['도림천']}", "대림"])
    assert draft["line"] == "02호선" and draft["next_cd"] == "0233" and draft["step"] == "distance"
    assert [x["name"] for x in draft["stations"]] == ["신도림", "대림"] and reply.text.startswith("대림역은 2호선 역이라 2호선으로 바꿨어요.")


async def test_junction_hint_uses_familiar_end_names():
    # 리뷰 미룬 것: 경의중앙 끝 역 임진강·지평 대신 익숙한 문산·용문
    gy = graph_stations("경의선")
    c = {s.name: s.cd for s in gy}

    class DGY(BranchDirectory):
        async def find(self, name):
            from commute_mate.domain.stations import bare_name
            return [s for s in gy if bare_name(s.name) == bare_name(name)]

        async def stations(self, line):
            return {"경의선": gy}[line]

    _, reply, _ = await run_with(DGY(), ["가좌"])
    assert reply.buttons == [
        [("디지털미디어시티 방면 (문산)", f"dir:{c['디지털미디어시티']}")],
        [("홍대입구 방면 (용문)", f"dir:{c['홍대입구']}")],
        [("신촌 방면 (서울역)", f"dir:{c['신촌']}")],
    ]


async def test_station_without_neighbors_message_does_not_mention_spur():
    # 지선을 지원한 뒤로 '(지선 역일 수 있어요)'는 틀린 안내
    lone = [Station("9999", "외딴역", "999", "07호선")]

    class DL(FakeDirectory):
        async def find(self, name):
            return lone if name == "외딴역" else []

        async def stations(self, line):
            return lone

    draft, reply, _ = await run_with(DL(), ["외딴역"])
    assert draft["step"] == "board" and "지선" not in reply.text
