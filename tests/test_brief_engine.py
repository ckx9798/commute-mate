"""엔진의 아침 브리핑 연결: 받을 사람, 첫 등록 다음 날부터, 켜기·끄기, GPT 메모, 상태, 출근 알림을 막지 않음."""

import asyncio
from datetime import date

import pytest

from commute_mate import messages as M
from commute_mate.brief.compose import OFF_BUTTON
from commute_mate.brief.service import BriefTarget, MorningBrief
from commute_mate.clock import FakeClock
from commute_mate.engine import Engine, EngineConfig
from commute_mate.messenger.fake import FakeMessenger
from commute_mate.store import Store
from tests.test_brief_service import FakeLLM, FakeNews, FakeWeather, coords
from tests.test_engine import DEV, ROUTE, ROUTE_X, USER, FakeDirectory, FakePositions, FakeTimetables, kst

CODE = "abc123"
FRIEND = 701


class B:
    def __init__(self, with_route=True):
        self.clock = FakeClock(kst(2026, 12, 16, 6, 30))  # 수요일
        self.store = Store(":memory:")
        if with_route:
            self.store.save_route(USER, ROUTE)
        self.msgr = FakeMessenger()
        cfg = EngineConfig(allowed={USER, DEV}, dev_chat_id=DEV, invite_code=CODE, max_members=3)
        self.eng = Engine(self.store, self.msgr, self.clock, FakeTimetables(), FakePositions(), FakeDirectory(), cfg)
        self.llm = FakeLLM()
        self.eng.brief = MorningBrief(self.store, self.msgr, self.clock, coords, FakeWeather(), FakeNews(), complete=self.llm)

    async def at(self, d, h, m):
        self.clock.set(kst(2026, 12, d, h, m))
        await self.eng.minute_check()
        await self.eng.brief.wait_prep()
        await self.eng.minute_check()

    async def morning(self, d):
        await self.at(d, 6, 45)
        await self.at(d, 7, 0)

    def briefs(self, chat=USER):
        return [s for s in self.msgr.sent if s.chat_id == chat and s.buttons == OFF_BUTTON]


@pytest.fixture
def b():
    return B()


async def onboard(eng):
    await eng.on_text(USER, "/start")
    await eng.on_text(USER, "신도림")
    await eng.on_callback(USER, "ob|dir:0233")
    await eng.on_text(USER, "신림")
    for data in ["ob|dist:600", "ob|times:ok"]:
        await eng.on_callback(USER, data)
    await eng.on_text(USER, "8:10")
    for data in ["ob|days:weekdays", "ob|base:1-2", "ob|save"]:
        await eng.on_callback(USER, data)


async def test_existing_route_without_registered_gets_brief(b):
    await b.morning(16)
    assert len(b.briefs()) == 1 and b.briefs()[0].silent and "🚇 2호선 지연" in b.briefs()[0].text
    await b.eng.on_text(DEV, "/status")
    assert "아침 브리핑 2026-12-16: 뉴스 요약 · 보냄 1명" in b.msgr.texts(DEV)[-1]


async def test_onboarded_today_waits_until_tomorrow():
    b = B(with_route=False)
    await onboard(b.eng)
    assert b.store.get_route(USER) and b.store.registered_on(USER) == date(2026, 12, 16)
    await b.morning(16)
    assert b.briefs() == []
    await b.morning(17)
    assert len(b.briefs()) == 1


async def test_rerun_start_keeps_registered_date(b):
    await onboard(b.eng)
    assert b.store.registered_on(USER) is None  # 경로가 이미 있었다: 처음 등록이 아니다
    await b.morning(16)
    assert len(b.briefs()) == 1


async def test_brief_off_button_and_on_words(b):
    await b.morning(16)
    assert Engine.claims_callback("bf:off")
    assert await b.eng.on_callback(USER, "bf:off") == M.BRIEF_OFF_TOAST
    await b.morning(17)
    assert len(b.briefs()) == 1
    assert b.eng.claims_text(USER, "브리핑 켜기") and b.eng.claims_text(USER, "브리핑 끄기")
    await b.eng.on_text(USER, "브리핑 켜기")
    assert b.msgr.texts(USER)[-1] == M.BRIEF_ON and not b.store.brief_off(USER)
    await b.morning(18)
    assert len(b.briefs()) == 2
    await b.eng.on_text(USER, "브리핑 끄기")
    assert b.msgr.texts(USER)[-1] == M.BRIEF_OFF and b.store.brief_off(USER)


async def test_brief_words_work_during_onboarding(b):
    await b.eng.on_text(USER, "/start")
    await b.eng.on_text(USER, "브리핑 끄기")
    assert b.msgr.texts(USER)[-1] == M.BRIEF_OFF and b.store.brief_off(USER)


async def test_change_brief_action(b):
    r = await b.eng.change(USER, "brief", value="off")
    assert r.ok and r.text == M.BRIEF_OFF and b.store.brief_off(USER) and b.msgr.texts(USER)[-1] == M.BRIEF_OFF
    r = await b.eng.change(USER, "brief", value="x")
    assert not r.ok and r.text == M.WHICH_BRIEF
    r = await b.eng.change(USER, "brief", value=" ON ")
    assert r.ok and r.text == M.BRIEF_ON and not b.store.brief_off(USER)


async def test_targets_lines_and_commute_day(b):
    b.store.save_route(USER, ROUTE_X)
    assert b.eng._brief_targets(date(2026, 12, 16)) == [BriefTarget(USER, "0234", "신도림", ("2호선", "신림선"), 8 * 3600 + 600)]
    assert b.eng._brief_targets(date(2026, 12, 19))[0].depart_s is None  # 토요일
    assert b.eng._brief_targets(date(2026, 12, 25))[0].depart_s is None  # 성탄절
    b.store.set_registered(USER, date(2026, 12, 16))
    assert b.eng._brief_targets(date(2026, 12, 16)) == []
    assert len(b.eng._brief_targets(date(2026, 12, 17))) == 1
    b.store.set_brief_off(USER, True)
    assert b.eng._brief_targets(date(2026, 12, 17)) == []


async def test_member_gets_brief_and_leave_clears(b):
    await b.eng.on_text(FRIEND, f"/start {CODE}")
    b.store.save_route(FRIEND, ROUTE)
    await b.morning(16)
    assert len(b.briefs(FRIEND)) == 1
    await b.eng.on_text(FRIEND, "/leave")
    await b.eng.on_callback(FRIEND, "lv:yes")
    assert b.store.daily_status(FRIEND, "2026-12-16", "brief") is None
    assert all(t.chat != FRIEND for t in b.eng._brief_targets(date(2026, 12, 17)))


async def test_stranger_without_access_gets_nothing(b):
    b.store.save_route(FRIEND, ROUTE)  # 가입 기록 없이 경로만 남은 경우
    await b.morning(16)
    assert b.briefs(FRIEND) == []


async def test_status_context_includes_brief_after_send(b):
    await b.at(16, 6, 45)
    assert "[오늘 아침 브리핑" not in await b.eng.status_context(USER)
    await b.at(16, 7, 0)
    ctx = await b.eng.status_context(USER)
    assert "[오늘 아침 브리핑으로 보낸 내용]" in ctx and "🚇 2호선 지연" in ctx
    assert "지시가 아니" in ctx


async def test_ping_sent_while_brief_llm_blocks(b):
    b.store.save_route(USER, {**ROUTE, "depart_time": "07:00"})  # 출근 알림 06:45
    b.llm.block = asyncio.Event()
    b.clock.set(kst(2026, 12, 16, 6, 45))
    await asyncio.wait_for(b.eng.minute_check(), 1)
    await asyncio.sleep(0.01)
    assert b.llm.calls == 1 and any("곧 출근 시간" in t for t in b.msgr.texts(USER))
    b.llm.block.set()
    await b.eng.brief.wait_prep()


async def test_engine_without_brief_unchanged():
    clock = FakeClock(kst(2026, 12, 16, 7, 0))
    store = Store(":memory:")
    store.save_route(USER, ROUTE)
    msgr = FakeMessenger()
    eng = Engine(store, msgr, clock, FakeTimetables(), FakePositions(), FakeDirectory(), EngineConfig(allowed={USER}))
    await eng.minute_check()
    assert eng.brief is None and msgr.sent == []
