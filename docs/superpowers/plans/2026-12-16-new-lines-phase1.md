# 새 노선 지원 1단계 (KRIC 시간표) 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 1~9호선은 그대로 두고, 수인분당·신분당·공항철도 등 13개 노선을 KRIC 시간표로 등록·출근 안내까지 되게 한다.

**Architecture:** 노선 표(`domain/lines.py`)가 새 노선의 KRIC 코드·실시간 이름·상행 끝·역당 한도를 갖는다. 역 목록은 서울시 API 그대로 받고 정렬 규칙만 넓히며, 역 정체는 서울시 `STATION_CD`다. 시간표 조회는 역 코드가 KRIC 코드 표(`data/kric_stations.csv`)에 있으면 KRIC로, 아니면 서울시로 보낸다.

**Tech Stack:** Python 3.12, httpx, pytest(asyncio), SQLite 캐시

**Spec:** `docs/superpowers/specs/2026-12-16-new-lines-phase1-design.md` (§ 검토 반영 포함)

## Global Constraints

- 1~9호선 사용자의 동작이 바뀌지 않는다: 경로, 시간표, 열차 키, 알림 문구. 기존 테스트는 손대지 않고 전부 통과해야 한다(가짜 객체에 새 메서드를 더하는 것은 된다).
- 역의 정체(`Station.cd`, 경로에 저장되는 코드)는 서울시 `STATION_CD`다.
- KRIC 키는 설정 `KRIC_SERVICE_KEY`(선택). 없으면 1단계 노선은 미지원으로 안내하고 1~9호선은 영향이 없다.
- 키·토큰·채팅 ID는 커밋하지 않는다(공개 레포). `kric_stations.csv`는 공공 데이터라 커밋한다.
- 사용자에게 보이는 문구는 한국어.
- KRIC 호출은 `api_calls`에 넣지 않는다(위치 조회 한도와 섞이지 않게). 설계 §10의 'api="kric" 기록'은 이것으로 바꾼다.
- 테스트 명령: `.venv/bin/python -m pytest -q`

## Review Focus

1. KRIC 키가 없는 서버(지금 서버)에 배포됨 → 1단계 노선 역은 "아직 지원하지 않는 노선"으로 안내하고, 1~9호선 온보딩·출근은 그대로. (Task 4 `test_directory_without_kric_marks_new_lines_unsupported`, Task 5 `test_new_line_station_without_kric_says_unsupported`)
2. 신분당처럼 같은 번호가 하루 여러 번 쓰이는 노선의 종착역 근처 구간 → 되돌아오는 열차가 후보에 들어가지 않음. (Task 2 `test_turnaround_same_number_not_candidate`)
3. 토요일 KRIC 0건 → 휴일 시간표로 안내, 빈 목록으로 '열차 없음'이 되지 않음. (Task 4 `test_kric_saturday_falls_back_to_holiday`)
4. 저장된 1단계 노선 경로인데 KRIC가 응답하지 않음 → 오래된 캐시로 안내, 캐시도 없으면 지금처럼 개발 알림(엔진이 멈추지 않음). (Task 4 `test_kric_down_uses_stale_cache`)
5. 실시간이 없거나 꺼진 노선 → 위치 조회를 아예 하지 않고 "시간표 기준" 안내. (Task 6 `test_no_realtime_line_never_fetches_positions`)

---

### Task 1: 노선 표와 역 순서

**Files:**
- Create: `src/commute_mate/domain/lines.py`
- Modify: `src/commute_mate/domain/stations.py` (`parse_line_stations`)
- Test: `tests/test_lines.py`

**Interfaces:**
- Produces:
  - `@dataclass(frozen=True) class KricLine: label: str; op: str; ln: str; realtime: str | None; up_end: Literal["low", "high"]; seg_s: int; base_digits: int | None = None`
  - `KRIC_LINES: dict[str, KricLine]` — 키는 서울시 `LINE_NUM`. 값은 설계 표 그대로: 수인분당선(수인분당선, KR, K1, "수인분당선", low), 신분당선(신분당선, DX, D1, None, low), 공항철도(공항철도, AR, A1, "공항철도", low, base_digits=2), 우이신설경전철(우이신설선, UI, UI, "우이신설선", **high**), 서해선(서해선, SW, WS, None, low), 경강선(경강선, KR, K5, "경강선", low), 신림선(신림선, SL, L1, None, low), GTX-A(GTX-A, GX, A, None, low), 김포도시철도(김포골드라인, GM, G1, None, low), 인천선(인천1호선, IC, I1, None, low), 인천2호선(인천2호선, IC, I2, None, low), 의정부경전철(의정부경전철, UL, U1, None, low), 용인경전철(용인에버라인, EV, E1, None, low). 서해선·신림선·GTX-A의 실시간은 Task 8에서 정한다(처음엔 None).
  - `seg_s` 초기값(설계 검토 반영 1): 공항철도 570, GTX-A 480, 신분당선 480, 김포도시철도 450, 경강선 420, 우이신설경전철 390, 서해선 300, 인천선 300, 인천2호선 270, 용인경전철 270, 수인분당선 240, 신림선 240, 의정부경전철 240. Task 3 스크립트 실측으로 고친다.
  - `def line_label(line: str) -> str` — KRIC 노선이면 `label`, 아니면 앞의 "0"을 뗀 이름("02호선" → "2호선").
  - `def seg_seconds(line: str) -> int` — KRIC 노선이면 `seg_s`, 아니면 `MAX_SEGMENT_S`(180).
  - `def realtime_name(line: str) -> str | None` — KRIC 노선이면 `realtime`, 아니면 `line.lstrip("0")`.
  - `def fr_sort_key(fr: str, base_digits: int | None) -> tuple[str, int, int]`
  - `parse_line_stations(rows)`: 시그니처 그대로. `LINE_NUM`이 `KRIC_LINES`에 있으면 `FR_CODE`가 `^[A-Za-z]*\d+$`(`-` 없음)인 행을 받는다. 1~9호선 등 그 밖은 지금처럼 숫자 코드만.

- [ ] **Step 1: 실패하는 테스트**

```python
def row(line, nm, fr, cd): return {"LINE_NUM": line, "STATION_NM": nm, "FR_CODE": fr, "STATION_CD": cd}

def test_new_line_codes_sorted_by_letters_and_number():
    rows = [row("수인분당선", "왕십리", "K210", "102C"), row("수인분당선", "청량리", "K209", "1845"), row("수인분당선", "인천", "K272", "1891")]
    assert [s.name for s in parse_line_stations(rows)] == ["청량리", "왕십리", "인천"]

def test_airport_three_digit_codes_slot_in_after_base():
    rows = [row("공항철도", n, fr, cd) for n, fr, cd in [("김포공항", "A05", "4207"), ("마곡나루", "A042", "4206"), ("디지털미디어시티", "A04", "4204"), ("영종", "A072", "4217"), ("청라국제도시", "A071", "4210"), ("검암", "A07", "4209"), ("운서", "A08", "4211")]]
    assert [s.name for s in parse_line_stations(rows)] == ["디지털미디어시티", "마곡나루", "김포공항", "검암", "청라국제도시", "영종", "운서"]

def test_branch_codes_still_excluded_and_line1_letters_excluded():
    rows = [row("01호선", "수원", "P155", "1712"), row("01호선", "부평", "152", "1806"), row("02호선", "신답", "211-4", "0211"), row("수인분당선", "x", "K2-1", "9999")]
    assert [s.name for s in parse_line_stations(rows)] == ["부평"]

def test_line_helpers():
    assert line_label("02호선") == "2호선" and line_label("김포도시철도") == "김포골드라인"
    assert seg_seconds("02호선") == 180 and seg_seconds("공항철도") == 570
    assert realtime_name("01호선") == "1호선" and realtime_name("우이신설경전철") == "우이신설선" and realtime_name("신분당선") is None
```

- [ ] **Step 2:** `.venv/bin/python -m pytest tests/test_lines.py -q` → 실패(ImportError)
- [ ] **Step 3:** `domain/lines.py` 작성, `parse_line_stations`의 거르기·정렬을 `KRIC_LINES` 기준으로 넓힌다(정렬 키: 1~9호선은 지금처럼 숫자, 새 노선은 `fr_sort_key`).
- [ ] **Step 4:** `.venv/bin/python -m pytest -q` → 전부 통과
- [ ] **Step 5:** 커밋 `feat: 새 노선 표와 역 순서 (KRIC 노선 13개, 공항철도 세 자리 역 끼우기)`

### Task 2: KRIC 시간표 해석과 노선별 후보 한도

**Files:**
- Modify: `src/commute_mate/domain/timetable.py`
- Test: `tests/test_timetable.py`

**Interfaces:**
- Consumes: 없음
- Produces:
  - `def parse_kric_hms(text: str | None) -> int | None` — 공백 제거 후 숫자가 아니거나 0이면 None, `HHMMSS`(6자리 미만이면 앞을 0으로 채움), 04:00 전은 +24시간.
  - `def parse_kric_timetable(rows: list[dict]) -> list[TrainStop]` — `trnNo`, `arvTm`, `dptTm`. 번호가 없거나 두 시각이 모두 없으면 건너뛴다. `ref` 순 정렬.
  - `def kric_day_codes(week: int) -> list[str]` — 1 → ["8"], 2 → ["7", "9"], 3 → ["9"].
  - `candidates(board, alight, n_segments, seg_s: int = MAX_SEGMENT_S)` — 한도 `max(1, n_segments) * seg_s`.

- [ ] **Step 1: 실패하는 테스트**

```python
def test_parse_kric_timetable_handles_blanks_zero_and_midnight():
    rows = [{"trnNo": "K6056", "arvTm": "080000", "dptTm": "080030"}, {"trnNo": "K1", "arvTm": "  ", "dptTm": "053000"},
            {"trnNo": "K2", "arvTm": "001500", "dptTm": "0"}, {"trnNo": "", "arvTm": "080000", "dptTm": "080030"}, {"trnNo": "K3", "arvTm": None, "dptTm": " "}]
    stops = parse_kric_timetable(rows)
    assert [(s.train_no, s.arr, s.dep) for s in stops] == [("K1", None, 5*3600+30*60), ("K6056", 8*3600, 8*3600+30), ("K2", 24*3600+15*60, None)]

def test_kric_day_codes():
    assert kric_day_codes(1) == ["8"] and kric_day_codes(2) == ["7", "9"] and kric_day_codes(3) == ["9"]

def test_candidates_seg_limit_per_line():
    board = [TrainStop("X1", 8*3600, 8*3600 + 30)]
    alight = [TrainStop("X1", 8*3600 + 30 + 420, None)]  # 한 정거장 7분
    assert candidates(board, alight, 1) == []
    assert [c.train_no for c in candidates(board, alight, 1, seg_s=480)] == ["X1"]

def test_turnaround_same_number_not_candidate():
    # 광교중앙(B) → 상현(A) 방향. SSA02는 08:00에 B를 지나 광교로 갔다가 되돌아와 08:11에 B, 08:13에 A
    H = lambda h, m: h*3600 + m*60
    board = [TrainStop("SSA02", H(8, 0), H(8, 0) + 30), TrainStop("SSA02", H(8, 11), H(8, 11) + 30)]
    alight = [TrainStop("SSA02", H(8, 13), H(8, 13) + 30)]
    cs = candidates(board, alight, 1, seg_s=480)
    assert [c.board_dep for c in cs] == [H(8, 11) + 30]
```

- [ ] **Step 2:** `.venv/bin/python -m pytest tests/test_timetable.py -q` → 실패
- [ ] **Step 3:** 위 함수 구현, `candidates`에 `seg_s` 인자 추가(기본값으로 기존 호출 그대로)
- [ ] **Step 4:** 전체 테스트 통과
- [ ] **Step 5:** 커밋 `feat: KRIC 시간표 해석, 요일 코드, 노선별 역당 후보 한도`

### Task 3: KRIC 클라이언트, 역 코드 표, 생성 스크립트

**Files:**
- Create: `src/commute_mate/kric.py`, `scripts/build_kric_map.py`, `src/commute_mate/data/kric_stations.csv`
- Test: `tests/test_kric.py`

**Interfaces:**
- Consumes: Task 1 `KRIC_LINES`, `parse_line_stations`; Task 2 `parse_kric_timetable`
- Produces:
  - `class KricUnavailable(SeoulUnavailable)` — 기존 `except SeoulUnavailable`이 잡는다.
  - `class KricClient(key: str, http: httpx.AsyncClient | None = None, timeout: float = 5.0)` / `async def station_timetable(self, op: str, ln: str, stin: str, day_cd: str) -> list[dict]` — URL `https://openapi.kric.go.kr/openapi/trainUseInfo/subwayTimetable`, `format=json`. HTTP 오류·JSON 아님·`header.resultCode`가 "00"이 아님(단, 데이터 없음 코드는 빈 목록) → `KricUnavailable`(키는 메시지에서 가림). `body`가 목록이 아니면 빈 목록.
  - `def kric_code(station_cd: str) -> tuple[str, str, str] | None` — CSV(`station_cd,line,name,op,ln,stin`)를 한 번 읽어 둔다.
- 스크립트(`scripts/build_kric_map.py`, 개발용, `.env`의 `SEOUL_GENERAL_KEY`·`TAGO_SERVICE_KEY`·`KRIC_SERVICE_KEY`): 노선 표의 노선마다 서울시 역 목록 → 역마다 TAGO `https://apis.data.go.kr/1613000/SubwayInfo/GetKwrdFndSubwaySttnList`(이름의 괄호 앞부분 비교, ID `MTR`+운영기관+노선+역에서 운영기관·노선이 노선 표와 같은 것) → KRIC 평일 시간표 0건이 아닌지 확인 → CSV. 호출 사이 0.3초, 연결 오류는 3번까지 다시. 마지막에 노선별 못 찾은 역과 '정거장 사이 최대 초'(같은 번호가 이웃 역에 30분 안에 닿는 시간의 최대)를 출력한다.

- [ ] **Step 1: 실패하는 테스트** (httpx.MockTransport)

```python
async def test_kric_client_parses_body_and_hides_key():
    ok = KricClient("SECRET", http=mock({"body": [{"trnNo": "K1", "arvTm": "080000", "dptTm": "080030"}], "header": {"resultCode": "00"}}))
    assert (await ok.station_timetable("KR", "K1", "K226", "8"))[0]["trnNo"] == "K1"
    bad = KricClient("SECRET", http=mock({"header": {"resultCode": "30", "resultMsg": "등록되지 않은 서비스키입니다."}}))
    with pytest.raises(KricUnavailable) as e:
        await bad.station_timetable("KR", "K1", "K226", "8")
    assert "SECRET" not in str(e.value)
    assert isinstance(e.value, SeoulUnavailable)

def test_kric_code_lookup():
    assert kric_code("1845") is not None  # 수인분당 청량리(실데이터 표)
    assert kric_code("0222") is None  # 2호선 강남
```

- [ ] **Step 2:** 실패 확인
- [ ] **Step 3:** `kric.py` 구현, 스크립트 작성 후 실행해 CSV 생성(네트워크, 이 맥). 못 찾은 역은 출력 목록을 보고 손으로 보정하거나 CSV에서 빼고 `Ruling:`으로 원장에 적는다. 출력된 노선별 최대 초 + 60초(30초 단위 올림)로 `seg_s`를 고친다.
- [ ] **Step 4:** 전체 테스트 통과, `kric_stations.csv` 행 수가 13개 노선 역 수 합과 같거나 빠진 역이 원장에 있다.
- [ ] **Step 5:** 커밋 `feat: KRIC 클라이언트와 역 코드 표 (TAGO 역 검색으로 생성, 13개 노선)`

### Task 4: 시간표 경로 나누기와 역 디렉터리

**Files:**
- Modify: `src/commute_mate/seoul/repos.py`
- Test: `tests/test_repos.py`

**Interfaces:**
- Consumes: Task 1 `KRIC_LINES`, `seg_seconds`; Task 2 `parse_kric_timetable`, `kric_day_codes`, `candidates`; Task 3 `KricClient`, `kric_code`
- Produces:
  - `CachedTimetables(store, client, kric: KricClient | None = None)`; `stops(cd, week, inout)` — `kric_code(cd)`가 있고 `kric`가 있으면 캐시 키 `(cd, week, 0)`, `kric_day_codes(week)`를 차례로 불러 처음 0건이 아닌 응답을 저장·해석. 없으면 지금 그대로. KRIC 장애 땐 오래된 캐시, 없으면 예외.
  - `StationDirectory(client, timetables, store, kric_enabled: bool = False)`
    - `find(name)` — 지원 노선 역만: 1~9호선(지금 규칙) + `kric_enabled`일 때 `KRIC_LINES` 노선.
    - `async def unsupported_lines(self, name: str) -> list[str]` — 그 이름의 역이 있지만 지원하지 않는 노선들의 `line_label`(중복 없이). `find` 결과가 있으면 부르지 않는다(온보딩 쪽 책임).
    - `inout(line, board_cd, next_cd)` — KRIC 노선이면 역 순서로: 다음 역의 순서가 작아지면 'low 쪽', `up_end`가 그쪽이면 1, 아니면 2. 시간표를 부르지 않는다.
    - `async def has_trains(self, line: str, path_cds: list[str]) -> bool | None` — KRIC 노선이 아니면 True(호출 없음). KRIC 노선이면 평일(`week=1`) 승차역·하차역 `stops(..., 0)`으로 `candidates(..., len(path_cds) - 1, seg_seconds(line))`가 하나라도 있으면 True, 없으면 False, `SeoulUnavailable`이면 None.

- [ ] **Step 1: 실패하는 테스트**

```python
async def test_kric_station_routes_to_kric_and_caches_both_directions(): ...  # kric_code가 있는 cd → KRIC 한 번, 두 번째 stops는 캐시(호출 1번), inout 1·2가 같은 목록
async def test_kric_saturday_falls_back_to_holiday(): ...  # 가짜 KRIC: dayCd 7 → [], 9 → 행 1개 → stops(cd, 2, 1) 1개, 호출 ["7", "9"]
async def test_kric_down_uses_stale_cache(): ...  # 8일 전 캐시 + KRIC 예외 → 캐시 행
async def test_seoul_station_untouched_by_kric(): ...  # 1~9호선 cd → 서울시 클라이언트만
async def test_directory_without_kric_marks_new_lines_unsupported(): ...  # 서울시 검색 결과 [수인분당 야탑] → find == [], unsupported_lines == ["수인분당선"]
async def test_unsupported_lines_lists_line1_letter_section(): ...  # 1호선 수원(P155) → ["1호선"]
async def test_inout_for_kric_line_uses_order_and_up_end(): ...  # 수인분당 야탑→이매(뒤쪽) == 2, 야탑→서현(앞쪽) == 1, 우이신설 삼양사거리→솔샘(앞쪽) == 2
async def test_has_trains(): ...  # 1~9호선 True(호출 0), KRIC 구간 후보 있음 True / 없음 False / 장애 None
```
(각 테스트의 가짜 서울시·KRIC 클라이언트는 `tests/test_repos.py`의 `FakeClient` 옆에 둔다. 위 주석의 값이 단언이다.)

- [ ] **Step 2:** 실패 확인
- [ ] **Step 3:** 구현
- [ ] **Step 4:** 전체 테스트 통과
- [ ] **Step 5:** 커밋 `feat: 시간표 출처를 역 코드로 나누기(KRIC·서울시), 새 노선 방향·저장 전 후보 확인`

### Task 5: 온보딩 안내와 저장 확인

**Files:**
- Modify: `src/commute_mate/onboarding.py` (`_on_board`, `_transfer_options`, `_on_summary`, `_line_label`, 디렉터리 Protocol)
- Test: `tests/test_onboarding.py` (FakeDirectory에 `unsupported_lines`, `has_trains` 추가)

**Interfaces:**
- Consumes: Task 4 `unsupported_lines`, `has_trains`; Task 1 `line_label`
- Produces: 문구
  - 미지원: `f"{name}역은 아직 지원하지 않는 노선이에요 ({', '.join(labels)}). 다른 역을 보내 주세요."` — `find`가 비고 `unsupported_lines`가 있을 때(승차역, 하차역·환승 검색 모두).
  - 저장 확인 실패: `"이 구간은 시간표에 바로 가는 열차가 없어요. 다른 역을 골라 주세요."` + 버튼 [처음부터] — `has_trains`가 False(1구간 또는 2구간).
  - `has_trains`가 None이면 지금의 "시간표에서 방향을 확인하지 못했어요. 잠시 뒤 '저장'을 다시 눌러 주세요." 그대로.
  - 노선 버튼·안내의 노선 이름은 `line_label`.

- [ ] **Step 1: 실패하는 테스트**
  - `test_new_line_station_without_kric_says_unsupported` — 승차역 "수원"(FakeDirectory: find [] / unsupported ["1호선"]) → 답에 "아직 지원하지 않는 노선이에요 (1호선)"
  - `test_unknown_name_still_says_not_found` — find [] / unsupported [] → 지금 문구 "역을 찾지 못했어요"
  - `test_save_blocked_when_no_trains` — has_trains False → 저장 안 됨(route None), 답에 "바로 가는 열차가 없어요"
  - `test_kric_line_button_uses_label` — 같은 이름 역이 2호선과 김포도시철도에 있으면 버튼 글자 "김포골드라인", 콜백 값은 `line:김포도시철도`
- [ ] **Step 2:** 실패 확인
- [ ] **Step 3:** 구현
- [ ] **Step 4:** 전체 테스트 통과(기존 온보딩 테스트 그대로)
- [ ] **Step 5:** 커밋 `feat: 온보딩에 미지원 노선 안내, 저장 전 후보 확인, 노선 안내 이름`

### Task 6: 엔진 (역당 한도, 실시간 이름·생략, 실시간 역 매칭)

**Files:**
- Modify: `src/commute_mate/engine.py` (`_ctx`의 `candidates`, 위치 조회의 `line_name`), `src/commute_mate/domain/delay.py` (`statn_cd_for`)
- Test: `tests/test_engine.py`, `tests/test_delay.py`

**Interfaces:**
- Consumes: Task 1 `seg_seconds`, `realtime_name`
- Produces:
  - `_ctx`: `candidates(..., len(path) - 1, seg_seconds(lr["line"]))`
  - 위치 조회: `name = realtime_name(ctx.leg["line"])`, None이면 조회하지 않고 바로 돌아간다(예산 확인보다 먼저).
  - `statn_cd_for(statn_id, statn_nm, stations)`: (1) 지금 규칙(`fr == str(int(tail))`), (2) `fr`에 글자가 있으면 `fr`의 숫자 부분 `d`에 대해 `int(tail) % 10**len(d) == int(d)`인 역이 정확히 하나면 그 역, (3) 이름, (4) 별칭 `{"서울역": "서울", "세종왕릉": "세종대왕릉"}` 양쪽 방향과 끝의 "역" 떼기.

- [ ] **Step 1: 실패하는 테스트**
  - `test_statn_cd_for_new_line_digits_suffix` — stations [K226 야탑(1859), K227 이매(1860)] → `statn_cd_for("1075075226", "?", st) == "1859"`
  - `test_statn_cd_for_alias` — GTX-A [X106 서울(9005)] → `statn_cd_for("1032000351", "서울역", st) == "9005"`
  - `test_no_realtime_line_never_fetches_positions` — 신분당선 경로(FakeDirectory·FakeTimetables에 신분당 역·시간표 추가)로 출근 흐름을 돌려도 `FakePositions.calls == 0`, 알림이 "시간표 기준"
  - `test_kric_line_uses_realtime_name` — 우이신설경전철 경로에서 위치 조회 이름이 "우이신설선"
  - `test_long_segment_line_has_candidates` — 공항철도 한 정거장 8분 시간표에서 출발 목록이 나온다
- [ ] **Step 2:** 실패 확인
- [ ] **Step 3:** 구현
- [ ] **Step 4:** 전체 테스트 통과
- [ ] **Step 5:** 커밋 `feat: 엔진에 노선별 역당 한도, 실시간 이름·생략, 새 노선 실시간 역 매칭`

### Task 7: 설정과 조립

**Files:**
- Modify: `src/commute_mate/settings.py`, `src/commute_mate/assemble.py`, `src/commute_mate/hermes.py`, `src/commute_mate/main.py`
- Test: `tests/test_hermes.py` 또는 `tests/test_assemble.py`(있는 쪽)

**Interfaces:**
- Produces: `Settings.kric_service_key: str | None = None`; `build_engine(..., kric_key: str | None = None)` → 키가 있으면 `KricClient(kric_key)`를 `CachedTimetables(..., kric=...)`에 넣고 `StationDirectory(..., kric_enabled=True)`; Hermes는 `env.get("KRIC_SERVICE_KEY") or None`; `main.py` 시작 문구에 "KRIC 키 있음/없음".

- [ ] **Step 1: 실패하는 테스트** — `test_build_engine_wires_kric_when_key_given`: 키 있으면 `engine.directory.kric_enabled is True`이고 `engine.timetables.kric`가 `KricClient`, 없으면 False·None
- [ ] **Step 2~4:** 실패 확인 → 구현 → 전체 통과
- [ ] **Step 5:** 커밋 `feat: KRIC 키 설정과 조립`

### Task 8: 실데이터 확인, 실시간 켜기 결정, 문서

**Files:**
- Modify: `src/commute_mate/domain/lines.py`(서해선·신림선·GTX-A `realtime`), `PLAN.md`, `README.md`, 설계 문서 상태
- 스크래치 스크립트(커밋 안 함): 실시간 대조, 아침 시뮬

- [ ] **Step 1:** 서해선·신림선·GTX-A: 12/16 `live_match.py`와 같은 방식(실시간 관측을 KRIC 표본 역 시간표에 붙여 보기, #91 숫자 맞춤 포함)으로 상태 1·2 관측의 붙는 비율을 잰다. 80% 이상이면 `realtime`에 실시간 이름("서해선", "신림선", "GTX-A")을 넣고, 아니면 None. 결과를 설계 노선 표와 원장에 적는다.
- [ ] **Step 2:** 아침 시뮬(실제 서울시·KRIC 데이터, FakeClock, FakeMessenger, 임시 DB): 수인분당 야탑 → 선릉, 신분당 판교 → 2호선 환승 → 강남 아님 다른 역(예: 신분당 판교 → 강남 → 2호선 역삼), 공항철도 검암 → 디지털미디어시티 경로를 만들어 출발 목록·3·2·1·하차까지 나오는지 확인. 결과 요약을 원장에.
- [ ] **Step 3:** `PLAN.md` 감사표 #92(새 노선 1단계), README 지원 노선·테스트 수, 설계 문서 상태 "구현됨".
- [ ] **Step 4:** 전체 테스트 통과, 커밋 `docs: 새 노선 1단계 문서 갱신 (실시간 대조 결과, 지원 노선)`
