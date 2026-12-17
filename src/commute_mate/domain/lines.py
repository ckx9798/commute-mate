"""KRIC 시간표로 지원하는 노선(1~9호선 밖, 1단계 13개).

키는 서울시 역 목록 API의 LINE_NUM. 1~9호선은 여기 없고 서울시 시간표를 그대로 쓴다.
- op·ln: KRIC 운영기관·노선 코드(역 코드는 data/kric_stations.csv)
- realtime: 서울시 실시간 위치 API의 노선 이름. None이면 위치를 조회하지 않고 시간표로만 안내한다
  (실시간이 없거나, 번호가 시간표 열차와 안 이어지는 노선). 12/16 대조(실시간 관측이 그럴듯한 지연 -2~+10분으로 붙는 비율):
  서해선 5/5, 수인분당 19/23, 경강 3/4(벗어난 건 모두 모델이 버리는 이른 도착) → 켬.
  공항철도 0/17(번호는 같은데 시각이 ±15~30분 어긋남: 다른 열차), 신분당 0 → 끔.
  우이신설·신림·GTX-A는 실시간 번호가 시간표 번호와 일정한 규칙으로 달라(realtime_train_no) 12/16 저녁 대조
  (우이신설 60/61, GTX-A 30/31, 신림 53/53, 지금 방식은 12·8·0) 뒤 켬
- up_end: 실시간 updnLine "0"(상행) 열차가 가는 끝. 역 코드 순서의 작은 쪽이 low. 12/16 실시간 대조로 우이신설만 high
- seg_s: 후보 열차 판정의 역당 한도(초). 12/16 KRIC 실측 최대 + 60초를 30초 단위로 올림(180초 아래로는 두지 않음).
  scripts/build_kric_map.py가 다시 재서 출력한다. 1~9호선은 180초
- base_digits: 역 코드 숫자의 기본 자리수. 더 긴 코드는 그 앞 역 뒤에 끼운다(공항철도 A042 = A04 다음)
- up_ends: 갈라지는 노선(경의중앙·경춘)의 상행 끝 역 이름(연결 데이터의 끝 역). 고른 방향의 운행 끝 역이 이 역이면 상행(up_end 대신)
설계: docs/superpowers/specs/2026-12-16-new-lines-phase1-design.md

갈라지는 노선(2단계)의 연결은 data/line_graph.json(scripts/build_line_graph.py로 생성). 2호선 성수·신정 지선은
본선과 따로 다니는 셔틀이라 별도 노선(`02호선 성수지선` 등)으로 두고, base는 서울시 LINE_NUM이다.
설계: docs/superpowers/specs/2026-12-16-branch-lines-phase2-design.md
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Literal

from commute_mate.domain.timetable import MAX_SEGMENT_S

_CODE = re.compile(r"^([A-Za-z]*)(\d+)$")
GRAPH_FILE = Path(__file__).resolve().parents[1] / "data" / "line_graph.json"


@dataclass(frozen=True)
class KricLine:
    label: str
    op: str
    ln: str
    realtime: str | None
    up_end: Literal["low", "high"]
    seg_s: int
    base_digits: int | None = None
    up_ends: tuple[str, ...] = ()


KRIC_LINES: dict[str, KricLine] = {
    "수인분당선": KricLine("수인분당선", "KR", "K1", "수인분당선", "low", 360),
    "신분당선": KricLine("신분당선", "DX", "D1", None, "low", 480),
    "공항철도": KricLine("공항철도", "AR", "A1", None, "low", 570, base_digits=2),
    "우이신설경전철": KricLine("우이신설선", "UI", "UI", "우이신설선", "high", 390),
    "서해선": KricLine("서해선", "SW", "WS", "서해선", "low", 450),
    "경강선": KricLine("경강선", "KR", "K5", "경강선", "low", 420),
    "신림선": KricLine("신림선", "SL", "L1", "신림선", "low", 210),
    "GTX-A": KricLine("GTX-A", "GX", "A", "GTX-A", "low", 480),
    "김포도시철도": KricLine("김포골드라인", "GM", "G1", None, "low", 450),
    "인천선": KricLine("인천1호선", "IC", "I1", None, "low", 300),
    "인천2호선": KricLine("인천2호선", "IC", "I2", None, "low", 270),
    "의정부경전철": KricLine("의정부경전철", "UL", "U1", None, "low", 180),
    "용인경전철": KricLine("용인에버라인", "EV", "E1", None, "low", 210),
    # 2단계(갈라지는 노선). seg_s: 경의중앙은 K2201 한 대의 금촌→금릉 1200초를 빼고 잰 최대 360초 + 60(12/16)
    "경의선": KricLine("경의중앙선", "KR", "K4", "경의중앙선", "low", 420, up_ends=("임진강",)),
    "경춘선": KricLine("경춘선", "KR", "K2", "경춘선", "low", 540, up_ends=("청량리", "광운대")),
}


# 갈림역 방향 버튼 힌트: 실제 끝 역이 낯설면 익숙한 역으로(12/16 리뷰). 연천·임진강·지평까지 가는 열차는 적다
_END_HINTS = {"01호선": {"연천": "소요산"}, "경의선": {"임진강": "문산", "지평": "용문"}}


def end_hint(line: str, end: str | None) -> str | None:
    return _END_HINTS.get(line, {}).get(end, end) if end else end


@cache
def line_graph() -> dict[str, dict]:
    """{노선: {"base": 서울시 LINE_NUM 또는 None, "segments": [[[STATION_CD, 이름], ...], ...], "edge_s": {"코드|코드": 초},
    "services": [[끝 역 코드, 끝 역 코드], ...]}}. services는 실제로 열차가 이어 다니는 끝 역 쌍. 파일이 없으면 빈 값."""
    try:
        return json.loads(GRAPH_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def graph_codes(line: str) -> list[str]:
    """연결 데이터의 역 코드를 구간 순서대로(중복 없이). 데이터가 없는 노선은 빈 목록."""
    out: list[str] = []
    for seg in (line_graph().get(line) or {}).get("segments", []):
        out += [cd for cd, _ in seg if cd not in out]
    return out


def base_line(line: str) -> str:
    """별도 노선(2호선 지선)의 서울시 LINE_NUM. 나머지는 그대로."""
    return (line_graph().get(line) or {}).get("base") or line


def virtual_lines(base: str) -> list[str]:
    return [line for line, g in line_graph().items() if g.get("base") == base]


def line_label(line: str) -> str:
    k = KRIC_LINES.get(line)
    if k:
        return k.label
    return line.lstrip("0") if line[:1] == "0" else line


def seg_seconds(line: str) -> int:
    k = KRIC_LINES.get(line)
    return k.seg_s if k else MAX_SEGMENT_S


def path_limit_s(line: str, path_cds: list[str]) -> int:
    """후보 열차 판정의 하차역까지 한도(초): 연결마다 노선 한도(seg_seconds)를 더하되, 연결 데이터의 edge_s(갈래 구간의
    실측 최대 + 60초, 180초를 넘는 연결만)가 있으면 그 값. 기존 본선 연결은 edge_s가 없어 지금과 같다."""
    edges = (line_graph().get(line) or {}).get("edge_s") or {}
    seg = seg_seconds(line)
    total = sum(edges.get("|".join(sorted((a, b))), seg) for a, b in zip(path_cds, path_cds[1:]))
    return max(total, seg)


def realtime_name(line: str) -> str | None:
    k = KRIC_LINES.get(line)
    return k.realtime if k else base_line(line).lstrip("0")


def _pair_swap(n: int) -> int:
    return n + 1 if n % 2 else n - 1


def realtime_train_no(line: str, train_no: str) -> str:
    """서울시 실시간 열차 번호 → KRIC 시간표 번호(12/16 저녁·12/17 아침 대조). 규칙이 없는 노선·규칙 밖 번호는 그대로 둔다
    (그 뒤는 지금처럼 글자를 뗀 숫자로 맞춘다, domain/delay.py). 범위는 시간표 번호대 전체다.
    - 우이신설: 끝자리 짝·홀 맞바꿈(1321 ↔ 1322)
    - GTX-A: 1001~1299는 짝·홀 맞바꾼 뒤 X6 + 뒤 세 자리(1187 → X6188, 1056 → X6055; 시간표 X6001~X6282),
      0으로 시작하면 X를 붙임(0079 → X0079, 수서~동탄; 시간표 X0001~X0120)
    - 신림선: k = 번호 − 1000이 짝수면 S1(k÷2), 홀수면 S2((k+1)÷2) (1082 → S1041, 1081 → S2041, 1238 → S1119;
      시간표 S1001~S1192·S2001~S2192)"""
    no = (train_no or "").strip()
    if not no.isdigit():
        return no
    n = int(no)
    if line == "우이신설경전철":
        return str(_pair_swap(n))
    if line == "GTX-A":
        if no.startswith("0"):
            return f"X{no}"
        if 1001 <= n < 1300:
            return f"X6{_pair_swap(n) - 1000:03d}"
    if line == "신림선" and 1001 <= n < 1400:
        k = n - 1000
        return f"S1{k // 2:03d}" if k % 2 == 0 else f"S2{(k + 1) // 2:03d}"
    return no


def kric_fr_ok(fr: str) -> bool:
    """새 노선 역 코드로 받을 수 있는 형식: 글자 + 숫자(지선 '-' 없음)."""
    return _CODE.match(fr) is not None


def fr_sort_key(fr: str, base_digits: int | None) -> tuple[str, int, int]:
    m = _CODE.match(fr)
    if not m:
        return ("~", 0, 0)
    prefix, digits = m.groups()
    if base_digits and len(digits) > base_digits:
        return (prefix, int(digits[:base_digits]), int(digits[base_digits:]))
    return (prefix, int(digits), 0)
