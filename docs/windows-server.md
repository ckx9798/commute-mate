# Windows 서버 세팅 실행 문서 (12/9 밤)

집 Windows 데스크탑의 WSL2(Ubuntu)에서 Hermes 게이트웨이와 출근 메이트를 상시로 돌린다. 맥은 개발용으로만 쓴다.
이 문서를 위에서부터 순서대로 따라 하면 된다. 결정 배경: [PLAN.md](../PLAN.md) §11, [설계](superpowers/specs/2026-12-09-train-correction-design.md) §6.

**목표**: 자기 전까지 Windows가 운영 봇을 받고, 12/10(목) 08:15 출근 알림이 Windows에서 오게 한다.
**걸리는 시간**: 약 1시간 30분 (재부팅 2번 포함)

## 0. 지금 상황 (12/9 18:00 기준)

- **운영 봇을 받는 곳이 없다.** 그 맥 게이트웨이는 봇을 받고 있지 않고, 이 맥 게이트웨이는 시험 뒤 껐다.
  - 그래서 충돌 걱정 없이 **지금 운영 봇 토큰 그대로** Windows에 설치한다.
  - 토큰 교체(@BotFather `/revoke`)는 Windows가 재부팅 시험까지 통과한 뒤 **맨 끝(I단계)**에 한다.
- 코드는 GitHub `main`(`7a424a4`)에 있다. 공개 레포라 로그인 없이 받는다.
- **다 끝내지 못하면 K단계(이 맥으로 밤새 돌리기)로 간다.** 그러지 않으면 내일 아침 알림이 없다.

## 지키는 규칙

- 봇 토큰, 서울 API 키, ChatGPT 로그인 코드는 **채팅(Claude 포함)에 붙여 넣지 않는다.** 터미널 입력 창에만 넣거나, 아래 명령처럼 SSH로 파일째 옮긴다.
- 평일 07:30~09:30에는 설치·재시작·토큰 교체를 하지 않는다.
- 운영 봇을 받는 게이트웨이는 **한 곳만** 켠다. Windows 게이트웨이가 켜져 있으면 이 맥에서 `hermes gateway run`을 하지 않는다.

## 순서 한눈에 보기

| 단계 | 할 일 | 하는 곳 | 누가 | 시간 |
|---|---|---|---|---|
| A | Tailscale, SSH 키 준비 | 이 맥 | 사용자 | 5분 |
| B | WSL2 + Ubuntu + systemd | Windows | 사용자 | 15분 |
| C | Tailscale + SSH 서버 → 이 맥에서 접속 확인 | Ubuntu | 사용자 | 10분 |
| D | Hermes 설치, ChatGPT 로그인 | Ubuntu | 사용자 (대화형) | 10분 |
| E | 레포 받기, 비밀 값 옮기기, 플러그인 설치 | Ubuntu·이 맥 | 🤖 Claude 가능 | 10분 |
| F | 게이트웨이 서비스 등록·시작 | Ubuntu | 🤖 Claude 가능 | 5분 |
| G | `/start`로 경로 등록, 확인 | 텔레그램 | 사용자 | 5분 |
| H | 상시 가동 설정 + 재부팅 시험 | Windows | 사용자 | 20분 |
| I | 운영 봇 토큰 교체 | 텔레그램·Ubuntu | 사용자 | 5분 |
| J | 자기 전 확인 | 전부 | 사용자 + Claude | 5분 |

> **C단계에서 이 맥 → Ubuntu SSH 접속이 되면** 이 맥의 Claude에게 "SSH 됨, 사용자 이름은 ○○"라고 알려 주세요. E·F와 확인 명령은 Claude가 SSH로 이어서 합니다. D(로그인)만 직접 하면 됩니다.

---

## A. 이 맥에서 미리 (5분)

이 맥 터미널:

```bash
brew install --cask tailscale        # 또는 App Store에서 "Tailscale"
open -a Tailscale                    # 메뉴 막대 아이콘 → Log in (Google 등). C단계와 같은 계정
ssh-keygen -t ed25519 -C mac-dev     # 엔터 3번 (암호 없이). 이미 있으면 건너뜀
cat ~/.ssh/id_ed25519.pub            # 이 한 줄을 C단계에서 붙여 넣는다 (공개키라 보여도 괜찮다)
```

## B. Windows: WSL2와 Ubuntu (15분, 재부팅 1번)

1. 시작 → "PowerShell" 오른쪽 클릭 → **관리자 권한으로 실행**

   ```powershell
   wsl --install -d Ubuntu
   ```

2. 재부팅하라고 하면 재부팅한다. 다시 로그인하면 Ubuntu 창이 열린다. 열리지 않으면 시작 메뉴에서 "Ubuntu"를 연다.
3. Ubuntu에서 사용자 이름과 비밀번호를 만든다. **사용자 이름을 적어 둔다.**
4. Ubuntu 창에서 systemd를 켠다.

   ```bash
   printf '[boot]\nsystemd=true\n' | sudo tee /etc/wsl.conf
   ```

5. PowerShell에서 `wsl --shutdown` → Ubuntu 창을 다시 연다.

   ```bash
   systemctl is-system-running          # running 또는 degraded면 된다
   sudo timedatectl set-timezone Asia/Seoul
   sudo apt-get update && sudo apt-get install -y git curl openssh-server
   date                                 # 휴대폰 시각과 1분 안으로 맞는지
   ```

## C. 원격 접속: Tailscale + SSH (10분)

Ubuntu 창:

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up --hostname commute-wsl   # 나온 주소를 Windows 브라우저에서 열어 A와 같은 계정으로 로그인
sudo systemctl enable --now ssh
mkdir -p ~/.ssh && chmod 700 ~/.ssh
nano ~/.ssh/authorized_keys                # A에서 본 공개키 한 줄 붙여 넣기 → Ctrl+O, 엔터, Ctrl+X
chmod 600 ~/.ssh/authorized_keys
whoami                                     # 사용자 이름 확인
```

이 맥 터미널에서 확인한다. 처음 접속할 때 묻는 질문에는 `yes`로 답한다.

```bash
ssh <사용자이름>@commute-wsl 'uname -a && date'
```

- `commute-wsl` 이름으로 찾지 못하면 Ubuntu에서 `tailscale ip -4`로 나온 주소(100.x.x.x)를 쓴다.
- **되면 Claude에게 "SSH 됨, 사용자 이름 ○○"라고 알려 준다.**

## D. Hermes 설치와 ChatGPT 로그인 (10분, 직접)

Ubuntu 창:

```bash
curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash
exec bash -l                               # 새로 생긴 hermes 명령을 쓰려고 셸을 다시 읽기
hermes --version
hermes model
```

- 설치 중에 메시징(텔레그램) 설정을 물으면 **건너뛴다**. 토큰은 E단계에서 넣는다.
- `hermes model`에서는 **OpenAI Codex(ChatGPT 로그인)**를 고른다. 이 맥과 같은 방식이다.
  - 주소와 코드가 나오면 Windows 브라우저에서 주소를 열고 코드를 넣는다.
  - 모델은 이 맥과 같은 `gpt-6.2-sol`을 고른다.
- 확인: `hermes auth status openai-codex`를 실행했을 때 `logged in`이 나오면 된다.

## E. 레포, 비밀 값, 플러그인 (10분, 🤖 Claude 가능)

**Ubuntu**에서 레포를 받는다.

```bash
git clone https://github.com/ckx9798/commute-mate ~/commute-mate
```

**이 맥**에서 비밀 값을 SSH로 옮긴다. 화면에는 값이 나오지 않는다.

```bash
U=<사용자이름>
# 레포 설정: 서울 API 키 2개, 허용 chat, 개발자 chat (봇 토큰은 넣지 않는다)
grep -E '^(SEOUL_GENERAL_KEY|SEOUL_REALTIME_KEY|ALLOWED_CHAT_IDS|DEV_CHAT_ID)=' ~/Desktop/Altinus/projects/sub/.env \
  | ssh $U@commute-wsl 'cat > ~/commute-mate/.env && chmod 600 ~/commute-mate/.env'
# Hermes 텔레그램: 운영 봇 토큰, 허용 사용자(본인 하나)
grep -E '^(TELEGRAM_BOT_TOKEN|TELEGRAM_ALLOWED_USERS)=' ~/.hermes/.env \
  | ssh $U@commute-wsl 'touch ~/.hermes/.env && cat >> ~/.hermes/.env && chmod 600 ~/.hermes/.env'
ssh $U@commute-wsl "grep -oE '^[A-Z_]+=' ~/commute-mate/.env ~/.hermes/.env | grep -E 'SEOUL|CHAT|TELEGRAM'"   # 이름만 확인
```

**Ubuntu**에서 플러그인을 설치한다.

```bash
cd ~/commute-mate && sh scripts/install-hermes-plugin.sh   # "설치 완료"
hermes plugins validate hermes-plugin                      # "Validation passed."
hermes plugins list --plain --no-bundled                   # commute-mate 0.2.0 enabled
```

설치 스크립트가 "Hermes의 uv를 찾지 못했어요"라고 하면 `ls ~/.hermes/tools/`로 경로를 확인한다.

## F. 게이트웨이 서비스 (5분, 🤖 Claude 가능)

Ubuntu:

```bash
sudo loginctl enable-linger "$USER"     # 로그인하지 않아도 사용자 서비스가 돈다
hermes gateway install                  # systemd 사용자 서비스 등록 (물으면 시작까지)
hermes gateway start                    # 이미 돌고 있으면 그대로
hermes gateway status
grep "출근 메이트 연결" ~/.hermes/logs/agent.log | tail -1
```

- 로그에 `출근 메이트 연결: 허용 [...], DB /home/<사용자>/commute-mate/data/commute.db, 실시간 키 있음`이 보여야 한다.
- 텔레그램 개발자 chat에 `[개발] 봇이 시작됐어요.`가 와야 한다.

## G. 경로 등록과 확인 (5분, 텔레그램)

새 DB라서 경로를 다시 등록한다. 이 맥에서 등록한 값과 같게 하면 된다.

| 항목 | 값 |
|---|---|
| 승차역 | 월곡 (6호선) |
| 방향(다음 역) | 고려대 |
| 하차역 | 여의도 → 갈아탈 역 **공덕** (5호선, 마포 방면) |
| 환승 시간 | 5분 |
| 집 → 역 거리 | 800m |
| 출근 시각 | 08:30 |
| 요일 | 평일 |
| 기준 | 6+ |

1. 봇에 `/start`를 보내 위 값으로 등록하고, 테스트 알림에 [네]를 누른다.
2. `/cmstatus`를 보낸다. `출근 08:30 (핑 08:30 - 15분), 요일 [0, 1, 2, 3, 4]`가 보여야 한다.
3. Hermes에 "내 출근 경로 알려줘"라고 물어 월곡 → 공덕 → 여의도로 답하는지 본다.

## H. 상시 가동과 재부팅 시험 (20분, Windows)

1. **WSL을 Windows와 함께 켜기**: 시작 → "작업 스케줄러" → 오른쪽 **작업 만들기**("기본 작업 만들기" 아님)
   - 일반
     - 이름: `WSL 상시 켜기`
     - **사용자의 로그온 여부에 관계없이 실행**, **가장 높은 수준의 권한으로 실행**
   - 트리거: 새로 만들기 → 작업 시작: **시작할 때**
   - 동작: 새로 만들기 → 프로그램 시작
     - 프로그램: `C:\Windows\System32\wsl.exe`
     - 인수: `-d Ubuntu --exec /bin/sh -c "sleep infinity"`
   - 조건: "컴퓨터의 AC 전원이 켜져 있는 경우에만 작업 시작" 해제
   - 설정: "다음 시간 이상 작업이 실행되면 중지" 해제
   - 확인을 누르면 Windows 계정 **비밀번호**를 묻는다(PIN이 아니다). Microsoft 계정이면 그 계정 비밀번호다.
2. **잠자기 끄기**: 설정 → 시스템 → 전원 → 화면, 절전 모드 시간 제한
   - 절전 모드: **안 함**
   - 화면 끄기: 아무 값이나 괜찮다
3. **업데이트 재시작 시간 피하기**: 설정 → Windows 업데이트 → 고급 옵션 → 사용 시간 → 수동 → **06:00 ~ 11:00**
4. (선택, 오늘 밤 생략 가능) BIOS에서 Restore on AC Power Loss를 Power On으로 바꾼다. 정전 뒤에도 자동으로 켜진다.
5. **재부팅 시험**: Windows를 다시 시작하고 **로그인하지 않은 채로** 둔다. 이 맥에서 확인한다.

   ```bash
   ssh <사용자이름>@commute-wsl '~/.local/bin/hermes gateway status'
   ```

   - 실행 중이고 개발자 chat에 `봇이 시작됐어요`가 다시 오면 통과다.
   - **접속이 안 되면**: 작업 스케줄러 트리거를 "로그온할 때"로 바꾸고, Windows에 로그인한 뒤 화면만 잠가 둔다(로그아웃하지 않는다). 이것은 Hermes 문서가 권하는 방식이다.

## I. 운영 봇 토큰 교체 (5분)

H단계 재부팅 시험을 통과한 뒤에만 한다. 옛 토큰을 가진 그 맥과 이 맥은 이때부터 봇을 받을 수 없다.

1. 휴대폰 텔레그램 @BotFather → `/revoke` → 운영 봇을 고른다 → 새 토큰을 복사한다.
2. Ubuntu 창(또는 이 맥에서 SSH)에서 실행한다. 붙여 넣은 값은 화면에 나오지 않는다.

   ```bash
   read -rs -p "새 토큰 붙여 넣기: " T && sed -i "s|^TELEGRAM_BOT_TOKEN=.*|TELEGRAM_BOT_TOKEN=$T|" ~/.hermes/.env && unset T && echo
   hermes gateway restart
   ```

3. 개발자 chat에 `봇이 시작됐어요`가 오고 `/cmstatus`에 답하면 끝이다.

## J. 자기 전 확인

- [ ] `/cmstatus`에 출근 08:30, 요일 평일이 나온다 → 내일 08:15 알림
- [ ] `ssh <사용자이름>@commute-wsl '~/.local/bin/hermes gateway status'` → 실행 중
- [ ] Windows 절전 "안 함", 전원 연결
- [ ] 이 맥에서 `pgrep -fl "hermes gateway"` → 아무것도 없다 (이 맥 게이트웨이 꺼짐)
- [ ] 이 맥 TODOS.md의 "2. Windows 전환"에 체크한다

## K. 다 끝내지 못했을 때 (플랜 B: 이 맥으로 밤새)

Windows 게이트웨이가 **꺼져 있을 때만** 한다. 두 곳을 동시에 켜면 안 된다.

1. 이 맥을 충전기에 꽂고 뚜껑을 열어 둔다.
2. 토큰을 이미 바꿨다면(I단계 뒤) 이 맥의 `~/.hermes/.env`도 새 토큰으로 바꾼다. 명령은 I단계 2번과 같다.
3. 이 맥의 DB에는 같은 경로(월곡 → 여의도 08:30)가 이미 등록돼 있다. 터미널 창 하나를 열어 실행하고 그대로 둔다.

   ```bash
   caffeinate -is ~/.local/bin/hermes gateway run
   ```

4. 내일 09:30 뒤에 이 창을 닫고 Windows 작업을 이어서 한다.

## 문제가 생기면

| 증상 | 볼 곳 / 할 일 |
|---|---|
| 봇이 답하지 않음 | `hermes gateway status`, `tail -50 ~/.hermes/logs/agent.log` |
| 로그에 `Telegram polling conflict` | 다른 곳(그 맥·이 맥)에서 같은 봇을 받고 있다. 한 곳을 끄거나 I단계로 토큰을 바꾼다 |
| 로그에 `출근 메이트를 켜지 않아요` | `~/commute-mate/.env`에 `SEOUL_GENERAL_KEY`·`ALLOWED_CHAT_IDS`가 있는지 |
| `다른 출근 메이트(단독 봇)가 같은 잠금 파일` | 단독 봇(`python -m commute_mate.main`)이 켜져 있다. 끈다 |
| 시각이 어긋남 | `date` 확인, 절전 설정 확인, `sudo hwclock -s` |
| 코드를 이전 버전으로 되돌려야 함 | 같은 DB로 `d4ca9c7` 이전 코드로 돌리면 그날 세션 행 때문에 오류가 난다. 오늘 세션을 먼저 지운다(`/cmreset`은 새 코드에만 있다) |

## 나중에 (그 맥에 갔을 때)

- `hermes gateway stop` → `hermes gateway uninstall` (launchd 해제)
- 12/9 아침 기록 확인: 그 맥 레포 `data/commute.db`의 `sessions`·`outbox`·`events`·`observations`
