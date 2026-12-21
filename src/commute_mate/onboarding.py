"""온보딩 대화 흐름. 상태는 dict(draft)로 들고 다니며 store에 그대로 저장한다.

board → (line) → direction → alight → [transfer → (transfer_time)] → distance(→ distance_loc) → confirm_times/(times_custom)
      → depart_time → weekdays → baseline → summary

하차역이 고른 호선에 없으면 역 이름 검색으로 그 역의 호선들을 찾고, 두 호선에 같은 이름으로 있는 역을
환승역 후보로 보여 준다(한 번 갈아타는 경로까지). 환승 시간과 빠른 환승 위치는 공개 데이터(transfer_info)로 채우고,
데이터에 없는 환승역일 때만 환승 시간을 묻는다(transfer_time).

거리는 버튼·직접 입력 말고 지금 위치(GPS)로도 잰다: [📍 지금 위치로 계산] → distance_loc 단계에서 입력창 자리에
위치 버튼을 띄우고(Reply.ask_location), 위치를 받으면 승차역 좌표까지 거리를 어림한다(location). 위치 버튼은
위치·취소·거리 입력 중 무엇으로 끝나든 다음 질문 앞의 짧은 메시지(Reply.close_kb)로 치운다.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Protocol

from commute_mate import messages as M
from commute_mate.domain.onboarding import (
    DAYS,
    MAX_HOME_M,
    UPDN_FOR_INOUT,
    home_distance,
    parse_depart_time,
    parse_distance,
    parse_minutes,
    parse_two_minutes,
    parse_weekdays,
    walk_run_from_distance,
)
from commute_mate.domain.linemap import LineMap, build_line_map
from commute_mate.domain.lines import base_line, end_hint, line_label
from commute_mate.domain.stations import Station, bare_name, find_station
from commute_mate.seoul.errors import SeoulUnavailable
from commute_mate.transfer_info import fast_transfer, transfer_seconds

Buttons = list[list[tuple[str, str]]]
LOC_STEPS = ("distance", "distance_loc")  # 위치 메시지를 받는 단계
DIST_BUTTONS: Buttons = [
    [("300m", "dist:300"), ("500m", "dist:500"), ("800m", "dist:800"), ("1km", "dist:1000")],
    [("📍 지금 위치로 계산", "dist:loc")],
]


@dataclass
class Reply:
    text: str
    buttons: Buttons = field(default_factory=list)
    ask_location: bool = False  # 입력창 자리에 위치 버튼과 [취소]를 띄운다(인라인 버튼과 같이 못 붙인다)
    close_kb: str | None = None  # 이 문장을 먼저 보내며 위치 버튼을 치운다


class Directory(Protocol):
    async def find(self, name: str) -> list[Station]: ...
    async def stations(self, line: str) -> list[Station]: ...
    async def inout(self, line: str, board_cd: str, next_cd: str) -> int | None: ...
    async def coords(self, cd: str) -> tuple[float, float] | None: ...
    async def unsupported_lines(self, name: str) -> list[str]: ...
    async def has_trains(self, line: str, path_cds: list[str], inout: int = 0) -> bool | None: ...


_line_label = line_label

NO_DIRECT_TRAIN = "이 구간은 시간표에 바로 가는 열차가 없어요. 다른 역을 골라 주세요."


def _unsupported(name: str, labels: list[str]) -> Reply:
    n = name.strip()
    n = n if n.endswith("역") else f"{n}역"
    return Reply(f"{n}은 아직 지원하지 않는 노선이에요 ({', '.join(labels)}). 다른 역을 보내 주세요.")


def _mmss(sec: int) -> str:
    return f"{round(sec / 60)}분"


def _too_far(path: list, m: LineMap) -> bool:
    return m.loop and len(path) - 1 > len(m.stations) // 2


def _brief(path: list[Station]) -> list[dict]:
    return [{"cd": s.cd, "name": s.name} for s in path]


def xfer_option(
    line1: str, m1: LineMap, board_cd: str, next_cd: str, p1: list[Station], line2: str, m2: LineMap, t2: Station, dest_cd: str,
) -> dict | None:
    """p1(board→next 방향으로 환승역 t1까지)을 간 뒤 t2(같은 이름의 line2 역)에서 갈아타 dest까지 가는 환승 후보.
    2구간 길이 없으면 None. 등록 흐름(_transfer_options)과 일회용 안내(trip.py)가 함께 쓴다."""
    nxt2 = m2.direction_to(t2.cd, dest_cd)
    p2 = m2.path(t2.cd, nxt2.cd, dest_cd) if nxt2 else None
    if p2 is None:
        return None
    t1 = p1[-1]
    ahead = m1.ahead_names(board_cd, next_cd, t1.cd)
    return {
        "line": line2, "t_cd": t1.cd, "t_name": t1.name, "stations1": _brief(p1), "stations2": _brief(p2),
        "n1": len(p1) - 1, "n2": len(p2) - 1,
        "xfer_s": transfer_seconds(line1, t1.name, line2),
        "fast": fast_transfer(line1, t1.name, ahead, line2, p2[1].name),
    }


class Onboarding:
    def __init__(self, directory: Directory):
        self.dir = directory

    async def _map(self, line: str) -> LineMap:
        return build_line_map(line, await self.dir.stations(line))

    def start(self) -> dict:
        return {"step": "board"}

    def prompt(self, draft: dict) -> Reply:
        step = draft["step"]
        if step == "board":
            return Reply("어느 역에서 타세요? 역 이름을 보내 주세요. (예: 신도림)")
        if step == "line":
            return Reply("어느 호선을 타세요?", [[(_line_label(l), f"line:{l}") for l in draft["lines"]]])
        if step == "direction":
            nbrs = draft["neighbors"]
            if len(nbrs) >= 3:  # 갈림역: 버튼마다 끝 역, 한 줄에 하나
                buttons = [[(f"{n['name']} 방면 ({n['end']})" if n.get("end") else f"{n['name']} 방면", f"dir:{n['cd']}")] for n in nbrs]
            else:
                buttons = [[(f"{n['name']} 방면", f"dir:{n['cd']}") for n in nbrs]]
            return Reply(f"{draft['board_name']}에서 어느 방향으로 가세요? 다음 역을 골라 주세요.", buttons)
        if step == "alight":
            return Reply("어디서 내리세요? 역 이름을 보내 주세요.")
        if step == "transfer":
            return Reply(
                f"{draft['dest_name']}까지는 갈아타야 해요. 어디서 갈아타세요?",
                [[(f"{o['t_name']}에서 {_line_label(o['line'])} ({o['n1']}+{o['n2']}정거장)", f"xfer:{i}")] for i, o in enumerate(draft["xfer_options"])],
            )
        if step == "transfer_time":
            leg2 = draft["leg2"]
            return Reply(
                f"{draft['alight_name']}에서 갈아타는 데 몇 분 걸려요? (열차에서 내려 {_line_label(leg2['line'])} 승강장까지)",
                [[("2분", "xmin:2"), ("3분", "xmin:3"), ("4분", "xmin:4"), ("5분", "xmin:5")]],
            )
        if step == "distance":
            return Reply(
                "집에서 역까지 거리는요? 버튼을 고르거나 직접 보내 주세요. (예: 650m, 1.2km)\n"
                "집에 있다면 [📍 지금 위치로 계산]을 눌러도 돼요.",
                DIST_BUTTONS,
            )
        if step == "distance_loc":
            return Reply(f"집에서 아래 [{M.LOC_BUTTON}]를 눌러 주세요. 거리를 직접 보내도 돼요. (예: 650m)", ask_location=True)
        if step == "confirm_times":
            return Reply(
                f"걸어서 약 {_mmss(draft['walk_s'])}, 뛰면 약 {_mmss(draft['run_s'])}으로 계산할게요. (집 → 승강장)",
                [[("맞아요", "times:ok"), ("시간 고칠게요", "times:edit")]],
            )
        if step == "times_custom":
            return Reply("집에서 승강장까지 걸어서 몇 분, 뛰면 몇 분인지 보내 주세요. (예: 8 5)")
        if step == "depart_time":
            return Reply("평소 몇 시에 집을 나서요? (예: 8:10, 8시 10분)")
        if step == "weekdays":
            return Reply(
                "출근하는 요일은요? 직접 보내도 돼요. (예: 월화수목금)",
                [[("평일(월~금)", "days:weekdays"), ("월~토", "days:monsat")]],
            )
        if step == "baseline":
            return Reply(
                "지금은 출근길에 역을 몇 번쯤 확인하세요? (변화를 보려고 한 번만 여쭤요)",
                [[("0", "base:0"), ("1-2", "base:1-2"), ("3-5", "base:3-5"), ("6+", "base:6+")]],
            )
        if step == "summary":
            days = "".join(DAYS[d] for d in draft["weekdays"])
            leg2 = draft.get("leg2")
            xfer = ""
            if leg2:
                st2 = leg2["stations"]
                how = _mmss(leg2["transfer_s"])
                if leg2.get("xfer_src") == "data":
                    how = f"약 {how}, 공개 데이터 기준" + (f" · 빠른 환승 {leg2['fast_xfer']}" if leg2.get("fast_xfer") else "")
                xfer = (
                    f"· {draft['alight_name']}에서 {_line_label(leg2['line'])} 갈아타기 ({how}) → "
                    f"{st2[-1]['name']} ({st2[1]['name']} 방면, {len(st2) - 1}정거장)\n"
                )
            return Reply(
                (
                    f"이렇게 저장할게요.\n"
                    f"· {_line_label(draft['line'])} {draft['board_name']} → {draft['alight_name']} ({draft['next_name']} 방면, {len(draft['stations']) - 1}정거장)\n"
                    f"{xfer}"
                    f"· 집 → 승강장: 걸어서 {_mmss(draft['walk_s'])}, 뛰면 {_mmss(draft['run_s'])}\n"
                    f"· 출근: {days} {draft['depart_time']} (15분 전에 먼저 알려 드려요)"
                ),
                [[("저장", "save"), ("처음부터", "restart")]],
            )
        return Reply("등록이 끝났어요.")

    async def handle(self, draft: dict, inp: str) -> tuple[dict, Reply, dict | None]:
        inp = (inp or "").strip()
        if inp == "restart":
            d = self.start()
            return d, self.prompt(d), None
        step = draft.get("step", "board")
        handler = getattr(self, f"_on_{step}", None)
        if handler is None:
            d = self.start()
            return d, self.prompt(d), None
        return await handler(dict(draft), inp)

    async def _on_board(self, d: dict, inp: str):
        found = await self.dir.find(inp)
        if not found:
            labels = await self.dir.unsupported_lines(inp)
            if labels:
                return d, _unsupported(inp, labels), None
            return d, Reply(f"'{inp}' 역을 찾지 못했어요. 역 이름만 다시 보내 주세요. (예: 신도림)"), None
        d["board_name"] = found[0].name
        d["candidates"] = {s.line: s.cd for s in found}
        if len(found) > 1:
            d["lines"] = sorted(d["candidates"])
            d["step"] = "line"
            return d, self.prompt(d), None
        return await self._set_line(d, found[0].line)

    async def _on_line(self, d: dict, inp: str):
        if not inp.startswith("line:") or inp[5:] not in d.get("candidates", {}):
            return d, self.prompt(d), None
        return await self._set_line(d, inp[5:])

    async def _set_line(self, d: dict, line: str):
        d["line"] = line
        d["board_cd"] = d["candidates"][line]
        m = await self._map(line)
        nbrs = m.neighbors(d["board_cd"])
        junction = len(nbrs) >= 3  # 갈림역(구로 등)은 버튼에 그 방향 끝 역을 붙인다. 다음 역이 바로 끝 역이면 붙이지 않는다
        d["neighbors"] = []
        for s in nbrs:
            end = end_hint(line, m.end_name(d["board_cd"], s.cd)) if junction else None
            d["neighbors"].append({"cd": s.cd, "name": s.name, **({"end": end} if end and end != s.name else {})})
        if not d["neighbors"]:
            d["step"] = "board"
            return d, Reply("이 역은 아직 지원하지 않아요. 다른 역을 보내 주세요."), None
        d["step"] = "direction"
        return d, self.prompt(d), None

    async def _on_direction(self, d: dict, inp: str):
        cds = {n["cd"]: n["name"] for n in d["neighbors"]}
        if not inp.startswith("dir:") or inp[4:] not in cds:
            return d, self.prompt(d), None
        d["next_cd"], d["next_name"] = inp[4:], cds[inp[4:]]
        d["step"] = "alight"
        return d, self.prompt(d), None

    def _wrong_way(self, d: dict, name: str) -> Reply:
        return Reply(
            f"{d['next_name']} 방면으로는 {name}에 가기 어려워요. 반대 방향이 더 가까울 수 있어요. 방향을 다시 고르려면 '처음부터'를 눌러 주세요.",
            [[("처음부터", "restart")]],
        )

    async def _on_alight(self, d: dict, inp: str):
        d.pop("leg2", None)
        d.pop("xfer_options", None)
        d["step"] = "alight"
        m = await self._map(d["line"])
        target = find_station(list(m.stations), inp)
        if target is None:
            switched = await self._sibling_line(d, inp)
            if switched is not None:
                return switched
            return await self._transfer_options(d, inp, m)
        path = m.path(d["board_cd"], d["next_cd"], target.cd)
        if path is None and not m.serves(d["board_cd"], target.cd):  # 갈래를 바꿔 타야 하는 역(부평 → 수원)
            return d, Reply(f"{d['board_name']}에서 {target.name}까지 바로 가는 열차가 없어요. 같은 노선에서 갈아타야 하는 구간은 아직 지원하지 않아요. 다른 역을 보내 주세요."), None
        if path is None or _too_far(path, m):
            return d, self._wrong_way(d, target.name), None
        d["alight_cd"], d["alight_name"] = target.cd, target.name
        d["stations"] = _brief(path)
        d["step"] = "distance"
        return d, self.prompt(d), None

    async def _sibling_line(self, d: dict, inp: str):
        """하차역이 승차역의 같은 호선 다른 노선(2호선 본선 ↔ 신정·성수 지선)에 있고 바로 가면 그 노선으로 바꿔 이어 간다.
        신도림에서 '2호선'을 고르고 까치산을 보내면 '2호선 신정지선'으로(12/16 리뷰). 방향은 하차역 쪽으로 다시 잡는다."""
        for line, board_cd in d.get("candidates", {}).items():
            if line == d["line"] or base_line(line) != base_line(d["line"]):
                continue
            m = await self._map(line)
            target = find_station(list(m.stations), inp)
            nxt = m.direction_to(board_cd, target.cd) if target is not None and target.cd != board_cd else None
            path = m.path(board_cd, nxt.cd, target.cd) if nxt is not None else None
            if path is None or _too_far(path, m):
                continue
            d.update(line=line, board_cd=board_cd, next_cd=nxt.cd, next_name=nxt.name, alight_cd=target.cd, alight_name=target.name)
            d["stations"] = _brief(path)
            d["step"] = "distance"
            p = self.prompt(d)
            label, n = _line_label(line), target.name if target.name.endswith("역") else f"{target.name}역"
            return d, replace(p, text=f"{n}은 {label} 역이라 {M._euro(label)} 바꿨어요.\n{p.text}"), None
        return None

    async def _transfer_options(self, d: dict, inp: str, m1: LineMap):
        """하차역이 다른 호선이면 한 번 갈아타는 경로 후보를 만든다(2호선 지선 ↔ 본선도 별도 노선이라 같은 규칙)."""
        dests = [s for s in await self.dir.find(inp) if s.line != d["line"]]
        if not dests:
            labels = await self.dir.unsupported_lines(inp)
            if labels:
                return d, _unsupported(inp, labels), None
            return d, Reply(f"'{inp}' 역을 찾지 못했어요. 역 이름을 다시 보내 주세요. (예: 강남)"), None
        options, behind, failed = [], False, None
        for dest in dests:
            try:
                m2 = await self._map(dest.line)
            except SeoulUnavailable as e:  # 한 호선만 안 되면 그 호선만 건너뛴다
                failed = e
                continue
            by_name2 = {bare_name(s.name): s for s in m2.stations}  # '서울역'과 '서울'을 같은 역으로
            for t1 in m1.stations:
                t2 = by_name2.get(bare_name(t1.name))
                if t2 is None or t1.cd == d["board_cd"] or t2.cd == dest.cd:
                    continue
                p1 = m1.path(d["board_cd"], d["next_cd"], t1.cd)
                if p1 is None or _too_far(p1, m1):
                    behind = True
                    continue
                o = xfer_option(d["line"], m1, d["board_cd"], d["next_cd"], p1, dest.line, m2, t2, dest.cd)
                if o is not None:
                    options.append(o)
        if not options and failed is not None and not behind:
            raise failed
        if not options:
            if behind:
                return d, self._wrong_way(d, "갈아탈 역"), None
            return d, Reply(f"{_line_label(d['line'])}에서 {dests[0].name}까지 한 번 갈아타서 가는 길을 찾지 못했어요. 다른 역을 보내 주세요."), None
        options.sort(key=lambda o: (o["n1"] + o["n2"], o["n2"]))
        d["xfer_options"] = options[:4]
        d["dest_name"] = dests[0].name
        d["step"] = "transfer"
        return d, self.prompt(d), None

    async def _on_transfer(self, d: dict, inp: str):
        opts = d.get("xfer_options") or []
        i = int(inp[5:]) if inp.startswith("xfer:") and inp[5:].isdigit() else -1
        if not 0 <= i < len(opts):
            return await self._on_alight(d, inp)  # 다른 역 이름을 보냈으면 하차역부터 다시
        o = opts[i]
        d["alight_cd"], d["alight_name"], d["stations"] = o["t_cd"], o["t_name"], o["stations1"]
        st2 = o["stations2"]
        d["leg2"] = {
            "line": o["line"], "board_cd": st2[0]["cd"], "next_cd": st2[1]["cd"], "alight_cd": st2[-1]["cd"], "stations": st2,
            "transfer_s": 180,
        }
        d.pop("xfer_options", None)
        if o.get("xfer_s"):  # 공개 데이터에 있으면 묻지 않는다
            d["leg2"].update(transfer_s=o["xfer_s"], xfer_src="data")
            if o.get("fast"):
                d["leg2"]["fast_xfer"] = o["fast"]
            d["step"] = "distance"
        else:
            d["step"] = "transfer_time"
        return d, self.prompt(d), None

    async def _on_transfer_time(self, d: dict, inp: str):
        sec = int(inp[5:]) * 60 if inp.startswith("xmin:") and inp[5:].isdigit() else parse_minutes(inp)
        if not sec:
            return d, Reply("갈아타는 데 걸리는 시간을 분으로 보내 주세요. (예: 3)", self.prompt(d).buttons), None
        d["leg2"]["transfer_s"] = sec
        d["leg2"]["xfer_src"] = "user"
        d["step"] = "distance"
        return d, self.prompt(d), None

    @staticmethod
    def _meters(inp: str) -> int | None:
        return int(inp[5:]) if inp.startswith("dist:") and inp[5:].isdigit() else parse_distance(inp)

    def _set_distance(self, d: dict, meters: int, close_kb: str | None = None):
        d["distance_m"] = meters
        d["walk_s"], d["run_s"] = walk_run_from_distance(meters)
        d["step"] = "confirm_times"
        return d, replace(self.prompt(d), close_kb=close_kb), None

    async def _on_distance(self, d: dict, inp: str):
        if inp == "dist:loc":
            d["step"] = "distance_loc"
            return d, self.prompt(d), None
        meters = self._meters(inp)
        if not meters:
            return d, Reply("거리를 이해하지 못했어요. 숫자로 보내 주세요. (예: 650m, 1.2km)"), None
        return self._set_distance(d, meters)

    async def _on_distance_loc(self, d: dict, inp: str):
        if inp == M.LOC_CANCEL:
            d["step"] = "distance"
            return d, replace(self.prompt(d), close_kb="위치 보내기를 그만뒀어요."), None
        meters = None if inp == "dist:loc" else self._meters(inp)
        if not meters:
            return d, Reply(f"[{M.LOC_BUTTON}]를 누르거나 거리를 숫자로 보내 주세요. (예: 650m)", ask_location=True), None
        return self._set_distance(d, meters, f"거리 {meters}m로 할게요.")

    async def measure(self, board_cd: str, home: tuple[float, float]) -> tuple[int, int] | None:
        """집 → 승차역 (직선 m, 걷는 길 어림 m). 역 좌표가 없으면 None. 좌표 조회 실패는 SeoulUnavailable."""
        station = await self.dir.coords(board_cd)
        return home_distance(home, station) if station else None

    async def location(self, draft: dict, lat: float, lon: float) -> tuple[dict, Reply, None]:
        """거리 단계에서 받은 위치(GPS). 좌표는 거리 계산에만 쓰고 draft에 남기지 않는다."""
        if draft.get("step") not in LOC_STEPS:
            return draft, self.prompt(draft), None
        d, station = dict(draft), draft["board_name"]
        try:
            measured = await self.measure(d["board_cd"], (lat, lon))
        except SeoulUnavailable:
            d["step"] = "distance_loc"
            return d, Reply(M.LOC_UNAVAILABLE, ask_location=True), None
        if measured is None:
            d["step"] = "distance"
            return d, replace(self.prompt(d), close_kb=M.loc_no_station(station)), None
        straight, walk = measured
        if walk > MAX_HOME_M:
            d["step"] = "distance_loc"
            return d, Reply(f"{M.loc_far(station, straight)} 거리를 직접 보내도 돼요.", ask_location=True), None
        return self._set_distance(d, walk, M.loc_measured(station, walk, straight))

    async def _on_confirm_times(self, d: dict, inp: str):
        if inp == "times:ok":
            d["step"] = "depart_time"
        elif inp == "times:edit":
            d["step"] = "times_custom"
        return d, self.prompt(d), None

    async def _on_times_custom(self, d: dict, inp: str):
        parsed = parse_two_minutes(inp)
        if parsed is None:
            return d, Reply("걸어서 몇 분, 뛰면 몇 분인지 숫자 두 개로 보내 주세요. (예: 8 5)"), None
        d["walk_s"], d["run_s"] = parsed
        d["step"] = "depart_time"
        return d, self.prompt(d), None

    async def _on_depart_time(self, d: dict, inp: str):
        t = parse_depart_time(inp)
        if t is None:
            return d, Reply("시각을 이해하지 못했어요. 이렇게 보내 주세요: 8:10 또는 8시 10분"), None
        d["depart_time"] = t
        d["step"] = "weekdays"
        return d, self.prompt(d), None

    async def _on_weekdays(self, d: dict, inp: str):
        days = {"days:weekdays": [0, 1, 2, 3, 4], "days:monsat": [0, 1, 2, 3, 4, 5]}.get(inp) or parse_weekdays(inp)
        if not days:
            return d, self.prompt(d), None
        d["weekdays"] = days
        d["step"] = "baseline"
        return d, self.prompt(d), None

    async def _on_baseline(self, d: dict, inp: str):
        if not inp.startswith("base:"):
            return d, self.prompt(d), None
        d["baseline"] = inp[5:]
        d["step"] = "summary"
        return d, self.prompt(d), None

    async def _on_summary(self, d: dict, inp: str):
        if inp != "save":
            return d, self.prompt(d), None
        tag = await self.dir.inout(d["line"], d["board_cd"], d["next_cd"])
        leg2 = d.get("leg2")
        tag2 = await self.dir.inout(leg2["line"], leg2["board_cd"], leg2["next_cd"]) if leg2 and tag is not None else None
        retry = Reply("시간표에서 방향을 확인하지 못했어요. 잠시 뒤 '저장'을 다시 눌러 주세요.", [[("저장", "save"), ("처음부터", "restart")]])
        if tag is None or (leg2 and tag2 is None):
            return d, retry, None
        # 새 노선·갈라지는 노선 구간은 시간표에 바로 가는 열차가 있는지 본다(그 밖의 1~9호선은 바로 True)
        legs = [(d["line"], d["stations"], tag)] + ([(leg2["line"], leg2["stations"], tag2)] if leg2 else [])
        for line, stations, inout in legs:
            ok = await self.dir.has_trains(line, [x["cd"] for x in stations], inout=inout)
            if ok is None:
                return d, retry, None
            if not ok:
                return d, Reply(NO_DIRECT_TRAIN, [[("처음부터", "restart")]]), None
        route = {
            "line": d["line"],
            "board_cd": d["board_cd"],
            "next_cd": d["next_cd"],
            "alight_cd": d["alight_cd"],
            "inout_tag": tag,
            "updn_line": UPDN_FOR_INOUT[tag],
            "stations": d["stations"],
            "distance_m": d["distance_m"],
            "walk_s": d["walk_s"],
            "run_s": d["run_s"],
            "depart_time": d["depart_time"],
            "weekdays": d["weekdays"],
            "baseline": d["baseline"],
        }
        if leg2:
            route["leg2"] = {**leg2, "inout_tag": tag2, "updn_line": UPDN_FOR_INOUT[tag2]}
        d["step"] = "done"
        return d, Reply("저장했어요. 테스트 알림을 보낼게요."), route
