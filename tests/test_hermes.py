"""Hermes 플러그인: 문장·버튼을 엔진이 잡는지, 설정 읽기, PTB Application에 붙인 핸들러 라우팅."""

from datetime import datetime, timedelta, timezone

import pytest
from telegram import CallbackQuery, Chat, Location, Message, Update, User
from telegram.ext import Application, CallbackQueryHandler, MessageHandler, filters

from commute_mate import messages as M
from commute_mate.engine import Engine
from commute_mate.hermes import CommutePlugin, PluginConfig, engine_text, read_env_file
from tests.test_engine import DEV, STRANGER, USER, env  # noqa: F401  (fixture)


# ---------------------------------------------------------------- claims_text
@pytest.mark.parametrize(
    "chat,text,want",
    [
        (USER, "나가요", True),
        (USER, " 탔어요 ", True),
        (USER, "/go", True),
        (USER, "/ride", True),
        (USER, "/start", True),
        (USER, "오늘 날씨 어때?", False),
        (USER, "/status", False),  # 개발자만
        (DEV, "/status", True),
        (DEV, "/cmreset", True),
        (USER, "/cmreset", False),  # 개발자만
        (USER, "집 위치", True),
        (USER, "취소", False),  # "집 위치" 뒤에만
        (STRANGER, "나가요", False),
        (STRANGER, "/start", False),
        (STRANGER, "집 위치", False),
    ],
)
def test_claims_text(env, chat, text, want):  # noqa: F811
    eng, *_ = env
    assert eng.claims_text(chat, text) is want


def test_claims_text_onboarding(env):  # noqa: F811
    eng, store, *_ = env
    assert not eng.claims_text(USER, "신도림")
    store.save_onboarding(USER, {"step": "board"})
    assert eng.claims_text(USER, "신도림")  # 등록 중 입력은 엔진으로
    store.save_onboarding(USER, {"step": "done"})
    assert not eng.claims_text(USER, "신도림")


def test_claims_text_idle_onboarding_released(env):  # noqa: F811
    eng, store, *_ = env
    store.save_onboarding(USER, {"step": "board"})
    old = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat()
    store.db.execute("UPDATE onboarding SET updated_at=?", (old,))
    assert not eng.claims_text(USER, "신도림")  # 방치된 등록은 on_text도 버린다


async def test_claimed_text_matches_on_text(env):  # noqa: F811
    """잡지 않는 문장은 on_text에서 도움말만 나간다 = LLM으로 보내도 잃는 동작이 없다."""
    eng, store, msgr, *_ = env
    await eng.on_text(USER, "오늘 날씨 어때?")
    assert [s.text for s in msgr.sent] == [M.HELP]


def test_claims_callback():
    assert Engine.claims_callback(M.cb(3, 1, "go"))
    assert Engine.claims_callback("ob|board|0234")
    assert Engine.claims_callback("t:yes")
    assert not Engine.claims_callback("approve:abc")
    assert not Engine.claims_callback("")


def test_engine_text_alias():
    assert engine_text("/cmstatus") == "/status"
    assert engine_text("나가요") == "나가요"


# ---------------------------------------------------------------- 설정
def test_config_reads_repo_env_then_hermes_env(tmp_path):
    home, repo = tmp_path / "hermes", tmp_path / "repo"
    home.mkdir(), repo.mkdir()
    (home / ".env").write_text("TELEGRAM_ALLOWED_USERS=111, 222\nSEOUL_GENERAL_KEY=hermes-gk\n", encoding="utf-8")
    (repo / ".env").write_text('SEOUL_GENERAL_KEY="gk"\nSEOUL_REALTIME_KEY=\n# x=1\nTELEGRAM_BOT_TOKEN=ignored\n', encoding="utf-8")
    cfg = PluginConfig.load({}, home, repo)
    assert cfg.general_key == "gk" and cfg.realtime_key is None  # 레포 .env가 이긴다, 빈 값은 없음
    assert cfg.allowed == {111, 222} and cfg.dev_chat_id == 111  # 레포에 없으면 Hermes 허용 사용자
    assert cfg.db_path == str(repo / "data" / "commute.db") and cfg.lock_path == str(repo / "data" / "bot.lock")
    assert cfg.problems() == []


def test_config_repo_allowed_and_env_overrides(tmp_path):
    (tmp_path / ".env").write_text("ALLOWED_CHAT_IDS=7\nDEV_CHAT_ID=8\nTELEGRAM_ALLOWED_USERS=111\n", encoding="utf-8")
    cfg = PluginConfig.load({}, tmp_path / "nohome", tmp_path)
    assert cfg.allowed == {7} and cfg.dev_chat_id == 8
    cfg = PluginConfig.load({"COMMUTE_ALLOWED_CHAT_IDS": "5", "COMMUTE_DEV_CHAT_ID": "9", "COMMUTE_DB_PATH": "/x.db"}, tmp_path / "nohome", tmp_path)
    assert cfg.allowed == {5} and cfg.dev_chat_id == 9 and cfg.db_path == "/x.db"
    assert cfg.problems() == ["SEOUL_GENERAL_KEY가 없어요(레포 .env에 넣어 주세요)"]
    assert read_env_file(tmp_path / "none") == {}


# ---------------------------------------------------------------- PTB 라우팅
class SpyEngine:
    def __init__(self):
        self.texts, self.cbs, self.locs = [], [], []
        self.ticks = 0
        self.waiting = False

    def claims_text(self, chat, text):
        return chat == USER and text in ("나가요", "/status")

    def claims_location(self, chat):
        return chat == USER and self.waiting

    async def on_location(self, chat, lat, lon):
        self.locs.append((chat, lat, lon))

    claims_callback = staticmethod(Engine.claims_callback)

    async def on_text(self, chat, text, sent_at=None):
        self.texts.append((chat, text))

    async def on_callback(self, chat, data):
        self.cbs.append((chat, data))
        return None

    async def recover(self):
        pass

    async def tick(self):
        self.ticks += 1

    async def minute_check(self):
        pass

    async def _dev(self, key, text, every_s=600):
        pass


def _cfg():
    return PluginConfig(general_key="k", realtime_key=None, allowed={USER}, dev_chat_id=USER, db_path=":memory:", lock_path="/unused")


def _msg(app, chat, text, mid=1):
    m = Message(mid, datetime.now(timezone.utc), Chat(chat, "private"), from_user=User(chat, "u", False), text=text)
    m.set_bot(app.bot)
    return Update(mid, message=m)


def _loc(app, chat, lat, lon, mid=1, edited=False):
    m = Message(mid, datetime.now(timezone.utc), Chat(chat, "private"), from_user=User(chat, "u", False), location=Location(lon, lat))
    m.set_bot(app.bot)
    return Update(mid, edited_message=m) if edited else Update(mid, message=m)


def _cb(app, chat, data):
    m = Message(1, datetime.now(timezone.utc), Chat(chat, "private"))
    q = CallbackQuery("q1", User(chat, "u", False), "ci", message=m, data=data)
    q.set_bot(app.bot)
    return Update(2, callback_query=q)


@pytest.fixture
async def wired():
    app = Application.builder().token("123:abc").build()
    spy = SpyEngine()
    plugin = CommutePlugin(_cfg(), engine_factory=lambda _m: spy, lock=lambda _p: object())
    core = {"text": [], "cb": [], "loc": []}

    async def core_text(u, c):
        core["text"].append(u.effective_message.text)

    async def core_loc(u, c):
        loc = u.effective_message.location
        core["loc"].append((loc.latitude, loc.longitude))

    async def core_cb(u, c):
        core["cb"].append(u.callback_query.data)

    plugin.factory(app, None)  # Hermes는 기본 핸들러보다 먼저 factory를 부른다
    app.add_handler(MessageHandler(filters.TEXT, core_text))
    app.add_handler(MessageHandler(filters.LOCATION, core_loc))  # Hermes는 위치 핀을 LLM에 넘긴다
    app.add_handler(CallbackQueryHandler(core_cb))
    app._initialized = True  # initialize()는 getMe 네트워크 호출이라 건너뛴다
    yield app, spy, core, plugin
    for t in plugin._tasks:
        t.cancel()


async def test_routes_claimed_text_to_engine(wired):
    app, spy, core, _ = wired
    await app.process_update(_msg(app, USER, "나가요"))
    await app.process_update(_msg(app, USER, "안녕", 2))
    assert spy.texts == [(USER, "나가요")]
    assert core["text"] == ["안녕"]


async def test_status_goes_to_hermes_and_alias_to_engine(wired):
    app, spy, core, _ = wired
    await app.process_update(_msg(app, USER, "/status"))
    await app.process_update(_msg(app, USER, "/cmstatus", 2))
    assert core["text"] == ["/status"]
    assert spy.texts == [(USER, "/status")]


async def test_routes_engine_buttons_only(wired):
    app, spy, core, _ = wired
    await app.process_update(_cb(app, USER, M.cb(1, 1, "go")))
    await app.process_update(_cb(app, USER, "hermes:approve"))
    assert spy.cbs == [(USER, M.cb(1, 1, "go"))]
    assert core["cb"] == ["hermes:approve"]


async def test_routes_awaited_location_to_engine(wired):
    app, spy, core, _ = wired
    await app.process_update(_loc(app, USER, 37.5, 127.0))
    assert spy.locs == [] and core["loc"] == [(37.5, 127.0)]  # 기다리지 않은 위치는 Hermes로
    spy.waiting = True
    await app.process_update(_loc(app, USER, 37.6, 127.04, mid=2))
    assert spy.locs == [(USER, 37.6, 127.04)] and len(core["loc"]) == 1


async def test_live_location_updates_stay_with_hermes(wired):
    app, spy, core, _ = wired
    spy.waiting = True
    await app.process_update(_loc(app, USER, 37.6, 127.04, edited=True))  # 실시간 위치 공유의 갱신
    assert spy.locs == [] and core["loc"] == [(37.6, 127.04)]


async def test_loops_start_once(wired):
    app, spy, core, plugin = wired
    plugin.factory(app, None)  # 재연결로 다시 불려도 루프는 하나
    assert len(plugin._tasks) == 1


def test_locked_out_engine_not_wired():
    app = Application.builder().token("123:abc").build()
    plugin = CommutePlugin(_cfg(), engine_factory=lambda _m: SpyEngine(), lock=lambda _p: None)
    plugin.factory(app, None)
    assert plugin.disabled and not any(app.handlers.values())


# ---------------------------------------------------------------- 부른 사람, 루프 다리, pre_llm_call
def test_caller_chat():
    from commute_mate.hermes import caller_chat

    cfg = PluginConfig(general_key="k", realtime_key=None, allowed={USER, DEV}, dev_chat_id=DEV, db_path=":memory:", lock_path="/x")

    def env(platform, chat=""):
        return {"HERMES_SESSION_PLATFORM": platform, "HERMES_SESSION_CHAT_ID": chat}.get

    assert caller_chat(cfg, env("telegram", str(USER))) == USER
    assert caller_chat(cfg, env("telegram", str(STRANGER))) is None
    assert caller_chat(cfg, env("telegram", "")) is None
    assert caller_chat(cfg, env("cli")) == DEV  # 채팅이 없는 곳은 소유자
    assert caller_chat(cfg, env("")) == DEV
    assert caller_chat(cfg, env("discord", str(USER))) is None


@pytest.fixture
def loop_thread():
    import asyncio
    import threading

    loop = asyncio.new_event_loop()
    t = threading.Thread(target=loop.run_forever, daemon=True)
    t.start()
    yield loop, t
    loop.call_soon_threadsafe(loop.stop)
    t.join(2)
    loop.close()


def _plugin_on(loop_thread, engine):
    loop, t = loop_thread
    plugin = CommutePlugin(_cfg(), engine_factory=lambda _m: engine, lock=lambda _p: object())
    plugin.engine = engine
    plugin.loop, plugin._loop_thread = loop, t.ident
    return plugin


def test_call_runs_on_loop_thread(loop_thread):
    import threading

    plugin = _plugin_on(loop_thread, SpyEngine())

    async def where():
        return threading.get_ident()

    assert plugin.call(lambda: where()) == loop_thread[1].ident


async def test_call_from_loop_thread_refuses():
    plugin = CommutePlugin(_cfg(), engine_factory=lambda _m: SpyEngine(), lock=lambda _p: object())
    plugin.engine = SpyEngine()
    plugin._capture_loop()  # 이 테스트가 도는 루프 = 게이트웨이 루프

    async def nothing():
        return 1

    with pytest.raises(RuntimeError):
        plugin.call(lambda: nothing())


def test_call_without_engine_refuses():
    plugin = CommutePlugin(_cfg(), engine_factory=lambda _m: SpyEngine(), lock=lambda _p: object())
    with pytest.raises(RuntimeError):
        plugin.call(lambda: None)


class ContextEngine(SpyEngine):
    def __init__(self):
        super().__init__()
        self.asked = []
        self.trip_calls = []

    async def start_trip(self, chat, origin, dest, via=None):
        from commute_mate.engine import ChangeResult

        self.trip_calls.append((chat, origin, dest, via))
        return ChangeResult(True, "🧭")

    async def status_context(self, chat):
        self.asked.append(chat)
        return "X"

    async def change(self, chat, action, train=None, time=None, value=None):
        from commute_mate.engine import ChangeResult, TrainChoice

        return ChangeResult(False, M.WHICH_TRAIN, (TrainChoice("2102@29310", "2102", 8 * 3600 + 8 * 60, 180, "departed"),))


def test_pre_llm_call_hook(loop_thread):
    eng = ContextEngine()
    plugin = _plugin_on(loop_thread, eng)
    assert plugin.pre_llm_call(platform="telegram", sender_id=str(USER), session_id="s", user_message="앞 열차 탔어") == {"context": "X"}
    assert plugin.pre_llm_call(platform="cli", sender_id=str(USER)) is None
    assert plugin.pre_llm_call(platform="telegram", sender_id=str(STRANGER)) is None
    assert eng.asked == [USER]


def test_trip_for_tool_calls_engine(loop_thread):
    eng = ContextEngine()
    plugin = _plugin_on(loop_thread, eng)
    assert plugin.trip_for_tool(USER, {"from": "월곡", "to": "교대", "via": "약수"}) == {"ok": True, "result": "🧭"}
    assert eng.trip_calls == [(USER, "월곡", "교대", "약수")]


def test_change_for_tool_maps_result(loop_thread):
    plugin = _plugin_on(loop_thread, ContextEngine())
    out = plugin.change_for_tool(USER, {"action": "boarded", "train": "07:00"})
    assert out == {"ok": False, "result": M.WHICH_TRAIN,
                   "choices": [{"key": "2102@29310", "time": "08:08", "train_no": "2102", "status": "departed", "delay_min": 3}]}


class ValueEngine(SpyEngine):
    def __init__(self):
        super().__init__()
        self.asked = []

    async def change(self, chat, action, train=None, time=None, value=None):
        from commute_mate.engine import ChangeResult

        self.asked.append((action, value))
        return ChangeResult(True, "✅")


def test_change_for_tool_passes_value(loop_thread):
    eng = ValueEngine()
    plugin = _plugin_on(loop_thread, eng)
    assert plugin.change_for_tool(USER, {"action": "walk_time", "value": "12 7"})["ok"] is True
    assert eng.asked == [("walk_time", "12 7")]


class SlowEngine(SpyEngine):
    def __init__(self):
        super().__init__()
        self.done = False

    async def change(self, chat, action, train=None, time=None, value=None):
        import asyncio

        from commute_mate.engine import ChangeResult

        await asyncio.sleep(0.3)
        self.done = True
        return ChangeResult(True, "✅")


def test_change_for_tool_timeout_does_not_cancel(loop_thread):
    # M1→Important: 시간 초과 때 진행 중인 정정을 취소하지 않고, LLM에게 다시 부르지 말라고 알린다
    import time

    eng = SlowEngine()
    plugin = _plugin_on(loop_thread, eng)
    plugin.change_timeout = 0.05
    out = plugin.change_for_tool(USER, {"action": "boarded", "train": "prev"})
    assert out["ok"] is False and out.get("pending") is True and "다시" in out["error"]
    time.sleep(0.5)
    assert eng.done  # 취소되지 않고 끝까지 처리됐다


def test_config_invite_code_and_member_cap(tmp_path):
    (tmp_path / ".env").write_text("ALLOWED_CHAT_IDS=7\nINVITE_CODE=abc\nMAX_MEMBERS=3\n", encoding="utf-8")
    cfg = PluginConfig.load({}, tmp_path / "nohome", tmp_path)
    assert cfg.invite_code == "abc" and cfg.max_members == 3
    cfg = PluginConfig.load({"COMMUTE_INVITE_CODE": "zz"}, tmp_path / "nohome", tmp_path)
    assert cfg.invite_code == "zz"
    (tmp_path / ".env").write_text("ALLOWED_CHAT_IDS=7\n", encoding="utf-8")
    cfg = PluginConfig.load({}, tmp_path / "nohome", tmp_path)
    assert cfg.invite_code is None and cfg.max_members == 10


def test_config_member_chat(tmp_path):
    (tmp_path / ".env").write_text("ALLOWED_CHAT_IDS=7\nMEMBER_CHAT_MODEL=gpt-5.4-mini\nMEMBER_CHAT_DAILY=5\n", encoding="utf-8")
    cfg = PluginConfig.load({}, tmp_path / "nohome", tmp_path)
    assert cfg.member_chat_model == "gpt-5.4-mini" and cfg.member_chat_daily == 5
    (tmp_path / ".env").write_text("ALLOWED_CHAT_IDS=7\n", encoding="utf-8")
    cfg = PluginConfig.load({}, tmp_path / "nohome", tmp_path)
    assert cfg.member_chat_model is None and cfg.member_chat_daily == 20


async def test_member_chat_uses_host_llm_with_member_model():
    from dataclasses import replace as dc_replace
    from types import SimpleNamespace

    from commute_mate.clock import FakeClock
    from commute_mate.engine import Engine, EngineConfig
    from commute_mate.store import Store
    from tests.test_engine import FakeDirectory, FakePositions, FakeTimetables, kst

    calls = []

    class HostLLM:
        async def acomplete(self, messages, **kw):
            calls.append((messages, kw))
            return SimpleNamespace(text=" 답 ")

    def make_engine(_m):
        return Engine(Store(":memory:"), _m, FakeClock(kst(2026, 12, 9, 7, 50)), FakeTimetables(), FakePositions(),
                      FakeDirectory(), EngineConfig(allowed={USER}))

    cfg = dc_replace(_cfg(), invite_code="abc", member_chat_model="gpt-5.4-mini", member_chat_daily=5)
    plugin = CommutePlugin(cfg, engine_factory=make_engine, lock=lambda _p: object())
    plugin.llm = HostLLM()
    assert plugin._ensure_engine()
    mc = plugin.engine.member_chat
    assert mc.daily_limit == 5
    assert await mc.complete([{"role": "user", "content": "x"}]) == "답"
    assert calls[0][1]["model"] == "gpt-5.4-mini" and calls[0][1]["max_tokens"] > 0

    bare = CommutePlugin(_cfg(), engine_factory=make_engine, lock=lambda _p: object())
    assert bare._ensure_engine() and bare.engine.member_chat is None

    closed = CommutePlugin(_cfg(), engine_factory=make_engine, lock=lambda _p: object())  # 초대 코드 없음
    closed.llm = HostLLM()
    assert closed._ensure_engine() and closed.engine.member_chat is None


# ---------------------------------------------------------------- 아침 브리핑 연결
async def test_brief_uses_host_llm_without_model_override():
    from dataclasses import replace as dc_replace
    from types import SimpleNamespace

    from commute_mate.brief.service import MorningBrief
    from commute_mate.clock import FakeClock
    from commute_mate.engine import EngineConfig
    from commute_mate.store import Store
    from tests.test_brief_service import FakeNews, FakeWeather, coords
    from tests.test_engine import FakeDirectory, FakePositions, FakeTimetables, kst

    calls = []

    class HostLLM:
        async def acomplete(self, messages, **kw):
            calls.append(kw)
            return SimpleNamespace(text=" 요약 ")

    def make_engine(m):
        store, clock = Store(":memory:"), FakeClock(kst(2026, 12, 16, 6, 45))
        eng = Engine(store, m, clock, FakeTimetables(), FakePositions(), FakeDirectory(), EngineConfig(allowed={USER}))
        eng.brief = MorningBrief(store, m, clock, coords, FakeWeather(), FakeNews())
        return eng

    plugin = CommutePlugin(dc_replace(_cfg(), member_chat_model="gpt-mini"), engine_factory=make_engine, lock=lambda _p: object())
    plugin.llm = HostLLM()
    assert plugin._ensure_engine()
    assert await plugin.engine.brief.complete([{"role": "user", "content": "x"}]) == "요약"
    assert calls[0]["purpose"] == "commute-mate morning brief" and "model" not in calls[0] and calls[0]["max_tokens"] > 0

    bare = CommutePlugin(_cfg(), engine_factory=make_engine, lock=lambda _p: object())
    assert bare._ensure_engine() and bare.engine.brief.complete is None


def test_register_takes_llm_without_invite_code(monkeypatch):
    import commute_mate.hermes as H

    class Ctx:
        llm = object()

        def register_platform_handler(self, *a, **k):
            pass

        def register_tool(self, **k):
            pass

        def register_hook(self, *a, **k):
            pass

    monkeypatch.setattr(H, "_PLUGIN", None)
    monkeypatch.setattr(PluginConfig, "load", classmethod(lambda cls, *a: _cfg()))
    ctx = Ctx()
    H.register(ctx)
    assert H._PLUGIN.cfg.invite_code is None and H._PLUGIN.llm is ctx.llm


def test_build_engine_attaches_brief(tmp_path):
    from commute_mate.assemble import build_engine
    from commute_mate.brief.service import MorningBrief
    from commute_mate.messenger.fake import FakeMessenger

    eng = build_engine(db_path=str(tmp_path / "c.db"), general_key="k", realtime_key=None, messenger=FakeMessenger(),
                       allowed={USER}, dev_chat_id=None)
    assert isinstance(eng.brief, MorningBrief) and eng.brief.complete is None and eng.brief.dev is not None


# ---------------------------------------------------------------- ctx.llm 프로필 범위 (멀티플렉스 게이트웨이, 12/15 UnscopedSecretError)
async def test_llm_calls_run_inside_profile_scope():
    from contextlib import contextmanager
    from dataclasses import replace as dc_replace
    from types import SimpleNamespace

    state = {"in": False, "binds": 0}
    seen = []

    @contextmanager
    def scope():
        state["in"], state["binds"] = True, state["binds"] + 1
        try:
            yield
        finally:
            state["in"] = False

    class HostLLM:
        async def acomplete(self, messages, **kw):
            seen.append((kw["purpose"], state["in"]))
            return SimpleNamespace(text="답")

    plugin = CommutePlugin(dc_replace(_cfg(), invite_code="abc"), engine_factory=lambda _m: None, lock=lambda _p: object())
    plugin.llm, plugin.llm_scope = HostLLM(), scope
    await plugin._member_complete([{"role": "user", "content": "x"}])
    await plugin._brief_complete([{"role": "user", "content": "x"}])
    assert seen == [("commute-mate member chat", True), ("commute-mate morning brief", True)]
    assert state == {"in": False, "binds": 2}


def test_llm_scope_outside_hermes_is_a_no_op():
    from commute_mate.hermes import llm_scope

    with llm_scope():
        pass


def test_config_reads_kric_key(tmp_path):
    (tmp_path / ".env").write_text("SEOUL_GENERAL_KEY=g\nKRIC_SERVICE_KEY=kk\n", encoding="utf-8")
    assert PluginConfig.load({}, tmp_path / "nohome", tmp_path).kric_key == "kk"
    (tmp_path / ".env").write_text("SEOUL_GENERAL_KEY=g\n", encoding="utf-8")
    assert PluginConfig.load({}, tmp_path / "nohome", tmp_path).kric_key is None
