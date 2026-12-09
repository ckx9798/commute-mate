"""정정 API: 탄 열차·목표 열차·아직 안 탔음·그만·쉼·되돌리기. 버튼과 Hermes 도구가 같은 함수를 부른다."""

from dataclasses import replace

from commute_mate import messages as M
from commute_mate.domain.session import State
from tests.test_engine import USER, env, kst, run_until, session  # noqa: F401  (env는 fixture)


async def riding_2103(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await eng.tick()
    clock.set(kst(2026, 12, 9, 8, 12, 20))
    await eng.on_text(USER, "탔어요")
    assert session(store).train_key.startswith("2103@")


def has_button(sent, action):
    return any(d.endswith(":" + action) for row in sent.buttons or [] for _, d in row)


async def test_change_boarded_to_earlier_train_while_riding(env):
    eng, store, msgr, clock, pos = env
    await riding_2103(env)
    v = session(store).version
    r = await eng.change(USER, "boarded", "08:08")
    assert r.ok
    s = session(store)
    assert s.train_key.startswith("2102@") and s.version == v + 1
    last = msgr.sent[-1]
    assert last.text.startswith("✅ 08:08 열차로 바꿨어요") and "신림 08:15 도착 예정" in last.text
    assert has_button(last, "undo")


async def test_change_prev_and_next_are_relative(env):
    eng, store, msgr, clock, pos = env
    await riding_2103(env)
    assert (await eng.change(USER, "boarded", "prev")).ok
    assert session(store).train_key.startswith("2102@")
    assert (await eng.change(USER, "boarded", "next")).ok
    assert session(store).train_key.startswith("2103@")


async def test_unknown_train_returns_choices(env):
    eng, store, msgr, clock, pos = env
    await riding_2103(env)
    before = session(store)
    r = await eng.change(USER, "boarded", "07:00")
    assert r.ok is False and r.text == M.WHICH_TRAIN
    assert any(c.key.startswith("2103@") for c in r.choices)
    assert session(store).train_key == before.train_key and session(store).version == before.version


async def test_undo_restores_previous_train_only_once(env):
    eng, store, msgr, clock, pos = env
    await riding_2103(env)
    await eng.change(USER, "boarded", "08:08")
    r = await eng.change(USER, "undo")
    assert r.ok and r.text == M.UNDONE
    assert session(store).train_key.startswith("2103@")
    r = await eng.change(USER, "undo")
    assert r.ok is False and r.text == M.NOTHING_TO_UNDO


async def test_stop_then_undo_resumes_alerts(env):
    eng, store, msgr, clock, pos = env
    await riding_2103(env)
    r = await eng.change(USER, "stop")
    assert r.ok and session(store).state is State.CANCELLED
    assert has_button(msgr.sent[-1], "undo")
    await eng.change(USER, "undo")
    assert session(store).state is State.RIDING
    await run_until(eng, clock, kst(2026, 12, 9, 8, 21))
    assert sum(t.startswith("🔔 곧 신림") for t in msgr.texts(USER)) >= 1


async def test_not_boarded_returns_to_countdown(env):
    eng, store, msgr, clock, pos = env
    await riding_2103(env)
    before = sum("열차까지" in t for t in msgr.texts(USER))
    r = await eng.change(USER, "not_boarded")
    assert r.ok and r.text == M.UNBOARDED
    s = session(store)
    assert s.state is State.DEPARTING and s.train_key is None
    await eng.tick()
    assert sum("열차까지" in t for t in msgr.texts(USER)) == before + 1


async def test_target_change_before_boarding(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await eng.tick()
    assert session(store).target_key.startswith("2104@")
    r = await eng.change(USER, "target", "next")
    assert r.ok and r.text.startswith("✅ 08:20 열차를 타는 걸로 바꿨어요")
    await eng.tick()
    assert session(store).target_key.startswith("2105@")


async def test_target_to_departed_train_is_refused(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await eng.tick()
    r = await eng.change(USER, "target", "08:00")
    assert r.ok is False and r.text == M.TRAIN_GONE
    assert session(store).target_key.startswith("2104@")


async def test_change_without_session_fails_politely(env):
    eng, store, msgr, clock, pos = env
    r = await eng.change(USER, "boarded", "08:08")
    assert r.ok is False and r.text == M.NO_SESSION
    assert store.get_session(USER, "2026-12-09") is None


async def test_change_after_arrival_says_done(env):
    eng, store, msgr, clock, pos = env
    await riding_2103(env)
    store.save_session(replace(session(store), state=State.DONE))
    r = await eng.change(USER, "boarded", "prev")
    assert r.ok is False and r.text == M.ALREADY_DONE


async def test_past_alerts_not_resent_after_undo(env):
    eng, store, msgr, clock, pos = env
    await riding_2103(env)
    await run_until(eng, clock, kst(2026, 12, 9, 8, 15))
    assert sum(t.startswith("🔔 곧 신림") for t in msgr.texts(USER)) == 1  # 2103 하차 1차(08:14:30)
    assert (await eng.change(USER, "boarded", "next")).ok
    assert session(store).train_key.startswith("2104@")
    clock.set(kst(2026, 12, 9, 8, 15, 30))
    assert (await eng.change(USER, "undo")).ok
    assert session(store).train_key.startswith("2103@")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 18))
    assert sum(t.startswith("🔔 곧 신림") for t in msgr.texts(USER)) == 1


# ---- 오늘 출발 시각 ----

def pings(msgr):
    return sum("곧 출근 시간" in t for t in msgr.texts(USER))


async def test_depart_time_moves_today_ping(env):
    eng, store, msgr, clock, pos = env
    r = await eng.change(USER, "depart_time", time="09:00")
    assert r.ok and r.text.startswith("✅ 오늘 출발을 09:00으로 바꿨어요") and "08:45에 알려 드릴게요" in r.text
    assert session(store).depart_at == 9 * 3600
    await run_until(eng, clock, kst(2026, 12, 9, 8, 44, 45))
    assert pings(msgr) == 0
    await run_until(eng, clock, kst(2026, 12, 9, 8, 45, 30))
    assert pings(msgr) == 1


async def test_depart_time_after_ping_pings_again(env):
    eng, store, msgr, clock, pos = env
    await run_until(eng, clock, kst(2026, 12, 9, 7, 55, 30))
    assert pings(msgr) == 1
    clock.set(kst(2026, 12, 9, 8, 0))
    assert (await eng.change(USER, "depart_time", time="8:40")).ok
    await run_until(eng, clock, kst(2026, 12, 9, 8, 24, 45))
    assert pings(msgr) == 1
    await run_until(eng, clock, kst(2026, 12, 9, 8, 25, 30))
    assert pings(msgr) == 2


async def test_depart_time_after_go_is_refused(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    r = await eng.change(USER, "depart_time", time="09:00")
    assert r.ok is False and r.text == M.ALREADY_LEFT
    assert session(store).depart_at is None


async def test_depart_time_undo_restores_route_time(env):
    eng, store, msgr, clock, pos = env
    await eng.change(USER, "depart_time", time="09:00")
    assert (await eng.change(USER, "undo")).ok
    assert session(store).depart_at is None


async def test_depart_time_refused_on_weekend_and_past_time(env):
    eng, store, msgr, clock, pos = env
    clock.set(kst(2026, 12, 12, 8, 0))  # 토요일
    assert (await eng.change(USER, "depart_time", time="09:00")).text == M.NOT_COMMUTE_DAY
    clock.set(kst(2026, 12, 9, 9, 0))
    r = await eng.change(USER, "depart_time", time="08:10")
    assert r.ok is False and r.text == M.TIME_PASSED


async def test_status_context_only_while_commuting(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    assert await eng.status_context(USER) is None
    await eng.on_text(USER, "나가요")
    text = await eng.status_context(USER)
    assert text.startswith("[출근 메이트 · 지금 08:05]") and "commute_change" in text and "탈 열차: 08:16" in text
    clock.set(kst(2026, 12, 9, 8, 12, 20))
    await eng.on_text(USER, "탔어요")
    text = await eng.status_context(USER)
    assert "탄 열차: 08:12 (2103호) → 신림 08:19 도착 예정" in text and "주변 열차:" in text
