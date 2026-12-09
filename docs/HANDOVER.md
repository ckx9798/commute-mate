# 인계 메모 (2026-12-09 18:30, 23:55 운영 상태 고침)

다음 작업을 이어받는 사람(또는 새 Claude 세션)이 먼저 읽는 문서다. 이 레포는 공개 레포라 **비밀 값과 개인 식별 정보는 적지 않는다.** 값이 어느 파일에 있는지만 적는다.

## 한 줄 상태

코드는 main에 머지·푸시했다. **운영 서버는 당분간 그 맥(MacBook Air)이다.** 12/9 23:51에 그 맥 게이트웨이를 새 코드(`4067153`)로 재시작했다. Windows 전환은 보류한다([windows-server.md](windows-server.md)는 나중에 쓸 때를 위해 남긴다).

## 어디까지 했나

- **12/9 아침 첫 실사용**: 지연된 이전 열차를 탔는데 봇은 다음 열차로 보았고, 고칠 수 없었다.
- **그래서 만든 것**: 출근 중 정정 기능. `fix/train-correction` 브랜치에서 작업해 main `7a424a4`로 머지했다.
  - 설계: [specs/2026-12-09-train-correction-design.md](superpowers/specs/2026-12-09-train-correction-design.md)
  - 계획: [plans/2026-12-09-train-correction.md](superpowers/plans/2026-12-09-train-correction.md)
  - 결정 기록: [PLAN.md](../PLAN.md) v2.5, Decision Audit Trail #77~#82
- **검증**: 자동 테스트 301개 통과(전에는 240개). 새 검토자의 브랜치 전체 리뷰에서 나온 문제 6건을 고쳤다. 12/9 17:46~17:54에 이 맥 Hermes와 운영 봇으로 실제 대화 시험을 통과했다.
- **Windows 세팅**: A단계(이 맥 준비)까지 하고 보류했다. 다시 하면 B단계(WSL 설치)부터 한다.
- **12/9 23:51 그 맥 재시작**: 테스트 301개 통과, 플러그인 재설치·검증 통과, 로그에 `출근 메이트 연결`과 `Connected to Telegram (polling mode)`가 찍혔다. 출근 경로는 그 맥 DB에 그대로 있다(평일 08:30, 알림 08:15).

## 운영 상태 (가장 중요)

| 곳 | 상태 | 주의 |
|---|---|---|
| 그 맥 (MacBook Air, **운영 서버**) | launchd 게이트웨이가 운영 봇을 받는다. 12/9 23:51 새 코드로 재시작 | 뚜껑을 열고 충전기에 꽂아 둔다(닫으면 잠든다). 레포는 그 맥의 `~/orca/projects/commute-mate`, DB는 그 안의 `data/commute.db` |
| 이 맥 (개발용) | 게이트웨이 꺼짐. `~/.hermes/.env`에 운영 봇 토큰이 있다 | 이 맥에서 `hermes gateway run`이나 단독 봇을 켜지 않는다(같은 봇을 두 곳이 받게 된다) |
| Windows WSL2 | 보류 (A단계까지만) | 다시 하면 [windows-server.md](windows-server.md) B단계부터. 전환하는 날 그 맥 게이트웨이를 끈다 |

## 넘길 값 (비밀 아님)

- **Tailscale**: 계정은 이 레포의 GitHub 계정과 같은 이름으로 로그인했다. 이 맥 이름은 `dev-mac`이다. Windows WSL은 `commute-wsl`로 등록한다.
- **이 맥 SSH 공개키**: C단계에서 WSL의 `~/.ssh/authorized_keys`에 넣는다.

  ```
  ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIHZt5iyZERk4KMUgEhV18TKQ2XTgM7ywEMFJsT40OOfG mac-dev
  ```

- **출근 경로**: G단계에서 `/start`로 다시 등록한다.

  | 항목 | 값 |
  |---|---|
  | 1구간 | 6호선 월곡 → 고려대 방면 → 공덕 |
  | 2구간 | 공덕에서 5호선 갈아타기(환승 5분) → 마포 방면 → 여의도 |
  | 집 → 역 | 800m |
  | 출근 | 08:30, 평일(출근 알림 08:15) |
  | 기준 | 6+ |

- **Hermes**: 모델은 OpenAI Codex(ChatGPT 로그인) `gpt-6.2-sol`이다. 플러그인은 `commute-mate` 0.2.0이다. 도구 4개(`commute_route`·`commute_today`·`commute_history`·`commute_change`)와 `pre_llm_call` 훅을 쓴다.

## 비밀 값이 있는 곳 (값은 적지 않는다)

| 파일 (이 맥) | 들어 있는 것 |
|---|---|
| 레포 `.env` | `SEOUL_GENERAL_KEY`, `SEOUL_REALTIME_KEY`, `ALLOWED_CHAT_IDS`, `DEV_CHAT_ID`, `TELEGRAM_BOT_TOKEN`(단독 실행용) |
| `~/.hermes/.env` | `TELEGRAM_BOT_TOKEN`, `TELEGRAM_ALLOWED_USERS` |
| `~/.ssh/id_ed25519` | 이 맥 SSH 개인 키 |

Windows로는 [windows-server.md](windows-server.md) E단계 명령으로 SSH를 통해 파일째 옮긴다. 채팅이나 git에는 넣지 않는다.

## 지킬 규칙

- **같은 텔레그램 봇은 한 곳에서만 받는다.** 두 곳이 받으면 약 3분 충돌한 뒤 한쪽이 텔레그램을 포기한다.
- **평일 07:30~09:30에는 배포·재시작·토큰 교체를 하지 않는다.**
- 이 맥에서 단독 봇(`python -m commute_mate.main`)을 띄우지 않는다. 레포 `.env`에 운영 봇 토큰이 있다.
- 푸시와 PR은 매번 사용자 승인을 받는다.
- **푸시하는 법**: 이 맥 키체인의 GitHub 기본 자격 증명은 이 레포 주인 계정이 아니다. 그래서 푸시할 때마다 레포 주인 계정의 gh 토큰을 한 번만 쓴다. gh 계정 전환이나 키체인은 건드리지 않는다.

  ```bash
  git -c credential.helper= \
      -c 'credential.helper=!f() { echo username=ckx9798; echo "password=$(gh auth token -u ckx9798)"; }; f' \
      push origin main
  ```

## 되돌릴 때 주의

같은 DB를 쓰면서 이 기능 이전 코드(`d4ca9c7`)로 되돌리면, 그날 세션 기록에 새 칸이 있어 예전 코드가 읽다가 오류를 낸다. 틱마다 예외가 나고 알림이 멈춘다. 되돌리기 전에 오늘 세션 행을 지운다. `/cmreset`은 새 코드에만 있다.

## 남은 일 (순서대로)

1. ~~오늘 밤 Windows 세팅~~ → 보류. 운영은 그 맥. 그 맥은 뚜껑 닫힘 잠자기 방지(`disablesleep`)가 꺼져 있고 macOS 자동 업데이트 설치가 켜져 있다. 필요하면 설정한다(PLAN §11 맥 설정 체크리스트)
2. **다음 출근**: 실제 역에서 "🤔 어느 열차 타셨어요?" 질문과 버튼을 확인한다. 집에서 한 시험에서는 탈 만한 열차가 하나뿐이라 나오지 않았다
3. 12/9 아침 기록 확인: 그 맥 `data/commute.db`의 `sessions`·`outbox`·`events`·`observations`. (그 맥 게이트웨이 해제는 Windows로 옮길 때만 한다)
4. 친구 chat_id: 친구가 `/start`를 보내면 개발자 chat에 온다 → `ALLOWED_CHAT_IDS`에 넣는다. Hermes 허용 사용자에는 넣지 않는다
5. 12/11(금) 주간 요약과 보고
6. 미룬 작은 문제 (최종 리뷰)
   - M2: LLM이 열차 시각을 숫자로 보내면 오류로 답한다 → 도구에서 `str()`로 바꾼다
   - M3: 그룹 채팅에서 주인의 출근 상황이 붙을 수 있다(지금은 1:1만 쓴다)
   - M4: 대화 출처(플랫폼 값)가 비어 있으면 주인으로 본다 → 친구에게 Hermes를 열기 전에 막는 쪽으로 고친다
   - M6: `test_unboard_on_second_leg_returns_to_transfer`의 `all()`이 빈 목록에서도 통과한다
   - M7: 말로 고칠 때는 "아직 안 온 열차" 규칙을 적용하지 않는다(사용자 말을 우선)
   - M8: 위 "되돌릴 때 주의"
   - M9: 지금 상황(`status_context`)과 조회 결과에 오늘 바꾼 출발 시각이 나오지 않는다
   - M11: 30분 안쪽의 지난 시각으로 출발 시각을 바꾸면 출근 알림과 재질문이 같은 분에 간다
   - M12: `Session.earlier_key`가 더 쓰이지 않는다(저장된 행 호환 때문에 남겨 둠)

## Claude와 이어서 하는 법

- (Windows 전환을 다시 할 때) C단계에서 이 맥 → WSL SSH 접속이 되면 "SSH 됨, 사용자 이름 ○○"라고 알린다. 이 맥의 Claude가 E·F단계와 확인을 SSH로 이어서 한다. D단계(ChatGPT 로그인)는 직접 한다.
- 새 세션에서 시작하면 이 문서, [windows-server.md](windows-server.md), [TODOS.md](../TODOS.md)를 먼저 읽게 한다.
