"""서울시 시간표가 빈 응답일 때 대신 받을 KRIC 코드 표(data/kric_fallback.csv)를 만든다. 개발용(이 맥에서만).

12/16 16:50부터 서울시 시간표 API가 1호선만 전 역 0건을 준다(2~9호선 정상). KRIC 1호선 시간표는 열차 번호가 서울시와
같은 형식(K959)이고, 번호 홀짝이 방향이다(짝수 상행, 홀수 하행; 12/17 아침 실시간 60건 대조).
서울시 1호선 역 목록(연결 데이터의 역)과 KRIC 역 순서 API(subwayRouteInfo, lnCd=1)를 역 이름으로 맞춘다.
kric_stations.csv와 따로 두는 까닭: 거기 있는 역은 늘 KRIC로 받는다(1~9호선 본선은 서울시가 기본).

    PYTHONPATH=src .venv/bin/python scripts/build_kric_fallback.py
"""

from __future__ import annotations

import asyncio
import csv
import re
from pathlib import Path

import httpx

from commute_mate.domain.stations import parse_line_stations
from commute_mate.hermes import read_env_file
from commute_mate.seoul.client import SeoulClient

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "src" / "commute_mate" / "data" / "kric_fallback.csv"
ROUTE = "https://openapi.kric.go.kr/openapi/trainUseInfo/subwayRouteInfo"
LINES = {"01호선": "1"}  # 서울시 LINE_NUM → KRIC lnCd


def norm(name: str) -> str:
    return re.sub(r"\(.*?\)", "", name or "").strip().removesuffix("역")


async def main() -> None:
    env = read_env_file(ROOT / ".env")
    seoul = SeoulClient(env["SEOUL_GENERAL_KEY"], None, timeout=15.0)
    rows, errors = [], 0
    async with httpx.AsyncClient(timeout=20) as http:
        for line, ln in LINES.items():
            r = await http.get(ROUTE, params={"serviceKey": env["KRIC_SERVICE_KEY"], "format": "json", "mreaWideCd": "01", "lnCd": ln})
            body = r.json().get("body") or []
            code = {norm(b["stinNm"]): (b["railOprIsttCd"], b["lnCd"], b["stinCd"]) for b in body}
            stations = [s for s in parse_line_stations(await seoul.line_stations(line)) if s.line == line]
            for s in stations:
                c = code.get(norm(s.name))
                if c is None:
                    errors += 1
                    print(f"  오류: KRIC 코드 없음 {line} {s.name}")
                    continue
                rows.append({"station_cd": s.cd, "line": line, "name": s.name, "op": c[0], "ln": c[1], "stin": c[2]})
            print(f"{line}: 서울시 {len(stations)}역, KRIC {len(code)}역, 맞춤 {sum(1 for x in rows if x['line'] == line)}")
    await seoul.http.aclose()
    if errors:
        raise SystemExit(f"오류 {errors}건: 파일을 쓰지 않았어요")
    with OUT.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["station_cd", "line", "name", "op", "ln", "stin"])
        w.writeheader()
        for r in sorted(rows, key=lambda r: (r["line"], r["station_cd"])):
            w.writerow(r)
    print(f"{OUT.relative_to(ROOT)}: {len(rows)}행")


if __name__ == "__main__":
    asyncio.run(main())
