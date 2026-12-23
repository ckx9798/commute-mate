"""하루 출근 세션의 상태 전이 (순수 함수).

   IDLE ─(핑)─▶ PINGED ─GO─▶ DEPARTING ─AUTO_BOARD/BOARD─▶ RIDING ─ALIGHT_PHASE─▶ ALIGHTING ─ARRIVE─▶ DONE
                                                       환승 경로의 1구간: RIDING/ALIGHTING ─TRANSFER─▶ TRANSFERRING
                                                       (leg=1, version+1) ─AUTO_BOARD/BOARD─▶ RIDING(2구간) ─ … ─▶ DONE
                  │            │ RETARGET(목표 변경)            │ NEXT_BOARDED(열차 변경, version+1)   ACK: 반복만 중지
                  │            └─SKIP─▶ SKIPPED                 └ BOARD: 자동 탑승 확인(tap)
                  ├─SKIP─▶ SKIPPED     SKIPPED/EXPIRED ─GO/BOARD─▶ 구제
                  └─EXPIRE─▶ EXPIRED   활성 ─CANCEL─▶ CANCELLED   DONE·CANCELLED는 모든 이벤트를 흡수
   UNBOARD(아직 안 탔음, version+1): RIDING/ALIGHTING ─▶ DEPARTING(1구간) 또는 TRANSFERRING(2구간)
   되돌리기는 apply가 아니라 restore(직전 스냅숏)로 한다. CANCELLED에서도 돌아올 수 있다.
   되돌리기는 직전 정정 하나만: ACK·ALIGHT_PHASE 밖의 전이는 undo를 지운다(엔진이 넘긴 단계까지 되감지 않게).
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, replace
from enum import Enum


class State(str, Enum):
    PINGED = "pinged"
    DEPARTING = "departing"
    RIDING = "riding"
    ALIGHTING = "alighting"
    TRANSFERRING = "transferring"
    DONE = "done"
    SKIPPED = "skipped"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class Ev(str, Enum):
    GO = "go"
    BOARD = "board"
    AUTO_BOARD = "auto_board"
    RETARGET = "retarget"
    NEXT_BOARDED = "next_boarded"
    SKIP = "skip"
    CANCEL = "cancel"
    ACK = "ack"
    ALIGHT_PHASE = "alight_phase"
    ARRIVE = "arrive"
    TRANSFER = "transfer"
    EXPIRE = "expire"
    UNBOARD = "unboard"


ACTIVE = {State.PINGED, State.DEPARTING, State.RIDING, State.ALIGHTING, State.TRANSFERRING}
PRE_RIDE = {State.PINGED, State.DEPARTING}
RIDE = {State.RIDING, State.ALIGHTING}
TERMINAL = {State.DONE, State.CANCELLED}


@dataclass(frozen=True)
class Session:
    id: int
    chat_id: int
    date: str  # KST 운행일 YYYY-MM-DD
    state: State
    version: int = 0
    left_home_at: int | None = None  # 운행일 초
    target_key: str | None = None
    target_judgment: str | None = None
    train_key: str | None = None
    board_mode: str | None = None  # auto | tap
    acked: bool = False
    countdown_msg_id: int | None = None
    judge_seq: int = 0
    earlier_key: str | None = None
    leg: int = 0  # 0: 첫 구간, 1: 갈아탄 뒤 구간
    xfer_at: int | None = None  # 환승역 도착 시각(운행일 초)
    xfer_train: str | None = None  # 환승역에 닿기 전 1구간 열차(키). 닿을 때까지 따라가 xfer_at을 고친다(12/23)
    undo: str | None = None  # 직전 정정 전 세션(snapshot JSON). 되돌리기 한 번에 쓴다
    quiet_before: int | None = None  # 이 시각(운행일 초)보다 이른 알림 슬롯은 보내지 않는다(정정·되돌리기 뒤)
    depart_at: int | None = None  # 오늘만 바꾼 출발 시각(운행일 초). 없으면 경로의 depart_time
    unboarded_key: str | None = None  # [아직 안 탔어요]로 탑승을 푼 열차. 이미 떠났으면 다시 목표로 잡지 않는다
    kind: str = "commute"  # commute: 등록 경로의 하루 출근 / trip: 일회용 경로 안내(경로 사본을 route에 들고 다닌다)
    route: dict | None = field(default=None, hash=False)  # 일회용 경로 사본. 출근 세션은 None(등록 경로를 쓴다)


def snapshot(s: Session) -> str:
    d = asdict(s)
    d.pop("id")
    d.pop("undo")
    d["state"] = s.state.value
    return json.dumps(d, ensure_ascii=False)


def restore(cur: Session, snap: str) -> Session:
    """스냅숏 시점으로 돌아간다. 버전을 올려 지난 버튼과 발송 기록이 새 상태에 섞이지 않게 한다."""
    d = json.loads(snap)
    d.update(id=cur.id, state=State(d["state"]), version=cur.version + 1, undo=None)
    return Session(**d)


KEEPS_UNDO = (Ev.ACK, Ev.ALIGHT_PHASE)


def apply(s: Session, ev: Ev, now: int, train_key: str | None = None) -> tuple[Session, bool]:
    s2, changed = _transition(s, ev, now, train_key)
    if changed and s2.undo is not None and ev not in KEEPS_UNDO:
        s2 = replace(s2, undo=None)  # 정정(Engine._commit)은 apply 뒤에 undo를 다시 넣는다
    return s2, changed


def _transition(s: Session, ev: Ev, now: int, train_key: str | None) -> tuple[Session, bool]:
    st = s.state
    if st in TERMINAL:
        return s, False
    if ev is Ev.GO and st in (State.PINGED, State.SKIPPED, State.EXPIRED):
        return replace(
            s, state=State.DEPARTING, left_home_at=now, target_key=None, target_judgment=None, leg=0, xfer_at=None, xfer_train=None,
            unboarded_key=None,
        ), True
    if ev is Ev.BOARD:
        if st in (State.PINGED, State.DEPARTING, State.SKIPPED, State.EXPIRED, State.TRANSFERRING):
            return replace(s, state=State.RIDING, board_mode="tap", train_key=train_key or s.target_key), True
        if st in RIDE:
            return replace(s, board_mode="tap", train_key=train_key or s.train_key), True
        return s, False
    if ev is Ev.AUTO_BOARD and st in (State.DEPARTING, State.TRANSFERRING):
        return replace(s, state=State.RIDING, board_mode="auto", train_key=train_key), True
    if ev is Ev.RETARGET and st in (State.DEPARTING, State.TRANSFERRING) and train_key:
        return replace(s, target_key=train_key, target_judgment=None), True
    if ev is Ev.NEXT_BOARDED and st in RIDE and train_key:
        return replace(s, state=State.RIDING, train_key=train_key, version=s.version + 1, acked=False), True
    if ev is Ev.SKIP and st in PRE_RIDE:
        return replace(s, state=State.SKIPPED), True
    if ev is Ev.CANCEL and st in ACTIVE:
        return replace(s, state=State.CANCELLED), True
    if ev is Ev.ACK and st in RIDE:
        return replace(s, acked=True), True
    if ev is Ev.ALIGHT_PHASE and st is State.RIDING:
        return replace(s, state=State.ALIGHTING), True
    if ev is Ev.ARRIVE and st in RIDE:
        return replace(s, state=State.DONE), True
    if ev is Ev.TRANSFER and st in RIDE and s.leg == 0:
        return replace(
            s, state=State.TRANSFERRING, leg=1, xfer_at=now, xfer_train=train_key, version=s.version + 1, train_key=None, target_key=None,
            target_judgment=None, board_mode=None, acked=False, countdown_msg_id=None, judge_seq=0, earlier_key=None,
            unboarded_key=None,
        ), True
    if ev is Ev.UNBOARD and st in RIDE:
        # [나가요] 없이 탔다가 풀면 지금부터 걸음을 센다(없으면 출발 카운트다운이 매번 0초 경과로 끝없이 밀린다)
        lh = s.left_home_at if s.left_home_at is not None or s.leg == 1 else now
        return replace(
            s, state=State.TRANSFERRING if s.leg == 1 else State.DEPARTING, version=s.version + 1, train_key=None,
            target_key=None, target_judgment=None, board_mode=None, earlier_key=None, countdown_msg_id=None,
            judge_seq=0, acked=False, left_home_at=lh, unboarded_key=s.train_key,
        ), True
    if ev is Ev.EXPIRE and (st in PRE_RIDE or st is State.TRANSFERRING):
        return replace(s, state=State.EXPIRED), True
    return s, False
