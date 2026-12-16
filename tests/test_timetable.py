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


# ---- KRIC 시간표 (새 노선 1단계) ----
from commute_mate.domain.timetable import kric_day_codes, parse_kric_timetable  # noqa: E402


def test_parse_kric_timetable_handles_blanks_zero_and_midnight():
    rows = [
        {"trnNo": "K6056", "arvTm": "080000", "dptTm": "080030"},
        {"trnNo": "K1", "arvTm": "  ", "dptTm": "053000"},
        {"trnNo": "K2", "arvTm": "001500", "dptTm": "0"},
        {"trnNo": "", "arvTm": "080000", "dptTm": "080030"},
        {"trnNo": "K3", "arvTm": None, "dptTm": " "},
    ]
    stops = parse_kric_timetable(rows)
    assert [(s.train_no, s.arr, s.dep) for s in stops] == [
        ("K1", None, 5 * 3600 + 30 * 60), ("K6056", 8 * 3600, 8 * 3600 + 30), ("K2", 24 * 3600 + 15 * 60, None),
    ]


def test_kric_day_codes():
    assert kric_day_codes(1) == ["8"] and kric_day_codes(2) == ["7", "9"] and kric_day_codes(3) == ["9"]


def test_candidates_seg_limit_per_line():
    board = [TrainStop("X1", 8 * 3600, 8 * 3600 + 30)]
    alight = [TrainStop("X1", 8 * 3600 + 30 + 420, None)]  # 한 정거장 7분(GTX-A)
    assert candidates(board, alight, 1) == []
    assert [c.train_no for c in candidates(board, alight, 1, seg_s=480)] == ["X1"]


def test_candidates_limit_s_overrides_segment_limit():
    # 2단계: 갈래 구간은 연결별 한도의 합을 쓴다(신도림→광명 5정거장 1050초, 광명 셔틀 금천구청→광명 5분)
    board = [TrainStop("K7001", 8 * 3600, 8 * 3600 + 30)]
    alight = [TrainStop("K7001", 8 * 3600 + 30 + 1050, None)]
    assert candidates(board, alight, 5) == []
    assert [c.train_no for c in candidates(board, alight, 5, limit_s=1200)] == ["K7001"]


def test_turnaround_same_number_not_candidate():
    # 광교중앙(B) → 상현(A) 방향. SSA02는 08:00에 B를 지나 광교로 갔다가 되돌아와 08:11에 B, 08:13에 A(신분당은 번호를 다시 쓴다)
    def H(h, m):
        return h * 3600 + m * 60

    board = [TrainStop("SSA02", H(8, 0), H(8, 0) + 30), TrainStop("SSA02", H(8, 11), H(8, 11) + 30)]
    alight = [TrainStop("SSA02", H(8, 13), H(8, 13) + 30)]
    assert [c.board_dep for c in candidates(board, alight, 1, seg_s=480)] == [H(8, 11) + 30]


# ---- 최종 리뷰 C1·C2: KRIC 실데이터(12/16) 표본 ----
FIX_KRIC = json.loads((Path(__file__).parent / "fixtures" / "kric_sample.json").read_text(encoding="utf-8"))


def kstops(name):
    return parse_kric_timetable(FIX_KRIC[name])


def test_kric_long_trip_only_same_direction():
    # 신분당은 같은 방향 회차마다 번호를 다시 쓴다(GWA = 광교행, SSA = 신사행). 상현→강남(10정거장, 신사 쪽)은 SSA만
    old = candidates(kstops("신분당 상현"), kstops("신분당 강남"), 10, seg_s=480)
    assert any(c.train_no.startswith("GWA") for c in old)  # 다음 역 확인이 없던 규칙은 광교행을 넣었다
    cs = candidates(kstops("신분당 상현"), kstops("신분당 강남"), 10, seg_s=480, nxt=kstops("신분당 성복"), prev=kstops("신분당 광교중앙"))
    assert cs and all(c.train_no.startswith("SSA") for c in cs)


def test_kric_express_not_boardable_where_it_passes():
    # 수인분당 급행 K6302·K6304는 보정을 통과(출발 시각만), 공항철도 직통 A1008·A1010은 검암을 통과
    old = candidates(kstops("수인분당 보정"), kstops("수인분당 선릉"), 19, seg_s=360)
    assert {"K6302", "K6304"} & {c.train_no for c in old}
    cs = candidates(kstops("수인분당 보정"), kstops("수인분당 선릉"), 19, seg_s=360, nxt=kstops("수인분당 죽전"), prev=kstops("수인분당 구성"))
    assert cs and not {"K6302", "K6304"} & {c.train_no for c in cs}
    ar = candidates(kstops("공항 검암"), kstops("공항 서울역"), 7, seg_s=570, nxt=kstops("공항 계양"), prev=kstops("공항 청라국제도시"))
    assert ar and not {"A1008", "A1010"} & {c.train_no for c in ar}


def test_origin_station_rows_without_arrival_stay_boardable():
    # 시발역 행도 도착 시각이 없다. 앞 역에 같은 번호가 없으면 시발로 보고 남긴다
    board = [TrainStop("S1", None, 8 * 3600)]
    alight = [TrainStop("S1", 8 * 3600 + 120, 8 * 3600 + 150)]
    assert [c.train_no for c in candidates(board, alight, 1, seg_s=180, nxt=alight, prev=[])] == ["S1"]
