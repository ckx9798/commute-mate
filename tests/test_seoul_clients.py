import json
from pathlib import Path

import httpx
import pytest

from commute_mate.seoul.client import SeoulClient, mask
from commute_mate.seoul.errors import SeoulUnavailable

FIX = Path(__file__).parent / "fixtures"
GK, RK = "GENERALKEY123", "REALTIMEKEY456"


def client(handler):
    return SeoulClient(GK, RK, http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def test_positions_parsed():
    body = json.loads((FIX / "position.json").read_text())
    c = client(lambda req: httpx.Response(200, json=body))
    rows = await c.fetch("2호선")
    assert len(rows) == 5 and rows[0]["trainNo"] == "2138"


async def test_positions_paginates_when_total_exceeds_page():
    calls = []

    def h(req):
        calls.append(str(req.url))
        start = int(str(req.url).split("/realtimePosition/")[1].split("/")[0])
        rows = [{"trainNo": str(start + i)} for i in range(300 if start == 0 else 20)]
        return httpx.Response(200, json={"errorMessage": {"code": "INFO-000", "total": 320}, "realtimePositionList": rows})

    rows = await client(h).fetch("2호선")
    assert len(rows) == 320 and len(calls) == 2


async def test_flat_error_shape_becomes_unavailable():
    c = client(lambda req: httpx.Response(200, json={"status": 500, "code": "ERROR-336", "message": "x"}))
    with pytest.raises(SeoulUnavailable, match="ERROR-336"):
        await c.fetch("2호선")


async def test_no_data_code_is_empty_list():
    c = client(lambda req: httpx.Response(200, json={"status": 200, "code": "INFO-200", "message": "해당하는 데이터가 없습니다."}))
    assert await c.fetch("2호선") == []


async def test_timeout_is_unavailable_and_key_masked():
    def h(req):
        raise httpx.ConnectTimeout(f"timeout for {req.url}")

    with pytest.raises(SeoulUnavailable) as ei:
        await client(h).fetch("2호선")
    assert RK not in str(ei.value)


async def test_timetable_rows_and_result_code():
    body = json.loads((FIX / "timetable.json").read_text())
    seen = []

    def h(req):
        seen.append(str(req.url))
        return httpx.Response(200, json=body)

    rows = await client(h).station_timetable("0234", 1, 1)
    assert len(rows) == 5 and "/SearchSTNTimeTableByIDService/1/1000/0234/1/1/" in seen[0] and GK in seen[0]


async def test_general_api_error_code():
    c = client(lambda req: httpx.Response(200, json={"RESULT": {"CODE": "ERROR-500", "MESSAGE": "서버 오류"}}))
    with pytest.raises(SeoulUnavailable, match="ERROR-500"):
        await c.station_timetable("0234", 1, 1)


async def test_line_stations_and_find():
    line = json.loads((FIX / "line.json").read_text())
    info = json.loads((FIX / "stninfo.json").read_text())

    def h(req):
        return httpx.Response(200, json=line if "SearchSTNBySubwayLineInfo" in str(req.url) else info)

    c = client(h)
    assert len(await c.line_stations("02호선")) == 5
    assert {r["LINE_NUM"] for r in await c.find_station("신도림")} == {"01호선", "02호선"}


def test_mask():
    assert mask(f"http://x/{GK}/json", [GK, RK]) == "http://x/***/json"


async def test_xml_error_body_code_extracted():
    xml = "<RESULT><CODE>ERROR-335</CODE><MESSAGE>샘플은 5건까지</MESSAGE></RESULT>"
    c = client(lambda req: httpx.Response(200, text=xml))
    with pytest.raises(SeoulUnavailable, match="ERROR-335"):
        await c.find_station("신도림")


async def test_station_coords_reads_station_master():
    urls = []
    rows = [{"BLDN_ID": "2642", "BLDN_NM": "월곡(동덕여대)", "ROUTE": "6호선", "LAT": "37.601948", "LOT": "127.041518"}]

    def h(req):
        urls.append(str(req.url))
        return httpx.Response(200, json={"subwayStationMaster": {"list_total_count": 1, "RESULT": {"CODE": "INFO-000"}, "row": rows}})

    assert await client(h).station_coords() == rows
    assert urls[0].endswith(f"/{GK}/json/subwayStationMaster/1/1000/")
