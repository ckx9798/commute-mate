# Windows 서버 체크리스트 (WSL2 + Hermes)

집 Windows 데스크탑의 WSL2(Ubuntu)에서 Hermes 게이트웨이와 출근 메이트를 돌린다. 맥은 코드 개발용이다.
결정 기록: [PLAN.md](../PLAN.md) §11, [설계](superpowers/specs/2026-12-09-train-correction-design.md) §6.

- **평일 07:30~09:30에는 설치·재시작·토큰 교체를 하지 않는다.**
- 봇 토큰과 API 키는 채팅에 붙여 넣지 않는다. 각 프로그램의 입력 창(`hermes gateway setup`)이나 편집기로 넣는다.
- 오늘 밤 끝내지 못하면 토큰을 바꾸지 않는다(8번). 그러면 다음 날 아침은 그 맥이 그대로 맡는다.

## 1. WSL2와 Ubuntu

PowerShell(관리자):

```powershell
wsl --install -d Ubuntu
```

재부팅 뒤 Ubuntu를 열어 사용자 이름과 비밀번호를 만든다. Ubuntu 안에서 systemd를 켠다.

```bash
printf '[boot]\nsystemd=true\n' | sudo tee /etc/wsl.conf
```

PowerShell에서 `wsl --shutdown` 뒤 Ubuntu를 다시 열고 확인한다.

```bash
systemctl is-system-running   # running 또는 degraded면 된다
```

## 2. Hermes

```bash
curl -fsSL https://hermes-agent.nousresearch.com/install.sh | bash
hermes model            # OpenAI 로그인
hermes gateway setup    # 텔레그램: 봇 토큰, 허용 사용자는 본인 chat_id 하나만
```

> 8번 전까지는 **테스트 봇 토큰**을 넣는다. 운영 봇 토큰은 8번에서 새로 받아 넣는다.

## 3. 레포와 플러그인

```bash
sudo apt-get install -y git
git clone https://github.com/ckx9798/commute-mate ~/commute-mate
cd ~/commute-mate
cp .env.example .env && nano .env   # SEOUL_GENERAL_KEY, SEOUL_REALTIME_KEY, ALLOWED_CHAT_IDS, DEV_CHAT_ID
sh scripts/install-hermes-plugin.sh # "설치 완료"가 나와야 한다
hermes gateway install              # systemd 사용자 서비스로 등록
sudo loginctl enable-linger "$USER" # 로그인하지 않아도 사용자 서비스가 돈다
hermes gateway restart
grep "출근 메이트 연결" ~/.hermes/logs/agent.log | tail -1
```

- `install-hermes-plugin.sh`가 Hermes의 uv·python을 못 찾으면 `ls ~/.hermes/tools/`로 경로를 확인한다.
- 출근 DB와 Hermes 기억은 그 맥에서 옮기지 않는다(새로 시작).

## 4. Windows가 켜지면 WSL도 켜기

작업 스케줄러 → 작업 만들기:

- 일반: "사용자의 로그온 여부에 관계없이 실행", "가장 높은 수준의 권한으로 실행"
- 트리거: 시작할 때
- 동작: 프로그램 `wsl.exe`, 인수 `-d Ubuntu --exec /bin/sh -c "sleep infinity"`
- 조건: "컴퓨터의 AC 전원이 켜져 있는 경우에만 작업 시작" 끄기
- 설정: "작업이 실행되는 시간 제한" 끄기

자동 로그인은 켜지 않는다. Hermes 문서(windows-wsl-quickstart)는 "로그온할 때" 트리거를 쓰지만, 자동 로그인 없이 정전·업데이트 재부팅 뒤에도 켜지도록 "시작할 때" 트리거를 쓴다.
확인: 재부팅한 뒤 로그인하지 않은 채로 6번의 SSH로 들어가 `hermes gateway status`가 실행 중인지 본다. 안 되면 트리거를 "로그온할 때"로 바꾸고 이 PC는 로그인해 둔다.

## 5. 상시 가동

- 설정 → 시스템 → 전원: 잠자기 "안 함" (WSL은 잠들었다 깨면 시계가 어긋날 수 있다)
- 설정 → Windows 업데이트 → 고급 옵션 → 사용 시간: 06:00~11:00 (업데이트 재시작이 출근 시간에 걸리지 않게)
- BIOS: Restore on AC Power Loss → Power On (정전 뒤 자동으로 켜짐)
- 시계 확인: Ubuntu에서 `date`가 휴대폰 시각과 1분 안으로 맞는지

## 6. 원격 접속 (Tailscale + SSH)

```bash
curl -fsSL https://tailscale.com/install.sh | sh
sudo tailscale up
sudo apt-get install -y openssh-server && sudo systemctl enable --now ssh
mkdir -p ~/.ssh && nano ~/.ssh/authorized_keys   # 맥의 ~/.ssh/id_ed25519.pub 내용을 붙여 넣기
```

맥에서 `ssh <사용자>@<tailscale 이름>`으로 들어가지는지 확인한다.

## 7. 경로 등록과 시험

1. 봇에 `/start` → 경로 등록 → 테스트 알림에 [네]
2. `/cmreset` → [나가요] → [탔어요] → "어느 열차 타셨어요?"가 나오면 버튼으로 고르기
3. Hermes에 "앞 열차 탔어" → 봇의 "✅ … 열차로 바꿨어요 [되돌리기]"
4. `/cmstatus`로 오늘 세션 확인

## 8. 전환 (운영 봇으로)

1. @BotFather → `/revoke` → 운영 봇 선택 → 새 토큰 받기 (옛 토큰을 쓰는 그 맥 Hermes는 이때부터 봇을 받지 못한다)
2. WSL의 `~/.hermes/.env`에서 `TELEGRAM_BOT_TOKEN`을 새 토큰으로 바꾸기
3. `hermes gateway restart`
4. 개발자 chat에 "봇이 시작됐어요"가 왔는지 확인
5. 운영 봇에서 `/start`로 경로를 다시 등록(테스트 봇 DB와 같은 DB라면 생략)

## 9. 끝내지 못했을 때

토큰을 바꾸지 않는다. 그 맥의 Hermes가 다음 날 아침을 그대로 맡는다. Windows 쪽 게이트웨이는 테스트 봇에만 붙어 있으므로 켜 둬도 충돌하지 않는다.

## 그 뒤 (그 맥에 갔을 때)

- 그 맥 Hermes 게이트웨이 멈추기: `hermes gateway stop`, launchd 해제: `hermes gateway uninstall`
- 12/9 아침 기록 확인: 그 맥 레포의 `data/commute.db` (`sessions`, `outbox`, `events`, `observations`)
