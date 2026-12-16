"""KRIC 시간표로 지원하는 노선(1~9호선 밖, 1단계 13개).

키는 서울시 역 목록 API의 LINE_NUM. 1~9호선은 여기 없고 서울시 시간표를 그대로 쓴다.
- op·ln: KRIC 운영기관·노선 코드(역 코드는 data/kric_stations.csv)
- realtime: 서울시 실시간 위치 API의 노선 이름. None이면 위치를 조회하지 않고 시간표로만 안내한다
  (실시간이 없거나, 번호가 시간표 열차와 안 이어지는 노선). 12/16 대조(실시간 관측이 그럴듯한 지연 -2~+10분으로 붙는 비율):
  서해선 5/5, 수인분당 19/23, 경강 3/4(벗어난 건 모두 모델이 버리는 이른 도착) → 켬.
  공항철도 0/17·우이신설 2/10(번호는 같은데 시각이 ±15~30분 어긋남: 다른 열차), 신분당·신림 0, GTX-A 3/5 → 끔
- up_end: 실시간 updnLine "0"(상행) 열차가 가는 끝. 역 코드 순서의 작은 쪽이 low. 12/16 실시간 대조로 우이신설만 high
- seg_s: 후보 열차 판정의 역당 한도(초). 12/16 KRIC 실측 최대 + 60초를 30초 단위로 올림(180초 아래로는 두지 않음).
  scripts/build_kric_map.py가 다시 재서 출력한다. 1~9호선은 180초
- base_digits: 역 코드 숫자의 기본 자리수. 더 긴 코드는 그 앞 역 뒤에 끼운다(공항철도 A042 = A04 다음)
설계: docs/superpowers/specs/2026-12-16-new-lines-phase1-design.md
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from commute_mate.domain.timetable import MAX_SEGMENT_S

_CODE = re.compile(r"^([A-Za-z]*)(\d+)$")


@dataclass(frozen=True)
class KricLine:
    label: str
    op: str
    ln: str
    realtime: str | None
    up_end: Literal["low", "high"]
    seg_s: int
    base_digits: int | None = None


KRIC_LINES: dict[str, KricLine] = {
    "수인분당선": KricLine("수인분당선", "KR", "K1", "수인분당선", "low", 360),
    "신분당선": KricLine("신분당선", "DX", "D1", None, "low", 480),
    "공항철도": KricLine("공항철도", "AR", "A1", None, "low", 570, base_digits=2),
    "우이신설경전철": KricLine("우이신설선", "UI", "UI", None, "high", 390),
    "서해선": KricLine("서해선", "SW", "WS", "서해선", "low", 450),
    "경강선": KricLine("경강선", "KR", "K5", "경강선", "low", 420),
    "신림선": KricLine("신림선", "SL", "L1", None, "low", 210),
    "GTX-A": KricLine("GTX-A", "GX", "A", None, "low", 480),
    "김포도시철도": KricLine("김포골드라인", "GM", "G1", None, "low", 450),
    "인천선": KricLine("인천1호선", "IC", "I1", None, "low", 300),
    "인천2호선": KricLine("인천2호선", "IC", "I2", None, "low", 270),
    "의정부경전철": KricLine("의정부경전철", "UL", "U1", None, "low", 180),
    "용인경전철": KricLine("용인에버라인", "EV", "E1", None, "low", 210),
}


_OTHER_LABELS = {"경의선": "경의중앙선"}  # 지원하지 않는 노선도 익숙한 이름으로 안내


def line_label(line: str) -> str:
    k = KRIC_LINES.get(line)
    if k:
        return k.label
    if line in _OTHER_LABELS:
        return _OTHER_LABELS[line]
    return line.lstrip("0") if line[:1] == "0" else line


def seg_seconds(line: str) -> int:
    k = KRIC_LINES.get(line)
    return k.seg_s if k else MAX_SEGMENT_S


def realtime_name(line: str) -> str | None:
    k = KRIC_LINES.get(line)
    return k.realtime if k else line.lstrip("0")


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
