# 출근 메이트

집에서 [나가요]를 누르는 순간부터 내릴 역까지 챙기는 텔레그램 봇입니다.

- 출근 15분 전에 봇이 먼저 [나가요] 버튼을 보냅니다.
- [나가요]를 누르면 걸어서 탈 수 있는 열차와 판정(천천히 / 서둘러요 / 뛰면 가능)을 보여 주고, 그 열차 3·2·1분 전에 알립니다.
- 목표 열차가 승차역을 떠나면 [탔어요]를 누르지 않아도 탄 것으로 보고 하차 알림을 준비합니다.
- 내릴 역 도착 5분 전에 1차, 2분 30초 전에 2차 알림(최대 3회, [확인]으로 멈춤)을 보내고, 도착하면 "하차알림을 종료합니다."로 끝냅니다.
- **한 번 갈아타는 경로**도 됩니다(예: 6호선 월곡 → 공덕 → 5호선 여의도). 환승역 전에 "갈아탈 준비" 알림, 환승역에 도착하면 탈 열차 안내, 갈아탄 열차가 떠나면 탄 것으로 보고 내릴 역까지 챙깁니다.

예상 시각은 **열차별 기본 시간표 + 실시간 열차 위치로 잰 지연**으로 계산합니다. 실시간 데이터가 없으면 "시간표 기준"으로 표시하고 계속 동작합니다.

설계와 결정 기록은 [PLAN.md](PLAN.md), 미룬 일은 [TODOS.md](TODOS.md)에 있습니다.

## 구조

```
src/commute_mate/
  main.py            실행 진입점 (python -m commute_mate.main, 점검만: --check)
  engine.py          세션 실행기: 1분 핑 검사, 15초 틱, 버튼·텍스트 처리
  onboarding.py      온보딩 대화 (승차역 → 방향 → 하차역 → [환승역·환승 시간] → 거리 → 출근 시각 → 요일)
  store.py           SQLite (경로, 세션, 발송 기록, 시간표 캐시, 관측)
  messages.py        모든 문구와 버튼
  domain/            I/O 없는 계산: 시간표, 지연, 출발 판정, 알림 시각, 상태 전이, 역 순서
  seoul/             서울 열린데이터 API 클라이언트와 캐시
  messenger/         텔레그램 어댑터 (테스트용 가짜 포함)
tests/               pytest (실제 API 응답 샘플은 tests/fixtures)
```

## 준비물

| 항목 | 받는 곳 |
|---|---|
| 텔레그램 봇 토큰 (운영용 1개, 개발·리허설용 1개) | 텔레그램에서 @BotFather → `/newbot` |
| 서울 열린데이터 **일반 인증키** | data.seoul.go.kr 로그인 → 인증키 신청 |
| 서울 열린데이터 **실시간 지하철 인증키** | 같은 사이트에서 "실시간 지하철" 인증키를 따로 신청 (일반 키와 다름) |

## 집 Windows 데스크탑에 설치하기

### 1. Windows 설정 (한 번만)

1. **절전 끄기**: 설정 → 시스템 → 전원 → 화면 끄기만 허용하고 "절전 모드"는 **안 함**
2. **Docker Desktop 설치**: docker.com에서 Docker Desktop for Windows 설치(WSL2 사용). 설정 → General → **Start Docker Desktop when you sign in** 켜기
3. **자동 로그인**: `Win + R` → `netplwiz` → "사용자 이름과 암호를 입력해야 이 컴퓨터를 사용할 수 있음" 해제. Docker Desktop은 로그인해야 뜹니다
4. **업데이트 재부팅 시간 피하기**: 설정 → Windows 업데이트 → 고급 옵션 → 사용 시간 **05:00 ~ 23:00**
5. **정전 후 자동 켜짐**(가능하면): BIOS의 "Restore on AC Power Loss" = Power On
6. **시간 동기화**: 설정 → 시간 및 언어 → "자동으로 시간 설정" 켜짐 확인

### 2. 봇 띄우기

PowerShell에서:

```powershell
# 압축본을 풀어 둔 폴더로 이동
cd C:\commute-mate

# 설정 파일 만들기
copy .env.example .env
notepad .env     # TELEGRAM_BOT_TOKEN, SEOUL_GENERAL_KEY, SEOUL_REALTIME_KEY 입력. ALLOWED_CHAT_IDS는 일단 비워 둠

docker compose up -d --build
docker compose logs -f     # "봇 시작"이 보이면 성공 (Ctrl+C로 로그 보기만 종료)
```

### 3. 허용할 사람 등록 (chat_id)

1. `ALLOWED_CHAT_IDS`가 비어 있으면 **설정 모드**입니다. 본인과 지인이 각각 봇에 `/start`를 보내면 봇이 "이 대화의 chat_id는 ○○"라고 답합니다.
2. `.env`에 넣습니다: `ALLOWED_CHAT_IDS=지인ID,내ID`, `DEV_CHAT_ID=내ID`
3. `docker compose up -d` 로 다시 시작합니다. 개발자 chat에 "봇이 시작됐어요"가 오면 성공입니다.

### 4. 지인 온보딩

지인이 봇에 `/start` → 승차역, 호선, 방향(다음 역), 하차역, 집에서 역까지 거리, 출근 시각, 요일을 고르고 [저장] → 테스트 알림 "들리셨나요?"에 [네].

하차역이 다른 호선이면(예: 6호선 월곡에서 "여의도") 갈아탈 역 후보(공덕·청구)를 버튼으로 보여 줍니다. 실제로 갈아타는 역을 고르고, 열차에서 내려 다음 호선 승강장까지 걸리는 시간을 고르면 됩니다.

`/status`(개발자만)로 오늘 세션과 등록된 출근 시각을 확인할 수 있습니다.

### 업데이트와 되돌리기

- **평일 07:30~09:30에는 업데이트·재시작하지 마세요.** 출근 세션 중 재시작하면 알림이 밀릴 수 있습니다.
- 업데이트: 새 압축본으로 파일을 덮어쓴 뒤 `docker compose up -d --build`. 데이터(`commute-data` 볼륨)는 그대로 남습니다.
- 되돌리기: 이전 압축본으로 덮어쓰고 같은 명령.

### Docker 없이 실행하기 (Docker가 안 될 때)

```powershell
# uv 설치: https://docs.astral.sh/uv/
cd C:\commute-mate
uv sync --no-dev
$env:DB_PATH="C:\commute-mate\data\commute.db"; $env:LOCK_PATH="C:\commute-mate\data\bot.lock"
uv run python -m commute_mate.main
```

이 경우 재부팅 후 자동 실행은 작업 스케줄러에 "로그온할 때" 위 명령을 등록해서 처리합니다.

## 개발

```bash
uv sync                 # Python 3.12 + 의존성
uv run pytest           # 전체 테스트
TELEGRAM_BOT_TOKEN=... SEOUL_GENERAL_KEY=... uv run python -m commute_mate.main --check
```

### 실제 키로 처음 확인할 것 (PLAN.md §6)

2026-12-08에 6·5호선(월곡 → 공덕 → 여의도)으로 1·2·3·5·7번을 확인했습니다. 결과는 PLAN.md §6에 있습니다. 다른 호선을 등록하면 같은 방법으로 다시 확인하세요.

개발용 봇 토큰과 실제 키로 띄운 뒤, 열차가 다니는 시간에 확인합니다.

1. 실시간 `trainNo`와 시간표 `TRAIN_NO`가 같은 열차를 가리키는지 (지연 값이 −2분 ~ +20분 안에서 일관되게 나오는지)
2. 방향: 시간표 `INOUT_TAG` 1 ↔ 실시간 `updnLine` 0 가정이 맞는지 (`domain/onboarding.py`의 `UPDN_FOR_INOUT`)
3. 실시간 `statnId` 끝 6자리 = 외부코드(FR_CODE) 대응이 맞는지
4. `trainSttus` 코드와 `recptnDt`가 상태가 바뀐 순간을 가리키는지
5. 토요일·공휴일 `WEEK_TAG` 값
6. 출근 시간대(피크) 특성은 첫 실사용 아침에 확인
7. 환승 경로면 2구간 호선(예: 5호선)도 2·3번을 같은 방식으로 확인

### 무승차 리허설

개발용 봇으로 실제 경로를 등록하고, 아무 때나 [나가요]를 누릅니다. 열차를 타지 않아도 목표 열차가 승차역을 떠나고 하차역에 도착하는 것이 실시간 API에 찍히므로, 자동 탑승 처리와 하차 알림 시각이 실제 도착과 맞는지 볼 수 있습니다. 운영 봇과 같은 토큰으로 동시에 띄우면 운영 봇이 끊기니 반드시 개발용 토큰을 쓰세요.
