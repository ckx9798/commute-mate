from commute_mate import messages as M


def H(h, m, s=0):
    return h * 3600 + m * 60 + s


def R(h, m, pace, auto=False, delay=0, key=None):
    return M.DepartRow(H(h, m), delay, pace, auto, key or f"k{h}{m}")


def test_depart_list_matches_design_example():
    """12/15 설계 §1: 오늘(08:15:20 역 근처에서 [나가요]) 목록."""
    rows = [R(8, 19, "near"), R(8, 23, "run"), R(8, 28, "walk", auto=True)]
    assert M.depart_list(H(8, 15, 20), "월곡", rows, None).split("\n") == [
        "🚪 08:15 출발 · 월곡",
        "",
        "📍 08:19  역 근처라면",
        "🏃 08:23  뛰면",
        "🚶 08:28  걸어서 · 자동",
        "",
        "안 고르면 08:28 열차로 안내해요",
    ]


def test_depart_list_fast_label_delay_and_no_label_after_walk_time():
    rows = [R(8, 19, "fast", delay=70), R(8, 23, None, auto=True), R(8, 28, None)]
    lines = M.depart_list(H(8, 10), "월곡", rows, "빠른 환승 1-1 (공덕에서 5호선)").split("\n")
    assert lines[2:5] == ["🚶‍♂️ 08:19 +1분  빨리 걸으면", "▫️ 08:23  자동", "▫️ 08:28"]
    assert lines[-2:] == ["안 고르면 08:23 열차로 안내해요", "빠른 환승 1-1 (공덕에서 5호선)"]


def test_depart_picked_and_buttons():
    assert M.depart_picked(H(8, 15), "월곡", H(8, 19), [H(8, 23), H(8, 28)], None).split("\n") == [
        "🚪 08:15 출발 · 월곡", "", "✅ 08:19 열차로 안내할게요", "다음 열차 08:23 · 08:28",
    ]
    assert "다음 열차" not in M.depart_picked(H(8, 15), "월곡", H(8, 19), [], None)
    rows = [R(8, 19, "near", key="6078@30570"), R(8, 23, "run", key="6080@30840")]
    btn = M.depart_buttons(7, 2, rows)
    assert btn[0] == [("08:19", "v1:7:2:tg-6078@30570"), ("08:23", "v1:7:2:tg-6080@30840")]
    assert btn[1] == [("탔어요", "v1:7:2:board"), ("오늘 그만", "v1:7:2:cancel")]
    assert M.picked_buttons(7, 2) == [[("다른 열차", "v1:7:2:repick"), ("탔어요", "v1:7:2:board")], [("오늘 그만", "v1:7:2:cancel")]]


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


def test_transfer_list_matches_design_example():
    """12/17 설계: 공덕 08:38 하차, 환승 2분 1초. 5050(08:39)은 환승 시간 안이라 🏃, 자동은 첫 🚶."""
    rows = [R(8, 39, "run"), R(8, 44, "walk", auto=True, delay=120), R(8, 47, "walk", delay=120)]
    assert M.transfer_list("공덕", "5호선", "마포", rows, "여의도", H(8, 50)).split("\n") == [
        "🔁 공덕에서 5호선 갈아타기 (마포 방면)",
        "",
        "🏃 08:39  뛰면",
        "🚶 08:44 +2분  걸어서 · 자동",
        "🚶 08:47 +2분  걸어서",
        "",
        "안 고르면 08:44 열차로 안내해요",
        "여의도 08:50 도착 예정",
    ]
    assert "도착 예정" not in M.transfer_list("공덕", "5호선", "마포", rows, "여의도", None)


def test_transfer_picked():
    assert M.transfer_picked("공덕", "5호선", "마포", H(8, 39), [H(8, 44), H(8, 47)], "여의도", H(8, 46)).split("\n") == [
        "🔁 공덕에서 5호선 갈아타기 (마포 방면)", "", "✅ 08:39 열차로 안내할게요", "다음 열차 08:44 · 08:47", "여의도 08:46 도착 예정",
    ]


def test_boarded_first_leg_mentions_transfer_plan():
    t = M.boarded("auto", H(8, 11), "6005", "공덕", eta=H(8, 39, 30), first_alert=H(8, 34, 30), basis="tt", delay=0, transfer=("5호선", "여의도", H(8, 50)))
    assert "공덕에서 5호선" in t and "여의도 08:50" in t


def test_line_particle_ro_after_vowel():
    assert "공항철도로 갈아탈 준비" in M.alight2("홍대입구", transfer="공항철도")
    assert "공항철도로 갈아타요" in M.alight1("홍대입구", "신촌", eta=H(8, 40), basis="tt", delay=0, transfer="공항철도")


def test_boarded_has_no_fast_transfer():
    b = M.boarded("auto", H(8, 20), "6332", "공덕", H(8, 40), H(8, 35), "tt", 0, transfer=("5호선", "여의도", H(8, 50)))
    assert "공덕에서 5호선 갈아타기 → 여의도 08:50쯤 도착" in b and "빠른 환승" not in b


def test_cd_alert_says_train_comes_to_board_station():
    assert M.cd_alert(3, H(9, 6), "월곡") == "⏱ 09:06 열차가 3분 뒤 월곡에 와요"


def test_platform_message_names_train_and_fast_transfer():
    assert M.platform(H(9, 6)) == "🚇 09:06 열차가 들어왔어요. 타면 [탔어요]"
    assert M.platform(H(9, 6), ("공덕", "5호선", "1-1")) == "🚇 09:06 열차가 들어왔어요. 타면 [탔어요]\n빠른 환승 1-1 (공덕에서 5호선)"
