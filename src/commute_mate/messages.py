"""모든 문구와 버튼. 다른 모듈은 여기 함수만 부른다."""

from __future__ import annotations

from commute_mate.clock import hhmm
from commute_mate.domain.departure import Judgment

END = "하차알림을 종료합니다."
STALE = "지난 버튼이에요"
NO_ROUTE = "먼저 경로를 등록해 주세요. /start 를 보내면 시작해요."


def cb(sid: int, version: int, action: str) -> str:
    return f"v1:{sid}:{version}:{action}"


def parse_cb(data: str) -> tuple[int, int, str] | None:
    parts = (data or "").split(":")
    if len(parts) != 4 or parts[0] != "v1" or not parts[1].isdigit() or not parts[2].isdigit():
        return None
    return int(parts[1]), int(parts[2]), parts[3]


def _mins(sec: int) -> int:
    return max(0, round(sec / 60))


def basis_label(basis: str, delay: int) -> str:
    if basis in ("rt2", "rt1"):
        if abs(delay) < 15:
            return "실시간 반영(정시)"
        sign, a = ("+" if delay > 0 else "-"), abs(delay)
        if a < 60:
            return f"실시간 반영({sign}{a}초)"
        return f"실시간 반영({sign}{a // 60}분{f' {a % 60}초' if a % 60 else ''})"
    if basis == "median":
        return "주변 열차 지연 반영"
    return "시간표 기준"


def ping(sid: int, version: int, alight: str) -> tuple[str, list]:
    return (
        f"☀️ 곧 출근 시간이에요. 집을 나설 때 [나가요]를 눌러 주세요. ({alight}까지 챙겨 드릴게요)",
        [[("나가요", cb(sid, version, "go")), ("오늘 쉼", cb(sid, version, "skip"))]],
    )


def reping(sid: int, version: int) -> tuple[str, list]:
    return ("🚪 나가셨어요? 집을 나설 때 눌러 주세요.", [[("나가요", cb(sid, version, "go")), ("오늘 쉼", cb(sid, version, "skip"))]])


_HEAD = {
    Judgment.CALM: "🚶 천천히 가도 돼요",
    Judgment.HURRY: "🚶‍♂️ 서둘러요",
    Judgment.RUN: "🏃 계속 걸어오셨다면 뛰면 가능해요",
}


def countdown(
    judgment: Judgment,
    now: int,
    target_arr: int,
    next_arr: int | None,
    rem_walk: int,
    basis: str,
    delay: int,
    run_opt_arr: int | None = None,
) -> str:
    lines = [_HEAD[judgment], f"{hhmm(target_arr)} 열차까지 {_mins(target_arr - now)}분 (걸어서 {_mins(rem_walk)}분)"]
    if run_opt_arr is not None:
        lines.append(f"뛰면 {hhmm(run_opt_arr)}도 가능해요 (타면 [탔어요])")
    if next_arr is not None:
        lines.append(f"못 타면 다음 {hhmm(next_arr)}" if judgment is Judgment.RUN else f"다음 {hhmm(next_arr)}")
    lines.append(basis_label(basis, delay))
    return "\n".join(lines)


def countdown_buttons(sid: int, version: int) -> list:
    return [[("탔어요", cb(sid, version, "board")), ("다음 열차 탈게요", cb(sid, version, "next"))]]


NO_TRAIN = "😓 지금 탈 수 있는 열차 정보를 못 찾았어요. 열차를 타면 [탔어요]를 눌러 주세요."


def cd_alert(n: int, target_arr: int) -> str:
    return f"⏱ {hhmm(target_arr)} 열차 {n}분 전"


def boarded(
    mode: str,
    board_time: int,
    train_no: str,
    alight: str,
    eta: int,
    first_alert: int,
    basis: str,
    delay: int,
    earlier_arr: int | None = None,
) -> str:
    head = f"✅ {hhmm(board_time)} 열차({train_no}호) 탄 걸로 볼게요" if mode == "auto" else f"✅ 탑승 확인 · {hhmm(board_time)} 열차({train_no}호)"
    lines = [head, f"{alight} {hhmm(eta)} 도착 예정 · 첫 알림 {hhmm(first_alert)}", basis_label(basis, delay)]
    if earlier_arr is not None:
        lines.append(f"뛰어서 {hhmm(earlier_arr)} 열차를 타셨다면 [이전 열차 탔어요]를 눌러 주세요")
    return "\n".join(lines)


def boarded_buttons(sid: int, version: int, earlier: bool = False) -> list:
    row = [("다음 열차 탔어요", cb(sid, version, "nextb"))]
    if earlier:
        row.insert(0, ("이전 열차 탔어요", cb(sid, version, "prevb")))
    return [row]


def alight1(alight: str, remaining: int, eta: int, basis: str, delay: int) -> str:
    return f"🔔 곧 {alight}이에요. {remaining}정거장 남았어요 ({hhmm(eta)} 도착 예정 · {basis_label(basis, delay)})"


def alight2(alight: str, remaining: int, eta: int, now: int) -> str:
    where = "다음 역이" if remaining <= 1 else f"{remaining}정거장 뒤가"
    return f"🔔 {where} {alight}이에요. 내릴 준비하세요 (약 {max(1, _mins(eta - now))}분)"


def ack_buttons(sid: int, version: int) -> list:
    return [[("확인", cb(sid, version, "ack"))]]


SKIPPED = "오늘은 쉴게요. 내일 봬요."
CANCELLED = "오늘 알림을 껐어요."
HELP = "출근할 때 [나가요]를 누르거나 '나가요'라고 보내 주세요. 경로를 다시 등록하려면 /start"
TEST_ALERT = ("🔔 테스트 알림이에요. 소리나 진동이 울렸나요?", [[("네", "t:yes"), ("아니요", "t:no")]])
TEST_YES = "좋아요. 출근일 아침에 먼저 알려 드릴게요."
TEST_NO = "텔레그램 설정 → 알림에서 이 대화의 알림을 켜 주세요. 휴대폰 설정에서도 텔레그램 알림이 허용돼 있어야 해요."
