from commute_mate.domain.lines import KRIC_LINES, line_label, realtime_name, seg_seconds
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


def test_branch_codes_still_excluded_and_line1_letters_excluded():
    rows = [row("01호선", "수원", "P155", "1712"), row("01호선", "부평", "152", "1806"), row("02호선", "신답", "211-4", "0211"), row("수인분당선", "x", "K2-1", "9999")]
    assert [s.name for s in parse_line_stations(rows)] == ["부평"]


def test_unknown_line_with_letter_codes_excluded():
    assert parse_line_stations([row("경의선", "홍대입구", "K314", "1264")]) == []


def test_line_helpers():
    assert line_label("02호선") == "2호선" and line_label("김포도시철도") == "김포골드라인" and line_label("경의선") == "경의중앙선" and line_label("GTX-B") == "GTX-B"
    assert seg_seconds("02호선") == 180 and seg_seconds("공항철도") == 570
    assert realtime_name("01호선") == "1호선" and realtime_name("서해선") == "서해선" and realtime_name("우이신설경전철") is None and realtime_name("공항철도") is None


def test_table_has_thirteen_lines_and_uisinseol_up_is_high():
    assert len(KRIC_LINES) == 13
    assert KRIC_LINES["우이신설경전철"].up_end == "high"
    assert {k for k, v in KRIC_LINES.items() if v.up_end == "high"} == {"우이신설경전철"}
