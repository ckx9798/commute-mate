import json
from datetime import date
from pathlib import Path

from commute_mate.domain.timetable import (
    TrainStop,
    candidates,
    parse_hms,
    parse_station_timetable,
    week_tag,
)

FIX = Path(__file__).parent / "fixtures"


def row(train, arr, dep, cd="0234"):
    return {"TRAIN_NO": train, "ARRIVETIME": arr, "LEFTTIME": dep, "STATION_CD": cd}


def test_parse_hms_plain():
    assert parse_hms("08:12:30") == 8 * 3600 + 12 * 60 + 30


def test_parse_hms_after_midnight_rolls_to_next_service_day():
    assert parse_hms("00:15:00") == 24 * 3600 + 15 * 60


def test_parse_hms_rejects_garbage():
    assert parse_hms("8시") is None
    assert parse_hms("") is None


def test_origin_row_uses_departure_and_terminal_row_uses_arrival():
    stops = parse_station_timetable([row("2001", "00:00:00", "05:30:00"), row("2002", "23:50:00", "00:00:00")])
    first, last = stops
    assert first == TrainStop("2001", None, 5 * 3600 + 1800)
    assert last == TrainStop("2002", 23 * 3600 + 50 * 60, None)


def test_bad_row_is_skipped_not_fatal():
    stops = parse_station_timetable([row("2001", "08:00:00", "08:00:30"), row("2002", "xx", "yy")])
    assert [s.train_no for s in stops] == ["2001"]


def test_rows_sorted_by_time():
    stops = parse_station_timetable([row("B", "09:00:00", "09:00:30"), row("A", "08:00:00", "08:00:30")])
    assert [s.train_no for s in stops] == ["A", "B"]


def test_real_sample_fixture_parses():
    rows = json.loads((FIX / "timetable.json").read_text())["SearchSTNTimeTableByIDService"]["row"]
    stops = parse_station_timetable(rows)
    assert len(stops) == 5
    assert all(s.dep is None for s in stops)  # 샘플 5행은 모두 신도림 종착


def test_week_tag():
    assert week_tag(date(2026, 12, 8)) == 1  # 화
    assert week_tag(date(2026, 12, 12)) == 2  # 토
    assert week_tag(date(2026, 12, 13)) == 3  # 일
    assert week_tag(date(2026, 12, 25)) == 3  # 성탄절(금)


def H(h, m, s=0):
    return h * 3600 + m * 60 + s


def test_candidates_join_board_and_alight_by_train():
    board = [TrainStop("2138", H(8, 12), H(8, 12, 30)), TrainStop("2140", H(8, 16), H(8, 16, 30))]
    alight = [TrainStop("2138", H(8, 36), H(8, 36, 30)), TrainStop("2140", H(8, 40), H(8, 40, 30))]
    c = candidates(board, alight, n_segments=12)
    assert [(x.train_no, x.alight_arr) for x in c] == [("2138", H(8, 36)), ("2140", H(8, 40))]


def test_candidates_exclude_train_terminating_at_board_and_not_reaching_alight():
    board = [TrainStop("2114", H(8, 10), None), TrainStop("2150", H(8, 11), H(8, 11, 30))]
    alight = [TrainStop("2999", H(8, 35), H(8, 35, 30))]
    assert candidates(board, alight, n_segments=12) == []


def test_candidates_ignore_other_lap_of_same_train_number():
    board = [TrainStop("2138", H(8, 12), H(8, 12, 30))]
    # 같은 번호가 한 바퀴(약 90분) 뒤 하차역에 또 나온다. 역 수×3분 = 36분 안만 인정
    alight = [TrainStop("2138", H(9, 50), H(9, 50, 30)), TrainStop("2138", H(8, 36), H(8, 36, 30))]
    c = candidates(board, alight, n_segments=12)
    assert len(c) == 1 and c[0].alight_arr == H(8, 36)


def test_candidates_same_number_twice_a_day_both_kept():
    board = [TrainStop("2138", H(8, 12), H(8, 12, 30)), TrainStop("2138", H(17, 0), H(17, 0, 30))]
    alight = [TrainStop("2138", H(8, 36), None), TrainStop("2138", H(17, 24), None)]
    c = candidates(board, alight, n_segments=12)
    assert [x.board_dep for x in c] == [H(8, 12, 30), H(17, 0, 30)]
