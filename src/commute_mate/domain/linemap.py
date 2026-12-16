"""갈라지는 노선을 '끝 역 ↔ 끝 역 일자 경로' 여러 개로 다룬다(2단계).

연결 데이터(data/line_graph.json)가 있는 노선은 나무 구조를 만들고, 끝 역(이웃 하나) 쌍마다 그 사이 경로를 일자 경로로 둔다.
한 사람의 경로(승차역 → 다음 역 → 하차역)는 그 경로를 품은 일자 경로 위에서 지금 함수(domain/stations.py)로 처리한다.
연결 데이터가 없는 노선(1~9호선 본선, 1단계 노선)은 역 목록 한 줄이 일자 경로 하나라 동작이 지금과 같다.
설계: docs/superpowers/specs/2026-12-16-branch-lines-phase2-design.md
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from commute_mate.domain.lines import line_graph
from commute_mate.domain.stations import LOOP_LINES, Station, ahead_names, direction_to, neighbors, path_between


@dataclass(frozen=True)
class Travel:
    """엔진이 쓰는 경로 주변: 경로를 품은 첫 일자 경로, 앞쪽 역(가까운 순, 갈래가 여럿이면 합침),
    승차역 바로 앞 역들(KRIC 통과 판정), 진행 방향 다음 역."""

    variant: tuple[Station, ...]
    upstream: list[str]
    prev_cds: list[str]
    next_of: dict[str, str]


def _step(v: tuple[Station, ...], board_cd: str, next_cd: str, loop: bool) -> int | None:
    """일자 경로 v에서 board → next가 이웃이면 진행 방향(+1/-1)."""
    idx = {s.cd: i for i, s in enumerate(v)}
    i, j, n = idx.get(board_cd), idx.get(next_cd), len(v)
    if i is None or j is None:
        return None
    if (i + 1) % n == j and (loop or i + 1 < n):
        return 1
    if (i - 1) % n == j and (loop or i - 1 >= 0):
        return -1
    return None


def _walk(v: tuple[Station, ...], board_cd: str, step: int, up_n: int, loop: bool) -> tuple[dict[str, str], list[str]]:
    """바꾸기 전 엔진 _ctx의 계산 그대로: 모든 역의 진행 방향 다음 역, 승차역 뒤쪽 up_n개."""
    n = len(v)
    next_of: dict[str, str] = {}
    for i, st in enumerate(v):
        j = i + step
        j = j % n if loop else j
        if 0 <= j < n:
            next_of[st.cd] = v[j].cd
    upstream, j = [], next(i for i, s in enumerate(v) if s.cd == board_cd)
    for _ in range(up_n):
        j -= step
        j = j % n if loop else j
        if not 0 <= j < n:
            break
        upstream.append(v[j].cd)
    return next_of, upstream


@dataclass(frozen=True)
class LineMap:
    stations: tuple[Station, ...]
    variants: tuple[tuple[Station, ...], ...]
    loop: bool

    def _oriented(self, board_cd: str, next_cd: str) -> list[tuple[tuple[Station, ...], int]]:
        out = []
        for v in self.variants:
            step = _step(v, board_cd, next_cd, self.loop)
            if step is not None:
                out.append((v, step))
        return out

    def neighbors(self, cd: str) -> list[Station]:
        """승차역의 이웃 역. 일자 경로가 하나면 지금 함수 순서(앞 역, 다음 역), 여럿이면 역 목록 순서."""
        if len(self.variants) == 1:
            return [s for s in neighbors(list(self.variants[0]), cd, self.loop) if s is not None]
        found: dict[str, Station] = {}
        for v in self.variants:
            for s in neighbors(list(v), cd, self.loop):
                if s is not None:
                    found[s.cd] = s
        order = {s.cd: i for i, s in enumerate(self.stations)}
        return sorted(found.values(), key=lambda s: order.get(s.cd, len(order)))

    def path(self, board_cd: str, next_cd: str, alight_cd: str) -> list[Station] | None:
        for v in self.variants:
            p = path_between(list(v), board_cd, next_cd, alight_cd, loop=self.loop)
            if p is not None:
                return p
        return None

    def direction_to(self, from_cd: str, to_cd: str) -> Station | None:
        for v in self.variants:
            cds = {s.cd for s in v}
            if from_cd in cds and to_cd in cds:
                return direction_to(list(v), from_cd, to_cd, loop=self.loop)
        return None

    def ahead_names(self, board_cd: str, next_cd: str, from_cd: str) -> list[str]:
        """board→next 방향으로 from 앞쪽 역 이름. 갈래가 여럿이면 합친다(빠른 환승 자료의 종착역 찾기)."""
        out: list[str] = []
        for v, _ in self._oriented(board_cd, next_cd):
            for name in ahead_names(list(v), board_cd, next_cd, from_cd, self.loop):
                if name not in out:
                    out.append(name)
        return out

    def serves(self, a_cd: str, b_cd: str) -> bool:
        """두 역을 한 일자 경로(실제 운행)가 잇는지. 갈래를 바꿔 타야 하면 False."""
        return any(a_cd in cds and b_cd in cds for cds in ({s.cd for s in v} for v in self.variants))

    def ends_toward(self, board_cd: str, next_cd: str) -> list[str]:
        """board→next 방향으로 가는 일자 경로들의 끝 역 이름(방향 판정)."""
        out: list[str] = []
        for v, step in self._oriented(board_cd, next_cd):
            name = (v[-1] if step == 1 else v[0]).name
            if name not in out:
                out.append(name)
        return out

    def end_name(self, board_cd: str, next_cd: str) -> str | None:
        """그 방향의 가장 먼 끝 역 이름(방향 버튼 힌트). 순환선은 끝이 없어 None."""
        if self.loop:
            return None
        best: tuple[int, str] | None = None
        for v, step in self._oriented(board_cd, next_cd):
            i = next(k for k, s in enumerate(v) if s.cd == board_cd)
            end = v[-1] if step == 1 else v[0]
            dist = (len(v) - 1 - i) if step == 1 else i
            if best is None or dist > best[0]:
                best = (dist, end.name)
        return best[1] if best else None

    def travel(self, board_cd: str, next_cd: str, alight_cd: str, up_n: int) -> Travel | None:
        """경로를 품은 일자 경로들(없으면 board→next가 이웃인 것들). 첫 경로로 지금 엔진처럼 계산하고,
        나머지 경로의 앞쪽 역을 덧붙인다(다음 역은 승차역 쪽이라 겹치지 않음). 하차역 너머가 경로마다 다르면 지운다."""
        pairs = [(v, s) for v, s in self._oriented(board_cd, next_cd) if path_between(list(v), board_cd, next_cd, alight_cd, loop=self.loop)]
        pairs = pairs or self._oriented(board_cd, next_cd)
        if not pairs:
            return None
        first, step = pairs[0]
        next_of, upstream = _walk(first, board_cd, step, up_n, self.loop)
        prev = upstream[:1]
        beyond = next_of.get(alight_cd)
        ambiguous = False
        for v, s in pairs[1:]:
            nx, up = _walk(v, board_cd, s, up_n, self.loop)
            for cd in up:
                if cd not in upstream:
                    upstream.append(cd)
                next_of.setdefault(cd, nx[cd])
            if up and up[0] not in prev:
                prev.append(up[0])
            ambiguous = ambiguous or nx.get(alight_cd) != beyond
        if ambiguous:
            next_of.pop(alight_cd, None)
        return Travel(first, upstream, prev, next_of)


def build_line_map(line: str, stations: list[Station]) -> LineMap:
    """연결 데이터가 있으면 실제 운행 끝 역 쌍(services, 없으면 모든 끝 역 쌍)마다 일자 경로. 일자 경로의 방향은 역 목록 순서로
    앞의 끝 → 뒤의 끝. 연결 데이터가 없으면 역 목록 한 줄."""
    g = line_graph().get(line) or {}
    segs = g.get("segments")
    if not segs:
        return LineMap(tuple(stations), (tuple(stations),), line in LOOP_LINES)
    by_cd = {s.cd: s for s in stations}
    adj: dict[str, list[str]] = {}
    for seg in segs:
        for (a, _), (b, _) in zip(seg, seg[1:]):
            if a in by_cd and b in by_cd:
                for x, y in ((a, b), (b, a)):
                    if y not in adj.setdefault(x, []):
                        adj[x].append(y)
    leaves = [s.cd for s in stations if len(adj.get(s.cd, [])) == 1]
    order = {cd: i for i, cd in enumerate(leaves)}
    if g.get("services"):
        pairs = [tuple(sorted(p, key=lambda cd: order[cd])) for p in g["services"] if all(cd in order for cd in p)]
    else:
        pairs = [(a, b) for i, a in enumerate(leaves) for b in leaves[i + 1:]]
    variants: list[tuple[Station, ...]] = []
    for a, b in pairs:
        parent: dict[str, str | None] = {a: None}
        q = deque([a])
        while q:
            x = q.popleft()
            for y in adj.get(x, []):
                if y not in parent:
                    parent[y] = x
                    q.append(y)
        if b not in parent:
            continue  # 빠진 역 때문에 끊긴 갈래
        chain, x = [], b
        while x is not None:
            chain.append(by_cd[x])
            x = parent[x]
        variants.append(tuple(reversed(chain)))
    return LineMap(tuple(stations), tuple(variants) or (tuple(stations),), False)
