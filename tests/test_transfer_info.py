from commute_mate.domain.stations import Station
from commute_mate.transfer_info import ahead_names, fast_transfer, transfer_seconds

L6 = [Station(str(2611 + i), n, str(611 + i), "06호선") for i, n in enumerate(
    ["응암", "역촌", "불광", "독바위", "연신내", "구산", "새절", "증산", "디지털미디어시티", "월드컵경기장", "마포구청", "망원", "합정",
     "상수", "광흥창", "대흥", "공덕", "효창공원앞", "삼각지", "녹사평", "이태원", "한강진", "버티고개", "약수", "청구", "신당",
     "동묘앞", "창신", "보문", "안암", "고려대", "월곡", "상월곡", "돌곶이", "석계", "태릉입구", "화랑대", "봉화산", "신내"])]


def test_transfer_seconds_gongdeok_6_to_5():
    assert transfer_seconds("06호선", "공덕", "05호선") == 121


def test_transfer_seconds_unknown_pair_is_none():
    assert transfer_seconds("09호선", "여의도", "05호선") is None  # 9호선은 이 데이터에 없음


def test_ahead_names_toward_eungam():
    a = ahead_names(L6, "2642", "2641", "2627", loop=False)  # 월곡→고려대 방향, 공덕부터 앞쪽
    assert a[:2] == ["대흥", "광흥창"] and a[-1] == "응암" and "봉화산" not in a


def test_ahead_names_unknown_station_is_empty():
    assert ahead_names(L6, "2642", "2641", "9999", loop=False) == []


def test_fast_transfer_toward_eungam():
    a = ahead_names(L6, "2642", "2641", "2627", loop=False)
    assert fast_transfer("06호선", "공덕", a, "05호선", "마포") == "1-1"


def test_fast_transfer_other_direction():
    a = ahead_names(L6, "2626", "2627", "2627", loop=False)  # 대흥→공덕(봉화산 방면)
    assert fast_transfer("06호선", "공덕", a, "05호선", "마포") == "8-4"


def test_names_with_parentheses_match():
    a = ahead_names(L6, "2642", "2641", "2627", loop=False)
    assert fast_transfer("6호선", "공덕역", a, "5호선", "마포") == "1-1"  # 데이터의 '봉화산(서울의료원)'·API의 '봉화산' 모두 맞춤


def test_fast_transfer_loop_picks_nearest_ahead():
    # 데이터: 2호선 시청, 종착역명 '충정로(경기대입구)' → 10-4, '을지로3가' → 1-1 (1호선 서울역 방면)
    ahead = ["충정로", "아현", "이대", "신촌"]  # 충정로 방향
    assert fast_transfer("02호선", "시청", ahead, "01호선", "서울역") == "10-4"


def test_ahead_names_loop_is_half_circle():
    ring = [Station(str(i), f"역{i}", str(i), "02호선") for i in range(10)]
    assert ahead_names(ring, "0", "1", "8", loop=True) == ["역9", "역0", "역1", "역2", "역3"]


def test_fast_transfer_none_when_no_row():
    assert fast_transfer("02호선", "신림", ["봉천", "서울대입구"], "신림선", "당곡") is None


def test_new_line_names_map_to_transfer_data_names():
    # 서울시 LINE_NUM(김포도시철도, 신분당선)을 환승 자료의 이름(김포골드라인, 신분당)으로 맞춘다
    assert transfer_seconds("05호선", "김포공항", "김포도시철도") is not None
    assert transfer_seconds("02호선", "강남", "신분당선") is not None


def test_spur_transfer_reads_as_line2():
    # 자료의 (2호선, 성수, 2호선) 00:19 + 버퍼 60초
    assert transfer_seconds("02호선", "성수", "02호선 성수지선") == 19 + 60
    assert transfer_seconds("02호선 신정지선", "신도림", "02호선") == 68 + 60
