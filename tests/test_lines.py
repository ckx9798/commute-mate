from commute_mate.domain.lines import KRIC_LINES, base_line, graph_codes, line_graph, line_label, path_limit_s, realtime_name, realtime_train_no, seg_seconds, virtual_lines
from commute_mate.domain.stations import parse_line_stations


def row(line, nm, fr, cd):
    return {"LINE_NUM": line, "STATION_NM": nm, "FR_CODE": fr, "STATION_CD": cd}


def test_new_line_codes_sorted_by_letters_and_number():
    rows = [row("수인분당선", "왕십리", "K210", "102C"), row("수인분당선", "청량리", "K209", "1845"), row("수인분당선", "인천", "K272", "1891")]
    assert [s.name for s in parse_line_stations(rows)] == ["청량리", "왕십리", "인천"]


def test_airport_three_digit_codes_slot_in_after_base():
    rows = [row("공항철도", n, fr, cd) for n, fr, cd in [
        ("김포공항", "A05", "4207"), ("마곡나루", "A042", "4206"), ("디지털미디어시티", "A04", "4204"), ("영종", "A072", "4217"),
        ("청라국제도시", "A071", "4210"), ("검암", "A07", "4209"), ("운서", "A08", "4211"),
    ]]
    assert [s.name for s in parse_line_stations(rows)] == ["디지털미디어시티", "마곡나루", "김포공항", "검암", "청라국제도시", "영종", "운서"]


def test_branch_codes_follow_line_graph():
    # 2단계: 1호선 갈래(P 코드)는 연결 데이터에 있으면 받고, 2호선 지선 역은 지선 노선 역으로만, 1단계 노선의 '-' 코드는 그대로 뺀다
    rows = [row("01호선", "수원", "P155", "1713"), row("01호선", "가짜", "P999", "9998"), row("01호선", "부평", "152", "1806"),
            row("02호선", "용답", "211-1", "0244"), row("수인분당선", "x", "K2-1", "9999")]
    assert {(s.name, s.line) for s in parse_line_stations(rows)} == {("부평", "01호선"), ("수원", "01호선"), ("용답", "02호선 성수지선")}


def test_unknown_line_with_letter_codes_excluded():
    assert parse_line_stations([row("GTX-B", "여의도", "B03", "9999")]) == []


def test_line_helpers():
    assert line_label("02호선") == "2호선" and line_label("김포도시철도") == "김포골드라인" and line_label("경의선") == "경의중앙선" and line_label("GTX-B") == "GTX-B"
    assert seg_seconds("02호선") == 180 and seg_seconds("공항철도") == 570
    assert realtime_name("01호선") == "1호선" and realtime_name("서해선") == "서해선" and realtime_name("우이신설경전철") == "우이신설선" and realtime_name("공항철도") is None


def test_table_has_fifteen_lines_and_uisinseol_up_is_high():
    assert len(KRIC_LINES) == 15  # 1단계 13 + 2단계 경의중앙·경춘
    assert KRIC_LINES["우이신설경전철"].up_end == "high"
    assert {k for k, v in KRIC_LINES.items() if v.up_end == "high"} == {"우이신설경전철"}


def test_spur_lines_use_base_line():
    assert base_line("02호선 성수지선") == "02호선" and base_line("05호선") == "05호선"
    assert realtime_name("02호선 신정지선") == "2호선"
    assert line_label("02호선 성수지선") == "2호선 성수지선"
    assert virtual_lines("02호선") == ["02호선 성수지선", "02호선 신정지선"] and virtual_lines("05호선") == []


def test_branch_kric_lines():
    gy, gc = KRIC_LINES["경의선"], KRIC_LINES["경춘선"]
    assert (gy.label, gy.op, gy.ln, gy.realtime, gy.up_ends, gy.seg_s) == ("경의중앙선", "KR", "K4", "경의중앙선", ("임진강",), 420)
    assert (gc.label, gc.op, gc.ln, gc.realtime, gc.up_ends, gc.seg_s) == ("경춘선", "KR", "K2", "경춘선", ("청량리", "광운대"), 540)
    assert line_label("경의선") == "경의중앙선"
    assert KRIC_LINES["수인분당선"].up_ends == ()


def test_graph_codes_cover_line_in_segment_order():
    cds = graph_codes("01호선")
    assert len(cds) == len(set(cds)) == 102  # 서울시 1호선 역 수(12/16)
    assert cds[:4] == ["1919", "1918", "1917", "1916"]  # 연천 → 소요산이 먼저
    assert graph_codes("03호선") == []


def _cd(line, name):
    return next(cd for seg in line_graph()[line]["segments"] for cd, n in seg if n == name)


def test_path_limit_trunk_unchanged():
    # 기존 1호선 본선 경로(부평 → 소사 5정거장)는 지금처럼 정거장당 180초
    names = ["부평", "부개", "송내", "중동", "부천", "소사"]
    assert path_limit_s("01호선", [_cd("01호선", n) for n in names]) == 5 * 180
    assert path_limit_s("02호선", ["0234", "0233", "0232"]) == 2 * 180
    assert path_limit_s("수인분당선", ["a", "b", "c"]) == 2 * 360


def test_path_limit_branch_edges_use_measured_time():
    # 12/16 KRIC 실측: 신도림→광명 K7001 1050초, 수원→서동탄 S401 870초, 동두천→연천 K952 1140초
    def lim(*names):
        return path_limit_s("01호선", [_cd("01호선", n) for n in names])
    assert lim("신도림", "구로", "가산디지털단지", "독산", "금천구청", "광명") > 1050
    assert lim("수원", "세류", "병점", "서동탄") > 870
    assert lim("동두천", "소요산", "청산", "전곡", "연천") > 1140


def test_realtime_train_no_rules():
    # 12/16 저녁 대조(우이신설 60/61, GTX-A 30/31, 신림선 53/53): 실시간 번호 → KRIC 시간표 번호
    assert [realtime_train_no("우이신설경전철", n) for n in ("1321", "1330", "1932")] == ["1322", "1329", "1931"]
    assert [realtime_train_no("GTX-A", n) for n in ("1187", "1180", "0079")] == ["X6188", "X6179", "X0079"]
    assert [realtime_train_no("신림선", n) for n in ("1238", "1240", "1241", "1245")] == ["S1119", "S1120", "S2121", "S2123"]


def test_realtime_train_no_rules_cover_whole_day():
    # 12/17 아침 대조: 신림선·GTX-A는 아침에 10xx. 시간표 번호대(신림 S1001~S1192·S2001~S2192, GTX-A X6001~X6282·X0001~X0120) 전체로 넓힌다
    assert [realtime_train_no("GTX-A", n) for n in ("1056", "1061", "1065", "1250", "0105")] == ["X6055", "X6062", "X6066", "X6249", "X0105"]
    assert [realtime_train_no("신림선", n) for n in ("1082", "1081", "1078", "1091", "1002", "1001", "1384", "1383")] == [
        "S1041", "S2041", "S1039", "S2046", "S1001", "S2001", "S1192", "S2192"]


def test_realtime_train_no_leaves_others():
    # 규칙이 없는 노선·규칙 밖 번호는 그대로(지금처럼 숫자로 맞춘다)
    assert realtime_train_no("수인분당선", "6056") == "6056" and realtime_train_no("02호선", "2138") == "2138"
    assert realtime_train_no("신림선", "4002") == "4002" and realtime_train_no("GTX-A", "2001") == "2001"


def test_realtime_on_for_rule_lines():
    assert (realtime_name("신림선"), realtime_name("GTX-A")) == ("신림선", "GTX-A")
    assert {k.label for k in KRIC_LINES.values() if k.realtime is None} == {
        "신분당선", "공항철도", "김포골드라인", "인천1호선", "인천2호선", "의정부경전철", "용인에버라인"}
