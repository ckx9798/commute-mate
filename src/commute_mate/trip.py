"""일회용 경로 안내(12/21)의 경로 만들기. 출발역·도착역 이름으로 등록 흐름과 같은 모양의 경로 dict를 대화 없이 만든다.

- 직통(같은 노선에서 바로 가는 길)이 있으면 정거장 수가 가장 적은 것 하나.
- 없으면 한 번 갈아타는 후보(등록 흐름의 환승 후보 계산 onboarding.xfer_option을 함께 쓴다)를 정거장 수 합으로 4개까지.
  후보가 여럿이면 엔진이 버튼으로 묻는다. 환승역을 직접 말했으면(via) 그 후보 하나.
- 경로에는 출근 전용 값(depart_time·weekdays·baseline·distance_m)을 넣지 않는다. 걷기·뛰기는 0초.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from commute_mate import messages as M
from commute_mate.domain.linemap import LineMap, build_line_map
from commute_mate.domain.onboarding import UPDN_FOR_INOUT
from commute_mate.domain.stations import Station, bare_name
from commute_mate.onboarding import Directory, _too_far, _brief, _unsupported, xfer_option

TRIP_TRANSFER_S = 180  # 환승 시간 공개 데이터가 없을 때(등록 흐름의 기본값과 같다)
MAX_OPTIONS = 4


@dataclass(frozen=True)
class Plan:
    origin: str  # 찾은 출발역 이름
    dest: str
    options: list[dict] = field(default_factory=list)  # 하나면 바로 시작, 여럿이면 환승역을 묻는다
    error: str | None = None


class TripPlanner:
    def __init__(self, directory: Directory):
        self.dir = directory

    async def _find(self, name: str) -> tuple[list[Station], str | None]:
        found = await self.dir.find(name)
        if found:
            return found, None
        labels = await self.dir.unsupported_lines(name)
        if labels:
            return [], _unsupported(name, labels).text
        return [], f"'{name.strip()}' 역을 찾지 못했어요. 역 이름을 다시 보내 주세요."

    async def plan(self, origin: str, dest: str, via: str | None = None) -> Plan:
        """SeoulUnavailable은 잡지 않는다(엔진이 TRIP_LOOKUP_FAILED로 답한다)."""
        if bare_name(origin.strip()) == bare_name(dest.strip()):
            return Plan(origin.strip(), dest.strip(), error=M.TRIP_SAME)
        starts, err = await self._find(origin)
        if err:
            return Plan(origin.strip(), dest.strip(), error=err)
        ends, err = await self._find(dest)
        if err:
            return Plan(starts[0].name, dest.strip(), error=err)
        o_name, d_name = starts[0].name, ends[0].name
        maps: dict[str, LineMap] = {}

        async def lmap(line: str) -> LineMap:
            if line not in maps:
                maps[line] = build_line_map(line, await self.dir.stations(line))
            return maps[line]

        directs, xfers = [], []
        for s1 in starts:
            for s2 in ends:
                if s1.cd == s2.cd:
                    continue
                if s1.line == s2.line:
                    m = await lmap(s1.line)
                    nxt = m.direction_to(s1.cd, s2.cd)
                    p = m.path(s1.cd, nxt.cd, s2.cd) if nxt else None
                    if p is not None and not _too_far(p, m):
                        directs.append({"line1": s1.line, "stations1": _brief(p), "n1": len(p) - 1})
                    continue
                m1, m2 = await lmap(s1.line), await lmap(s2.line)
                by_name2 = {bare_name(s.name): s for s in m2.stations}
                for t1 in m1.stations:
                    t2 = by_name2.get(bare_name(t1.name))
                    if t2 is None or t1.cd == s1.cd or t2.cd == s2.cd:
                        continue
                    next1 = m1.direction_to(s1.cd, t1.cd)
                    p1 = m1.path(s1.cd, next1.cd, t1.cd) if next1 else None
                    if p1 is None or _too_far(p1, m1):
                        continue
                    opt = xfer_option(s1.line, m1, s1.cd, next1.cd, p1, s2.line, m2, t2, s2.cd)
                    if opt is not None:
                        xfers.append({"line1": s1.line, **opt})
        if via:
            hit = [x for x in xfers if bare_name(x["t_name"]) == bare_name(via.strip())]
            if hit:  # 환승역을 직접 말했으면 직통이 있어도 그 말을 따른다(계획의 판단)
                return Plan(o_name, d_name, [min(hit, key=lambda x: (x["n1"] + x["n2"], x["n2"]))])
        if directs:
            return Plan(o_name, d_name, [min(directs, key=lambda x: x["n1"])])
        if xfers:
            xfers.sort(key=lambda x: (x["n1"] + x["n2"], x["n2"]))
            return Plan(o_name, d_name, xfers[:MAX_OPTIONS])
        return Plan(o_name, d_name, error=M.trip_no_path(o_name, d_name))

    async def route(self, option: dict) -> dict | str:
        """후보 하나로 경로 dict. 방향 코드나 열차 유무를 확인하지 못하면 사용자에게 보낼 문구."""
        st1, st2 = option["stations1"], option.get("stations2")
        legs = [(option["line1"], st1)] + ([(option["line"], st2)] if st2 else [])
        tags = []
        for line, st in legs:
            tag = await self.dir.inout(line, st[0]["cd"], st[1]["cd"])
            if tag is None:
                return M.TRIP_RETRY
            tags.append(tag)
        for (line, st), tag in zip(legs, tags):
            ok = await self.dir.has_trains(line, [x["cd"] for x in st], inout=tag)
            if ok is None:
                return M.TRIP_RETRY
            if not ok:
                return M.TRIP_NO_TRAINS

        def leg(line: str, st: list[dict], tag: int) -> dict:
            return {
                "line": line, "board_cd": st[0]["cd"], "next_cd": st[1]["cd"], "alight_cd": st[-1]["cd"],
                "inout_tag": tag, "updn_line": UPDN_FOR_INOUT[tag], "stations": st,
            }

        route = {**leg(option["line1"], st1, tags[0]), "walk_s": 0, "run_s": 0}
        if st2:
            lr2 = leg(option["line"], st2, tags[1])
            xs = option.get("xfer_s")
            lr2.update(transfer_s=xs or TRIP_TRANSFER_S, xfer_src="data" if xs else "default")
            if option.get("fast"):
                lr2["fast_xfer"] = option["fast"]
            route["leg2"] = lr2
        return route
