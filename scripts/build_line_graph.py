"""갈라지는 노선의 연결 데이터(src/commute_mate/data/line_graph.json)를 만든다. 개발용, 이 맥에서만 실행.

필요한 키(.env): SEOUL_GENERAL_KEY(역 목록), KRIC_SERVICE_KEY(역 순서 API subwayRouteInfo, 시간표 확인).
1. 노선마다 서울시 역 목록을 받는다(역 정체 = 서울시 STATION_CD).
2. 서울시 FR_CODE로 줄기와 갈래를 가른다. 숫자만이면 줄기, 아래 SPEC의 정규식에 맞으면 그 갈림역에 붙는 갈래.
   갈래 순서는 FR_CODE 숫자 오름차순(갈림역에서 멀어지는 쪽). 경의중앙 줄기는 FR_CODE가 순서와 안 맞아(효창공원앞 K826)
   KRIC 순서 번호(stinConsOrdr)로 정렬한다.
3. KRIC 역 순서로 검증한다: 연결의 순서 번호 차이가 1이 아니면 출력, 연결 데이터에 빠진 서울시 역은 오류,
   KRIC에만 있는 역은 출력.
4. 서울시 시간표 노선의 갈래 구간(줄기 밖 구간)은 KRIC 시간표로 연결마다 같은 열차의 최대 초를 재서, 최대 + 60초(30초 올림)가
   180초를 넘는 연결만 edge_s에 둔다(광명 셔틀 금천구청→광명 5분 등. 기존 본선 연결은 넣지 않아 지금 한도 그대로).
5. KRIC 시간표를 쓰는 노선(경의선·경춘선)은 KRIC 역 순서 API가 주는 (운영기관, 노선, 역 코드)를 kric_stations.csv에 합치고,
   평일 시간표가 0건인 역과 seg_s 제안(연결마다 같은 열차의 최대 초 + 60, 30초 올림)을 출력한다.

실행: .venv/bin/python scripts/build_line_graph.py
설계: docs/superpowers/specs/2026-12-16-branch-lines-phase2-design.md
"""

from __future__ import annotations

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

from commute_mate.domain.timetable import parse_kric_timetable  # noqa: E402
from commute_mate.hermes import read_env_file  # noqa: E402
from commute_mate.seoul.client import SeoulClient  # noqa: E402

OUT = ROOT / "src" / "commute_mate" / "data" / "line_graph.json"
KRIC_CSV = ROOT / "src" / "commute_mate" / "data" / "kric_stations.csv"
ROUTE = "https://openapi.kric.go.kr/openapi/trainUseInfo/subwayRouteInfo"
TIMETABLE = "https://openapi.kric.go.kr/openapi/trainUseInfo/subwayTimetable"

# 노선: base(서울시 LINE_NUM, 별도 노선만), kric(역 순서 API lnCd), trunk("fr" | "kric" | None),
# branches[(갈림역, FR_CODE 정규식, 줄기 앞에 붙이는지)], kric_timetable(KRIC 시간표 노선이면 True),
# services[(끝 역, 끝 역)]: 실제로 열차가 이어 다니는 끝 역 쌍. 이 쌍만 일자 경로가 된다(인천↔신창·청량리↔광운대처럼
# 갈래를 바꿔 가는 열차는 없다, 12/16 최종 리뷰). 광명 셔틀(영등포↔광명)·서동탄행(광운대↔서동탄)은 연천 쪽 쌍에 들어간다
SPEC: dict[str, dict] = {
    "01호선": {"kric": "1", "trunk": "fr", "branches": [("소요산", r"^100-\d+$", True), ("구로", r"^P\d+$", False),
                                                       ("금천구청", r"^P144-1$", False), ("병점", r"^P157-1$", False)],
               "services": [("연천", "인천"), ("연천", "신창"), ("연천", "광명"), ("연천", "서동탄")]},
    "05호선": {"kric": "5", "trunk": "fr", "branches": [("강동", r"^P\d+$", False)], "services": [("방화", "하남검단산"), ("방화", "마천")]},
    "02호선 성수지선": {"base": "02호선", "kric": "2", "trunk": None, "branches": [("성수", r"^211-\d+$", False)]},
    "02호선 신정지선": {"base": "02호선", "kric": "2", "trunk": None, "branches": [("신도림", r"^234-\d+$", False)]},
    "경의선": {"kric": "K4", "trunk": "kric", "branches": [("가좌", r"^P\d+$", False)], "kric_timetable": True,
               "services": [("임진강", "지평"), ("임진강", "서울역")]},
    "경춘선": {"kric": "K2", "trunk": "fr", "branches": [("상봉", r"^P116$", False)], "kric_timetable": True,
               "services": [("청량리", "춘천"), ("광운대", "춘천")]},
}


def norm(name: str) -> str:
    """괄호 부기와 끝의 '역'을 뗀 이름."""
    n = re.sub(r"\(.*?\)", "", name or "").replace("·", ".").strip()
    return n[:-1] if n.endswith("역") and len(n) > 1 else n


def fr_key(fr: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", fr))


async def kric_get(http: httpx.AsyncClient, url: str, params: dict) -> dict:
    for attempt in range(3):
        try:
            await asyncio.sleep(0.3)  # 연달아 부르면 KRIC가 연결을 끊는다
            return (await http.get(url, params=params)).json()
        except (httpx.HTTPError, ValueError):
            await asyncio.sleep(2 * (attempt + 1))
    raise SystemExit(f"KRIC가 계속 응답하지 않아요: {url} {params.get('lnCd')} {params.get('stinCd', '')}")


def build_segments(spec: dict, rows: list[dict], order: dict[str, int]) -> list[list[dict]]:
    by_name = {norm(r["STATION_NM"]): r for r in rows}
    branch_of: dict[str, int] = {}
    for i, (_, pat, _) in enumerate(spec["branches"]):
        for r in rows:
            if re.match(pat, str(r["FR_CODE"]).strip()):
                branch_of[str(r["STATION_CD"])] = i
    head, tail = [], []
    for i, (junction, _, prepend) in enumerate(spec["branches"]):
        if norm(junction) not in by_name:
            raise SystemExit(f"갈림역 '{junction}'을 서울시 역 목록에서 못 찾음")
        members = sorted((r for r in rows if branch_of.get(str(r["STATION_CD"])) == i), key=lambda r: fr_key(str(r["FR_CODE"])))
        seg = [by_name[norm(junction)]] + members
        (head if prepend else tail).append(list(reversed(seg)) if prepend else seg)
    trunk = []
    if spec["trunk"]:
        rest = [r for r in rows if str(r["STATION_CD"]) not in branch_of]
        if spec["trunk"] == "fr":
            trunk = sorted(rest, key=lambda r: fr_key(str(r["FR_CODE"])))
        else:
            missing = [r["STATION_NM"] for r in rest if norm(r["STATION_NM"]) not in order]
            if missing:
                raise SystemExit(f"KRIC 순서에 없는 줄기 역: {missing}")
            trunk = sorted(rest, key=lambda r: order[norm(r["STATION_NM"])])
    segs = head + ([trunk] if trunk else []) + tail
    return [[{"cd": str(r["STATION_CD"]), "name": str(r["STATION_NM"]).strip()} for r in s] for s in segs]


def edge_max(a: str, b: str, tt: dict[str, list]) -> int:
    """두 이웃 역 사이 같은 열차의 최대 초(양방향). 앞 역 출발 → 다음 역 출발(종착이면 도착)로 재서 다음 역에 서 있는
    시간까지 넣는다(갈림역 병점에서 3~4분 서는 서동탄행, 12/16)."""
    best = 0
    sa, sb = {s.train_no: s for s in tt.get(a, [])}, {s.train_no: s for s in tt.get(b, [])}
    def leave(t):  # 다음 역을 떠나는 시각. 10분 넘게 서면(종착 뒤 같은 번호로 되돌아 나감) 도착 시각
        return t.dep if t.dep and (t.arr is None or t.dep - t.arr <= 600) else t.arr or t.dep

    for no in sa.keys() & sb.keys():
        x, y = sa[no], sb[no]
        for dep, arr in ((x.dep, leave(y)), (y.dep, leave(x))):
            if dep and arr and 0 < arr - dep < 1800:
                best = max(best, arr - dep)
    return best


def max_segment(segs: list[list[dict]], tt: dict[str, list]) -> int:
    return max((edge_max(a["cd"], b["cd"], tt) for seg in segs for a, b in zip(seg, seg[1:])), default=0)


def round_up(sec: int) -> int:
    return math.ceil((sec + 60) / 30) * 30


async def main() -> None:
    env = read_env_file(ROOT / ".env")
    key = env["KRIC_SERVICE_KEY"]
    seoul = SeoulClient(env["SEOUL_GENERAL_KEY"], None, timeout=10.0)
    graph: dict[str, dict] = {}
    kric_rows: dict[str, dict] = {}
    errors = 0
    async with httpx.AsyncClient(timeout=20) as http:
        for line, spec in SPEC.items():
            base = spec.get("base") or line
            rows = await seoul.line_stations(base)
            route = (await kric_get(http, ROUTE, {"serviceKey": key, "format": "json", "mreaWideCd": "01", "lnCd": spec["kric"]})).get("body") or []
            order = {norm(b["stinNm"]): int(b["stinConsOrdr"]) for b in route}
            code = {norm(b["stinNm"]): (b["railOprIsttCd"], b["lnCd"], b["stinCd"]) for b in route}
            if spec.get("base"):  # 별도 노선: 갈래 역과 갈림역만
                pats = [p for _, p, _ in spec["branches"]]
                juncs = {norm(j) for j, _, _ in spec["branches"]}
                rows = [r for r in rows if any(re.match(p, str(r["FR_CODE"]).strip()) for p in pats) or norm(r["STATION_NM"]) in juncs]
            segs = build_segments(spec, rows, order)
            placed = {s["cd"] for seg in segs for s in seg}
            lost = [r["STATION_NM"] for r in rows if str(r["STATION_CD"]) not in placed]
            if lost:
                errors += 1
                print(f"  오류: 연결 데이터에 빠진 역 {lost}")
            far = []
            for seg in segs:
                for a, b in zip(seg, seg[1:]):
                    oa, ob = order.get(norm(a["name"])), order.get(norm(b["name"]))
                    if oa is None or ob is None or abs(oa - ob) != 1:
                        far.append(f"{a['name']}({oa})-{b['name']}({ob})")
            seoul_names = {norm(r["STATION_NM"]) for r in rows}
            only_kric = [b["stinNm"] for b in route if norm(b["stinNm"]) not in seoul_names] if not spec.get("base") else []
            print(f"[{line}] 구간 {len(segs)}개, 역 {len(placed)}개(서울시 {len(rows)}), 갈림 " +
                  ", ".join(f"{seg[0]['name']}→{seg[1]['name']}…{seg[-1]['name']}" for seg in segs))
            if far:
                print(f"  KRIC 순서 번호 차이가 1이 아닌 연결: {far}")
            if only_kric:
                print(f"  KRIC에만 있는 역: {only_kric}")
            graph[line] = {"base": spec.get("base"), "segments": segs}
            if spec.get("services"):
                cd_of = {norm(x["name"]): x["cd"] for seg in segs for x in seg}
                ends = {x["cd"] for seg in segs for x in (seg[0], seg[-1])}
                bad = [p for p in spec["services"] if any(norm(n) not in cd_of or cd_of[norm(n)] not in ends for n in p)]
                if bad:
                    errors += 1
                    print(f"  오류: 끝 역이 아닌 운행 쌍 {bad}")
                graph[line]["services"] = [[cd_of.get(norm(a)), cd_of.get(norm(b))] for a, b in spec["services"]]
            if not spec.get("kric_timetable"):  # 서울시 시간표 노선: 갈래 구간 연결의 실측 한도
                trunk_cds = {s["cd"] for s in (segs[len([b for b in spec["branches"] if b[2]])] if spec["trunk"] else [])}
                tt, edge_s = {}, {}
                for seg in segs:
                    if spec["trunk"] and {s["cd"] for s in seg} <= trunk_cds:
                        continue
                    for s in seg:
                        c = code.get(norm(s["name"]))
                        if s["cd"] not in tt and c is not None:
                            d = await kric_get(http, TIMETABLE, {"serviceKey": key, "format": "json", "railOprIsttCd": c[0], "lnCd": c[1], "stinCd": c[2], "dayCd": "8"})
                            tt[s["cd"]] = parse_kric_timetable(d.get("body") if isinstance(d.get("body"), list) else [])
                    for a, b in zip(seg, seg[1:]):
                        m = edge_max(a["cd"], b["cd"], tt)
                        if m and round_up(m) > 180:
                            edge_s["|".join(sorted((a["cd"], b["cd"])))] = round_up(m)
                graph[line]["edge_s"] = edge_s
                print(f"  갈래 연결 한도(180초 초과): " + (", ".join(f"{k} {v}" for k, v in edge_s.items()) or "없음"))
            if spec.get("kric_timetable"):
                tt, zero = {}, []
                for seg in segs:
                    for s in seg:
                        if s["cd"] in tt:
                            continue
                        c = code.get(norm(s["name"]))
                        if c is None:
                            errors += 1
                            print(f"  오류: KRIC 코드 없음 {s['name']}")
                            continue
                        d = await kric_get(http, TIMETABLE, {"serviceKey": key, "format": "json", "railOprIsttCd": c[0], "lnCd": c[1], "stinCd": c[2], "dayCd": "8"})
                        body = d.get("body") if isinstance(d.get("body"), list) else []
                        tt[s["cd"]] = parse_kric_timetable(body)
                        if not body:
                            zero.append(s["name"])
                        kric_rows[s["cd"]] = {"station_cd": s["cd"], "line": line, "name": s["name"], "op": c[0], "ln": c[1], "stin": c[2]}
                seg_max = max_segment(segs, tt)
                print(f"  평일 시간표 0건: {zero or '없음'}, 정거장 최대 {seg_max}초 → seg_s 제안 {round_up(seg_max)}")
    await seoul.http.aclose()
    if errors:
        raise SystemExit(f"오류 {errors}건: 파일을 쓰지 않았어요")
    lines = ["{"]
    for i, (line, g) in enumerate(graph.items()):
        segs = ",\n    ".join(json.dumps([[s["cd"], s["name"]] for s in seg], ensure_ascii=False) for seg in g["segments"])
        edge = f', "edge_s": {json.dumps(g["edge_s"], ensure_ascii=False, sort_keys=True)}' if "edge_s" in g else ""
        edge += f', "services": {json.dumps(g["services"])}' if "services" in g else ""
        lines.append(f'  {json.dumps(line, ensure_ascii=False)}: {{"base": {json.dumps(g["base"], ensure_ascii=False)}, "segments": [\n    {segs}\n  ]{edge}}}' + ("," if i < len(graph) - 1 else ""))
    lines.append("}")
    OUT.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"{OUT.relative_to(ROOT)}: {len(graph)}개 노선")
    if kric_rows:
        with KRIC_CSV.open(encoding="utf-8", newline="") as f:
            old = {r["station_cd"]: r for r in csv.DictReader(f)}
        old.update(kric_rows)
        with KRIC_CSV.open("w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["station_cd", "line", "name", "op", "ln", "stin"])
            w.writeheader()
            for r in sorted(old.values(), key=lambda r: (r["line"], r["station_cd"])):
                w.writerow(r)
        print(f"{KRIC_CSV.relative_to(ROOT)}: {len(old)}행 (경의선·경춘선 {len(kric_rows)}행)")


if __name__ == "__main__":
    asyncio.run(main())
