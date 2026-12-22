"""초대 링크 가입: t.me/봇?start=코드 로 들어온 사람은 가입되고, 허용 목록 사용자처럼 출근 기능을 쓴다.

AI 대화(Hermes LLM)는 열지 않는다: 가입자의 문장은 엔진이 전부 받는다.
"""

import pytest

from commute_mate import messages as M
from commute_mate.domain.session import State
from commute_mate.engine import Engine, EngineConfig
from commute_mate.messenger.fake import FakeMessenger
from commute_mate.store import Store
from tests.test_engine import DEV, ROUTE, STRANGER, USER, FakeDirectory, FakePositions, FakeTimetables, kst
from commute_mate.clock import FakeClock

CODE = "abc123"
FRIEND, OTHER = 701, 702


@pytest.fixture
def menv():
    clock = FakeClock(kst(2026, 12, 9, 7, 50))  # 수요일
    store = Store(":memory:")
    store.save_route(USER, ROUTE)
    msgr = FakeMessenger()
    cfg = EngineConfig(allowed={USER, DEV}, dev_chat_id=DEV, invite_code=CODE, max_members=2)
    eng = Engine(store, msgr, clock, FakeTimetables(), FakePositions(), FakeDirectory(), cfg)
    return eng, store, msgr, clock


async def test_invite_link_joins_and_starts_registration(menv):
    eng, store, msgr, clock = menv
    assert eng.claims_text(FRIEND, f"/start {CODE}")
    await eng.on_text(FRIEND, f"/start {CODE}")
    assert store.is_member(FRIEND)
    texts = msgr.texts(FRIEND)
    assert texts[0] == M.WELCOME and len(texts) == 2  # 환영 + 등록 첫 질문
    assert store.get_onboarding(FRIEND) is not None
    assert any("가입" in t and str(FRIEND) in t and "1/2" in t for t in msgr.texts(DEV))


async def test_missing_or_wrong_code_is_refused_once(menv):
    eng, store, msgr, clock = menv
    assert eng.claims_text(STRANGER, "/start")
    await eng.on_text(STRANGER, "/start")
    await eng.on_text(STRANGER, "/start wrong")  # 10분 안: 다시 답하지 않는다
    assert msgr.texts(STRANGER) == [M.INVITE_ONLY]
    assert not store.is_member(STRANGER)
    clock.advance(11 * 60)
    await eng.on_text(STRANGER, "/start wrong")
    assert msgr.texts(STRANGER) == [M.INVITE_ONLY, M.INVITE_ONLY]
    await eng.on_text(STRANGER, "나가요")
    assert eng.claims_text(STRANGER, "안녕") is False  # 가입 전 대화는 Hermes(허용 목록 밖이라 무시)로
    assert len(msgr.texts(STRANGER)) == 2
    assert await eng.on_callback(STRANGER, "v1:1:0:go") is None


async def test_group_chat_cannot_join(menv):
    eng, store, msgr, clock = menv
    await eng.on_text(-100123, f"/start {CODE}")
    assert not store.is_member(-100123) and store.member_count() == 0


async def test_member_gets_engine_for_all_text_and_daily_ping(menv):
    eng, store, msgr, clock = menv
    await eng.on_text(FRIEND, f"/start {CODE}")
    store.clear_onboarding(FRIEND)
    store.save_route(FRIEND, ROUTE)
    assert eng.claims_text(FRIEND, "오늘 몇 시에 나가?")  # AI 대화로 넘기지 않고 엔진이 도움말로 답한다
    assert eng.claims_text(USER, "오늘 몇 시에 나가?") is False  # 허용 목록 사용자는 그대로 Hermes로
    await eng.on_text(FRIEND, "오늘 몇 시에 나가?")
    assert msgr.texts(FRIEND)[-1] == M.HELP
    clock.set(kst(2026, 12, 9, 8, 16))
    await eng.minute_check()
    assert store.get_session(FRIEND, "2026-12-09") is not None


async def test_member_who_blocked_bot_is_removed_once(menv):
    """가입자가 봇을 차단하면 다음 분에 탈퇴 처리하고 개발 알림은 한 번만(12/22: 07:55~08:39 매분 실패, 알림 4~5번)."""
    eng, store, msgr, clock = menv
    await eng.on_text(FRIEND, f"/start {CODE}")
    store.clear_onboarding(FRIEND)
    store.save_route(FRIEND, ROUTE)
    msgr.blocked.add(FRIEND)
    n_dev = len(msgr.texts(DEV))
    clock.set(kst(2026, 12, 9, 8, 16))
    await eng.minute_check()  # 출근 알림이 차단으로 실패: 매분 '전송 실패' 알림을 보내지 않는다
    assert msgr.texts(FRIEND)[-1] != M.LEFT and len(msgr.texts(DEV)) == n_dev
    clock.advance(60)
    await eng.minute_check()
    assert not store.is_member(FRIEND) and store.get_route(FRIEND) is None
    assert store.get_session(FRIEND, "2026-12-09") is None
    dev = msgr.texts(DEV)[n_dev:]
    assert len(dev) == 1 and "차단" in dev[0] and "탈퇴" in dev[0] and str(FRIEND) in dev[0] and "0/2" in dev[0]
    for _ in range(30):
        clock.advance(60)
        await eng.minute_check()
    assert len(msgr.texts(DEV)) == n_dev + 1
    assert store.get_route(USER) is not None  # 다른 사람은 그대로


async def test_config_user_who_blocked_bot_is_kept(menv):
    """허용 목록(설정) 사용자는 차단돼도 지우지 않는다. 예전처럼 전송 실패 알림만."""
    eng, store, msgr, clock = menv
    msgr.blocked.add(USER)
    clock.set(kst(2026, 12, 9, 8, 16))
    await eng.minute_check()
    clock.advance(60)
    await eng.minute_check()
    assert store.get_route(USER) is not None
    assert any("전송 실패(ping)" in t for t in msgr.texts(DEV))


async def test_join_is_refused_when_full(menv):
    eng, store, msgr, clock = menv
    await eng.on_text(FRIEND, f"/start {CODE}")
    await eng.on_text(OTHER, f"/start {CODE}")
    await eng.on_text(STRANGER, f"/start {CODE}")
    assert store.member_count() == 2 and not store.is_member(STRANGER)
    assert msgr.texts(STRANGER) == [M.FULL]
    assert any("자리" in t and str(STRANGER) in t for t in msgr.texts(DEV))
    await eng.on_text(FRIEND, f"/start {CODE}")  # 이미 가입한 사람은 다시 등록만 한다
    assert store.member_count() == 2 and msgr.texts(FRIEND)[-1] != M.FULL


async def test_leave_deletes_member_data(menv):
    eng, store, msgr, clock = menv
    await eng.on_text(FRIEND, f"/start {CODE}")
    store.save_route(FRIEND, ROUTE)
    store.kv_set(f"home_loc:{FRIEND}", "x")
    store.get_or_create_session(FRIEND, "2026-12-08")
    await eng.on_text(FRIEND, "/leave")
    assert store.is_member(FRIEND) and store.get_route(FRIEND) is not None  # 묻기만 하고 아직 안 지운다
    assert msgr.sent[-1].text == M.LEAVE_ASK and msgr.sent[-1].buttons == M.LEAVE_BUTTONS
    assert Engine.claims_callback("lv:yes") and Engine.claims_callback("lv:no")
    await eng.on_callback(FRIEND, "lv:yes")
    assert not store.is_member(FRIEND)
    assert store.get_route(FRIEND) is None and store.get_onboarding(FRIEND) is None
    assert store.get_session(FRIEND, "2026-12-08") is None and store.kv_get(f"home_loc:{FRIEND}") is None
    assert msgr.texts(FRIEND)[-1] == M.LEFT
    await eng.on_text(FRIEND, "나가요")
    assert msgr.texts(FRIEND)[-1] == M.LEFT


async def test_leave_refused_while_riding_and_for_config_users(menv):
    eng, store, msgr, clock = menv
    await eng.on_text(FRIEND, f"/start {CODE}")
    store.save_route(FRIEND, ROUTE)
    s = store.get_or_create_session(FRIEND, "2026-12-09")
    from dataclasses import replace

    await eng.on_text(FRIEND, "/leave")  # 묻고 나서 열차에 탔으면 [탈퇴]도 거절
    store.save_session(replace(s, state=State.RIDING))
    await eng.on_callback(FRIEND, "lv:yes")
    assert store.is_member(FRIEND) and msgr.texts(FRIEND)[-1] == M.LEAVE_RIDING
    await eng.on_text(FRIEND, "/leave")
    assert store.is_member(FRIEND) and msgr.texts(FRIEND)[-1] == M.LEAVE_RIDING
    await eng.on_text(USER, "/leave")
    assert store.get_route(USER) is not None and msgr.texts(USER)[-1] == M.LEAVE_CONFIG


async def test_leave_cancel_keeps_everything(menv):
    eng, store, msgr, clock = menv
    await eng.on_text(FRIEND, f"/start {CODE}")
    store.save_route(FRIEND, ROUTE)
    await eng.on_text(FRIEND, "/leave")
    await eng.on_callback(FRIEND, "lv:no")
    assert store.is_member(FRIEND) and store.get_route(FRIEND) == ROUTE
    assert msgr.texts(FRIEND)[-1] == M.LEAVE_CANCELLED
    assert await eng.on_callback(FRIEND, "lv:yes") == M.LEAVE_EXPIRED  # 취소한 뒤의 [탈퇴]는 지난 버튼
    assert store.is_member(FRIEND)


async def test_leave_button_expires(menv):
    """오래된 [탈퇴] 버튼이나 재시작 전 버튼을 눌러도 지우지 않는다. /leave를 다시 보내야 한다."""
    eng, store, msgr, clock = menv
    await eng.on_text(FRIEND, f"/start {CODE}")
    store.save_route(FRIEND, ROUTE)
    assert await eng.on_callback(FRIEND, "lv:yes") == M.LEAVE_EXPIRED  # /leave 없이
    await eng.on_text(FRIEND, "/leave")
    clock.advance(10 * 60 + 1)
    assert await eng.on_callback(FRIEND, "lv:yes") == M.LEAVE_EXPIRED
    assert store.is_member(FRIEND) and store.get_route(FRIEND) == ROUTE


async def test_member_location_and_buttons_work(menv):
    eng, store, msgr, clock = menv
    await eng.on_text(FRIEND, f"/start {CODE}")
    store.clear_onboarding(FRIEND)
    store.save_route(FRIEND, ROUTE)
    await eng.on_text(FRIEND, "집 위치")
    assert eng.claims_location(FRIEND)
    assert eng.claims_location(STRANGER) is False


async def test_status_shows_member_count(menv):
    eng, store, msgr, clock = menv
    await eng.on_text(FRIEND, f"/start {CODE}")
    await eng.on_text(DEV, "/status")
    assert "가입 1/2" in msgr.texts(DEV)[-1]


async def test_no_invite_code_means_closed():
    clock = FakeClock(kst(2026, 12, 9, 7, 50))
    store, msgr = Store(":memory:"), FakeMessenger()
    eng = Engine(store, msgr, clock, FakeTimetables(), FakePositions(), FakeDirectory(), EngineConfig(allowed={USER}))
    await eng.on_text(FRIEND, "/start anything")
    assert not store.is_member(FRIEND) and msgr.texts(FRIEND) == []


def test_store_members():
    store = Store(":memory:")
    assert store.add_member(1) is True and store.add_member(1) is False
    store.add_member(2)
    assert store.is_member(1) and store.member_count() == 2
    store.delete_user(1)
    assert not store.is_member(1) and store.member_count() == 1
