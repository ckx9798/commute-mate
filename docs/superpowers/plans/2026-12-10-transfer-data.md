# 환승 시간 자동 + 빠른 환승 안내 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 환승 경로 등록 때 환승 시간을 묻지 않고 공개 데이터로 채우고, 탑승·환승역 하차 알림에 빠른 환승 위치(칸-문)를 붙인다.

**Architecture:** 공공데이터포털 CSV 두 개를 UTF-8로 바꿔 `src/commute_mate/data/`에 넣고, 새 모듈 `transfer_info.py`가 메모리에서 찾는다(네트워크 없음). 온보딩은 환승역을 고를 때 이 모듈로 `leg2.transfer_s`·`leg2.fast_xfer`·`leg2.xfer_src`를 채운다. 엔진은 `xfer_src`가 없는 옛 경로를 처음 읽을 때 한 번 채워 저장하고, 메시지 함수에 `fast`를 넘긴다.

**Tech Stack:** Python 3.12+, 표준 `csv`·`functools.cache`, pytest(asyncio_mode=auto)

**Spec:** `docs/superpowers/specs/2026-12-10-transfer-data-design.md`

## Global Constraints

- 환승 시간 = 데이터의 `환승소요시간`(mm:ss) 초 + **60초** (`TRANSFER_BUFFER_S = 60`). 공덕 6→5호선 = 61 + 60 = **121초**.
- 데이터에 그 역·노선 쌍이 없으면 지금처럼 환승 시간을 묻는다(`transfer_time` 단계, `xfer_src = "user"`).
- 빠른 환승 표기는 `"{차량순서}-{차량출입문번호}"`(예: `"1-1"`). 하나로 정해지지 않으면 `None`이고 안내에서 뺀다.
- `leg2.xfer_src`: `"data"`(데이터로 채움) 또는 `"user"`(사용자가 입력, 또는 데이터에 없음). 키가 없으면 이 기능 이전에 저장된 경로다.
- 문구(정확히):
  - 탑승 메시지 환승 줄 끝: ` · 빠른 환승 {fast}`
  - 하차 1차 끝: `{호선}으로 갈아탈 역이에요 · 빠른 환승 {fast}.` (fast 없으면 지금 그대로 `{호선}으로 갈아탈 역이에요.`)
  - 하차 2차: `{호선}으로 갈아탈 준비하세요 · 빠른 환승 {fast} (약 N분)`
  - 등록 요약: `{환승역}에서 {호선} 갈아타기 (약 N분, 공개 데이터 기준 · 빠른 환승 1-1) → …` (fast 없으면 ` · 빠른 환승 …` 부분 없음, user 값이면 지금처럼 `(N분)`)
- 데이터 조회 실패(파일 없음·파싱 오류)로 등록이나 알림이 막히면 안 된다: 조회 함수는 예외 대신 `None`을 돌려준다.
- 운영 재시작은 평일 07:30~09:30에 하지 않는다. 커밋·푸시는 사용자 승인 뒤에 한다(이 계획의 태스크는 커밋하지 않는다).

## Review Focus

1. 괄호 붙은 데이터 역 이름(`대흥(서강대앞)`, `봉화산(서울의료원)`)과 API 이름(`대흥`, `봉화산`)이 같게 맞아야 한다 → Task 1 `test_names_with_parentheses_match`.
2. 방향 반대(6호선 봉화산 방면에서 공덕 → 5호선 마포)는 1-1이 아니라 8-4여야 한다 → Task 1 `test_fast_transfer_other_direction`.
3. 순환선(2호선)에서 바로 뒤 역을 "앞쪽"으로 잘못 보면 반대 방향 칸을 안내한다 → Task 1 `test_fast_transfer_loop_picks_nearest_ahead`(앞쪽은 반 바퀴까지만).
4. 데이터에 없는 환승(2호선 신림 → 신림선의 빠른 환승 등)은 시간만 채우고 빠른 환승은 빼야 한다 → Task 3 `test_old_route_is_filled_once_from_data`.
5. 옛 경로 채우기가 매 틱 다시 돌거나 사용자 값(`xfer_src="user"`)을 덮으면 안 된다 → Task 3 `test_user_transfer_value_is_kept`.

---

### Task 1: 데이터 파일과 조회 모듈

**Files:**
- Create: `src/commute_mate/data/transfer_time.csv` (서울교통공사_환승역거리 소요시간 정보, data.go.kr 15044419, UTF-8, 원본 열 그대로: `연번,호선,환승역명,환승노선,환승거리,환승소요시간`)
- Create: `src/commute_mate/data/fast_transfer.csv` (국토교통부_철도역 빠른 환승 정보, data.go.kr 15151816, UTF-8, 원본 열 그대로: `철도운영기관명,노선명,역명,종착역명,환승철도운영기관,환승선명,환승이후역명,환승기점역명,차량순서,차량출입문번호`)
- Create: `src/commute_mate/transfer_info.py`
- Test: `tests/test_transfer_info.py`

원본(cp949)은 `/private/tmp/claude-501/s/579834028481/scratchpad/dl/u_xfer.csv`, `u_fast.csv`에 UTF-8로 이미 바꿔 두었다. 그대로 복사한다.

**Interfaces:**
- Produces:
  - `TRANSFER_BUFFER_S: int = 60`
  - `transfer_seconds(line1: str, station: str, line2: str) -> int | None` — 데이터 초 + 60. 없으면 `None`.
  - `ahead_names(stations: list[Station], board_cd: str, next_cd: str, from_cd: str, loop: bool) -> list[str]` — `board→next` 방향으로 `from_cd` 다음 역부터의 역 이름. 비순환은 끝까지, 순환은 `len(stations)//2`개까지. `from_cd`가 없으면 `[]`.
  - `fast_transfer(line1: str, station: str, ahead: list[str], line2: str, line2_next: str) -> str | None`
- 이름 맞추기(모듈 내부): 역 이름은 앞뒤 공백, 끝의 `(…)`, 끝의 `역`을 뗀다. 노선 이름은 앞의 `0`을 떼고(`06호선`→`6호선`), 데이터 `호선` 열의 숫자는 `{n}호선`으로, `…선`으로 끝나지만 `호선`이 아니면 끝의 `선`을 뗀다(`경의중앙선`→`경의중앙`).
- 빠른 환승 고르기: 같은 (노선, 역, 환승선, 환승이후역) 행 가운데 `종착역명`이 `ahead`에 있는 행만 남기고, `ahead`에서 가장 앞(인덱스가 작은) 행을 고른다. 데이터의 `종착역명`은 종착역일 때도 있고 바로 다음 역일 때도 있어서 이 규칙이 둘 다 맞춘다. 남는 행이 없으면 `None`.

- [ ] **Step 1: Write the failing tests** (`tests/test_transfer_info.py`, 실제 CSV 사용)

```python
from commute_mate.domain.stations import Station
from commute_mate.transfer_info import ahead_names, fast_transfer, transfer_seconds

L6 = [Station(str(2611 + i), n, str(611 + i), "06호선") for i, n in enumerate(
    ["응암", "역촌", "불광", "독바위", "연신내", "구산", "새절", "증산", "디지털미디어시티", "월드컵경기장", "마포구청", "망원", "합정",
     "상수", "광흥창", "대흥", "공덕", "효창공원앞", "삼각지", "녹사평", "이태원", "한강진", "버티고개", "약수", "청구", "신당",
     "동묘앞", "창신", "보문", "안암", "고려대", "월곡", "상월곡", "돌곶이", "석계", "태릉입구", "화랑대", "봉화산", "신내"])]

def test_transfer_seconds_gongdeok_6_to_5():
    assert transfer_seconds("06호선", "공덕", "05호선") == 121

def test_transfer_seconds_unknown_pair_is_none():
    assert transfer_seconds("09호선", "여의도", "05호선") is None  # 9호선은 이 데이터에 없음

def test_ahead_names_toward_eungam():
    a = ahead_names(L6, "2642", "2641", "2627", loop=False)  # 월곡→고려대 방향, 공덕부터 앞쪽
    assert a[:2] == ["대흥", "광흥창"] and a[-1] == "응암" and "봉화산" not in a

def test_fast_transfer_toward_eungam():
    a = ahead_names(L6, "2642", "2641", "2627", loop=False)
    assert fast_transfer("06호선", "공덕", a, "05호선", "마포") == "1-1"

def test_fast_transfer_other_direction():
    a = ahead_names(L6, "2626", "2627", "2627", loop=False)  # 대흥→공덕(봉화산 방면)
    assert fast_transfer("06호선", "공덕", a, "05호선", "마포") == "8-4"

def test_names_with_parentheses_match():
    a = ahead_names(L6, "2642", "2641", "2627", loop=False)
    assert fast_transfer("6호선", "공덕역", a, "5호선", "마포") == "1-1"  # 데이터의 '봉화산(서울의료원)'·API의 '봉화산' 모두 맞춤

def test_fast_transfer_loop_picks_nearest_ahead():
    # 데이터: 2호선 시청, 종착역명 '충정로(경기대입구)' → 10-4, '을지로3가' → 1-1 (1호선 서울역 방면)
    ahead = ["충정로", "아현", "이대", "신촌"]  # 충정로 방향
    assert fast_transfer("02호선", "시청", ahead, "01호선", "서울역") == "10-4"

def test_fast_transfer_none_when_no_row():
    assert fast_transfer("02호선", "신림", ["봉천", "서울대입구"], "신림선", "당곡") is None
```

- [ ] **Step 2: Run to verify they fail**

Run: `~/.hermes/tools/uv-*/uv run pytest tests/test_transfer_info.py -q`
Expected: FAIL (`ModuleNotFoundError: commute_mate.transfer_info`)

- [ ] **Step 3: Copy the CSVs and implement `transfer_info.py`** (CSV는 `Path(__file__).parent / "data"`에서 `csv.DictReader`로 읽고 `functools.cache`로 한 번만 읽는다. 파일 오류는 잡아서 빈 데이터로 본다. 모듈 docstring에 두 데이터의 출처·기준일을 적는다)

- [ ] **Step 4: Run to verify they pass**

Run: `~/.hermes/tools/uv-*/uv run pytest tests/test_transfer_info.py -q`
Expected: 8 passed

---

### Task 2: 온보딩에서 묻지 않고 채우기

**Files:**
- Modify: `src/commute_mate/onboarding.py` (`_transfer_options` 212-253, `_on_transfer` 255-269, `_on_transfer_time` 271-277, `prompt`의 summary 118-130)
- Test: `tests/test_onboarding.py`

**Interfaces:**
- Consumes: Task 1의 `transfer_seconds`, `ahead_names`, `fast_transfer`
- Produces: 저장되는 `route["leg2"]`에 `transfer_s: int`, `xfer_src: "data" | "user"`, (찾았을 때만) `fast_xfer: str`

동작:
- `_transfer_options`가 후보마다 `o["xfer_s"] = transfer_seconds(d["line"], t1.name, dest.line)`와 `o["fast"] = fast_transfer(d["line"], t1.name, ahead_names(stations1, d["board_cd"], d["next_cd"], t1.cd, loop1), dest.line, p2[1].name)`를 넣는다(`p2[1]`은 2구간 다음 역).
- `_on_transfer`: `o["xfer_s"]`가 있으면 `leg2.transfer_s = o["xfer_s"]`, `leg2.xfer_src = "data"`, `o["fast"]`가 있으면 `leg2.fast_xfer`, 그리고 `step = "distance"`. 없으면 지금처럼 `transfer_s = 180`, `step = "transfer_time"`.
- `_on_transfer_time`: `leg2.xfer_src = "user"`를 넣는다.

테스트 픽스처 사실: `XFER`의 환승역은 2호선 대림 → 7호선이다. 데이터에 `대림,7호선,276,03:50`이 있어 `transfer_s = 230 + 60 = 290`이 되고, 픽스처 2호선 목록이 네 역뿐이라(순환, 반 바퀴 = 2역) 빠른 환승은 찾지 못한다.

- [ ] **Step 1: Update and add tests**

```python
async def test_transfer_route_is_saved_with_second_leg():  # 고침: xmin 단계 없음
    _, reply, route = await run(XFER + ["xfer:0", "dist:600", "times:ok", "8:10", "days:weekdays", "base:0", "save"])
    leg2 = route["leg2"]
    assert leg2["transfer_s"] == 290 and leg2["xfer_src"] == "data" and "fast_xfer" not in leg2
    # (나머지 기존 단언은 그대로)

async def test_transfer_time_is_not_asked_when_data_has_it():
    draft, reply, _ = await run(XFER + ["xfer:0"])
    assert draft["step"] == "distance"

async def test_transfer_shows_in_summary_and_checks_both_directions():  # 고침
    # 입력에서 "xmin:3" 제거, 기대 문구:
    assert "대림에서 7호선 갈아타기 (약 5분, 공개 데이터 기준) → 가산디지털단지 (남구로 방면, 2정거장)" in reply.text

async def test_transfer_minutes_typed(monkeypatch):  # 고침: 데이터에 없을 때만 묻는다
    monkeypatch.setattr("commute_mate.onboarding.transfer_seconds", lambda *a: None)
    draft, reply, _ = await run(XFER + ["xfer:0", "4분"])
    assert draft["step"] == "distance" and draft["leg2"]["transfer_s"] == 240 and draft["leg2"]["xfer_src"] == "user"
    draft, reply, _ = await run(XFER + ["xfer:0", "많이"])
    assert draft["step"] == "transfer_time"

async def test_summary_shows_fast_transfer(monkeypatch):
    monkeypatch.setattr("commute_mate.onboarding.fast_transfer", lambda *a: "1-1")
    d, reply, _ = await run(XFER + ["xfer:0", "dist:600", "times:ok", "8:10", "days:weekdays", "base:0"])
    assert "(약 5분, 공개 데이터 기준 · 빠른 환승 1-1)" in reply.text
```

`onboarding.py`는 `from commute_mate.transfer_info import ahead_names, fast_transfer, transfer_seconds`로 가져와야 monkeypatch가 먹는다. 나머지 `xmin:3`이 들어간 테스트(`grep -n xmin tests/test_onboarding.py`)도 같은 방식으로 `xmin` 입력을 뺀다.

- [ ] **Step 2: Run to verify they fail**

Run: `~/.hermes/tools/uv-*/uv run pytest tests/test_onboarding.py -q`
Expected: 위 테스트들 FAIL (아직 `transfer_time` 단계로 감)

- [ ] **Step 3: Implement the onboarding changes above** (요약 문구는 Global Constraints의 등록 요약 형식, 분은 기존 `_mmss`의 반올림을 쓴다)

- [ ] **Step 4: Run to verify they pass**

Run: `~/.hermes/tools/uv-*/uv run pytest tests/test_onboarding.py -q`
Expected: all passed

---

### Task 3: 엔진 — 옛 경로 채우기와 안내 문구

**Files:**
- Modify: `src/commute_mate/messages.py` (`boarded` 123-142, `alight1` 148-150, `alight2` 153-156)
- Modify: `src/commute_mate/engine.py` (`_ctx` 215 시작부, `_board` 530-540, `_tick_riding` 625-636)
- Test: `tests/test_messages.py`, `tests/test_engine.py`

**Interfaces:**
- Consumes: Task 1의 `transfer_seconds`, `ahead_names`, `fast_transfer`; Task 2가 저장하는 `leg2.xfer_src`·`leg2.fast_xfer`
- Produces:
  - `M.boarded(..., transfer=..., fast: str | None = None)`
  - `M.alight1(alight, remaining, eta, basis, delay, transfer=None, fast: str | None = None)`
  - `M.alight2(alight, remaining, eta, now, transfer=None, fast: str | None = None)`
  - `Engine._fill_transfer(self, chat: int, route: dict) -> dict` — `leg2`가 있고 `xfer_src`가 없으면 1구간 역 목록(`self.directory.stations(route["line"])`)으로 `transfer_seconds`·`fast_transfer`를 구해 채운다. 찾으면 `transfer_s`·`xfer_src="data"`·(있으면)`fast_xfer`, 못 찾으면 `xfer_src="user"`만 넣고 값은 그대로 둔다. `store.save_route`로 저장하고 고친 route를 돌려준다. 역 목록 조회가 실패하면(`SeoulUnavailable`) 아무것도 바꾸지 않고 원래 route를 돌려준다(다음에 다시 시도).
- `_ctx`는 `route = self.store.get_route(chat)` 바로 뒤에 `route = await self._fill_transfer(chat, route)`를 부른다(leg 0·1 모두).
- `_board`는 `fast=lr2.get("fast_xfer")`를, `_tick_riding`은 1구간 환승역 알림(`xfer_line`이 있을 때)에 `fast=ctx.route["leg2"].get("fast_xfer")`를 넘긴다.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_messages.py
def test_transfer_alerts_carry_fast_transfer():
    a1 = M.alight1("공덕", remaining=3, eta=H(8, 40), basis="tt", delay=0, transfer="5호선", fast="1-1")
    assert "5호선으로 갈아탈 역이에요 · 빠른 환승 1-1." in a1
    a2 = M.alight2("공덕", remaining=2, eta=H(8, 40), now=H(8, 38), transfer="5호선", fast="1-1")
    assert "5호선으로 갈아탈 준비하세요 · 빠른 환승 1-1 (약 2분)" in a2
    b = M.boarded("auto", H(8, 20), "6332", "공덕", H(8, 40), H(8, 35), "tt", 0, transfer=("5호선", "여의도", H(8, 50)), fast="1-1")
    assert "공덕에서 5호선 갈아타기 → 여의도 08:50쯤 도착 · 빠른 환승 1-1" in b
    assert "빠른 환승" not in M.alight1("공덕", 3, H(8, 40), "tt", 0, transfer="5호선")

# tests/test_engine.py — ROUTE_X의 leg2에 "xfer_src": "user"를 넣어 기존 테스트의 180초를 지킨다.
async def test_old_route_is_filled_once_from_data(env):
    old = {**ROUTE_X, "leg2": {k: v for k, v in ROUTE_X["leg2"].items() if k != "xfer_src"}}
    env.store.save_route(USER, old)
    # [나가요] → ctx를 만들며 채운다
    ...  # 이 파일의 기존 [나가요] 시작 헬퍼를 쓴다
    leg2 = env.store.get_route(USER)["leg2"]
    assert leg2["transfer_s"] == 133 and leg2["xfer_src"] == "data" and "fast_xfer" not in leg2  # 신림 2→신림선 73초+60, 빠른 환승 데이터 없음

async def test_user_transfer_value_is_kept(env):
    env.store.save_route(USER, ROUTE_X)  # xfer_src="user"
    ...  # [나가요]
    assert env.store.get_route(USER)["leg2"]["transfer_s"] == 180

async def test_boarded_and_alerts_show_fast_transfer(env):
    env.store.save_route(USER, {**ROUTE_X, "leg2": {**ROUTE_X["leg2"], "fast_xfer": "3-2"}})
    ...  # [나가요] → 1구간 탑승 → 환승역 하차 2차 알림 시각까지 시계 진행
    assert any("빠른 환승 3-2" in t for t in env.msgr.texts(USER))  # 탑승 메시지와 하차 2차 알림 각각 확인
```

`...` 자리는 `tests/test_engine.py`에 이미 있는 환승 경로 테스트(ROUTE_X를 쓰는 테스트)의 시작·진행 방식을 그대로 따른다. `env`의 실제 이름(픽스처, 메신저, 시계)은 그 파일을 따른다. 실제 데이터 기준값: 2호선 신림 → 신림선 `88m, 01:13` = 73초 → 133초.

주의: 데이터의 `신림` 행은 `32,2,신림,신림선,88,01:13`이다. 엔진 테스트의 `FakeDirectory.stations("02호선")`이 1구간 역 목록을 돌려주는지 확인하고, 안 되면 그 픽스처에 추가한다.

- [ ] **Step 2: Run to verify they fail**

Run: `~/.hermes/tools/uv-*/uv run pytest tests/test_messages.py tests/test_engine.py -q`
Expected: 새 테스트 FAIL (`fast` 인자 없음, 채우기 없음)

- [ ] **Step 3: Implement messages and engine changes above**

- [ ] **Step 4: Run the whole suite**

Run: `~/.hermes/tools/uv-*/uv run pytest -q`
Expected: all passed (기존 301개 + 새 테스트)

---

### Task 4: 운영 반영과 확인

**Files:**
- Modify: `PLAN.md` 결정 기록 표 끝(#83 다음)에 `| 84 | v2.6 | 환승 시간 = 공개 데이터(서울교통공사 환승 소요시간) + 60초, 빠른 환승(국토교통부) 안내, 파일로 넣음 | 사용자 결정 | 묻지 않고 채우기, 해당 데이터는 API 없음 | 계속 묻기, 공공 API |`
- Modify: `TODOS.md` "4. 그 밖"에 `- [ ] 환승·빠른 환승 데이터 갱신(연 1회): data.go.kr 15044419·15151816을 받아 src/commute_mate/data/에 UTF-8로 교체`

- [ ] **Step 1: 시뮬레이션으로 문구 확인** — 운영 DB 복사본으로 `/private/tmp/claude-501/s/579834028481/scratchpad/sim/run_sim.py`를 돌린다(`sqlite3 data/commute.db ".backup <scratch>/sim2.db"` 후 `.venv/bin/python -I run_sim.py sim2.db`). 기대: 탑승 메시지에 `빠른 환승 1-1`, 공덕 하차 알림에 `빠른 환승 1-1`, 복사본 DB의 `leg2.transfer_s == 121`, `xfer_src == "data"`.

- [ ] **Step 2: 게이트웨이 재시작** (평일 07:30~09:30이 아닐 때) — `PATH=$HOME/.local/bin:$PATH hermes gateway restart`, 로그에 `출근 메이트 연결`과 `Connected to Telegram` 확인.

- [ ] **Step 3: 운영 경로 확인** — 운영 DB는 다음 `_ctx` 때 채워진다. 재시작 뒤 `/cmstatus` 또는 첫 출근 알림(08:15) 뒤 `sqlite3 data/commute.db "select data from routes"`에서 `transfer_s: 121`, `fast_xfer: "1-1"` 확인.

- [ ] **Step 4: 커밋·푸시 승인 요청** — 바뀐 파일 목록과 테스트 결과를 보여 주고 사용자 승인 뒤 커밋한다.
