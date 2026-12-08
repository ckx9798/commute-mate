from datetime import datetime

import pytest

from commute_mate import messages as M
from commute_mate.clock import KST, FakeClock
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


class FakeTimetables:
    def __init__(self):
        self.sched = build_schedules()

    async def stops(self, cd, week, inout):
        return self.sched.get(cd, [])


class FakePositions:
    def __init__(self):
        self.rows = []
        self.fail = False
        self.calls = 0

    async def fetch(self, line_name):
        self.calls += 1
        if self.fail:
            raise SeoulUnavailable("ERROR-336")
        return self.rows


class FakeDirectory:
    async def find(self, name):
        q = name.strip().removesuffix("역")
        return [s for s in LINE if s.name == q]

    async def stations(self, line):
        return LINE

    async def inout(self, line, board_cd, next_cd):
        return 1


ROUTE = {
    "line": "02호선", "board_cd": "0234", "next_cd": "0233", "alight_cd": "0230", "inout_tag": 1, "updn_line": "0",
    "stations": [{"cd": f"0{fr}", "name": NAMES[fr]} for fr in (234, 233, 232, 231, 230)],
    "distance_m": 600, "walk_s": 480, "run_s": 300, "depart_time": "08:10", "weekdays": [0, 1, 2, 3, 4], "baseline": "3-5",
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
    # 걸어서 탈 첫 열차는 08:16(천천히), 08:12는 뛰면 가능한 선택지. 시간표 기준(여유 120초)
    countdown = [x for x in msgr.sent if "열차까지" in x.text][0]
    assert "천천히" in countdown.text and "08:16 열차까지" in countdown.text
    assert "뛰면 08:12도 가능" in countdown.text and "시간표 기준" in countdown.text

    await run_until(eng, clock, kst(2026, 12, 9, 8, 15, 30))
    cds = [t for t in msgr.texts(USER) if t.startswith("⏱")]
    assert cds == ["⏱ 08:16 열차 3분 전", "⏱ 08:16 열차 2분 전", "⏱ 08:16 열차 1분 전"]

    # [탔어요]를 안 눌러도 목표 열차 출발 예정 + 60초가 지나면 자동 탑승
    await run_until(eng, clock, kst(2026, 12, 9, 8, 17, 45))
    s = session(store)
    assert s.state is State.RIDING and s.board_mode == "auto" and s.train_key.startswith("2104@")
    boarded = [t for t in msgr.texts(USER) if "탄 걸로 볼게요" in t][0]
    assert "신림 08:23 도착 예정" in boarded and "첫 알림 08:18" in boarded
    assert "이전 열차 탔어요" in boarded  # 뛰어서 08:12를 탔을 가능성 안내

    await run_until(eng, clock, kst(2026, 12, 9, 8, 21, 5))
    assert any(t.startswith("🔔 곧 신림") for t in msgr.texts(USER))
    assert session(store).state is State.ALIGHTING
    await eng.on_callback(USER, cb_for(msgr, "ack"))
    await run_until(eng, clock, kst(2026, 12, 9, 8, 25))
    alight2 = [t for t in msgr.texts(USER) if "내릴 준비" in t]
    assert len(alight2) == 1  # 확인 뒤 반복 없음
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
    eta_minus_300 = [t for t in msgr.texts(USER) if "첫 알림" in t][0].split("첫 알림 ")[1][:5]
    hh, mm = map(int, eta_minus_300.split(":"))
    clock.set(kst(2026, 12, 9, hh, mm, 59))
    await fresh.tick()
    await fresh.tick()
    assert sum(t.startswith("🔔 곧") for t in msgr.texts(USER)) == 1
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
    text = [x for x in msgr.sent if "열차까지" in x.text][0].text
    assert "08:09 열차까지" in text and "실시간 반영(+1분)" in text


async def test_next_boarded_switches_train(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await eng.tick()
    await eng.on_text(USER, "탔어요")
    s1 = session(store)
    await eng.on_callback(USER, cb_for(msgr, "nextb"))
    s2 = session(store)
    assert s2.version == s1.version + 1 and s2.train_key != s1.train_key
    old = M.cb(s1.id, s1.version, "nextb")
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
    clock.set(kst(2026, 12, 9, 8, 5))
    pos.rows = [{"updnLine": "0", "statnId": "1002000236", "statnNm": "영등포구청", "trainNo": "2104", "trainSttus": "1", "recptnDt": "2026-12-09 08:04:30"}]
    await eng.on_text(USER, "나가요")
    await eng.tick()
    pos.fail = True
    await run_until(eng, clock, kst(2026, 12, 9, 8, 30))
    s = session(store)
    assert s.state in (State.RIDING, State.ALIGHTING, State.DONE) and s.train_key and s.train_key.startswith("2104@")
    assert any(t.startswith("🔔 곧 신림") for t in msgr.texts(USER))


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
    assert "v1:" in cb_for(msgr, "nextb")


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
