"""온보딩 대화 흐름. 상태는 dict(draft)로 들고 다니며 store에 그대로 저장한다.

board → (line) → direction → alight → distance → confirm_times/(times_custom) → depart_time → weekdays → baseline → summary
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol

from commute_mate.domain.onboarding import (
    DAYS,
    UPDN_FOR_INOUT,
    parse_depart_time,
    parse_distance,
    parse_two_minutes,
    parse_weekdays,
    walk_run_from_distance,
)
from commute_mate.domain.stations import LOOP_LINES, Station, find_station, neighbors, path_between

Buttons = list[list[tuple[str, str]]]


@dataclass
class Reply:
    text: str
    buttons: Buttons = field(default_factory=list)


class Directory(Protocol):
    async def find(self, name: str) -> list[Station]: ...
    async def stations(self, line: str) -> list[Station]: ...
    async def inout(self, line: str, board_cd: str, next_cd: str) -> int | None: ...


def _line_label(line: str) -> str:
    return line.lstrip("0") if line[:1] == "0" else line


def _mmss(sec: int) -> str:
    return f"{round(sec / 60)}분"


class Onboarding:
    def __init__(self, directory: Directory):
        self.dir = directory

    def start(self) -> dict:
        return {"step": "board"}

    def prompt(self, draft: dict) -> Reply:
        step = draft["step"]
        if step == "board":
            return Reply("어느 역에서 타세요? 역 이름을 보내 주세요. (예: 신도림)")
        if step == "line":
            return Reply("어느 호선을 타세요?", [[(_line_label(l), f"line:{l}") for l in draft["lines"]]])
        if step == "direction":
            return Reply(
                f"{draft['board_name']}에서 어느 방향으로 가세요? 다음 역을 골라 주세요.",
                [[(f"{n['name']} 방면", f"dir:{n['cd']}") for n in draft["neighbors"]]],
            )
        if step == "alight":
            return Reply("어디서 내리세요? 역 이름을 보내 주세요.")
        if step == "distance":
            return Reply(
                "집에서 역까지 거리는요? 버튼을 고르거나 직접 보내 주세요. (예: 650m, 1.2km)",
                [[("300m", "dist:300"), ("500m", "dist:500"), ("800m", "dist:800"), ("1km", "dist:1000")]],
            )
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
            return Reply(
                (
                    f"이렇게 저장할게요.\n"
                    f"· {_line_label(draft['line'])} {draft['board_name']} → {draft['alight_name']} ({draft['next_name']} 방면, {len(draft['stations']) - 1}정거장)\n"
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
        stations = await self.dir.stations(line)
        prev_, next_ = neighbors(stations, d["board_cd"], loop=line in LOOP_LINES)
        d["neighbors"] = [{"cd": s.cd, "name": s.name} for s in (prev_, next_) if s is not None]
        if not d["neighbors"]:
            d["step"] = "board"
            return d, Reply("이 역은 아직 지원하지 않아요(지선 역일 수 있어요). 다른 역을 보내 주세요."), None
        d["step"] = "direction"
        return d, self.prompt(d), None

    async def _on_direction(self, d: dict, inp: str):
        cds = {n["cd"]: n["name"] for n in d["neighbors"]}
        if not inp.startswith("dir:") or inp[4:] not in cds:
            return d, self.prompt(d), None
        d["next_cd"], d["next_name"] = inp[4:], cds[inp[4:]]
        d["step"] = "alight"
        return d, self.prompt(d), None

    async def _on_alight(self, d: dict, inp: str):
        stations = await self.dir.stations(d["line"])
        target = find_station(stations, inp)
        if target is None:
            return d, Reply(f"{_line_label(d['line'])}에서 '{inp}' 역을 찾지 못했어요. 갈아타지 않고 가는 역만 지원해요. 다시 보내 주세요."), None
        loop = d["line"] in LOOP_LINES
        path = path_between(stations, d["board_cd"], d["next_cd"], target.cd, loop=loop)
        if path is None or (loop and len(path) - 1 > len(stations) // 2):
            return d, Reply(f"{d['next_name']} 방면으로는 {target.name}에 가기 어려워요. 반대 방향이 더 가까울 수 있어요. 방향을 다시 고르려면 '처음부터'를 눌러 주세요.", [[("처음부터", "restart")]]), None
        d["alight_cd"], d["alight_name"] = target.cd, target.name
        d["stations"] = [{"cd": s.cd, "name": s.name} for s in path]
        d["step"] = "distance"
        return d, self.prompt(d), None

    async def _on_distance(self, d: dict, inp: str):
        meters = int(inp[5:]) if inp.startswith("dist:") and inp[5:].isdigit() else parse_distance(inp)
        if not meters:
            return d, Reply("거리를 이해하지 못했어요. 숫자로 보내 주세요. (예: 650m, 1.2km)"), None
        d["distance_m"] = meters
        d["walk_s"], d["run_s"] = walk_run_from_distance(meters)
        d["step"] = "confirm_times"
        return d, self.prompt(d), None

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
        if tag is None:
            return d, Reply("시간표에서 방향을 확인하지 못했어요. 잠시 뒤 '저장'을 다시 눌러 주세요.", [[("저장", "save"), ("처음부터", "restart")]]), None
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
        d["step"] = "done"
        return d, Reply("저장했어요. 테스트 알림을 보낼게요."), route
