"""갈라지는 노선을 일자 경로 여러 개로 다루는 LineMap. 1호선은 실제 연결 데이터(data/line_graph.json)를 쓴다."""

from commute_mate.domain.lines import line_graph
from commute_mate.domain.linemap import build_line_map
from commute_mate.domain.stations import Station, direction_to, neighbors, path_between
from commute_mate.transfer_info import ahead_names


def graph_line(line: str) -> list[Station]:
    seen, out = set(), []
    for seg in line_graph()[line]["segments"]:
        for cd, name in seg:
            if cd not in seen:
                seen.add(cd)
                out.append(Station(cd, name, "", line))
    return out


LINE1 = graph_line("01호선")
CD = {s.name: s.cd for s in LINE1}
M1 = build_line_map("01호선", LINE1)


def names(stations) -> list[str]:
    return [s.name for s in stations]


def line2():
    names_ = {234: "신도림", 233: "대림", 222: "강남", 235: "문래", 201: "시청", 243: "충정로", 202: "을지로입구"}
    return [Station(f"0{fr}", names_.get(fr, f"역{fr}"), str(fr), "02호선") for fr in range(201, 244)]


def old_engine_walk(stations, board, nxt, up_n, loop):
    """바꾸기 전 엔진 _ctx의 next_of·upstream 계산 그대로."""
    idx = {s.cd: i for i, s in enumerate(stations)}
    bi, ni, n = idx[board], idx[nxt], len(stations)
    step = 1 if (bi + 1) % n == ni else -1
    next_of = {}
    for i, st in enumerate(stations):
        j = i + step
        j = j % n if loop else j
        if 0 <= j < n:
            next_of[st.cd] = stations[j].cd
    upstream, j = [], bi
    for _ in range(up_n):
        j -= step
        j = j % n if loop else j
        if not 0 <= j < n:
            break
        upstream.append(stations[j].cd)
    return next_of, upstream


# ---- 일자 노선·순환 노선은 지금 함수와 같다 ----

def test_plain_line_single_variant_matches_old_functions():
    st = [Station(f"0{i}", f"s{i}", str(i), "03호선") for i in range(1, 10)]
    m = build_line_map("03호선", st)
    assert m.variants == (tuple(st),) and not m.loop
    assert m.neighbors("05") == [s for s in neighbors(st, "05", loop=False) if s]
    assert m.neighbors("01") == [st[1]]
    assert m.path("03", "04", "07") == path_between(st, "03", "04", "07", loop=False)
    assert m.path("05", "06", "03") is None
    assert m.direction_to("07", "02") == direction_to(st, "07", "02", loop=False)
    assert m.ahead_names("03", "04", "05") == ahead_names(st, "03", "04", "05", False)


def test_loop_line_matches_old_functions():
    st = line2()
    m = build_line_map("02호선", st)
    assert m.loop and m.variants == (tuple(st),)
    assert names(m.neighbors("0201")) == ["충정로", "을지로입구"]  # 지금 버튼 순서(앞 역, 다음 역) 그대로
    assert m.path("0234", "0233", "0222") == path_between(st, "0234", "0233", "0222", loop=True)
    assert m.direction_to("0234", "0222") == direction_to(st, "0234", "0222", loop=True)
    assert m.end_name("0234", "0233") is None


def test_loop_travel_same_as_old_engine():
    st = line2()
    t = build_line_map("02호선", st).travel("0202", "0201", "0222", 8)
    nx, up = old_engine_walk(st, "0202", "0201", 8, loop=True)
    assert t.upstream == up and t.next_of == nx and t.prev_cds == up[:1]


# ---- 1호선(실데이터): 갈림역 구로·금천구청·병점, 연천 연장 ----

def test_line1_variants_are_service_pairs_trunk_first():
    # 실제 운행 끝 역 쌍만(인천↔신창처럼 갈래를 바꿔 가는 열차는 없다, 최종 리뷰 I1·I2)
    assert [(v[0].name, v[-1].name) for v in M1.variants] == [("연천", "인천"), ("연천", "신창"), ("연천", "광명"), ("연천", "서동탄")]


def test_junction_has_three_neighbors_trunk_first():
    assert names(M1.neighbors(CD["구로"])) == ["신도림", "구일", "가산디지털단지"]
    assert names(M1.neighbors(CD["소요산"])) == ["청산", "동두천"]  # 연천 연장은 이어지는 한 줄


def test_path_through_junction():
    p = M1.path(CD["서울역"], CD["남영"], CD["수원"])
    assert names(p)[:2] == ["서울역", "남영"] and p[-1].name == "수원"
    assert "구로" in names(p) and "가산디지털단지" in names(p) and "구일" not in names(p)


def test_path_wrong_branch_is_none():
    assert M1.path(CD["구로"], CD["구일"], CD["수원"]) is None


def test_cross_branch_path_is_none():
    # 부평 → 수원(구로에서 갈아탐)은 실제 운행 경로가 아니라 경로가 없다
    assert M1.path(CD["부평"], CD["부개"], CD["수원"]) is None
    assert not M1.serves(CD["부평"], CD["수원"]) and M1.serves(CD["부평"], CD["소사"]) and M1.serves(CD["서울역"], CD["광명"])


def test_direction_to_on_branch():
    assert M1.direction_to(CD["수원"], CD["서울역"]).name == "화서"
    assert M1.direction_to(CD["신도림"], CD["수원"]).name == "구로"


def test_end_name_for_direction_hint():
    assert M1.end_name(CD["구로"], CD["구일"]) == "인천"
    assert M1.end_name(CD["구로"], CD["가산디지털단지"]) == "신창"
    assert M1.end_name(CD["구로"], CD["신도림"]) == "연천"


def test_ahead_names_union_over_branches():
    ahead = M1.ahead_names(CD["서울역"], CD["남영"], CD["구로"])
    assert {"구일", "인천", "가산디지털단지", "신창", "광명", "서동탄"} <= set(ahead)
    assert "남영" not in ahead


def test_travel_merges_upstream_from_both_branches():
    t = M1.travel(CD["구로"], CD["신도림"], CD["서울역"], 8)
    assert CD["구일"] in t.upstream and CD["가산디지털단지"] in t.upstream
    assert set(t.prev_cds) == {CD["구일"], CD["가산디지털단지"]}
    assert t.next_of[CD["가산디지털단지"]] == CD["구로"] and t.next_of[CD["구일"]] == CD["구로"]
    assert t.next_of[CD["구로"]] == CD["신도림"]


def test_travel_drops_beyond_when_branches_differ():
    t = M1.travel(CD["서울역"], CD["남영"], CD["구로"], 8)
    assert CD["구로"] not in t.next_of
    assert t.next_of[CD["신도림"]] == CD["구로"]


def test_travel_single_branch_same_as_old_engine():
    # 저장된 1호선 부평 → 소사: 바꾸기 전 1호선 목록(숫자 코드 본선)으로 계산한 값과 같다
    trunk = list(M1.variants[0])[3:]  # 소요산 … 인천(지금까지의 1호선 본선)
    assert trunk[0].name == "소요산" and trunk[-1].name == "인천" and len(trunk) == 62
    t = M1.travel(CD["부평"], CD["부개"], CD["소사"], 8)
    nx, up = old_engine_walk(trunk, CD["부평"], CD["부개"], 8, loop=False)
    assert t.upstream == up == [CD[n] for n in ["백운", "동암", "간석", "주안", "도화", "제물포", "도원", "동인천"]]
    assert all(t.next_of.get(cd) == nx[cd] for cd in nx)
    assert t.prev_cds == [CD["백운"]]


def test_spur_line_is_plain_line():
    g = graph_line("02호선 성수지선")
    m = build_line_map("02호선 성수지선", g)
    assert names(m.variants[0]) == ["성수", "용답", "신답", "용두", "신설동"] and len(m.variants) == 1 and not m.loop


def test_missing_station_keeps_other_branches():
    # 서울시 목록에 한 역이 빠져도(장애·개편) 나머지 갈래는 쓸 수 있다
    st = [s for s in LINE1 if s.name != "서동탄"]
    m = build_line_map("01호선", st)
    assert m.path(CD["서울역"], CD["남영"], CD["수원"]) is not None
    assert all("서동탄" not in names(v) for v in m.variants)


def test_service_pairs_for_other_branch_lines():
    ends = lambda line: [(v[0].name, v[-1].name) for v in build_line_map(line, graph_line(line)).variants]  # noqa: E731
    assert ends("05호선") == [("방화", "하남검단산"), ("방화", "마천")]
    assert ends("경의선") == [("임진강", "지평"), ("임진강", "서울역")]
    assert ends("경춘선") == [("청량리", "춘천"), ("춘천", "광운대")]
