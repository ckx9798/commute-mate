"""정정 API: 탄 열차·목표 열차·아직 안 탔음·그만·쉼·되돌리기. 버튼과 Hermes 도구가 같은 함수를 부른다."""

from dataclasses import replace

from commute_mate import messages as M
from commute_mate.domain.session import State
from tests.test_engine import ROUTE_X, USER, env, kst, run_until, session  # noqa: F401  (env는 fixture)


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
    assert sum("2정거장 뒤 신림" in t for t in msgr.texts(USER)) >= 1


async def test_not_boarded_returns_to_countdown(env):
    eng, store, msgr, clock, pos = env
    await riding_2103(env)
    before = sum(t.startswith("🚪") for t in msgr.texts(USER))
    r = await eng.change(USER, "not_boarded")
    assert r.ok and r.text == M.UNBOARDED
    s = session(store)
    assert s.state is State.DEPARTING and s.train_key is None
    await eng.tick()
    assert sum(t.startswith("🚪") for t in msgr.texts(USER)) == before + 1  # 출발 목록을 새 메시지로 다시 보낸다


async def test_target_change_before_boarding(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 9))  # 08:12는 📍, 08:16이 🏃 → 자동 08:16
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
    clock.set(kst(2026, 12, 9, 8, 9))  # 08:12는 📍, 08:16이 🏃 → 자동 08:16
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
    await run_until(eng, clock, kst(2026, 12, 9, 8, 16, 15))
    assert sum("2정거장 뒤 신림" in t for t in msgr.texts(USER)) == 1  # 2103 하차 1차(구로디지털단지 08:16)
    assert (await eng.change(USER, "boarded", "next")).ok
    assert session(store).train_key.startswith("2104@")
    clock.set(kst(2026, 12, 9, 8, 16, 30))
    assert (await eng.change(USER, "undo")).ok
    assert session(store).train_key.startswith("2103@")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 17, 45))
    assert sum("2정거장 뒤 신림" in t for t in msgr.texts(USER)) == 1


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


# ---- 최종 리뷰 수정 ----

async def test_undo_after_auto_board_is_refused(env):
    # C1: 목표를 2105로 바꾼 뒤 2105가 자동 탑승됨 → 되돌리기가 자동 탑승까지 되감아 2104로 가면 안 된다
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 9))  # 08:12는 📍, 08:16이 🏃 → 자동 08:16
    await eng.on_text(USER, "나가요")
    await eng.tick()
    assert (await eng.change(USER, "target", "next")).ok
    undo_btn = [d for row in msgr.sent[-1].buttons for _, d in row if d.endswith(":undo")][0]
    await run_until(eng, clock, kst(2026, 12, 9, 8, 22))
    assert session(store).state in (State.RIDING, State.ALIGHTING) and session(store).train_key.startswith("2105@")
    r = await eng.change(USER, "undo")
    assert r.ok is False and r.text == M.NOTHING_TO_UNDO
    assert await eng.on_callback(USER, undo_btn) == M.NOTHING_TO_UNDO
    assert session(store).train_key.startswith("2105@")


async def test_undo_depart_time_after_go_is_refused(env):
    # C1(P2): 출발 시각을 바꾼 뒤 [나가요] → 되돌리기로 PINGED에 돌아가면 안 된다
    eng, store, msgr, clock, pos = env
    pos.fail = True
    assert (await eng.change(USER, "depart_time", time="08:05")).ok
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    r = await eng.change(USER, "undo")
    assert r.ok is False and session(store).state is State.DEPARTING


async def test_not_boarded_without_go_counts_from_now(env):
    # I1: [나가요] 없이 탄 뒤 "아직 안 탔어" → 그 시각부터 걸음을 센다(목표가 끝없이 밀리지 않는다)
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 12))
    await eng.on_text(USER, "탔어요")
    assert session(store).left_home_at is None
    assert (await eng.change(USER, "not_boarded")).ok
    s = session(store)
    assert s.state is State.DEPARTING and s.left_home_at == 8 * 3600 + 12 * 60
    await run_until(eng, clock, kst(2026, 12, 9, 8, 30))
    assert session(store).state is not State.DEPARTING


async def test_late_correction_still_sends_get_off_alert(env):
    # I2: 하차 2차 시각들이 지난 뒤 앞 열차로 고쳐도 "내릴 준비" 알림은 마감 안에서 한 번 간다
    eng, store, msgr, clock, pos = env
    await riding_2103(env)
    await run_until(eng, clock, kst(2026, 12, 9, 8, 14, 10))
    before = sum("내릴 준비" in t for t in msgr.texts(USER))
    assert (await eng.change(USER, "boarded", "08:08")).ok  # 2102: 신림 08:15:30 도착 예정
    await run_until(eng, clock, kst(2026, 12, 9, 8, 16, 30))
    assert sum("내릴 준비" in t for t in msgr.texts(USER)) > before


async def test_target_earlier_train_during_transfer_sticks(env):
    # I3: 환승 중 앞 열차(4001)로 목표를 바꾸면 엔진이 다시 4002로 돌리지 않는다
    from tests.test_engine import ROUTE_X

    eng, store, msgr, clock, pos = env
    store.save_route(USER, ROUTE_X)
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 9))  # 08:12는 📍, 08:16이 🏃 → 자동 08:16
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 24, 45))  # 4001은 08:25 도착이라 아직 승강장에 없다
    assert session(store).state is State.TRANSFERRING and session(store).target_key.startswith("4002@")
    assert (await eng.change(USER, "target", "prev")).ok
    await eng.tick()
    assert session(store).target_key.startswith("4001@")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 27))
    assert session(store).train_key.startswith("4001@")


async def test_late_transfer_after_restart_still_boards_departed_second_leg_train(env):
    # M5→Important: 봇이 환승 시각에 꺼져 있다 살아나도, 이미 떠난 2구간 열차(실제로 탄 열차)를 건너뛰지 않는다
    from tests.test_engine import ROUTE_X

    eng, store, msgr, clock, pos = env
    store.save_route(USER, ROUTE_X)
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 9))  # 08:12는 📍, 08:16이 🏃 → 자동 08:16
    await eng.on_text(USER, "나가요")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 22))
    clock.set(kst(2026, 12, 9, 8, 32))  # 08:22~08:32 꺼짐. 4002는 08:30:30에 떠남
    await eng.tick()
    await eng.tick()
    s = session(store)
    assert s.leg == 1 and s.train_key and s.train_key.startswith("4002@")


async def test_target_unreachable_on_foot_is_accepted_and_kept(env):
    # 12/15: 봇은 어디서 [나가요]를 눌렀는지 모른다. 걸어서 못 탈 것 같은 열차도 받고, 혼자 다른 열차로 바꾸지 않는다
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await eng.tick()
    clock.set(kst(2026, 12, 9, 8, 11, 50))
    r = await eng.change(USER, "target", "08:12")
    assert r.ok
    s = session(store)
    assert s.target_key.startswith("2103@") and s.target_judgment == "user"
    await run_until(eng, clock, kst(2026, 12, 9, 8, 12, 10))
    assert session(store).target_key.startswith("2103@")
    await run_until(eng, clock, kst(2026, 12, 9, 8, 14))
    s = session(store)
    assert s.state is State.RIDING and s.train_key.startswith("2103@")
    assert not any(t.startswith(M.CHOOSE_HEAD) for t in msgr.texts(USER))  # 고른 열차라 "어느 열차?"를 묻지 않는다


# ---- 출발(go)·평소 출발 시각(usual_depart): Hermes GPT가 뜻으로 판단해 부른다 ----

async def test_go_before_ping_starts_commute(env):
    # 출근 알림(07:55) 전에 일찍 나간 날: 알림을 기다리지 않고 바로 출근을 시작한다
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 7, 40))
    r = await eng.change(USER, "go")
    assert r.ok and r.text == "✅ 07:40에 나온 것으로 출근을 시작했어요."
    s = session(store)
    assert s.state is State.DEPARTING and s.left_home_at == 7 * 3600 + 40 * 60
    assert any(has_button(x, "undo") for x in msgr.sent if x.text == r.text)
    await run_until(eng, clock, kst(2026, 12, 9, 8, 0))
    assert pings(msgr) == 0


async def test_go_with_past_time_counts_from_that_time(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 14))
    r = await eng.change(USER, "go", time="08:00")
    assert r.ok and r.text == "✅ 08:00에 나온 것으로 출근을 시작했어요."
    assert session(store).left_home_at == 8 * 3600


async def test_go_with_future_time_moves_today_departure(env):
    # "8시 40분에 나갈게"를 go로 불러도 오늘 출발 시각 바꾸기로 처리한다
    eng, store, msgr, clock, pos = env
    clock.set(kst(2026, 12, 9, 7, 30))
    r = await eng.change(USER, "go", time="08:40")
    assert r.ok and r.text.startswith("✅ 오늘 출발을 08:40으로 바꿨어요")
    s = session(store)
    assert s.state is State.PINGED and s.depart_at == 8 * 3600 + 40 * 60


async def test_go_refuses_time_too_long_ago_and_bad_time(env):
    eng, store, msgr, clock, pos = env
    clock.set(kst(2026, 12, 9, 8, 14))
    r = await eng.change(USER, "go", time="07:10")
    assert r.ok is False and r.text == M.GO_TOO_OLD
    r = await eng.change(USER, "go", time="8시")
    assert r.ok is False and r.text == M.WHICH_TIME
    s = session(store)
    assert s is None or s.state is State.PINGED


async def test_go_refused_while_commuting_and_after_arrival(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    left = session(store).left_home_at
    r = await eng.change(USER, "go", time="08:00")
    assert r.ok is False and r.text == M.ALREADY_LEFT
    assert session(store).left_home_at == left
    store.save_session(replace(session(store), state=State.DONE))
    assert (await eng.change(USER, "go")).text == M.ALREADY_DONE


async def test_go_after_skip_and_undo_back_to_waiting(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 7, 40))
    assert (await eng.change(USER, "skip")).ok
    assert (await eng.change(USER, "go")).ok
    assert session(store).state is State.DEPARTING
    assert (await eng.change(USER, "undo")).ok
    assert session(store).state is State.SKIPPED


async def test_usual_depart_before_ping_applies_today(env):
    eng, store, msgr, clock, pos = env
    clock.set(kst(2026, 12, 9, 7, 0))
    r = await eng.change(USER, "usual_depart", time="07:40")
    assert r.ok and r.text == "✅ 평소 출발을 07:40으로 바꿨어요. 출근 알림은 07:25에 가요. 오늘부터 적용돼요."
    assert store.get_route(USER)["depart_time"] == "07:40"
    await run_until(eng, clock, kst(2026, 12, 9, 7, 24, 45))
    assert pings(msgr) == 0
    await run_until(eng, clock, kst(2026, 12, 9, 7, 25, 30))
    assert pings(msgr) == 1


async def test_usual_depart_after_ping_keeps_today(env):
    # 오늘 알림이 이미 갔으면 오늘은 원래 시각 그대로(재질문·만료 시각이 흔들리지 않게), 다음 출근부터 새 시각
    eng, store, msgr, clock, pos = env
    await run_until(eng, clock, kst(2026, 12, 9, 7, 55, 30))
    assert pings(msgr) == 1
    clock.set(kst(2026, 12, 9, 8, 0))
    r = await eng.change(USER, "usual_depart", time="7:30")
    assert r.ok and r.text.endswith("다음 출근부터 적용돼요.")
    assert store.get_route(USER)["depart_time"] == "07:30"
    s = session(store)
    assert s.state is State.PINGED and s.depart_at == 8 * 3600 + 10 * 60
    await run_until(eng, clock, kst(2026, 12, 9, 8, 14, 30))
    assert not any("나가셨어요?" in t for t in msgr.texts(USER))  # 새 시각(07:30) 기준 재질문이 바로 오지 않는다


async def test_usual_depart_keeps_today_depart_override(env):
    eng, store, msgr, clock, pos = env
    clock.set(kst(2026, 12, 9, 7, 0))
    assert (await eng.change(USER, "depart_time", time="09:00")).ok
    r = await eng.change(USER, "usual_depart", time="07:40")
    assert r.ok and r.text.endswith("다음 출근부터 적용돼요.")
    assert session(store).depart_at == 9 * 3600


async def test_usual_depart_bad_time_and_weekend(env):
    eng, store, msgr, clock, pos = env
    r = await eng.change(USER, "usual_depart", time="25:00")
    assert r.ok is False and r.text == M.WHICH_TIME
    assert store.get_route(USER)["depart_time"] == "08:10"
    clock.set(kst(2026, 12, 12, 9, 0))  # 토요일
    r = await eng.change(USER, "usual_depart", time="07:50")
    assert r.ok and r.text.endswith("다음 출근부터 적용돼요.")
    assert store.get_route(USER)["depart_time"] == "07:50"


# ---- GPT에 붙는 '지금 상황': 출근 전에도 늘 ----

async def test_status_context_before_start_has_role_and_go_rule(env):
    eng, store, msgr, clock, pos = env
    clock.set(kst(2026, 12, 9, 7, 40))
    text = await eng.status_context(USER)
    assert text.startswith("[출근 메이트 · 지금 07:40] 시작 전 · 출근 알림 07:55 예정 · 평소 출발 08:10")
    assert "이 텔레그램 대화가 곧 출근 메이트 봇" in text and "action=go" in text and "/start" in text
    await run_until(eng, clock, kst(2026, 12, 9, 7, 55, 30))
    assert "시작 전 · 출근 알림 07:55 보냄 · 평소 출발 08:10" in await eng.status_context(USER)


async def test_status_context_other_days_and_states(env):
    eng, store, msgr, clock, pos = env
    clock.set(kst(2026, 12, 9, 7, 0))
    await eng.change(USER, "depart_time", time="09:00")
    assert "시작 전 · 출근 알림 08:45 예정 · 오늘만 출발 09:00 (평소 08:10)" in await eng.status_context(USER)
    await eng.change(USER, "skip")
    assert M.STATE_KO["skipped"] in await eng.status_context(USER)
    clock.set(kst(2026, 12, 12, 8, 0))  # 토요일
    assert "오늘은 출근 요일이 아님 · 평소 출발 08:10" in await eng.status_context(USER)
    store.db.execute("DELETE FROM routes WHERE chat_id=?", (USER,))
    text = await eng.status_context(USER)
    assert "경로가 아직 없음" in text and "/start" in text


async def test_status_context_while_commuting(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    text = await eng.status_context(USER)
    assert text.startswith("[출근 메이트 · 지금 08:05]") and "commute_change" in text and "탈 열차: 08:12" in text
    assert "이 텔레그램 대화가 곧 출근 메이트 봇" in text
    clock.set(kst(2026, 12, 9, 8, 12, 20))
    await eng.on_text(USER, "탔어요")
    text = await eng.status_context(USER)
    assert "탄 열차: 08:12 (2103호) → 신림 08:19 도착 예정" in text and "주변 열차:" in text


async def test_go_refuses_time_the_departure_guide_would_give_up_on(env):
    # 리뷰: 나온 지 40분이 넘으면 출발 안내가 바로 포기(만료)한다. 시작했다고 해 놓고 곧장 "마칠게요"가 가면 안 된다
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 50))
    r = await eng.change(USER, "go", time="08:05")
    assert r.ok is False and r.text == M.GO_TOO_OLD
    r = await eng.change(USER, "go", time="08:25")
    assert r.ok and session(store).state is State.DEPARTING
    assert not any("출발 안내를 마칠게요" in t for t in msgr.texts(USER))


# ---- 등록 설정(출근 요일·걷는 시간·환승 시간)도 GPT가 바꾼다. 역·방향·환승역은 /start ----

async def test_weekdays_setting_changes_commute_days(env):
    eng, store, msgr, clock, pos = env
    clock.set(kst(2026, 12, 9, 7, 0))  # 수요일
    r = await eng.change(USER, "weekdays", value="월화목금")
    assert r.ok and r.text == "✅ 출근 요일을 바꿨어요: 월화수목금 → 월화목금"
    assert store.get_route(USER)["weekdays"] == [0, 1, 3, 4]
    assert msgr.texts(USER)[-1] == r.text
    await run_until(eng, clock, kst(2026, 12, 9, 7, 56))
    assert pings(msgr) == 0  # 오늘(수)은 이제 출근 요일이 아니다
    r = await eng.change(USER, "weekdays", value="아무때나")
    assert r.ok is False and r.text == M.WHICH_DAYS
    assert store.get_route(USER)["weekdays"] == [0, 1, 3, 4]


async def test_walk_time_setting_two_numbers_and_one_number(env):
    eng, store, msgr, clock, pos = env
    r = await eng.change(USER, "walk_time", value="12 7")
    assert r.ok and r.text == "✅ 걸어서 8분 → 12분, 뛰면 5분 → 7분으로 바꿨어요."
    route = store.get_route(USER)
    assert (route["walk_s"], route["run_s"]) == (720, 420) and route["distance_m"] == 600
    r = await eng.change(USER, "walk_time", value="6분")  # 하나만 말하면 뛰는 시간은 같은 비율로
    assert r.ok and (store.get_route(USER)["walk_s"], store.get_route(USER)["run_s"]) == (360, 210)
    for bad in ("0", "70", "5 9", "빨리"):
        r = await eng.change(USER, "walk_time", value=bad)
        assert r.ok is False and r.text == M.WHICH_WALK, bad
    assert store.get_route(USER)["walk_s"] == 360


async def test_walk_time_applies_to_commute_in_progress(env):
    # 출근 중에 바꿔도 다음 판단부터 새 시간을 쓴다(열차 정보 캐시가 경로를 들고 있어 비운다)
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    assert "탈 열차: 08:12" in await eng.status_context(USER)
    assert (await eng.change(USER, "walk_time", value="20 15")).ok
    await eng.tick()
    assert "탈 열차: 08:12" not in await eng.status_context(USER)


async def test_transfer_time_setting(env):
    eng, store, msgr, clock, pos = env
    r = await eng.change(USER, "transfer_time", value="3")
    assert r.ok is False and r.text == M.NO_TRANSFER
    store.save_route(USER, {**ROUTE_X, "leg2": {**ROUTE_X["leg2"], "xfer_src": "data"}})
    r = await eng.change(USER, "transfer_time", value="4분")
    assert r.ok and r.text == "✅ 환승 시간을 3분 → 4분으로 바꿨어요."
    leg2 = store.get_route(USER)["leg2"]
    assert leg2["transfer_s"] == 240 and leg2["xfer_src"] == "user"  # 공개 데이터로 다시 덮지 않게
    for bad in ("0", "30", "금방"):
        r = await eng.change(USER, "transfer_time", value=bad)
        assert r.ok is False and r.text == M.WHICH_TRANSFER, bad


async def test_walk_time_change_keeps_user_picked_train(env):
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    assert (await eng.change(USER, "target", "08:12")).ok
    assert (await eng.change(USER, "walk_time", value="20 15")).ok
    await eng.tick()
    assert session(store).target_key.startswith("2103@")


async def test_status_context_tells_auto_from_picked_train(env):
    # 리뷰: 자동 열차를 '탈 열차'로만 보여 주면 GPT가 사용자가 고른 열차로 착각한다
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    assert "탈 열차: 08:12 (2103호) · 안 골라서 자동으로 정한 열차" in await eng.status_context(USER)  # 🏃 뛰면 탈 첫 열차
    await eng.change(USER, "target", "08:16")
    assert "탈 열차: 08:16 (2104호) · 사용자가 고른 열차" in await eng.status_context(USER)
