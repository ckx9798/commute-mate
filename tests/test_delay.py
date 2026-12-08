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
