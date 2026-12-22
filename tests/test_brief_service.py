"""아침 브리핑 발송: 06:45 준비(백그라운드), 07:00 무음 발송, 07:10 대체, 09:00 마감, 중복 방지. 노선 뉴스 없음."""

import asyncio
import json

from commute_mate.brief.compose import NEWS_FAILED, OFF_BUTTON, WEATHER_FAILED
from commute_mate.brief.news import NewsUnavailable, Titles
from commute_mate.brief.service import BriefTarget, MorningBrief
from commute_mate.brief.weather import Forecast, Hour, WeatherUnavailable
from commute_mate.clock import FakeClock
from commute_mate.messenger.base import SendFailed, SendUnknown
from commute_mate.messenger.fake import FakeMessenger
from commute_mate.store import Store
from tests.test_engine import kst

FC = Forecast(0, -3.2, 5.1, 10, {h: Hour(-1.0, -5.4, 0) for h in range(24)})
T = BriefTarget(1, "0234", "신도림", 8 * 3600 + 600)
GOOD = '{"world": ["w1", "w2", "w3", "w4", "w5"]}'
DAY = "2026-12-16"


class FakeWeather:
    def __init__(self):
        self.fail = False
        self.calls = 0

    async def forecast(self, lat, lon):
        self.calls += 1
        if self.fail:
            raise WeatherUnavailable("down")
        return FC


class FakeNews:
    def __init__(self):
        self.fail = False
        self.calls = 0

    async def titles(self):
        self.calls += 1
        if self.fail:
            raise NewsUnavailable("down")
        return Titles(tuple(f"t{i}" for i in range(8)))


class FakeLLM:
    def __init__(self, reply=GOOD):
        self.reply = reply
        self.fail = False
        self.block: asyncio.Event | None = None
        self.calls = 0

    async def __call__(self, messages):
        self.calls += 1
        if self.block is not None:
            await self.block.wait()
        if self.fail:
            raise RuntimeError("down")
        return self.reply


async def coords(cd):
    return {"0234": (37.508961, 126.891084)}.get(cd)


class Env:
    def __init__(self, llm="default", store=None):
        self.store = store or Store(":memory:")
        self.msgr = FakeMessenger()
        self.clock = FakeClock(kst(2026, 12, 16, 6, 30))
        self.weather, self.news = FakeWeather(), FakeNews()
        self.llm = FakeLLM() if llm == "default" else llm
        self.devs = []
        self.brief = MorningBrief(self.store, self.msgr, self.clock, coords, self.weather, self.news,
                                  complete=self.llm, dev=self.dev)

    async def dev(self, key, text):
        self.devs.append(text)

    async def at(self, h, m, targets=(T,)):
        self.clock.set(kst(2026, 12, 16, h, m))
        await self.brief.minute(list(targets))
        await self.brief.wait_prep()
        await self.brief.minute(list(targets))

    async def walk(self, start, end, targets=(T,)):
        h, m = start
        while (h, m) <= end:
            await self.at(h, m, targets)
            h, m = (h, m + 1) if m < 59 else (h + 1, 0)


async def test_sends_once_at_seven_silently():
    e = Env()
    await e.at(6, 45)
    await e.at(6, 59)
    assert e.msgr.sent == []
    await e.at(7, 0)
    await e.at(7, 1)
    assert [s.chat_id for s in e.msgr.sent] == [1]
    s = e.msgr.sent[0]
    assert s.silent and s.buttons == OFF_BUTTON
    assert s.text.startswith("🌅 12월 16일 (수) 아침 브리핑") and "· w5" in s.text and "🚇" not in s.text
    assert e.llm.calls == 1 and e.news.calls == 1 and e.weather.calls == 1 and e.devs == []


async def test_nothing_before_prep_time_or_without_targets():
    e = Env()
    await e.at(6, 44)
    await e.at(7, 0, targets=())
    assert e.news.calls == 0 and e.llm.calls == 0 and e.msgr.sent == []


async def test_llm_called_once_per_day_even_after_restart():
    e = Env()
    await e.at(6, 45)
    await e.at(7, 0)
    llm2 = FakeLLM()
    e2 = Env(llm=llm2, store=e.store)
    await e2.at(7, 30)
    assert llm2.calls == 0 and e2.news.calls == 0 and e2.msgr.sent == []
    assert e.store.daily_count(DAY, "brief", "sent") == 1


async def test_restart_at_0730_prepares_then_sends():
    e = Env()
    await e.at(7, 30)
    assert len(e.msgr.sent) == 1 and "· w1" in e.msgr.sent[0].text and e.llm.calls == 1


async def test_after_cutoff_nothing():
    e = Env()
    await e.at(9, 0)
    assert e.news.calls == 0 and e.weather.calls == 0 and e.msgr.sent == []


async def test_llm_failure_retries_then_falls_back_at_0710():
    e = Env()
    e.llm.fail = True
    await e.walk((6, 45), (7, 9))
    assert e.msgr.sent == [] and e.llm.calls == 5  # 06:45, 06:50, 06:55, 07:00, 07:05
    await e.walk((7, 10), (7, 12))
    assert len(e.msgr.sent) == 1 and e.llm.calls == 5 and e.news.calls == 1
    text = e.msgr.sent[0].text
    assert "· t0" in text and "· t4" in text and "· t5" not in text
    assert e.devs == ["아침 브리핑: 뉴스 헤드라인, 날씨 실패 0곳"]


async def test_no_llm_uses_headlines_without_waiting():
    e = Env(llm=None)
    await e.at(6, 45)
    await e.at(7, 0)
    assert len(e.msgr.sent) == 1 and "· t0" in e.msgr.sent[0].text


async def test_weather_failure_line_after_retries():
    e = Env()
    e.weather.fail = True
    await e.walk((6, 45), (7, 10))
    assert e.weather.calls == 5 and len(e.msgr.sent) == 1
    text = e.msgr.sent[0].text
    assert WEATHER_FAILED in text and "출근길 08" not in text and "· w1" in text
    assert e.devs == ["아침 브리핑: 뉴스 요약, 날씨 실패 1곳"]


async def test_weather_recovers_before_seven():
    e = Env()
    e.weather.fail = True
    await e.at(6, 45)
    e.weather.fail = False
    await e.walk((6, 46), (7, 0))
    assert len(e.msgr.sent) == 1 and "출근길 08:10" in e.msgr.sent[0].text


async def test_missing_coords_is_final():
    e = Env()
    t = BriefTarget(2, "9999", "없는역", 8 * 3600)
    await e.at(6, 45, (t,))
    await e.at(7, 0, (t,))
    assert e.weather.calls == 0 and len(e.msgr.sent) == 1 and WEATHER_FAILED in e.msgr.sent[0].text


async def test_all_sources_fail_still_sends():
    e = Env()
    e.weather.fail = e.news.fail = True
    await e.walk((6, 45), (7, 10))
    assert len(e.msgr.sent) == 1
    text = e.msgr.sent[0].text
    assert WEATHER_FAILED in text and NEWS_FAILED in text
    assert e.devs == ["아침 브리핑: 뉴스 없음, 날씨 실패 1곳"]


async def test_send_failed_retries_next_minute():
    e = Env()
    await e.at(6, 45)
    e.msgr.fail_next = [SendFailed]
    e.clock.set(kst(2026, 12, 16, 7, 0))
    await e.brief.minute([T])  # 실제로는 1분에 한 번 불린다
    assert e.msgr.sent == [] and e.store.daily_status(1, DAY, "brief") is None
    await e.at(7, 1)
    assert len(e.msgr.sent) == 1


async def test_unknown_is_not_resent():
    e = Env()
    await e.at(6, 45)
    e.msgr.fail_next = [SendUnknown]
    await e.at(7, 0)
    await e.at(7, 1)
    assert e.msgr.sent == [] and e.store.daily_status(1, DAY, "brief") == "unknown"


async def test_already_left_drops_depart_line():
    e = Env()
    t = BriefTarget(1, "0234", "신도림", 6 * 3600 + 50 * 60)
    await e.at(6, 45, (t,))
    await e.at(7, 0, (t,))
    text = e.msgr.sent[0].text
    assert "출근길" not in text and "· w1" in text


async def test_non_commute_day_target():
    e = Env()
    t = BriefTarget(1, "0234", "신도림", None)
    await e.at(6, 45, (t,))
    await e.at(7, 0, (t,))
    assert "출근길" not in e.msgr.sent[0].text


async def test_slow_llm_does_not_block_minute():
    e = Env()
    e.llm.block = asyncio.Event()
    e.clock.set(kst(2026, 12, 16, 6, 45))
    await asyncio.wait_for(e.brief.minute([T]), 0.5)
    e.clock.set(kst(2026, 12, 16, 6, 46))
    await asyncio.wait_for(e.brief.minute([T]), 0.5)
    await asyncio.sleep(0.01)  # 준비 태스크가 GPT 호출까지 가서 멈춘다
    assert e.llm.calls == 1 and e.msgr.sent == []
    e.llm.block.set()
    await e.brief.wait_prep()


async def test_weather_fetched_once_per_station():
    e = Env()
    t2 = BriefTarget(2, "0234", "신도림", 9 * 3600)
    await e.at(6, 45, (T, t2))
    await e.at(7, 0, (T, t2))
    assert e.weather.calls == 1 and sorted(s.chat_id for s in e.msgr.sent) == [1, 2]


async def test_prunes_previous_days():
    e = Env()
    e.store.kv_set("brief:2026-12-15:news", json.dumps({"x": 1}))
    await e.at(6, 45)
    assert e.store.kv_get("brief:2026-12-15:news") is None and e.store.kv_get(f"brief:{DAY}:news") is not None


async def test_body_for_and_status_line():
    from datetime import date

    e = Env()
    d = date(2026, 12, 16)
    assert e.brief.status_line(d) == "아침 브리핑 2026-12-16: 뉴스 준비 전 · 보냄 0명"
    await e.at(6, 45)
    await e.at(7, 0)
    assert e.brief.body_for(1, d) == e.msgr.sent[0].text and e.brief.body_for(2, d) is None
    assert e.brief.status_line(d) == "아침 브리핑 2026-12-16: 뉴스 요약 · 보냄 1명"


async def test_hung_llm_times_out_and_weather_still_arrives(monkeypatch):
    import commute_mate.brief.service as S

    monkeypatch.setattr(S, "PREP_TIMEOUT_S", 0.05)
    e = Env()
    e.llm.block = asyncio.Event()  # GPT가 돌아오지 않는다
    await asyncio.wait_for(e.walk((6, 45), (7, 10)), 5)
    assert len(e.msgr.sent) == 1
    text = e.msgr.sent[0].text
    assert "· t0" in text and "출근길 08:10" in text and WEATHER_FAILED not in text
    assert e.weather.calls == 1


async def test_unexpected_send_error_drops_claim_and_others_still_get_it():
    e = Env()
    t2 = BriefTarget(2, "0234", "신도림", 9 * 3600)
    await e.at(6, 45, (T, t2))
    e.msgr.fail_next = [RuntimeError]
    e.clock.set(kst(2026, 12, 16, 7, 0))
    await e.brief.minute([T, t2])
    assert [s.chat_id for s in e.msgr.sent] == [2] and e.store.daily_status(1, DAY, "brief") is None
    await e.at(7, 1, (T, t2))
    assert sorted(s.chat_id for s in e.msgr.sent) == [1, 2]


async def test_blocked_member_is_handed_to_engine_without_dev_alert():
    """차단한 가입자는 엔진(blocked)에 넘겨 탈퇴 처리하게 하고 '전송 실패' 개발 알림은 보내지 않는다(12/22)."""
    e = Env()
    seen = []
    e.brief.blocked = lambda chat: seen.append(chat) or True
    t2 = BriefTarget(2, "0234", "신도림", 9 * 3600)
    await e.at(6, 45, (T, t2))
    e.msgr.blocked.add(1)
    e.clock.set(kst(2026, 12, 16, 7, 0))
    await e.brief.minute([T, t2])
    assert seen == [1] and [s.chat_id for s in e.msgr.sent] == [2]
    assert not any("전송 실패" in t for t in e.devs)


async def test_blocked_non_member_still_alerts():
    """엔진이 맡지 않는 차단(설정 사용자)은 예전처럼 전송 실패 알림."""
    e = Env()
    e.brief.blocked = lambda chat: False
    await e.at(6, 45)
    e.msgr.blocked.add(1)
    e.clock.set(kst(2026, 12, 16, 7, 0))
    await e.brief.minute([T])
    assert any("전송 실패" in t for t in e.devs)
