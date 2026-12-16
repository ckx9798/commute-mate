import json
from pathlib import Path

from commute_mate.domain.stations import Station, find_station, neighbors, parse_line_stations, parse_station_coords, path_between

FIX = Path(__file__).parent / "fixtures"


def line2():
    # 2호선 본선 201(시청)~243(충정로) 순환. 이름은 테스트용으로 일부만 실제 이름
    names = {234: "신도림", 233: "대림", 222: "강남", 235: "문래", 201: "시청", 243: "충정로", 202: "을지로입구"}
    return [Station(f"0{fr}", names.get(fr, f"역{fr}"), str(fr), "02호선") for fr in range(201, 244)]


def test_parse_line_stations_keeps_main_line_sorted():
    rows = json.loads((FIX / "line.json").read_text())["SearchSTNBySubwayLineInfo"]["row"]
    rows = rows + [{"STATION_CD": "0244", "STATION_NM": "용답", "LINE_NUM": "02호선", "FR_CODE": "211-1"}]
    st = [s for s in parse_line_stations(rows) if s.line == "02호선"]
    assert [s.fr for s in st] == sorted(s.fr for s in st)
    assert all("-" not in s.fr for s in st)
    assert [(s.name, s.line) for s in parse_line_stations(rows) if s.cd == "0244"] == [("용답", "02호선 성수지선")]  # 2단계: 지선은 별도 노선


def test_neighbors_on_loop_wrap_around():
    st = line2()
    prev_, next_ = neighbors(st, "0201", loop=True)
    assert {prev_.name, next_.name} == {"충정로", "을지로입구"}


def test_path_follows_chosen_direction_on_loop():
    st = line2()
    p = path_between(st, board_cd="0234", next_cd="0233", alight_cd="0222", loop=True)
    assert [s.name for s in p][:2] == ["신도림", "대림"] and p[-1].name == "강남"
    assert len(p) == 13


def test_path_wraps_through_line_end_on_loop():
    st = line2()
    p = path_between(st, board_cd="0202", next_cd="0201", alight_cd="0243", loop=True)
    assert [s.fr for s in p] == ["202", "201", "243"]


def test_path_wrong_direction_on_non_loop_is_none():
    st = [Station(f"0{i}", f"s{i}", str(i), "05호선") for i in range(1, 10)]
    assert path_between(st, board_cd="05", next_cd="06", alight_cd="03", loop=False) is None


def test_next_must_be_adjacent():
    st = line2()
    assert path_between(st, board_cd="0234", next_cd="0222", alight_cd="0222", loop=True) is None


def test_find_station_strips_suffix():
    st = line2()
    assert find_station(st, "신도림역").name == "신도림"
    assert find_station(st, " 강남 ").name == "강남"
    assert find_station(st, "없는역") is None


# ---- 환승: 갈아탄 역에서 하차역으로 가는 방향 ----

def test_direction_to_on_straight_line_follows_station_order():
    from commute_mate.domain.stations import direction_to

    line5 = [Station(f"2{fr}", n, str(fr), "05호선") for fr, n in [(526, "여의도"), (527, "여의나루"), (528, "마포"), (529, "공덕"), (530, "애오개")]]
    assert direction_to(line5, "2529", "2526", loop=False).name == "마포"
    assert direction_to(line5, "2526", "2529", loop=False).name == "여의나루"
    assert direction_to(line5, "2529", "2529", loop=False) is None


def test_direction_to_on_loop_takes_shorter_way():
    from commute_mate.domain.stations import direction_to

    st = line2()
    assert direction_to(st, "0234", "0230", loop=True).fr == "233"  # 신도림 → 신림: 4정거장 쪽
    assert direction_to(st, "0202", "0242", loop=True).fr == "201"  # 을지로입구 → 242: 순환을 넘는 쪽이 짧다


def test_parse_station_coords_by_code():
    rows = [
        {"BLDN_ID": "2642", "BLDN_NM": "월곡(동덕여대)", "ROUTE": "6호선", "LAT": "37.601948", "LOT": "127.041518"},
        {"BLDN_ID": "9999", "BLDN_NM": "좌표없음", "ROUTE": "?", "LAT": "", "LOT": None},
        {"BLDN_NM": "코드없음", "LAT": "37.5", "LOT": "127.0"},
    ]
    assert parse_station_coords(rows) == {"2642": (37.601948, 127.041518)}
