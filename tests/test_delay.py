import json
from datetime import date
from pathlib import Path

from commute_mate.domain.delay import DelayModel, Observation, observations_from_positions
from commute_mate.domain.stations import Station
from commute_mate.domain.timetable import TrainStop

FIX = Path(__file__).parent / "fixtures"


def H(h, m, s=0):
    return h * 3600 + m * 60 + s


# 문래(235) → 신도림(234) → 대림(233) → 구디(232) 방향
SCHED = {
    "0235": [TrainStop("2138", H(8, 10), H(8, 10, 30)), TrainStop("2140", H(8, 14), H(8, 14, 30))],
    "0234": [TrainStop("2138", H(8, 12), H(8, 12, 30)), TrainStop("2140", H(8, 16), H(8, 16, 30))],
    "0233": [TrainStop("2138", H(8, 14), H(8, 14, 30)), TrainStop("2140", H(8, 18), H(8, 18, 30))],
}
NEXT = {"0235": "0234", "0234": "0233", "0233": "0232"}


def model():
    return DelayModel(SCHED, NEXT.get)


def test_arrival_observation_gives_delay():
    m = model()
    m.add(Observation("2138", "0235", 1, H(8, 10, 40)))
    assert m.delay("2138", H(8, 11), now_s=H(8, 11)) == (40, "rt1")


def test_departure_compared_with_departure_time():
    m = model()
    m.add(Observation("2138", "0235", 2, H(8, 11, 0)))
    assert m.delay("2138", H(8, 11), now_s=H(8, 11, 10))[0] == 30


def test_two_stations_agreeing_is_trusted():
    m = model()
    m.add(Observation("2138", "0235", 1, H(8, 10, 40)))
    m.add(Observation("2138", "0234", 1, H(8, 12, 50)))
    assert m.delay("2138", H(8, 12), now_s=H(8, 13)) == (50, "rt2")


def test_entering_and_prev_departed_statuses_are_ignored():
    m = model()
    m.add(Observation("2138", "0235", 0, H(8, 13)))
    m.add(Observation("2138", "0235", 3, H(8, 13)))
    assert m.delay("2138", H(8, 11), now_s=H(8, 13))[1] == "tt"


def test_number_mismatch_is_not_matched_by_nearby_time():
    m = model()
    m.add(Observation("9999", "0235", 1, H(8, 10, 40)))
    assert m.delay("2138", H(8, 11), now_s=H(8, 11)) == (0, "tt")


def test_out_of_range_delay_rejected():
    m = model()
    m.add(Observation("2138", "0235", 1, H(9, 0)))  # +50분은 다른 회차로 본다
    assert m.delay("2138", H(8, 11), now_s=H(9, 0))[1] == "tt"


def test_stuck_train_delay_grows_with_time():
    m = model()
    m.add(Observation("2138", "0235", 1, H(8, 10, 0)))  # 정시 도착 후 계속 멈춤
    # 다음 역(신도림) 도착 예정 08:12. 지금 08:20 → 하한 = 08:20 - 90s - 08:12 = 390s
    d, basis = m.delay("2138", H(8, 11), now_s=H(8, 20))
    assert d == 390 and basis.startswith("rt")


def test_median_of_recent_trusted_trains_for_unobserved_train():
    m = model()
    m.add(Observation("2138", "0235", 1, H(8, 11, 0)))  # +60
    assert m.delay("2140", H(8, 15), now_s=H(8, 12)) == (60, "median")


def test_old_median_samples_expire():
    m = model()
    m.add(Observation("2138", "0235", 1, H(8, 11, 0)))
    assert m.delay("2140", H(8, 15), now_s=H(8, 30))[1] == "tt"


def test_duplicate_and_out_of_order_observations_ignored():
    m = model()
    m.add(Observation("2138", "0234", 1, H(8, 12, 30)))
    m.add(Observation("2138", "0235", 1, H(8, 10, 0)))  # 더 이른 시각, 역순
    assert m.delay("2138", H(8, 12), now_s=H(8, 13)) == (30, "rt1")


def test_departed_board_by_status_or_downstream_sighting():
    m = model()
    assert not m.departed("2138", "0234", ["0233", "0232"])
    m.add(Observation("2138", "0232", 0, H(8, 17)))  # 하류 역 진입만 보여도 출발로 본다
    assert m.departed("2138", "0234", ["0233", "0232"])


def stations_line2():
    return [Station(f"0{fr}", n, str(fr), "02호선") for fr, n in [(235, "문래"), (234, "신도림"), (233, "대림")]]


def test_positions_fixture_to_observations_filters_direction():
    rows = json.loads((FIX / "position.json").read_text())["realtimePositionList"]
    obs = observations_from_positions(rows, stations_line2(), updn_line="0", service_date=date(2026, 12, 8))
    # 샘플에서 updnLine 0이고 경로 역(대림)에 있는 건 2138 하나
    assert [(o.train_no, o.statn_cd, o.status) for o in obs] == [("2138", "0233", 2)]
    assert obs[0].at == H(10, 2, 32)


def test_stuck_bound_not_applied_when_feed_is_stale():
    # 위치 API가 끊겨 새 관측이 없는 것을 열차가 멈춘 것으로 오해하지 않는다
    m = model()
    m.add(Observation("2138", "0235", 1, H(8, 10, 0)))
    assert m.delay("2138", H(8, 11), now_s=H(8, 20), feed_fresh=False) == (0, "rt1")


# 1호선(코레일)·9호선·3호선 일부는 시간표 번호에 글자가 붙고 실시간은 숫자만 온다(12/16 실제 조회: K53↔0053, C9039↔9039, 3002K↔3002)
KR = {
    "0152": [TrainStop("K53", H(8, 0), H(8, 0, 30)), TrainStop("K46", H(8, 5), H(8, 5, 30)), TrainStop("S46", H(9, 30), H(9, 30, 30))],
    "0153": [TrainStop("K53", H(8, 2), H(8, 2, 30)), TrainStop("K46", H(8, 7), H(8, 7, 30)), TrainStop("S46", H(9, 32), H(9, 32, 30))],
}
KR_NEXT = {"0152": "0153", "0153": "0154"}


def test_realtime_digits_match_timetable_number_with_letters():
    m = DelayModel(KR, KR_NEXT.get)
    m.add(Observation("0053", "0152", 1, H(8, 1)))
    assert m.delay("K53", H(8, 1), now_s=H(8, 1)) == (60, "rt1")


def test_prefix_and_suffix_letters_both_match():
    sched = {"A": [TrainStop("C9039", H(8, 0), H(8, 0, 30)), TrainStop("3002K", H(8, 10), H(8, 10, 30))]}
    m = DelayModel(sched, {}.get)
    m.add(Observation("9039", "A", 1, H(8, 0, 20)))
    m.add(Observation("3002", "A", 1, H(8, 10, 40)))
    assert m.delay("C9039", H(8, 0), now_s=H(8, 1))[0] == 20
    assert m.delay("3002K", H(8, 10), now_s=H(8, 11))[0] == 40


def test_same_digits_on_two_trains_goes_to_the_one_near_in_time():
    m = DelayModel(KR, KR_NEXT.get)
    m.add(Observation("0046", "0152", 1, H(9, 31)))
    assert m.delay("S46", H(9, 30), now_s=H(9, 31)) == (60, "rt1")
    assert m.last_seen("K46") is None


def test_departed_and_arrived_understand_realtime_number():
    m = DelayModel(KR, KR_NEXT.get)
    m.add(Observation("0053", "0153", 0, H(8, 2)))
    assert m.departed("K53", "0152", ["0153"])
    assert m.last_seen("K53") is not None


def test_different_digits_still_not_matched():
    m = DelayModel(KR, KR_NEXT.get)
    m.add(Observation("1053", "0152", 1, H(8, 1)))
    assert m.delay("K53", H(8, 1), now_s=H(8, 1)) == (0, "tt")



def test_statn_cd_for_new_line_digits_suffix():
    from commute_mate.domain.delay import statn_cd_for

    st = [Station("1854", "야탑", "K226", "수인분당선"), Station("1860", "이매", "K227", "수인분당선")]
    assert statn_cd_for("1075075226", "?", st) == "1854"
    assert statn_cd_for("1075075227", "", st) == "1860"


def test_statn_cd_for_alias_and_station_suffix():
    from commute_mate.domain.delay import statn_cd_for

    st = [Station("9005", "서울", "X106", "GTX-A"), Station("1510", "세종대왕릉", "K419", "경강선")]
    assert statn_cd_for("1032000351", "서울역", st) == "9005"
    assert statn_cd_for("1081000000", "세종왕릉", st) == "1510"



def test_positions_apply_line_number_rule():
    st = [Station("4705", "가오리", "944", "우이신설경전철"), Station("4706", "화계", "945", "우이신설경전철")]
    rows = [{"updnLine": "1", "statnId": "1092004705", "statnNm": "가오리", "trainNo": "1321", "trainSttus": "2", "recptnDt": "2026-12-16 18:00:10"}]
    obs = observations_from_positions(rows, st, updn_line="1", service_date=date(2026, 12, 16), line="우이신설경전철")
    assert [o.train_no for o in obs] == ["1322"]
    assert [o.train_no for o in observations_from_positions(rows, st, updn_line="1", service_date=date(2026, 12, 16))] == ["1321"]


def test_station_name_with_dot_and_space_matches():
    # 실시간은 '4.19 민주묘지', 서울시 역 목록은 '4·19민주묘지'(12/16 저녁 우이신설 관측 6건이 역을 못 찾음)
    from commute_mate.domain.delay import statn_cd_for
    st = [Station("4703", "4·19민주묘지", "943", "우이신설경전철"), Station("4704", "가오리", "944", "우이신설경전철")]
    assert statn_cd_for("1092004703", "4.19 민주묘지", st) == "4703"
