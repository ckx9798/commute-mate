from commute_mate.domain.ride import alight_slots, countdown_slots, due, reached_index


def H(h, m, s=0):
    return h * 3600 + m * 60 + s


# 승차역 A … 하차역 E, 역마다 2분. 1차 = 하차역 2정거장 전(C) 도착, 2차 = 바로 앞 역(D) 도착
ARRS = [H(8, 16), H(8, 18), H(8, 20), H(8, 22), H(8, 24)]
ETA = H(8, 24) - 30


def test_alight_slots_at_two_before_and_previous_station():
    s = alight_slots(ARRS, ETA)
    assert [(x.kind, x.seq, x.at) for x in s] == [("alight1", 1, H(8, 20)), ("alight2", 1, H(8, 22))]
    assert all(x.deadline == ETA + 60 for x in s)


def test_three_stops_or_fewer_have_only_get_off_alert():
    # 3정거장 이하는 1차가 타자마자 와서 탑승 메시지와 겹친다 → 2차만(사용자 결정 12/10)
    assert [(x.kind, x.at) for x in alight_slots(ARRS[1:], ETA)] == [("alight2", H(8, 22))]  # 3정거장
    assert [(x.kind, x.at) for x in alight_slots(ARRS[2:], ETA)] == [("alight2", H(8, 22))]  # 2정거장


def test_one_stop_leg_alerts_at_boarding_station():
    assert [(x.kind, x.at) for x in alight_slots(ARRS[3:], ETA)] == [("alight2", H(8, 22))]


def test_train_seen_early_at_alert_station_sends_now():
    now = H(8, 19)
    assert [x.at for x in alight_slots(ARRS, ETA, reached=2, now=now)] == [now, H(8, 22)]
    assert [x.at for x in alight_slots(ARRS, ETA, reached=3, now=now)] == [now, now]
    assert [x.at for x in alight_slots(ARRS, ETA, reached=1, now=now)] == [H(8, 20), H(8, 22)]


def test_station_missing_in_timetable_falls_back_to_eta():
    arrs = [H(8, 16), 0, 0, 0, H(8, 24)]
    assert [x.at for x in alight_slots(arrs, ETA)] == [ETA - 240, ETA - 120]


def test_reached_index_from_observation():
    path = ["A", "B", "C", "D", "E"]
    assert reached_index(path, "C", 1) == 2  # 도착
    assert reached_index(path, "C", 0) == 2  # 진입
    assert reached_index(path, "C", 2) == 2  # 출발
    assert reached_index(path, "C", 3) == 1  # 전역출발: B를 떠나 C로 가는 중
    assert reached_index(path, "Z", 1) == -1
    assert reached_index(path, None, None) == -1


def test_nothing_due_early():
    send, expire = due(H(8, 19), alight_slots(ARRS, ETA), done=set())
    assert send is None and expire == []


def test_first_alert_due():
    send, expire = due(H(8, 20), alight_slots(ARRS, ETA), done=set())
    assert (send.kind, send.seq) == ("alight1", 1) and expire == []


def test_after_restart_only_most_urgent_is_sent_rest_expired():
    send, expire = due(H(8, 23), alight_slots(ARRS, ETA), done=set())
    assert (send.kind, send.seq) == ("alight2", 1)
    assert {(e.kind, e.seq) for e in expire} == {("alight1", 1)}


def test_late_alert_still_sent_before_deadline():
    send, _ = due(ETA + 30, alight_slots(ARRS, ETA), done={("alight1", 1)})
    assert (send.kind, send.seq) == ("alight2", 1)


def test_nothing_after_deadline_and_all_expire():
    send, expire = due(ETA + 61, alight_slots(ARRS, ETA), done=set())
    assert send is None and len(expire) == 2


def test_done_slots_not_resent():
    send, _ = due(H(8, 21), alight_slots(ARRS, ETA), done={("alight1", 1)})
    assert send is None


def test_skipped_kinds_not_sent():
    send, _ = due(H(8, 22), alight_slots(ARRS, ETA), done={("alight1", 1)}, skip_kinds={"alight2"})
    assert send is None


def test_countdown_slots_relative_to_deadline():
    dl = 8 * 3600 + 12 * 60
    s = countdown_slots("2138@1", dl)
    assert [(x.kind, x.seq, dl - x.at) for x in s] == [("cd:2138@1", 3, 180), ("cd:2138@1", 2, 120), ("cd:2138@1", 1, 60)]
