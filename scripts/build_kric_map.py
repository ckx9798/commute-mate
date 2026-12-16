"""새 노선 역 코드 표(src/commute_mate/data/kric_stations.csv)를 만든다. 개발용, 이 맥에서만 실행.

필요한 키(.env): SEOUL_GENERAL_KEY(역 목록), TAGO_SERVICE_KEY(역 검색), KRIC_SERVICE_KEY(시간표 확인).
1. domain/lines.py의 노선마다 서울시 역 목록을 받는다(역 정체 = 서울시 STATION_CD).
2. 역마다 TAGO 역 검색 → ID 'MTR' + 운영기관(2자) + 노선 + 역. 노선 표의 운영기관·노선과 같은 것을 먼저 고르고,
   없으면 노선 이름 힌트가 맞는 결과에서 노선 코드 길이를 1~3자로 잘라 KRIC 시간표가 나오는 것을 고른다
   (서해선 북쪽처럼 운영기관이 다른 구간).
3. KRIC 평일 시간표가 0건이 아닌지 확인해 표에 넣는다. 못 찾은 역은 출력한다.
4. 노선별 '정거장 사이 최대 초'를 출력한다(lines.py seg_s = 최대 + 60초, 30초 단위 올림).

실행: .venv/bin/python scripts/build_kric_map.py [--cache 디렉터리] [노선 …]
KRIC는 짧은 시간에 연달아 부르면 연결을 끊는다: 호출 사이 0.3초, 연결 오류는 세 번까지 다시.
"""

from __future__ import annotations

import argparse
import asyncio
import csv
import json
import math
import re
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from commute_mate.domain.lines import KRIC_LINES  # noqa: E402
from commute_mate.domain.stations import parse_line_stations  # noqa: E402
from commute_mate.domain.timetable import parse_kric_timetable  # noqa: E402
from commute_mate.hermes import read_env_file  # noqa: E402
from commute_mate.seoul.client import SeoulClient  # noqa: E402

OUT = ROOT / "src" / "commute_mate" / "data" / "kric_stations.csv"
TAGO = "https://apis.data.go.kr/1613000/SubwayInfo/GetKwrdFndSubwaySttnList"
KRIC = "https://openapi.kric.go.kr/openapi/trainUseInfo/subwayTimetable"
HINT = {
    "수인분당선": "수인분당", "신분당선": "신분당", "공항철도": "공항", "우이신설경전철": "우이신설", "서해선": "서해", "경강선": "경강",
    "신림선": "신림", "GTX-A": "GTX", "김포도시철도": "김포", "인천선": "인천1", "인천2호선": "인천2", "의정부경전철": "의정부", "용인경전철": "에버라인",
}


def norm(name: str) -> str:
    """괄호 부기와 끝의 '역'을 떼고, 가운뎃점을 마침표로(서울시 '4·19민주묘지' = TAGO '4.19민주묘지')."""
    n = re.sub(r"\(.*?\)", "", name or "").replace("·", ".").strip()
    return n[:-1] if n.endswith("역") and len(n) > 1 else n


class Kric:
    def __init__(self, key: str, http: httpx.AsyncClient, cache: Path | None):
        self.key, self.http, self.cache = key, http, cache

    async def rows(self, op: str, ln: str, stin: str) -> list[dict]:
        f = self.cache / f"{op}_{ln}_{stin}_8.json" if self.cache else None
        if f and f.exists():
            return json.loads(f.read_text())
        for attempt in range(3):
            try:
                await asyncio.sleep(0.3)
                r = await self.http.get(KRIC, params={"serviceKey": self.key, "format": "json", "railOprIsttCd": op, "lnCd": ln, "stinCd": stin, "dayCd": "8"})
                d = r.json()
                break
            except (httpx.HTTPError, ValueError):
                await asyncio.sleep(2 * (attempt + 1))
        else:
            raise SystemExit(f"KRIC가 계속 응답하지 않아요: {op}/{ln}/{stin}")
        code = str((d.get("header") or {}).get("resultCode"))
        if code not in ("00", "03"):
            raise SystemExit(f"KRIC 오류 {code}: {(d.get('header') or {}).get('resultMsg')}")
        body = d.get("body") if isinstance(d.get("body"), list) else []
        if f:
            f.write_text(json.dumps(body, ensure_ascii=False))
        return body


async def tago(http: httpx.AsyncClient, key: str, name: str) -> list[dict]:
    r = (await http.get(TAGO, params={"serviceKey": key, "_type": "json", "subwayStationName": name, "numOfRows": 50, "pageNo": 1})).json()
    items = (r.get("response", {}).get("body", {}) or {}).get("items") or {}
    items = items.get("item", []) if isinstance(items, dict) else []
    return items if isinstance(items, list) else [items]


async def code_for(line: str, name: str, items: list[dict], kric: Kric) -> tuple[str, str, str, list[dict]] | None:
    k = KRIC_LINES[line]
    same = [it for it in items if norm(it.get("subwayStationName", "")) == norm(name)]
    first = [it for it in same if it["subwayStationId"].startswith(f"MTR{k.op}{k.ln}")]
    for it in first:
        stin = it["subwayStationId"][3 + len(k.op) + len(k.ln):]
        rows = await kric.rows(k.op, k.ln, stin)
        if rows:
            return k.op, k.ln, stin, rows
    for it in same:
        if HINT[line] not in str(it.get("subwayRouteName", "")):
            continue
        sid = it["subwayStationId"][3:]
        op, rest = sid[:2], sid[2:]
        for cut in range(1, min(4, len(rest))):
            rows = await kric.rows(op, rest[:cut], rest[cut:])
            if rows:
                return op, rest[:cut], rest[cut:], rows
    return None


def max_segment(ordered: list[list]) -> int:
    best = 0
    for a, b in zip(ordered, ordered[1:]):
        if not a or not b:
            continue
        sa, sb = {s.train_no: s for s in a}, {s.train_no: s for s in b}
        for no in sa.keys() & sb.keys():
            x, y = sa[no], sb[no]
            for dep, arr in ((x.dep, y.arr or y.dep), (y.dep, x.arr or x.dep)):
                if dep and arr and 0 < arr - dep < 1800:
                    best = max(best, arr - dep)
    return best


async def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cache", type=Path)
    ap.add_argument("lines", nargs="*")
    a = ap.parse_args()
    env = read_env_file(ROOT / ".env")
    if a.cache:
        a.cache.mkdir(parents=True, exist_ok=True)
    seoul = SeoulClient(env["SEOUL_GENERAL_KEY"], None, timeout=10.0)
    old = {}
    if OUT.exists():
        with OUT.open(encoding="utf-8", newline="") as f:
            old = {r["station_cd"]: r for r in csv.DictReader(f)}
    out = dict(old)
    async with httpx.AsyncClient(timeout=20) as http:
        kric = Kric(env["KRIC_SERVICE_KEY"], http, a.cache)
        for line in a.lines or list(KRIC_LINES):
            stations = parse_line_stations(await seoul.line_stations(line))
            per_station, missing = [], []
            for s in stations:
                items = await tago(http, env["TAGO_SERVICE_KEY"], norm(s.name))
                got = await code_for(line, s.name, items, kric)
                if got is None:
                    missing.append(s.name)
                    per_station.append([])
                    out.pop(s.cd, None)
                    continue
                op, ln, stin, rows = got
                out[s.cd] = {"station_cd": s.cd, "line": line, "name": s.name, "op": op, "ln": ln, "stin": stin}
                per_station.append(parse_kric_timetable(rows))
            seg = max_segment(per_station)
            suggest = math.ceil((seg + 60) / 30) * 30
            print(f"[{line}] {len(stations)}역, 표 {len(stations) - len(missing)}역, 못 찾음 {missing}, 정거장 최대 {seg}초 → seg_s 제안 {suggest} (지금 {KRIC_LINES[line].seg_s})")
    await seoul.http.aclose()
    with OUT.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["station_cd", "line", "name", "op", "ln", "stin"])
        w.writeheader()
        for r in sorted(out.values(), key=lambda r: (r["line"], r["station_cd"])):
            w.writerow(r)
    print(f"{OUT.relative_to(ROOT)}: {len(out)}행")


if __name__ == "__main__":
    asyncio.run(main())
