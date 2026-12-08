"""[나가요] 이후 경과 시간으로 탈 수 있는 열차와 판정(천천히/서둘러요/뛰면 가능)을 계산한다.

    elapsed  = now − left_home_at
    frac     = min(1, elapsed / walk_s)
    rem_walk = max(60, walk_s × (1 − frac))   탑승 전엔 최소 60초
    rem_run  = max(30, run_s × (1 − frac))    계속 걸어왔다고 가정한 남은 거리를 뛰는 시간
    deadline = 승차역 예상 도착 − 근거별 오차 여유      (비관: 천천히/서둘러요/뛰면 가능 판정)
    slack    = deadline − now
    MISS는 낙관 기준으로만 낸다: 열차가 정시에 오고 정차 30초 동안 지금부터 뛰어도 못 탈 때.
    (비관 기준으로 MISS를 내면 탈 수 있는 열차를 너무 일찍 포기한다)

목표 열차는 걸어서 탈 수 있는(CALM·HURRY) 첫 열차. 그보다 이른 RUN 열차는 "뛰면 ○○도 가능" 선택지로만 보여 준다.
걸어서 탈 열차가 없으면 RUN 열차가 목표. 한번 목표가 된 열차는 MISS가 될 때까지 유지한다.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum

TOLERANCE_S = {"rt2": 30, "rt1": 60, "median": 90, "tt": 120}
DWELL_S = 30


class Judgment(str, Enum):
    CALM = "calm"
    HURRY = "hurry"
    RUN = "run"
    MISS = "miss"


SEVERITY = {Judgment.CALM: 0, Judgment.HURRY: 1, Judgment.RUN: 2, Judgment.MISS: 3}


@dataclass(frozen=True)
class TrainETA:
    key: str
    train_no: str
    board_expected: int  # 운행일 초
    basis: str

    @property
    def deadline(self) -> int:
        return self.board_expected - TOLERANCE_S.get(self.basis, 120)


def judge(now: int, left_home_at: int, walk_s: int, run_s: int, margin_s: int, train: TrainETA) -> Judgment:
    frac = min(1.0, max(0, now - left_home_at) / max(1, walk_s))
    rem_walk = max(60, walk_s * (1 - frac))
    rem_run = max(30, run_s * (1 - frac))
    slack = train.deadline - now
    if slack >= rem_walk + margin_s:
        return Judgment.CALM
    if slack >= rem_walk:
        return Judgment.HURRY
    if slack >= rem_run or (train.board_expected + DWELL_S - now) >= rem_run:
        return Judgment.RUN
    return Judgment.MISS


def plan_departure(
    now: int,
    left_home_at: int,
    walk_s: int,
    run_s: int,
    margin_s: int,
    trains: list[TrainETA],
    held_key: str | None,
) -> tuple[TrainETA | None, Judgment | None, TrainETA | None, TrainETA | None]:
    """(목표 열차, 판정, 그다음 열차, 목표보다 이른 '뛰면 가능' 열차)."""
    trains = sorted(trains, key=lambda x: x.board_expected)
    judged = [(tr, judge(now, left_home_at, walk_s, run_s, margin_s, tr)) for tr in trains]
    walkable = (Judgment.CALM, Judgment.HURRY)
    pick = next((i for i, (tr, jd) in enumerate(judged) if tr.key == held_key and jd is not Judgment.MISS), None)
    if pick is None:
        pick = next((i for i, (_, jd) in enumerate(judged) if jd in walkable), None)
    if pick is None:
        pick = next((i for i, (_, jd) in enumerate(judged) if jd is Judgment.RUN), None)
    if pick is None:
        return None, None, None, None
    target, jd = judged[pick]
    nxt = judged[pick + 1][0] if pick + 1 < len(judged) else None
    run_opt = next((tr for tr, j in judged[:pick] if j is Judgment.RUN), None)
    return target, jd, nxt, run_opt
