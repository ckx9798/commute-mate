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


def test_countdown_after_walk_time_used_up_does_not_say_walk_1min():
    # 걷는 시간이 다 지났으면 "걸어서 1분"·"계속 걸어오셨다면" 대신 역에 닿았을 때 할 일을 말한다
    t = M.countdown(Judgment.RUN, now=H(8, 51, 45), target_arr=H(8, 54), next_arr=H(8, 58), rem_walk=60, basis="tt",
                    delay=0, arrived=True)
    lines = t.split("\n")
    assert lines[0] == "🏃 아직 승강장이 아니면 뛰세요"
    assert lines[1] == "08:54 열차까지 2분 (걸어왔다면 지금쯤 역 도착)"
    calm = M.countdown(Judgment.CALM, now=H(8, 51, 45), target_arr=H(8, 54), next_arr=None, rem_walk=60, basis="tt",
                       delay=0, arrived=True)
    assert calm.split("\n")[0] == "🚶 천천히 가도 돼요"


def test_countdown_train_within_a_minute_says_soon():
    t = M.countdown(Judgment.CALM, now=H(8, 53, 30), target_arr=H(8, 54), next_arr=None, rem_walk=60, basis="tt",
                    delay=0, arrived=True)
    assert t.split("\n")[1] == "08:54 열차 곧 와요 (걸어왔다면 지금쯤 역 도착)"


def test_end_message_is_exact():
    assert M.END == "하차알림을 종료합니다."


def test_callback_roundtrip():
    data = M.cb(7, 2, "nextb")
    assert data == "v1:7:2:nextb"
    assert M.parse_cb(data) == (7, 2, "nextb")
    assert M.parse_cb("v0:7:2:x") is None
    assert M.parse_cb("garbage") is None


def test_alight_messages_name_the_station_two_before_and_next():
    """12/10 실사용: 30초 간격 반복이 같은 문장으로 와서 두 번 온 것처럼 보였다 → 역 기준 두 번."""
    assert M.alight1("여의도", "마포", eta=H(9, 43, 40), basis="rt1", delay=60) == (
        "🔔 마포예요. 2정거장 뒤 여의도에서 내려요 (09:43 도착 예정 · 실시간 반영(+1분))"
    )
    assert M.alight2("여의도") == "🔔 다음 역이 여의도예요. 내릴 준비하세요"


def test_countdown_offers_earlier_run_option():
    t = M.countdown(Judgment.CALM, now=H(8, 5), target_arr=H(8, 16), next_arr=H(8, 20), rem_walk=480, basis="tt", delay=0, run_opt_arr=H(8, 12))
    assert "뛰면 08:12도 가능" in t and "[탔어요]" in t


def test_boarded_buttons_offer_other_train_and_stop():
    data = [d for row in M.boarded_buttons(7, 2) for _, d in row]
    assert data == ["v1:7:2:other", "v1:7:2:cancel"]
    assert not any(d.endswith(("nextb", "prevb")) for d in data)


class _Choice:
    def __init__(self, key, board_at, delay, status="departed"):
        self.key, self.train_no, self.board_at, self.delay, self.status = key, key.split("@")[0], board_at, delay, status


def test_choice_label_shows_delay_only_when_a_minute_or_more():
    assert M.choice_label(_Choice("2102@29310", H(8, 8), 180)) == "08:08 (3분 늦음)"
    assert M.choice_label(_Choice("2103@29550", H(8, 12), 40)) == "08:12"


def test_choose_lists_trains_and_not_boarded():
    text, buttons = M.choose(7, 2, [_Choice("2102@29310", H(8, 8), 0), _Choice("2103@29550", H(8, 12), 0, "platform")])
    assert text.startswith(M.CHOOSE_HEAD)
    data = [d for row in buttons for _, d in row]
    assert data == ["v1:7:2:pk-2102@29310", "v1:7:2:pk-2103@29550", "v1:7:2:unboard"]


def test_all_button_data_fit_telegram_limit():
    sid, ver = 99999999, 9999
    many = [_Choice(f"S{9000 + i}@{90000 + i}", H(8, i), 600) for i in range(4)]
    groups = [
        M.ping(sid, ver, "서울대벤처타운")[1], M.reping(sid, ver)[1], M.countdown_buttons(sid, ver), M.boarded_buttons(sid, ver),
        M.undo_buttons(sid, ver), M.choose(sid, ver, many)[1],
    ]
    for buttons in groups:
        for row in buttons:
            for _, d in row:
                assert len(d.encode()) <= 64, d


def test_station_particle_follows_last_syllable():
    assert M.alight1("공덕", "삼각지", eta=H(9, 32, 30), basis="tt", delay=0).startswith("🔔 삼각지예요. 2정거장 뒤 공덕에서")
    assert M.alight1("여의도", "여의나루", eta=H(9, 43, 40), basis="tt", delay=0).startswith("🔔 여의나루예요.")
    assert M.alight2("공덕").startswith("🔔 다음 역이 공덕이에요.")


def test_transfer_station_alerts_say_transfer_without_fast_transfer():
    # 빠른 환승은 타기 전(출발 안내)에만 싣는다. 하차 알림에는 넣지 않는다(사용자 결정 12/10)
    assert M.alight1("공덕", "삼각지", eta=H(9, 32, 30), basis="tt", delay=0, transfer="5호선") == (
        "🔔 삼각지예요. 2정거장 뒤 공덕에서 5호선으로 갈아타요 (09:32 도착 예정 · 시간표 기준)"
    )
    assert M.alight2("공덕", transfer="5호선") == "🔔 다음 역이 공덕이에요. 5호선으로 갈아탈 준비하세요"


def test_transfer_guide_names_train_next_and_arrival():
    t = M.transfer("공덕", "5호선", "마포", target_arr=H(8, 44), next_arr=H(8, 48), dest="여의도", dest_eta=H(8, 50), basis="tt", delay=0)
    assert "공덕에서 5호선" in t and "마포 방면" in t and "08:44 열차" in t and "다음 08:48" in t and "여의도 08:50" in t


def test_boarded_first_leg_mentions_transfer_plan():
    t = M.boarded("auto", H(8, 11), "6005", "공덕", eta=H(8, 39, 30), first_alert=H(8, 34, 30), basis="tt", delay=0, transfer=("5호선", "여의도", H(8, 50)))
    assert "공덕에서 5호선" in t and "여의도 08:50" in t


def test_line_particle_ro_after_vowel():
    assert "공항철도로 갈아탈 준비" in M.alight2("홍대입구", transfer="공항철도")
    assert "공항철도로 갈아타요" in M.alight1("홍대입구", "신촌", eta=H(8, 40), basis="tt", delay=0, transfer="공항철도")


def test_countdown_shows_fast_transfer_before_boarding():
    fast = ("공덕", "5호선", "1-1")
    t = M.countdown(Judgment.HURRY, now=H(8, 55), target_arr=H(9, 6), next_arr=H(9, 13), rem_walk=480, basis="median", delay=0, fast=fast)
    assert t.split("\n") == ["🚶‍♂️ 서둘러요", "09:06 열차까지 11분 (걸어서 8분)", "다음 09:13", "빠른 환승 1-1 (공덕에서 5호선)", "주변 열차 지연 반영"]
    assert "빠른 환승" not in M.countdown(Judgment.HURRY, now=H(8, 55), target_arr=H(9, 6), next_arr=H(9, 13), rem_walk=480, basis="median", delay=0)


def test_boarded_has_no_fast_transfer():
    b = M.boarded("auto", H(8, 20), "6332", "공덕", H(8, 40), H(8, 35), "tt", 0, transfer=("5호선", "여의도", H(8, 50)))
    assert "공덕에서 5호선 갈아타기 → 여의도 08:50쯤 도착" in b and "빠른 환승" not in b


def test_cd_alert_says_train_comes_to_board_station():
    assert M.cd_alert(3, H(9, 6), "월곡") == "⏱ 09:06 열차가 3분 뒤 월곡에 와요"


def test_platform_message_names_train_and_fast_transfer():
    assert M.platform(H(9, 6)) == "🚇 09:06 열차가 들어왔어요. 타면 [탔어요]"
    assert M.platform(H(9, 6), ("공덕", "5호선", "1-1")) == "🚇 09:06 열차가 들어왔어요. 타면 [탔어요]\n빠른 환승 1-1 (공덕에서 5호선)"
