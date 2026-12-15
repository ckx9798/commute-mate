"""온보딩 입력 파싱과 계산 (순수 함수)."""

from __future__ import annotations

import math
import re

from commute_mate.domain.timetable import TrainStop

WALK_M_PER_MIN = 72
RUN_M_PER_MIN = 150
PLATFORM_WALK_S = 120
PLATFORM_RUN_S = 90
DAYS = "월화수목금토일"
MAX_HOME_M = 5000  # 집 → 역 거리 상한(직접 입력과 위치 모두)
DETOUR = 1.3  # 직선거리 → 걷는 길 어림
EARTH_R_M = 6_371_000

# 시간표 INOUT_TAG ↔ 실시간 updnLine. 2026-12-08 실제 키로 6·5호선 열차 번호 대조해 확인(PLAN.md §6)
UPDN_FOR_INOUT = {1: "0", 2: "1"}


def parse_depart_time(text: str) -> str | None:
    t = (text or "").strip()
    m = re.fullmatch(r"(\d{1,2}):(\d{2})", t) or re.fullmatch(r"(\d{1,2})시\s*(?:(\d{1,2})분)?", t)
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2) or 0)
    if h > 23 or mi > 59:
        return None
    return f"{h:02d}:{mi:02d}"


def parse_distance(text: str) -> int | None:
    t = (text or "").strip().lower().replace(" ", "")
    m = re.fullmatch(r"(\d+(?:\.\d+)?)(km|m)?", t)
    if not m:
        return None
    v = float(m.group(1)) * (1000 if m.group(2) == "km" else 1)
    meters = int(round(v))
    return meters if 0 < meters <= MAX_HOME_M else None


def _round10(m: float) -> int:
    return int(round(m / 10)) * 10


def home_distance(home: tuple[float, float], station: tuple[float, float]) -> tuple[int, int]:
    """(직선 m, 걷는 길 어림 m). 직선은 하버사인, 걷는 길은 직선 × DETOUR. 둘 다 10m 단위."""
    lat1, lon1 = map(math.radians, home)
    lat2, lon2 = map(math.radians, station)
    a = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    straight = 2 * EARTH_R_M * math.asin(math.sqrt(a))
    return _round10(straight), _round10(straight * DETOUR)


def walk_run_from_distance(meters: int) -> tuple[int, int]:
    walk = round(meters / WALK_M_PER_MIN * 60) + PLATFORM_WALK_S
    run = round(meters / RUN_M_PER_MIN * 60) + PLATFORM_RUN_S
    return walk, run


def parse_two_minutes(text: str) -> tuple[int, int] | None:
    nums = re.findall(r"\d+", text or "")
    if len(nums) != 2:
        return None
    walk, run = int(nums[0]) * 60, int(nums[1]) * 60
    if not (0 < run <= walk <= 60 * 60):
        return None
    return walk, run


def parse_walk_run(text: str, old: tuple[int, int]) -> tuple[int, int] | None:
    """등록 뒤 걷기·뛰기 시간 바꾸기. '12 7'(걷기·뛰기 분) 또는 '12'(걷기만, 뛰기는 old의 비율). 범위는 parse_two_minutes와 같다."""
    nums = re.findall(r"\d+", text or "")
    if len(nums) == 2:
        return parse_two_minutes(text)
    if len(nums) != 1:
        return None
    walk = int(nums[0]) * 60
    run = min(walk, round(walk * old[1] / old[0])) if old[0] > 0 else walk
    return (walk, run) if 0 < run <= walk <= 60 * 60 else None


def parse_minutes(text: str) -> int | None:
    """환승 시간: 1~20분."""
    t = (text or "").strip().removesuffix("분").strip()
    return int(t) * 60 if t.isdigit() and 1 <= int(t) <= 20 else None


def parse_weekdays(text: str) -> list[int] | None:
    days = sorted({DAYS.index(ch) for ch in (text or "") if ch in DAYS})
    return days or None


def inout_from_timetables(board: dict[int, list[TrainStop]], nxt: dict[int, list[TrainStop]]) -> int | None:
    """승차역 출발 후 10분 안에 '다음 역'에 도착하는 같은 열차가 있는 방향 태그."""
    for tag in (1, 2):
        arrivals = {}
        for s in nxt.get(tag, []):
            if s.arr is not None:
                arrivals.setdefault(s.train_no, []).append(s.arr)
        for b in board.get(tag, []):
            if b.dep is None:
                continue
            if any(b.dep < a <= b.dep + 600 for a in arrivals.get(b.train_no, [])):
                return tag
    return None
