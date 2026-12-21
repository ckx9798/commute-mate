# 일회용 경로 안내 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 출발역·도착역만 말하면 등록 출근은 그대로 둔 채 지금 바로 한 번 안내한다(출발 목록 → 카운트다운 → 환승 → 하차).

**Architecture:** 세션에 종류(`kind`: commute|trip)와 일회용 경로 사본(`route`)을 둔다. 엔진의 열차 계산(`_tick_session` 이하)은 `Ctx` 하나로 도니, `_ctx`가 일회용 세션이면 세션의 경로를 쓰게 하고 입구(문장·버튼·도구)만 고친다. 경로 만들기는 새 모듈 `trip.py`가 등록 흐름의 역 찾기·방향·환승 후보 계산을 함께 써서 한다.

**Tech Stack:** Python 3.12, SQLite, pytest-asyncio. 테스트: `.venv/bin/python -m pytest -q` (시작 전 642 passed)

**Spec:** `docs/superpowers/specs/2026-12-21-one-off-trip-design.md`

## Global Constraints

- 등록 경로(`routes`)는 일회용 코드가 읽기만 한다. 일회용 경로 사본은 세션에만 저장한다(`save_route`를 부르지 않는다).
- 출근 쪽 동작(출발 목록 라벨·자동 규칙, 매일 알림, 아침 브리핑, `/start`)은 바꾸지 않는다. 바뀌는 것은 "일회용이 진행 중일 때 출근 알림을 미룬다"와 "출근이 `PINGED`일 때 일회용을 시작하면 `SKIPPED`"뿐이다.
- 일회용 출발 목록: 열차는 `_upcoming`(지금 기준 1분 뒤~1시간, 도착순) 3대, 라벨 없음(`▫️ HH:MM`). **안 고르면 2번째 열차, 하나면 그 열차.** 환승 목록은 `_leg2_pick` 그대로, 라벨만 없음.
- 일회용 경로 dict: `line, board_cd, next_cd, alight_cd, inout_tag, updn_line, stations, walk_s=0, run_s=0` (+ `leg2`). `depart_time·weekdays·baseline·distance_m`은 넣지 않는다.
  `leg2.transfer_s` = `transfer_seconds(...)`가 있으면 그 값(`xfer_src="data"`), 없으면 **180**(`xfer_src="default"`). `fast_xfer`는 등록 흐름과 같은 방식.
- 실시간 위치 조회 한도: 출근은 `cfg.budget`(900), 일회용은 `cfg.trip_budget`(**600**). 그날 `api_count`가 한도 이상이면 시간표로만.
- 환승역 후보 버튼은 **10분**(`TRIP_ASK_S = 600`) 유효. 후보는 정거장 수 합, 2구간 정거장 수 순으로 4개까지.
- 문장 형식: `TRIP_RE = re.compile(r"^(.+?)에서 (.+?)(?:까지)? 안내$")`. 등록 중에는 지금처럼 모든 문장이 등록 흐름으로 간다.
- 문구(새로 `messages.py`에 둔다, 그대로 쓴다):
  - `TRIP_BUSY = "지금 안내 중인 경로가 있어요. [그만]으로 끝낸 뒤 다시 보내 주세요."`
  - `TRIP_RETRY = "시간표에서 방향을 확인하지 못했어요. 잠시 뒤 다시 보내 주세요."`
  - `TRIP_LOOKUP_FAILED = "역 정보를 불러오지 못했어요. 잠시 뒤 다시 보내 주세요."`
  - `TRIP_SAME = "출발역과 도착역이 같아요."`
  - `TRIP_NO_TRAINS = "이 구간은 시간표에 바로 가는 열차가 없어요. 다른 역으로 다시 보내 주세요."`
  - `trip_no_path(o, d) = f"{o}에서 {d}까지 한 번 갈아타서 가는 길을 찾지 못했어요."`
  - `trip_head(o, d, xfer=None)` = `f"🧭 {o} → {d}"` + (`f" ({역}에서 {호선} 환승)"` if xfer)
  - `trip_ask(o, d, options)` = 글 `f"🧭 {o} → {d}\n어디서 갈아탈까요?"`, 버튼 후보마다 한 줄 `(f"{t_name} · {line_label(line)}", f"tp:{i}")`, 끝 줄 `("그만", "tp:x")`
  - `TRIP_ASK_EXPIRED = "지난 버튼이에요. 다시 보내 주세요."`, `TRIP_ASK_CANCELLED = "알겠어요. 안내하지 않을게요."`
  - `TRIP_STOPPED = "안내를 그만했어요."`, `TRIP_ASKED = "어디서 갈아탈지 버튼으로 물었어요."`, `trip_started(o, d) = f"🧭 {o} → {d} 안내를 시작했어요."`
  - `trip_state(o, d, state_ko) = f"일회용 경로 안내 중 · {o} → {d} · {state_ko}"`
  - 버튼 [오늘 그만]은 일회용에서 **[그만]**.
- 이 Mac에서 게이트웨이·단독 봇을 띄우거나 Hermes LLM을 부르지 않는다(운영 토큰이 있다). 검증은 테스트로만.
- 푸시·배포는 이 계획에 없다. 배포할 때는 먼저 서버 `data/commute.db`를 백업한다(테이블 옮기기가 있다).

## Review Focus

1. 일회용 안내 중에 출근 세션의 옛 버튼([오늘 그만]·[나가요]·[탔어요])을 누름 → 일회용은 그대로, 출근이 같이 시작되지 않는다. (Task 3, Task 5 테스트)
2. 일회용 안내 중 봇 재시작 → 세션의 경로 사본으로 이어서 안내한다. (Task 3 테스트)
3. 일회용 안내 중 출근 설정(걷는 시간) 변경 → 열차 정보 캐시를 비워도 일회용 경로·목표 그대로, 안내 계속. (Task 5 테스트)
4. "월곡역에서 교대역까지 안내"처럼 '역'·'까지'가 붙은 문장 → 같은 경로. (Task 2, Task 4 테스트)
5. 지금부터 1시간 안에 열차가 없음(막차 뒤) → "열차 정보를 못 찾았어요" + [그만], 오류 없음. (Task 3 테스트)

---

### Task 1: 세션 종류와 일회용 경로 저장

**Files:**
- Modify: `src/commute_mate/domain/session.py` (`Session` 필드 2개)
- Modify: `src/commute_mate/store.py` (스키마, 테이블 옮기기, 세션 조회, `delete_user`)
- Test: `tests/test_store.py`

**Interfaces:**
- Produces:
  - `Session.kind: str = "commute"`, `Session.route: dict | None = field(default=None, hash=False)` (일회용 경로 사본)
  - `Store.create_trip(chat_id: int, date: str, route: dict, left_home_at: int) -> Session` — `kind="trip"`, `state=DEPARTING`
  - `Store.live_trip(chat_id: int, date: str) -> Session | None` — 그날 `departing·riding·alighting·transferring`인 일회용 중 id가 가장 큰 것
  - `get_session`·`get_or_create_session`·`recent_sessions`는 출근 세션(`kind='commute'`)만 본다. `sessions_on`·`get_session_by_id`는 모두 본다.

- [ ] **Step 1: 실패하는 테스트 쓰기** (`tests/test_store.py`)

```python
def test_trips_live_beside_commute():
    st = store()
    c = st.get_or_create_session(10, "2026-12-09")
    t1 = st.create_trip(10, "2026-12-09", {"line": "02호선"}, 100)
    t2 = st.create_trip(10, "2026-12-09", {"line": "02호선"}, 200)
    assert len({c.id, t1.id, t2.id}) == 3
    assert t1.kind == "trip" and t1.state is State.DEPARTING and t1.left_home_at == 100 and t1.route == {"line": "02호선"}
    assert st.get_session(10, "2026-12-09").id == c.id and st.get_or_create_session(10, "2026-12-09").id == c.id
    assert len(st.sessions_on("2026-12-09")) == 3
    assert st.live_trip(10, "2026-12-09").id == t2.id
    st.save_session(replace(t2, state=State.DONE))
    assert st.live_trip(10, "2026-12-09").id == t1.id
    st.save_session(replace(t1, state=State.CANCELLED))
    assert st.live_trip(10, "2026-12-09") is None


def test_recent_sessions_skip_trips():
    st = store()
    st.get_or_create_session(10, "2026-12-09")
    st.create_trip(10, "2026-12-09", {}, 0)
    assert [s.kind for s in st.recent_sessions(10, "2026-12-01")] == ["commute"]


def test_old_sessions_table_moves_over(tmp_path):
    import sqlite3
    path = str(tmp_path / "old.db")
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, date TEXT NOT NULL, "
               "state TEXT NOT NULL, data TEXT NOT NULL, updated_at TEXT, UNIQUE(chat_id, date))")
    db.execute("INSERT INTO sessions VALUES (7, 10, '2026-12-09', 'done', ?, NULL)",
               ('{"chat_id": 10, "date": "2026-12-09", "state": "done", "version": 2}',))
    db.commit()
    db.close()
    st = Store(path)
    old = st.get_session(10, "2026-12-09")
    assert old.id == 7 and old.kind == "commute" and old.state is State.DONE and old.version == 2
    assert st.get_or_create_session(10, "2026-12-09").id == 7  # 출근은 여전히 사람·날짜당 하나
    trip = st.create_trip(10, "2026-12-09", {}, 0)  # 같은 날 일회용은 막히지 않는다
    assert trip.id > 7
    Store(path)  # 두 번 열어도 다시 옮기지 않는다
```

`test_delete_user_clears_brief_state`에 `s.kv_set("trip_ask:1", "x")`를 넣고 `delete_user(1)` 뒤 `s.kv_get("trip_ask:1") is None`을 확인하는 줄을 더한다.

- [ ] **Step 2: 실패 확인** — `.venv/bin/python -m pytest tests/test_store.py -q` → `AttributeError: 'Store' object has no attribute 'create_trip'`
- [ ] **Step 3: 구현**
  - `SCHEMA`의 `sessions`: `kind TEXT NOT NULL DEFAULT 'commute'` 열을 더하고 `UNIQUE(chat_id, date)`를 뺀다.
  - `Store.__init__`에서 `executescript(SCHEMA)` 뒤 `_migrate_sessions()`: `PRAGMA table_info(sessions)`에 `kind`가 없으면 한 트랜잭션으로 새 테이블을 만들어 행을 옮기고(id 유지, `kind='commute'`), 옛 테이블을 지우고 이름을 바꾼다. 그다음 항상 `CREATE UNIQUE INDEX IF NOT EXISTS sessions_commute_day ON sessions(chat_id, date) WHERE kind='commute'`.
  - `get_session`·`recent_sessions` 조건에 `kind='commute'`, `get_or_create_session`의 INSERT에 `kind='commute'`을 적는다.
  - `delete_user`의 kv 지우기 목록에 `"trip_ask"`를 더한다.
- [ ] **Step 4: 통과 확인** — `.venv/bin/python -m pytest -q` → all passed
- [ ] **Step 5: Commit** — `feat: 세션에 종류(출근·일회용)와 일회용 경로 사본 저장, 기존 세션 테이블 옮기기`

---

### Task 2: 일회용 경로 만들기 (`trip.py`)

**Files:**
- Create: `src/commute_mate/trip.py`
- Modify: `src/commute_mate/onboarding.py` (환승 후보 한 개 만드는 부분을 모듈 함수로 꺼낸다)
- Modify: `src/commute_mate/messages.py` (Global Constraints의 일회용 문구)
- Test: `tests/test_trip.py` (새 파일), `tests/test_onboarding.py`는 그대로 통과해야 한다

**Interfaces:**
- Produces:
  - `onboarding.xfer_option(line1: str, m1: LineMap, board_cd: str, next_cd: str, p1: list[Station], line2: str, m2: LineMap, t2: Station, dest_cd: str) -> dict | None` — `_transfer_options` 루프 안의 후보 dict 만들기(키 `line, t_cd, t_name, stations1, stations2, n1, n2, xfer_s, fast`)를 그대로 옮긴 것. 2구간 길이 없으면 None. `_transfer_options`는 이 함수를 부른다.
  - `trip.Plan` (frozen dataclass): `origin: str`, `dest: str`, `options: list[dict]`, `error: str | None = None`
  - 후보 dict: 직통 `{"line1", "stations1", "n1"}`, 환승 `{"line1", **xfer_option(...)}`
  - `trip.TripPlanner(directory: Directory)`
    - `async plan(origin: str, dest: str, via: str | None = None) -> Plan`
    - `async route(option: dict) -> dict | str` — 경로 dict, 실패면 문구
  - `TRIP_TRANSFER_S = 180`

- [ ] **Step 1: 테스트 공용 부품** — `tests/test_trip.py` 맨 위:

```python
from tests.test_engine import LINE, LINE_SL, FakeDirectory  # 그 밖의 것은 뒤 작업에서 필요할 때 더한다

LINE_SL2 = [Station(s.cd, "구로디지털단지" if s.cd == "4403" else s.name, s.fr, s.line) for s in LINE_SL]  # 환승역 후보가 둘
LINE7 = [Station(f"27{n}", name, str(n), "07호선") for n, name in ((50, "가산"), (51, "철산"), (52, "광명사거리"))]  # 이어지는 역 없음


class TripDirectory(FakeDirectory):
    """2호선 + 신림선(+ 7호선 조각). find는 모든 노선에서 찾는다(신림은 2호선·신림선 둘 다)."""

    def __init__(self, sl=LINE_SL):
        self.sl, self.inout_none, self.trains = sl, False, True

    async def find(self, name):
        q = name.strip().removesuffix("역")
        return [s for s in LINE + self.sl + LINE7 if s.name == q]

    async def stations(self, line):
        return {"신림선": self.sl, "07호선": LINE7}.get(line, LINE)

    async def inout(self, line, board_cd, next_cd):
        return None if self.inout_none else 1

    async def has_trains(self, line, path_cds, inout=0):
        return self.trains
```

- [ ] **Step 2: 실패하는 테스트 쓰기**

```python
async def test_plan_direct_same_line():
    p = await TripPlanner(TripDirectory()).plan("신도림역", "신림역")
    assert p.error is None and (p.origin, p.dest) == ("신도림", "신림") and len(p.options) == 1
    o = p.options[0]
    assert o["line1"] == "02호선" and "stations2" not in o
    assert [x["cd"] for x in o["stations1"]] == ["0234", "0233", "0232", "0231", "0230"]


async def test_plan_one_transfer_starts_without_asking():
    p = await TripPlanner(TripDirectory()).plan("신도림", "서원")
    assert [(o["t_name"], o["line"], o["n1"], o["n2"]) for o in p.options] == [("신림", "신림선", 4, 1)]


async def test_plan_several_transfers_sorted_by_stops():
    p = await TripPlanner(TripDirectory(LINE_SL2)).plan("신도림", "서원")
    assert [o["t_name"] for o in p.options] == ["신림", "구로디지털단지"]  # 4+1 < 2+4


async def test_plan_via_picks_that_transfer():
    p = await TripPlanner(TripDirectory(LINE_SL2)).plan("신도림", "서원", via="구로디지털단지역")
    assert [o["t_name"] for o in p.options] == ["구로디지털단지"]


async def test_plan_errors():
    pl = TripPlanner(TripDirectory())
    assert "찾지 못했어요" in (await pl.plan("없는역", "신림")).error
    assert (await pl.plan("신도림", "신도림역")).error == M.TRIP_SAME
    assert (await pl.plan("신도림", "철산")).error == M.trip_no_path("신도림", "철산")


async def test_route_from_transfer_option():
    pl = TripPlanner(TripDirectory())
    r = await pl.route((await pl.plan("신도림", "서원")).options[0])
    assert r["walk_s"] == r["run_s"] == 0 and r["inout_tag"] == 1 and r["updn_line"] == UPDN_FOR_INOUT[1]
    assert not {"depart_time", "weekdays", "baseline", "distance_m"} & r.keys()
    assert r["stations"][-1]["name"] == "신림" and r["leg2"]["stations"][-1]["name"] == "서원"
    assert (r["leg2"]["transfer_s"], r["leg2"]["xfer_src"]) == (transfer_seconds("02호선", "신림", "신림선"), "data")


async def test_route_default_transfer_and_failures():
    d = TripDirectory(LINE_SL2)
    pl = TripPlanner(d)
    opt = (await pl.plan("신도림", "서원", via="구로디지털단지")).options[0]
    assert transfer_seconds("02호선", "구로디지털단지", "신림선") is None
    r = await pl.route(opt)
    assert (r["leg2"]["transfer_s"], r["leg2"]["xfer_src"]) == (180, "default")
    d.inout_none = True
    assert await pl.route(opt) == M.TRIP_RETRY
    d.inout_none, d.trains = False, False
    assert await pl.route(opt) == M.TRIP_NO_TRAINS
```

- [ ] **Step 3: 실패 확인** — `.venv/bin/python -m pytest tests/test_trip.py -q` → `ModuleNotFoundError: commute_mate.trip`
- [ ] **Step 4: `onboarding.xfer_option` 꺼내기** — `_transfer_options` 안의 p2·ahead·후보 dict 만들기를 옮기고, 루프는 `p1` 계산(뒤쪽 역이면 `behind`)만 남긴 채 이 함수를 부른다. `tests/test_onboarding.py`가 그대로 통과해야 한다.
- [ ] **Step 5: `TripPlanner` 구현**
  - `plan`: 두 이름의 `bare_name`이 같으면 `TRIP_SAME`. 각 이름을 `dir.find`, 못 찾으면 `unsupported_lines`가 있으면 onboarding의 `_unsupported(name, labels)`, 없으면 `f"'{name}' 역을 찾지 못했어요. 역 이름을 다시 보내 주세요."`. 노선별 `LineMap`은 한 번만 만든다.
  - 직통: 출발역 s1 × 도착역 s2 중 `s1.line == s2.line`인 쌍마다 `nxt = m.direction_to(s1.cd, s2.cd)`, `p = m.path(s1.cd, nxt.cd, s2.cd)`. `p`가 없거나 `_too_far(p, m)`이면 버린다.
  - 환승: `s1.line != s2.line`인 쌍마다 1구간 지도의 역 t1 중 이름(`bare_name`)이 2구간 지도에 있는 역 t2(t1≠s1, t2≠s2). `next1 = m1.direction_to(s1.cd, t1.cd)`, `p1 = m1.path(...)`(없거나 `_too_far`면 버림), `xfer_option(s1.line, m1, s1.cd, next1.cd, p1, s2.line, m2, t2, s2.cd)`.
  - 고르기 순서: `via`가 있고 그 이름(`bare_name`)의 환승 후보가 있으면 그것 하나 *(설계는 직통 우선이지만, 환승역을 직접 말했으면 그 말을 따른다: 계획의 판단)* → 직통이 있으면 정거장 수가 가장 적은 것 하나 → 환승 후보를 `(n1+n2, n2)`로 정렬해 4개 → 없으면 `trip_no_path(출발 이름, 도착 이름)`.
  - `Plan.origin·dest`는 찾은 역 이름(`found[0].name`).
  - `route`: 1구간 `dir.inout(line1, st1[0], st1[1])`, 환승이면 2구간도. 하나라도 None이면 `TRIP_RETRY`. 구간마다 `has_trains`: None이면 `TRIP_RETRY`, False면 `TRIP_NO_TRAINS`. 경로 dict는 Global Constraints대로(`updn_line = UPDN_FOR_INOUT[tag]`).
  - `SeoulUnavailable`은 잡지 않는다(엔진이 `TRIP_LOOKUP_FAILED`로 바꾼다).
- [ ] **Step 6: 통과 확인** — `.venv/bin/python -m pytest -q` → all passed
- [ ] **Step 7: Commit** — `feat: 일회용 경로 만들기(출발·도착역으로 직통 또는 한 번 환승, 등록 흐름의 환승 후보 계산 함께 쓰기)`

---

### Task 3: 일회용 세션 안내 (목록·자동 2번째·환승·버튼·조회 한도)

**Files:**
- Modify: `src/commute_mate/engine.py` (`EngineConfig`, `_ctx`, `_maybe_poll`, `_tick_departing`, `_depart_view`, `_transfer_view`, `_leg2_eta`, `_board`, `_tick_riding`, `_pick`, `_tap_board`, `_change`, `_action`, 버튼을 만드는 모든 곳)
- Modify: `src/commute_mate/messages.py` (`depart_list`·`depart_picked`에 `head`, 버튼 함수 4개에 `trip`)
- Test: `tests/test_trip.py`

**Interfaces:**
- Consumes: `Session.kind/route`, `Store.create_trip` (Task 1)
- Produces:
  - `EngineConfig.trip_budget: int = 600`
  - `Engine._ctx(chat: int, sd: date, leg: int = 0, s: Session | None = None) -> Ctx | None` — `s`가 일회용이면 `s.route`를 쓰고 캐시 키는 `(chat, f"{sd}#{s.id}", leg)`, `_fill_transfer`는 건너뛴다. 그 밖은 지금 그대로.
  - `Engine._trip_names(route: dict) -> tuple[str, str, tuple[str, str] | None]` — (출발역, 최종역, (환승역, 갈아탈 호선 안내 이름) 또는 None)
  - `Engine._change(chat, action, train=None, time=None, value=None, sess: Session | None = None)` — `sess`가 있으면 그 세션을 고친다(버튼이 들고 온 세션). 없으면 지금처럼.
  - `M.depart_list(left, station, rows, fast, head: str | None = None)`, `M.depart_picked(left, station, picked, nexts, fast, head: str | None = None)` — head가 있으면 첫 줄
  - `M.depart_buttons(sid, version, rows, trip=False)`, `M.picked_buttons(sid, version, trip=False)`, `M.countdown_buttons(sid, version, trip=False)`, `M.boarded_buttons(sid, version, trip=False)` — trip이면 [오늘 그만] 대신 [그만]

- [ ] **Step 1: 테스트 부품** — `tests/test_trip.py`에 더한다:

```python
def trip_route(base):
    """등록 경로에서 출근 전용 값을 빼고 걷기·뛰기 0초로 만든 일회용 경로."""
    return {**{k: v for k, v in base.items() if k not in ("distance_m", "depart_time", "weekdays", "baseline")}, "walk_s": 0, "run_s": 0}


TRIP, TRIP_X = trip_route(ROUTE), trip_route(ROUTE_X)
SAT = "2026-12-12"


def make_env(when=None, directory=None, **cfg):
    clock = FakeClock(when or kst(2026, 12, 12, 7, 50))  # 기본은 토요일: 출근 알림이 끼지 않는다
    store = Store(":memory:")
    store.save_route(USER, ROUTE)
    msgr, pos = FakeMessenger(), FakePositions()
    pos.fail = True
    eng = Engine(store, msgr, clock, FakeTimetables(), pos, directory or TripDirectory(),
                 EngineConfig(allowed={USER, DEV}, dev_chat_id=DEV, **cfg))
    return eng, store, msgr, clock, pos


async def begin(eng, store, route=TRIP):
    sd, now = eng._now()
    t = store.create_trip(USER, str(sd), route, now)
    await eng.tick()
    return t
```

- [ ] **Step 2: 실패하는 테스트 쓰기**

```python
async def test_trip_list_has_no_labels_and_auto_is_second():
    eng, store, msgr, *_ = make_env()
    await begin(eng, store)
    sent = [x for x in msgr.sent if x.text.startswith("🧭")][0]
    assert sent.text.split("\n") == [
        "🧭 신도림 → 신림", "🚪 07:50 출발 · 신도림", "", "▫️ 08:00", "▫️ 08:04  자동", "▫️ 08:08", "", "안 고르면 08:04 열차로 안내해요",
    ]
    assert [[t for t, _ in row] for row in sent.buttons] == [["08:00", "08:04", "08:08"], ["탔어요", "그만"]]
    assert store.get_session(USER, SAT) is None  # 출근 세션은 생기지 않는다


async def test_trip_single_train_is_auto():
    eng, store, msgr, *_ = make_env(kst(2026, 12, 12, 8, 54))
    await begin(eng, store)
    assert "▫️ 08:56  자동" in msgr.sent[-1].text


async def test_trip_picked_view_keeps_head_and_stop_label():
    eng, store, msgr, *_ = make_env()
    await begin(eng, store)
    listing = [x for x in msgr.sent if x.text.startswith("🧭")][0]
    await eng.on_callback(USER, listing.buttons[0][2][1])  # 08:08 시각 버튼
    assert listing.edits[-1].split("\n")[:4] == ["🧭 신도림 → 신림", "🚪 07:50 출발 · 신도림", "", "✅ 08:08 열차로 안내할게요"]
    assert [t for t, _ in listing.buttons[-1]] == ["그만"]


async def test_trip_full_ride_with_transfer():
    eng, store, msgr, clock, _ = make_env()
    t = await begin(eng, store, TRIP_X)
    assert msgr.sent[0].text.startswith("🧭 신도림 → 서울대벤처타운 (신림에서 신림선 환승)\n")
    await run_until(eng, clock, kst(2026, 12, 12, 8, 30))
    s = store.get_session_by_id(t.id)
    assert s.state is State.DONE
    xfer = [x for x in msgr.sent if x.text.startswith("🔁")][0]
    assert all(line.startswith("▫️") for line in xfer.text.split("\n")[2:5])  # 환승 목록도 라벨 없음
    assert msgr.texts(USER)[-1] == M.END
    assert store.get_route(USER) == ROUTE  # 등록 경로는 그대로


async def test_trip_uses_its_own_route():
    eng, store, msgr, clock, _ = make_env()
    short = trip_route({**ROUTE, "alight_cd": "0231", "stations": ROUTE["stations"][:4]})  # 신도림 → 신대방
    await begin(eng, store, short)
    await run_until(eng, clock, kst(2026, 12, 12, 8, 6))
    boarded = [t for t in msgr.texts(USER) if "탄 걸로 볼게요" in t][0]
    assert "신대방" in boarded and "신림" not in boarded


async def test_trip_survives_restart():
    eng, store, msgr, clock, pos = make_env()
    t = await begin(eng, store)
    eng2 = Engine(store, msgr, clock, FakeTimetables(), pos, TripDirectory(), EngineConfig(allowed={USER, DEV}, dev_chat_id=DEV))
    await run_until(eng2, clock, kst(2026, 12, 12, 8, 6))
    s = store.get_session_by_id(t.id)
    assert s.state is State.RIDING and s.train_key.startswith("2101@")  # 08:04 자동 열차


async def test_trip_no_train_offers_stop():
    eng, store, msgr, *_ = make_env(kst(2026, 12, 12, 9, 30))  # 시험 시간표의 마지막 열차는 08:56
    await begin(eng, store)
    assert msgr.sent[-1].text == M.NO_TRAIN and [t for t, _ in msgr.sent[-1].buttons[-1]] == ["그만"]


async def test_trip_stop_button():
    eng, store, msgr, *_ = make_env()
    t = await begin(eng, store)
    await eng.on_callback(USER, cb_for(msgr, "cancel"))
    assert store.get_session_by_id(t.id).state is State.CANCELLED and M.TRIP_STOPPED in msgr.texts(USER)


async def test_old_commute_stop_button_leaves_trip_alone():
    eng, store, msgr, *_ = make_env(kst(2026, 12, 9, 7, 50))  # 수요일
    c = store.get_or_create_session(USER, "2026-12-09")
    store.save_session(dc_replace(c, state=State.DONE))
    t = await begin(eng, store)
    assert await eng.on_callback(USER, M.cb(c.id, c.version, "cancel")) == M.ALREADY_DONE
    assert store.get_session_by_id(t.id).state is State.DEPARTING


async def test_trip_realtime_stops_at_600_commute_goes_on():
    eng, store, msgr, clock, pos = make_env()
    pos.fail = False
    for _ in range(600):
        store.record_api(SAT, "position", True)
    await begin(eng, store)
    assert pos.calls == 0
    c = dc_replace(store.get_or_create_session(USER, SAT), state=State.DEPARTING, left_home_at=eng._now()[1])
    store.save_session(c)
    await eng.tick()
    assert pos.calls == 1  # 출근은 900까지 쓴다
```

(필요한 이름은 `tests.test_engine`에서 가져온다: `ROUTE, ROUTE_X, USER, DEV, FakeTimetables, FakePositions, kst, run_until, cb_for`. `dc_replace`는 `dataclasses.replace`.)

- [ ] **Step 3: 실패 확인** — `.venv/bin/python -m pytest tests/test_trip.py -q` → 아직 등록 경로로 계산하고 머리 줄이 없어 `IndexError`(🧭로 시작하는 메시지 없음) 등으로 FAIL
- [ ] **Step 4: 구현**
  - `_ctx`에 `s`를 더하고(Interfaces), 세션을 들고 부르는 곳은 모두 `s=` 를 넘긴다: `_tick_session`, `_pick`, `_tap_board`, `_action`, `_change`, `_tick_riding`의 2구간(`s=s2`). `_leg2_eta(chat, sd, …)`는 `_leg2_eta(s: Session, sd, arrive_at, now)`로 바꿔 `_board`에서 `s2`를 넘긴다. `minute_check`의 미리 받기는 그대로.
  - `_maybe_poll`: 한도 = `cfg.trip_budget if s.kind == "trip" else cfg.budget`. 일회용 한도 도달 개발자 알림 키는 `"trip_budget"`(하루 한 번).
  - `_tick_departing` 2): 일회용이면 `ups = self._upcoming(ctx, now)`에서 `ups[1]`(없으면 `ups[0]`), 출근은 지금 그대로(`auto_train`).
  - `_depart_view`: 일회용이면 `labels=False`, `head = M.trip_head(*self._trip_names(ctx.route))`를 `depart_list`·`depart_picked`에 넘긴다.
  - `_transfer_view`: `labels = now < ready and s.kind != "trip"`.
  - 버튼: 엔진에서 `depart_buttons·picked_buttons·countdown_buttons·boarded_buttons`를 부르는 모든 곳(`grep -n "_buttons(" src/commute_mate/engine.py`)에 그 자리 세션의 `trip=(…kind == "trip")`.
  - `_change`: `sess` 인자(Interfaces). `stop`의 확인 문구는 일회용이면 `M.TRIP_STOPPED`.
  - `_action`: `_change(s.chat_id, fix[0], fix[1], sess=s)`.
- [ ] **Step 5: 통과 확인** — `.venv/bin/python -m pytest -q` → all passed (출근 테스트는 하나도 고치지 않는다)
- [ ] **Step 6: Commit** — `feat: 일회용 세션 안내(세션 경로 사본으로 계산, 라벨 없는 3대·자동 2번째, [그만], 조회 600건 한도)`

---

### Task 4: 일회용 시작 (봇 문장·환승역 버튼·겹칠 때)

**Files:**
- Modify: `src/commute_mate/engine.py` (`TRIP_RE`, `TRIP_ASK_S`, `self.trips`, `start_trip`, `on_text`, `on_callback`, `claims_text`, `claims_callback`)
- Modify: `src/commute_mate/messages.py` (`HELP`에 한 문장)
- Modify: `src/commute_mate/member_chat.py` (`SYSTEM` 규칙에 한 줄)
- Test: `tests/test_trip.py`

**Interfaces:**
- Consumes: `TripPlanner` (Task 2), `Store.create_trip/live_trip` (Task 1), `_tick_session` (Task 3)
- Produces:
  - `Engine.trips: TripPlanner` (`__init__`에서 `TripPlanner(directory)`)
  - `Engine.start_trip(chat: int, origin: str, dest: str, via: str | None = None) -> ChangeResult` — chat 잠금 안에서 돈다. 목록·환승역 버튼은 엔진이 보내고, 실패 문구는 **보내지 않고** 돌려준다. 성공 `ChangeResult(True, M.trip_started(o, d))`, 버튼으로 물었으면 `ChangeResult(True, M.TRIP_ASKED)`.
  - kv `trip_ask:{chat}` = `{"at": ISO, "origin", "dest", "options"}`; 버튼 값 `tp:{i}`, `tp:x`

- [ ] **Step 1: 실패하는 테스트 쓰기**

```python
async def test_text_starts_trip_and_leaves_registration():
    eng, store, msgr, *_ = make_env()
    await eng.on_text(USER, "신도림역에서 신림역까지 안내")
    t = store.live_trip(USER, SAT)
    assert t.route["stations"][-1]["name"] == "신림" and msgr.sent[-1].text.startswith("🧭 신도림 → 신림\n")
    assert store.get_route(USER) == ROUTE and store.get_session(USER, SAT) is None
    assert [e["type"] for e in store.events_for(t.id)] == ["trip_start"]


def test_claims_trip_text():
    eng, *_ = make_env()
    assert eng.claims_text(USER, "월곡역에서 교대역까지 안내") and eng.claims_text(USER, "월곡에서 교대 안내")
    assert not eng.claims_text(USER, "월곡에서 교대 가는 길") and not eng.claims_text(STRANGER, "월곡에서 교대 안내")
    assert Engine.claims_callback("tp:0") and Engine.claims_callback("tp:x")


async def test_transfer_choice_buttons_then_pick():
    eng, store, msgr, *_ = make_env(directory=TripDirectory(LINE_SL2))
    await eng.on_text(USER, "신도림에서 서원 안내")
    ask = msgr.sent[-1]
    assert ask.text == "🧭 신도림 → 서원\n어디서 갈아탈까요?"
    assert [[t for t, _ in row] for row in ask.buttons] == [["신림 · 신림선"], ["구로디지털단지 · 신림선"], ["그만"]]
    assert store.live_trip(USER, SAT) is None
    assert await eng.on_callback(USER, "tp:0") is None
    t = store.live_trip(USER, SAT)
    assert t.route["leg2"]["stations"][0]["name"] == "신림"
    assert msgr.sent[-1].text.startswith("🧭 신도림 → 서원 (신림에서 신림선 환승)")
    assert store.kv_get(f"trip_ask:{USER}") is None


async def test_transfer_choice_expires_and_cancels():
    eng, store, msgr, clock, _ = make_env(directory=TripDirectory(LINE_SL2))
    await eng.on_text(USER, "신도림에서 서원 안내")
    clock.advance(601)
    assert await eng.on_callback(USER, "tp:0") == M.TRIP_ASK_EXPIRED and store.live_trip(USER, SAT) is None
    await eng.on_text(USER, "신도림에서 서원 안내")
    await eng.on_callback(USER, "tp:x")
    assert msgr.texts(USER)[-1] == M.TRIP_ASK_CANCELLED and store.kv_get(f"trip_ask:{USER}") is None


async def test_refused_while_something_is_live():
    eng, store, msgr, *_ = make_env(kst(2026, 12, 9, 7, 50))
    await eng.on_text(USER, "나가요")  # 출근 DEPARTING
    await eng.on_text(USER, "신도림에서 신림 안내")
    assert msgr.texts(USER)[-1] == M.TRIP_BUSY and store.live_trip(USER, "2026-12-09") is None
    eng, store, msgr, *_ = make_env()
    await eng.on_text(USER, "신도림에서 신림 안내")
    await eng.on_text(USER, "신도림에서 구로디지털단지 안내")
    assert msgr.texts(USER)[-1] == M.TRIP_BUSY
    assert [s.kind for s in store.sessions_on(SAT)] == ["trip"]


async def test_pinged_commute_becomes_skipped():
    eng, store, msgr, clock, _ = make_env(kst(2026, 12, 9, 7, 50))
    await run_until(eng, clock, kst(2026, 12, 9, 7, 56))  # 07:55 출근 알림
    await eng.on_text(USER, "신도림에서 신림 안내")
    assert store.get_session(USER, "2026-12-09").state is State.SKIPPED
    await run_until(eng, clock, kst(2026, 12, 9, 8, 16))
    assert not any("나가셨어요" in t for t in msgr.texts(USER))  # 다시 묻지 않는다


async def test_member_and_no_route():
    eng, store, msgr, *_ = make_env()
    store.add_member(777)
    store.save_route(777, ROUTE)
    await eng.on_text(777, "신도림에서 신림 안내")
    assert store.live_trip(777, SAT) is not None
    await eng.on_text(DEV, "신도림에서 신림 안내")  # 허용 목록이지만 경로 없음
    assert msgr.texts(DEV)[-1] == M.NO_ROUTE


async def test_unknown_station_is_answered():
    eng, store, msgr, *_ = make_env()
    await eng.on_text(USER, "없는역에서 신림 안내")
    assert "찾지 못했어요" in msgr.texts(USER)[-1] and store.live_trip(USER, SAT) is None
```

- [ ] **Step 2: 실패 확인** — `.venv/bin/python -m pytest tests/test_trip.py -q` → 문장이 도움말로 빠져 `live_trip`이 None이라 `AttributeError: 'NoneType' object has no attribute 'route'` 등으로 FAIL
- [ ] **Step 3: 구현**
  - `start_trip` 순서: 쓸 수 없는 사람·경로 없음 → `NO_ROUTE` / 출근 세션이 `LIVE`거나 `live_trip`이 있으면 `TRIP_BUSY` / `trips.plan`(`SeoulUnavailable` → `TRIP_LOOKUP_FAILED`) / `plan.error` / 후보가 둘 이상이면 kv에 저장하고 `M.trip_ask` 전송 / 하나면 `_trip_go(chat, option)`.
  - `_trip_go(chat, option) -> ChangeResult`: `trips.route`(문구면 실패, `SeoulUnavailable`은 `TRIP_LOOKUP_FAILED`) → 다시 바쁜지 확인 → 출근 세션이 `PINGED`면 `Ev.SKIP` 적용·저장·`log_event(c.id, "change", {"action": "skip", "by": "trip"})` → `store.create_trip(chat, str(sd), route, now)` → `log_event(t.id, "trip_start", {"from", "to", "via"})` → `_tick_session(t, sd, now)`.
  - `on_text`: 등록 중 분기 뒤, `GO_WORDS`·`BOARD_WORDS` 등 정확한 낱말 분기 사이에 `TRIP_RE` 분기. 결과가 실패면 `_say(chat, r.text)`. 가입자 대화(`member_chat`)·도움말 분기보다 앞이어야 한다.
  - `on_callback`: `tp:`로 시작하면 `_trip_pick(chat, data[3:])`. kv가 없거나 `TRIP_ASK_S` 지났으면 kv를 지우고 `TRIP_ASK_EXPIRED` / `x`면 kv 지우고 `_say(TRIP_ASK_CANCELLED)` / 숫자가 범위 밖이면 `STALE` / 아니면 kv 지우고 잠금 안에서 `_trip_go`, 실패면 `_say`.
  - `claims_text`: 허용 목록 사람에게 `TRIP_RE.match(t)`면 True(등록 단계 확인 앞). `claims_callback`: `d.startswith("tp:")`.
  - `M.HELP` 끝에 `" 다른 구간은 '월곡에서 교대 안내'처럼 보내면 한 번 안내해요."`, `member_chat.SYSTEM`의 "그 밖의 방법" 목록에 "다른 구간을 한 번 안내받으려면 '월곡에서 교대 안내'처럼 보내기"를 더한다.
- [ ] **Step 4: 통과 확인** — `.venv/bin/python -m pytest -q` → all passed (`M.HELP`를 상수로 비교하는 테스트는 그대로 통과)
- [ ] **Step 5: Commit** — `feat: 일회용 안내 시작('…에서 … 안내' 문장, 환승역 버튼 10분, 안내 중이면 거절, 알림만 받은 출근은 쉼으로)`

---

### Task 5: "지금 세션" 고르기와 출근 알림 미루기

**Files:**
- Modify: `src/commute_mate/engine.py` (`_current`, `minute_check`, `on_text`의 `/start`·`BOARD_WORDS`, `_go`, `_change`, `train_choices`, `_status_context`, `_leave_check`, `_leave`, `on_callback`, `_status`)
- Modify: `src/commute_mate/messages.py` (`trip_state`)
- Test: `tests/test_trip.py`

**Interfaces:**
- Produces: `Engine._current(chat: int, sd: date) -> Session | None` — `live_trip`이 있으면 그것, 없으면 그날 출근 세션.

- [ ] **Step 1: 실패하는 테스트 쓰기**

```python
async def test_ping_waits_while_trip_is_live():
    eng, store, msgr, clock, _ = make_env(kst(2026, 12, 9, 7, 50))
    await eng.on_text(USER, "신도림에서 신림 안내")
    await run_until(eng, clock, kst(2026, 12, 9, 7, 58))
    assert not any("곧 출근 시간" in t for t in msgr.texts(USER))
    await eng.on_callback(USER, cb_for(msgr, "cancel"))
    await run_until(eng, clock, kst(2026, 12, 9, 7, 59, 30))
    assert sum("곧 출근 시간" in t for t in msgr.texts(USER)) == 1


async def test_words_and_change_go_to_live_trip():
    eng, store, msgr, clock, _ = make_env()
    await eng.on_text(USER, "신도림에서 신림 안내")
    r = await eng.change(USER, "target", train="08:08")
    t = store.live_trip(USER, SAT)
    assert r.ok and t.target_key.startswith("2102@") and t.target_judgment == "user"
    clock.advance(13 * 60)  # 08:03
    await eng.on_text(USER, "탔어요")
    assert store.get_session_by_id(t.id).state is State.RIDING and store.get_session(USER, SAT) is None
    await eng.on_text(USER, "나가요")
    assert msgr.texts(USER)[-1] == M.TRIP_BUSY and store.get_session(USER, SAT) is None


async def test_old_ping_go_refused_while_trip_live():
    eng, store, msgr, clock, _ = make_env(kst(2026, 12, 9, 7, 50))
    await run_until(eng, clock, kst(2026, 12, 9, 7, 56))
    go = cb_for(msgr, "go")
    await eng.on_text(USER, "신도림에서 신림 안내")  # 출근은 SKIPPED
    assert await eng.on_callback(USER, go) == M.TRIP_BUSY
    assert store.get_session(USER, "2026-12-09").state is State.SKIPPED


async def test_setting_change_during_trip_keeps_trip():
    eng, store, msgr, clock, _ = make_env()
    await eng.on_text(USER, "신도림에서 신림 안내")
    before = store.live_trip(USER, SAT)
    assert (await eng.change(USER, "walk_time", value="12")).ok
    after = store.live_trip(USER, SAT)
    assert after.target_key == before.target_key and after.route["walk_s"] == 0 and store.get_route(USER)["walk_s"] == 720
    await run_until(eng, clock, kst(2026, 12, 12, 8, 6))
    assert store.get_session_by_id(before.id).state is State.RIDING


async def test_status_context_tells_gpt_about_trip():
    eng, store, *_ = make_env()
    await eng.on_text(USER, "신도림에서 신림 안내")
    text = await eng.status_context(USER)
    assert "일회용 경로 안내 중 · 신도림 → 신림" in text and "탈 열차: 08:04" in text
```

- [ ] **Step 2: 실패 확인** — `.venv/bin/python -m pytest tests/test_trip.py -q` → 출근 알림이 일회용 중에 가서 FAIL 등
- [ ] **Step 3: 구현**
  - `minute_check`: 출근일 확인 바로 뒤 `live_trip`이 있으면 그 사람은 건너뛴다(알림 창 안에 일회용이 끝나면 다음 분에 보낸다).
  - `on_text`: `BOARD_WORDS`는 `live_trip`이 있으면 그것, 없으면 지금처럼 출근 세션. `/start`의 "타고 계신 동안" 확인과 `_leave_check`·`_leave`는 `_current`로.
  - `_go`: `live_trip`이 있으면 `TRIP_BUSY`를 보내고 끝.
  - `_change`: `s = sess or self._current(chat, sd)`. 단 `go`는 일회용이 진행 중이면 `ChangeResult(False, M.TRIP_BUSY)`, 아니면 출근 세션으로. `depart_time·usual_depart·skip`과 설정 변경은 출근 세션(`store.get_session`)만.
  - `train_choices`, `_status_context`: `_current`. 일회용이면 상태 줄을 `M.trip_state(o, d, STATE_KO[...])`로, `_ctx`에 `s=`.
  - `on_callback`: 버튼의 세션이 출근이고 `action in ("go", "board")`인데 `live_trip`이 있으면 `TRIP_BUSY`를 돌려준다.
  - `_status`(개발자 상태): 일회용 세션 줄에 `일회용` 표시.
- [ ] **Step 4: 통과 확인** — `.venv/bin/python -m pytest -q` → all passed
- [ ] **Step 5: Commit** — `feat: 일회용 진행 중이면 문장·정정·상태 메모가 그 안내를 보고, 출근 알림은 끝날 때까지 미루기`

---

### Task 6: Hermes 도구 `commute_trip`, GPT 규칙, 오늘 조회

**Files:**
- Modify: `src/commute_mate/tools.py` (`SCHEMAS["commute_trip"]`, `CommuteTools`, `today_info`)
- Modify: `src/commute_mate/hermes.py` (`trip_for_tool`, `register_tools`, 모듈 docstring의 도구 수)
- Modify: `hermes-plugin/plugin.yaml` (`provides_tools`에 `commute_trip`)
- Modify: `src/commute_mate/messages.py` (`CONTEXT_RULES`에 한 줄)
- Test: `tests/test_tools.py`, `tests/test_hermes.py`

**Interfaces:**
- Consumes: `Engine.start_trip` (Task 4)
- Produces:
  - `SCHEMAS["commute_trip"]`: `parameters.properties` = `from`(출발역), `to`(도착역), `via`(환승역, 사용자가 말했을 때만), `required = ["from", "to"]`. 설명에 "등록된 출근 경로·알림은 그대로, 결과는 봇이 따로 보내니 답은 한 줄로, 봇 코드·서버 파일을 만들거나 고치지 않는다"를 담는다.
  - `CommuteTools(db_path, chat_of, clock=None, change=None, trip: Callable[[int, dict], dict] | None = None)`, `commute_trip(args) -> str`
  - `CommutePlugin.trip_for_tool(chat: int, args: dict) -> dict` — `{"ok", "result"}`, 시간 초과면 `change_for_tool`과 같은 `pending` 답
  - `today_info` 결과에 진행 중인 일회용이 있으면 `"trip": {**_session_info(...), "from": 출발역, "to": 최종역}`
  - `CONTEXT_RULES`의 4번째 규칙: `"출근 경로가 아닌 구간을 안내해 달라는 뜻이면(예: '월곡에서 교대 가는 거 알려줘') commute_trip(from, to, via)을 부른다. 일회용 안내는 이 도구로만 하고, 봇 코드·서버 파일을 만들거나 고치지 않는다."`

- [ ] **Step 1: 실패하는 테스트 쓰기**

`tests/test_tools.py`:

```python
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
```

고칠 기존 테스트: `test_register_tools_with_owner`의 기대값을 `[n for n in SCHEMAS if n not in ("commute_change", "commute_trip")]`로, `test_register_tools_with_plugin_adds_change`의 이름 목록 끝에 `"commute_trip"`을 더하고 `ctx.tools["commute_trip"]["schema"]["parameters"]["required"] == ["from", "to"]`를 확인한다.

`tests/test_hermes.py`: `ContextEngine`에 `start_trip(chat, origin, dest, via=None)`(받은 인자를 `self.trip_calls`에 기록하고 `ChangeResult(True, "🧭")`)을 더하고

```python
def test_trip_for_tool_calls_engine(loop_thread):
    eng = ContextEngine()
    plugin = _plugin_on(loop_thread, eng)
    assert plugin.trip_for_tool(USER, {"from": "월곡", "to": "교대", "via": "약수"}) == {"ok": True, "result": "🧭"}
    assert eng.trip_calls == [(USER, "월곡", "교대", "약수")]
```

- [ ] **Step 2: 실패 확인** — `.venv/bin/python -m pytest tests/test_tools.py tests/test_hermes.py -q` → `TypeError: unexpected keyword argument 'trip'` 등
- [ ] **Step 3: 구현** — Interfaces대로. `commute_trip`은 `from·to·via` 중 빈 값이 아닌 것만 넘기고, `from`·`to`가 없으면 `{"ok": False, "error": "from(출발역)과 to(도착역)가 필요해요"}`, 부른 사람이 없으면 `NOT_YOURS`, 엔진 예외는 `commute_change`와 같은 꼴의 오류. `handlers()`는 `trip`이 있을 때만 `commute_trip`을 넣는다. `register_tools`는 `trip=plugin.trip_for_tool if plugin else None`. hermes 모듈 docstring의 "LLM 도구 4개"를 "5개(… 일회용 안내 1개 commute_trip)"로.
- [ ] **Step 4: 통과 확인** — `.venv/bin/python -m pytest -q` → all passed
- [ ] **Step 5: Commit** — `feat: Hermes 도구 commute_trip과 GPT 규칙(구간 안내는 도구로만, 봇 코드·서버 파일 수정 금지)`

---

## 끝난 뒤

- 전체 테스트(`.venv/bin/python -m pytest -q`)를 다시 돌리고 브랜치 전체를 한 번 리뷰한다.
- 배포는 따로 묻는다. 배포할 때: 서버 `data/commute.db` 백업 → 재시작(평일 07:30~09:30 피함) → 로그에서 세션 테이블 옮기기와 `commute_trip` 도구 등록을 확인한다.
