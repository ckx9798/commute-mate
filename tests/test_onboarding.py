import pytest

from commute_mate.domain.onboarding import (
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


@pytest.mark.parametrize("text,expected", [("8:10", "08:10"), ("08:10", "08:10"), ("8시 10분", "08:10"), ("8시", "08:00"), ("7:5", None), ("25:00", None), ("아침", None)])
def test_parse_depart_time(text, expected):
    assert parse_depart_time(text) == expected


@pytest.mark.parametrize("text,expected", [("650", 650), ("650m", 650), ("1km", 1000), ("0.8km", 800), ("1.2 km", 1200), ("멀어요", None), ("0", None)])
def test_parse_distance(text, expected):
    assert parse_distance(text) == expected


def test_walk_run_from_distance():
    # 600m: 걷기 600/72분 = 500초 + 승강장 120 = 620, 뛰기 600/150분 = 240초 + 90 = 330
    assert walk_run_from_distance(600) == (620, 330)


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
LINE1 = [Station("1006", "영등포", "139", "01호선"), Station("1007", "신도림", "140", "01호선"), Station("1008", "구로", "141", "01호선")]
LINE7 = [Station(f"2{fr}", n, str(fr), "07호선") for fr, n in [(741, "대림"), (742, "남구로"), (743, "가산디지털단지")]]


class FakeDirectory:
    def __init__(self):
        self.inout_calls = []

    async def find(self, name):
        q = name.strip().removesuffix("역")
        return [s for s in LINE1 + LINE2 + LINE7 if s.name == q]

    async def stations(self, line):
        return {"02호선": LINE2, "01호선": LINE1, "07호선": LINE7}[line]

    async def inout(self, line, board_cd, next_cd):
        self.inout_calls.append((line, board_cd, next_cd))
        return 1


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
