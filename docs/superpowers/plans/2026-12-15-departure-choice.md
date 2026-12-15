# 출발 안내 '선택' 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** [나가요] 뒤 판정(천천히·서둘러요·뛰면) 대신 열차 목록과 고정 라벨을 보여 주고, 사용자가 고르거나 안 고르면 걸어서 탈 첫 열차로 안내한다.

**Architecture:** 라벨·자동 열차 계산은 `domain/departure.py`(순수 함수), 목록 문구·버튼은 `messages.py`, 목록 구성·고르기·탑승은 `engine.py`. 라벨은 `Ctx.paces`에 고정, 자동/고른 열차는 세션 `target_key` + `target_judgment`("auto" | "user")로 유지.

**Tech Stack:** Python 3.12, pytest(asyncio), 기존 FakeClock·FakeMessenger.

**Spec:** docs/superpowers/specs/2026-12-15-departure-choice-design.md

## Global Constraints

- 여유 규칙(TOLERANCE_S: tt 120 · median 90 · rt1 60 · rt2 30, margin 60)은 바꾸지 않는다.
- 빨리 걷기 = (walk_s + run_s) // 2.
- 3·2·1분 알림과 승강장 알림은 새 메시지(지금과 같은 문구).
- 환승 뒤(TRANSFERRING) 안내와 `countdown_buttons`는 그대로.
- 목록 문구는 설계 §1·§4 예시 그대로(아이콘 🚶 🚶‍♂️ 🏃 📍 ▫️, "· 자동", "안 고르면 HH:MM로 안내해요", "✅ HH:MM 열차로 안내할게요", "다음 열차 a · b").

## Review Focus

1. 고른 열차가 걷기 기준으로 못 탈 열차여도 봇이 다른 열차로 바꾸지 않는다 → Task 3 `test_picked_train_is_kept_even_if_unreachable_on_foot`.
2. 자동 열차는 처음 정한 뒤 시간이 지나도 바뀌지 않는다(시뮬레이션에서 08:23→08:28로 바뀌던 문제) → Task 3 `test_auto_train_is_fixed_until_it_departs`.
3. 걷는 시간이 지나면 라벨을 떼고, 그전엔 라벨이 바뀌지 않는다 → Task 3 `test_labels_fixed_then_removed_after_walk_time`.
4. [아직 안 탔어요] 뒤 목록이 새 메시지로 다시 온다 → Task 3 `test_unboard_sends_fresh_list`.
5. [탔어요]는 나간 시각과 상관없이 승강장 열차를 잡는다(12/15 역 근처 누름) → Task 4 `test_tap_right_after_go_picks_train_at_platform`.

---

### Task 1: 라벨과 자동 열차 (domain)

**Files:** Modify `src/commute_mate/domain/departure.py`, Test `tests/test_departure.py`

**Interfaces:** Produces `Pace(str, Enum)` = WALK "walk" · FAST "fast" · RUN "run" · NEAR "near"; `pace(left_home_at, walk_s, run_s, margin_s, train: TrainETA) -> Pace` ([나가요] 시각 기준 judge: 걷기로 CALM/HURRY → WALK, 빨리 걷기 시간으로 CALM/HURRY → FAST, RUN → RUN, 나머지 NEAR); `auto_train(labeled: list[tuple[TrainETA, Pace]]) -> TrainETA | None` (도착순 첫 WALK → FAST → RUN → 첫 열차). `plan_departure`·`SEVERITY` 삭제.

- [ ] 테스트: 걷기 480·뛰기 300·여유 60, tt 기준 열차들로 WALK/FAST/RUN/NEAR 경계, auto_train 우선순위, 빈 목록 None.
- [ ] 실패 확인 → 구현 → 통과 → 커밋.

### Task 2: 목록 문구와 버튼 (messages)

**Files:** Modify `src/commute_mate/messages.py`, Test `tests/test_messages.py`

**Interfaces:** Produces `DepartRow(time: int, delay: int, pace: str | None, auto: bool, key: str)`; `depart_list(left: int, station: str, rows, auto_time: int | None, fast_line: str | None) -> str`; `depart_picked(left: int, station: str, picked_time: int, nexts: list[int], fast_line) -> str`; `depart_buttons(sid, version, rows) -> list` (시각 버튼 `tg-<key>` + [탔어요] [오늘 그만]); `picked_buttons(sid, version) -> list` ([다른 열차] `repick` [탔어요] / [오늘 그만]). `countdown()`·`_HEAD`·`_HEAD_ARRIVED`·`TOO_LATE` 삭제.

- [ ] 테스트: 설계 §1 예시(오늘 08:15 목록)와 §4 고른 뒤 문구를 그대로 비교, 라벨 없는 줄 ▫️, 지연 +N분, 빠른 환승 줄.
- [ ] 실패 확인 → 구현 → 통과 → 커밋.

### Task 3: 출발 단계 엔진

**Files:** Modify `src/commute_mate/engine.py`, Test `tests/test_engine.py`, `tests/test_change.py`

**Interfaces:** Consumes Task 1·2. `Ctx.paces: dict[str, Pace]`(열차 key → 고정 라벨); `AUTO_TARGET = "auto"`; 콜백 `tg-<key>`(버전 확인) · `repick`.

- [ ] 테스트(Review Focus 1~4 포함): 아침 흐름(목록 → 자동 열차 카운트다운 → 자동 탑승), 고르기 후 목록 고쳐 쓰기와 그 열차로 카운트다운·탑승·질문 없음, [다른 열차]로 목록 복귀, GPT `target`이 걷기로 못 탈 열차도 받음(TOO_LATE 없음).
- [ ] `_tick_departing` 다시 쓰기: 목표 출발 → 자동 탑승(고른 열차면 묻지 않음) / 목표 없으면 자동 열차 정해 저장 / 목록 보내기·고쳐 쓰기 / 승강장 알림 / 카운트다운.
- [ ] 기존 판정 문구 기대 테스트를 새 목록 기대로 바꾼다.
- [ ] 통과 → 커밋.

### Task 4: [탔어요]

**Files:** Modify `src/commute_mate/engine.py` (`_tap_board`), Test `tests/test_engine.py`

- [ ] 테스트: Review Focus 5 — 08:15:20 [나가요] 직후 08:19:2x에 [탔어요] → 6078 같은 승강장 열차.
- [ ] `reachable` 제한을 없애고 설계 §6 순서로.
- [ ] 전체 테스트 → 커밋.

### Task 5: 문서

- [ ] PLAN §5.5·감사표, README, 업무 노트. 커밋.
