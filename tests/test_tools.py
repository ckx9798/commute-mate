"""LLM 조회 도구: 경로, 오늘 상황, 최근 기록. Hermes 등록."""

import json
from pathlib import Path

from commute_mate import messages as M
from commute_mate.hermes import PluginConfig, register_tools
from commute_mate.store import Store
from commute_mate.tools import SCHEMAS, CommuteTools, history_info, route_info, today_info
from tests.test_engine import NAMES, ROUTE, ROUTE_X, USER, env, kst, run_until  # noqa: F401  (fixture)


def test_route_info_single_and_transfer():
    store = Store(":memory:")
    assert route_info(store, USER)["registered"] is False
    store.save_route(USER, ROUTE)
    r = route_info(store, USER)
    assert r["legs"] == [{"line": "02호선", "board": "신도림", "toward_next_station": "대림", "alight": "신림", "stations": 4}]
    assert r["depart_time"] == "08:10" and r["ping_time"] == "07:55" and r["weekdays"] == "월화수목금"
    assert r["walk_minutes"] == 8.0 and "transfer_minutes" not in r
    store.save_route(USER, ROUTE_X)
    r = route_info(store, USER)
    assert [leg["line"] for leg in r["legs"]] == ["02호선", "신림선"] and r["legs"][1]["alight"] == "서울대벤처타운"
    assert r["transfer_minutes"] == 3.0 and "fast_transfer_car_door" not in r
    store.save_route(USER, {**ROUTE_X, "leg2": {**ROUTE_X["leg2"], "fast_xfer": "1-1"}})
    assert route_info(store, USER)["fast_transfer_car_door"] == "1-1"


async def test_today_before_and_during(env):  # noqa: F811
    eng, store, msgr, clock, pos = env
    t = today_info(store, USER, clock.now())
    assert t["service_date"] == "2026-12-09" and t["commute_day"] is True and t["session"] is None
    assert "07:55" in t["note"]

    await run_until(eng, clock, kst(2026, 12, 9, 7, 56))  # 핑
    await eng.on_text(USER, "나가요")
    t = today_info(store, USER, clock.now())
    s = t["session"]
    assert s["state"] == "departing" and s["left_home_at"] == "07:56"
    assert s["target_train"]["train_no"].startswith("21")
    whats = [m["what"] for m in s["messages_sent"]]
    assert whats[:2] == ["출근 알림", "출발 판정"]


def test_today_not_commute_day():
    store = Store(":memory:")
    store.save_route(USER, ROUTE)
    t = today_info(store, USER, kst(2026, 12, 12, 9, 0))  # 토요일
    assert t["commute_day"] is False and "요일" in t["note"]
    assert today_info(Store(":memory:"), USER, kst(2026, 12, 9, 9, 0))["registered"] is False


async def test_history_counts(env):  # noqa: F811
    eng, store, msgr, clock, pos = env
    await run_until(eng, clock, kst(2026, 12, 9, 7, 56))
    await eng.on_text(USER, "탔어요")  # 탭으로 탑승
    h = history_info(store, USER, clock.now(), days=7)
    assert h["from"] == "2026-12-03" and h["to"] == "2026-12-09"
    assert h["commute_days_in_range"] == 5  # 12/3(목)~12/9(수) 평일
    assert h["days_with_session"] == 1 and h["days_used"] == 1
    s = h["sessions"][0]
    assert s["boarded_by"] == "[탔어요] 버튼" and s["boarded_train"]["train_no"].startswith("21")
    assert history_info(store, USER, clock.now(), days=999)["from"] == "2026-11-09"  # 31일로 제한


def test_tools_open_their_own_connection(tmp_path):
    db = str(tmp_path / "c.db")
    Store(db).save_route(USER, ROUTE)
    tools = CommuteTools(db, lambda: USER, clock=lambda: kst(2026, 12, 9, 7, 0))
    out = tools.commute_route({})
    assert isinstance(out, str)  # Hermes 도구 계약: 문자열만 받는다
    assert json.loads(out)["legs"][0]["board"] == NAMES[234]
    assert json.loads(tools.commute_today({}, task_id="x"))["session"] is None  # Hermes가 넘기는 추가 인자는 무시
    assert json.loads(tools.commute_history({"days": 3}))["from"] == "2026-12-07"


class FakeCtx:
    def __init__(self):
        self.tools = {}

    def register_tool(self, **kw):
        self.tools[kw["name"]] = kw


def test_register_tools_with_owner(tmp_path):
    cfg = PluginConfig(general_key="k", realtime_key=None, allowed={USER, 77}, dev_chat_id=USER,
                       db_path=str(tmp_path / "c.db"), lock_path="/unused")
    ctx = FakeCtx()
    assert register_tools(ctx, cfg) == [n for n in SCHEMAS if n not in ("commute_change", "commute_trip")]
    t = ctx.tools["commute_history"]
    assert t["toolset"] == "commute" and t["schema"]["name"] == "commute_history"
    assert t["schema"]["parameters"]["properties"]["days"]["maximum"] == 31
    assert json.loads(t["handler"]({"days": 2}))["days_with_session"] == 0


def test_owner_choice():
    base = dict(general_key="k", realtime_key=None, db_path=":memory:", lock_path="/x")
    assert PluginConfig(allowed={5, 9}, dev_chat_id=9, **base).owner == 9
    assert PluginConfig(allowed={5, 9}, dev_chat_id=1, **base).owner == 5
    assert PluginConfig(allowed=set(), dev_chat_id=None, **base).owner is None


def test_tools_refuse_when_caller_unknown(tmp_path):
    tools = CommuteTools(str(tmp_path / "c.db"), lambda: None)
    assert "error" in json.loads(tools.commute_route({}))
    assert "error" in json.loads(tools.commute_change({"action": "stop"}))


def test_change_tool_rejects_stranger(tmp_path):
    calls = []
    tools = CommuteTools(str(tmp_path / "c.db"), lambda: None, change=lambda chat, args: calls.append(chat) or {})
    assert "error" in json.loads(tools.commute_change({"action": "boarded", "train": "prev"}))
    assert calls == []


def test_change_tool_returns_result_json(tmp_path):
    seen = []
    tools = CommuteTools(str(tmp_path / "c.db"), lambda: USER,
                         change=lambda chat, args: seen.append((chat, args)) or {"ok": True, "result": "✅", "choices": []})
    out = tools.commute_change({"action": "boarded", "train": "08:08"}, task_id="t")
    assert isinstance(out, str) and json.loads(out)["ok"] is True
    assert seen == [(USER, {"action": "boarded", "train": "08:08"})]
    assert "error" in json.loads(tools.commute_change({"action": "fly"}))  # 모르는 동작은 엔진까지 가지 않는다
    assert len(seen) == 1
    tools.commute_change({"action": "weekdays", "value": "월화목금", "extra": "x"})
    assert seen[-1] == (USER, {"action": "weekdays", "value": "월화목금"})  # value는 넘기고 모르는 인자는 버린다


def test_change_tool_reports_engine_unavailable(tmp_path):
    def boom(chat, args):
        raise RuntimeError("엔진 없음")

    tools = CommuteTools(str(tmp_path / "c.db"), lambda: USER, change=boom)
    out = json.loads(tools.commute_change({"action": "stop"}))
    assert out["ok"] is False and "error" in out


def test_register_tools_with_plugin_adds_change(tmp_path):
    from commute_mate.hermes import CommutePlugin

    cfg = PluginConfig(general_key="k", realtime_key=None, allowed={USER}, dev_chat_id=USER,
                       db_path=str(tmp_path / "c.db"), lock_path="/unused")
    ctx = FakeCtx()
    names = register_tools(ctx, cfg, CommutePlugin(cfg))
    assert names == ["commute_route", "commute_today", "commute_history", "commute_change", "commute_trip"]
    assert ctx.tools["commute_trip"]["schema"]["parameters"]["required"] == ["from", "to"]
    schema = ctx.tools["commute_change"]["schema"]["parameters"]
    assert schema["required"] == ["action"] and {"depart_time", "go", "usual_depart"} <= set(schema["properties"]["action"]["enum"])
    assert register_tools(FakeCtx(), cfg) == ["commute_route", "commute_today", "commute_history"]


def test_trip_tool_passes_args_and_checks_them(tmp_path):
    seen = []
    tools = CommuteTools(str(tmp_path / "c.db"), lambda: USER, trip=lambda chat, a: seen.append((chat, a)) or {"ok": True, "result": "🧭"})
    assert json.loads(tools.commute_trip({"from": "월곡", "to": "교대", "x": 1}))["ok"] is True
    assert seen == [(USER, {"from": "월곡", "to": "교대"})]
    assert json.loads(tools.commute_trip({"from": "월곡"}))["ok"] is False and len(seen) == 1
    assert "error" in json.loads(CommuteTools(str(tmp_path / "c.db"), lambda: None, trip=lambda c, a: {}).commute_trip({"from": "a", "to": "b"}))

    def boom(chat, args):
        raise RuntimeError("엔진 없음")
    out = json.loads(CommuteTools(str(tmp_path / "c.db"), lambda: USER, trip=boom).commute_trip({"from": "a", "to": "b"}))
    assert out["ok"] is False and "error" in out


async def test_today_shows_live_trip(env):  # noqa: F811
    eng, store, *_ = env
    store.create_trip(USER, "2026-12-09", {**ROUTE, "walk_s": 0, "run_s": 0}, 28200)
    out = today_info(store, USER, kst(2026, 12, 9, 7, 51))
    assert out["trip"]["from"] == "신도림" and out["trip"]["to"] == "신림" and out["trip"]["state"] == "departing"
    assert history_info(store, USER, kst(2026, 12, 9, 7, 51))["days_with_session"] == 0  # 일회용은 출근 기록이 아니다


def test_context_rules_point_to_trip_tool():
    assert any("commute_trip" in r and "고치지 않는다" in r for r in M.CONTEXT_RULES)


def test_plugin_yaml_lists_trip_tool():
    assert "  - commute_trip" in (Path(__file__).parents[1] / "hermes-plugin" / "plugin.yaml").read_text()
