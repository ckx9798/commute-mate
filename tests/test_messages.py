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
        M.ack_buttons(sid, ver), M.undo_buttons(sid, ver), M.choose(sid, ver, many)[1],
    ]
    for buttons in groups:
        for row in buttons:
            for _, d in row:
                assert len(d.encode()) <= 64, d


def test_station_particle_follows_last_syllable():
    assert "곧 여의도예요" in M.alight1("여의도", remaining=3, eta=H(8, 50), basis="tt", delay=0)
    assert "다음 역이 여의도예요" in M.alight2("여의도", remaining=1, eta=H(8, 50), now=H(8, 48))
    assert "곧 공덕이에요" in M.alight1("공덕", remaining=3, eta=H(8, 40), basis="tt", delay=0)


def test_transfer_station_alerts_say_transfer_not_alight():
    a1 = M.alight1("공덕", remaining=3, eta=H(8, 40), basis="tt", delay=0, transfer="5호선")
    assert "5호선" in a1 and "갈아탈" in a1
    a2 = M.alight2("공덕", remaining=1, eta=H(8, 40), now=H(8, 38), transfer="5호선")
    assert "5호선으로 갈아탈 준비" in a2 and "내릴 준비" not in a2


def test_transfer_alerts_carry_fast_transfer():
    a1 = M.alight1("공덕", remaining=3, eta=H(8, 40), basis="tt", delay=0, transfer="5호선", fast="1-1")
    assert "5호선으로 갈아탈 역이에요 · 빠른 환승 1-1." in a1
    a2 = M.alight2("공덕", remaining=2, eta=H(8, 40), now=H(8, 38), transfer="5호선", fast="1-1")
    assert "5호선으로 갈아탈 준비하세요 · 빠른 환승 1-1 (약 2분)" in a2
    assert "빠른 환승" not in M.alight1("공덕", 3, H(8, 40), "tt", 0, transfer="5호선")
    assert "5호선으로 갈아탈 역이에요." in M.alight1("공덕", 3, H(8, 40), "tt", 0, transfer="5호선")


def test_transfer_guide_names_train_next_and_arrival():
    t = M.transfer("공덕", "5호선", "마포", target_arr=H(8, 44), next_arr=H(8, 48), dest="여의도", dest_eta=H(8, 50), basis="tt", delay=0)
    assert "공덕에서 5호선" in t and "마포 방면" in t and "08:44 열차" in t and "다음 08:48" in t and "여의도 08:50" in t


def test_boarded_first_leg_mentions_transfer_plan():
    t = M.boarded("auto", H(8, 11), "6005", "공덕", eta=H(8, 39, 30), first_alert=H(8, 34, 30), basis="tt", delay=0, transfer=("5호선", "여의도", H(8, 50)))
    assert "공덕에서 5호선" in t and "여의도 08:50" in t


def test_line_particle_ro_after_vowel():
    assert "공항철도로 갈아탈 준비" in M.alight2("홍대입구", remaining=1, eta=H(8, 40), now=H(8, 38), transfer="공항철도")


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
