from commute_mate.domain.ride import alight_slots, countdown_slots, due, remaining_stations

ETA = 8 * 3600 + 36 * 60


def test_alight_slots_times():
    s = alight_slots(ETA)
    assert [(x.kind, x.seq, ETA - x.at) for x in s] == [("alight1", 1, 300), ("alight2", 1, 150), ("alight2", 2, 120), ("alight2", 3, 90)]
    assert all(x.deadline == ETA + 60 for x in s)


def test_nothing_due_early():
    send, expire = due(ETA - 400, alight_slots(ETA), done=set())
    assert send is None and expire == []


def test_first_alert_due():
    send, expire = due(ETA - 300, alight_slots(ETA), done=set())
    assert (send.kind, send.seq) == ("alight1", 1) and expire == []


def test_after_restart_only_most_urgent_is_sent_rest_expired():
    send, expire = due(ETA - 100, alight_slots(ETA), done=set())
    assert (send.kind, send.seq) == ("alight2", 2)
    assert {(e.kind, e.seq) for e in expire} == {("alight1", 1), ("alight2", 1)}


def test_late_alert_still_sent_before_deadline():
    send, _ = due(ETA + 30, alight_slots(ETA), done=set())
    assert (send.kind, send.seq) == ("alight2", 3)


def test_nothing_after_deadline_and_all_expire():
    send, expire = due(ETA + 61, alight_slots(ETA), done=set())
    assert send is None and len(expire) == 4


def test_done_slots_not_resent():
    send, _ = due(ETA - 290, alight_slots(ETA), done={("alight1", 1)})
    assert send is None


def test_acked_skips_repeats():
    send, _ = due(ETA - 120, alight_slots(ETA), done={("alight1", 1), ("alight2", 1)}, skip_kinds={"alight2"})
    assert send is None


def test_countdown_slots_relative_to_deadline():
    dl = 8 * 3600 + 12 * 60
    s = countdown_slots("2138@1", dl)
    assert [(x.kind, x.seq, dl - x.at) for x in s] == [("cd:2138@1", 3, 180), ("cd:2138@1", 2, 120), ("cd:2138@1", 1, 60)]


def test_remaining_stations_from_observation():
    path = ["A", "B", "C", "D"]
    assert remaining_stations(path, obs_cd="B", expected_arrivals=None, now=0) == 2


def test_remaining_stations_from_schedule():
    path = ["A", "B", "C", "D"]
    assert remaining_stations(path, obs_cd=None, expected_arrivals=[0, 100, 200, 300], now=150) == 2
