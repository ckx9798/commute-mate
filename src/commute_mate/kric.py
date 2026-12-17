"""철도산업정보센터(KRIC) 역별 시간표 API와 역 코드 표.

1~9호선 밖 새 노선(domain/lines.py)의 시간표를 열차 번호와 함께 준다. 응답 header.resultCode: 00 정상, 03 데이터 없음,
그 밖(30 미등록 키, 41 승인 대기, 22·23 호출 한도 등)은 쓸 수 없는 응답이다. 메시지에 키를 넣지 않는다.
역 코드 표(data/kric_stations.csv)는 scripts/build_kric_map.py로 만든다: 서울시 STATION_CD → KRIC (운영기관, 노선, 역).
대신 받기 표(data/kric_fallback.csv, scripts/build_kric_fallback.py)는 서울시 시간표가 빈 응답일 때만 쓰는 1호선 코드다.
"""

from __future__ import annotations

import asyncio
import csv
import time
from functools import lru_cache
from pathlib import Path

import httpx

from commute_mate.seoul.errors import SeoulUnavailable

URL = "https://openapi.kric.go.kr/openapi/trainUseInfo/subwayTimetable"
CODES = Path(__file__).parent / "data" / "kric_stations.csv"
FALLBACK = Path(__file__).parent / "data" / "kric_fallback.csv"
RETRIES = 2
RETRY_WAIT_S = 0.5
COOLDOWN_S = 120  # 실패 뒤 이만큼은 KRIC를 부르지 않는다(엔진 루프가 KRIC 장애로 몇 분씩 막히지 않게, 12/16 최종 리뷰)
_DROPPED = (httpx.RemoteProtocolError, httpx.ConnectError, httpx.ReadError)


class KricUnavailable(SeoulUnavailable):
    """KRIC가 쓸 수 있는 응답을 주지 않음. SeoulUnavailable로 잡히게 해 시간표 장애 처리(오래된 캐시, 개발 알림)를 같이 탄다."""


class KricClient:
    def __init__(self, key: str, http: httpx.AsyncClient | None = None, timeout: float = 3.0):
        self.key = key
        self.http = http or httpx.AsyncClient(timeout=timeout)
        self._down_until = 0.0

    async def station_timetable(self, op: str, ln: str, stin: str, day_cd: str) -> list[dict]:
        if time.monotonic() < self._down_until:
            raise KricUnavailable("최근 실패로 잠시 쉬는 중")
        try:
            return await self._call(op, ln, stin, day_cd)
        except KricUnavailable:
            self._down_until = time.monotonic() + COOLDOWN_S
            raise

    def _mask(self, text: str) -> str:
        return text.replace(self.key, "***") if self.key else text

    async def _call(self, op: str, ln: str, stin: str, day_cd: str) -> list[dict]:
        params = {"serviceKey": self.key, "format": "json", "railOprIsttCd": op, "lnCd": ln, "stinCd": stin, "dayCd": day_cd}
        for attempt in range(RETRIES + 1):  # 연달아 부르면 KRIC가 연결을 끊는다(12/16): 끊긴 연결만 잠깐 쉬고 다시(타임아웃은 다시 안 함)
            try:
                r = await self.http.get(URL, params=params)
                break
            except _DROPPED as e:
                if attempt == RETRIES:
                    raise KricUnavailable(self._mask(f"{type(e).__name__}: {e}")) from None
                await asyncio.sleep(RETRY_WAIT_S * (attempt + 1))
            except httpx.HTTPError as e:
                raise KricUnavailable(self._mask(f"{type(e).__name__}: {e}")) from None
        if r.status_code != 200:
            raise KricUnavailable(f"HTTP {r.status_code}")
        try:
            d = r.json()
        except ValueError:
            raise KricUnavailable("JSON 아님") from None
        head = d.get("header") if isinstance(d, dict) else None
        code = str((head or {}).get("resultCode", ""))
        if code == "03":
            return []
        if code != "00":
            raise KricUnavailable(f"{code} {self._mask(str((head or {}).get('resultMsg', '')))}".strip())
        body = d.get("body")
        return body if isinstance(body, list) else []


@lru_cache(maxsize=2)
def _codes(path: Path = CODES) -> dict[str, tuple[str, str, str]]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8", newline="") as f:
        return {r["station_cd"]: (r["op"], r["ln"], r["stin"]) for r in csv.DictReader(f)}


def kric_code(station_cd: str) -> tuple[str, str, str] | None:
    return _codes().get(station_cd)


def kric_fallback_code(station_cd: str) -> tuple[str, str, str] | None:
    """서울시 시간표가 빈 응답일 때 대신 받을 KRIC 코드(1호선, 12/16 서울시 1호선 시간표 장애)."""
    return _codes(FALLBACK).get(station_cd)
