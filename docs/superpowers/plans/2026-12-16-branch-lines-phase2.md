# 새 노선 2단계 (갈라지는 노선) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 1호선 경부선·장항선·연천, 5호선 마천 지선, 2호선 성수·신정 지선, 경의중앙선, 경춘선을 등록·안내한다.

**Architecture:** 노선 연결(갈림 구조)을 데이터 파일로 두고, 갈라지는 노선을 '끝 역 ↔ 끝 역 일자 경로' 여러 개(`LineMap.variants`)로 바꿔 지금의 일자 노선 로직(인덱스 계산) 위에서 처리한다. 2호선 지선은 별도 노선, 경의중앙·경춘은 KRIC 노선 표에 더한다.

**Tech Stack:** Python 3.12, pytest(asyncio auto), httpx, SQLite. 테스트: `.venv/bin/python -m pytest -q`

**Spec:** `docs/superpowers/specs/2026-12-16-branch-lines-phase2-design.md`

## Global Constraints

- 1~9호선 본선·1단계 노선의 동작은 그대로다(반목표). 일자 경로가 하나인 노선은 `LineMap` 연산 결과가 지금 함수(`neighbors`·`path_between`·`direction_to`·`ahead_names`)와 같아야 한다.
- 역 정체는 서울시 `STATION_CD`. 저장 경로 모양(`line`, `board_cd`, `next_cd`, `alight_cd`, `stations`, `leg2`)은 바꾸지 않는다.
- 별도 노선 이름: `02호선 성수지선`, `02호선 신정지선`(안내 '2호선 성수지선'·'2호선 신정지선', 실시간 `2호선`, 서울시 조회 `02호선`).
- 경의중앙: 노선 표 키 `경의선`, 안내 '경의중앙선', KR/K4, 실시간 `경의중앙선`, 상행 끝 `("문산",)`. 경춘: 키 `경춘선`, KR/K2, 실시간 `경춘선`, 상행 끝 `("청량리", "광운대")`.
- 문구는 한국어 존댓말, 지금 문구 규칙 그대로.

## Review Focus

- 갈림역에서 내리는 경로(구로에서 하차): 하차역 너머 역이 갈래마다 달라 도착 판정이 엉뚱한 역을 보면 안 된다 → Task 3 `test_travel_drops_beyond_when_branches_differ`.
- 갈래를 바꾸는 경로(부평→수원): 온보딩이 경로를 만들더라도 저장 확인에서 막혀야 한다 → Task 4 `test_has_trains_seoul_branch_line_no_through_train`, Task 5 `test_cross_branch_route_rejected_at_save`.
- 서울시 시간표가 빈 응답(12/16 1호선 장애): 저장 확인이 "열차 없음"이 아니라 "잠시 뒤 다시"여야 하고, 캐시를 덮지 않아야 한다 → Task 4 `test_has_trains_empty_timetable_is_unknown`, `test_empty_answer_keeps_old_cache`.
- 신도림·성수처럼 본선과 지선에 모두 있는 역: 노선 버튼에 둘 다 나오고, 본선 역 목록에 지선 역이 섞이면 안 된다 → Task 4 `test_find_adds_spur_line`, `test_main_line_stations_exclude_spur`.
- 저장된 1호선 부평→소사 경로: 엔진의 후보·앞쪽 역·다음 역이 바뀌면 안 된다 → Task 6 `test_saved_line1_route_unchanged`.

---

### Task 1: 노선 연결 데이터와 생성 스크립트

**Files:**
- Create: `scripts/build_line_graph.py`
- Create: `src/commute_mate/data/line_graph.json`
- Modify: `src/commute_mate/data/kric_stations.csv` (경의선·경춘선 행 추가)

**Interfaces:**
- Produces: `line_graph.json` = `{노선: {"base": str | null, "segments": [[[STATION_CD, 이름], ...], ...]}}`. 노선 키: `01호선`, `05호선`, `02호선 성수지선`, `02호선 신정지선`, `경의선`, `경춘선`. 첫 구간이 줄기(연천 연장은 줄기 앞에 `[연천, 전곡, 청산, 소요산]`으로 먼저 둔다), 갈래 구간은 갈림역으로 시작.

- [ ] **Step 1:** 스크립트 작성. 노선별 규칙(줄기 `fr`/`kric` 정렬, 갈래 = (갈림역 이름, `FR_CODE` 정규식, prepend 여부)), 갈래 순서는 `FR_CODE`의 숫자들 튜플 오름차순. KRIC `subwayRouteInfo`(`mreaWideCd=01`, `lnCd`)로 검증: 연결의 순서 번호 차이 1 아니면 출력(2는 경고), 빠진 서울시 역은 오류, KRIC에만 있는 역 출력. 경의선·경춘선은 KRIC 역 코드를 `kric_stations.csv`에 합치고 평일 시간표 0건 역과 `seg_s` 제안(연결마다 같은 열차 최대 초 + 60, 30초 올림)을 출력.
- [ ] **Step 2:** 실행 `.venv/bin/python scripts/build_line_graph.py`. 기대: 오류 없음, 경고는 5호선 하남시청 결번·경의중앙 서울역 갈래 정도, KRIC에만 있는 역은 도라산.
- [ ] **Step 3:** 출력 검토(1호선 구로·금천구청·병점 갈래, 5호선 강동, 경의 가좌, 경춘 상봉) 후 커밋 `feat: 갈라지는 노선 연결 데이터와 생성 스크립트 (KRIC 역 순서로 검증)`

### Task 2: 노선 표 확장 (지선 별도 노선, 경의중앙·경춘)

**Files:**
- Modify: `src/commute_mate/domain/lines.py`, `src/commute_mate/transfer_info.py:34-41`
- Test: `tests/test_lines.py`, `tests/test_transfer_info.py`

**Interfaces:**
- Produces: `line_graph() -> dict[str, dict]`(JSON 캐시 로드), `graph_codes(line) -> list[str]`(구간 순서, 중복 없이), `base_line(line) -> str`(지선은 `02호선`, 나머지는 그대로), `virtual_lines(base) -> list[str]`, `KricLine.up_ends: tuple[str, ...] = ()`. `realtime_name`은 지선에 `2호선`.

- [ ] **Step 1: 실패하는 테스트**

```python
def test_spur_lines_use_base_line():
    assert base_line("02호선 성수지선") == "02호선" and base_line("05호선") == "05호선"
    assert realtime_name("02호선 신정지선") == "2호선"
    assert line_label("02호선 성수지선") == "2호선 성수지선"
    assert virtual_lines("02호선") == ["02호선 성수지선", "02호선 신정지선"]

def test_branch_kric_lines():
    assert KRIC_LINES["경의선"].label == "경의중앙선" and KRIC_LINES["경의선"].realtime == "경의중앙선"
    assert KRIC_LINES["경의선"].up_ends == ("문산",) and KRIC_LINES["경춘선"].up_ends == ("청량리", "광운대")
    assert line_label("경의선") == "경의중앙선"

def test_graph_codes_trunk_first():
    cds = graph_codes("01호선")
    assert len(cds) == len(set(cds)) == 102   # 서울시 1호선 역 수(12/16)

# test_transfer_info.py
def test_spur_transfer_reads_as_line2():
    assert transfer_seconds("02호선", "성수", "02호선 성수지선") == 19 + 60
```

- [ ] **Step 2:** `.venv/bin/python -m pytest tests/test_lines.py tests/test_transfer_info.py -q` → FAIL(이름 없음)
- [ ] **Step 3:** 구현. `seg_s`는 Task 1 출력값. `transfer_info._line`은 `base_line`을 먼저 적용.
- [ ] **Step 4:** 같은 명령 → PASS
- [ ] **Step 5:** 커밋 `feat: 노선 표에 2호선 지선(별도 노선)·경의중앙·경춘`

### Task 3: `LineMap` (일자 경로)

**Files:**
- Create: `src/commute_mate/domain/linemap.py`
- Test: `tests/test_linemap.py`

**Interfaces:**
- Consumes: `graph_codes`, `line_graph` (Task 2), `domain.stations`의 `Station`, `LOOP_LINES`, `neighbors`, `path_between`, `direction_to`, `transfer_info.ahead_names`의 규칙(비순환은 끝까지, 순환은 반 바퀴)
- Produces:
  - `build_line_map(line: str, stations: list[Station]) -> LineMap`
  - `LineMap(stations: tuple[Station, ...], variants: tuple[tuple[Station, ...], ...], loop: bool)`
  - `.neighbors(cd) -> list[Station]` (역 목록 순서), `.path(board_cd, next_cd, alight_cd) -> list[Station] | None`, `.direction_to(from_cd, to_cd) -> Station | None`, `.ahead_names(board_cd, next_cd, from_cd) -> list[str]`, `.end_name(board_cd, next_cd) -> str | None`, `.travel(board_cd, next_cd, alight_cd, up_n) -> Travel | None`
  - `Travel(variant: tuple[Station, ...], upstream: list[str], prev_cds: list[str], next_of: dict[str, str])`

일자 경로 만들기: 연결 데이터 구간의 이웃 쌍으로 인접 목록을 만들고(역 목록에 없는 코드는 버림), 이웃이 하나인 역(끝 역)을 역 목록 순서로 늘어놓아 앞의 끝 역 → 뒤의 끝 역 쌍마다 나무 경로(BFS 부모 따라가기)를 일자 경로로 둔다. 데이터가 없는 노선은 `(tuple(stations),)` 하나.

`travel`: board→next가 이웃이고 그 방향으로 alight가 나오는 일자 경로들(없으면 board→next 이웃인 것들)을 고른다. 첫 경로에서 지금 엔진과 똑같이 `next_of`(모든 역)와 `upstream`(up_n개)을 만들고, 나머지 경로의 앞쪽 역을 뒤에 덧붙이며 그 역들의 `next_of`는 비어 있을 때만 채운다. 경로마다 `next_of[alight]`가 다르면 지운다. `prev_cds`는 경로마다의 앞쪽 첫 역(중복 없이).

- [ ] **Step 1: 실패하는 테스트** (가짜 노선은 `monkeypatch`로 `line_graph` 대신 넣는다; 실데이터 1호선은 JSON 그대로)

```python
def test_linear_line_single_variant_matches_old_functions():  # 1~9호선·1단계
    m = build_line_map("05호선x", LINE)        # 데이터 없는 노선
    assert m.variants == (tuple(LINE),)
    assert m.neighbors("05") == [s for s in neighbors(LINE, "05", loop=False) if s]

def test_loop_line_matches_old_functions():
    m = build_line_map("02호선", line2())
    assert m.loop and m.path("0234", "0233", "0222") == path_between(line2(), "0234", "0233", "0222", loop=True)

def test_junction_has_three_neighbors_trunk_first():          # 1호선 실데이터
    m = build_line_map("01호선", line1_from_graph())
    assert [s.name for s in m.neighbors(cd("구로"))] == ["신도림", "구일", "가산디지털단지"]

def test_path_through_junction_and_cross_branch_none():
    assert names(m.path(cd("서울역"), cd("남영"), cd("수원")))[-3:] == ["화서", "수원"][-2:] or ...  # 서울역…구로→가산…수원
    assert m.path(cd("부평"), cd("부개"), cd("수원")) is not None   # 나무 경로는 있음(구로 경유), 막는 건 저장 확인
    assert m.path(cd("구로"), cd("구일"), cd("수원")) is None        # 갈래 방향이 틀림

def test_end_name_for_direction_hint():
    assert m.end_name(cd("구로"), cd("구일")) == "인천" and m.end_name(cd("구로"), cd("가산디지털단지")) == "신창"

def test_travel_merges_upstream_from_both_branches():
    t = m.travel(cd("구로"), cd("신도림"), cd("서울역"), 8)
    assert cd("구일") in t.upstream and cd("가산디지털단지") in t.upstream
    assert set(t.prev_cds) == {cd("구일"), cd("가산디지털단지")}
    assert t.next_of[cd("가산디지털단지")] == cd("구로") and t.next_of[cd("구일")] == cd("구로")

def test_travel_drops_beyond_when_branches_differ():
    t = m.travel(cd("서울역"), cd("남영"), cd("구로"), 8)
    assert cd("구로") not in t.next_of

def test_travel_single_variant_same_as_old_engine():         # 부평→소사
    t = m.travel(cd("부평"), cd("부개"), cd("소사"), 8)
    assert t.upstream == [cd(n) for n in ["백운", "동암", "간석", "주안", "도화", "제물포", "도원", "동인천"]]
```
(정확한 역 이름·순서는 JSON에서 확인해 맞춘다. 정확한 기대값은 실데이터 이웃 관계.)

- [ ] **Step 2:** `.venv/bin/python -m pytest tests/test_linemap.py -q` → FAIL
- [ ] **Step 3:** 구현
- [ ] **Step 4:** PASS 확인, 전체 테스트 PASS
- [ ] **Step 5:** 커밋 `feat: 갈라지는 노선을 일자 경로 여러 개로 다루는 LineMap`

### Task 4: 역 목록·검색·방향·저장 확인·캐시 보호

**Files:**
- Modify: `src/commute_mate/domain/stations.py` (`parse_line_stations`), `src/commute_mate/seoul/repos.py`
- Test: `tests/test_stations.py`, `tests/test_repos.py`

**Interfaces:**
- Consumes: Task 2·3
- Produces: `parse_line_stations(rows)`가 연결 데이터 노선은 데이터에 있는 코드만(데이터 순서), 지선 코드는 지선 노선 `Station`을 하나 더(갈림역 포함). `StationDirectory.stations(line)`은 `base_line`으로 받아 `s.line == line`만. `StationDirectory.line_map(line) -> LineMap`. `StationDirectory.has_trains(line, path_cds, inout: int = 0) -> bool | None`. KRIC 노선에 `up_ends`가 있으면 `inout`은 `LineMap`으로: board→next 방향 일자 경로에서 board 뒤쪽(진행 방향)에 상행 끝 역이 하나라도 있으면 1.

- [ ] **Step 1: 실패하는 테스트**

```python
def test_parse_keeps_branch_codes_for_graph_lines():   # 1호선 행에 P142, 100-3 → 남음
def test_main_line_stations_exclude_spur():            # 02호선 stations()에 용답 없음(지금 테스트 유지)
async def test_spur_line_stations_include_junction():  # stations("02호선 성수지선") == [성수, 용답, 신답, 용두, 신설동], line 값은 지선
async def test_find_adds_spur_line():                  # find("신도림") 노선 = {01호선, 02호선, 02호선 신정지선}
async def test_inout_kric_branch_line_up_ends():       # 경의선 가좌→신촌 2, 가좌→디지털미디어시티 1, 서울역→신촌 1; 경춘 상봉→광운대 1, 상봉→망우 2
async def test_has_trains_seoul_branch_line_no_through_train():   # 01호선 부평→…→수원, 공통 번호 없음 → False
async def test_has_trains_empty_timetable_is_unknown():           # 01호선 시간표 빈 값 → None
async def test_has_trains_plain_line_skipped():                   # 03호선 → True, 시간표 안 부름
async def test_empty_answer_keeps_old_cache():                    # 캐시(만료)에 열차 있고 새 응답 [] → 예전 값, 캐시 그대로
async def test_empty_answer_without_cache_is_stored():            # 지금 동작 유지
```

- [ ] **Step 2:** FAIL 확인
- [ ] **Step 3:** 구현. 캐시 보호는 서울시·KRIC 둘 다 `stops()` 안에서: 새 행이 비었고 `store.get_timetable`(만료 포함)에 행이 있으면 그걸 해석해 돌려주고 쓰지 않는다. 기존 `test_line_stations_main_line_only_and_cached`, `test_find_strips_suffix_and_returns_lines`의 기대값은 새 동작(신도림 지선 노선 추가)에 맞춰 고친다.
- [ ] **Step 4:** PASS, 전체 테스트 PASS
- [ ] **Step 5:** 커밋 `feat: 갈라지는 노선 역 목록·검색·방향·저장 확인, 빈 시간표가 캐시를 덮지 않게`

### Task 5: 온보딩

**Files:**
- Modify: `src/commute_mate/onboarding.py`
- Test: `tests/test_onboarding.py`

**Interfaces:**
- Consumes: `build_line_map`(Task 3), `Directory.stations`, `Directory.has_trains(line, path_cds, inout=...)`(Task 4). Directory 프로토콜은 `has_trains` 시그니처만 바뀐다.
- Produces: 방향 단계 draft `neighbors` 항목에 `end`(셋 이상일 때만 끝 역 이름). 버튼 문구 `"{이름} 방면 ({끝})"`, 셋 이상이면 한 줄에 하나.

- [ ] **Step 1: 실패하는 테스트** (FakeDirectory에 1호선 실데이터 역·가짜 시간표를 넣은 BranchDirectory)

```python
async def test_junction_direction_buttons_show_ends():   # 구로 → [신도림 방면 (연천)], [구일 방면 (인천)], [가산디지털단지 방면 (신창)]
async def test_branch_route_saved_with_path():           # 서울역 → 남영 방면 → 수원: stations 끝 3역 …, 정거장 수
async def test_cross_branch_route_rejected_at_save():    # 부평 → 수원: 저장에서 NO_DIRECT_TRAIN
async def test_spur_transfer_at_shindorim():             # 까치산(2호선 신정지선) → 강남: 환승 후보 '신도림에서 2호선', 환승 시간 묻지 않음
```

- [ ] **Step 2:** FAIL 확인
- [ ] **Step 3:** 구현: `_set_line`·`_on_alight`·`_transfer_options`·`_on_summary`를 `LineMap`으로. 기존 FakeDirectory들의 `has_trains`에 `inout=0` 인자 추가.
- [ ] **Step 4:** PASS, 전체 PASS
- [ ] **Step 5:** 커밋 `feat: 온보딩에서 갈림역 방향(끝 역 힌트)·갈래 경로·지선 환승`

### Task 6: 엔진

**Files:**
- Modify: `src/commute_mate/engine.py:246-345` (`_ctx`, `_fill_transfer`)
- Test: `tests/test_engine.py`

**Interfaces:**
- Consumes: `build_line_map`, `LineMap.travel`, `LineMap.ahead_names` (Task 3)

- [ ] **Step 1: 실패하는 테스트**

```python
async def test_branch_route_candidates_only_trains_reaching_alight():  # 서울역→수원: 인천행 번호는 후보에 없음
async def test_branch_upstream_schedules_from_both_branches():          # 구로→서울역 방향: 구일·가산 시간표 둘 다 받음
async def test_saved_line1_route_unchanged():                            # 부평→소사: upstream·next_of가 바꾸기 전 계산과 같음
```

- [ ] **Step 2:** FAIL 확인
- [ ] **Step 3:** 구현: `stations` → `m = build_line_map(...)`, `t = m.travel(board, next, path[-1], up_n)`(None이면 지금의 '경로 역을 못 찾음'), 시간표는 `path + t.upstream`, KRIC `prev`는 `t.prev_cds` 시간표를 합친 목록, `DelayModel(schedules, t.next_of.get)`, `own`과 `ctx.stations`는 노선 모든 역. `_fill_transfer`의 `ahead`는 `m.ahead_names`.
- [ ] **Step 4:** PASS, 전체 PASS
- [ ] **Step 5:** 커밋 `feat: 엔진이 갈라지는 노선의 경로를 일자 경로 위에서 계산`

### Task 7: 문서와 실데이터 확인

**Files:**
- Modify: `README.md:18`, `PLAN.md`(감사표 #93), 설계 문서 상태
- 실데이터 시뮬(커밋하지 않음): scratchpad 스크립트

- [ ] **Step 1:** 실 서울시·KRIC API로 온보딩 시뮬: 서울역→수원, 강남→까치산, 가좌→서울역, 상봉→광운대, 천호→마천, 구로→가산디지털단지, 부평→수원(거절). 서울시 1호선 시간표가 그때도 비어 있으면 1호선 경로는 "잠시 뒤 다시"가 맞는지만 확인하고 결과에 적는다.
- [ ] **Step 2:** README 지원 노선, PLAN #93, 설계 문서 상태·실측 결과
- [ ] **Step 3:** 전체 테스트, 커밋 `docs: 새 노선 2단계 문서 갱신`
