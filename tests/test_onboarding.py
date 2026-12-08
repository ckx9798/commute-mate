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


class FakeDirectory:
    async def find(self, name):
        q = name.strip().removesuffix("역")
        return [s for s in LINE1 + LINE2 if s.name == q]

    async def stations(self, line):
        return {"02호선": LINE2, "01호선": LINE1}[line]

    async def inout(self, line, board_cd, next_cd):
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
