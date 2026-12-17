"""[나가요] 이후 경과 시간으로 탈 수 있는 열차와 판정(천천히/서둘러요/뛰면 가능)을 계산한다.

    elapsed  = now − left_home_at
    frac     = min(1, elapsed / walk_s)
    rem_walk = max(60, walk_s × (1 − frac))   탑승 전엔 최소 60초
    rem_run  = max(30, run_s × (1 − frac))    계속 걸어왔다고 가정한 남은 거리를 뛰는 시간
    deadline = 승차역 예상 도착 − 근거별 오차 여유      (비관: 천천히/서둘러요/뛰면 가능 판정)
    slack    = deadline − now
    MISS는 낙관 기준으로만 낸다: 열차가 정시에 오고 정차 30초 동안 지금부터 뛰어도 못 탈 때.
    (비관 기준으로 MISS를 내면 탈 수 있는 열차를 너무 일찍 포기한다)

출발 목록(12/15~)은 이 판정으로 열차를 버리지 않는다. 봇은 [나가요]를 어디서 눌렀는지 모르기 때문이다.
판정은 [나가요] 시각 기준 라벨(Pace: 걸어서·빨리 걸으면·뛰면·역 근처라면)과 안 고르면 탈 자동 열차(auto_train)에만 쓴다.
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


class Pace(str, Enum):
    """출발 목록의 열차별 힌트. [나가요] 시각에 집에서 나왔다고 보고 어느 속도면 탈 수 있는지."""

    WALK = "walk"
    FAST = "fast"
    RUN = "run"
    NEAR = "near"  # 집에서라면 뛰어도 어려움. 역 근처면 탈 수 있어 버리지 않고 보여 준다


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


def pace(left_home_at: int, walk_s: int, run_s: int, margin_s: int, train: TrainETA) -> Pace:
    """[나가요] 시각 기준 라벨. 걷기·빨리 걷기((걷기 + 뛰기) ÷ 2)·뛰기 순으로 judge와 같은 여유로 본다."""
    walkable = (Judgment.CALM, Judgment.HURRY)
    if judge(left_home_at, left_home_at, walk_s, run_s, margin_s, train) in walkable:
        return Pace.WALK
    if judge(left_home_at, left_home_at, (walk_s + run_s) // 2, run_s, margin_s, train) in walkable:
        return Pace.FAST
    if judge(left_home_at, left_home_at, walk_s, run_s, margin_s, train) is Judgment.RUN:
        return Pace.RUN
    return Pace.NEAR


def auto_train(labeled: list[tuple[TrainETA, Pace]]) -> TrainETA | None:
    """안 고르면 탈 열차: 도착순으로 뛰면 탈 수 있는 첫 열차(뛰면·빨리 걸으면·걸어서), 없으면 첫 열차.
    목록이 보통 [📍 역 근처라면, 🏃 뛰면, 🚶 걸어서]라 2번째 줄이 된다(12/17 사용자 요청. 전에는 걸어서 탈 첫 열차)."""
    ordered = sorted(labeled, key=lambda x: x[0].board_expected)
    hit = next((tr for tr, p in ordered if p is not Pace.NEAR), None)
    return hit if hit is not None else (ordered[0][0] if ordered else None)
