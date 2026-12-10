"""호선별 역 순서와 승차역 → 하차역 경로.

역 순서는 외부코드(FR_CODE) 숫자 순. 지선(FR_CODE에 '-')·숫자가 아닌 코드는 본선이 아니라 제외한다.
2호선 본선은 순환이라 끝(243)과 처음(201)이 이어진다.
"""

from __future__ import annotations

from dataclasses import dataclass

LOOP_LINES = {"02호선"}


@dataclass(frozen=True)
class Station:
    cd: str
    name: str
    fr: str
    line: str


def _fr_num(fr: str) -> int | None:
    return int(fr) if fr.isdigit() else None


def parse_line_stations(rows: list[dict]) -> list[Station]:
    out = []
    for r in rows:
        fr = str(r.get("FR_CODE", "")).strip()
        if _fr_num(fr) is None:
            continue
        out.append(Station(str(r["STATION_CD"]), str(r["STATION_NM"]).strip(), fr, str(r.get("LINE_NUM", ""))))
    out.sort(key=lambda s: _fr_num(s.fr))  # type: ignore[arg-type, return-value]
    return out


def parse_station_coords(rows: list[dict]) -> dict[str, tuple[float, float]]:
    """서울시 역 좌표(subwayStationMaster) → {역 코드: (위도, 경도)}. BLDN_ID가 시간표 API의 역 코드와 같다."""
    out: dict[str, tuple[float, float]] = {}
    for r in rows:
        cd = str(r.get("BLDN_ID") or "").strip()
        try:
            lat, lon = float(r.get("LAT")), float(r.get("LOT"))
        except (TypeError, ValueError):
            continue
        if cd:
            out[cd] = (lat, lon)
    return out


def _index(stations: list[Station], cd: str) -> int | None:
    for i, s in enumerate(stations):
        if s.cd == cd:
            return i
    return None


def neighbors(stations: list[Station], cd: str, loop: bool) -> tuple[Station | None, Station | None]:
    i = _index(stations, cd)
    if i is None:
        return None, None
    n = len(stations)
    prev_ = stations[(i - 1) % n] if (loop or i > 0) else None
    next_ = stations[(i + 1) % n] if (loop or i < n - 1) else None
    return prev_, next_


def path_between(stations: list[Station], board_cd: str, next_cd: str, alight_cd: str, loop: bool) -> list[Station] | None:
    """board → (next 방향으로) → alight. 방향이 안 맞거나 인접역이 아니면 None."""
    i, j, k = _index(stations, board_cd), _index(stations, next_cd), _index(stations, alight_cd)
    if i is None or j is None or k is None or i == k:
        return None
    n = len(stations)
    if (i + 1) % n == j and (loop or i + 1 < n):
        step = 1
    elif (i - 1) % n == j and (loop or i - 1 >= 0):
        step = -1
    else:
        return None
    out = [stations[i]]
    idx = i
    for _ in range(n):
        idx += step
        if not loop and not (0 <= idx < n):
            return None
        idx %= n
        out.append(stations[idx])
        if idx == k:
            return out
    return None


def find_station(stations: list[Station], text: str) -> Station | None:
    q = (text or "").strip()
    for cand in (q, q[:-1] if q.endswith("역") else None):
        if not cand:
            continue
        for s in stations:
            if s.name == cand:
                return s
    return None


def direction_to(stations: list[Station], from_cd: str, to_cd: str, loop: bool) -> Station | None:
    """from에서 to로 갈 때 탈 방향의 다음 역. 순환선은 더 짧은 쪽."""
    i, k = _index(stations, from_cd), _index(stations, to_cd)
    if i is None or k is None or i == k:
        return None
    n = len(stations)
    if loop:
        step = 1 if (k - i) % n <= (i - k) % n else -1
        return stations[(i + step) % n]
    return stations[i + 1] if k > i else stations[i - 1]
