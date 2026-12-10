"""서울 열린데이터 API 클라이언트.

- 실시간(swopenapi, 실시간 지하철 인증키): realtimePosition
- 일반(openapi:8088, 일반 인증키): 역 시간표, 역 이름 검색, 호선별 역 목록, 역 좌표
응답 형태가 두 가지라 경계에서 정리한다: 성공은 감싼 형태, 오류는 평면 {"status","code","message"} 또는 {"RESULT":{"CODE"}}.
두 API 모두 http(평문)이고 키가 URL 경로에 들어가므로, 예외 메시지에서 키를 지운다.
"""

from __future__ import annotations

import re
from urllib.parse import quote

import httpx

from commute_mate.seoul.errors import SeoulUnavailable

REALTIME_BASE = "http://swopenapi.seoul.go.kr/api/subway"
GENERAL_BASE = "http://openapi.seoul.go.kr:8088"
PAGE = 300
OK, NO_DATA = "INFO-000", "INFO-200"


def mask(text: str, keys: list[str]) -> str:
    for k in keys:
        if k:
            text = text.replace(k, "***")
    return text


def _code(body: dict) -> str | None:
    if "code" in body:
        return str(body["code"])
    for v in body.values():
        if isinstance(v, dict):
            if "code" in v:
                return str(v["code"])
            if "RESULT" in v and isinstance(v["RESULT"], dict):
                return str(v["RESULT"].get("CODE"))
            if "CODE" in v:
                return str(v["CODE"])
    if isinstance(body.get("RESULT"), dict):
        return str(body["RESULT"].get("CODE"))
    return None


class SeoulClient:
    def __init__(self, general_key: str, realtime_key: str | None, http: httpx.AsyncClient | None = None, timeout: float = 3.0):
        self.gk = general_key
        self.rk = realtime_key or ""
        self.http = http or httpx.AsyncClient(timeout=timeout)
        self._keys = [general_key, realtime_key or ""]

    async def _get(self, url: str) -> dict:
        try:
            resp = await self.http.get(url)
        except httpx.HTTPError as e:
            raise SeoulUnavailable(mask(f"{type(e).__name__}: {e}", self._keys)) from None
        if resp.status_code != 200:
            raise SeoulUnavailable(f"HTTP {resp.status_code}")
        try:
            body = resp.json()
        except ValueError:
            m = re.search(r"<CODE>([^<]+)</CODE>", resp.text or "")
            raise SeoulUnavailable(m.group(1) if m else "JSON 아님") from None
        if not isinstance(body, dict):
            raise SeoulUnavailable("형식 오류")
        return body

    # ---- 실시간 ----
    async def fetch(self, line_name: str) -> list[dict]:
        """노선 실시간 열차 위치 전체."""
        if not self.rk:
            raise SeoulUnavailable("실시간 키 없음")
        rows: list[dict] = []
        start = 0
        for _ in range(3):
            url = f"{REALTIME_BASE}/{self.rk}/json/realtimePosition/{start}/{start + PAGE - 1}/{quote(line_name)}"
            body = await self._get(url)
            if "realtimePositionList" not in body:
                code = _code(body)
                if code == NO_DATA:
                    return rows
                raise SeoulUnavailable(code or "알 수 없는 응답")
            page = body["realtimePositionList"] or []
            rows.extend(page)
            total = int((body.get("errorMessage") or {}).get("total") or len(rows))
            if len(rows) >= total or len(page) < PAGE:  # 요청보다 적게 오면 마지막 페이지(샘플 키는 5행만 줌)
                return rows
            start += PAGE
        return rows

    # ---- 일반 ----
    async def _general(self, service: str, path: str) -> list[dict]:
        url = f"{GENERAL_BASE}/{self.gk}/json/{service}/{path}"
        body = await self._get(url)
        block = body.get(service)
        if not isinstance(block, dict):
            code = _code(body)
            if code == NO_DATA:
                return []
            raise SeoulUnavailable(code or "알 수 없는 응답")
        code = str((block.get("RESULT") or {}).get("CODE", OK))
        if code == NO_DATA:
            return []
        if code != OK:
            raise SeoulUnavailable(code)
        return list(block.get("row") or [])

    async def station_timetable(self, station_cd: str, week: int, inout: int) -> list[dict]:
        return await self._general("SearchSTNTimeTableByIDService", f"1/1000/{station_cd}/{week}/{inout}/")

    async def find_station(self, name: str) -> list[dict]:
        return await self._general("SearchInfoBySubwayNameService", f"1/20/{quote(name)}/")

    async def line_stations(self, line: str) -> list[dict]:
        return await self._general("SearchSTNBySubwayLineInfo", f"1/200/%20/%20/{quote(line)}/")

    async def station_coords(self) -> list[dict]:
        """모든 역의 좌표(BLDN_ID = 역 코드, LAT, LOT). 2026-12 기준 784개라 한 쪽에 다 온다."""
        return await self._general("subwayStationMaster", "1/1000/")
