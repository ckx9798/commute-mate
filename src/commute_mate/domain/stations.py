"""호선별 역 순서와 승차역 → 하차역 경로.

역 순서는 외부코드(FR_CODE) 숫자 순. 지선(FR_CODE에 '-')·숫자가 아닌 코드는 본선이 아니라 제외한다.
새 노선(domain/lines.py의 KRIC_LINES)은 '글자 + 숫자' 코드(K226, A042 등)를 받아 그 순서로 정렬한다.
2호선 본선은 순환이라 끝(243)과 처음(201)이 이어진다.
"""

from __future__ import annotations

from dataclasses import dataclass

from commute_mate.domain.lines import KRIC_LINES, fr_sort_key, kric_fr_ok

LOOP_LINES = {"02호선"}


@dataclass(frozen=True)
class Station:
    cd: str
    name: str
    fr: str
    line: str


def _fr_num(fr: str) -> int | None:
    return int(fr) if fr.isdigit() else None


def _sort_key(s: Station) -> tuple[str, int, int]:
    k = KRIC_LINES.get(s.line)
    return fr_sort_key(s.fr, k.base_digits) if k else ("", int(s.fr), 0)


def parse_line_stations(rows: list[dict]) -> list[Station]:
    """1~9호선은 숫자 코드(본선)만, 새 노선(KRIC_LINES)은 글자 + 숫자 코드까지 받는다. 지선('-')은 둘 다 뺀다."""
    out = []
    for r in rows:
        fr = str(r.get("FR_CODE", "")).strip()
        line = str(r.get("LINE_NUM", ""))
        ok = kric_fr_ok(fr) if line in KRIC_LINES else _fr_num(fr) is not None
        if not ok:
            continue
        out.append(Station(str(r["STATION_CD"]), str(r["STATION_NM"]).strip(), fr, line))
    out.sort(key=_sort_key)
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


def bare_name(name: str) -> str:
    """끝의 '역'을 뗀 이름. 서울시 자료는 '서울역'(1·4호선·공항철도)과 '서울'(GTX-A)처럼 섞여 있다."""
    n = (name or "").strip()
    return n[:-1] if n.endswith("역") and len(n) > 1 else n


def find_station(stations: list[Station], text: str) -> Station | None:
    q = bare_name(text)
    if not q:
        return None
    for s in stations:
        if bare_name(s.name) == q:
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
