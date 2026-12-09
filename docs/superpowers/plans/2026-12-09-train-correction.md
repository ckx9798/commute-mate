# 출근 중 정정과 Hermes 쓰기 도구 구현 계획

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 출근 중 탄 열차·목표 열차·출발 시각을 버튼과 Hermes(말)로 고칠 수 있게 하고, 엔진이 애매한 탑승은 묻게 하며, 12/9 아침의 열차 판정 버그 두 개를 고친다.

**Architecture:** 모든 정정 규칙은 `Engine.change()` 한 곳에 둔다. 버튼(on_callback)과 Hermes 도구(`commute_change`)는 이 함수를 부른다. 알림 시각의 계산과 발송은 계속 엔진의 틱이 맡는다. 정정은 세션 값만 바꾸고 직전 세션을 `undo`에 남긴다. Hermes 도구는 게이트웨이의 다른 스레드에서 불리므로, 플러그인이 잡아 둔 게이트웨이 루프로 코루틴을 넘겨(`run_coroutine_threadsafe`) 엔진을 부른다.

**Tech Stack:** Python 3.12+(Hermes 환경 3.14), python-telegram-bot 21.x(로컬)·22.8(Hermes), SQLite, pytest(asyncio auto), Hermes Agent 플러그인 API(`register_tool`, `register_hook("pre_llm_call")`, `gateway.session_context.get_session_env`)

**Spec:** [docs/superpowers/specs/2026-12-09-train-correction-design.md](../specs/2026-12-09-train-correction-design.md)

## Global Constraints

- 알림 시각의 계산과 발송은 엔진 틱만 한다. 정정은 세션 값만 바꾼다.
- 버튼 데이터 형식은 `v1:{sid}:{ver}:{action}`이다. action에는 `:`를 쓰지 않고, 전체 길이는 64바이트 이하다.
- 모든 사용자 문구와 버튼은 `messages.py`에만 둔다. `messages.py`는 `engine`을 import하지 않는다(순환 import 방지). `TrainChoice`는 속성 이름(`key`, `train_no`, `board_at`, `delay`, `status`)으로만 다룬다. `STATE_KO`는 `tools.py`에서 `messages.py`로 옮기고, `tools.py`는 그것을 가져다 쓴다.
- 버전이 바뀐 뒤 지난 버튼(`pk-*`, `unboard`, `undo`, `other`, `next`, `ack`)을 누르면 `M.STALE`을 돌려주고 상태를 바꾸지 않는다.
- 정정할 때 버전이 바뀌면 `quiet_before = now`를 둔다. 그 버전에서 예정 시각이 `quiet_before`보다 이른 알림 슬롯은 보내지 않고 만료한다. 설계 §5.3 "되돌린 뒤 이미 시각이 지난 알림은 다시 보내지 않는다"를 따른다.
- 도구는 부른 사람 자신의 출근만 읽고 바꾼다. 텔레그램 채팅이 허용 목록 밖이면 거절한다. CLI처럼 채팅이 없는 곳에서는 소유자(`PluginConfig.owner`)로 본다.
- 친구 문장이 LLM에 닿지 않는 지금의 경계는 바꾸지 않는다.
- `datetime.now()`를 tz 없이 쓰지 않는다(`tests/test_lint.py`).
- 검증 명령: `.venv/bin/python -m pytest -q`. 지금은 240개 통과이고, 끝날 때도 전부 통과해야 한다.
- 한 번에 머지한다. 자동 테스트와 이 맥의 진짜 Hermes 시험(Task 9)을 모두 통과한 뒤 푸시와 머지 승인을 받는다. 07:30~09:30에는 배포와 재시작을 하지 않는다.

## Review Focus

1. 환승 경로의 2구간에서 정정할 때: 2구간 탑승 중 [아직 안 탔어요]를 누르면 환승 안내로 돌아가고, 목록에는 2구간 호선 열차가 나와야 한다. → Task 4 `test_unboard_on_second_leg_returns_to_transfer`
2. 정정 뒤 이전 메시지의 버튼을 누를 때: `M.STALE`을 돌려주고 상태는 그대로여야 한다. → Task 4 `test_stale_pick_after_change`
3. 되돌리기 직후: 이미 보낸 하차 1차 알림이 다시 오지 않아야 한다. → Task 3 `test_past_alerts_not_resent_after_undo`
4. Hermes 도구가 게이트웨이 루프 스레드에서 직접 불릴 때: 교착되지 않고 바로 오류를 돌려줘야 한다. → Task 7 `test_call_from_loop_thread_refuses`
5. 세션이 없거나 끝난 날 "앞 열차 탔어"라고 말할 때: 상태는 그대로 두고 이유를 담은 실패를 돌려줘야 한다. → Task 3 `test_change_without_session_fails_politely`

---

## 파일 구조

| 파일 | 맡은 일 |
|---|---|
| `src/commute_mate/domain/session.py` | 새 세션 칸(`undo`, `quiet_before`, `depart_at`), `Ev.UNBOARD`, `snapshot`/`restore` |
| `src/commute_mate/engine.py` | B1·B2 수정, 탔을 법한 열차 판정(`_plausible`), 정정 API(`train_choices`, `change`, `status_context`, `reset_today`), 버튼 처리, 출발 시각 덮어쓰기 |
| `src/commute_mate/messages.py` | 새 문구와 버튼(`choose`, `changed`, `undo_buttons` 등), `STATE_KO` 이동 |
| `src/commute_mate/store.py` | `delete_session` |
| `src/commute_mate/tools.py` | 부른 사람 기준 조회, `commute_change` 도구 |
| `src/commute_mate/hermes.py` | 루프 다리(`call`), 부른 채팅 판별(`caller_chat`), `pre_llm_call` 훅, 도구 등록 |
| `hermes-plugin/plugin.yaml` | provides_tools, provides_hooks |
| `tests/test_change.py` (새 파일) | 정정 API 테스트 |
| `tests/test_engine.py`, `test_session.py`, `test_store.py`, `test_hermes.py`, `test_tools.py`, `test_messages.py` | 각 Task의 테스트 |
| `PLAN.md`, `TODOS.md`, `README.md`, `docs/windows-server.md`(새 파일), `pyproject.toml` | 문서와 설정 (Task 8) |

테스트 세계(tests/test_engine.py)에서 쓸 값:
- 열차 `21ii`는 신도림(`0234`)에 08:00 + 4분×i에 도착하고 30초 서 있다. 2102는 08:08:00 도착·08:08:30 출발, 2103은 08:12/08:12:30, 2104는 08:16/08:16:30, 2105는 08:20/08:20:30이다.
- 신림(`0230`) 도착은 승차역 도착 + 8분이다.
- ROUTE의 walk_s는 480, run_s는 300이다.
- `pos.fail = True`이면 실시간 정보가 없어 시간표 기준(basis `tt`, 허용 오차 120초)으로 계산한다.

---

### Task 1: 열차 판정 버그 두 개 (B1, B2)

**Files:**
- Modify: `src/commute_mate/engine.py` (`_earlier_departed` 348-353, `_tap_board` 543-583)
- Test: `tests/test_engine.py` (끝에 추가)

**Interfaces:**
- Produces: `Engine._reach(self, ctx: Ctx, c: Candidate, floor: int, now: int) -> bool`. Task 4의 `_plausible`이 쓴다.

- [ ] **Step 1: 실패하는 테스트 두 개 쓰기**

```python
async def test_tap_on_delayed_earlier_train_without_realtime(env):
    # B2: 08:05 나가요, 뛰면 08:10 도착. 2102(예정 출발 08:08:30)가 지연돼 08:09:50에 승강장에 있었다
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await eng.tick()
    clock.set(kst(2026, 12, 9, 8, 9, 50))
    await eng.on_text(USER, "탔어요")
    assert session(store).train_key.startswith("2102@")


async def test_late_tap_never_picks_train_not_yet_arrived(env):
    # B1: 08:14:30에 누름. 목표 2104는 08:16에야 온다. 탄 열차는 막 떠난 2103
    eng, store, msgr, clock, pos = env
    pos.fail = True
    clock.set(kst(2026, 12, 9, 8, 5))
    await eng.on_text(USER, "나가요")
    await eng.tick()
    clock.set(kst(2026, 12, 9, 8, 14, 30))
    await eng.on_text(USER, "탔어요")
    assert session(store).train_key.startswith("2103@")
```

- [ ] **Step 2: 실패 확인**

Run: `.venv/bin/python -m pytest tests/test_engine.py -k "delayed_earlier or not_yet_arrived" -v`
Expected: 두 테스트 모두 FAIL. 실제 `train_key`가 `2104@…`로 나온다.

- [ ] **Step 3: 고치기**
  - `_reach`: `self._dep_exp(ctx, c, now) + TOLERANCE_S.get(basis, 120) >= floor`가 참이면 `True`다. basis는 `self._delay(ctx, c, now)[1]`이고, `TOLERANCE_S`는 `domain/departure.py`에서 가져온다.
  - `_tap_board`의 `reachable`과 `_earlier_departed`의 하한 비교를 `_reach`로 바꾼다.
  - `_tap_board` 3단계: 목표 열차는 `now >= self._board_exp(ctx, held, now) - 60`일 때만 고른다.

- [ ] **Step 4: 통과 확인**

Run: `.venv/bin/python -m pytest -q`
Expected: 전부 PASS. 기존 테스트가 깨지면 하한이 바뀐 탓인지 확인하고, 설계와 맞는 쪽으로 기대값을 고친다.

- [ ] **Step 5: 커밋**

```bash
git add src/commute_mate/engine.py tests/test_engine.py
git commit -m "fix: 지연된 이전 열차를 후보에서 빼지 않고, 아직 안 온 목표 열차를 탄 열차로 고르지 않게 (B1, B2)"
```

---

### Task 2: 세션 모델 (UNBOARD, undo, quiet_before, depart_at)

**Files:**
- Modify: `src/commute_mate/domain/session.py`
- Test: `tests/test_session.py`, `tests/test_store.py`

**Interfaces:**
- Produces:
  - `Session` 새 칸. 기존 DB 행에는 이 칸이 없으므로 모두 기본값 `None`이다.
    - `undo: str | None = None`: 직전 세션의 JSON
    - `quiet_before: int | None = None`: 운행일 초
    - `depart_at: int | None = None`: 오늘만 바꾼 출발 시각, 운행일 초
  - `Ev.UNBOARD`
    - RIDING·ALIGHTING에서만 바뀐다.
    - leg 0이면 DEPARTING, leg 1이면 TRANSFERRING으로 간다. `xfer_at`은 그대로 둔다.
    - 함께 바꾸는 값: `version + 1`, `train_key`, `target_key`, `target_judgment`, `board_mode`, `earlier_key`, `countdown_msg_id`를 모두 `None`, `judge_seq = 0`, `acked = False`
  - `snapshot(s: Session) -> str`: `id`와 `undo`를 뺀 JSON
  - `restore(cur: Session, snap: str) -> Session`
    - 스냅숏 값에 `id = cur.id`, `version = cur.version + 1`, `undo = None`을 넣는다.
    - CANCELLED에서도 동작한다. `apply`의 TERMINAL 규칙은 그대로 둔다.

- [ ] **Step 1: 실패하는 테스트**
  - `test_unboard_first_leg_back_to_departing`: RIDING(leg 0, version 2)에 UNBOARD → DEPARTING, version 3, train_key None
  - `test_unboard_second_leg_back_to_transferring`: RIDING(leg 1, xfer_at 30000) → TRANSFERRING, xfer_at 30000
  - `test_unboard_ignored_when_departing`: DEPARTING에 UNBOARD → `changed is False`
  - `test_restore_leaves_cancelled_and_bumps_version`: RIDING(v1) 스냅숏 → CANCELLED(v1) → restore → RIDING, v2, undo None
  - `test_store_loads_rows_without_new_fields` (test_store.py): 새 칸이 없는 JSON을 sessions에 직접 넣은 뒤 `get_session` → `undo is None and depart_at is None`

- [ ] **Step 2: 실패 확인**

Run: `.venv/bin/python -m pytest tests/test_session.py tests/test_store.py -v`
Expected: 새 테스트가 FAIL(AttributeError 또는 ImportError)

- [ ] **Step 3: 구현** (위 Interfaces 그대로)

- [ ] **Step 4: 통과 확인**: `.venv/bin/python -m pytest -q`가 전부 PASS

- [ ] **Step 5: 커밋** `feat: 세션에 되돌리기·조용히 할 시각·오늘 출발 시각, 탑승 풀기 전이`

---

### Task 3: 정정 API (`train_choices`, `change`, 되돌리기)

**Files:**
- Modify: `src/commute_mate/engine.py`(정정 절), `src/commute_mate/messages.py`
- Create: `tests/test_change.py` (`from tests.test_engine import env, kst, session, cb_for, USER, …`)

**Interfaces:**
- Consumes: Task 2의 `snapshot`, `restore`, `Ev.UNBOARD`, `quiet_before`
- Produces (engine.py):

```python
@dataclass(frozen=True)
class TrainChoice:
    key: str          # Candidate.key "열차번호@승차역출발초"
    train_no: str
    board_at: int     # 승차역 예상 도착(운행일 초) = _board_exp
    delay: int        # 초
    status: str       # "departed" | "platform" | "coming"

@dataclass(frozen=True)
class ChangeResult:
    ok: bool
    text: str                                # 사용자에게 보낸 확인 문구, 또는 실패 이유
    choices: tuple[TrainChoice, ...] = ()    # 열차를 풀지 못했을 때 후보

CHANGE_ACTIONS = ("boarded", "target", "not_boarded", "depart_time", "stop", "skip", "undo")

async def train_choices(self, chat: int) -> list[TrainChoice]
async def change(self, chat: int, action: str, train: str | None = None, time: str | None = None) -> ChangeResult
```

- 규칙:
  - **`train_choices`**: 지금 구간(`_session_leg`)의 Ctx에서 고른다. 떠난 지 600초 안의 열차 중 마지막 2대 + 승강장 열차(도착 60초 전부터 출발 90초 뒤까지) + 아직 안 온 첫 열차 1대를 승차 시각 순으로 돌려준다.
  - **열차 풀기** (`train`)
    - 정확한 key이면 그대로 쓴다.
    - `"prev"`/`"next"`는 지금 열차(탑승 중이면 train_key, 아니면 target_key)의 바로 앞/뒤 후보다.
    - `"H:MM"`/`"HH:MM"`은 `board_at` 또는 key의 시간표 시각과 120초 안에서 가장 가까운 후보다.
    - 풀지 못하면 `ChangeResult(False, M.WHICH_TRAIN, choices=…)`를 돌려준다.
  - 모든 action은 chat 잠금 안에서 실행한다. 바꾸기 직전 세션을 `undo=snapshot(prev)`에 넣는다. 버전을 올리는 정정은 `quiet_before = now`를 둔다. 바꾼 뒤 한 번 틱을 돌린다.
  - **`boarded`**
    - DEPARTING·TRANSFERRING·EXPIRED·SKIPPED이면 탑승(`Ev.BOARD`)이다.
    - RIDING·ALIGHTING이면 열차 변경(`Ev.NEXT_BOARDED`)이다.
    - 확인 메시지는 **하나만** 보낸다. 문구는 `M.changed_train(board_time, alight, eta)`이고, 버튼은 `M.undo_buttons` + [다른 열차 탔어요]다. 이때 `_board`의 탑승 메시지는 보내지 않는다.
  - **`target`**: DEPARTING·TRANSFERRING에서만 된다(`Ev.RETARGET`). 확인 문구는 `M.changed_target(board_time)`다.
  - **`not_boarded`**: `Ev.UNBOARD`. 확인 문구는 `M.UNBOARDED`다.
  - **`stop`**: 진행 중인 상태에서 `Ev.CANCEL`. 확인 문구는 `M.CANCELLED`이고 되돌리기 버튼을 단다.
  - **`skip`**: 세션이 없으면 만든 뒤, PINGED·DEPARTING에서 `Ev.SKIP`. 확인 문구는 `M.SKIPPED`이고 되돌리기 버튼을 단다.
  - **`undo`**: `s.undo`가 있으면 `restore`하고, `quiet_before = now`를 둔 뒤 `M.UNDONE`을 보낸다. 없으면 `ChangeResult(False, M.NOTHING_TO_UNDO)`.
  - **세션이 없거나 DONE**이면 `ChangeResult(False, M.NO_SESSION)`. 단 `skip`과 `depart_time`은 예외다.
  - **알림 슬롯**: `_tick_riding`과 `_tick_departing`에서 슬롯의 `at < s.quiet_before`이면 만료 목록으로 보낸다.
- 문구 (messages.py, 그대로):
  - `WHICH_TRAIN = "어느 열차인지 모르겠어요. 아래 열차 중에서 골라 주세요."`
  - `NO_SESSION = "아직 오늘 출근을 시작하지 않았어요. [나가요]를 누르면 시작해요."`
  - `NOTHING_TO_UNDO = "되돌릴 것이 없어요."`
  - `UNDONE = "↩️ 되돌렸어요."`
  - `UNBOARDED = "✅ 아직 안 타신 걸로 바꿨어요. 탈 열차를 다시 안내할게요."`
  - `changed_train(...) -> "✅ {HH:MM} 열차로 바꿨어요 · {하차역} {HH:MM} 도착 예정"`
  - `changed_target(t) -> "✅ {HH:MM} 열차를 타는 걸로 바꿨어요"`
  - `undo_buttons(sid, ver) -> [[("되돌리기", cb(sid, ver, "undo"))]]`

- [ ] **Step 1: 실패하는 테스트 (tests/test_change.py)**
  - 공통 준비 `riding_2103(env)`: `pos.fail = True`, 08:05 나가요 → tick → 08:12:20 탔어요 → train 2103
  - `test_change_boarded_to_earlier_train_while_riding`
    - `r = await eng.change(USER, "boarded", "08:08")`
    - `r.ok`, train_key가 `2102@`로 시작, version이 1 늘어남
    - 마지막 메시지가 `"✅ 08:08 열차로 바꿨어요"`로 시작하고 `":undo"` 버튼이 있음
  - `test_change_prev_and_next_are_relative`: `"prev"` → 2102, 이어서 `"next"` → 2103
  - `test_unknown_train_returns_choices`
    - `change(USER, "boarded", "07:00")`
    - `ok is False`, `text == M.WHICH_TRAIN`, choices 키에 `2103@…` 포함, train_key는 그대로
  - `test_undo_restores_previous_train_only_once`
    - 2102로 바꾼 뒤 `"undo"` → 2103
    - 다시 `"undo"` → `ok is False`, `M.NOTHING_TO_UNDO`
  - `test_stop_then_undo_resumes_alerts`
    - `"stop"` → CANCELLED
    - `"undo"` → RIDING
    - `run_until(… 8:21)` 뒤 `"🔔 곧 신림"`으로 시작하는 메시지가 1개 이상
  - `test_not_boarded_returns_to_countdown`
    - `"not_boarded"` → DEPARTING, `train_key is None`
    - tick 뒤 `"열차까지"`가 든 새 메시지가 감
  - `test_target_change_before_boarding`
    - 08:05 나가요 → tick (목표 2104) → `change(USER, "target", "next")`
    - target_key가 `2105@`로 시작
  - `test_change_without_session_fails_politely` (Review Focus 5)
    - 07:50, 세션 없음 → `change(USER, "boarded", "08:08")`
    - `ok is False`, `M.NO_SESSION`, `store.get_session(...) is None`
  - `test_past_alerts_not_resent_after_undo` (Review Focus 3)
    - 2103 탑승 → `run_until(8:15:00)`: 2103 하차 1차(08:14:30)가 감
    - `change("boarded", "next")`로 2104 → 08:15:30 `"undo"`로 2103
    - `run_until(8:18)` 뒤 `"🔔 곧 신림"`으로 시작하는 메시지가 정확히 1개

- [ ] **Step 2: 실패 확인**: `.venv/bin/python -m pytest tests/test_change.py -v`가 모두 FAIL(`change` 없음)

- [ ] **Step 3: 구현** (규칙과 문구 그대로. `depart_time`은 Task 5에서 한다. 여기서는 `ChangeResult(False, "아직 지원하지 않아요")`로 둔다)

- [ ] **Step 4: 통과 확인**: `.venv/bin/python -m pytest -q`가 전부 PASS

- [ ] **Step 5: 커밋** `feat: 정정 API (탄 열차·목표 열차·아직 안 탔음·그만·쉼·되돌리기)`

---

### Task 4: 애매하면 묻기와 버튼

**Files:**
- Modify: `src/commute_mate/engine.py` (`_board`, `_tap_board`, `_tick_departing`, `_tick_transferring`, `on_callback`, `_action`, `claims_callback`는 그대로), `src/commute_mate/messages.py`
- Test: `tests/test_engine.py`(기존 테스트 기대값 수정 + 추가), `tests/test_messages.py`

**Interfaces:**
- Consumes: Task 1 `_reach`, Task 3 `train_choices`, `change`, `TrainChoice`
- Produces:
  - `Engine._plausible(self, ctx, s, now, held: Candidate | None) -> list[Candidate]`
  - 메시지 함수
    - `M.choose(sid, ver, choices: list[TrainChoice]) -> tuple[str, list]`
    - `M.choice_label(c: TrainChoice) -> str`
    - `M.boarded_buttons(sid, ver)`
    - `M.countdown_buttons(sid, ver)`
  - 버튼 action: `other`, `pk-<key>`, `unboard`, `undo`, `cancel`
- 규칙:
  - **탔을 법한 열차 (`[탔어요]`)**: 아래를 모두 만족하는 후보다. `TAP_LOOKBACK_S = 180`
    - `_reach`로 하한을 넘음
    - `board_exp - 60 <= now`
    - 아직 안 떠났거나, `dep_exp + 허용오차 >= now - TAP_LOOKBACK_S`
  - **탔을 법한 열차 (자동 탑승)**: 목표 열차 + `_earlier_departed`에 해당하는 모든 이전 열차. 하한은 `_reach`로 본다.
  - **묻는 조건**: 탔을 법한 열차가 2대 이상이면, 가장 그럴듯한 열차로 먼저 `_board`를 한 뒤 묻는 메시지를 보낸다(kind `"choose"`, seq 1, 그 버전).
    - 가장 그럴듯한 열차는 기존 `_tap_board` 순서로 고른 열차이고, 자동 탑승이면 목표 열차다.
    - 묻는 메시지는 `M.choose`이고, 버튼은 최대 4대(늦은 열차 우선)의 `pk-<key>`와 [아직 안 탔어요](`unboard`)다.
  - **1대 이하면 묻지 않는다.** 탑승 메시지의 "뛰어서 … [이전 열차 탔어요]" 줄과 `prevb`/`nextb` 버튼은 없앤다.
  - **버튼 배치**
    - `boarded_buttons`: `[[("다른 열차 탔어요", other)], [("오늘 그만", cancel)]]`
    - `countdown_buttons`: `[[("탔어요", board), ("다음 열차 탈게요", next)], [("오늘 그만", cancel)]]`. 환승 안내도 이 버튼을 쓴다.
  - **버튼 처리**
    - `other` → `train_choices`로 `M.choose`를 바로 보낸다. 사용자가 누른 것이므로 outbox를 쓰지 않는다.
    - `pk-<key>` → `change(chat, "boarded", key)`
    - `unboard` → `change(chat, "not_boarded")`
    - `undo` → `change(chat, "undo")`
    - `cancel` → `change(chat, "stop")`
    - 버전을 확인하는 action은 `pk-*`, `unboard`, `undo`, `other`, `next`, `ack`다.
  - **문구**
    - `CHOOSE_HEAD = "🤔 어느 열차 타셨어요?"`
    - `choice_label`: 지연이 60초 이상이면 `"08:08 (3분 늦음)"`, 아니면 `"08:08"`
    - 버튼 이름: `"아직 안 탔어요"`, `"다른 열차 탔어요"`, `"오늘 그만"`

- [ ] **Step 1: 실패하는 테스트**
  - `test_tap_with_two_plausible_trains_asks` (12/9 아침 재현)
    - pos.fail, 08:05 나가요, 08:12:00 탔어요
    - 가장 그럴듯한 열차로 2103 탑승
    - `"🤔 어느 열차 타셨어요?"` 메시지의 버튼 글자에 `"08:08"`, `"08:12"`, `"아직 안 탔어요"`가 있음
    - 08:08 버튼을 누르면 train_key가 `2102@`로 시작하고 version이 1 늘어남
  - `test_auto_board_asks_when_earlier_train_possible`
    - `test_full_morning_without_realtime` 흐름에서 08:17:45 자동 탑승 2104
    - 묻는 메시지 버튼에 `"08:08"`, `"08:12"`, `"08:16"`이 있음
  - Task 1의 두 테스트에 덧붙임: 묻는 메시지가 없음(`not any("어느 열차" in t for t in msgr.texts(USER))`)
  - `test_other_button_lists_choices_and_unboard`
    - 탑승 뒤 `other` → 묻는 메시지 → `unboard` → DEPARTING
  - `test_cancel_button_on_countdown_then_undo`
    - 카운트다운 메시지에 `cancel` 버튼이 있음
    - 누르면 CANCELLED, 되돌리기를 누르면 DEPARTING
  - `test_stale_pick_after_change` (Review Focus 2)
    - 묻는 메시지의 `pk` 하나로 바꾼 뒤, 같은 메시지의 다른 `pk`를 누름
    - `M.STALE`을 돌려주고 train_key는 그대로
  - `test_unboard_on_second_leg_returns_to_transfer` (Review Focus 1)
    - `xenv`에서 2구간 탑승 뒤 `unboard` → TRANSFERRING
    - `other` 목록의 key가 신림선 열차(`40`으로 시작)
  - 기존 테스트 수정
    - `test_full_morning_without_realtime`: `"이전 열차 탔어요"` 단언을 묻는 메시지 단언으로 바꿈
    - `test_next_boarded_switches_train`: `pk` 버튼으로 다시 씀
    - `test_tap_when_earlier_run_train_at_platform_picks_that_train`: 2103 탑승은 그대로. `cb_for(msgr, "nextb")` 대신 `other` 버튼 확인
  - test_messages.py
    - `choice_label` 두 경우
    - `boarded_buttons`에 `prevb`/`nextb`가 없음
    - 모든 버튼 데이터가 64바이트 이하

- [ ] **Step 2: 실패 확인**: `.venv/bin/python -m pytest tests/test_engine.py tests/test_messages.py -v`에서 새 테스트와 수정한 테스트가 FAIL

- [ ] **Step 3: 구현** (규칙 그대로)

- [ ] **Step 4: 통과 확인**: `.venv/bin/python -m pytest -q`가 전부 PASS

- [ ] **Step 5: 커밋** `feat: 탔을 법한 열차가 둘 이상이면 묻기, [다른 열차 탔어요]·[오늘 그만]·[되돌리기] 버튼`

---

### Task 5: 오늘 출발 시각 바꾸기

**Files:**
- Modify: `src/commute_mate/engine.py` (`minute_check`, `change`의 `depart_time`), `src/commute_mate/messages.py`
- Test: `tests/test_change.py`

**Interfaces:**
- Consumes: Task 2 `depart_at`, Task 3 `change`
- 규칙:
  - **언제 되는가**: 세션이 없거나 PINGED·SKIPPED·EXPIRED일 때만 된다. 출근일(`_commute_day`)이 아니면 `ChangeResult(False, M.NOT_COMMUTE_DAY)`.
  - **입력과 검증**: `time`은 `"H:MM"` 또는 `"HH:MM"`이다. 새 출발 + 1800초가 지금보다 이르면 `M.TIME_PASSED`.
  - **바뀌는 값**
    - 세션이 없으면 `get_or_create_session`으로 만든다. 상태는 PINGED가 된다.
    - `depart_at`을 둔다.
    - `version + 1`을 해서 출근 알림, 재질문, 만료가 새 시각으로 다시 계산되게 한다.
    - SKIPPED·EXPIRED였으면 PINGED로 되살린다.
    - 되돌리기용 `undo`를 남긴다.
  - **이미 나간 뒤**(DEPARTING 이후)면 `ChangeResult(False, M.ALREADY_LEFT)`.
  - `minute_check`는 출발 시각으로 `s.depart_at`이 있으면 그것을 쓴다. 출근 알림 창, 재질문(+300초), 만료(+3600초)가 모두 그 값을 따른다.
- 문구
  - `NOT_COMMUTE_DAY = "오늘은 등록한 출근 요일이 아니에요."`
  - `TIME_PASSED = "이미 지난 시각이에요."`
  - `ALREADY_LEFT = "이미 나가셨어요. 탈 열차를 바꾸려면 '다음 열차 탈게'라고 말해 주세요."`
  - `changed_depart(dep) -> "✅ 오늘 출발을 {HH:MM}으로 바꿨어요. {HH:MM - 15분}에 알려 드릴게요"`. 버튼은 되돌리기다.

- [ ] **Step 1: 실패하는 테스트**
  - `test_depart_time_moves_today_ping`
    - 07:50 `change(USER, "depart_time", time="09:00")`
    - `run_until(8:44:45)` 동안 `"곧 출근 시간"`이 0개
    - `run_until(8:45:30)` 뒤 1개
  - `test_depart_time_after_ping_pings_again`
    - 07:55에 원래 출근 알림이 감
    - 08:00에 `"08:40"`으로 바꿈
    - 08:25:30까지 출근 알림이 2개(옛 것 1 + 새 것 1)
  - `test_depart_time_after_go_is_refused`: 나가요 뒤 → `ok is False`, `M.ALREADY_LEFT`
  - `test_depart_time_undo_restores_route_time`: 바꾼 뒤 undo → `depart_at is None`

- [ ] **Step 2: 실패 확인**: `.venv/bin/python -m pytest tests/test_change.py -k depart -v`가 FAIL

- [ ] **Step 3: 구현**

- [ ] **Step 4: 통과 확인**: `.venv/bin/python -m pytest -q`가 PASS

- [ ] **Step 5: 커밋** `feat: 오늘만 출발 시각 바꾸기 ([나가요] 전)`

---

### Task 6: `/cmreset`

**Files:**
- Modify: `src/commute_mate/store.py`, `src/commute_mate/engine.py` (`on_text`, `claims_text`, `reset_today`)
- Test: `tests/test_engine.py`, `tests/test_hermes.py` (claims 매개변수)

**Interfaces:**
- Produces:
  - `Store.delete_session(self, sid: int) -> None`: sessions, outbox, events에서 그 세션을 지운다.
  - `async Engine.reset_today(self, chat: int) -> None`: 오늘 세션을 지우고 그 chat의 Ctx 캐시를 버린다.
- 규칙
  - `"/cmreset"`은 `chat == cfg.dev_chat_id`일 때만 처리한다. 답은 `M.RESET = "오늘 세션을 지웠어요. [나가요]부터 다시 시험할 수 있어요."`
  - `claims_text`도 개발자에게만 `True`다.

- [ ] **Step 1: 실패하는 테스트**
  - `test_cmreset_lets_dev_start_again`
    - `EngineConfig(allowed={USER, DEV}, dev_chat_id=DEV)`, DEV에도 ROUTE를 저장
    - DEV 나가요 → 취소(`change "stop"`) → `/cmreset` → 세션 None → 나가요 → DEPARTING
  - `test_cmreset_ignored_for_non_dev`: USER의 `/cmreset` → 세션 그대로, 답은 `M.HELP`
  - test_hermes.py `test_claims_text`에 `(DEV, "/cmreset", True)`, `(USER, "/cmreset", False)` 추가

- [ ] **Step 2~4: 실패 확인 → 구현 → `.venv/bin/python -m pytest -q` PASS**

- [ ] **Step 5: 커밋** `feat: 개발자용 /cmreset (오늘 세션 지우고 다시 시험)`

---

### Task 7: Hermes 플러그인 — 루프 다리, 부른 사람 기준 도구, `commute_change`, `pre_llm_call`

**Files:**
- Modify: `src/commute_mate/hermes.py`, `src/commute_mate/tools.py`, `src/commute_mate/engine.py` (`status_context`), `src/commute_mate/messages.py` (`STATE_KO` 이동, `status_context` 문구), `hermes-plugin/plugin.yaml`
- Test: `tests/test_hermes.py`, `tests/test_tools.py`, `tests/test_change.py`

**Interfaces:**
- Consumes: Task 3 `change`, `train_choices`, `ChangeResult`, `CHANGE_ACTIONS`
- Produces:
  - `CommutePlugin.call(self, make: Callable[[], Awaitable[T]], timeout: float = 20.0) -> T`
    - 루프는 `_start_loops`/`on_text`/`on_callback`에서 `self.loop`와 그 스레드 id로 잡아 둔다.
    - 루프나 엔진이 없으면 `RuntimeError`를 낸다.
    - 루프 스레드 안에서 불리면 바로 `RuntimeError`를 낸다(교착 방지).
    - 그 밖에는 `asyncio.run_coroutine_threadsafe(make(), loop).result(timeout)`로 실행한다.
  - `caller_chat(cfg: PluginConfig, env: Callable[[str], str]) -> int | None`
    - `HERMES_SESSION_PLATFORM`이 `"telegram"`이면 `int(HERMES_SESSION_CHAT_ID)`이 허용 목록 안일 때 그 값, 아니면 `None`이다.
    - 플랫폼이 `""`·`"cli"`·`"local"`·`"desktop"`·`"tui"`이면 `cfg.owner`다.
    - 그 밖은 `None`이다.
    - 기본 env는 `gateway.session_context.get_session_env`이고, import가 안 되면 `os.environ.get`이다.
  - `CommuteTools(db_path: str, chat_of: Callable[[], int | None], clock=None, change: Callable[[int, dict], dict] | None = None)`
    - 조회 도구 3개는 `chat_of()`가 `None`이면 `{"error": "이 대화에서는 출근 정보를 다룰 수 없어요"}`를 돌려준다.
    - 새 핸들러 `commute_change(args, **_) -> str`
  - `SCHEMAS["commute_change"]`
    - parameters: `action`(enum `CHANGE_ACTIONS`, required), `train`(string: 승차역 시각 "08:41", "prev", "next", 또는 후보 key), `time`(string "HH:MM", depart_time용)
    - description에 넣을 내용: 언제 쓰는지(사용자가 탄 열차·탈 열차·오늘 출발·그만/쉼·되돌리기를 말할 때), "결과는 봇이 버튼과 함께 따로 보내니 너의 답은 한 줄로", 실패하면 choices를 보여 주고 사용자에게 고르게 할 것
  - `register_tools(ctx, cfg, plugin: CommutePlugin | None = None) -> list[str]`: plugin이 있을 때만 `commute_change`를 등록한다.
  - `CommutePlugin.pre_llm_call(self, platform: str = "", sender_id: str = "", **_) -> dict | None`
    - 텔레그램이 아니거나 허용 목록 밖이면 `None`이다.
    - `self.call(lambda: engine.status_context(chat), timeout=5)`의 결과를 `{"context": text}`로 돌려준다. 결과가 None이거나 예외가 나면 `None`이다.
  - `async Engine.status_context(self, chat: int) -> str | None`
    - 오늘 세션이 LIVE가 아니면 `None`이다.
    - LIVE이면 `M.status_context(now, state_ko, target, boarded, eta, alight, choices)`를 돌려준다. 문구 예:
      ```
      [출근 메이트 · 지금 08:12] 열차를 타고 가는 중
      탄 열차: 08:12 (2103호) → 신림 08:19 도착 예정
      주변 열차: 08:08 떠남(+3분) · 08:12 승강장 · 08:16 곧 옴
      열차나 출발을 바꾸려면 commute_change 도구를 쓰세요. 결과는 봇이 따로 보내니 답은 한 줄로 하세요.
      ```
  - `register(ctx)`에서 `ctx.register_hook("pre_llm_call", _PLUGIN.pre_llm_call)`과 `register_tools(ctx, cfg, _PLUGIN)`을 부른다.
  - `plugin.yaml`: `version: 0.2.0`, `provides_tools: [commute_route, commute_today, commute_history, commute_change]`, `provides_hooks: [pre_llm_call]`
  - 도구가 돌려줄 결과 JSON: `{"ok": bool, "result": text, "choices": [{"time": "08:08", "train_no": "2102", "status": "departed", "delay_min": 3}]}`

- [ ] **Step 1: 실패하는 테스트**
  - `test_caller_chat`: telegram 허용 → id, telegram 낯선 사람 → None, cli → owner, discord → None
  - `test_call_runs_on_loop_thread`
    - 별도 스레드에서 `loop.run_forever()`를 돌리고 `plugin.loop`를 지정
    - `plugin.call(lambda: coro())`가 값을 돌려주고, coro 안의 스레드 id가 루프 스레드
  - `test_call_from_loop_thread_refuses` (Review Focus 4): 루프 안의 코루틴에서 `plugin.call` → `RuntimeError`
  - `test_change_tool_rejects_stranger`: `chat_of=lambda: None` → `"error"` 키
  - `test_change_tool_returns_result_json`
    - 가짜 `change=lambda chat, args: {"ok": True, "result": "✅", "choices": []}`
    - 문자열이 돌아오고, JSON의 `ok`가 True
  - `test_register_tools_with_plugin_adds_change`
    - 이름 목록이 `["commute_route", "commute_today", "commute_history", "commute_change"]`
    - plugin 없이 등록하면 앞의 3개만
  - 기존 `test_register_tools_with_owner`, `test_tools_open_their_own_connection`: `chat_of=lambda: USER`로 바꿈
  - `test_status_context_only_while_commuting` (test_change.py)
    - 나가요 전 → None
    - 나가요 뒤 → `"[출근 메이트 · 지금"`과 `"commute_change"`가 들어 있음
  - `test_pre_llm_call_hook`
    - 가짜 엔진(`status_context`가 `"X"`를 돌려줌)과 루프 스레드
    - `pre_llm_call(platform="telegram", sender_id=str(USER))` → `{"context": "X"}`
    - `platform="cli"` → None

- [ ] **Step 2: 실패 확인**: `.venv/bin/python -m pytest tests/test_hermes.py tests/test_tools.py tests/test_change.py -v`에서 새 테스트가 FAIL

- [ ] **Step 3: 구현** (Interfaces 그대로)

- [ ] **Step 4: 통과 확인**: `.venv/bin/python -m pytest -q`가 PASS

- [ ] **Step 5: 커밋** `feat: Hermes에 말로 고치기 (commute_change 도구, 출근 중 상황 첨부, 부른 사람 기준 도구)`

---

### Task 8: 문서와 설정

**Files:**
- Modify: `PLAN.md`, `TODOS.md`, `README.md`, `pyproject.toml`
- Create: `docs/windows-server.md`

- [ ] **Step 1**: `pyproject.toml`의 `python-telegram-bot[job-queue]>=21.6,<22`를 `>=21.6,<23`으로 바꾸고 `uv lock`을 돌린다.
  - Run: `.venv/bin/python -m pytest -q`
  - Expected: PASS. 로컬 설치 버전은 바뀌지 않아도 된다.
- [ ] **Step 2**: `PLAN.md`를 v2.5로 올리고 결정 기록에 다음을 추가한다.
  - 호스트: Windows WSL2, 맥은 개발용
  - Hermes 쓰기 도구와 판단 시점(1)
  - 애매하면 묻기
  - 한 번에 머지
  - 토큰은 전환 때 새로 받기
  - 그 맥 Hermes 끄기
- [ ] **Step 3**: `docs/windows-server.md` 체크리스트를 쓴다. 설계 §6.2 순서를 따르고, 각 줄은 실행할 명령이나 설정 위치다.
  1. `wsl --install` → Ubuntu → systemd 켜기(`/etc/wsl.conf`의 `[boot] systemd=true`) → `wsl --shutdown`
  2. WSL 안에 Hermes 설치(`install.sh --non-interactive`) → `hermes model`(OpenAI) → `hermes gateway setup`(텔레그램 토큰, 허용 사용자)
  3. 레포 받기 → `.env`(SEOUL 키, ALLOWED_CHAT_IDS, DEV_CHAT_ID) → `scripts/install-hermes-plugin.sh` → `hermes gateway install`(systemd 사용자 서비스)
  4. Windows 예약 작업
     - 트리거: 시작할 때, "사용자의 로그온 여부에 관계없이 실행"
     - 동작: `wsl.exe -d Ubuntu --exec /bin/sh -c "sleep infinity"`
  5. 상시 가동
     - 전원 설정 잠자기 "안 함"
     - Windows Update 사용 시간 06:00~11:00
     - BIOS의 Restore on AC Power Loss
  6. WSL 안에 Tailscale(`tailscale up`)과 `openssh-server` 설치, 이 맥의 공개키 등록
  7. `/start`로 경로 등록 → `/cmreset`으로 시험
  8. 전환: @BotFather `/revoke` → 새 토큰을 WSL의 `~/.hermes/.env`에 → `hermes gateway restart` → 개발자 chat에 "봇이 시작됐어요"가 왔는지 확인
  9. 끝내지 못했을 때: 토큰을 바꾸지 않으면 그 맥이 12/10 아침을 그대로 맡는다
- [ ] **Step 4**: `TODOS.md`의 "지금 할 일"을 다시 쓴다. Windows 전환, 그 맥 정리(게이트웨이 끄기, launchd 해제, 오늘 아침 기록 확인), 친구 chat_id, 12/11 주간 요약을 넣는다. `README.md`의 진행 상황과 연결된 도구 표도 고친다.
- [ ] **Step 5: 커밋** `docs: 호스트를 Windows WSL2로 (v2.5), 정정 기능, Windows 서버 체크리스트`

---

### Task 9: 이 맥에서 진짜 Hermes 시험 (머지 조건)

**준비 (사용자)**
- 테스트 봇 토큰
- `! hermes model`로 OpenAI 로그인
- `! hermes gateway setup`으로 텔레그램에 테스트 봇을 넣고, 허용 사용자는 본인만

- [ ] **Step 1**: `sh scripts/install-hermes-plugin.sh`
  - Expected: "설치 완료"
  - `hermes plugins list`에 `commute-mate`가 켜져 있음
- [ ] **Step 2**: `hermes gateway run`을 백그라운드로 실행한다. 로그에 "출근 메이트 연결"이 보이면 된다.
- [ ] **Step 3**: 텔레그램 시나리오를 돈다. 각 단계에서 `/cmstatus`와 `data/commute.db`로 상태를 확인한다.
  1. `/start` 등록
  2. `/cmreset` → [나가요] → [탔어요]
  3. "어느 열차 타셨어요?"가 나오면 버튼으로 고른다.
  4. 말로 고친다: Hermes에 "앞 열차 탔어"라고 보낸다.
     - Expected: `commute_change` 호출, 봇의 "✅ … 열차로 바꿨어요 [되돌리기]", Hermes 답 한 줄
  5. "아직 안 탔어" → 카운트다운으로 돌아옴
  6. "오늘 그만" → [되돌리기] → 다시 진행
  7. "오늘 9시에 나갈게"(나가요 전, `/cmreset` 뒤) → 출근 알림 시각 안내
  8. Hermes 일반 질문("오늘 날씨")에는 출근 상황이 붙지 않음(출근 중이 아닐 때)
- [ ] **Step 4**: 결과를 README "진행 상황"에 한 줄로 적고 커밋한다.
- [ ] **Step 5**: 게이트웨이를 멈춘다(이 맥은 개발용). 푸시·머지 승인을 받는다.
