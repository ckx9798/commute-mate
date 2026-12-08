# 출근 메이트 Hermes 플러그인 설계

- 작성: 2026-12-08 · 상태: 초안 (사용자 승인 대기)
- 관련: [PLAN.md](../../../PLAN.md) v2.4 §11 호스트, 결정 #76

## 1. 왜

사용자는 출근 메이트를 Hermes Agent(Nous Research) 위에서 돌려야 한다. 그 조건이 어디서 왔는지는 아직 듣지 못했다. Hermes는 사용자의 다른 맥에 이미 설치돼 있고 LLM도 연동돼 있다. 그 Hermes는 출근 메이트 단독 봇과 **같은 텔레그램 봇**(t.me/commute_kim_bot)을 쓴다. 같은 토큰은 한 프로세스만 polling할 수 있다. 그래서 Hermes 게이트웨이가 텔레그램을 받고, 출근 메이트는 그 안에 들어가야 한다.

출근 메이트 엔진(이 레포)은 이미 검증을 마쳤다. 테스트 211개가 통과하고, 실제 서울 API 키로 열차 번호·방향·역 코드·요일 시간표를 확인했다. 엔진은 그대로 살리고 바깥 껍데기만 Hermes에 맞춘다.

## 2. 목표

1. 그 맥의 Hermes 게이트웨이 한 프로세스가 텔레그램을 받는다. 출근 메이트의 지금 동작은 모두 그대로 돈다. 대상은 출근 15분 전 핑, [나가요] 판정과 카운트다운, 자동 탑승, 하차 알림 1·2차, 환승, 온보딩, `/status`, 재시작 복구다.
2. 버튼, 온보딩 입력, "나가요"·"탔어요"는 LLM을 거치지 않는다. 지연과 비용이 0이다.
3. LLM 도구 세 개를 둔다. 모두 조회만 한다(아래 §6).
4. 이 레포는 단독 실행(`python -m commute_mate.main`, Docker)이 되는 상태로 남는다. Hermes가 말썽이면 단독 봇으로 되돌린다.

## 3. 하지 않을 것과 실패로 보는 것

- **하지 않을 것:**
  - 데이터를 고치는 LLM 도구(경로 변경, 오늘만 예외 등). 2차로 미룬다.
  - 엔진의 열차·알림 로직 변경.
  - 금요일 요약(report.py). 따로 진행한다.
- **실패로 본다:**
  - 출근 알림이나 버튼 응답이 LLM 응답 속도에 묶인다.
  - 친구가 보낸 메시지가 사용자의 Hermes 에이전트에 닿는다. 그 에이전트는 맥에서 명령 실행 같은 도구를 쓸 수 있다.
  - 전환 중 출근 알림이 끊기는 출근일이 생긴다.

## 4. 확인된 제약

| 사실 | 근거 |
|---|---|
| Hermes는 `python-telegram-bot[webhooks]==22.8`을 고정하고, `requires-python >=3.11,<3.15`다. `[job-queue]` extra는 없다 | Hermes `pyproject.toml` (2026-12-08 확인) |
| 이 레포는 `python-telegram-bot[job-queue]>=21.6,<22`, `requires-python >=3.12`라 같은 환경에 설치되지 않는다 | `pyproject.toml` |
| PTB 22.8에서 Python 3.11과 3.12 모두 테스트 211개가 통과한다. 경고는 `RetryAfter.retry_after` 타입 예고 하나뿐이고, 어댑터가 이미 두 형태를 다 처리한다 | 2026-12-08 임시 가상환경에서 실행 |
| 플러그인 `register(ctx)`는 시작할 때 한 번 호출된다 | Hermes 플러그인 가이드 |
| `ctx.register_platform_handler("telegram", factory)`의 factory는 `(application, adapter)`를 받는다. `application`은 PTB `Application`이다. 핸들러는 자기 prefix로 범위를 좁혀야 한다(넓은 핸들러는 기본 버튼 흐름을 삼킨다) | 같은 가이드 |
| `pre_gateway_dispatch(event, gateway, session_store, **kwargs)`는 사용자 확인·페어링·디스패치보다 먼저, 들어온 메시지마다 한 번 불린다. 반환값은 `{"action": "skip"}`, `{"action": "rewrite", "text": ...}`, `{"action": "allow"}`/`None`이다 | Hermes hooks 문서 |
| `ctx.register_command`는 기본 명령 이름과 겹치면 조용히 거절된다 | 플러그인 가이드 |
| `register_idle_task`는 시간 단위라 15초 주기에 쓸 수 없다 | 플러그인 가이드 |
| 플러그인은 `~/.hermes/plugins/<이름>/`에 둔다. `plugin.yaml`(name, version, description, provides_tools, provides_hooks)과 `__init__.py`의 `register(ctx)`가 필요하다. 켜는 명령은 `hermes plugins enable <이름>`이다. Python 의존성은 Hermes 공유 환경에 설치된다 | 플러그인 가이드 |
| 이 레포는 비공개다(github.com/ckx9798/commute-mate) | |

## 5. 접근

| 안 | 내용 | 판단 |
|---|---|---|
| **A. 별도 레포 플러그인이 이 레포를 감싼다** | 새 레포 `commute-mate-hermes`가 이 레포를 의존성으로 불러 Hermes 게이트웨이에 붙인다 | **선택 (사용자 제안)**. 단독 봇이 비상용으로 그대로 남는다. 엔진 테스트와 Hermes 연결 테스트가 나뉜다. 비용: 레포가 둘이라 엔진을 고치면 플러그인 쪽 버전을 올려야 한다 |
| B. 이 레포 안에 `hermes/` 폴더 | 설치는 한 번이지만 단독 실행과 Hermes 실행이 섞인다 | 사용자 선택이 아님 |
| C. 지금 봇이 텔레그램을 받고 Hermes는 뒤(API 서버·MCP) | Hermes가 같은 봇의 텔레그램 게이트웨이를 쓸 수 없다. 감싸는 구조가 아니다 | 기각 |
| D. 엔진을 별도 프로세스로 돌리고 Bot API로 직접 보낸다. 버튼만 플러그인이 넘긴다 | 게이트웨이 안에서 15초 루프를 돌릴 수 없을 때의 대안 | 예비 (§8 시험 결과에 따라) |

## 6. 설계

```
그 맥: Hermes 게이트웨이 (텔레그램 polling, LLM, 사용자 확인)
 └─ commute-mate-hermes 플러그인 (register(ctx))
     ├─ pre_gateway_dispatch 훅: 문장을 엔진으로 보낼지, LLM으로 넘길지 결정
     ├─ register_platform_handler("telegram"): Application을 받아서
     │   ├─ CallbackQueryHandler(pattern="^cm:") → engine.on_callback
     │   ├─ 메신저: application.bot으로 send/edit. 버튼 값 앞에 "cm:"를 붙인다
     │   └─ 엔진 루프: 15초 tick, 60초 minute_check, 시작 시 recover (게이트웨이 이벤트 루프 위)
     ├─ register_tool × 3: 조회 전용 LLM 도구
     └─ 의존: commute-mate (이 레포: engine, store, seoul, domain, messages)
```

### 6.1 이 레포(commute-mate) 변경 — 추가만, 단독 실행 동작은 그대로

1. `pyproject.toml`: `python-telegram-bot[job-queue]>=21.6,<23`, `requires-python = ">=3.11"`. `uv.lock`을 갱신하고 단독 실행 `--check`가 통과해야 한다.
2. `Engine.claims_text(chat, text) -> bool`: 동기 함수다. 이 문장을 엔진이 처리하는지 store만 읽고 판단한다. 플러그인이 LLM으로 넘길지 정하는 데 쓴다. 엔진이 처리하는 문장은 다음과 같다.
   - `/start`
   - `/status`(개발자)
   - `GO_WORDS`, `BOARD_WORDS`
   - 진행 중인 온보딩 입력(방치된 온보딩 판정은 `on_text`와 같은 규칙)

   `on_text`의 분기와 같은 결과를 내도록 테스트로 묶는다.
3. `Store.recent_sessions(chat, days) -> list[Session]`: LLM 도구 "최근 기록"에 쓴다.
4. 단독 실행 `main.py`의 콜백 처리기가 앞에 붙은 `cm:`을 떼고 넘긴다. Hermes로 보낸 버튼이 되돌린 뒤 단독 봇에서도 동작하게 하려는 것이다(내 판단).
5. 조립 함수 `build_engine(...)`: `main.build()`에서 텔레그램과 무관한 부분(store, client, timetables, directory, Engine)을 꺼낸다. 단독 실행과 플러그인이 같이 쓴다. `Settings.telegram_bot_token`은 플러그인에서는 필요 없으므로, 조립 함수는 Settings 대신 필요한 값만 받는다.

### 6.2 문장 처리 (pre_gateway_dispatch)

| 보낸 사람 | 문장 | 처리 |
|---|---|---|
| 소유자(DEV_CHAT_ID) | `claims_text`가 참 | `skip`. `engine.on_text`를 게이트웨이 루프에 태스크로 띄운다 |
| 소유자 | 그 밖 | `allow`. LLM으로 간다 |
| 친구(출근 메이트 허용 목록에만 있음) | 모든 문장 | `skip`. `engine.on_text`로 보낸다. 처리하지 않는 문장에는 엔진이 지금처럼 도움말로 답한다. **LLM에 닿지 않는다** |
| 허용 목록 밖 | 모든 문장 | `allow`. Hermes 사용자 확인이 막는다 |

- Hermes 허용 사용자(`TELEGRAM_ALLOWED_USERS` 등)에는 소유자만 둔다.
- 플러그인 설정은 `COMMUTE_ALLOWED_CHAT_IDS`와 `COMMUTE_DEV_CHAT_ID`다.

### 6.3 버튼

- 플러그인 메신저가 보낼 때 모든 `callback_data` 앞에 `cm:`을 붙인다. 받는 핸들러(`^cm:`)가 떼고 `engine.on_callback`을 부른다.
- 엔진은 prefix를 모른다.
- 붙인 뒤에도 64바이트 이하인지 테스트로 확인한다.

### 6.4 엔진 루프

- 엔진의 모든 코루틴은 게이트웨이의 이벤트 루프 하나에서 돈다. 엔진의 대화별 `asyncio.Lock`이 루프 하나를 전제로 하기 때문이다.
- 15초 tick과 60초 minute_check는 asyncio 태스크로 돈다. 예외가 나도 루프는 죽지 않고 로그와 개발자 알림을 남긴다.
- 시작할 때 `recover()`를 한 번 부른다.
- 루프를 언제 띄울지는 시험으로 정한다. factory가 불리는 시점에 루프가 돌고 있는지에 달렸다. 안 돌고 있으면 첫 업데이트에서 띄우거나 `post_init`에 이어 붙인다.

### 6.5 LLM 도구 (조회 전용, 내 판단)

| 도구 | 답하는 것 | 데이터 |
|---|---|---|
| `commute_route` | 등록된 경로: 승차역·방향·하차역·환승·출근 시각·요일 | `store.get_route` |
| `commute_today` | 오늘 진행 상황: 상태, 목표 열차, 도착 예정 | `store.get_session` + 엔진의 상태 문구 |
| `commute_history` | 최근 N일(기본 7): 날짜별 상태, 탑승·도착 시각 | `store.recent_sessions` |

LLM에는 소유자만 닿는다. 그래서 도구는 소유자의 chat_id로 조회한다. 도구 호출자 정보를 받을 수 있는지는 시험에서 확인하되, 설계는 그 정보에 기대지 않는다.

### 6.6 설치와 실행 (그 맥)

1. 두 레포를 나란히 받는다: `~/…/commute-mate`, `~/…/commute-mate-hermes`.
2. 플러그인 폴더를 `~/.hermes/plugins/commute-mate/`에 링크한다. 엔진은 Hermes 환경에 로컬 경로로 설치한다. 정확한 방법(`python_dependencies`/`pyproject`/직접 `pip install -e`)은 시험으로 정한다.
3. `~/.hermes/.env`에 다음 값을 넣는다. Hermes가 이미 가진 텔레그램 토큰은 쓰지 않는다.
   - `SEOUL_GENERAL_KEY`, `SEOUL_REALTIME_KEY`
   - `COMMUTE_ALLOWED_CHAT_IDS`, `COMMUTE_DEV_CHAT_ID`
   - `COMMUTE_DB_PATH`
4. 경로 데이터를 옮긴다. 2026-12-08 17시 기준으로 이 맥의 `data/commute.db`는 비어 있다(경로 0건). 사용자가 오늘 밤 단독 봇으로 경로를 등록하고, 전환할 때 그 파일을 `COMMUTE_DB_PATH`로 복사한다.
5. `hermes plugins enable commute-mate`, 게이트웨이 재시작.
6. 게이트웨이가 재부팅 뒤 자동으로 뜨게 한다. Hermes가 제공하는 서비스 등록이 있으면 그것을 쓰고, 없으면 launchd를 쓴다.
7. 되돌리기는 그 맥 안에서 한다(내 판단). 그 맥에도 이 레포의 단독 실행을 설치해 둔다. 그 `.env`의 `DB_PATH`·`LOCK_PATH`는 플러그인과 같은 파일을 가리킨다. 플러그인도 시작할 때 같은 `LOCK_PATH`에 잠금을 건다. 잠금을 못 잡으면 엔진을 띄우지 않고 개발자에게 알린다. 같은 DB를 두 엔진이 동시에 쓰는 일을 막으려는 것이다.
8. 출근길에 폰으로 전환하는 수단(원격 명령, 감시 프로세스)은 이번 범위에 넣지 않는다(내 판단). 출근 중 장애는 [탔어요] 같은 수동 입력과 TODOS P1 외부 생존 감시로 대응한다.

## 7. 전환 순서

- 12/8 밤: 사용자가 이 맥의 단독 봇으로 경로를 등록한다(12/9 출근용).
- §8 시험은 구현보다 먼저 한다. 가능하면 12/8 밤, 늦어도 12/9 09:30 직후다. 시험 결과에 따라 접근 A로 갈지 D로 갈지 정한다.
- 12/9 아침 출근: 단독 봇으로 간다. 이 맥(작업 맥)을 출근길에 들고 나가면 알림이 멈추므로, 오늘 밤 단독 봇을 그 맥으로 옮기는 것을 권한다(되돌리기용 설치를 겸함). 그 맥의 게이트웨이는 꺼 둔다.
- 12/9 낮: 구현을 마친다(가짜 Hermes로 테스트).
- 12/9 저녁(07:30~09:30 밖): 그 맥에 설치한다. 이 맥 봇을 끄고 DB를 옮긴 뒤 게이트웨이를 켠다.
- 12/10 아침: Hermes로 첫 출근. 문제가 생기면 게이트웨이를 끄고 단독 봇을 켠다. 같은 DB를 쓰면 경로가 이어진다.

## 8. 시험으로 확인할 것 (구현 전, 그 맥에서)

시험용 봇을 따로 만들지 않는다(내 판단). 출근 시간(07:30~09:30) 밖에 이 맥 단독 봇을 잠시 끄고, 같은 봇으로 그 맥 게이트웨이에 탐색용 플러그인을 붙여 확인한 뒤 되돌린다. 탐색용 플러그인은 등록과 호출을 로그로 남기고, `cm:` 버튼 하나를 보내는 정도로 작게 만든다.


1. Hermes 버전. `register_platform_handler`가 있는지.
2. factory가 불리는 시점에 이벤트 루프가 도는지. 엔진 루프를 띄울 자리를 정한다.
3. `^cm:` 콜백이 우리 핸들러로 오는지. Hermes 기본 버튼이 영향을 받지 않는지.
4. `pre_gateway_dispatch`가 동기인지 비동기인지. `/start` 같은 슬래시 명령도 이 훅을 지나는지.
5. 허용 목록 밖 친구 계정의 일반 문장이 LLM에 닿지 않는지.
6. 엔진(로컬 경로)을 Hermes 환경에 설치하는 방법.
7. 게이트웨이 자동 시작 방법.
8. Hermes를 거친 온보딩 전 과정이 엔진까지 가는지: `/start` → 버튼(`cm:ob|…`) → 역 이름 입력 → [저장]. 12/10 출근이 이 경로에 달려 있다.
9. 그 Hermes가 텔레그램 말고 다른 플랫폼에도 열려 있는지. 열려 있어서 소유자가 아닌 사람이 LLM에 닿을 수 있으면, LLM 도구를 빼거나 다른 차단 수단을 정한다(사용자에게 묻는다).

2번이나 3번이 안 되면 접근 D로 바꾸고, 그때 사용자에게 다시 묻는다.

## 9. 테스트

- **이 레포:**
  - `claims_text`가 `on_text` 분기와 일치하는지: 표로 된 경우마다(소유자·친구·온보딩 중·방치된 온보딩·세션 중) 확인한다.
  - `recent_sessions`.
  - PTB 22.8에서 전체 스위트.
- **플러그인 레포:**
  - 가짜 `ctx`가 등록을 기록하는지.
  - 네트워크 없이 만든 PTB `Application`에 붙은 핸들러로 `cm:` 콜백이 엔진까지 가는지.
  - dispatch 훅의 §6.2 표 전체.
  - 메신저의 prefix 붙이기와 64바이트 한도.
  - 도구 세 개가 FakeClock과 메모리 DB에서 내는 응답.

## 10. 남겨 둔 것 (구현하는 사람이 정함)

- 플러그인 레포 안의 파일 나눔.
- 로그 형식(Hermes 로거를 따른다).
- 도구 응답 문구.
- 루프 주기 오차 보정.
