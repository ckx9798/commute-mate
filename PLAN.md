<!-- /autoplan restore point: /Users/kimminjun/.gstack/projects/sub/no-branch-autoplan-restore-20261208-094214.md (v1 사본: ~/.gstack/projects/sub/no-branch-plan-v1-*.md) -->
# 출근 메이트 구현 계획 (v2.3)

- 작성: 2026-12-08 (화) · 입력 기획서: [`docs/day1-blueprint.md`](docs/day1-blueprint.md) (gist d5a5e9c2, AX School Day 1 기획 질문지)
- 상태: **v2.3** (v2.2 + 한 번 갈아타는 경로 지원, §5.9). v2.2: 온보딩으로 경로 저장, 마지막 문구 "하차알림을 종료합니다.", 추가 경로는 추후. v2 사용자 지시: ① 오늘 준완성 단계로 배포 ② 집에서 [나가요]를 누르는 순간부터 자동화, [탔어요]는 탈 수 있는 열차 탑승 확인용 ③ 출발 카운트다운 포함, 실시간 API + 기본 시간표 + [나가요] 시각 조합, 녹화 데이터 불필요
- 작업 폴더: `/Users/kimminjun/Desktop/Altinus/projects/sub` (빈 새 프로젝트, git 아님)

## 0. 일정과 입력

| 시점 | 할 일 |
|---|---|
| 12/8 (화) 낮 | D0 구현과 테스트 (CC 약 4~5시간). 열차가 다니는 낮 시간에 실제 API로 리허설 |
| 12/8 (화) 저녁 | 배포, 사용자가 봇에 `/start`, 테스트 알림 확인 |
| 12/9 (수) 아침 | 첫 실사용 |
| 12/9~12/11 | 실사용·측정과 D1 다듬기. 평일 07:30~09:30 배포 금지 |
| 12/11 (금) | 주간 요약 + "챌린지 끝나도 계속 쓸래요?" |

**배포 전에 받아야 할 것**: 텔레그램 봇 토큰 2개(운영·개발용), 서울 열린데이터 인증키 2개(**일반 인증키**: 시간표·역 정보, **실시간 지하철 인증키**: 열차 위치), 사용자 chat_id(허용 목록용), 호스트. 경로·거리·호선·방향·출근 시각은 사용자가 봇 온보딩에서 직접 입력한다.
**첫 실사용 조건**: 사용자가 오늘 밤까지 온보딩을 마쳐야 12/9 아침 핑이 간다. 온보딩을 안 하면 그 자체를 수요 신호로 기록한다 (기획서의 12/2 경로 수신 약속이 12/8에도 미확인).

## 1. 목표

**집에서 [나가요]를 누르는 순간부터 내릴 역까지 봇이 알아서 챙긴다.**
사용자가 판단하던 "뛸까 말까"와 "지금 어느 역이지"를 봇이 대신한다. 하루 조작은 [나가요] 한 번이 기본이고 [탔어요]는 확인용이다.

## 2. 기획서에서 바꾼 것

| # | 기획서 | 이 계획 | 이유 |
|---|---|---|---|
| C1 | 도보 "집→역 8분, 뛰면 5분"인데 예시는 "걸어서 5분, 천천히 가도 돼요" (L64 vs L50·L71) | 승강장 기준 `walk_s`·`run_s`와 [나가요] 이후 경과 시간으로 판단식을 못박는다 (§5.3) | 예시가 판단식과 모순 |
| C2 | 하차 알림 트리거 두 가지 (정거장 기준 / ETA 기준) | ETA 기준 하나. 문구에 남은 정거장 수 표시 | 트리거 하나 = 테스트 하나 |
| C3 | [탔어요]를 눌러야 추적 시작 | [나가요]가 기점. 목표 열차가 승차역을 떠나면 [탔어요] 없이도 그 열차를 탄 것으로 보고 하차 추적. [탔어요]는 확인, [다음 열차]로 정정 | 사용자 지시 ②, "맨날 까먹어" 대응 |
| C4 | 1순위 LLM 대화 등록 + 경로표 자동 생성 | 버튼·텍스트 온보딩으로 경로·거리·호선·방향·출근 시각을 받아 저장(§5.1). LLM 자연어 등록과 추가 경로는 TODOS | 사용자 지시, 오늘 배포 |
| C5 | 실시간 위치를 30초마다 읽어 ETA 계산, 데이터 1~3분 지연 | **열차별 기본 시간표 + 실시간 위치로 잰 지연**으로 계산. 지연은 "관측 기록 시각 − 그 역의 시간표 시각"이라 데이터가 늦게 와도 지연 값 자체는 정확하다 | 사용자 지시 ③ |
| C6 | 30초마다 폴링 | 15초 틱, 위치 조회는 30~60초. 하루 약 60~80건, 900건에서 시간표 전용으로 전환 | 실시간 API 하루 1,000건 |
| C7 | 카카오는 다음 단계 | 메신저 어댑터만 두고 범위 밖. 장벽은 비용보다 채널 개설·심사 시간 | 오늘 배포 |
| C8 | 역간 소요시간 CSV | 쓰지 않는다. 구간 시간이 필요하면 같은 열차의 두 역 시간표 차이로 구한다 | 시간표 API로 대체 (확인됨) |

## 3. 범위

**D0 (오늘 배포, 준완성)**
- 온보딩: 승차역·호선·방향(다음 역 선택)·하차역·집에서 역까지 거리·출근 시각·요일·기준값 → 저장, 테스트 알림 (§5.1)
- 출근일(등록한 요일, 공휴일 제외) 출근 시각 15분 전 선발송: [나가요] [오늘 쉼]
- [나가요] → 출발 카운트다운: 탈 수 있는 첫 열차(목표)와 판단(천천히 / 서둘러요 / 뛰면 가능), 다음 열차 시각, 판단이 바뀔 때와 목표 열차 도착 3·2·1분 전 알림
- 목표 열차가 승차역을 떠나면 자동 탑승 처리. [탔어요]로 확인, [다음 열차]로 정정
- 탑승 답장: "08:12 열차(2138) · 강남 08:36 도착 예정 · 첫 알림 08:31"
- 하차 알림: ETA 5분 전 1차, 2분 30초 전 2차(30초 간격 최대 3회, [확인]으로 중지). ETA는 지연을 반영해 계속 갱신
- 실시간이 없거나 늙었으면 시간표 기준으로 계속하고 문구에 "시간표 기준" 표시
- 하차역 도착(관측 또는 마감) 시 "하차알림을 종료합니다." 로 끝낸다. 매일 묻는 피드백은 없다
- 허용 목록(chat_id), 재시작 복구, 중복 발송 방지, Docker, 배포

**D1 (12/9~12/11, 실사용 보며)**
- 금요일 주간 요약 + 질문 3개(이번 주 알림 제때 왔나요 / 출근길 역 확인 횟수 / 계속 쓸래요?), 개발자 `/status`, `scripts/report.py`(일별 지표), 재질문("나가셨어요?") 문구 다듬기, 출근 시간대 실제 응답으로 판단 여유값(margin) 조정

**빼는 것**: §13.

## 4. 아키텍처

```
  텔레그램 ◀─ long polling ─▶ messenger/telegram.py ── Event ──┐
                                                             ▼
  JobQueue ── daily_ping (매일 T-15, 출근일 판단은 코드) ──▶ engine.py
          └── session_tick (활성 세션 동안 15초마다) ───────▶  │ chat별 Lock
                                                             │ 1) 필요하면 위치 조회 (30~60초)
                                                             │ 2) domain으로 "지금 상태" 계산
                                                             │ 3) 보내야 할 것 = 계산 결과 − outbox
                                                             ▼
   domain/ (순수 함수, now를 인자로)
     timetable.py  열차별 시간표 조회, 후보 열차(승차역 ∩ 하차역), 요일 구분
     delay.py      관측(역, 상태, 기록 시각) − 시간표 = 지연, 열차별·노선 중앙값
     departure.py  [나가요] 경과 시간 + 열차별 예상 도착 → 목표 열차와 판단
     ride.py       탑승 열차의 하차역 ETA, 남은 정거장, 알림 시각
     session.py    상태 전이 (버튼·텍스트 이벤트)
                                                             │
   seoul/ ── timetable_client.py (일반 키, openapi.seoul.go.kr:8088) ── timetable_cache (SQLite)
         └── position_client.py  (실시간 키, swopenapi realtimePosition) ── budget.py
   store.py (SQLite)   messages.py (문구·버튼)   clock.py (KST, FakeClock)
```

**틱 모델**: 알림을 미리 예약하지 않는다. 활성 세션은 15초마다 틱이 돌며 "지금 보내야 하는 것"을 계산하고, `outbox`에 없는 것만 보낸다. ETA가 바뀌어도 재예약할 잡이 없고, 재시작하면 틱이 다시 돌면서 놓친 것을 마감 안에서 보낸다. 예약 잡은 하루 한 번 핑뿐이다.

- Python 3.12, `uv`. `python-telegram-bot[job-queue]` 21.x, `httpx`, `pydantic` v2, `pydantic-settings`, `holidays`, `PyYAML`
- 프로세스 1개, 인바운드 포트 없음. 시간대는 전부 `Asia/Seoul`, `Defaults(tzinfo=...)`

### 파일 배치

```
pyproject.toml  Dockerfile  .dockerignore  .env.example  README.md
tests/fixtures/route_sindorim_gangnam.json  (개발·테스트용 경로)
src/commute_mate/
  main.py settings.py clock.py engine.py store.py messages.py
  domain/onboarding.py domain/stations.py domain/timetable.py domain/delay.py domain/departure.py domain/ride.py domain/session.py
  seoul/station_client.py seoul/timetable_client.py seoul/position_client.py seoul/budget.py seoul/models.py
  messenger/base.py messenger/telegram.py messenger/fake.py
tests/ (test_timetable, test_delay, test_departure, test_ride, test_session, test_engine, test_seoul_clients, test_messages, test_lint)
tests/fixtures/ (오늘 받은 실제 응답: position.json, timetable_*.json)
```

## 5. 핵심 로직 (v2.1, 외부 검토 반영)

### 5.1 온보딩 (`domain/onboarding.py`, 버튼·텍스트, LLM 없음)

경로는 설정 파일이 아니라 온보딩에서 받아 `routes` 테이블에 저장한다. 출근 경로 하나만 받는다(추가 경로는 TODOS).

```
/start (허용된 chat)
 1. 어느 역에서 타세요?              → 텍스트 "신도림" → 역 이름 검색
 2. (호선이 여럿이면)                → [1호선] [2호선]
 3. 어느 방향이에요? 다음 역을 골라 주세요 → [대림 방면] [문래 방면]   ← 방향을 사용자가 직접 고른다
 4. 어디서 내리세요?                 → 텍스트 "강남" → 같은 호선, 고른 방향으로 갈아타지 않고 가는지 확인
    (다른 호선 역이면) 어디서 갈아타세요? → [공덕에서 5호선 (15+3정거장)] [청구에서 5호선 (7+11정거장)]
    갈아타는 데 몇 분 걸려요?         → [2분] [3분] [4분] [5분] 또는 숫자
 5. 집에서 역까지 거리는요?           → [300m] [500m] [800m] [1km] [직접 입력]
    → "걸어서 약 8분, 뛰면 약 5분으로 계산할게요"  [맞아요] [시간 고칠게요]
 6. 평소 몇 시에 집을 나서요?         → 텍스트 "8:10" · "08:10" · "8시 10분"
 7. 출근 요일                        → [평일 맞아요] [요일 고르기]
 8. 평소 출근길에 역을 몇 번 확인해요? → [0] [1-2] [3-5] [6+]   (챌린지 기준값)
 9. 요약 확인                        → [저장] [처음부터]
10. 테스트 알림 "들리셨나요?"          → [네] [아니요 → 텔레그램 알림 설정 안내]
```

- **도보·뛰기 시간**: 거리에서 계산한다. 걷기 72m/분, 뛰기 150m/분에 역 입구 → 승강장 시간(걷기 120초, 뛰기 90초)을 더한다. 사용자가 분 단위로 고칠 수 있고, 실사용 데이터로 보정하는 일은 TODOS.
- **역 순서**: 호선별 역 목록(외부코드 `FR_CODE` 순서)을 받아 캐시한다. 2호선 본선은 243 → 201로 이어지는 순환으로 다룬다. 지선 역(`FR_CODE`에 `-` 포함)은 "아직 지원하지 않아요"로 안내한다. 하차역이 고른 호선에 없으면 역 이름 검색(호선마다 한 줄)으로 그 역의 호선을 찾고, 두 호선에 같은 이름으로 있는 역을 환승역 후보로 보여 준다(한 번 갈아타는 경로까지, §5.9). 검색 결과가 없으면 오타로 보고 다시 묻는다.
- **방향 → 시간표·실시간 값**: 사용자가 고른 "다음 역"으로 역 순서의 증감 방향이 정해진다. `INOUT_TAG`는 승차역과 다음 역 시간표에서 같은 열차의 시각 순서를 비교해 자동으로 정한다(인접 두 역이라 순환선에서도 모호하지 않다). 실시간 `updnLine`은 D0-1에서 2호선 실제 열차로 대응을 확인하고, 다른 호선은 같은 규칙을 쓰되 첫 출근에서 관측으로 확인될 때까지 "검증 전"으로 표시한다.
- **입력 처리**: 역 이름은 "역" 접미사를 떼고 정확히 일치하는 역을 찾는다. 없으면 비슷한 이름 후보를 최대 4개 버튼으로 보여 준다. 시각은 세 가지 형식을 받고, 그 밖은 다시 묻는다.
- **진행 상태 저장**: 온보딩 단계는 `onboarding` 테이블에 저장해 재시작해도 이어진다. 30분 동안 입력이 없으면 처음부터.
- **다시 등록**: `/경로` 또는 `/start`로 다시 하면 이전 경로를 덮어쓴다(출근 세션 진행 중에는 막음).

### 5.2 시간표 (`domain/timetable.py`)

- **시각 파싱**: 모든 시각을 운행일 기준 초 정수로 바꾼다. 04:00 이전 시각은 +24시간(자정 넘긴 운행). `ARRIVETIME = 00:00:00`(시발)이면 `LEFTTIME`을, `LEFTTIME = 00:00:00`(종착)이면 `ARRIVETIME`을 쓴다. 파싱 안 되는 행은 그 행만 버리고 기록한다. 결과는 시각순 정렬.
- **열차 키는 (TRAIN_NO, 시각)**이다. 같은 번호가 하루에 여러 번 나올 수 있다.
- **운행표 선택은 출근일 판단과 별개**다. 운행표 `WEEK_TAG`는 그날 날짜로 정한다(평일 1, 토요일 2, 일요일·공휴일 3. 토요일 공휴일은 D0-1에서 확인). 공휴일에 핑은 안 가도, 사용자가 직접 [나가요]를 누르면 그날 운행표로 동작한다.
- **후보 열차**: 승차역 행 (번호, t_board)마다 하차역에서 같은 번호이고 `t_board < t_alight ≤ t_board + 역 수 × 3분`인 가장 이른 행을 붙인다. 붙지 않으면 후보가 아니다(중간 종착·지선·다른 회차 제외).
- **미리 받기**: 핑을 보낼 때(또는 수동 [나가요] 때) 그 방향 노선 전 역의 시간표를 받아 캐시한다(일반 키, 2호선 약 50건, 하루 1회). 목표 열차가 경로 밖 상류 역에 있을 때도 지연을 계산하기 위해서다.

### 5.3 지연 (`domain/delay.py`)

- **열차 매칭은 번호가 맞을 때만** 한다: 실시간 `trainNo` = 시간표 `TRAIN_NO`이고, 관측 역이 그 회차의 경로 위에 있고, 시간표 시각과의 차이가 −2분 ~ +20분 안일 때. **가까운 시각으로 대충 붙이는 대체안은 쓰지 않는다.** 배차 2~3분에서 늦은 열차를 다음 열차에 붙여 지연을 0으로 만든다.
- **관측 → 지연**: 상태 1(도착)은 그 역 도착 시각, 2(출발)는 그 역 출발 시각, 3(전역출발)은 직전 역 출발 시각과 비교한다. 0(진입)은 쓰지 않는다. `delay = recptnDt − 시간표 시각`.
- **버리는 관측**: 같은 (열차, 역, 상태)의 반복, 이전 관측보다 시각이 이른 것, 범위 밖 지연값.
- **신뢰 조건**: 한 열차의 지연은 서로 다른 역 2곳 이상에서 ±60초 안으로 일치할 때 "실시간"으로 쓴다. 1곳뿐이면 "실시간(1곳)"으로 쓰되 오차 여유를 크게 둔다(§5.4).
- **멈춘 열차**: 같은 역에 오래 있으면 지연을 늘린다. `delay ≥ now − 90초 − 다음 역 시간표 시각`. 오래된 관측이라고 버리지 않는다(사고·서행을 과소평가하지 않게).
- **관측이 없는 열차**: 최근 10분 같은 방향 신뢰 열차 지연의 중앙값("중앙값 기준"), 그것도 없으면 0("시간표 기준").
- `expected(train, station) = 시간표 + delay`.
- **D0-1 확인 항목**: 같은 열차를 연속 폴링으로 따라가며 상태가 바뀔 때 `recptnDt`가 그 순간을 가리키는지(전송 지연인지, 기록 자체가 늦는지) 두 역 이상의 시간표와 대조한다. 기록 자체가 늦다면 그만큼 보정값을 둔다.

### 5.4 출발 카운트다운 (`domain/departure.py`)

```
elapsed   = now − left_home_at
frac      = min(1, elapsed / walk_s)
rem_walk  = max(60, walk_s × (1 − frac))         # 탑승 전엔 최소 60초
rem_run   = max(30, run_s × (1 − frac))          # 계속 걸어왔다고 가정한 남은 거리를 뛰는 시간
tol       = {실시간: 30, 실시간(1곳): 60, 중앙값: 90, 시간표: 120}[지연 근거]
deadline(t) = expected(t, 승차역) − tol          # 이 시각까지 승강장에 있어야 탈 수 있다고 본다
slack(t)  = deadline(t) − now
```

| 조건 | 판정 | 문구 |
|---|---|---|
| `slack ≥ rem_walk + margin` | CALM | 천천히 가도 돼요 |
| `rem_walk ≤ slack < rem_walk + margin` | HURRY | 서둘러요 |
| `rem_run ≤ slack < rem_walk` | RUN | 계속 걸어오셨다면 뛰면 가능해요 |
| `slack < rem_run` | MISS | 이 열차는 어려워요 → 다음 열차로 |

- **목표 열차 (구현)**: 걸어서 탈 수 있는(CALM·HURRY) 첫 열차. 그보다 이른 RUN 열차는 "뛰면 ○○도 가능 (타면 [탔어요])" 한 줄로만 보여 준다. 걸어서 탈 열차가 없을 때만 RUN 열차가 목표.
- **MISS (구현)**: 낙관 기준(열차 정시 도착 + 정차 30초, 지금부터 뛰기)으로도 못 탈 때만. 판정(CALM/HURRY/RUN)은 위 표의 비관 기준.
- **목표 유지**: 한번 목표가 된 열차는 MISS가 되거나 승차역을 떠날 때까지 목표로 둔다. 틱은 **먼저 기존 목표의 출발 증거를 처리하고**, 목표 열차가 승강장에 들어온 뒤에는 목표를 다시 고르지 않고 출발을 기다린다.
- **메시지**: 카운트다운은 메시지 하나를 계속 수정(edit)한다. 이유: 남은 분("7분 → 6분 → 5분")과 지연 값이 틱마다 바뀌는데, 매번 새 메시지를 보내면 걷는 동안 알림이 10번 넘게 울린다. 수정은 알림이 울리지 않으므로, 행동이 필요한 변화에만 새 메시지를 보낸다. 새 메시지(알림이 울림)는 [나가요] 직후, 판정이 나빠질 때(CALM → HURRY → RUN → MISS), 목표 열차가 바뀔 때만 보낸다. 판정 변경은 같은 판정이 두 틱(30초) 이어질 때만 반영한다.
- **3·2·1분 전**: 목표 열차 예상 도착 기준 3·2·1분 전에 새 메시지(문구 "08:16 열차 3분 전"과 맞춤). 여러 개가 한꺼번에 밀리면(ETA 급변·재시작) 가장 급한 한 건만 보낸다. 발송 키 `(session, "cd:{번호}:{시각}", 3|2|1)`.
- 문구 예: "천천히 가도 돼요 · 08:12 열차까지 7분 (걸어서 5분) · 다음 08:16 · 2138호 지연 +40초(실시간)".

### 5.5 탑승 확정

- **자동 탑승 (구현)**: 현재 목표가 승차역을 떠났다는 증거(승차역 상태 2, 하류 어느 역에서든 관측)가 생기면 RIDING. 실시간 근거가 없거나 끊겼거나(관측 5분 없음, 조회 실패) 오래됐으면 `예상 출발 + 60초`, 데이터가 얼어붙어도 `예정 출발 + 10분`이면 출발로 본다. 탑승 열차는 **현재 목표**. 그 사이 더 이른 열차가 떠났으면 답장에 [이전 열차 탔어요]를 붙인다(뛰어서 탔을 가능성). 답장: "08:16 열차(2104호) 탄 걸로 볼게요 · 신림 08:23 도착 예정 · 첫 알림 08:18".
- **[탔어요] (구현)**: `left_home_at + run_s` 이후 출발하는 열차 중에서 ① 승차역 도착 상태로 관측된 열차 → ② 지금 승강장에 있을 열차(예상 도착 1분 전 ~ 출발 90초 뒤, 뛰어서 탄 이른 열차가 여기 잡힘) → ③ 현재 목표(안 떠났거나 떠난 지 3분 안) → ④ 가장 최근에 떠난 열차 → ⑤ 다음에 올 열차. board_mode=tap, [이전 열차 탔어요]·[다음 열차 탔어요]로 정정. **[탔어요]·[확인]은 버전 검사를 하지 않는다**(뛰는 중에 누른 버튼이 "지난 버튼"이 되면 안 된다). 열차를 가리키는 버튼([다음 열차], [다음 열차 탔어요])만 버전·열차번호를 확인한다.
- **[다음 열차]**(DEPARTING): 목표를 다음 후보로. **[다음 열차 탔어요]**(RIDING): 탑승 열차를 다음 후보로 바꾸고 version+1.
- [나가요] 없이 [탔어요]만 오는 경우는 D1(그때까지는 "출발할 때 [나가요]를 눌러 주세요"로 안내하고, 이미 탔다면 가장 최근에 떠난 후보로 잡아 표시).

### 5.6 하차 알림 (`domain/ride.py`)

- `ETA = expected(탑승 열차, 하차역) − 30초(safety)`. 틱마다 다시 계산.
- 1차 `ETA − 300s`, 2차 `ETA − 150s`, 이후 30초 간격 최대 3회.
- **마감** `ETA + 60s`(safety를 뺀 만큼 명목 도착 + 30초). 밀린 알림은 마감 안에서 가장 급한 한 건만 보내고 나머지는 expired.
- **[확인]은 반복만 멈춘다.** 추적은 실제 도착이 관측되거나(하차역 상태 1·2, 또는 하류 역 관측) 마감이 지날 때까지 계속하고, 그때 ARRIVED.
- 실제 통과가 먼저 관측되면 남은 하차 알림은 닫는다(지나친 뒤 "곧 강남"이 오지 않게).
- 문구: "🔔 곧 강남이에요. 3정거장 남았어요 (08:36 도착 예정 · 2138호 사당 08:28 기준)".
- **탑승 처리 때 1차 시각이 이미 지났으면 1차는 보내지 않는다**(짧은 구간·늦은 탑승). 탑승 답장의 "첫 알림"은 2차 시각을 적는다.
- **마지막 메시지**: ARRIVED가 되면 "하차알림을 종료합니다." 를 보내고 DONE. 환승 경로의 1구간 도착은 ARRIVED가 아니라 환승(§5.9)이다.

### 5.7 세션 상태머신 (`domain/session.py`)

```
   IDLE ──(출근일 T-15 핑)──▶ PINGED ──[나가요]──▶ DEPARTING ──(목표 출발 증거)──▶ RIDING(auto)
                               │                    │  └─[다음 열차]: 목표 변경          │ [탔어요]: 확인(tap)
                               │                    └──[탔어요]─────────────────▶ RIDING(tap)
                               ├─(출근 시각 +5분, 핑 outbox 기준) "나가셨어요?" 1회     │ [다음 열차 탔어요]: 열차 변경(version+1)
                               └─(출근 시각 +60분)──▶ EXPIRED                         ▼ (ETA−2:30)
   PINGED/DEPARTING ──[오늘 쉼]──▶ SKIPPED                                    ALIGHTING ──[확인]: 반복만 중지
   SKIPPED/EXPIRED ──[나가요] 명시 입력──▶ DEPARTING (구제)                         │ (도착 관측 또는 마감)
   활성 상태 ──[취소]──▶ CANCELLED     DEPARTING 40분 진행 없음 ──▶ EXPIRED           ▼
                                                                                ARRIVED ── "하차알림을 종료합니다." ──▶ DONE
```

- 텍스트 입력은 정확 일치만: `나가요`·`나가`·`/go`, `탔어`·`탔어요`·`/ride`.
- 오늘 세션이 아닌 버튼은 "지난 버튼이에요".

### 5.9 환승 (v2.3, 한 번 갈아타는 경로)

경로에 2구간(`route["leg2"]`: 호선, 환승역, 다음 역, 하차역, 역 목록, `INOUT_TAG`, `updnLine`, 환승 시간)이 있으면:

- **구간마다 따로 계산한다**: 시간표 후보·지연 모델·위치 조회를 구간(호선)별 컨텍스트로 둔다. 관측은 자기 호선 역만 넣는다.
- **1구간**: 출발 카운트다운·자동 탑승은 그대로. 환승역 알림 문구는 "5호선으로 갈아탈 준비하세요". 탑승 답장에 "공덕에서 5호선 갈아타기 → 여의도 08:51쯤 도착"을 붙인다.
- **환승역 도착**(실시간 관측 또는 마감) → `TRANSFERRING`(version+1): 환승역 도착 + 환승 시간 뒤에 떠나는 첫 2구간 열차를 "🔁 공덕에서 5호선 갈아타기 (마포 방면) / 08:46 열차를 타세요 · 다음 08:50 / 여의도 08:51 도착 예정"으로 안내한다. 목표가 바뀌면 새 메시지, 같으면 조용히 수정.
- **2구간 탑승**: 목표 열차가 환승역을 떠나면(출발 판정은 1구간과 같은 규칙) 자동 탑승. [탔어요]는 승강장에 있던 열차를 고른다(뛰어서 앞 열차를 탄 경우). [다음 열차 탈게요]는 목표를 다음 열차로.
- **2구간 하차**: 하차 알림 → "하차알림을 종료합니다." 로 끝.
- 환승 안내 30분이 지나도 탑승이 안 잡히면 EXPIRED. 그 뒤 [탔어요]는 2구간 열차로 본다.
- 목표는 "도착 + 환승 시간 뒤 첫 출발"로 낙관적으로 고른다. 실제로 더 늦은 열차를 타면 하차 알림이 이르게 오고(안전한 쪽), [다음 열차 탔어요]로 고친다.

### 5.8 틱, 발송, 폴링

- **틱(15초)**: 잠금 없이 HTTP 조회(타임아웃 3초) → chat별 잠금 안에서 상태 계산·전이·저장(동기 sqlite, await 없음) → 잠금 밖에서 발송. 콜백은 받자마자 `answerCallbackQuery`.
- **발송 계약**: 알림마다 키를 `outbox`에 선점(claimed) → 전송 → sent. 시작 시 `sent_at` 없는 claimed는 unknown으로 바꾼다. unknown과 `TimedOut`(수락 불명)은 **하차 알림과 3·2·1분 알림만** 마감 안에서 1회 재전송한다(중복 가능, 문서화). 나머지는 재전송하지 않는다. 발송·재시도 직전에 버전·상태·마감을 다시 확인한다.
- **핑 복구**: 세션 유무가 아니라 핑의 outbox 상태로 판단한다. 출근일이고 핑 유효 시간(T-15 ~ 출근 시각+30분) 안인데 핑이 sent가 아니면 한 번 보낸다.
- **위치 조회**: DEPARTING 30초, RIDING은 ETA 8분 전까지 60초·이후 30초. 한 번에 `0/299` 범위로 받고 `totalCount`가 더 크면 이어서 받는다. 실패도 예산에 센다. 하루 900건이면 중단하고 근거를 "중앙값/시간표"로 낮춘다.
- **API 응답 두 형태**: 성공은 `errorMessage` 아래, 오류는 평면 `{"status":500,"code":"ERROR-336"}`. 클라이언트 경계에서 `SeoulUnavailable(code)`로 바꾸고 틱은 시간표 기준으로 계속한다. 개발자 알림은 오류 종류별 10분에 1회.
- **키 마스킹**: 예외 메시지·로그·개발자 알림에서 URL의 키를 `***`로 바꾼다.

## 6. 외부 API 계약 (2026-12-08 샘플 키로 확인, 같은 날 실제 키로 재확인)

| API | 확인한 필드 | 비고 |
|---|---|---|
| 실시간 열차 위치 `swopenapi.seoul.go.kr/api/subway/{KEY}/json/realtimePosition/0/100/2호선` | `trainNo`("2138"), `statnId`, `statnNm`, `updnLine`("0"/"1"), `trainSttus`, `recptnDt`("2026-12-08 10:02:32", KST), `statnTnm`("성수종착"), `directAt`, `lstcarAt` | 2호선 56대가 한 번에 옴. 조회 시각 대비 약 1.5분 늦은 기록 |
| 역 시간표 `openapi.seoul.go.kr:8088/{KEY}/json/SearchSTNTimeTableByIDService/1/1000/{STATION_CD}/{WEEK_TAG}/{INOUT_TAG}/` | `TRAIN_NO`("2114"), `ARRIVETIME`, `LEFTTIME`("00:00:00"=종착), `WEEK_TAG`, `INOUT_TAG`, `SUBWAYSNAME`, `SUBWAYENAME`, `EXPRESS_YN` | 신도림 평일 한 방향 367건 → 한 번 호출 |
| 역 코드 `SearchInfoBySubwayNameService/1/5/{역명}/` | `STATION_CD`("0234"), `LINE_NUM`("02호선") | |
| 호선별 역 목록 `SearchSTNBySubwayLineInfo/1/100/ / /02호선/` | `STATION_CD`, `STATION_NM`, `LINE_NUM`, `FR_CODE`("205") | 2호선 51개(본선 43 + 지선). 온보딩의 역 순서·방향 선택에 사용 |
| 실시간 도착정보 `realtimeStationArrival` | 샘플 키로 ERROR-336 | D0에서 안 씀 |

**D0-1에서 실제 키·실제 경로로 확인할 것** (결과를 이 절에 기록):
1. 실시간 `trainNo` = 시간표 `TRAIN_NO`: 경로 위 여러 열차를 2개 역 이상에서 대조
2. `INOUT_TAG`·`updnLine` 값: 승차역 → 다음 역으로 실제 이동하는 열차로 확정
3. `statnId` ↔ `STATION_CD` 변환 규칙: 경로 전 역 이름으로 검증
4. `trainSttus` 코드 의미와 `recptnDt`가 상태 전이 순간인지(같은 열차 연속 폴링)
5. `WEEK_TAG` 토요일·공휴일 값, 시발·종착·자정 넘김 표기
6. 피크가 아닌 시간대 데이터라 피크 시간 특성(배차 2~3분, 지선 포함 대수)은 12/9 아침 첫 실사용에서 확인

**실제 키 확인 결과 (2026-12-08 15:15 KST, 평일 낮, 실제 경로 6호선 월곡→공덕 16역 · 5호선 공덕→여의도 4역)**:
1. ✅ 경로 위 실시간 행의 `trainNo`가 모두 그 역 시간표의 `TRAIN_NO`와 맞음(6호선 8행, 5호선 3행, 불일치 0). 도착 상태 지연 −9초 ~ +122초
2. ✅ `updnLine` 0 ↔ `INOUT_TAG` 1, 1 ↔ 2 (두 호선 모두). `UPDN_FOR_INOUT` 가정과 같음. 월곡 → 고려대, 공덕 → 마포 모두 `INOUT_TAG` 1
3. ✅ `statnId` 끝 6자리 = `FR_CODE` (6호선 11/11, 5호선 23/23). 5호선 마천 지선은 `1005080555` 형태라 본선 목록에 없음(경로 밖)
4. 일부: 상태 0·1·3이 관측됨. 3(전역출발)은 지연 계산에서 빼는 현재 규칙 유지. 같은 열차 연속 폴링 확인은 첫 실사용 로그로
5. ✅ 월곡 `WEEK_TAG` 1/2/3 = 165/121/121편
- 실제 API로 온보딩 전체(월곡 → "여의도" → 공덕·청구 후보 → 저장)와 12/9 08:00 [나가요] 시뮬레이션(실제 시간표, 실시간 없음)을 돌림: 6074(월곡 08:11) → 공덕 → 5532(08:41) → 여의도 08:47 도착 예정 → 종료 문구

**열차번호가 맞지 않으면**: 근접 매칭으로 대체하지 않는다. 지연 근거를 "중앙값/시간표"로 두고 오차 여유를 크게 해서 배포하며, 그 상태를 "실시간 보정 미검증 D0"로 명시한다.

## 7. 데이터 모델 (SQLite, 시각은 UTC ISO, 출근일 키만 KST 날짜)

| 테이블 | 열 |
|---|---|
| sessions | id, chat_id, date, state, version, left_home_at, target_train(번호·시각), target_judgment, train(번호·시각), board_mode(auto/tap), eta, delay_s, delay_basis(rt2/rt1/median/tt), updated_at · UNIQUE(chat_id, date) |
| observations | ts, train_no, statn_cd, status, recptn_at · 지연 계산 입력(중복 제거) |
| outbox | session_id, version, kind, seq, status(claimed/sent/unknown/expired), claimed_at, sent_at, message_id, acked_at · UNIQUE(session_id, version, kind, seq) |
| timetable_cache | station_cd, week_tag, inout_tag, fetched_at, rows_json · PK(station_cd, week_tag, inout_tag) |
| positions | ts, session_id, body_json |
| routes | chat_id PK, line, board_cd, alight_cd, next_cd(방향 선택), inout_tag, updn_line, updn_verified, stations_json, distance_m, walk_s, run_s, depart_time, weekdays, created_at |
| onboarding | chat_id PK, step, data_json, updated_at |
| weekly_feedback | chat_id, week, timeliness, station_checks, keep_using, answered_at |
| users | chat_id PK, baseline_checks (온보딩 8번) |
| events, api_calls, kv(last_alive_at) | 상태 전이 기록, 호출 예산, 생존 시각 |

## 8. 구현 순서 (D0)

| 단계 | 내용 | 완료 조건 | CC |
|---|---|---|---|
| D0-0 | 입력 확보: 봇 토큰 2개, 서울 키 2개, 실제 경로·시간, 호스트 | 모두 손에 있음 (없으면 그 항목을 막힘으로 보고) | 사용자 |
| D0-1 | 실제 키·실제 경로로 §6 확인 6가지, `seoul/*` 클라이언트(두 응답 형태, 키 마스킹), 응답을 `tests/fixtures`로 저장, 호선별 역 목록 API 확인 | 확인 결과를 §6에 기록 | 45분 |
| D0-2 | `domain/*` 일곱 파일(온보딩·역 순서 포함) + 단위 테스트 | 테스트 통과 | 1시간 15분 |
| D0-3 | `store`, `engine`(틱·핑·복구·outbox), `messages`, FakeMessenger, 시나리오 테스트 | 하루 시나리오 테스트 통과 | 1시간 |
| D0-4 | `messenger/telegram.py`, `main.py`, `/start`, 허용 목록, 오류 처리 | 개발용 봇으로 **실제 경로** 무승차 리허설: 지금 시각에 [나가요] → 목표 열차 선정 → 그 열차가 실제로 승차역을 떠나는지 API로 확인 → 자동 탑승 → 하차역 실제 도착 관측 vs 알림 시각 비교 | 1시간 |
| D0-5 | Dockerfile, `docker-compose.yml`, Windows 설치 README, 배포용 압축본. (오늘 밤 사용자가 집 데스크탑에 설치) 사용자 온보딩 | 데스크탑에서 컨테이너 기동, 지인이 온보딩을 마치고 테스트 알림 수신, `/status`의 내일 핑 시각 확인 | 45분 + 설치 |

## 9. 테스트

- 단위: 후보 열차 교집합(종착·지선 제외), 요일 구분(평일·토·일·2026-12-25), 지연 계산(상태별 기준 시각, 오래된 관측, 중앙값 대체), 출발 판단 경계값(slack이 rem_walk+margin, rem_walk, rem_run과 같을 때, elapsed > walk), 자동 탑승 감지, ETA·알림 시각·마감, 전이 표 전체
- 시나리오(FakeClock + FakeMessenger + 고정 응답): 정상(나가요→CALM→3·2·1→자동 탑승→1차→2차→확인→피드백), RUN 판정 후 [다음 열차], [나가요] 없이 [탔어요], 실시간 끊김 → 시간표 기준, 재시작(카운트다운 중, 2차 직전), [확인]과 반복 경합, 공휴일, TZ=UTC 자정 근처
- 실제 리허설(무승차): 개발용 봇·실제 경로·실제 API로 [나가요]부터 하차역 도착 관측까지. 열차를 직접 타지 않아도 목표 열차 출발과 하차역 도착이 API에 찍히므로 알림 시각을 검증할 수 있다
- 가능하면 오늘 저녁 실제 경로를 직접 한 번 타 본다(2호선은 자정 무렵까지 운행)
- 추가 단위·시나리오: 시발·종착·자정 넘김 행 파싱, 같은 번호 두 회차, 반대 방향 열차 제외, 상태 3 지연, 멈춘 열차 지연 증가, 근접 매칭 안 함(번호 불일치 → 시간표 기준), 목표 유지(출발 시각이 지나도 출발 증거 먼저 처리), 하류 역 관측으로 자동 탑승, MISS 후 원래 열차를 탄 경우 이른 열차로 잡힘, 판정 흔들림(두 틱 규칙), 3·2·1 밀림 시 한 건, [확인] 후 도착 관측까지 추적, 통과 관측 시 남은 알림 닫기, claimed 고아 → unknown → 하차 알림 1회 재전송, 핑 outbox 기준 복구, 오류 응답 평면 형태, 키 마스킹
- 온보딩: 역 이름 정확 일치·"역" 접미사·후보 버튼, 여러 호선 역, 방향 선택 → INOUT_TAG 판정(인접 두 역 시간표), 순환선 하차역 역 수 계산, 지선·환승 경로 거부, 거리 → 도보·뛰기 시간, 시각 세 형식, 재시작 후 이어하기, 30분 초기화, 세션 중 재등록 차단
- 린트: tz 없는 `datetime.now()`·`date.today()` 금지 검사

## 10. 지표 (N ≤ 3일, 일별 보고)

| 지표 | 정의 | 데이터 |
|---|---|---|
| 출발 카운트다운 정확도 | 1분 전 알림 시각 vs 목표 열차의 실제 승차역 도착(위치 기록) | outbox + positions |
| "천천히"인데 놓침 | CALM이었는데 [다음 열차] 또는 다른 열차 탑승 | sessions, events |
| 하차 알림 적시성 | 실제 하차역 도착(위치 기록) − 1차·2차 발송 | outbox + positions |
| 알아차림 | 2차 발송 → [확인] 시간 | outbox.acked_at |
| 역 확인 횟수 | 금요일 자가 보고 vs 온보딩 기준값 | weekly_feedback, users |
| 직접 사용 | 출근일 중 [나가요]를 누른 날 | sessions |
| 계속 쓸래요 | 금요일 답 | weekly_feedback |

한계: 1명·3일, 자가 보고, 텔레그램(채널 효과 분리 불가), 예측과 채점이 같은 위치 데이터를 씀(지연 반영 예측 vs 사후 관측이라 완전한 순환은 아님).

## 11. 운영

### 호스트: 집 Windows 데스크탑 (오늘 밤 직접 설치)

- Docker Desktop(WSL2)에 컨테이너 1개, `docker compose up -d`. SQLite는 compose 볼륨 `commute-data:/data`
- 봇은 밖으로 요청만 보내므로 공유기 포트 개방·도메인·HTTPS 없음
- **Windows 설정 체크리스트** (README에 단계별로 넣는다)
  1. 전원: 절전·최대 절전 "안 함", 화면 끄기만 허용
  2. Docker Desktop: "Start Docker Desktop when you sign in" 켜기, 컨테이너 `restart: always`
  3. 재부팅 후 자동 로그인(netplwiz). Docker Desktop은 로그인해야 뜬다
  4. Windows Update 사용 시간: 05:00~23:00 (출근 시간대 재부팅 방지)
  5. 가능하면 BIOS "Restore on AC Power Loss" = Power On
  6. 시간 동기화 켜짐 확인 (설정 → 시간 및 언어)
- 코드 옮기기: 오늘 이 Mac에서 만든 프로젝트를 압축 파일(또는 개인 git 저장소)로 데스크탑에 옮긴다. `.env`(토큰·키)는 데스크탑에서 직접 만들고 압축·저장소에 넣지 않는다
- 집 장비라 정전·인터넷 장애·업데이트 재부팅 때 멈출 수 있다. 완화: 시작 시 개발자에게 "재시작됨" 알림, 탑승 답장에 도착 예정·첫 알림 시각. 외부 생존 감시는 TODOS P1

### 공통

- 단일 인스턴스: `/data/bot.lock` flock, 텔레그램 `Conflict` 시 종료. 개발·리허설은 이 Mac에서 개발용 봇 토큰으로
- 평일 07:30~09:30 배포·재시작 금지
- 재시작 복구: 시작 시 오늘(KST)을 다시 계산. 핑은 outbox 기준으로 1회 복구. 활성 세션은 틱 재개
- 발송: §5.8 발송 계약
- 로그: JSON 한 줄, `httpx`·`telegram` 로거 WARNING(URL에 토큰·키), `.dockerignore`에 `.env`
- 서울 API 두 곳은 http(평문)이고 키가 URL 경로에 들어간다. 키는 이 봇 전용으로 쓰고, 유출 시 재발급한다
- 개발자 알림: 시작(재시작 포함), 처리 안 된 예외, 예산 80%, 허용 목록 밖 `/start`(chat_id 포함, 하루 3회), 시간표 조회 실패
- 롤백: 이전 압축본(또는 git 태그)으로 다시 `docker compose up -d --build`. 스키마는 추가만

## 12. 리스크

| 리스크 | 영향 | 대응 |
|---|---|---|
| 실시간 `trainNo` ≠ 시간표 `TRAIN_NO` | 지연 계산 불가 | D0-1에서 첫 확인. 안 맞으면 근접 매칭 없이 "중앙값/시간표" 근거 + 큰 오차 여유로 배포, 미검증으로 명시 |
| `recptnDt`가 상태 전이보다 늦게 찍힘 | 지연 과대 → 알림이 늦음 | D0-1 연속 폴링으로 확인, 늦으면 보정값 |
| 순환선 방향 혼동 | 반대 방향 열차로 계산 | 방향 값 설정 고정 + 시작 시 검증 |
| 피크 시간 특성 미확인 | 첫 아침 판정 오차 | 첫 실사용 결과로 오차 여유 조정(D1) |
| 관측 뒤 지연이 커짐 (서행) | 카운트다운·하차 알림이 이름 또는 늦음 | 늦음 방향이 위험 → 하차는 safety로 이르게, 카운트다운은 다음 열차 항상 표시 |
| 시간표 API 장애 | 후보 열차 없음 | 캐시 사용(시간표는 거의 안 바뀜), 캐시도 없으면 실시간 위치만으로 "다음 열차 N정거장 전" 안내 |
| 서울 실시간 키 발급 지연 | 지연 반영 불가 | 시간표 기준으로 동작, 표시 |
| 실제 경로 미수신 | 배포 불가 | 배포 차단 조건 |
| 집 데스크탑 정전·인터넷·업데이트 재부팅 | 핑·알림 없음 | §11 Windows 체크리스트, 재시작 알림, 탑승 답장에 도착 예정·첫 알림 시각, TODOS P1 외부 생존 신호 |

## 13. NOT in scope

| 항목 | 이유 | 갈 곳 |
|---|---|---|
| 추가 경로 알림 (퇴근길, 경로 여러 개, 두 번 이상 환승) | 사용자 지시: 추후 개발. 한 번 환승은 v2.3에서 포함 | TODOS |
| LLM 자연어 등록 | 버튼 온보딩으로 충분 | TODOS |
| 카카오톡 | 채널 개설·심사 시간 | TODOS |
| 퇴근길, 혼잡도, GPS·앱·위젯, 다중 사용자 | 기획서 범위 밖 | TODOS |
| 코드 없는 기준선 비교 | 3일로 A/B 불가 | TODOS |
| 녹화·리플레이 프레임워크 | 사용자 지시: 녹화 불필요. 테스트는 오늘 받은 실제 응답 고정 데이터로 | 없음 |
| CI/CD | 수동 배포로 충분 | TODOS |

## 14. What already exists

| 하위 문제 | 기존 자산 | 이 계획에서 |
|---|---|---|
| 열차별 기본 시간표 | 서울 열린데이터 `SearchSTNTimeTableByIDService` (확인됨) | 사용, 캐시 |
| 실시간 열차 위치 | `realtimePosition` (확인됨) | 지연 계산 |
| 역 코드 | `SearchInfoBySubwayNameService` (확인됨) | 시작 시 조회 |
| 예약 실행 | PTB JobQueue | 핑 1개 + 세션 틱 |
| 공휴일 | `holidays` (KR) | 사용 |
| 하차 알림 앱 | 또타·하차벨·지하섬·지금고 | 비교 대상 |

---

# /autoplan 리뷰

> **v2 개정 안내**: 아래 Phase 1·3 기록은 v1 기준이다. v1에서 뺐던 출발 카운트다운과 [출발] 버튼은 사용자 지시로 v2에서 [나가요] 기점 자동화로 복원됐고, 예약 잡 모델은 틱 모델로 바뀌었다. 바뀐 판단은 맨 아래 "v2 재검토"와 Decision Audit Trail #44 이후에 있다.

## Phase 0: 입력

- 레포: 빈 폴더, git 아님. CLAUDE.md·TODOS.md 없음. 기존 코드 0줄.
- 설계 문서: `~/.gstack/projects/sub/`에 없음. gist 기획 질문지가 office-hours 산출물 역할을 하므로 /office-hours는 생략 (결정 #1).
- UI 범위: 없음. 텔레그램 메시지와 인라인 버튼뿐, 렌더링 화면 없음. Design phase 생략, 대화 UX 엣지 케이스는 CEO Section 4 (결정 #2).
- 로드한 리뷰 스킬: `plan-ceo-review`, `plan-eng-review`. gstack 공용 bin(`gstack-slug`, `gstack-review-log`)이 설치돼 있지 않아 slug=`sub`, branch=`no-branch`로 대체하고 리뷰 로그는 `~/.gstack/projects/sub/`에 직접 쓴다.

## Phase 1: CEO 리뷰 (모드: SELECTIVE EXPANSION, 접근 B → 전제 게이트 후 D0 압축)

### 경쟁 지형

- 기능은 이미 시장에 있다: 또타지하철 위치 기반 도착역 알림, 열린데이터 활용 앱 '하차벨'(실시간 위치 기반 출퇴근 하차 알림)·'지하섬'·'지금고'(출근 알람).
- Layer 1: GPS 또는 수동 설정 하차 알림. Layer 2: 실시간 위치 기반 앱도 있음. **Layer 3**: 사용자가 앱을 버린 이유는 정확도가 아니라 시작 비용이다. 승부처는 시작 비용 0(선발송, 등록 1회, 탭 한 번, 잊어도 봇이 물음)이고 실시간 정확도 경쟁이 아니다.

### 0A. 전제 (게이트 통과)

| # | 전제 | 판정 | 게이트 |
|---|---|---|---|
| P1 | 문제는 역을 놓치는 것이 아니라 매일의 주의력 비용 | 타당 | 동의 |
| P2 | 기존 앱 실패 원인은 까먹음·귀찮음 | 타당 | 동의 |
| P3 | 먼저 말 거는 봇이면 텔레그램이어도 매일 씀 | 가정, 2주 안 검증 | 동의 (한계로 명시: 채널 효과 분리 불가) |
| P4 | 실시간 추적은 보조일 수 있음 | 의심 → 그림자 기록으로 결정 | 동의 |
| P5 | 카카오는 이번 범위에서 뺌 | 조건부 | 동의 (근거는 비용 → 개설·심사 시간으로 정정) |
| P6 | 대화 등록은 마지막 | 과잉 | 동의 → 챌린지 이후로 |
| P7 | 실행자·일정 | 미결 | **"오늘 배포 필요"** → §0 일정 |

아무것도 안 하면: 사용자는 지금도 역을 지나치지 않는다. 잃는 건 매일 출근길의 쉬는 시간이다. 통증은 진짜지만 작고, 실험 비용(CC로 반나절)도 작아서 진행한다.
코드 없는 대안: 평일 07:55 폰 알람 + 기존 앱 하차 알림. "까먹어"는 풀고 "귀찮아"는 남는다. 이번에는 비교하지 못하고 TODOS로 남긴다.

### 0B~0F 요약

- 0B 기존 자산: §14.
- 0C 12개월 이상향: 현재(앱을 열고 매일 설정, 결국 손으로 역 확인) → 이 계획(1인용 봇, 탭 한 번, 시간표 하차 알림, 그림자 기록과 지표 축적) → 이상향(출근 습관을 아는 비서: 사용자별 구간 학습, 지연 선제 안내, 환승, B2B 배포). 이 계획은 이상향 방향이고 메신저 어댑터·원시 기록·순수 도메인 함수가 다음 재료다.
- 0C-bis 대안: A 시간표 전용 봇(S, 낮음) / B 단계형 하이브리드(M, 중간) / C 다중 사용자 플랫폼(XL, 높음). B를 골랐고, 전제 게이트("오늘 배포") 후 D0 = A + 그림자 기록 + 지표가 됐다. 실시간 투자는 12/12에 데이터로 정한다.
- 0D 복잡도: D0 파일 약 30개(테스트 포함), 서비스 4개(engine, store, messenger, seoul client). 그린필드라 기준(8파일)을 넘는 게 정상이고 파일당 책임 하나. 확장 후보 E1 → P4로 이동, E2·E3 승인, E4~E8 TODOS.
- 0E 시간대별: 1시간차 route.yaml·시계 주입(결정됨) / 2~3시간차 ETA 갱신과 알림 잡 경쟁, 추정 탑승 재기준 시 잡 재예약(Eng에서 확정) / 4~5시간차 버튼 중복 탭·재시작 복구·텔레그램 Conflict / 6시간차+ 리플레이 스냅샷의 시간 의존.
- 0F 모드: SELECTIVE EXPANSION, 접근 B의 D0 압축판.

### Step 0.5: 외부 의견

**CODEX SAYS (CEO, 전략 도전)** 요지:
1. "버튼을 잊는다"에서 "열차를 추정해도 된다"로 건너뛰었다. 한 배차 이른 알림도 사용자를 다시 역 확인하게 만든다. 탑승 직후 한 번 누르는 방식과 무응답 추정을 비교해야 한다.
2. 비교 대상을 약하게 잡았다. 기존 앱의 가장 짧은 설정 흐름, 기본 타이머와 비교해야 한다. 재정의: "어느 열차를 탈지 알려 준다"가 아니라 "탑승 후 내릴 준비까지 폰을 볼 이유를 없앤다". 3·2·1분 출발 알림은 확인 부담을 늘린다.
3. 텔레그램 실험은 제품 실패와 채널 실패를 가를 수 없다.
4. 지표가 약하다. 지나침 0회는 원래 0이었고, 버튼 반응은 알아차림과 다르며, 같은 위치 피드로 예측과 채점을 하면 순환이다. 알아차린 시점과 역 확인 횟수를 보라.
5. 카카오 비용 계산은 출발 카운트다운까지 보낸다는 가정이다. 하차 알림만이면 월 300~600원. 범용 등록과 출발 기능을 먼저 짓는 것이 6개월 뒤 후회할 결정이다.

**CLAUDE SUBAGENT (CEO, 독립 검토)** 요지:
1. (Critical) 계획에 날짜가 없다. 남은 출근일은 12/9~12/11 사흘인데 P0 녹화에 이틀을 쓰면 측정일이 0~1일. 오늘 밤 선발송 + 시간표 하차 알림만 배포하라.
2. (Critical) 12/2에 받기로 한 경로가 12/8에도 없다. 수요 신호로 기록하라.
3. (High) [출발]을 안 누르면 그날이 통째로 날아간다. opt-out 기본값으로 바꿔라.
4. (High) 출발 카운트다운은 통증과 먼 어려운 일. P3을 빼고 P4는 데이터가 요구할 때만.
5. (High) 카카오 제외 근거가 어긋났다. 실제 장벽은 채널 개설·심사. "나에게 보내기" API를 검토하라.
6. (High) 코드 없는 기준선(폰 알람 + 기존 앱 즐겨찾기)을 검토하지 않았다.
7. (Medium) 1명용 과잉 설계. 키 하나로 15명 한계라 B2B 가설을 받칠 수 없다. P5 삭제.
8. (Medium) N=3, 자가 보고로는 결론이 안 난다. "챌린지 끝나고 봇 꺼도 돼요?"라는 정성 질문으로 판정하라.

```
CEO DUAL VOICES — CONSENSUS TABLE:
═══════════════════════════════════════════════════════════════
  Dimension                            Claude   Codex    Consensus
  ──────────────────────────────────── ──────── ──────── ─────────
  1. Premises valid?                    No       Partial  CONFIRMED (우려: 추정 탑승, 채널)
  2. Right problem to solve?            Partial  Partial  CONFIRMED (재정의 채택: 탑승 후 폰 볼 이유 제거)
  3. Scope calibration correct?         No       No       CONFIRMED (출발 카운트다운·대화 등록 제외, D0 압축)
  4. Alternatives sufficiently explored? No      No       CONFIRMED (코드 없는 기준선 → TODOS, 한계 명시)
  5. Competitive/market risks covered?  No       No       CONFIRMED (차별점은 시작 비용 0 하나뿐임을 명시)
  6. 6-month trajectory sound?          No       No       CONFIRMED (범용 등록 선투자 중단)
═══════════════════════════════════════════════════════════════
DISAGREE (→ 최종 게이트 선택 사항): 탑승 추정. Claude는 더 공격적으로(opt-out, 아무 탭 없이 평소 열차 가정),
Codex는 반대로(추정 대신 탑승 직후 한 번 누르기). v1은 중간안: 탭이 기본, 잊으면 봇이 묻고, 그래도 없으면 추정 + 표시 + 재기준.
```

반영: v0 → v1 재작성(§0 일정, §1 목표 재정의, C3·C7·C8·C9, §10 지표 교체, §13 범위 정리).

### Section 1: Architecture

```
  [Telegram] ⇄ messenger/telegram ─┐
                                    ▼
  [JobQueue] ──────────────▶ engine ──▶ domain/session.transition ──▶ effects
                                │            domain/ride (ETA)          │
                                │            domain/route (config)      │
                                ├──▶ store (SQLite) ◀───────────────────┘
                                └──▶ seoul/client ─ budget ──▶ [서울 API]  (그림자 기록, 알림 경로 밖)
```

- 결합: 알림 경로(engine → domain → messenger)는 서울 API에 의존하지 않는다. 그림자 기록이 실패해도 알림은 영향 없음. 이 분리가 D0의 핵심 설계다.
- 단일 장애점: 프로세스 1개와 SQLite 파일 1개. 사용자 1명이라 수용하되, 프로세스 다운은 Failure Modes에서 다룬다.
- 10배 부하(사용자 10명): JobQueue 잡 하루 100개, 그림자 기록 400건/일 → 일 예산 1,000건에 근접. 사용자 수가 아니라 노선 단위로 폴링을 공유하면 해결(TODOS, 다중 사용자 때).
- 보안 경계: 인바운드 포트 없음. 입력은 텔레그램 업데이트뿐이고 허용 chat_id만 처리.
- 롤백: 이전 이미지 재배포 1분. 스키마는 열 추가만.
- 데이터 흐름 4경로 (하차 알림):

```
  [탔어요] 탭 ──▶ session(RIDING, boarded_at) ──▶ ride.eta() ──▶ Schedule(alert1, alert2) ──▶ Send
     │nil: 버튼 없이 텍스트 "탔어" → 같은 이벤트로 처리
     │empty: 출근일이 아니고 세션 없음 → 임시 세션 생성
     │error: segments 구간 없음 → 시작 시 RouteConfigError로 이미 차단 (런타임엔 도달 불가)
     └stale: 어제 버튼 → "지난 출근이에요"
```

발견 1건: ETA 재계산(추정 → [지금 탔어요]) 시 이미 예약된 알림 잡을 취소하고 다시 예약해야 한다. 잡 이름을 `{session_id}:{kind}:{seq}`로 고정해 `Cancel` 후 `Schedule`하면 된다 (자동 결정, P5).

### Section 2: Error & Rescue Map

```
  CODEPATH                    | 무엇이 잘못되나                 | 예외
  ----------------------------|--------------------------------|-------------------------------
  messenger.telegram.send     | 네트워크 끊김·타임아웃            | telegram.error.NetworkError, TimedOut
                              | 너무 많이 보냄                   | telegram.error.RetryAfter
                              | 사용자가 봇 차단                  | telegram.error.Forbidden
                              | 다른 인스턴스가 polling 중         | telegram.error.Conflict
  callback 처리               | 지난 세션 버튼                   | StaleSession (자체)
                              | 형식이 다른 callback_data        | InvalidCallback (자체)
                              | 허용 안 된 chat                  | UnauthorizedChat (자체)
  route 로드 (시작 시)          | 역 이름 오타, 구간 누락            | RouteConfigError (자체)
  store                       | DB 잠김                         | sqlite3.OperationalError
                              | 같은 알림 두 번                  | sqlite3.IntegrityError
  engine 재시작 복구            | 이미 지난 알림                   | (논리) past-due
  seoul.client (그림자)         | 타임아웃·5xx                    | httpx.TimeoutException, httpx.HTTPStatusError
                              | 오류 코드 응답(한도·데이터 없음)    | SeoulApiError (자체, code 포함)
                              | JSON 깨짐·필드 변경               | json.JSONDecodeError, pydantic.ValidationError
                              | 일 예산 초과                     | BudgetExceeded (자체)

  예외                          | 처리 | 처리 방법                                   | 사용자에게
  ------------------------------|------|---------------------------------------------|---------------------------
  NetworkError(연결 전)          | Y    | 발송 마감 안에서 2회 재시도(10초 안), 실패 시 outbox=unknown + 개발자 알림 | 알림 지연 또는 누락 (개발자가 앎)
  TimedOut(수락 불명)            | Y    | 하차 알림만 마감 안에서 1회 재전송(중복 감수), 핑·재질문은 재전송 안 함 (선택 사항 #3) | 하차 알림이 두 번 올 수 있음
  BadRequest "not modified"/"query is too old" | Y | 무시                       | 없음
  RetryAfter                    | Y    | retry_after만큼 대기 후 1회                    | 지연
  Forbidden                     | Y    | 세션 CANCELLED, 개발자 알림                     | 없음 (차단했으므로)
  Conflict                      | Y    | 프로세스 종료(exit 1) + 로그. 재시작 정책이 단일 인스턴스를 보장해야 함 | 없음
  StaleSession                  | Y    | answerCallbackQuery("지난 출근이에요")           | 토스트
  InvalidCallback               | Y    | answerCallbackQuery("다시 눌러 주세요") + 로그    | 토스트
  UnauthorizedChat              | Y    | 무응답 + 로그(chat_id만)                        | 없음
  RouteConfigError              | Y    | 시작 거부(exit 1), 메시지에 잘못된 역·구간 명시      | 배포 실패로 드러남
  OperationalError              | Y    | 0.2s 간격 3회 재시도, 실패 시 예외 전파 + 개발자 알림 | 해당 동작 실패
  IntegrityError (alerts_sent)  | Y    | 이미 보낸 것으로 보고 건너뜀                       | 중복 없음
  past-due                      | Y    | 보내지 않고 skipped_past_due 기록                | 그 알림 없음 (재시작 알림으로 개발자가 앎)
  httpx.* / SeoulApiError       | Y    | 기록 후 다음 주기에 재시도. 연속 5회 실패면 그날 그림자 기록 중지 + 개발자 알림 | 없음 (알림 경로 밖)
  JSONDecodeError / ValidationError | Y | 원문은 raw_snapshots에 저장, 파싱 실패 기록        | 없음
  BudgetExceeded                | Y    | 그림자 기록 중지 + 개발자 알림                     | 없음
```

`except Exception`은 telegram `Application.add_error_handler` 한 곳에만 두고, 거기서도 전체 맥락(update, session_id, 상태)을 기록한 뒤 개발자에게 알린다. GAP 없음.

### Section 3: Security & Threat Model

| 위협 | 가능성 | 영향 | 대응 |
|---|---|---|---|
| 모르는 사람이 봇을 찾아 메시지·버튼 남발 | 중 | 낮음 | 허용 chat_id 외 무응답 (`UnauthorizedChat`) |
| 봇 토큰 유출 | 낮음 | 높음 (봇 탈취) | 환경변수만, 로그에 토큰 미출력, BotFather로 재발급 가능 |
| 서울 API 키 유출 | 낮음 | 중 (예산 소진) | 환경변수, 예산 가드 |
| callback_data 위조 | 낮음 | 낮음 | 허용 chat 확인 후 `session_id`가 그 chat의 오늘 세션인지 검증 |
| 출근 패턴(위치·시각) 노출 | 낮음 | 중 | SQLite는 호스트 볼륨에만, 외부 전송 없음, 로그에 경로 정보 대신 session_id |
| 의존성 | 낮음 | 중 | python-telegram-bot, httpx, pydantic, holidays, PyYAML(`safe_load`만) 모두 활발히 유지됨. 버전 고정 |

LLM이 D0에 없어 프롬프트 인젝션 면은 없다. 높음 등급 미해결 0건.

### Section 4: Data Flow & Interaction Edge Cases

```
  텔레그램 업데이트 ──▶ 허용 chat? ──▶ callback 파싱 ──▶ 오늘 세션? ──▶ transition ──▶ store ──▶ effects
        │                 │               │                 │              │             │          │
     [중복 전달]        [미허용→무시]   [형식 오류→토스트]  [지난 세션→토스트] [금지 전이→무시·기록] [잠김→재시도] [전송 실패→재시도]
```

| 상호작용 | 엣지 케이스 | 처리 | 방법 |
|---|---|---|---|
| [탔어요] | 두 번 탭 | Y | RIDING에서 같은 이벤트는 무시 (멱등) |
| [탔어요] | 핑 전에 "탔어" 입력 | Y | 출근일이면 오늘 세션을 만들고 RIDING |
| [탔어요] | 추정 탑승 뒤 탭 | Y | [지금 탔어요]와 같이 탑승 시각 재설정, 알림 재예약 |
| [오늘 쉼] | RIDING 뒤 탭 | Y | 버튼이 이미 사라짐(편집). 텍스트면 "타고 계신 출근을 취소할까요? [취소]" |
| [확인] | 3회 반복 끝난 뒤 탭 | Y | 조용히 acked_at 기록 |
| 피드백 | 답 안 함 | Y | 60분 뒤 DONE, 빈 값 저장 |
| 재시작 | 출근 중 프로세스 재시작 | Y | 복구 + 지난 알림 건너뜀 + 개발자 알림 |
| 휴일 | 공휴일에 출근 | Y | 핑 없음, "탔어" 입력으로 임시 세션 |
| 알림 무음 | 사용자 폰이 텔레그램 무음 | 부분 | `/start` 테스트 알림으로 1회 확인, 이후는 [확인] 반응 시간으로 관찰 |
| 시각 | 호스트 TZ가 UTC | Y | 전부 Asia/Seoul로 계산, 테스트에서 TZ=UTC로 실행 |

발견: "출근 시각이 지났는데 사용자가 늦게 나감"이면 탑승 예상 시각의 재질문이 너무 이르다. [아직요]가 이를 흡수한다(WAITING, 추정 안 함). 처리됨.

### Section 5: Code Quality

- 구조: 순수 도메인(`domain/`)과 I/O(`engine`, `store`, `messenger`, `seoul`)를 나눴다. 테스트 가능성이 이 분리에서 나온다.
- DRY 위험: 문구가 engine과 messages에 흩어질 수 있다 → 문구는 `messages.py`에만 둔다. 시각 계산이 engine에 새지 않게 ETA·알림 시각은 `ride.py` 함수 하나(`alert_times(eta)`)에서만 낸다.
- 과설계 점검: 메신저 프로토콜은 구현 2개(telegram, fake)라 정당. 플러그인 구조·DI 컨테이너는 만들지 않는다.
- 저설계 점검: callback_data 버전 접두사(`v1:`)를 둬서 버튼 형식이 바뀌어도 옛 버튼을 구분한다.
- 복잡도: `transition()`은 상태 × 이벤트 분기가 많다. 상태별 핸들러 dict(`HANDLERS[state][event]`)로 나눠 함수 하나의 분기를 5개 이하로 유지한다.

### Section 6: Test Review

```
  NEW UX FLOWS:        /start(기준값·테스트 알림), 핑 → [탔어요], 재질문 → [탔어요]/[아직요], 추정 탑승 → [지금 탔어요],
                       하차 1차·2차·[확인], 피드백 2문항, [오늘 쉼], [취소], 금요일 요약, /status
  NEW DATA FLOWS:      route.yaml+segments.csv → Route, 탭 → 세션 → ETA → 알림 예약, 그림자 기록 → raw_snapshots → report
  NEW CODEPATHS:       전이 표 전체, 공휴일·주말 판단, 재시작 복구, 예산 가드
  NEW BACKGROUND JOBS: daily ping, prompt, assume, alert1, alert2×3, feedback, weekly summary, shadow poll
  NEW INTEGRATIONS:    Telegram Bot API, 서울 실시간 위치 API
  NEW ERROR PATHS:     Section 2 표 전체
```

상세 테스트 다이어그램과 파일별 테스트는 Eng 리뷰 Section 3과 테스트 계획 산출물에서 확정한다. 2am 금요일 테스트: "재시작이 RIDING 중에 일어나도 1차·2차 알림이 정확히 한 번씩 간다". 적대적 QA 테스트: "callback 두 개가 동시에 같은 세션에 들어온다". 카오스 테스트: "텔레그램 전송이 1차 알림에서 실패하고 2차 전에 복구된다".

### Section 7: Performance

사용자 1명, 하루 잡 10개 안팎, 그림자 기록 하루 약 40건이라 성능 문제는 없다. 확인한 것: SQLite 쓰기는 이벤트당 1~2건, `sessions(chat_id, date)`·`alerts_sent(session_id)`에 유일 인덱스. 느린 경로 1위는 텔레그램 전송(p99 약 1초)이고 알림 시각 정확도에 영향이 없다. APScheduler `misfire_grace_time`을 60초로 둬서 잠깐 밀린 잡은 보내고, 그보다 늦으면 past-due로 처리한다.

### Section 8: Observability

- 로그: JSON 한 줄(`ts, level, session_id, state, event, effect`). 토큰·경로 원문 없음.
- 지표: `scripts/report.py` 일별 출력(§10 표 전부).
- 알림(개발자 chat): 시작, 처리 안 된 예외, 예산 80%, 핑 발송 실패, 그림자 기록 중지.
- `/status`(개발자만): 오늘 세션 상태, 예약된 잡 목록, 오늘 API 호출 수, 마지막 오류.
- 디버깅: 3주 뒤 버그 보고가 와도 `events` + `alerts_sent` + `raw_snapshots`로 그날을 재구성할 수 있다.
- 런북: Conflict(두 인스턴스) → 오래된 컨테이너 중지 / 핑 안 옴 → `/status`로 잡 확인 후 재시작 / 알림 늦음 → report로 구간 오차 확인 후 segments 보정.

### Section 9: Deployment & Rollout

- 마이그레이션: `CREATE TABLE IF NOT EXISTS`만. 락·다운타임 없음.
- 기능 플래그: 환경변수 `SHADOW_ENABLED`(그림자 기록), `ASSUME_BOARDING`(추정 탑승). 둘 다 끄면 순수 탭 방식으로 동작.
- 순서: 이미지 빌드 → 기존 컨테이너 중지 → 새 컨테이너 시작 → 개발자 chat에 시작 알림 확인 → `/status`.
- 롤백: 이전 태그로 같은 순서. 1분.
- 배포 금지 시간: 평일 07:30~09:30.
- 배포 후 확인: 5분 안에 시작 알림, `/status` 정상, 개발자 chat으로 가속 시나리오 1회.

### Section 10: Long-Term Trajectory

- 기술 부채: 경로 하드코딩(의도적), 순환선 방향 미지원, 사용자 1명 가정(`route.yaml`에 사용자 1명). 모두 TODOS에 적었다.
- 경로 의존성: 도메인이 순수 함수라 실시간 ETA(P4)는 `ride.py`에 함수 하나를 더하는 일이고, 카카오는 `messenger/` 구현 하나를 더하는 일이다.
- 되돌리기 쉬움: 5/5. 작고 독립적이다.
- 1년 뒤 새 개발자: PLAN.md + 상태머신 다이어그램(`session.py` 주석에도 둔다)으로 이해 가능.

### CEO 필수 산출물

**Dream state delta**: 이 계획이 끝나면 "1인용, 탭 한 번, 시간표 하차 알림 + 실시간 그림자 기록과 지표"까지 간다. 이상향과의 차이는 사용자별 구간 학습, 실시간 보정, 지연 안내, 환승, 다중 사용자, 채널 선택이다. 모두 TODOS에 있고, 그림자 기록이 학습·보정의 첫 데이터다.

**Failure Modes Registry**

```
  CODEPATH              | FAILURE MODE                         | RESCUED? | TEST? | USER SEES?            | LOGGED?
  ----------------------|--------------------------------------|----------|-------|-----------------------|--------
  daily ping            | 프로세스가 출근 전에 죽어 재시작 안 됨     | N        | N     | 핑 없음 (Silent)        | N        ← CRITICAL GAP → 재시작 정책 always + 외부 생존 신호(TODOS: dead man's switch). D0 완화: 호스트 재시작 정책 필수
  daily ping            | 공휴일 판단 오류                       | Y        | Y     | 핑 없음/엉뚱한 핑       | Y
  alert1/alert2         | 텔레그램 전송 실패                      | Y (재시도) | Y   | 지연, 최악 누락          | Y + 개발자 알림
  alert 시각            | 구간 시간 데이터가 실제보다 짧음/김         | 부분      | Y     | 이르거나 늦은 알림        | Y (report)
  추정 탑승              | 실제로 훨씬 늦게 탐                      | Y ([지금 탔어요]) | Y | 이른 알림 + "추정" 표시 | Y
  재시작 복구             | 활성 세션 잡 미복구                      | Y        | Y     | 알림 누락 방지           | Y
  callback              | 동시 탭 두 개                          | Y (멱등)  | Y     | 한 번만 처리             | Y
  그림자 기록             | API 실패·파싱 실패                      | Y        | Y     | 없음 (알림 경로 밖)       | Y
  배포                  | 두 인스턴스 동시 실행                     | Y (exit)  | N     | 일시적 무응답            | Y
```

CRITICAL GAP 1건: 프로세스가 죽고 다시 안 뜨면 사용자는 핑이 없다는 것만 알게 된다. D0 완화는 호스트 재시작 정책(always)과 시작 알림이고, 완전한 해결(외부 생존 신호)은 TODOS P1.

```
  +====================================================================+
  |            MEGA PLAN REVIEW — COMPLETION SUMMARY                   |
  +====================================================================+
  | Mode selected        | SELECTIVE EXPANSION (게이트 후 D0 압축)         |
  | System Audit         | 빈 폴더, 경쟁 앱 4종 확인, 차별점=시작 비용 0      |
  | Step 0               | 접근 B, 전제 6개 동의, "오늘 배포" → v1 재작성    |
  | Section 1  (Arch)    | 1 issue (ETA 재계산 시 잡 재예약) → 해결          |
  | Section 2  (Errors)  | 17 error paths mapped, 0 GAPS                |
  | Section 3  (Security)| 6 threats, 0 High 미해결                       |
  | Section 4  (Data/UX) | 10 edge cases mapped, 0 unhandled (1 부분)     |
  | Section 5  (Quality) | 3 issues → 모두 규칙으로 해결                    |
  | Section 6  (Tests)   | Diagram produced, 상세는 Eng                    |
  | Section 7  (Perf)    | 0 issues                                      |
  | Section 8  (Observ)  | 0 gaps (런북 3개)                               |
  | Section 9  (Deploy)  | 2 risks (Conflict, 배포 시간) → 절차로 해결        |
  | Section 10 (Future)  | Reversibility: 5/5, debt items: 3             |
  | Section 11 (Design)  | SKIPPED (no UI scope)                         |
  +--------------------------------------------------------------------+
  | NOT in scope         | written (7 items)                              |
  | What already exists  | written                                       |
  | Dream state delta    | written                                       |
  | Error/rescue registry| 17 paths, 0 CRITICAL GAPS                      |
  | Failure modes        | 9 total, 1 CRITICAL GAP (프로세스 다운 무감지)     |
  | TODOS.md updates     | Eng 단계에서 일괄 작성                            |
  | Scope proposals      | 8 proposed, 2 accepted (E2, E3), E1 → P4       |
  | CEO plan             | 이 파일에 기록                                   |
  | Outside voice        | ran (codex + claude subagent)                 |
  | Lake Score           | 9/11 recommendations chose complete option    |
  | Diagrams produced    | 아키텍처, 데이터 흐름, 상태머신, 오류 흐름          |
  | Stale diagrams found | 0 (새 프로젝트)                                  |
  | Unresolved decisions | 2 (호스트, 추정 탑승) → 최종 게이트               |
  +====================================================================+
```

> **Phase 1 complete.** Codex: 5 concerns. Claude subagent: 8 issues. Consensus: 6/6 confirmed, 1 disagreement (탑승 추정) → 최종 게이트. Passing to Phase 3 (Design 생략).

**Phase 2 (Design)**: skipped, no UI scope.

## Phase 3: Eng 리뷰 (FULL_REVIEW, 범위 축소 없음)

### Step 0: 범위 점검

1. **기존 코드**: 레포에 없음. 프레임워크 내장 기능으로 대체한 것: 예약 실행은 PTB JobQueue, 공휴일은 `holidays`, 설정 검증은 pydantic.
2. **최소 변경 집합**: CEO 단계에서 이미 D0로 줄였다. 더 줄이면 그림자 기록(`seoul/`)이 후보지만, 빼면 지표의 정답값이 사라지고 12/12 결정 근거가 없어진다. 유지 (결정 #26).
3. **복잡도**: 파일 약 30개(테스트 7개 포함), 서비스 4개. 기준 초과지만 그린필드이고 CEO 0D에서 판단을 마쳤다. 재론하지 않는다.
4. **검색 확인** ([Layer 1] PTB 공식 문서):
   - **`run_daily(days=...)`의 요일 번호는 v20부터 0=일요일**이다. 계획 §5.1의 `commute_weekdays: [0,1,2,3,4]`(파이썬 관례, 0=월요일)를 그대로 넘기면 **일~목요일에 핑이 간다**. 에러 없이 틀린다. → `days`를 쓰지 않고 매일 실행한 뒤 콜백 안에서 `date.weekday()`와 `holidays.KR`로 출근일을 판단한다 (결정 #27, CRITICAL로 테스트 추가).
   - **JobQueue 기본 시간대는 UTC**다. `Defaults(tzinfo=ZoneInfo("Asia/Seoul"))`를 `Application`에 넣고, 모든 `run_once(when=...)`에는 tz가 붙은 datetime만 넘긴다 (결정 #28).
   - JobQueue 잡은 메모리에만 있다. APScheduler 영속 jobstore 대신 **세션 상태에서 잡을 다시 계산**하는 쪽을 택한다 (explicit over clever, 결정 #29).
5. **TODOS 교차 확인**: TODOS.md 없음 → 이 리뷰에서 새로 쓴다.
6. **완전성**: 테스트는 경로마다 둔다(아래 Section 3). 지름길 없음.
7. **배포 경로**: 산출물이 컨테이너 이미지다. D0는 로컬 빌드 후 호스트에 배포(호스트별 CLI). CI/CD 파이프라인은 TODOS (사용자 1명, 3일).

### Section 1: Architecture

```
                    ┌──────────────────────── main.py ────────────────────────┐
                    │ Application(Defaults(tzinfo=Asia/Seoul))                 │
                    │ handlers: /start /status, CallbackQuery, Text("탔어")    │
                    │ jobs: daily_tick(매일 T-15), engine-scheduled once-jobs  │
                    └───────┬─────────────────────────────────┬───────────────┘
                            ▼                                 ▼
             messenger/telegram.py                       engine.py
             · chat 허용 확인                              · async lock (chat_id)
             · callback 파싱 v1:sid:act ──── Event ───▶   · load → transition → save (await 없음)
             · Send/Edit 구현                            · effects 실행 (await, 재시도)
                            ▲                             · recover_on_startup()
                            └──────── Send/Edit ──────────┤
                                                          ▼
                    domain/session.py ◀── domain/ride.py ◀── domain/route.py ◀── config/route.yaml
                                                                              data/segments.csv
                    store.py (sqlite3, WAL, 단일 연결)      seoul/client.py → budget.py → store.api_calls
```

이슈 (모두 자동 결정):

| # | 이슈 | 결정 | 원칙 |
|---|---|---|---|
| A1 | 같은 세션에 핸들러와 잡이 await 지점에서 끼어들면 읽기-전이-쓰기 사이에 경쟁이 생긴다 | `load → transition → save`는 동기 sqlite로 await 없이 한 덩어리로 실행하고, chat_id별 `asyncio.Lock`으로 감싼다. effects는 커밋 뒤에 실행 | P5 |
| A2 | 알림 전송과 기록 사이에 죽으면 재시작 후 중복 또는 누락 | `outbox`에 선점 → 전송 → sent. 재시작 시 claimed로 남은 건은 unknown 처리. 하차 알림만 마감 안에서 1회 재전송(선택 사항 #3) | P5 |
| A3 | 버튼 콜백에는 탭 시각이 없다. 재시작 중 쌓인 [탔어요]를 늦게 처리하면 탑승 시각이 늦게 잡혀 알림이 늦어진다 | 텍스트 "탔어"는 `message.date`. 시작 후 120초 안에 처리한 콜백은 탑승 시각을 `last_alive_at`으로 두고 "추정" 표시(§5.3). 출근 시간대 배포 금지 | P5 |
| A6 | 잡 취소(`schedule_removal`)는 이미 실행 중인 잡을 멈추지 못한다 | 세션 `version` + 잡 실행 시 잠금 아래 재확인(§5.3). 취소는 최적화일 뿐 정확성은 버전 확인이 보장 | P5 |
| A7 | APScheduler 잡 기본 `misfire_grace_time`이 짧아 루프가 잠깐 막히면 알림이 조용히 빠진다 | 기본값 120초 + `EVENT_JOB_MISSED` 개발자 알림 + 잡 안 발송 마감 재확인 (§11) | P1 |
| A8 | 허용 목록 우회: `CallbackQueryHandler`엔 chat 필터가 없다 | group −1 `TypeHandler`에서 허용 목록 밖이면 `ApplicationHandlerStop`. 버튼의 session.chat_id와 누른 chat 일치 확인 | P1 |
| A9 | 봇 토큰·서울 키가 httpx INFO 로그 URL에 찍힌다 | httpx·telegram 로거 WARNING, `.dockerignore`에 `.env` | P1 |
| A4 | 사용자가 버튼을 탭하면 이전 메시지의 버튼이 남아 다시 누를 수 있다 | 전이 후 해당 메시지의 버튼을 `editMessageReplyMarkup`로 지운다. 지우기 실패는 무시(멱등 전이가 받쳐 줌) | P1 |
| A5 | 그림자 기록 폴링이 알림 잡과 같은 이벤트 루프에서 httpx 타임아웃(기본 5초)을 기다린다 | 타임아웃 3초, 폴링은 별도 잡이라 알림 잡을 막지 않는다. 알림 잡은 그림자 기록 결과를 기다리지 않음 | P5 |

배포 산출물: Dockerfile(python:3.12-slim, `uv sync --frozen`), `restart: always` 정책. 이미지 빌드·푸시는 호스트 CLI로 수동(D0).

### Section 2: Code Quality

| # | 이슈 | 결정 |
|---|---|---|
| Q1 | 시각 계산이 engine·messages·report에 흩어질 위험 | ETA·알림 시각·남은 정거장은 `ride.py` 함수(`timetable_eta`, `alert_times`, `remaining_stations`)에서만 계산. 다른 곳은 호출만 |
| Q2 | 출근일 판단이 ping 잡과 "탔어" 처리 두 곳에 필요 | `domain/route.py`의 `is_commute_day(d)` 하나 |
| Q3 | `transition()` 분기 폭발 | `HANDLERS: dict[State, dict[EventType, Callable]]` 표 구조. 표에 없으면 `ignored` |
| Q4 | 문구 중복 | 모든 문구와 버튼 배열은 `messages.py`. 테스트는 문구 스냅샷 |
| Q5 | 설정값 하드코딩 | `settings.py`(pydantic-settings): `TELEGRAM_BOT_TOKEN`, `ALLOWED_CHAT_IDS`, `DEV_CHAT_ID`, `SEOUL_API_KEY`(선택), `DB_PATH`, `ROUTE_PATH`, `SHADOW_ENABLED`, `ASSUME_BOARDING`, `PING_LEAD_MIN=15`, `ASSUME_AFTER_S=180`, `SAFETY_S=30` |

ASCII 다이어그램을 코드 주석에 둘 곳: `domain/session.py`(상태머신), `engine.py`(이벤트 처리 순서와 잠금), `seoul/budget.py`(예산 단계).

### Section 3: Test Review

테스트 프레임워크: pytest + pytest-asyncio (새 프로젝트, `pyproject.toml`에 설정). 시간은 `clock.py`의 `FakeClock`으로 주입하고 `TZ=UTC`로 실행해 호스트 시간대 의존을 잡는다.

```
CODE PATH COVERAGE (계획 기준, 모두 새 코드)
===========================
[+] domain/route.py
    ├── load_route()            정상 / board≠stations[0] / alight≠stations[-1] / 역 1개 / 구간 누락(쌍 이름 포함)   test_route.py
    ├── override 비례 배분       합이 override와 같음, 비율 유지                                             test_route.py
    └── is_commute_day()        월~금 / 토·일 / 2026-12-25 성탄절 / 2027-01-01                               test_route.py  ← CRITICAL (PTB 요일 함정 회귀 방지)
[+] domain/ride.py
    ├── timetable_eta()         Σ구간 + 정차×(n−1) − safety, 구간 1개(정차 0)                                test_ride.py
    ├── alert_times()           1차 = ETA−300, 2차 = ETA−150/−120/−90                                     test_ride.py
    └── remaining_stations()    탑승 직후 n, 구간 경계 정확히, 도착 후 0                                       test_ride.py
[+] domain/session.py           허용 전이 표 전체(약 22개), 금지 전이 → ignored, 같은 이벤트 2회 멱등,
                                추정 → [지금 탔어요] 시 Cancel+Schedule effects, 끝 상태 흡수                   test_session.py
[+] store.py                    스키마 2회 생성 멱등, get_or_create 세션 유일, alerts_sent 중복 → 이미 보냄       test_engine.py
[+] engine.py
    ├── handle()                잠금 아래 전이·저장 후 effects 실행 순서                                       test_engine.py
    ├── effects 실패            NetworkError 3회 재시도 / RetryAfter 대기 / Forbidden → CANCELLED + 개발자 알림  test_engine.py
    ├── recover_on_startup()    RIDING + 미래 ETA → 남은 알림만 재예약 / 지난 알림 skipped_past_due / 끝 상태 무시  test_engine.py
    └── daily_tick()            출근일만 핑, 같은 날 두 번 실행해도 핑 1회                                     test_engine.py
[+] messenger/telegram.py
    ├── parse_callback()        v1:sid:act 정상 / 형식 오류 / 다른 버전                                       test_messages.py
    ├── 허용 chat              미허용 무시                                                                  test_engine.py
    └── 텍스트 "탔어"            message.date를 탑승 시각으로                                                   test_engine.py
[+] seoul/client.py, budget.py  정상 저장 / 타임아웃 / 5xx / 오류 코드 본문 / 깨진 JSON(원문 저장) /
                                연속 5회 실패 → 그날 중지 / 900건 → 중지 + 개발자 알림                         test_budget.py
[+] messages.py                 템플릿별 문구 스냅샷 (시간표/추정 표시, 남은 정거장 수)                          test_messages.py
[+] scripts/report.py           그림자 기록 고정 데이터 → 실제 도착 복원 / 후보 없음 → "없음"                     test_replay.py

USER FLOW COVERAGE (engine + FakeClock + FakeMessenger, 하루 시나리오)
===========================
    ├── 정상: 핑 → [탔어요] → 1차 → 2차 → [확인] → 피드백 2개 → DONE                                    test_replay.py
    ├── 재질문 후 [탔어요]                                                                             test_replay.py
    ├── 추정 탑승 → [지금 탔어요] 재기준 → 알림 시각 이동                                                   test_replay.py
    ├── [아직요] → WAITING → 5분 뒤 재질문 → [탔어요]                                                    test_replay.py
    ├── [오늘 쉼] → SKIPPED, 이후 버튼 탭 → "지난 출근"                                                   test_replay.py
    ├── RIDING 중 재시작 → 1차·2차 정확히 한 번씩                                                         test_replay.py  ← 2am 금요일 테스트
    ├── 2차 3회 반복, [확인] 없음 → ARRIVED                                                             test_replay.py
    ├── [탔어요] 두 번 동시                                                                            test_engine.py
    ├── 핑 시각에 프로세스가 꺼져 있었음 → 시작 시 핑 1회                                                   test_engine.py
    ├── ETA−1:00 재시작 → 마감 전 가장 급한 알림 1건 즉시                                                   test_engine.py  ← CRITICAL
    ├── [확인]과 2차 반복 잡 동시 → 확인 뒤 추가 발송 없음 (버전·상태 재확인)                                   test_engine.py
    ├── 1차 뒤 [지금 탔어요] → 새 버전 1차가 outbox 유일키에 안 막힘                                          test_engine.py
    ├── 승차 5분 미만 경로 → 탑승 즉시 지난 알림 합치기                                                      test_replay.py
    ├── TZ=UTC, now=23:10Z(08:10 KST 다음 날) → 세션 날짜·공휴일·예산 일 합계가 KST 기준                       test_engine.py  ← CRITICAL
    ├── 허용 목록 밖 callback·/start → 무응답, /start만 개발자 알림                                          test_engine.py
    ├── "안 탔어" → 무반응, "탔어" → 탑승                                                                test_engine.py
    ├── [오늘 쉼] 뒤 [탔어요] → RIDING                                                                   test_session.py
    ├── TimedOut → 하차 알림만 1회 재전송, 핑은 unknown                                                    test_engine.py
    ├── 코드에 tz 없는 now()/today() 없음 (grep 테스트)                                                    test_lint.py
    ├── 공휴일: 핑 없음, "탔어" → 임시 세션                                                              test_replay.py
    ├── [→E2E] Docker + 실제 JobQueue 압축 리허설: TZ=UTC, depart_time=now+2분, override 420초, 개발용 봇 토큰
    ├── [→E2E] 같은 리허설에서 1차와 2차 사이 `docker kill` → 재기동 후 늦은 알림 1건 도착
    └── [→E2E 수동] 운영 배포 후 사용자 잠금 화면 테스트 알림, `/status`의 12/9 KST 핑 시각

─────────────────────────────────
COVERAGE (계획): 코드 경로 41개 + 사용자 흐름 22개 = 63개 모두 테스트 지정 (실행 전이라 0% 실측)
QUALITY 목표: domain·engine ★★★, messages ★★
GAPS: 0 (계획상). LLM 없음 → EVAL 없음. 실제 텔레그램은 수동 E2E 1회
─────────────────────────────────
```

테스트 계획 산출물: `~/.gstack/projects/sub/kimminjun-no-branch-eng-review-test-plan-20261208.md`

### Section 4: Performance

사용자 1명 기준으로 확인한 것: SQLite 단일 연결(WAL), 이벤트당 쓰기 1~3건, 유일 인덱스 2개. 메모리는 PTB + httpx로 100MB 미만. 그림자 기록 응답(2호선 전체 열차 위치, 수십 KB)을 하루 약 40번 저장 → 하루 2MB 안팎, 3주면 40MB. 이슈 없음. 다중 사용자로 갈 때 노선 단위 폴링 공유가 필요하다(TODOS).

### 실패 모드 (Eng)

```
  CODEPATH               | 현실적인 실패                         | 테스트 | 처리 | 사용자에게             | 판정
  -----------------------|--------------------------------------|--------|------|-----------------------|------
  daily_tick             | PTB days 번호를 그대로 써서 일~목 핑     | Y      | Y    | 엉뚱한 날 핑           | 설계로 제거 (days 미사용)
  daily_tick             | 기본 tz UTC로 09:00 KST 대신 18:00 KST | Y      | Y    | 핑이 저녁에 옴          | Defaults(tzinfo) + TZ=UTC 테스트
  engine.handle          | 핸들러·잡 경쟁으로 상태 덮어쓰기          | Y      | Y    | 중복·누락 알림          | 잠금 + await 없는 전이
  alert send             | 전송 후 기록 전 종료                    | Y      | Y    | 재시작 60초 안이면 중복  | 무해, 허용
  callback [탔어요]       | 재시작 중 쌓인 탭을 늦게 처리             | N(수동) | 부분 | 알림이 늦을 수 있음      | WARNING, 배포 금지 시간으로 회피
  seoul.client           | 필드 이름이 기억과 다름                  | Y      | Y    | 없음 (원문 저장)        | OK
  process                | 죽고 재시작 안 됨                       | N      | 부분 | 핑 없음 (Silent)        | CRITICAL GAP (CEO와 동일) → TODOS P1 dead man's switch, D0는 restart always
```

### 병렬화

| 단계 | 모듈 | 의존 |
|---|---|---|
| 도메인 | domain/ | 없음 |
| 엔진·저장 | engine, store, messages, messenger/fake | 도메인 |
| 텔레그램 | messenger/telegram, main | 엔진 |
| 그림자 기록 | seoul/ | 없음 (store 인터페이스만) |
| 배포 | Dockerfile, README | 텔레그램 |

Lane A: 도메인 → 엔진·저장 → 텔레그램 → 배포 (순차, 같은 패키지). Lane B: 그림자 기록 (독립). A와 B를 병렬로 해도 되지만 한 세션에서 CC가 구현하면 총 3~4시간이라 순차로 간다.

### Step 0.5: 외부 의견 (Eng)

**CODEX SAYS (eng, 아키텍처 도전)** 요지: (P0) 핑 직후 재시작이면 메모리 잡이 사라져 아침 전체가 빠진다 → 세션 유무와 관계없이 오늘을 재계산. (P0) UNIQUE는 텔레그램 중복 발송을 못 막는다 → 전송 전 선점, 수락 불명은 unknown으로 두고 재전송 중단. (P0) 잡 취소와 버튼 처리 경합 → 세션 버전, 발송 직전 원자적 확인. (P0) 추정 탑승이 알림 여유를 먹는다 → 추정 기준은 저장된 예상 탑승 시각, 지난 알림은 한 건으로 합치거나 만료, override엔 정차 시간 한 번만. (P1) 2차 반복은 다음 한 건만 예약, 전송·재시도 직전 마감 확인. (P1) 동기 sqlite 잠금이 루프를 멈출 수 있다. (P1) PTB 요일 0=일요일, 기본 tz, DB는 UTC. (P0) 배포 검증이 정상 경로에 치우쳤다 → 실제 호스트에서 재시작·경합·타임아웃 재현.

**CLAUDE SUBAGENT (eng, 독립 검토)** 요지: (Critical) ETA−1:00 재시작이면 알림 전부 skip → 늦은 알림이라도 1회. (Critical) misfire_grace_time 기본값이 짧아 알림이 조용히 빠짐 → 120초 + 누락 리스너. (Critical) UTC 컨테이너에서 `date.today()`가 섞이면 세션 날짜가 어긋남, PTB 요일 함정. (Critical) 탑승 중 프로세스가 죽으면 모름 → 탑승 답장에 도착 예정·첫 알림 시각, 외부 생존 감시, 잠드는 무료 PaaS 금지. (High) 잡 취소에 기대면 중복·낡은 알림 → epoch. (High) 발송 실패 경로 없음 → 재시도, 중복이 누락보다 낫다. (High) 보안: /start로 허용 목록을 채우면 누구나 사용자, CallbackQueryHandler엔 필터 없음, 토큰이 httpx 로그에 찍힘. (High) 같은 토큰 로컬 테스트는 운영 봇을 끊는다. (High) "안 탔어" 부분 일치, [오늘 쉼] 오탭 구제. (Medium) 핑 시각에 꺼져 있었으면 세션이 없어 핑이 영영 안 감, 콜백 탭 시각 없음, 실패 호출도 예산에 셈.

```
ENG DUAL VOICES — CONSENSUS TABLE:
═══════════════════════════════════════════════════════════════
  Dimension                            Claude   Codex    Consensus
  ──────────────────────────────────── ──────── ──────── ─────────
  1. Architecture sound?                Partial  Partial  CONFIRMED (구조는 좋음, 잡 실행·멱등 보강)
  2. Test coverage sufficient?          No       No       CONFIRMED (실제 JobQueue 리허설·재시작 테스트 추가)
  3. Performance risks addressed?       Yes      Partial  DISAGREE (sqlite 잠금) → 분석으로 해소, 아래
  4. Security threats covered?          Partial  N/A      Claude 단독 지적 전부 반영 (A8, A9, 허용 목록 고정)
  5. Error paths handled?               No       No       CONFIRMED (outbox, 버전, 마감, 재시작 복구)
  6. Deployment risk manageable?        Partial  Partial  CONFIRMED (단일 인스턴스 flock, 배포 후 검증 목록)
═══════════════════════════════════════════════════════════════
```

**CROSS-MODEL TENSION**
- **sqlite 잠금**: Codex는 동기 sqlite3가 이벤트 루프를 멈출 수 있다며 전용 DB 워커를 권했다. 이 계획은 쓰는 쪽이 프로세스 하나·연결 하나이고 `report.py`는 WAL 읽기만 하므로 잠금 대기가 생기지 않는다. 워커 스레드는 복잡도만 늘린다. `busy_timeout=1000`과 짧은 트랜잭션으로 충분하다고 판단 (결정 #40, 선택 사항으로 올리지 않음).
- **수락 불명 전송(TimedOut)**: Codex는 중복을 막으려 재전송하지 말라고 했고, Claude는 누락보다 중복이 낫다며 재시도하라고 했다. 하차 알림은 놓치면 역을 지나칠 수 있고 중복은 진동 한 번이다. 하차 알림만 마감 안에서 1회 재전송, 핑·재질문은 재전송 안 함을 권한다 → **선택 사항 #3**.

### Eng 완료 요약

- Step 0 범위 점검: 범위 유지(CEO에서 이미 D0로 축소), PTB 요일·시간대 함정 2건 발견
- Architecture: 9건 (A1~A9) → 모두 계획에 반영
- Code Quality: 5건 (Q1~Q5) → 규칙으로 반영
- Test Review: 다이어그램 작성, 계획상 GAP 0 (경로 63개 지정, E2E 리허설 2개 추가)
- Performance: 0건
- NOT in scope: §13 / What already exists: §14
- TODOS.md: 9건 작성 (`TODOS.md`)
- Failure modes: CRITICAL GAP 1건 (프로세스 다운 무감지 → TODOS P1, D0 완화: restart always + 탑승 답장에 시각 표시)
- Outside voice: codex + claude subagent 둘 다 실행
- 병렬화: 2 lane (A 순차, B 그림자 기록 독립), 한 세션 구현이라 순차 진행
- Lake Score: 14/16 recommendations chose complete option

> **Phase 3 complete.** Codex: 8 concerns. Claude subagent: 12 issues. Consensus: 4/6 confirmed, 1 disagreement 해소, 1 단독 → 반영. 수락 불명 전송 정책은 최종 게이트로.

## 단계 간 공통 주제

- **"잊어도 안전하게"**: CEO(시작 비용 0, [출발] 제거, 재질문)와 Eng(재시작 복구, 핑 누락 복구, 탑승 답장의 시각 표시)가 독립적으로 같은 방향을 가리켰다. 신뢰도 높음.
- **늦게 틀리는 것보다 이르게 틀리는 쪽**: CEO(추정 탑승 기준), Eng(safety 30초, 재시작 직후 탭은 `last_alive_at`, 늦은 알림이라도 마감 전 1회). 신뢰도 높음.
- **측정의 순환**: CEO(지표), Eng(그림자 기록 분리)에서 함께 나왔다. 알림 경로와 채점 데이터를 분리하는 설계로 해결.

<!-- AUTONOMOUS DECISION LOG -->
## Decision Audit Trail

| # | Phase | Decision | Principle | Rationale | Rejected |
|---|-------|----------|-----------|-----------|----------|
| 1 | 0 | /office-hours 생략 | P6 | gist 기획 질문지가 문제·인용·대안·범위를 이미 담음 | office-hours 선행 |
| 2 | 0 | Design phase 생략 | P5 | 렌더링 화면 없음, 대화 UX는 CEO §4 | plan-design-review |
| 3 | CEO 0C-bis | 접근 B (단계형 하이브리드) | P1, P5 | A를 첫 마일스톤으로 포함, 실시간 투자는 데이터로 | A, C |
| 4 | CEO 0F | SELECTIVE EXPANSION | autoplan | 고정 모드 | 나머지 |
| 5 | CEO 0D | 파일 수 기준 초과 수용 | P5 | 그린필드, 파일당 책임 하나 | 파일 통합 |
| 6 | CEO 0D | E1 지연 감지 문구 → P4와 함께 | P3 | 실시간이 알림 경로에 없으면 근거 없음 | D0 포함 |
| 7 | CEO 0D | E2 금요일 주간 요약 승인 | P2 | 반경 안, S | 연기 |
| 8 | CEO 0D | E3 /status 승인 | P1 | 관측성 | 생략 |
| 9 | CEO 0D | E4~E8 TODOS | P3 | 반경 밖, 데이터 필요 | 포함 |
| 10 | CEO 게이트 | 전제 6개 동의 | 사용자 | 사용자 확인 | 수정 |
| 11 | CEO 게이트 | "오늘 배포" → D0 압축 일정 | 사용자 | 사용자 답 | 단계별 2주 |
| 12 | CEO 0.5 | 출발 카운트다운 제외 → TODOS | P3 (TASTE #4) | 두 외부 리뷰 일치, 통증과 거리, 데이터 지연 | 포함 |
| 13 | CEO 0.5 | [출발] 버튼 제거, 하루 조작은 [탔어요] 1회 | P5 | 카운트다운이 없으면 할 일 없음 | 유지 |
| 14 | CEO 0.5 | 탑승: 탭 기본 + 재질문 + 3분 뒤 추정(표시, 재기준) | P1 (TASTE #2) | 까먹음 대응과 정확도의 중간 | opt-out, 탭 전용 |
| 15 | CEO 0.5 | 대화 등록 → TODOS | P3 (TASTE #4) | 사용자 1명, 오늘 배포 | P5로 유지 |
| 16 | CEO 0.5 | 실시간 하차 보정 → 그림자 기록, 12/12 결정 | P6 | 측정과 예측 데이터 분리 | 바로 구현 |
| 17 | CEO 0.5 | 카카오 근거 정정(비용 → 개설·심사), 확인은 TODOS | P3 | 알림만이면 월 300~900원 | 비용 근거 유지 |
| 18 | CEO 0.5 | 지표: 합격선 대신 일별 보고 + [확인] 반응 시간 + 금요일 "계속 쓸래요?" | P1 | N=3, 자가 보고 한계 | 정량 합격선 |
| 19 | CEO 0.5 | 코드 없는 기준선 비교 → TODOS | P3 | 3일로 A/B 불가 | D0 포함 |
| 20 | CEO 0.5 | 경로 미수신을 배포 차단 조건 + 수요 신호로 기록 | P6 | 12/2 약속이 12/8에도 미확인 | 예시 경로로 배포 |
| 21 | CEO §1 | ETA 재계산 시 잡 재예약(이름 고정) | P5 | 명시적 | 잡 그대로 |
| 22 | CEO §2 | catch-all은 PTB error handler 한 곳 | P5 | 맥락 기록 + 개발자 알림 | 곳곳 except |
| 23 | CEO §3 | 허용 chat_id + callback 세션 검증 | P1 | 공격면 최소 | 공개 봇 |
| 24 | CEO §8 | 개발자 알림 + /status + 런북 3개 | P1 | 관측성 | 로그만 |
| 25 | CEO §9 | 평일 07:30~09:30 배포 금지, 기능 플래그 2개 | P1 | 출근 중 재시작 방지 | 상시 배포 |
| 26 | Eng 0 | 그림자 기록 유지 | P1 | 빼면 정답값·12/12 결정 근거 없음 | 제거 |
| 27 | Eng 0 | `run_daily(days)` 안 씀, 출근일은 코드에서 판단 | P5 | PTB v20 0=일요일 함정 | days 매핑 |
| 28 | Eng 0 | `Defaults(tzinfo=Asia/Seoul)` + tz 붙은 datetime만 | P5 | 기본 UTC | 기본값 |
| 29 | Eng 0 | 잡은 세션 상태에서 재계산(영속 jobstore 안 씀) | P5 | 명시적, 복구 경로 하나 | APScheduler jobstore |
| 30 | Eng A1 | chat별 asyncio.Lock + await 없는 전이·저장 | P5 | 경쟁 제거 | 낙관적 처리 |
| 31 | Eng A2 | outbox 선점 → 전송 → sent | P5 | 중복·누락 추적 | 전송 후 기록 |
| 32 | Eng A3 | 재시작 직후 탭은 last_alive_at 기준 추정 | P5 | 늦게 틀리지 않게 | 처리 시각 |
| 33 | Eng A4 | 전이 후 버튼 제거 | P1 | 오탭 감소 | 버튼 유지 |
| 34 | Eng A6 | 세션 버전으로 낡은 잡·버튼 무효화 | P5 | 취소는 실행 중 잡을 못 멈춤 | 취소에 의존 |
| 35 | Eng A7 | misfire_grace_time 120 + 누락 리스너 | P1 | 조용한 누락 방지 | 기본값 |
| 36 | Eng A8·A9 | TypeHandler 허용 목록, httpx 로그 WARNING, .dockerignore | P1 | 우회·유출 방지 | 기본 설정 |
| 37 | Eng | 지난 알림 합치기 + 마감 ETA+30s | P1 | 재시작·짧은 경로에서 늦은 알림이라도 1회 | 전부 skip |
| 38 | Eng | override엔 정차 시간 한 번만 | P5 | 이중 계산 방지 | 정차 추가 |
| 39 | Eng | 단일 인스턴스 flock, 개발용 봇 토큰 분리 | P1 | Conflict·이중 발송 방지 | Conflict에만 의존 |
| 40 | Eng 0.5 | sqlite 워커 스레드 안 둠 | P5 | 단일 연결·단일 쓰기라 잠금 대기 없음 | DB 워커 (Codex) |
| 41 | Eng 0.5 | 하차 알림만 TimedOut 시 1회 재전송 | P1 (TASTE #3) | 누락이 중복보다 위험 | 재전송 없음 (Codex) |
| 42 | Eng | [오늘 쉼]·EXPIRED에서도 명시적 탑승은 허용, 텍스트는 정확 일치 | P1 | 오탭 구제, 오인식 방지 | 금지 |
| 43 | Eng | TODOS.md 9건 자동 작성 | autoplan | 지연 항목 기록 | 개별 질문 |
| 44 | v2 | 오늘 준완성 배포, [나가요] 기점 자동화, 출발 카운트다운 복원, 녹화 불필요 | 사용자 지시 | 최종 게이트 대신 직접 지시 | v1 D0 범위 |
| 45 | v2 | #12·#13·#14 무효화: [출발]을 [나가요]로 복원, 탑승은 [나가요] 기점 자동 처리, 카운트다운 포함 | 사용자 지시 | 위와 같음 | v1 결정 |
| 46 | v2 | 예약 잡 대신 15초 세션 틱 + outbox | P5 | ETA가 바뀌어도 재예약 없음, 재시작 복구 경로 하나. #21·#29·#34·#35를 대체 | 알림별 one-shot 잡 |
| 47 | v2 | 역간 CSV 대신 시간표 API로 구간·ETA | P4 | 같은 데이터 원천, 열차별 시각 | CSV |
| 48 | v2.1 | 방향(inout_tag·updn_line) 설정 고정, 자동 판별 안 함 | P5 | 순환선은 양방향 모두 순서 성립 (두 리뷰 일치) | 시간 순서로 판별 |
| 49 | v2.1 | 근접 시각 매칭 폐기, 번호 불일치면 중앙값/시간표 근거 | P5 | 배차 2~3분에서 늦은 열차를 다음 열차에 붙임 (두 리뷰 일치) | 근접 매칭 대체안 |
| 50 | v2.1 | 열차 키 (번호, 시각), 하차역은 승차 후 역 수×3분 안 가장 이른 행 | P1 | 같은 번호 여러 회차, 지선·종착 제외 | 번호만 키 |
| 51 | v2.1 | 시발·종착·자정 넘김 파싱 규칙, 나쁜 행만 버림 | P1 | 367행 전체 손실 방지 | 전체 실패 |
| 52 | v2.1 | 핑 시점에 방향 전 역 시간표 미리 받기 | P1 | 상류 역 관측 지연 계산 | 필요할 때 받기 |
| 53 | v2.1 | 지연: 상태 1·2·3만, 2곳 일치 시 신뢰, 멈춘 열차는 지연 하한, 오래된 관측 버리지 않음 | P1 | 과소·과대 추정 방지 | 0 포함, 5분 정체 시 폐기 |
| 54 | v2.1 | 판정에 근거별 오차 여유, rem_walk 최소 60초, rem_run 최소 30초, RUN 문구에 가정 표시 | P1 | RUN이 반반 확률이 되는 것 방지 | 여유 없음 |
| 55 | v2.1 | 목표 유지 + 출발 증거 먼저 처리, 하류 어느 역 관측이든 출발로 인정 | P5 | 목표가 먼저 바뀌어 자동 탑승이 엉뚱한 열차로 감 (두 리뷰 일치) | 매 틱 재선정 |
| 56 | v2.1 | 자동 탑승 열차 = left_home+run_s 이후 가장 이른 출발 열차 | P1 | 틀려도 이르게 틀림 | 현재 목표 |
| 57 | v2.1 | [탔어요]·[확인]은 버전 검사 제외, 열차 지정 버튼만 검사 | P5 | 뛰는 중 누른 버튼이 무효가 되면 안 됨 | 모든 버튼 검사 |
| 58 | v2.1 | 카운트다운은 메시지 하나 수정, 새 메시지는 판정 악화·목표 변경·3·2·1만, 두 틱 규칙 | P5 | 진동·알림 소음, UNIQUE에 막힌 낡은 판정 | 판정마다 새 메시지 |
| 59 | v2.1 | [확인]은 반복만 중지, 도착 관측까지 추적, 통과 관측 시 남은 알림 닫기 | P1 | 지나친 뒤 "곧 강남" 방지 | 확인 = 종료 |
| 60 | v2.1 | claimed 고아는 unknown, 하차·3·2·1분 알림만 마감 내 1회 재전송, 핑 복구는 outbox 기준 | P1 (TASTE #3 유지) | 고아 행이 알림을 영구히 막음 | 고아 건너뜀 |
| 61 | v2.1 | 두 응답 형태를 클라이언트 경계에서 SeoulUnavailable로, 키 마스킹, 0/299 + 페이지 | P1 | 틱 중단·키 유출·피크 대수 | 그대로 파싱 |
| 62 | v2.1 | 무승차 리허설을 실제 경로로(가까운 역 대체 안 함), 가능하면 저녁에 직접 탑승 | P1 | 방향·종착·매칭은 실제 경로에서만 검증됨 (두 리뷰 일치) | 가까운 역 리허설 |
| 63 | v2.1 | [나가요] 없이 [탔어요] 경로는 D1 | P3 | 오늘 범위 축소 (Claude 제안) | D0 포함 |
| 64 | v2.2 | 경로는 버튼·텍스트 온보딩으로 받아 routes 테이블에 저장, route.yaml 폐기 | 사용자 지시 | 온보딩에서 출근길·거리·호선·방향을 받음 | 설정 파일 |
| 65 | v2.2 | 방향은 사용자가 "다음 역"을 골라 정하고, INOUT_TAG는 인접 두 역 시간표로 자동 판정 | P5 | 순환선에서도 인접 역 비교는 모호하지 않음 | 자동 방향 판별 |
| 66 | v2.2 | 도보·뛰기 시간은 거리에서 계산(72m/분, 150m/분 + 승강장 120/90초), 사용자가 수정 가능 | P1 | 사용자 지시(거리 입력) | 시간 직접 입력만 |
| 67 | v2.2 | 마지막 메시지 "하차알림을 종료합니다.", 매일 피드백 없음, 질문은 금요일 주간 요약으로 | 사용자 지시 | 매일 묻지 않음 | 매일 피드백 2문항 |
| 68 | v2.2 | 추가 경로 알림(퇴근길·여러 경로·환승)과 LLM 등록은 TODOS | 사용자 지시 | 추후 개발 | D0 포함 |
| 69 | v2.2 | 카운트다운 메시지 수정 방식 유지(사용자 질문에 이유 설명) | P5 | 남은 분이 틱마다 바뀌어 새 메시지면 알림 10회 이상 | 매번 새 메시지 |
| 70 | v2.2 | 호스트 = 집 Windows 데스크탑 + Docker Desktop, 오늘 밤 사용자가 직접 설치 | 사용자 결정 | 놀고 있는 장비, 외부 접속 불필요 구조 | Fly.io, AWS |
| 71 | v2.2 | 저장소는 SQLite 유지 | P5 | 사용자 질문에 답, 다른 DB 지정 없음 | Postgres |
| 72 | v2.3 | 한 번 갈아타는 경로를 두 구간 연결로 지원 | 사용자 지시 | 실제 경로 월곡→여의도가 공덕 환승. v2.2에서 환승을 "추가 경로"에 묶어 거부한 것은 지시를 넓게 읽은 것 | 1구간만 추적 + 문구만 환승 안내, 기획서 원안(마지막 구간만) |
| 73 | v2.3 | 다른 호선 판별 = 역 이름 검색 결과의 호선, 환승역 = 두 호선 역 목록에서 같은 이름 | P5 | 추가 API 없이 기존 두 API로 해결. 오타와 다른 호선을 구분 | 환승역 직접 입력 |
| 74 | v2.3 | 2구간 목표 = 환승역 도착 + 환승 시간 뒤 첫 출발(낙관) | P1 안전 | 어긋나면 하차 알림이 이르게 와서 안전한 쪽 | 비관적 목표 |
| 75 | v2.3 | 탑승 처리 때 1차 시각이 이미 지났으면 1차 생략 | P5 | 3정거장 2구간에서 2분에 알림 5번 | 그대로 둠 |

## v2 재검토 (사용자 지시 후, Phase 1B + Phase 3 재실행)

**사용자 지시 (최종 게이트 대신)**: ① 오늘 준완성 배포 ② [나가요] 누르는 순간부터 자동화, [탔어요]는 탈 수 있는 열차의 탑승 확인용 ③ 출발 카운트다운 포함, 실시간 API + 기본 시간표 + [나가요] 시각 조합, 녹화 불필요.

**CEO 재검토 (1B)**: 범위 변경은 리뷰 판단이 아니라 사용자 결정이다. v1에서 두 외부 리뷰가 카운트다운 제외를 권한 핵심 근거는 "1~3분 늦는 데이터로 ±1분을 맞추기 어렵다"였다. v2의 방식(관측 기록 시각 − 시간표 = 지연)은 데이터가 늦게 와도 지연 값 자체는 정확하므로 그 근거를 상당 부분 해소한다. 남는 위험은 관측 뒤 지연이 변하는 경우와 `recptnDt`의 의미이고, D0-1 확인과 오차 여유로 다룬다. 제품 쪽 가설("카운트다운이 확인 부담을 늘리나")은 "천천히인데 놓침"과 피드백 지표로 본다. 전제 P4는 "실시간은 카운트다운의 핵심 입력"으로 바뀐다. 샘플 키로 API 세 개를 확인했다(위치·시간표·역 코드 정상, 도착정보는 ERROR-336).

**CODEX SAYS (v2)** 요지: (P0) 출발 시각이 지나면 목표가 다음 열차로 바뀌어 자동 탑승 증거를 놓친다 → 목표 유지, 출발 증거 먼저. (P0) `recptnDt − 시간표`는 기록 자체가 늦으면 지연을 과대 추정 → 의미 검증, 도착·출발만, 이상값 제외. (P0) 근접 매칭은 늦은 열차를 다음 열차에 붙인다 → 번호 일치일 때만. (P0) 순환선은 양방향 모두 순서 성립 → 방향·역 코드 고정, 연속 통과 열차만. (P0) rem_run이 못 뛰는 열차에 RUN → 가정 표시, 여유. (P0) outbox 선점만으로 정확히 한 번은 불가 → 고아 claimed는 unknown, 재전송 범위 제한, 핑 복구는 outbox 기준. (P0) ETA 급변 시 3·2·1 몰림, [확인]이 추적 종료 → 한 건만, 확인은 반복만 중지, 통과 관측 시 닫기. (P1) 운행표 선택과 출근일 판단 분리, 자정 표기. (P0) D0는 조건부 가능, 실제 경로로 검증, 매칭 불명이면 시간표 대체로 배포하되 미검증으로 집계.

**CLAUDE SUBAGENT (v2)** 요지: (Critical) 방향 매핑(순환선, 0/1 vs 1/2), 시간표 파싱(시발 00:00:00, 24시 넘김, 정렬), 상류 역 시간표 미리 받기와 statnId↔STATION_CD 변환, 자동 탑승 오인(MISS 뒤 원래 열차) → 이른 열차로 잡기, 하류 역 관측 인정. (High) 상태 3 누락, 멈춘 열차 과소평가, RUN 여유 없음·elapsed≥walk에서 CALM 오판, (번호, 시각) 키, 판정 진동과 UNIQUE, [탔어요]·[확인] 버전 제외, outbox 고아, 두 응답 형태. (Medium) 0/100 페이지, 잠금 안 HTTP 금지, 키 마스킹, 시간대. D0 코드는 5시간 안 가능, 병목은 실제 데이터 확인.

```
ENG DUAL VOICES (v2) — CONSENSUS TABLE:
═══════════════════════════════════════════════════════════════
  Dimension                            Claude   Codex    Consensus
  ──────────────────────────────────── ──────── ──────── ─────────
  1. Architecture sound?                Partial  Partial  CONFIRMED (틱·outbox 구조 유지, 데이터 의미 보강)
  2. Test coverage sufficient?          No       No       CONFIRMED (실제 경로 확인 6가지 + 추가 테스트)
  3. Performance risks addressed?       Partial  N/A      Claude 단독 (페이지 처리) → 반영
  4. Security threats covered?          Partial  N/A      Claude 단독 (키 마스킹) → 반영
  5. Error paths handled?               No       No       CONFIRMED (고아 outbox, 응답 형태, 통과 관측)
  6. Deployment risk manageable?        Partial  Partial  CONFIRMED (조건부: 입력 확보 + 실제 경로 리허설)
═══════════════════════════════════════════════════════════════
불일치 없음. 세부안이 다른 곳([탔어요] 처리)은 두 안을 합쳤다(§5.5).
```

> **v2 재검토 완료.** Codex 9건, Claude 14건. 4/6 일치 + 2건 단독 반영, 불일치 0. 결정 #44~#63.

## GSTACK REVIEW REPORT

| Review | Trigger | Why | Runs | Status | Findings |
|--------|---------|-----|------|--------|----------|
| CEO Review | `/plan-ceo-review` | Scope & strategy | 2 (v1, v2 1B) | ISSUES_OPEN (via /autoplan) | 범위는 사용자 지시로 확정, critical gap 1 (프로세스 다운 무감지) |
| Codex Review | `/codex review` | Independent 2nd opinion | 3 | ran | CEO 5, Eng 8, v2 9 |
| Eng Review | `/plan-eng-review` | Architecture & tests (required) | 2 (v1, v2) | ISSUES_OPEN (via /autoplan) | v1 23 + v2 20 반영, 남은 것: D0-1 실제 데이터 확인 6가지 |
| Design Review | `/plan-design-review` | UI/UX gaps | 0 | skipped | no UI scope |

- **CROSS-MODEL:** v2에서 두 모델이 방향·열차 매칭·목표 유지·고아 outbox를 독립적으로 짚었다. 신뢰도 높음.
- **UNRESOLVED:** 호스트, 입력(토큰·키·경로)
- **VERDICT:** 승인 대기. 구현 착수 조건은 D0-0 입력 확보.
