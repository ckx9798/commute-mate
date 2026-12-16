"""환승 시간과 빠른 환승 위치. 공공데이터포털 파일을 레포에 넣어 메모리에서 찾는다(네트워크 없음, 키 없음).

- data/transfer_time.csv: 서울교통공사_환승역거리 소요시간 정보 (data.go.kr 15044419, 기준 2026-08-31).
  1~8호선 환승역. 소요시간은 거리 ÷ 1.2m/s 이론값이라 하차·계단·인파 시간을 TRANSFER_BUFFER_S로 더한다.
- data/fast_transfer.csv: 국토교통부_철도역 빠른 환승 정보 (data.go.kr 15151816, 2026-11-13).
  역·진행 방향(종착역명)·갈아탈 노선·갈아탄 뒤 다음 역별로 환승 통로에 가까운 칸(차량순서)과 문(차량출입문번호).
  종착역명은 실제 종착역일 때도, 바로 다음 역일 때도 있다(2호선 등).

데이터가 바뀌면 같은 이름의 UTF-8 CSV로 바꿔 넣으면 된다. 파일을 못 읽으면 빈 데이터로 보고 None을 돌려준다.
"""

from __future__ import annotations

from commute_mate.domain.lines import KRIC_LINES, base_line
import csv
import logging
import re
from functools import cache
from pathlib import Path

from commute_mate.domain.stations import Station

log = logging.getLogger(__name__)

DATA = Path(__file__).parent / "data"
TRANSFER_BUFFER_S = 60


def _station(name: str) -> str:
    n = re.sub(r"\(.*?\)\s*$", "", (name or "").strip()).strip()
    return n[:-1] if n.endswith("역") and len(n) > 1 else n


def _line(name: str) -> str:
    n = base_line((name or "").strip())  # 2호선 지선(별도 노선)은 자료에서 2호선
    if n in KRIC_LINES:  # 서울시 LINE_NUM(김포도시철도 등) → 자료의 이름(김포골드라인 등)
        n = KRIC_LINES[n].label
    n = n.lstrip("0")
    if n.isdigit():
        return f"{n}호선"
    return n[:-1] if n.endswith("선") and not n.endswith("호선") else n


def _rows(file: str) -> list[dict]:
    try:
        with open(DATA / file, encoding="utf-8-sig", newline="") as f:
            return list(csv.DictReader(f))
    except (OSError, csv.Error, UnicodeDecodeError) as e:
        log.warning("환승 데이터를 읽지 못했어요: %s (%s)", file, e)
        return []


@cache
def _times() -> dict[tuple[str, str, str], int]:
    out = {}
    for r in _rows("transfer_time.csv"):
        try:
            m, s = (r.get("환승소요시간") or "").split(":")
            out[(_line(r["호선"]), _station(r["환승역명"]), _line(r["환승노선"]))] = int(m) * 60 + int(s)
        except (KeyError, ValueError):
            continue
    return out


@cache
def _fast() -> dict[tuple[str, str, str, str], list[tuple[str, str]]]:
    """(노선, 역, 환승선, 환승이후역) → [(종착역명, "칸-문")]"""
    out: dict[tuple[str, str, str, str], list[tuple[str, str]]] = {}
    for r in _rows("fast_transfer.csv"):
        try:
            key = (_line(r["노선명"]), _station(r["역명"]), _line(r["환승선명"]), _station(r["환승이후역명"]))
            spot = f"{int(r['차량순서'])}-{int(r['차량출입문번호'])}"
        except (KeyError, ValueError, TypeError):
            continue
        out.setdefault(key, []).append((_station(r["종착역명"]), spot))
    return out


def transfer_seconds(line1: str, station: str, line2: str) -> int | None:
    """환승 시간(초) = 데이터의 환승소요시간 + TRANSFER_BUFFER_S. 데이터에 없으면 None."""
    s = _times().get((_line(line1), _station(station), _line(line2)))
    return None if s is None else s + TRANSFER_BUFFER_S


def ahead_names(stations: list[Station], board_cd: str, next_cd: str, from_cd: str, loop: bool) -> list[str]:
    """board→next 방향으로 from_cd 다음 역부터의 역 이름. 비순환은 끝까지, 순환은 반 바퀴(len//2)까지."""
    idx = {s.cd: i for i, s in enumerate(stations)}
    bi, ni, fi = idx.get(board_cd), idx.get(next_cd), idx.get(from_cd)
    if bi is None or ni is None or fi is None:
        return []
    n = len(stations)
    step = 1 if (bi + 1) % n == ni else -1
    out, j = [], fi
    for _ in range(n // 2 if loop else n):
        j += step
        if loop:
            j %= n
        elif not 0 <= j < n:
            break
        out.append(stations[j].name)
    return out


def fast_transfer(line1: str, station: str, ahead: list[str], line2: str, line2_next: str) -> str | None:
    """빠른 환승 위치 "칸-문". 종착역명이 진행 방향 앞쪽(ahead)에 있는 행 중 가장 가까운 것. 없으면 None."""
    rows = _fast().get((_line(line1), _station(station), _line(line2), _station(line2_next)), [])
    pos = {_station(a): i for i, a in reversed(list(enumerate(ahead)))}
    hits = sorted((pos[end], spot) for end, spot in rows if end in pos)
    return hits[0][1] if hits else None
