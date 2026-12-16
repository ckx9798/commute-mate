import httpx
import pytest

from commute_mate.kric import KricClient, KricUnavailable, kric_code
from commute_mate.seoul.errors import SeoulUnavailable


def mock(body: dict, seen: list | None = None):
    def handler(req):
        if seen is not None:
            seen.append(req)
        return httpx.Response(200, json=body)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_kric_client_parses_body_and_sends_codes():
    seen = []
    ok = KricClient("SECRET", http=mock({"header": {"resultCode": "00"}, "body": [{"trnNo": "K1", "arvTm": "080000", "dptTm": "080030"}]}, seen))
    rows = await ok.station_timetable("KR", "K1", "K226", "8")
    assert rows[0]["trnNo"] == "K1"
    p = seen[0].url.params
    assert seen[0].url.host == "openapi.kric.go.kr" and p["railOprIsttCd"] == "KR" and p["lnCd"] == "K1" and p["stinCd"] == "K226"
    assert p["dayCd"] == "8" and p["format"] == "json"


async def test_kric_no_data_is_empty_list():
    c = KricClient("SECRET", http=mock({"header": {"resultCode": "03", "resultMsg": "데이터가 없습니다."}, "body": None}))
    assert await c.station_timetable("GX", "A", "X111", "8") == []


async def test_kric_error_code_raises_without_key():
    bad = KricClient("SECRET", http=mock({"header": {"resultCode": "30", "resultMsg": "등록되지 않은 서비스키입니다."}}))
    with pytest.raises(KricUnavailable) as e:
        await bad.station_timetable("KR", "K1", "K226", "8")
    assert "SECRET" not in str(e.value) and "30" in str(e.value)
    assert isinstance(e.value, SeoulUnavailable)


async def test_kric_http_error_and_non_json_raise(monkeypatch):
    import commute_mate.kric as kric_mod

    async def no_sleep(_):
        return None

    monkeypatch.setattr(kric_mod.asyncio, "sleep", no_sleep)

    def boom(req):
        raise httpx.ConnectError("down SECRET")

    with pytest.raises(KricUnavailable) as e:
        await KricClient("SECRET", http=httpx.AsyncClient(transport=httpx.MockTransport(boom))).station_timetable("KR", "K1", "K226", "8")
    assert "SECRET" not in str(e.value)
    html = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, text="<html>")))
    with pytest.raises(KricUnavailable):
        await KricClient("SECRET", http=html).station_timetable("KR", "K1", "K226", "8")


def test_kric_code_lookup():
    assert kric_code("1845") == ("KR", "K1", "K209")  # 수인분당 청량리(실데이터 표)
    assert kric_code("0222") is None  # 2호선 강남


async def test_kric_retries_dropped_connection(monkeypatch):
    # KRIC는 연달아 부르면 연결을 끊는다(12/16 실측). 연결 오류는 잠깐 쉬고 두 번까지 다시 부른다
    import commute_mate.kric as kric_mod

    async def no_sleep(_):
        return None

    monkeypatch.setattr(kric_mod.asyncio, "sleep", no_sleep)
    n = {"calls": 0}

    def flaky(req):
        n["calls"] += 1
        if n["calls"] < 3:
            raise httpx.RemoteProtocolError("Server disconnected")
        return httpx.Response(200, json={"header": {"resultCode": "00"}, "body": [{"trnNo": "K1", "arvTm": "080000", "dptTm": "080030"}]})

    c = KricClient("SECRET", http=httpx.AsyncClient(transport=httpx.MockTransport(flaky)))
    assert (await c.station_timetable("KR", "K1", "K226", "8"))[0]["trnNo"] == "K1" and n["calls"] == 3

    n["calls"] = -10  # 계속 끊기면 세 번 시도 후 포기
    with pytest.raises(KricUnavailable):
        await c.station_timetable("KR", "K1", "K226", "8")


async def test_kric_timeout_not_retried_and_breaker_skips_calls(monkeypatch):
    # 최종 리뷰 I1: 타임아웃은 다시 부르지 않고, 실패 뒤 잠깐은 KRIC를 부르지 않는다(엔진 루프가 몇 분씩 막히지 않게)
    import commute_mate.kric as kric_mod

    now = {"t": 1000.0}
    monkeypatch.setattr(kric_mod.time, "monotonic", lambda: now["t"])
    n = {"calls": 0}

    def slow(req):
        n["calls"] += 1
        raise httpx.ReadTimeout("timed out")

    c = KricClient("SECRET", http=httpx.AsyncClient(transport=httpx.MockTransport(slow)))
    with pytest.raises(KricUnavailable):
        await c.station_timetable("KR", "K1", "K226", "8")
    assert n["calls"] == 1
    with pytest.raises(KricUnavailable):
        await c.station_timetable("KR", "K1", "K227", "8")
    assert n["calls"] == 1  # 쉬는 동안은 부르지 않는다
    now["t"] += kric_mod.COOLDOWN_S + 1
    with pytest.raises(KricUnavailable):
        await c.station_timetable("KR", "K1", "K227", "8")
    assert n["calls"] == 2


def test_kric_default_timeout_is_short():
    assert KricClient("k").http.timeout.read == 3.0
