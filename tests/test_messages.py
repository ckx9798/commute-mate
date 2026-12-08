from commute_mate import messages as M
from commute_mate.domain.departure import Judgment


def H(h, m, s=0):
    return h * 3600 + m * 60 + s


def test_countdown_calm_shows_minutes_walk_and_next():
    t = M.countdown(Judgment.CALM, now=H(8, 5), target_arr=H(8, 12), next_arr=H(8, 16), rem_walk=300, basis="tt", delay=0)
    assert "천천히" in t and "08:12 열차까지 7분" in t and "걸어서 5분" in t and "다음 08:16" in t and "시간표 기준" in t


def test_countdown_run_states_assumption():
    t = M.countdown(Judgment.RUN, now=H(8, 9), target_arr=H(8, 12), next_arr=H(8, 16), rem_walk=300, basis="rt2", delay=40)
    assert "계속 걸어오셨다면" in t and "못 타면 다음 08:16" in t and "+40초" in t


def test_end_message_is_exact():
    assert M.END == "하차알림을 종료합니다."


def test_callback_roundtrip():
    data = M.cb(7, 2, "nextb")
    assert data == "v1:7:2:nextb"
    assert M.parse_cb(data) == (7, 2, "nextb")
    assert M.parse_cb("v0:7:2:x") is None
    assert M.parse_cb("garbage") is None


def test_alight_messages():
    a1 = M.alight1("강남", remaining=3, eta=H(8, 36), basis="rt1", delay=60)
    assert "곧 강남" in a1 and "3정거장" in a1 and "08:36" in a1
    a2 = M.alight2("강남", remaining=1, eta=H(8, 36), now=H(8, 33, 30))
    assert "내릴 준비" in a2 and "강남" in a2


def test_countdown_offers_earlier_run_option():
    t = M.countdown(Judgment.CALM, now=H(8, 5), target_arr=H(8, 16), next_arr=H(8, 20), rem_walk=480, basis="tt", delay=0, run_opt_arr=H(8, 12))
    assert "뛰면 08:12도 가능" in t and "[탔어요]" in t


def test_boarded_mentions_earlier_train_when_possible():
    t = M.boarded("auto", H(8, 16), "2104", "신림", eta=H(8, 23, 30), first_alert=H(8, 18, 30), basis="tt", delay=0, earlier_arr=H(8, 12))
    assert "08:12" in t and "[이전 열차 탔어요]" in t
