from dataclasses import replace as dc_replace
from datetime import date, datetime

import pytest

from commute_mate import messages as M
from commute_mate.clock import KST, FakeClock
from commute_mate.domain.lines import KRIC_LINES
from commute_mate.domain.session import State
from commute_mate.domain.stations import Station
from commute_mate.domain.timetable import TrainStop
from commute_mate.engine import Engine, EngineConfig
from commute_mate.messenger.base import SendUnknown
from commute_mate.messenger.fake import FakeMessenger
from commute_mate.seoul.errors import SeoulUnavailable
from commute_mate.store import Store

USER, DEV, STRANGER = 10, 99, 555

# 02호선 일부: FR 236 영등포구청 → 235 문래 → 234 신도림 → 233 대림 → 232 구디 → 231 신대방 → 230 신림
NAMES = {236: "영등포구청", 235: "문래", 234: "신도림", 233: "대림", 232: "구로디지털단지", 231: "신대방", 230: "신림"}
LINE = [Station(f"0{fr}", NAMES.get(fr, f"역{fr}"), str(fr), "02호선") for fr in range(201, 244)]  # 본선 순환 전체


def H(h, m, s=0):
    return h * 3600 + m * 60 + s


def build_schedules():
    """열차 i: 신도림 도착 08:00 + 4분×i, 정차 30초. 하류 역마다 +2분, 상류 역마다 -2분."""
    sched = {f"0{fr}": [] for fr in NAMES}
    for i in range(15):
        board_arr = H(8, 0) + 240 * i
        for fr in NAMES:
            offset = (234 - fr) * 120  # 하류(작은 FR)는 +, 상류는 -
            arr = board_arr + offset
            sched[f"0{fr}"].append(TrainStop(f"21{i:02d}", arr, arr + 30))
    return sched


# 신림선 일부: 406 신림 → 407 서원 → 408 서울대벤처타운 (2호선 신림에서 갈아탐)
SL_NAMES = {404: "보라매공원", 405: "당곡", 406: "신림", 407: "서원", 408: "서울대벤처타운", 409: "관악산"}
LINE_SL = [Station(f"4{fr}", SL_NAMES.get(fr, f"S{fr}"), str(fr), "신림선") for fr in range(401, 410)]


def build_sl_schedules():
    """열차 40ii: 신림 도착 08:20 + 5분×i, 정차 30초. 하류 역마다 +2분."""
    sched = {f"4{fr}": [] for fr in SL_NAMES}
    for i in range(10):
        board_arr = H(8, 20) + 300 * i
        for fr in SL_NAMES:
            arr = board_arr + (fr - 406) * 120
            sched[f"4{fr}"].append(TrainStop(f"40{i:02d}", arr, arr + 30))
    return sched


class FakeTimetables:
    def __init__(self):
        self.sched = {**build_schedules(), **build_sl_schedules()}

    async def stops(self, cd, week, inout):
        return self.sched.get(cd, [])


class FakePositions:
    def __init__(self):
        self.rows = []
        self.by_line: dict[str, list] = {}
        self.lines: list[str] = []
        self.fail = False
        self.calls = 0

    async def fetch(self, line_name):
        self.calls += 1
        self.lines.append(line_name)
        if self.fail:
            raise SeoulUnavailable("ERROR-336")
        return self.by_line.get(line_name, self.rows)


class FakeDirectory:
    async def find(self, name):
        q = name.strip().removesuffix("역")
        return [s for s in LINE if s.name == q]

    async def stations(self, line):
        return LINE_SL if line == "신림선" else LINE

    async def inout(self, line, board_cd, next_cd):
        return 1

    async def coords(self, cd):
        return {"0234": (37.508961, 126.891084)}.get(cd)  # 신도림

    async def unsupported_lines(self, name):
        return []

    async def has_trains(self, line, path_cds, inout=0):
        return True


ROUTE = {
    "line": "02호선", "board_cd": "0234", "next_cd": "0233", "alight_cd": "0230", "inout_tag": 1, "updn_line": "0",
    "stations": [{"cd": f"0{fr}", "name": NAMES[fr]} for fr in (234, 233, 232, 231, 230)],
    "distance_m": 600, "walk_s": 480, "run_s": 300, "depart_time": "08:10", "weekdays": [0, 1, 2, 3, 4], "baseline": "3-5",
}


ROUTE_X = {
    **ROUTE,
    "leg2": {
        "line": "신림선", "board_cd": "4406", "next_cd": "4407", "alight_cd": "4408", "inout_tag": 1, "updn_line": "0",
        "stations": [{"cd": f"4{fr}", "name": SL_NAMES[fr]} for fr in (406, 407, 408)], "transfer_s": 180,
        "xfer_src": "user",  # 사용자가 넣은 값: 공개 데이터로 덮지 않는다
    },
}


def kst(y, mo, d, h, mi, s=0):
    return datetime(y, mo, d, h, mi, s, tzinfo=KST)


@pytest.fixture
def env():
    clock = FakeClock(kst(2026, 12, 9, 7, 50))  # 수요일
    store = Store(":memory:")
    store.save_route(USER, ROUTE)
    msgr = FakeMessenger()
    pos = FakePositions()
    eng = Engine(store, msgr, clock, FakeTimetables(), pos, FakeDirectory(), EngineConfig(allowed={USER, DEV}, dev_chat_id=DEV))
    return eng, store, msgr, clock, pos


async def run_until(eng, clock, until, step=15):
    while clock.now() < until:
        clock.advance(step)
        await eng.minute_check()
        await eng.tick()


def session(store, date="2026-12-09"):
    return store.get_session(USER, date)


def cb_for(msgr, action):
    for s in reversed(msgr.sent):
        for row in s.buttons or []:
            for _, data in row:
                if data.endswith(":" + action):
                    return data
    raise AssertionError(f"no button {action}")


async def test_ping_once_at_t_minus_15(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    await run_until(eng, clock, kst(2026, 12, 9, 7, 54, 45))
    assert msgr.texts(USER) == []
    await run_until(eng, clock, kst(2026, 12, 9, 7, 57))
    pings = [t for t in msgr.texts(USER) if "곧 출근 시간" in t]
    assert len(pings) == 1


async def test_full_morning_without_realtime(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    await run_until(eng, clock, kst(2026, 12, 9, 8, 5))
    await eng.on_callback(USER, cb_for(msgr, "go"))
    await eng.tick()
    s = session(store)
    assert s.state is State.DEPARTING
    # 12/15: 판정 대신 출발 목록. 라벨은 [나가요] 시각에 집에서 나왔다고 본 힌트
    # 12/17: 자동 열차는 뛰면 탈 첫 열차(목록 2번째 줄). 전에는 걸어서 탈 첫 열차(08:16)였다
    listing = [x for x in msgr.sent if x.text.startswith("🚪")][0]
    assert listing.text.split("\n") == [
        "🚪 08:05 출발 · 신도림", "", "📍 08:08  역 근처라면", "🏃 08:12  뛰면 · 자동", "🚶 08:16  걸어서", "", "안 고르면 08:12 열차로 안내해요",
    ]
    assert [t for t, _ in listing.buttons[0]] == ["08:08", "08:12", "08:16"]

    await run_until(eng, clock, kst(2026, 12, 9, 8, 11, 30))
    cds = [t for t in msgr.texts(USER) if t.startswith("⏱")]
    assert cds == ["⏱ 08:12 열차가 3분 뒤 신도림에 와요", "⏱ 08:12 열차가 2분 뒤 신도림에 와요", "⏱ 08:12 열차가 1분 뒤 신도림에 와요"]

    # [탔어요]를 안 눌러도 목표 열차 출발 예정 + 60초가 지나면 자동 탑승
    await run_until(eng, clock, kst(2026, 12, 9, 8, 13, 45))
    s = session(store)
    assert s.state is State.RIDING and s.board_mode == "auto" and s.train_key.startswith("2103@")
    boarded = [t for t in msgr.texts(USER) if "탄 걸로 볼게요" in t][0]
    assert "신림 08:19 도착 예정" in boarded and "첫 알림 08:16" in boarded  # 1차 = 2정거장 전 구로디지털단지 도착
    assert "이전 열차 탔어요" not in boarded
    assert any(t.startswith(M.CHOOSE_HEAD) for t in msgr.texts(USER))  # 뛰어서 이전 열차를 탔을 수도 있어 묻는다

    await run_until(eng, clock, kst(2026, 12, 9, 8, 16, 5))
    first = [x for x in msgr.sent if x.chat_id == USER and x.text.startswith("🔔")]
    assert [x.text for x in first] == ["🔔 구로디지털단지예요. 2정거장 뒤 신림에서 내려요 (08:19 도착 예정 · 시간표 기준)"]
    assert first[0].buttons is None and session(store).state is State.RIDING
    await run_until(eng, clock, kst(2026, 12, 9, 8, 18, 5))
    assert msgr.texts(USER)[-1] == "🔔 다음 역이 신림이에요. 내릴 준비하세요"  # 앞 역(신대방) 도착
    assert session(store).state is State.ALIGHTING
    await run_until(eng, clock, kst(2026, 12, 9, 8, 21))
    alerts = [t for t in msgr.texts(USER) if t.startswith("🔔")]
    assert len(alerts) == 2  # 12/10: 30초 간격 반복이 같은 문장으로 와서 두 번 온 것처럼 보였다 → 반복 없음
    assert msgr.texts(USER)[-1] == M.END
    assert session(store).state is State.DONE


async def test_no_ping_on_holiday_or_unregistered_day(env):
    eng, store, msgr, clock, pos = env
    clock.set(kst(2026, 12, 25, 7, 50))  # 성탄절(금)
    await run_until(eng, clock, kst(2026, 12, 25, 8, 0))
    clock.set(kst(2026, 12, 12, 7, 50))  # 토요일
    await run_until(eng, clock, kst(2026, 12, 12, 8, 0))
    assert msgr.texts(USER) == []


async def test_ping_recovered_after_late_start_but_not_after_window(env):
    eng, store, msgr, clock, pos = env
    clock.set(kst(2026, 12, 9, 8, 2))  # 핑 시각(07:55)에 꺼져 있었음
    await eng.minute_check()
    assert sum("곧 출근 시간" in t for t in msgr.texts(USER)) == 1
    clock.set(kst(2026, 12, 10, 8, 41))  # 다음 날, 출근 시각 +31분
    await eng.minute_check()
    assert sum("곧 출근 시간" in t for t in msgr.texts(USER)) == 1


async def test_stranger_gets_nothing_and_dev_sees_chat_id(env):
    eng, store, msgr, clock, pos = env
    await eng.on_text(STRANGER, "/start")
    await eng.on_text(STRANGER, "나가요")
    assert msgr.texts(STRANGER) == []
    assert any(str(STRANGER) in t for t in msgr.texts(DEV))
    toast = await eng.on_callback(STRANGER, "v1:1:0:go")
    assert toast is None and msgr.texts(STRANGER) == []


async def test_text_go_exact_match_only(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "안 나가요")
    assert session(store) is None or session(store).state is not State.DEPARTING
    await eng.on_text(USER, "나가요")
    assert session(store).state is State.DEPARTING


async def test_orphan_claim_is_resent_once_for_alight_alert(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await eng.on_text(USER, "탔어요")
    s = session(store)
    assert s.state is State.RIDING
    # 프로세스가 1차 알림을 선점한 직후 죽었다고 치자
    store.claim(s.id, s.version, "alight1", 1)
    fresh = Engine(store, msgr, clock, FakeTimetables(), pos, FakeDirectory(), EngineConfig(allowed={USER, DEV}, dev_chat_id=DEV))
    await fresh.recover()
    assert store.status(s.id, s.version, "alight1", 1) == "unknown"
    first_alert = [t for t in msgr.texts(USER) if "첫 알림" in t][0].split("첫 알림 ")[1][:5]
    hh, mm = map(int, first_alert.split(":"))
    clock.set(kst(2026, 12, 9, hh, mm, 59))
    await fresh.tick()
    await fresh.tick()
    assert sum("2정거장 뒤" in t for t in msgr.texts(USER)) == 1
    assert store.status(s.id, s.version, "alight1", 1) == "sent"


async def test_ping_unknown_is_resent_once(env):
    # 07:55에 집 인터넷이 잠깐 끊겨 TimedOut이 나도 그날 핑은 한 번 다시 간다
    eng, store, msgr, clock, pos = env
    clock.set(kst(2026, 12, 9, 7, 55, 10))
    msgr.fail_next = [SendUnknown]
    await eng.minute_check()
    await eng.minute_check()
    await eng.minute_check()
    assert sum("곧 출근 시간" in t for t in msgr.texts(USER)) == 1


async def test_realtime_delay_moves_target_and_labels_basis(env):
    eng, store, msgr, clock, pos = env
    store.save_route(USER, {**ROUTE, "walk_s": 120, "run_s": 60})
    clock.set(kst(2026, 12, 9, 8, 5, 10))
    # 2102: 영등포구청 도착 예정 08:04:00 → 실제 08:05:00 (+60초). 신도림 예정 08:08 → 예상 08:09
    pos.rows = [{"updnLine": "0", "statnId": "1002000236", "statnNm": "영등포구청", "trainNo": "2102", "trainSttus": "1", "recptnDt": "2026-12-09 08:05:00"}]
    await eng.on_text(USER, "나가요")
    await eng.tick()
    text = [x for x in msgr.sent if x.text.startswith("🚪")][0].text
    assert "🚶 08:09 +1분  걸어서 · 자동" in text


async def test_next_boarded_switches_train(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await eng.tick()
    clock.set(kst(2026, 12, 9, 8, 12, 20))
    await eng.on_text(USER, "탔어요")
    s1 = session(store)
    await eng.on_callback(USER, cb_for(msgr, "other"))
    nxt = [d for d in msgr.button_data() if ":pk-2104@" in d]
    assert nxt
    await eng.on_callback(USER, nxt[0])
    s2 = session(store)
    assert s2.version == s1.version + 1 and s2.train_key.startswith("2104@")
    old = M.cb(s1.id, s1.version, "other")
    assert await eng.on_callback(USER, old) == M.STALE


async def test_onboarding_through_engine_saves_route_and_sends_test_alert():
    clock = FakeClock(kst(2026, 12, 8, 20, 0))
    store = Store(":memory:")
    msgr = FakeMessenger()
    eng = Engine(store, msgr, clock, FakeTimetables(), FakePositions(), FakeDirectory(), EngineConfig(allowed={USER}, dev_chat_id=None))
    await eng.on_text(USER, "/start")
    for inp in ["신도림"]:
        await eng.on_text(USER, inp)
    for data in ["ob|dir:0233"]:
        await eng.on_callback(USER, data)
    await eng.on_text(USER, "신림")
    for data in ["ob|dist:600", "ob|times:ok"]:
        await eng.on_callback(USER, data)
    await eng.on_text(USER, "8:10")
    for data in ["ob|days:weekdays", "ob|base:1-2", "ob|save"]:
        await eng.on_callback(USER, data)
    route = store.get_route(USER)
    assert route and route["alight_cd"] == "0230" and route["walk_s"] == 620
    assert msgr.texts(USER)[-1] == M.TEST_ALERT[0]
    assert store.get_onboarding(USER) is None


async def test_feed_dies_after_target_seen_still_boards_and_alerts(env):
    # C2: 목표 열차가 상류에서 한 번 보인 뒤 위치 API가 계속 실패해도 시간표 기준으로 넘어가야 한다
    eng, store, msgr, clock, pos = env
    clock.set(kst(2026, 12, 9, 8, 9))  # 08:12는 📍, 08:16이 🏃 → 자동 08:16
    pos.rows = [{"updnLine": "0", "statnId": "1002000236", "statnNm": "영등포구청", "trainNo": "2104", "trainSttus": "1", "recptnDt": "2026-12-09 08:04:30"}]
    await eng.on_text(USER, "나가요")
    await eng.tick()
    pos.fail = True
    await run_until(eng, clock, kst(2026, 12, 9, 8, 30))
    s = session(store)
    assert s.state in (State.RIDING, State.ALIGHTING, State.DONE) and s.train_key and s.train_key.startswith("2104@")
    assert any("2정거장 뒤 신림" in t for t in msgr.texts(USER))


async def test_frozen_feed_does_not_block_forever(env):
    # C2 변형: 응답은 오지만 같은 관측만 반복(기록 시각 갱신 없음) → 예정 출발 10분 뒤엔 탑승 처리
    eng, store, msgr, clock, pos = env
    clock.set(kst(2026, 12, 9, 8, 5))
    pos.rows = [{"updnLine": "0", "statnId": "1002000236", "statnNm": "영등포구청", "trainNo": "2104", "trainSttus": "1", "recptnDt": "2026-12-09 08:12:00"}]
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 30))
    s = session(store)
    assert s.state is not State.DEPARTING


async def test_tap_when_earlier_run_train_at_platform_picks_that_train(env):
    # C3: "뛰면 08:12도 가능"을 보고 뛰어서 08:12 열차를 타고 누르면 08:12 열차로 잡아야 한다
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await eng.tick()
    clock.set(kst(2026, 12, 9, 8, 12, 20))
    await eng.on_callback(USER, cb_for(msgr, "board"))
    s = session(store)
    assert s.train_key.startswith("2103@")
    boarded = [t for t in msgr.texts(USER) if "탑승 확인" in t][0]
    assert "08:12 열차(2103호)" in boarded and "신림 08:19 도착 예정" in boarded
    assert "v1:" in cb_for(msgr, "other")


async def test_stale_onboarding_button_after_registration_does_not_hijack_text(env):
    # I1: 등록이 끝난 뒤 채팅에 남은 온보딩 버튼을 눌러도 "나가요"가 계속 동작해야 한다
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_callback(USER, "ob|times:ok")
    await eng.on_text(USER, "나가요")
    assert session(store).state is State.DEPARTING


async def test_go_words_win_over_unfinished_onboarding_when_route_exists(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "/start")  # 재등록을 시작만 하고 방치
    await eng.on_text(USER, "나가요")
    assert session(store).state is State.DEPARTING


async def test_queued_go_text_uses_sent_time(env):
    # I4: 봇이 꺼져 있던 08:00에 보낸 "나가요"를 08:15에 처리해도 집을 나선 시각은 08:00
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 15))
    await eng.on_text(USER, "나가요", sent_at=kst(2026, 12, 9, 8, 0))
    assert session(store).left_home_at == H(8, 0)


class DeadDirectory(FakeDirectory):
    async def stations(self, line):
        raise SeoulUnavailable("ERROR-500")


async def test_go_without_train_info_tells_user_once():
    # I3: 역 정보를 못 받으면 [나가요]에 무반응이 아니라 안내를 한 번 보낸다
    clock = FakeClock(kst(2026, 12, 9, 8, 5))
    store = Store(":memory:")
    store.save_route(USER, ROUTE)
    msgr = FakeMessenger()
    pos = FakePositions()
    eng = Engine(store, msgr, clock, FakeTimetables(), pos, DeadDirectory(), EngineConfig(allowed={USER}, dev_chat_id=None))
    await eng.on_text(USER, "나가요")
    await eng.tick()
    await eng.tick()
    assert sum("열차 정보를" in t for t in msgr.texts(USER)) == 1


# ---- 환승 (2호선 신도림 → 신림 → 신림선 서울대벤처타운) ----

@pytest.fixture
def xenv(env):
    eng, store, msgr, clock, pos = env
    store.save_route(USER, ROUTE_X)
    return env


async def test_transfer_morning_without_realtime(xenv):
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    await run_until(eng, clock, kst(2026, 12, 9, 8, 9))  # 08:12는 📍, 08:16이 🏃 → 자동 08:16
    assert any("서울대벤처타운까지 챙겨" in t for t in msgr.texts(USER))
    await eng.on_callback(USER, cb_for(msgr, "go"))
    # 1구간: 08:16 열차 → 신림 08:24 도착. 환승 3분 → 08:27 이후 첫 신림선 열차는 08:30(4002), 서울대벤처타운 08:34(안전 여유 30초 → 08:33)
    await run_until(eng, clock, kst(2026, 12, 9, 8, 18))
    boarded = [t for t in msgr.texts(USER) if t.startswith("✅")]
    assert len(boarded) == 1 and "신림에서 신림선 갈아타기 → 서울대벤처타운 08:33쯤 도착" in boarded[0]
    await run_until(eng, clock, kst(2026, 12, 9, 8, 24, 15))
    assert any("신림선으로 갈아탈 준비" in t for t in msgr.texts(USER))
    assert M.END not in msgr.texts(USER)
    assert session(store).leg == 1  # 12/22: '갈아탈 준비' 알림과 함께 환승 단계로 넘어간다(환승 목록을 같이 보냄)
    await run_until(eng, clock, kst(2026, 12, 9, 8, 25))
    s = session(store)
    assert s.state is State.TRANSFERRING and s.leg == 1 and s.xfer_at == H(8, 24)
    # 12/17: 환승 안내도 열차 목록. 하차 시각(08:24)부터 3대, 환승 3분(08:27) 전에 떠나는 4001은 🏃, 자동은 첫 🚶
    guide = [x for x in msgr.sent if x.chat_id == USER and x.text.startswith("🔁")]
    assert len(guide) == 1
    assert guide[0].text.split("\n") == [
        "🔁 신림에서 신림선 갈아타기 (서원 방면)", "", "🏃 08:25  뛰면", "🚶 08:30  걸어서 · 자동", "🚶 08:35  걸어서", "",
        "안 고르면 08:30 열차로 안내해요", "서울대벤처타운 08:33 도착 예정",
    ]
    assert [t for t, _ in guide[0].buttons[0]] == ["08:25", "08:30", "08:35"]
    assert labels(guide[0])[3:] == ["탔어요", "오늘 그만"]
    # 2구간: 08:30:30 출발 + 60초 뒤 자동 탑승
    await run_until(eng, clock, kst(2026, 12, 9, 8, 32))
    s = session(store)
    assert s.state in (State.RIDING, State.ALIGHTING) and s.leg == 1 and s.train_key.startswith("4002@")
    assert any(t.startswith("✅ 08:30 열차(4002호)") for t in msgr.texts(USER))
    await run_until(eng, clock, kst(2026, 12, 9, 8, 36))
    texts = msgr.texts(USER)
    assert any("서울대벤처타운이에요. 내릴 준비" in t for t in texts)
    assert texts.count(M.END) == 1 and texts[-1] == M.END
    assert session(store).state is State.DONE


async def test_transfer_list_goes_out_with_get_ready_alert(xenv):
    """12/22: 환승 목록은 '다음 역이 …이에요. …으로 갈아탈 준비하세요'와 같은 때 바로 보낸다.
    환승역에 닿은 뒤(실시간으로 도착이 보이거나 예상 도착 + 60초)에 보내면 2분쯤 늦다(09:32 준비 알림, 09:34 목록)."""
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 9))  # 자동 08:16 → 신림 08:24 도착
    await eng.on_text(USER, "나가요")
    while not any("신림선으로 갈아탈 준비" in t for t in msgr.texts(USER)):
        assert clock.now() < kst(2026, 12, 9, 8, 24)
        clock.advance(15)
        await eng.tick()
    assert clock.now() < kst(2026, 12, 9, 8, 24)  # 환승역(신림) 도착 전
    texts = msgr.texts(USER)
    i = next(k for k, t in enumerate(texts) if "신림선으로 갈아탈 준비" in t)
    assert texts[i + 1:] and texts[i + 1].startswith("🔁 신림에서 신림선 갈아타기")  # 바로 다음 메시지
    s = session(store)
    assert s.state is State.TRANSFERRING and s.leg == 1 and s.xfer_at == H(8, 24)  # 환승역 도착은 예상 시각
    assert guides(msgr)[0].text.split("\n")[2:5] == ["🏃 08:25  뛰면", "🚶 08:30  걸어서 · 자동", "🚶 08:35  걸어서"]
    await run_until(eng, clock, kst(2026, 12, 9, 8, 26))
    assert len(guides(msgr)) == 1  # 도착해도 목록을 다시 보내지 않는다


async def test_transfer_list_follows_late_first_leg_train_until_transfer_station(xenv):
    """12/23: 환승 목록을 '갈아탈 준비'와 함께 먼저 보낸 뒤에도 1구간 열차를 환승역에 닿을 때까지 따라간다.
    늦어지면 환승역 도착 시각을 고치고 🚶/🏃와 자동 열차를 다시 고른다. 닿은 것이 보이면 그 시각으로 정한다."""
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 9))  # 자동 08:16(2104) → 신림 08:24 도착 예정
    await eng.on_text(USER, "나가요")
    while not guides(msgr):
        assert clock.now() < kst(2026, 12, 9, 8, 24)
        clock.advance(15)
        await eng.tick()
    assert session(store).xfer_at == H(8, 24)
    assert guides(msgr)[0].text.split("\n")[2:5] == ["🏃 08:25  뛰면", "🚶 08:30  걸어서 · 자동", "🚶 08:35  걸어서"]
    # 위치 조회가 살아나 보니 2104는 이제야 대림(시간표 08:18)에 닿았다: 4분 늦음 → 신림 08:28 도착, 환승 3분 → 08:31
    pos.fail = False
    pos.by_line["신림선"] = []
    pos.rows = [{"updnLine": "0", "statnId": "1002000233", "statnNm": "대림", "trainNo": "2104", "trainSttus": "1", "recptnDt": "2026-12-09 08:22:00"}]
    await run_until(eng, clock, kst(2026, 12, 9, 8, 23))
    s = session(store)
    assert s.state is State.TRANSFERRING and s.xfer_at == H(8, 28)
    g = guides(msgr)
    assert len(g) == 2  # 자동 열차가 바뀌면 새 메시지(알림이 울리게)
    assert g[1].text.split("\n")[2:] == [
        "🏃 08:30  뛰면", "🚶 08:35  걸어서 · 자동", "🚶 08:40  걸어서", "", "안 고르면 08:35 열차로 안내해요", "서울대벤처타운 08:38 도착 예정",
    ]
    # 신림 도착(08:28:20)이 보이면 그 시각으로 정하고 더 따라가지 않는다
    await run_until(eng, clock, kst(2026, 12, 9, 8, 28))
    pos.rows = [{"updnLine": "0", "statnId": "1002000230", "statnNm": "신림", "trainNo": "2104", "trainSttus": "1", "recptnDt": "2026-12-09 08:28:20"}]
    await run_until(eng, clock, kst(2026, 12, 9, 8, 29))
    s = session(store)
    assert s.xfer_at == H(8, 28, 20) and s.xfer_train is None
    # 4002(08:30)는 탈 수 없었다: 4003을 타고 간다
    await run_until(eng, clock, kst(2026, 12, 9, 8, 38))
    s = session(store)
    assert s.leg == 1 and s.train_key.startswith("4003@")


async def test_tap_during_transfer_boards_second_line_train(xenv):
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 25))
    assert session(store).state is State.TRANSFERRING
    # 뛰어서 08:25:30 열차(4001)를 탄 경우: 승강장에 있던 열차를 고른다
    clock.set(kst(2026, 12, 9, 8, 26))
    await eng.on_text(USER, "탔어요")
    s = session(store)
    assert s.state is State.RIDING and s.leg == 1 and s.train_key.startswith("4001@")


def guides(msgr):
    return [x for x in msgr.sent if x.chat_id == USER and x.text.startswith("🔁")]


def tap_time(msgr, sent, hhmm):
    return [d for t, d in sent.buttons[0] if t == hhmm][0]


async def at_transfer(eng, clock, until=(8, 25)):
    clock.set(kst(2026, 12, 9, 8, 9))  # 08:12는 📍, 08:16이 🏃 → 자동 08:16 → 신림 08:24 도착
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, *until))


async def test_pick_during_transfer_edits_guide(xenv):
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    await at_transfer(eng, clock)
    await eng.on_callback(USER, tap_time(msgr, guides(msgr)[0], "08:35"))
    g = guides(msgr)
    assert len(g) == 1  # 같은 안내를 고쳐 쓴다
    assert g[0].edits[-1].split("\n")[2:] == ["✅ 08:35 열차로 안내할게요", "다음 열차 08:40 · 08:45", "서울대벤처타운 08:38 도착 예정"]
    assert labels(g[0]) == ["다른 열차", "탔어요", "오늘 그만"]  # 첫 열차 목록에서 고른 뒤와 같은 버튼
    s = session(store)
    assert s.target_key.startswith("4003@") and s.target_judgment == "user"


async def test_pick_run_train_during_transfer_boards_it(xenv):
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    await at_transfer(eng, clock)
    await eng.on_callback(USER, tap_time(msgr, guides(msgr)[0], "08:25"))  # 🏃 4001(08:25:30 출발)
    await run_until(eng, clock, kst(2026, 12, 9, 8, 27))
    s = session(store)
    assert s.state in (State.RIDING, State.ALIGHTING) and s.leg == 1 and s.train_key.startswith("4001@")
    assert any(t.startswith("✅ 08:25 열차(4001호)") for t in msgr.texts(USER))


async def test_repick_during_transfer_returns_to_list(xenv):
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    await at_transfer(eng, clock)
    await eng.on_callback(USER, tap_time(msgr, guides(msgr)[0], "08:35"))
    await eng.on_callback(USER, cb_for(msgr, "repick"))
    g = guides(msgr)
    assert len(g) == 1  # 새 메시지가 아니라 목록으로 고쳐 쓴다
    assert "🚶 08:30  걸어서 · 자동" in g[0].edits[-1] and "안 고르면 08:30 열차로 안내해요" in g[0].edits[-1]
    s = session(store)
    assert s.target_key.startswith("4002@") and s.target_judgment != "user"


async def test_pick_departed_train_during_transfer_is_refused(xenv):
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    await at_transfer(eng, clock)
    btn = tap_time(msgr, guides(msgr)[0], "08:25")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 27))  # 4001은 떠났다
    assert await eng.on_callback(USER, btn) == M.TRAIN_GONE
    s = session(store)
    assert s.state is State.TRANSFERRING and s.target_key.startswith("4002@")


async def test_transfer_list_appends_auto_train_beyond_three(xenv):
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    store.save_route(USER, {**ROUTE_X, "leg2": {**ROUTE_X["leg2"], "transfer_s": 900}})  # 08:24 + 15분 = 08:39
    await at_transfer(eng, clock)
    assert guides(msgr)[0].text.split("\n")[2:6] == ["🏃 08:25  뛰면", "🏃 08:30  뛰면", "🏃 08:35  뛰면", "🚶 08:40  걸어서 · 자동"]
    assert [t for t, _ in guides(msgr)[0].buttons[0]] == ["08:25", "08:30", "08:35", "08:40"]


async def test_transfer_list_skips_train_already_due_to_leave(xenv):
    # 리뷰: 시간표상 08:20:30에 떠난 4000이 떠난 뒤에도 첫 줄 🏃로 남으면 안 된다.
    # 12/22부터 목록은 '갈아탈 준비'(08:18) 때 나가므로 그때는 아직 안 떠난 4000이 🏃로 보이고, 떠나면 고쳐 쓰기로 빠진다
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))  # 자동 08:12 → 신림 08:20 도착
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 19))
    g = guides(msgr)
    assert len(g) == 1 and session(store).xfer_at == H(8, 20)
    assert g[0].text.split("\n")[2:4] == ["🏃 08:20  뛰면", "🚶 08:25  걸어서 · 자동"]
    await run_until(eng, clock, kst(2026, 12, 9, 8, 22))
    assert len(guides(msgr)) == 1
    assert g[0].edits[-1].split("\n")[2] == "🚶 08:25  걸어서 · 자동"
    assert [t for t, _ in g[0].buttons[0]] == ["08:25", "08:30", "08:35"]


async def test_transfer_labels_removed_after_transfer_time(xenv):
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    await at_transfer(eng, clock, until=(8, 27, 15))  # 환승 3분(08:27)이 지남, 4001은 떠남
    assert guides(msgr)[0].edits[-1].split("\n")[2:5] == ["▫️ 08:30  자동", "▫️ 08:35", "▫️ 08:40"]


async def test_second_leg_uses_its_own_line_realtime(xenv):
    # 신림선 실시간은 12/16 저녁부터 켬(번호 규칙). 이 테스트의 가짜 번호 40xx는 규칙 밖이라 그대로 맞춘다
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 9))  # 08:12는 📍, 08:16이 🏃 → 자동 08:16
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 25))
    assert session(store).state is State.TRANSFERRING
    pos.fail = False
    pos.by_line["신림선"] = []
    await run_until(eng, clock, kst(2026, 12, 9, 8, 30, 45))
    assert session(store).state is State.TRANSFERRING
    # 4002가 신림을 08:30:40에 출발한 것이 신림선 위치에 찍힌다 → 시간표 대체 판정(08:31:30)보다 먼저 탑승 처리
    pos.by_line["신림선"] = [{"updnLine": "0", "statnId": "1077000406", "statnNm": "신림", "trainNo": "4002", "trainSttus": "2", "recptnDt": "2026-12-09 08:30:40"}]
    await run_until(eng, clock, kst(2026, 12, 9, 8, 31, 15))
    s = session(store)
    assert s.state is State.RIDING and s.leg == 1 and s.train_key.startswith("4002@")
    assert "신림선" in pos.lines


async def test_start_blocked_while_transferring(xenv):
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 25))
    await eng.on_text(USER, "/start")
    assert "다시 등록할 수 없어요" in msgr.texts(USER)[-1]


async def test_tap_after_transfer_guide_expired_boards_second_line(xenv):
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 25))
    await run_until(eng, clock, kst(2026, 12, 9, 8, 25))
    s = session(store)
    from dataclasses import replace as _r
    store.save_session(_r(s, state=State.EXPIRED))  # 환승 안내가 시간 초과로 끝난 상태
    clock.set(kst(2026, 12, 9, 8, 36))
    await eng.on_text(USER, "탔어요")
    s = session(store)
    assert s.state is State.RIDING and s.leg == 1 and s.train_key.startswith("40")


async def test_two_stop_second_leg_has_only_get_off_alert(xenv):
    # 2구간 신림 → 서원 → 서울대벤처타운(2정거장): 1차 역이 승차역이라 1차 없이 "다음 역" 알림만
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 9))  # 08:12는 📍, 08:16이 🏃 → 자동 08:16
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 35))
    texts = msgr.texts(USER)
    boarded2 = [t for t in texts if t.startswith("✅ 08:30")][0]
    assert "첫 알림 08:32" in boarded2  # 서원 도착
    assert not any("2정거장 뒤 서울대벤처타운" in t for t in texts)
    assert "🔔 다음 역이 서울대벤처타운이에요. 내릴 준비하세요" in texts and texts[-1] == M.END


async def test_late_auto_boarding_skips_first_alert_already_past(env):
    # 2104(신도림 08:16:30 출발) → 신림 4정거장. 1차 = 구로디지털단지 08:20.
    # 출발 기록이 늦게 와서 08:20 넘어 탑승 처리되면 1차는 건너뛰고 탑승 메시지가 대신한다
    eng, store, msgr, clock, pos = env
    clock.set(kst(2026, 12, 9, 8, 9))  # 08:12는 📍, 08:16이 🏃 → 자동 08:16
    pos.rows = [{"updnLine": "0", "statnId": "1002000234", "statnNm": "신도림", "trainNo": "2104", "trainSttus": "1",
                 "recptnDt": "2026-12-09 08:16:00"}]
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 20, 10))
    assert session(store).state is State.DEPARTING  # 아직 출발 증거가 없다
    pos.rows = [{"updnLine": "0", "statnId": "1002000232", "statnNm": "구로디지털단지", "trainNo": "2104", "trainSttus": "1",
                 "recptnDt": "2026-12-09 08:20:00"}]
    await run_until(eng, clock, kst(2026, 12, 9, 8, 25))
    texts = msgr.texts(USER)
    boarded = [t for t in texts if "탄 걸로 볼게요" in t][0]
    assert "첫 알림 08:22" in boarded  # 2차(신대방 도착)
    assert not any("2정거장 뒤 신림" in t for t in texts)
    assert "🔔 다음 역이 신림이에요. 내릴 준비하세요" in texts


async def test_three_stop_second_leg_has_only_get_off_alert(xenv):
    # 2구간 신림 → 서원 → 서울대벤처타운 → 관악산(3정거장): 1차(서원)는 타자마자라 보내지 않는다
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    leg2 = {**ROUTE_X["leg2"], "alight_cd": "4409", "stations": [{"cd": f"4{fr}", "name": SL_NAMES[fr]} for fr in (406, 407, 408, 409)]}
    store.save_route(USER, {**ROUTE_X, "leg2": leg2})
    clock.set(kst(2026, 12, 9, 8, 9))  # 08:12는 📍, 08:16이 🏃 → 자동 08:16
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 37))
    texts = msgr.texts(USER)
    boarded2 = [t for t in texts if t.startswith("✅ 08:30")][0]
    assert "첫 알림 08:34" in boarded2  # 서울대벤처타운 도착
    assert not any("2정거장 뒤 관악산" in t for t in texts)
    assert "🔔 다음 역이 관악산이에요. 내릴 준비하세요" in texts and texts[-1] == M.END


async def test_stale_ack_from_first_leg_does_not_mute_second_leg(xenv):
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 9))  # 08:12는 📍, 08:16이 🏃 → 자동 08:16
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 20))  # 12/22: 08:22 '갈아탈 준비' 때 2구간으로 넘어가므로 그 전에 잡는다
    s1 = session(store)
    assert s1.leg == 0
    old_ack = M.cb(s1.id, s1.version, "ack")  # 예전 버전 하차 알림의 [확인](반복 알림을 없애기 전 메시지)
    await run_until(eng, clock, kst(2026, 12, 9, 8, 31, 45))
    assert session(store).leg == 1 and session(store).state is State.RIDING
    assert await eng.on_callback(USER, old_ack) == M.STALE
    assert not session(store).acked


async def test_next_without_target_picks_upcoming_train_not_first_of_day(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 29))
    await eng.on_text(USER, "나가요")
    from dataclasses import replace as _r
    store.save_session(_r(session(store), target_key=None))  # 목표를 못 고른 상태(열차 정보 없음 안내 뒤)
    clock.set(kst(2026, 12, 9, 8, 30))
    s = session(store)
    await eng.on_callback(USER, M.cb(s.id, s.version, "next"))  # 지난 메시지의 [다음 열차 탈게요]
    s = session(store)
    assert s.state is State.DEPARTING
    assert int(s.target_key.split("@")[1]) >= H(8, 30)


# ---- 12/9 아침: 열차 판정 버그 (B1, B2) ----

async def test_tap_on_delayed_earlier_train_without_realtime(env):
    # B2: 08:05 나가요, 뛰면 08:10 도착. 2102(예정 출발 08:08:30)가 지연돼 08:09:50에 승강장에 있었다
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await eng.tick()
    clock.set(kst(2026, 12, 9, 8, 9, 50))
    await eng.on_text(USER, "탔어요")
    assert session(store).train_key.startswith("2102@")
    assert not any("어느 열차" in t for t in msgr.texts(USER))  # 탔을 법한 열차가 하나뿐이면 묻지 않는다


async def test_late_tap_never_picks_train_not_yet_arrived(env):
    # B1: 08:14:30에 누름. 목표 2104는 08:16에야 온다. 탄 열차는 막 떠난 2103
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await eng.tick()
    clock.set(kst(2026, 12, 9, 8, 14, 30))
    await eng.on_text(USER, "탔어요")
    assert session(store).train_key.startswith("2103@")
    assert not any("어느 열차" in t for t in msgr.texts(USER))


# ---- 애매하면 묻기, [다른 열차 탔어요]·[오늘 그만]·[되돌리기] ----

def labels(sent):
    return [label for row in sent.buttons or [] for label, _ in row]


def choose_msgs(msgr):
    return [x for x in msgr.sent if x.text.startswith(M.CHOOSE_HEAD)]


async def test_tap_with_two_plausible_trains_asks(env):
    # 12/9 아침 재현: 시간표 기준으로 08:08 열차가 지연돼 있었는지 알 수 없다 → 먼저 08:12로 정하고 묻는다
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await eng.tick()
    clock.set(kst(2026, 12, 9, 8, 12))
    await eng.on_text(USER, "탔어요")
    s1 = session(store)
    assert s1.train_key.startswith("2103@")
    ask = choose_msgs(msgr)
    assert len(ask) == 1
    assert any(lb.startswith("08:08") for lb in labels(ask[0])) and any(lb.startswith("08:12") for lb in labels(ask[0]))
    assert "아직 안 탔어요" in labels(ask[0])
    pk = [d for row in ask[0].buttons for _, d in row if ":pk-2102@" in d][0]
    assert await eng.on_callback(USER, pk) is None
    s2 = session(store)
    assert s2.train_key.startswith("2102@") and s2.version == s1.version + 1


async def test_auto_board_asks_when_earlier_train_possible(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 13, 45))
    assert session(store).train_key.startswith("2103@")  # 자동 = 🏃 08:12
    ask = choose_msgs(msgr)
    assert len(ask) == 1
    lbs = labels(ask[0])
    assert all(any(lb.startswith(t) for lb in lbs) for t in ("08:08", "08:12"))  # 08:08도 뛰어서 탈 수 있었다


async def test_other_button_lists_choices_and_unboard(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await eng.tick()
    clock.set(kst(2026, 12, 9, 8, 14, 30))
    await eng.on_text(USER, "탔어요")
    await eng.on_callback(USER, cb_for(msgr, "other"))
    assert msgr.sent[-1].text.startswith(M.CHOOSE_HEAD)
    await eng.on_callback(USER, cb_for(msgr, "unboard"))
    s = session(store)
    assert s.state is State.DEPARTING and s.train_key is None


async def test_cancel_button_on_countdown_then_undo(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    listing = [x for x in msgr.sent if x.text.startswith("🚪")][0]
    assert any(d.endswith(":cancel") for row in listing.buttons for _, d in row)
    await eng.on_callback(USER, cb_for(msgr, "cancel"))
    assert session(store).state is State.CANCELLED
    await eng.on_callback(USER, cb_for(msgr, "undo"))
    assert session(store).state is State.DEPARTING


async def test_stale_pick_after_change(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await eng.tick()
    clock.set(kst(2026, 12, 9, 8, 12))
    await eng.on_text(USER, "탔어요")
    ask = choose_msgs(msgr)[0]
    pks = [d for row in ask.buttons for _, d in row if ":pk-" in d]
    to_2102 = [d for d in pks if ":pk-2102@" in d][0]
    to_2103 = [d for d in pks if ":pk-2103@" in d][0]
    await eng.on_callback(USER, to_2102)
    assert session(store).train_key.startswith("2102@")
    assert await eng.on_callback(USER, to_2103) == M.STALE
    assert session(store).train_key.startswith("2102@")


async def test_unboard_on_second_leg_returns_to_transfer(xenv):
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 9))  # 08:12는 📍, 08:16이 🏃 → 자동 08:16
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 32))
    s = session(store)
    assert s.state in (State.RIDING, State.ALIGHTING) and s.leg == 1 and s.train_key.startswith("4002@")
    await eng.on_callback(USER, cb_for(msgr, "other"))
    await eng.on_callback(USER, cb_for(msgr, "unboard"))
    s = session(store)
    assert s.state is State.TRANSFERRING and s.leg == 1
    assert all(c.key.startswith("40") for c in await eng.train_choices(USER))
    # 이미 떠난 4002를 다시 목표로 잡아 곧바로 자동 탑승하지 않는다
    await run_until(eng, clock, kst(2026, 12, 9, 8, 33))
    s = session(store)
    assert s.state is State.TRANSFERRING and s.target_key.startswith("4003@")


# ---- /cmreset (개발자 전용) ----

async def test_cmreset_lets_dev_start_again(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    store.save_route(DEV, ROUTE)
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(DEV, "나가요")
    assert (await eng.change(DEV, "stop")).ok
    await eng.on_text(DEV, "/cmreset")
    assert store.get_session(DEV, "2026-12-09") is None
    assert msgr.texts(DEV)[-1] == M.RESET
    await eng.on_text(DEV, "나가요")
    assert store.get_session(DEV, "2026-12-09").state is State.DEPARTING


async def test_cmreset_ignored_for_non_dev(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await eng.on_text(USER, "/cmreset")
    assert session(store).state is State.DEPARTING
    assert msgr.texts(USER)[-1] == M.HELP


# ---- 환승 시간·빠른 환승 (공개 데이터) ----

async def test_old_route_is_filled_once_from_data(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    old = {**ROUTE_X, "leg2": {k: v for k, v in ROUTE_X["leg2"].items() if k != "xfer_src"}}  # 이 기능 전에 저장된 경로
    store.save_route(USER, old)
    await run_until(eng, clock, kst(2026, 12, 9, 8, 5))  # 출근 알림 때 열차 정보를 만들며 채운다
    leg2 = store.get_route(USER)["leg2"]
    # 2호선 신림 → 신림선: 데이터 73초 + 60초. 빠른 환승 데이터는 없다
    assert leg2["transfer_s"] == 133 and leg2["xfer_src"] == "data" and "fast_xfer" not in leg2


async def test_user_transfer_value_is_kept(xenv):
    eng, store, msgr, clock, pos = xenv
    pos.fail = True
    await run_until(eng, clock, kst(2026, 12, 9, 8, 5))
    leg2 = store.get_route(USER)["leg2"]
    assert leg2["transfer_s"] == 180 and leg2["xfer_src"] == "user"


async def test_fast_transfer_only_before_boarding(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    store.save_route(USER, {**ROUTE_X, "leg2": {**ROUTE_X["leg2"], "fast_xfer": "3-2"}})
    await run_until(eng, clock, kst(2026, 12, 9, 8, 9))  # 08:12는 📍, 08:16이 🏃 → 자동 08:16
    await eng.on_callback(USER, cb_for(msgr, "go"))
    await run_until(eng, clock, kst(2026, 12, 9, 8, 24, 15))
    texts = msgr.texts(USER)
    listing = [x for x in msgr.sent if x.text.startswith("🚪")][0]
    assert "빠른 환승 3-2 (신림에서 신림선)" in listing.text  # 타기 전에 알아야 그 칸에서 탄다
    boarded = [t for t in texts if t.startswith("✅")][0]
    assert "신림에서 신림선 갈아타기 → 서울대벤처타운 08:33쯤 도착" in boarded and "빠른 환승" not in boarded
    assert "🔔 다음 역이 신림이에요. 신림선으로 갈아탈 준비하세요" in texts
    assert not any("빠른 환승" in t for t in texts if t.startswith("🔔"))  # 하차 알림에는 싣지 않는다(사용자 결정 12/10)
    await run_until(eng, clock, kst(2026, 12, 9, 8, 36))
    leg2_boarded = [t for t in msgr.texts(USER) if t.startswith("✅ 08:30")]
    assert leg2_boarded and "빠른 환승" not in leg2_boarded[0]  # 2구간 탑승에는 붙이지 않는다


async def test_platform_arrival_is_a_new_message_after_countdown_alerts(env):
    """12/10 실사용: 승강장 도착을 위쪽 카운트다운 메시지에 고쳐 써서 3·2·1분 알림보다 먼저 온 것처럼 보였다."""
    eng, store, msgr, clock, pos = env
    pos.fail = True
    await run_until(eng, clock, kst(2026, 12, 9, 8, 5))
    await eng.on_callback(USER, cb_for(msgr, "go"))
    await run_until(eng, clock, kst(2026, 12, 9, 8, 12, 45))
    texts = msgr.texts(USER)
    arrived = [i for i, t in enumerate(texts) if "열차가 들어왔어요" in t]
    assert len(arrived) == 1 and texts[arrived[0]].startswith("🚇 08:12 열차가 들어왔어요")
    assert arrived[0] > texts.index("⏱ 08:12 열차가 1분 뒤 신도림에 와요")
    mine = [x for x in msgr.sent if x.chat_id == USER]
    assert mine[arrived[0]].buttons[0][0][0] == "탔어요"  # 맨 아래에서 바로 [탔어요]
    assert not any("들어왔어요" in e for x in msgr.sent for e in x.edits)  # 위쪽 메시지는 고쳐 쓰지 않는다


# ---------------------------------------------------------------- 집 위치(GPS)로 거리 재기
NEAR = (37.508961 + 0.0045, 126.891084)  # 신도림역에서 직선 500m → 걷는 길 어림 650m
FAR = (37.55, 126.95)  # 신도림역에서 직선 약 6.9km


async def test_home_location_updates_walk_and_run(env):
    from commute_mate.domain.onboarding import walk_run_from_distance

    eng, store, msgr, clock, pos = env
    assert eng.claims_text(USER, "집 위치") and not eng.claims_location(USER)
    await eng.on_text(USER, "집 위치")
    assert msgr.sent[-1].keyboard == "location" and msgr.sent[-1].text == M.home_ask("신도림")
    assert eng.claims_location(USER)
    await eng.on_location(USER, *NEAR)
    walk, run = walk_run_from_distance(650)
    route = store.get_route(USER)
    assert (route["distance_m"], route["walk_s"], route["run_s"]) == (650, walk, run)
    assert route["board_cd"] == "0234" and route["depart_time"] == "08:10"  # 다른 값은 그대로
    assert msgr.sent[-1].keyboard == "remove"
    assert msgr.sent[-1].text == M.home_saved("신도림", 650, 500, (480, 300), (walk, run))
    assert not eng.claims_location(USER)  # 한 번 받으면 끝


def test_home_saved_shows_before_and_after():
    assert M.home_saved("신도림", 650, 500, (480, 300), (662, 350)) == (
        "📍 집 → 신도림역 약 650m로 잡았어요. (직선 500m, 걷는 길은 어림)\n걸어서 8분 → 11분, 뛰면 5분 → 6분으로 바꿨어요."
    )


async def test_location_nobody_asked_for_is_ignored(env):
    eng, store, msgr, *_ = env
    await eng.on_location(USER, *NEAR)
    assert msgr.sent == [] and store.get_route(USER)["distance_m"] == 600


async def test_home_location_wait_expires(env):
    eng, store, msgr, clock, _ = env
    await eng.on_text(USER, "집 위치")
    clock.advance(31 * 60)
    assert not eng.claims_location(USER) and not eng.claims_text(USER, "취소")
    await eng.on_location(USER, *NEAR)
    assert store.get_route(USER)["distance_m"] == 600


async def test_home_location_cancel(env):
    eng, store, msgr, *_ = env
    assert not eng.claims_text(USER, "취소")  # 기다리는 중이 아니면 LLM으로
    await eng.on_text(USER, "집 위치")
    assert eng.claims_text(USER, "취소")
    await eng.on_text(USER, "취소")
    assert msgr.sent[-1].keyboard == "remove" and msgr.sent[-1].text == M.HOME_CANCELLED
    assert not eng.claims_location(USER) and store.get_route(USER)["distance_m"] == 600


async def test_home_location_far_away_keeps_waiting(env):
    eng, store, msgr, *_ = env
    await eng.on_text(USER, "집 위치")
    await eng.on_location(USER, *FAR)
    assert store.get_route(USER)["distance_m"] == 600
    assert msgr.sent[-1].keyboard == "location" and msgr.sent[-1].text == M.loc_far("신도림", 6910)
    assert eng.claims_location(USER)


async def test_home_location_coords_unavailable_keeps_waiting(env):
    eng, store, msgr, *_ = env

    async def down(cd):
        raise SeoulUnavailable("ERROR-500")

    eng.directory.coords = down
    await eng.on_text(USER, "집 위치")
    await eng.on_location(USER, *NEAR)
    assert store.get_route(USER)["distance_m"] == 600
    assert msgr.sent[-1].keyboard == "location" and msgr.sent[-1].text == M.LOC_UNAVAILABLE
    assert eng.claims_location(USER)


async def test_home_location_station_without_coords(env):
    eng, store, msgr, *_ = env

    async def none(cd):
        return None

    eng.directory.coords = none
    await eng.on_text(USER, "집 위치")
    await eng.on_location(USER, *NEAR)
    assert store.get_route(USER)["distance_m"] == 600
    assert msgr.sent[-1].keyboard == "remove" and msgr.sent[-1].text == M.loc_no_station("신도림")
    assert not eng.claims_location(USER)


async def test_home_location_without_route(env):
    eng, store, msgr, *_ = env
    store.db.execute("DELETE FROM routes")
    await eng.on_text(USER, "집 위치")
    assert msgr.texts(USER)[-1] == M.NO_ROUTE and not eng.claims_location(USER)


def test_stranger_home_location_not_claimed(env):
    eng, *_ = env
    assert not eng.claims_text(STRANGER, "집 위치") and not eng.claims_location(STRANGER)


async def test_home_location_mid_commute_drops_cached_train_info(env):
    eng, store, msgr, clock, pos = env
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    assert any(k[0] == USER for k in eng._ctxs)
    await eng.on_text(USER, "집 위치")
    await eng.on_location(USER, *NEAR)
    assert not any(k[0] == USER for k in eng._ctxs)  # 다음 틱부터 새 시간으로 판정


async def test_onboarding_distance_by_location_through_engine():
    from commute_mate.domain.onboarding import walk_run_from_distance

    clock = FakeClock(kst(2026, 12, 8, 20, 0))
    store = Store(":memory:")
    msgr = FakeMessenger()
    eng = Engine(store, msgr, clock, FakeTimetables(), FakePositions(), FakeDirectory(), EngineConfig(allowed={USER}, dev_chat_id=None))
    await eng.on_text(USER, "/start")
    await eng.on_text(USER, "신도림")
    await eng.on_callback(USER, "ob|dir:0233")
    await eng.on_text(USER, "신림")
    assert store.get_onboarding(USER)["step"] == "distance" and eng.claims_location(USER)  # 📎로 보낸 위치도 받는다
    await eng.on_callback(USER, "ob|dist:loc")
    assert msgr.sent[-1].keyboard == "location" and eng.claims_location(USER)
    await eng.on_location(USER, *NEAR)
    assert msgr.sent[-2].keyboard == "remove" and msgr.sent[-2].text == M.loc_measured("신도림", 650, 500)
    assert msgr.button_data(-1) == ["ob|times:ok", "ob|times:edit"]
    await eng.on_callback(USER, "ob|times:ok")
    await eng.on_text(USER, "8:10")
    for data in ["ob|days:weekdays", "ob|base:1-2", "ob|save"]:
        await eng.on_callback(USER, data)
    route = store.get_route(USER)
    assert route["distance_m"] == 650 and route["walk_s"] == walk_run_from_distance(650)[0]
    assert not eng.claims_location(USER)


async def test_onboarding_cancel_location_through_engine():
    clock = FakeClock(kst(2026, 12, 8, 20, 0))
    store = Store(":memory:")
    msgr = FakeMessenger()
    eng = Engine(store, msgr, clock, FakeTimetables(), FakePositions(), FakeDirectory(), EngineConfig(allowed={USER}, dev_chat_id=None))
    await eng.on_text(USER, "/start")
    await eng.on_text(USER, "신도림")
    await eng.on_callback(USER, "ob|dir:0233")
    await eng.on_text(USER, "신림")
    await eng.on_callback(USER, "ob|dist:loc")
    assert eng.claims_text(USER, "취소")
    await eng.on_text(USER, "취소")
    assert msgr.sent[-2].keyboard == "remove" and "ob|dist:800" in msgr.button_data(-1)
    assert store.get_onboarding(USER)["step"] == "distance"


async def test_first_alert_goes_early_when_train_seen_at_that_station(env):
    # 1차 역(구로디지털단지) 예정 08:20. 실시간으로 08:19에 그 역에 들어오는 것(진입)이 보이면 기다리지 않고 보낸다.
    # 진입 기록은 지연 추정에 쓰지 않으므로 예상 시각은 그대로다: 당겨 보내는 규칙만 시험한다
    eng, store, msgr, clock, pos = env
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    clock.set(kst(2026, 12, 9, 8, 16, 20))
    await eng.on_text(USER, "탔어요")
    assert session(store).train_key.startswith("2104@")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 19))
    assert not any("2정거장 뒤" in t for t in msgr.texts(USER))
    pos.rows = [{"updnLine": "0", "statnId": "1002000232", "statnNm": "구로디지털단지", "trainNo": "2104", "trainSttus": "0",
                 "recptnDt": "2026-12-09 08:19:00"}]
    await run_until(eng, clock, kst(2026, 12, 9, 8, 19, 45))
    assert any(t.startswith("🔔 구로디지털단지예요. 2정거장 뒤 신림") for t in msgr.texts(USER))


# ---- 12/15 출발 목록: 판단 대신 선택 ----

def listings(msgr):
    return [x for x in msgr.sent if x.chat_id == USER and x.text.startswith("🚪")]


async def test_pick_from_list_edits_it_and_counts_down_that_train(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    first = listings(msgr)[0]
    pick = [d for t, d in first.buttons[0] if t == "08:12"][0]
    assert await eng.on_callback(USER, pick) is None
    s = session(store)
    assert s.target_key.startswith("2103@") and s.target_judgment == "user"
    assert first.edits[-1].split("\n") == ["🚪 08:05 출발 · 신도림", "", "✅ 08:12 열차로 안내할게요", "다음 열차 08:16 · 08:20"]
    assert [d.rsplit(":", 1)[1] for row in first.buttons for _, d in row] == ["repick", "board", "cancel"]
    await run_until(eng, clock, kst(2026, 12, 9, 8, 11, 30))
    assert [t for t in msgr.texts(USER) if t.startswith("⏱")][-1] == "⏱ 08:12 열차가 1분 뒤 신도림에 와요"
    assert len(listings(msgr)) == 1  # 고쳐 쓰기만 했다


async def test_repick_returns_to_list(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    first = listings(msgr)[0]
    await eng.on_callback(USER, [d for t, d in first.buttons[0] if t == "08:16"][0])
    await eng.on_callback(USER, cb_for(msgr, "repick"))
    s = session(store)
    assert s.target_key.startswith("2103@") and s.target_judgment == "auto"
    assert "🏃 08:12  뛰면 · 자동" in first.edits[-1]


async def test_auto_train_is_fixed_until_it_departs(env):
    # 시뮬레이션(12/15): 자동 열차를 매번 다시 고르면 3분 전 알림을 보낸 뒤 다음 열차로 바뀌었다
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    auto = session(store).target_key
    for m in (8, 11, 13, 14):
        await run_until(eng, clock, kst(2026, 12, 9, 8, m))
        assert session(store).target_key == auto


async def test_labels_fixed_then_removed_after_walk_time(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 9))  # 08:08 열차가 지나 목록이 한 칸 밀림
    first = listings(msgr)[0]
    assert "🏃 08:12  뛰면 · 자동" in first.edits[-1] and "🚶 08:16  걸어서" in first.edits[-1]  # 4분 걸은 뒤에도 라벨은 그대로
    await run_until(eng, clock, kst(2026, 12, 9, 8, 13, 5))  # 걷기 8분이 지남
    assert first.edits[-1].split("\n")[2:4] == ["▫️ 08:12  자동", "▫️ 08:16"]


async def test_unboard_sends_fresh_list(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    clock.set(kst(2026, 12, 9, 8, 12, 20))
    await eng.on_text(USER, "탔어요")
    await eng.change(USER, "not_boarded")
    await eng.tick()
    assert len(listings(msgr)) == 2 and session(store).state is State.DEPARTING


async def test_tap_right_after_go_picks_train_at_platform(env):
    # 12/15: 역 근처에서 [나가요]를 누르고 곧 온 열차를 탔다. '나간 시각 + 뛰는 시간' 전 열차도 탄 열차로 잡아야 한다
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 6, 30))
    await eng.on_text(USER, "나가요")
    clock.set(kst(2026, 12, 9, 8, 8, 20))
    await eng.on_text(USER, "탔어요")
    s = session(store)
    assert s.state is State.RIDING and s.train_key.startswith("2102@")


async def test_list_send_failure_is_retried(env):
    from commute_mate.messenger.base import SendFailed
    eng, store, msgr, clock, pos = env
    # 실시간 조회는 정상(실패하면 개발자 알림이 먼저 나가 주입한 실패를 가져간다)
    clock.set(kst(2026, 12, 9, 8, 5))
    msgr.fail_next = [SendFailed]
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 5, 30))
    assert len(listings(msgr)) == 1


async def test_list_send_unknown_is_not_duplicated(env):
    # 리뷰: 결과 불명이면 실제로 갔을 수 있어 다시 보내면 목록이 두 개가 된다. 열차 알림은 계속 간다
    from commute_mate.messenger.base import SendUnknown
    eng, store, msgr, clock, pos = env
    # 실시간 조회는 정상(실패하면 개발자 알림이 먼저 나가 주입한 실패를 가져간다)
    clock.set(kst(2026, 12, 9, 8, 5))
    msgr.fail_next = [SendUnknown]
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 13, 30))
    assert len(listings(msgr)) == 0
    assert any(t.startswith("⏱ 08:12") for t in msgr.texts(USER))



# ---- 새 노선 1단계: 실시간 없는 노선, 실시간 이름, 노선별 역당 한도 ----
async def test_no_realtime_line_never_fetches_positions(xenv, monkeypatch):
    # 2구간 신림선을 실시간 끔으로 두고 본다(실제 신림선은 12/16 저녁부터 켬, 끈 노선의 동작을 보는 테스트)
    monkeypatch.setitem(KRIC_LINES, "신림선", dc_replace(KRIC_LINES["신림선"], realtime=None))
    eng, store, msgr, clock, pos = xenv
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 40))
    assert pos.lines and "신림선" not in pos.lines and set(pos.lines) == {"2호선"}


async def test_kric_line_uses_realtime_name(xenv, monkeypatch):
    monkeypatch.setitem(KRIC_LINES, "신림선", dc_replace(KRIC_LINES["신림선"], realtime="신림X"))
    eng, store, msgr, clock, pos = xenv
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 40))
    assert "신림X" in pos.lines and "신림선" not in pos.lines


async def test_ctx_uses_line_seg_limit(xenv, monkeypatch):
    eng, store, msgr, clock, pos = xenv
    assert await eng._ctx(USER, date(2026, 12, 9), 1) is not None
    eng._ctxs.clear()
    monkeypatch.setitem(KRIC_LINES, "신림선", dc_replace(KRIC_LINES["신림선"], seg_s=30))  # 역당 30초면 2정거장 열차가 안 잡힌다
    assert await eng._ctx(USER, date(2026, 12, 9), 1) is None


async def test_ctx_kric_line_excludes_passing_train(xenv):
    # 최종 리뷰 C2: 신림(4406)을 통과(출발 시각만)하는 4099는 2구간 후보가 아니다. 앞 역 당곡(4405)을 2분 전에 지난다
    eng, store, msgr, clock, pos = xenv
    sch = eng.timetables.sched
    sch["4405"] = sch["4405"] + [TrainStop("4099", None, H(8, 21))]
    sch["4406"] = sch["4406"] + [TrainStop("4099", None, H(8, 23))]
    sch["4407"] = sch["4407"] + [TrainStop("4099", H(8, 25), H(8, 25, 30))]
    sch["4408"] = sch["4408"] + [TrainStop("4099", H(8, 27), H(8, 27, 30))]
    ctx = await eng._ctx(USER, date(2026, 12, 9), 1)
    assert ctx is not None and "4099" not in {c.train_no for c in ctx.cands} and "4000" in {c.train_no for c in ctx.cands}


async def test_ctx_no_realtime_kric_line_fetches_one_upstream(xenv, monkeypatch):
    # 최종 리뷰 I1: 실시간을 끈 새 노선은 앞쪽 역을 하나만(통과 판정용) 받는다(신림선은 12/16 저녁부터 실시간 켬이라 끄고 본다)
    eng, store, msgr, clock, pos = xenv
    monkeypatch.setitem(KRIC_LINES, "신림선", dc_replace(KRIC_LINES["신림선"], realtime=None))
    ctx = await eng._ctx(USER, date(2026, 12, 9), 1)
    assert set(ctx.schedules) == {"4406", "4407", "4408", "4405"}
    eng._ctxs.clear()
    monkeypatch.setitem(KRIC_LINES, "신림선", dc_replace(KRIC_LINES["신림선"], realtime="신림선"))
    ctx = await eng._ctx(USER, date(2026, 12, 9), 1)
    assert {"4405", "4404", "4401"} <= set(ctx.schedules)


# ---- 2단계: 갈라지는 노선(실제 연결 데이터) ----
from commute_mate.domain.linemap import build_line_map  # noqa: E402
from commute_mate.domain.lines import line_graph  # noqa: E402


def graph_stations(line):
    seen, out = set(), []
    for seg in line_graph()[line]["segments"]:
        for cd, name in seg:
            if cd not in seen:
                seen.add(cd)
                out.append(Station(cd, name, "", line))
    return out


GL = {line: graph_stations(line) for line in ("01호선", "경의선")}
GC = {line: {s.name: s.cd for s in st} for line, st in GL.items()}


class BranchTimetables:
    def __init__(self, sched):
        self.sched = sched
        self.asked = []

    async def stops(self, cd, week, inout):
        self.asked.append(cd)
        return self.sched.get(cd, [])


class BranchDir(FakeDirectory):
    async def stations(self, line):
        return GL[line]


def branch_route(line, board, nxt, alight):
    c = GC[line]
    path = build_line_map(line, GL[line]).path(c[board], c[nxt], c[alight])
    return {**ROUTE, "line": line, "board_cd": c[board], "next_cd": c[nxt], "alight_cd": c[alight],
            "stations": [{"cd": s.cd, "name": s.name} for s in path]}


def branch_engine(route, sched):
    store = Store(":memory:")
    store.save_route(USER, route)
    tt = BranchTimetables(sched)
    eng = Engine(store, FakeMessenger(), FakeClock(kst(2026, 12, 9, 7, 50)), tt, FakePositions(), BranchDir(),
                 EngineConfig(allowed={USER, DEV}, dev_chat_id=DEV))
    return eng, tt


async def test_branch_route_candidates_only_trains_reaching_alight():
    c = GC["01호선"]
    sched = {c["서울역"]: [TrainStop("K100", H(8, 20), H(8, 20, 30)), TrainStop("K200", H(8, 22), H(8, 22, 30))],  # K200은 인천행
             c["수원"]: [TrainStop("K100", H(9, 10), H(9, 10, 30))]}
    eng, _ = branch_engine(branch_route("01호선", "서울역", "남영", "수원"), sched)
    ctx = await eng._ctx(USER, date(2026, 12, 9))
    assert [x.train_no for x in ctx.cands] == ["K100"]


async def test_branch_upstream_schedules_from_both_branches():
    # 구로에서 신도림 쪽으로 탈 때 들어오는 열차는 구일(경인선)·가산디지털단지(경부선) 양쪽에서 온다
    c = GC["01호선"]
    sched = {c["구로"]: [TrainStop("K1", H(8, 20), H(8, 20, 30))], c["서울역"]: [TrainStop("K1", H(8, 40), H(8, 40, 30))]}
    eng, tt = branch_engine(branch_route("01호선", "구로", "신도림", "서울역"), sched)
    ctx = await eng._ctx(USER, date(2026, 12, 9))
    assert {c["구일"], c["개봉"], c["가산디지털단지"], c["독산"]} <= set(ctx.schedules)
    assert ctx.model._next(c["가산디지털단지"]) == c["구로"] and ctx.model._next(c["구일"]) == c["구로"]


async def test_saved_line1_route_unchanged():
    # 저장된 1호선 부평 → 소사: 앞쪽 역 8개·다음 역이 바꾸기 전 1호선 본선 목록으로 계산한 값과 같다
    c = GC["01호선"]
    route = branch_route("01호선", "부평", "부개", "소사")
    sched = {c["부평"]: [TrainStop("K1", H(8, 20), H(8, 20, 30))], c["소사"]: [TrainStop("K1", H(8, 32), H(8, 32, 30))]}
    eng, _ = branch_engine(route, sched)
    ctx = await eng._ctx(USER, date(2026, 12, 9))
    up = [c[n] for n in ["백운", "동암", "간석", "주안", "도화", "제물포", "도원", "동인천"]]
    assert set(ctx.schedules) == {x["cd"] for x in route["stations"]} | set(up)
    assert ctx.model._next(c["소사"]) == c["역곡"] and ctx.model._next(c["백운"]) == c["부평"]


async def test_kric_branch_passing_train_uses_both_previous_stations(monkeypatch):
    # 경의중앙 가좌에서 디지털미디어시티(문산) 쪽: 바로 앞 역이 홍대입구(용산 쪽)·신촌(서울역 갈래) 둘.
    # 신촌을 방금 지나 가좌를 통과하는 K9는 후보가 아니다
    c = GC["경의선"]
    sched = {
        c["신촌"]: [TrainStop("K9", None, H(7, 58))],
        c["가좌"]: [TrainStop("K9", None, H(8, 0)), TrainStop("K10", H(8, 5), H(8, 5, 30))],
        c["디지털미디어시티"]: [TrainStop("K9", H(8, 2), H(8, 2, 30)), TrainStop("K10", H(8, 7), H(8, 7, 30))],
        c["수색"]: [TrainStop("K9", H(8, 4), H(8, 4, 30)), TrainStop("K10", H(8, 9), H(8, 9, 30))],
    }
    eng, _ = branch_engine(branch_route("경의선", "가좌", "디지털미디어시티", "수색"), sched)
    ctx = await eng._ctx(USER, date(2026, 12, 9))
    assert [x.train_no for x in ctx.cands] == ["K10"]


async def test_branch_edge_limits_keep_slow_shuttle_candidate():
    c = GC["01호선"]
    sched = {c["신도림"]: [TrainStop("K7001", H(5, 33), H(5, 33, 30))], c["광명"]: [TrainStop("K7001", H(5, 51), None)]}
    eng, _ = branch_engine(branch_route("01호선", "신도림", "구로", "광명"), sched)
    ctx = await eng._ctx(USER, date(2026, 12, 9))
    assert ctx is not None and [x.train_no for x in ctx.cands] == ["K7001"]



async def test_second_leg_realtime_number_rule(xenv):
    # 실제 신림선 번호 체계: 시간표 S1102 ↔ 실시간 1204(짝수 → S1 + 04÷2). 규칙으로 이어 탑승 처리
    eng, store, msgr, clock, pos = xenv
    for cd, stops in eng.timetables.sched.items():
        eng.timetables.sched[cd] = [dc_replace(x, train_no="S1102") if x.train_no == "4002" else x for x in stops]
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 9))  # 08:12는 📍, 08:16이 🏃 → 자동 08:16
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 25))
    pos.fail = False
    pos.by_line["신림선"] = []
    await run_until(eng, clock, kst(2026, 12, 9, 8, 30, 45))
    pos.by_line["신림선"] = [{"updnLine": "0", "statnId": "1077000406", "statnNm": "신림", "trainNo": "1204", "trainSttus": "2", "recptnDt": "2026-12-09 08:30:40"}]
    await run_until(eng, clock, kst(2026, 12, 9, 8, 31, 15))
    s = session(store)
    assert s.state is State.RIDING and s.leg == 1 and s.train_key.startswith("S1102@")


async def test_dev_told_when_line_graph_misses_stations(env):
    # 연결 데이터에 없는 서울시 새 역이 빠지면 개발자에게 하루 한 번 알린다(scripts/build_line_graph.py로 다시 만들 것)
    eng, store, msgr, clock, pos = env
    eng.directory.dropped = {"01호선": ["새역(9998)"]}
    await eng._ctx(USER, clock.now().date())
    eng._ctxs.clear()
    await eng._ctx(USER, clock.now().date())
    dev = [t for t in msgr.texts(DEV) if "새역(9998)" in t]
    assert len(dev) == 1 and "build_line_graph" in dev[0]
