# 환승 열차 목록 + 첫 열차 자동 앞당기기 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 환승 안내를 첫 열차 목록과 같은 모양(열차 3대 + 시각 버튼)으로 바꾸고, 첫 열차 자동 선택을 '뛰면 탈 첫 열차'로 앞당긴다.

**Architecture:** `messages`에 환승 목록·고른 뒤 문구 두 함수를 더하고 옛 `transfer()`를 지운다. `engine`에 `_transfer_view`를 두고 `_tick_transferring`이 그것으로 보내고 고쳐 쓴다. `tg-`·`repick` 버튼을 환승 상태에서도 받는다. 자동 선택은 `domain/departure.auto_train` 한 곳만 바꾼다.

**Tech Stack:** Python 3.12, pytest-asyncio

**Spec:** `docs/superpowers/specs/2026-12-17-transfer-list-design.md`

## Global Constraints

- 줄 모양·버튼은 첫 열차 목록과 같다: `M._row`(아이콘 · 시각 · +N분 · 라벨 · 자동), `M.depart_buttons`, `M.picked_buttons`.
- 환승 목록 머리: `🔁 {환승역}에서 {노선}으로 갈아타기 ({다음 역} 방면)` — 지금 문구 그대로 `🔁 {station}에서 {line2} 갈아타기 ({toward} 방면)`.
- 환승 라벨: 출발 예상 ≥ 하차 시각 + transfer_s → `walk`(🚶 걸어서), 그 전 → `run`(🏃 뛰면). now ≥ 하차 시각 + transfer_s면 라벨 없음.
- 환승 자동 열차 규칙은 바꾸지 않는다(`_leg2_pick`).
- 첫 열차 자동: 도착순으로 RUN·FAST·WALK 중 첫 열차, 없으면 첫 열차.

## Review Focus

1. 환승 시간이 길어 첫 🚶 열차가 3대 밖일 때 → 자동 열차가 4번째 줄로 붙는다. (Task 2 테스트)
2. 🏃 열차를 골랐는데 그 열차가 떠남 → 그 열차로 탑승 처리(사용자 선택). (Task 2 테스트)
3. 환승 중 [다른 열차] → 같은 메시지가 목록으로 돌아간다(새 메시지 아님). (Task 2 테스트)
4. 이미 떠난 환승 열차 시각 버튼 → "이미 떠난 열차" 답, 목표 그대로. (Task 2 테스트)
5. [나가요]를 일찍 눌러 첫 줄부터 걸어서 탈 수 있으면 → 첫 줄이 자동(2번째로 밀리지 않는다). (Task 1 테스트)

---

### Task 1: 첫 열차 자동 = 뛰면 탈 첫 열차

**Files:**
- Modify: `src/commute_mate/domain/departure.py` (`auto_train`, 모듈 docstring의 자동 열차 설명)
- Modify: `src/commute_mate/engine.py` (`_tick_departing` 주석 "걸어서 → 빨리 걸으면 → 뛰면 탈 첫 열차")
- Test: `tests/test_departure.py`, `tests/test_engine.py`, `tests/test_change.py`

**Interfaces:**
- Produces: `auto_train(labeled: list[tuple[TrainETA, Pace]]) -> TrainETA | None` (시그니처 그대로)

- [ ] **Step 1: 테스트 바꾸기** — `test_auto_train_prefers_walk_then_fast_then_run_then_first`를 다음으로 바꾼다.

```python
def test_auto_train_is_first_train_catchable_by_running():
    lab = lambda *offs: [(t(o), p(o)) for o in offs]
    assert auto_train(lab(250, 400, 560, 800)).key == "T400"  # 📍 → 🏃(자동) → 🚶
    assert auto_train(lab(560, 800)).key == "T560"  # 첫 줄부터 걸어서 되면 첫 줄
    assert auto_train(lab(250, 450)).key == "T450"
    assert auto_train(lab(250)).key == "T250"
    assert auto_train([]) is None
```

- [ ] **Step 2: 실패 확인** — `.venv/bin/python -m pytest tests/test_departure.py -q` → `T560 != T400`로 FAIL
- [ ] **Step 3: `auto_train` 구현** — 도착순 정렬 뒤 `Pace.RUN/FAST/WALK` 중 첫 열차, 없으면 첫 열차.
- [ ] **Step 4: 엔진·정정 테스트 맞추기** — 전체를 돌리면 26개쯤 실패한다(08:05 [나가요] → 자동이 08:16에서 08:12로).
  - 첫 구간 열차가 무엇이든 상관없는 테스트(환승·2구간·정정·피드 등)는 [나가요]를 08:09에 누르게 바꾼다. 08:09에서는 08:12 📍, 08:16 🏃 → 자동 08:16이라 뒤 시각이 그대로다. 다른 고침은 하지 않는다.
  - 첫 구간 자동·라벨·상태 문구를 보는 테스트(`test_full_morning_without_realtime`, `test_repick_returns_to_list`, `test_labels_fixed_then_removed_after_walk_time`, `test_status_context_*`, `test_list_send_unknown_is_not_duplicated` 등)는 새 동작(08:12 🏃 자동)으로 기대값을 고친다.
  - `test_auto_board_asks_when_earlier_train_possible`처럼 '먼저 떠난 열차를 뛰어서 탈 수 있었다'가 핵심인 테스트는 그 전제가 남도록 시각을 고른다.
- [ ] **Step 5: 전체 통과** — `.venv/bin/python -m pytest -q` → all passed
- [ ] **Step 6: Commit** — `feat: 첫 열차 자동 선택을 뛰면 탈 첫 열차로(목록 2번째 줄, 12/17 사용자 요청)`

### Task 2: 환승 열차 목록

**Files:**
- Modify: `src/commute_mate/messages.py` (`transfer` 삭제, `transfer_list`·`transfer_picked` 추가)
- Modify: `src/commute_mate/engine.py` (`_transfer_view` 추가, `_tick_transferring`, `_pick`, `_action`의 `repick`)
- Test: `tests/test_messages.py`, `tests/test_engine.py`, `tests/test_change.py`(환승 문구를 보는 곳)
- Docs: `README.md`(테스트 수), `PLAN.md`(행 추가)

**Interfaces:**
- Produces:
  - `M.transfer_list(station: str, line2: str, toward: str, rows: list[DepartRow], dest: str, dest_eta: int | None) -> str`
  - `M.transfer_picked(station: str, line2: str, toward: str, picked: int, nexts: list[int], dest: str, dest_eta: int | None) -> str`
  - `Engine._transfer_view(self, s: Session, ctx: Ctx, held: Candidate, now: int) -> tuple[str, list]`

- [ ] **Step 1: 문구 테스트** — `test_transfer_guide_names_train_next_and_arrival`을 지우고 다음을 넣는다.

```python
def test_transfer_list_matches_design_example():
    rows = [R(8, 39, "run"), R(8, 44, "walk", auto=True, delay=120), R(8, 47, "walk", delay=120)]
    assert M.transfer_list("공덕", "5호선", "마포", rows, "여의도", H(8, 50)).split("\n") == [
        "🔁 공덕에서 5호선 갈아타기 (마포 방면)",
        "",
        "🏃 08:39  뛰면",
        "🚶 08:44 +2분  걸어서 · 자동",
        "🚶 08:47 +2분  걸어서",
        "",
        "안 고르면 08:44 열차로 안내해요",
        "여의도 08:50 도착 예정",
    ]
    assert "도착 예정" not in M.transfer_list("공덕", "5호선", "마포", rows, "여의도", None)


def test_transfer_picked():
    assert M.transfer_picked("공덕", "5호선", "마포", H(8, 39), [H(8, 44), H(8, 47)], "여의도", H(8, 46)).split("\n") == [
        "🔁 공덕에서 5호선 갈아타기 (마포 방면)", "", "✅ 08:39 열차로 안내할게요", "다음 열차 08:44 · 08:47", "여의도 08:46 도착 예정",
    ]
```

- [ ] **Step 2: 엔진 테스트** — `tests/test_engine.py` 환승 절(ROUTE_X: 신림 08:24 도착, transfer_s 180, 신림선 40ii 신림 08:20+5분×i 도착·30초 정차).
  - `test_transfer_morning_without_realtime`: 🔁 안내가 `["🏃 08:25  뛰면", "🚶 08:30  걸어서 · 자동", "🚶 08:35  걸어서"]` 줄과 `안 고르면 08:30 열차로 안내해요`, `서울대벤처타운 08:33 도착 예정`을 담고, 버튼 첫 줄이 시각 버튼 `08:25`·`08:30`·`08:35`.
  - `test_next_train_during_transfer` → `test_pick_during_transfer_edits_guide`: 08:35 버튼(`tg-4003@…`)을 누르면 🔁 메시지는 1개, 마지막 고침에 `✅ 08:35 열차로 안내할게요`, `target_key`가 `4003@`, `target_judgment == "user"`.
  - `test_pick_run_train_during_transfer_boards_it`: 08:25(4001) 버튼 → 08:27에 `RIDING`, `train_key`가 `4001@`.
  - `test_repick_during_transfer_returns_to_list`: 08:35를 고른 뒤 [다른 열차](`repick`) → 🔁 메시지 1개, 마지막 고침에 `안 고르면 08:30 열차로 안내해요`, `target_key`가 `4002@`.
  - `test_pick_departed_train_during_transfer_is_refused`: 08:26에 4001 버튼 → 답이 `M.TRAIN_GONE`, 목표 그대로 4002.
  - `test_transfer_list_appends_auto_train_beyond_three`: transfer_s 900(ready 08:39) → 줄이 `🏃 08:25`, `🏃 08:30`, `🏃 08:35`, `🚶 08:40  걸어서 · 자동` 4줄.
  - `test_transfer_labels_removed_after_transfer_time`: 08:27:15 이후 고쳐 쓴 안내에 `뛰면`·`걸어서`가 없고 `▫️ 08:30  자동`.
  - 그 밖에 `열차를 타세요`를 찾는 테스트는 새 문구로 고친다.
- [ ] **Step 3: 실패 확인** — `.venv/bin/python -m pytest tests/test_messages.py tests/test_engine.py -q` → 새 테스트 FAIL(`transfer_list` 없음, 문구 다름)
- [ ] **Step 4: 문구 구현** — `transfer_list`: 머리, 빈 줄, `_row` 줄들, 그 뒤 (자동 줄이 있으면 `안 고르면 …`, dest_eta가 있으면 `{dest} HH:MM 도착 예정`)이 하나라도 있으면 빈 줄 + 그 줄들. `transfer_picked`: 머리, 빈 줄, `✅ …`, (nexts 있으면) `다음 열차 a · b`, (dest_eta 있으면) 도착 줄. 옛 `transfer()` 삭제.
- [ ] **Step 5: 엔진 구현**
  - `_transfer_view`: `alight = s.xfer_at if s.xfer_at is not None else now`, `ready = alight + ctx.leg["transfer_s"]`. 후보 = 안 떠났고 (`c.key == held.key` 또는 (`_dep_exp ≥ alight` 그리고 `_board_exp ≤ now + 3600`)), `_board_exp` 순. 사용자 선택(`USER_TARGET`)이면 `transfer_picked`(다음 열차 = held보다 늦은 2대) + `picked_buttons`, 아니면 앞 3대(+ held가 밖이면 덧붙임)로 `transfer_list` + `depart_buttons`. 도착 예정은 `alight_eta(held.alight_arr + 지연)`.
  - `_tick_transferring`: 목표 고르기(keep/pick)는 그대로, 문구·버튼만 `_transfer_view`로. 새 메시지 조건을 `(s.target_key is not None and target.key != s.target_key) or (s.countdown_msg_id is None and s.judge_seq < 3)`로 — [다른 열차]로 목표를 비웠을 때 새 메시지가 아니라 고쳐 쓰게.
  - `_pick`: `DEPARTING`·`TRANSFERRING` 둘 다 받는다. `repick`도 같다.
- [ ] **Step 6: 전체 통과** — `.venv/bin/python -m pytest -q` → all passed
- [ ] **Step 7: 문서** — README 테스트 수, PLAN.md에 행 추가(환승 목록·첫 열차 자동 앞당김, 12/17).
- [ ] **Step 8: Commit** — `feat: 환승 안내를 열차 목록으로(하차 시각부터 3대, 🚶·🏃 라벨, 시각 버튼으로 고르기)`
