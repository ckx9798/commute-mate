"""아침 브리핑 날씨: Open-Meteo 응답 해석, 요청 모양, 실패."""

import json

import httpx
import pytest

from commute_mate.brief.weather import Forecast, Hour, OpenMeteo, WeatherUnavailable, parse_open_meteo, sky_ko


def sample(pop=True) -> dict:
    temps = [-3.0 + i * 0.25 for i in range(24)]
    temps[8] = -1.0
    feels = [t - 4 for t in temps]
    feels[8] = -5.4
    pops = [0] * 24
    pops[9] = 60
    return {
        "hourly": {
            "time": [f"2026-12-16T{h:02d}:00" for h in range(24)],
            "temperature_2m": temps,
            "apparent_temperature": feels,
            "precipitation_probability": pops if pop else [None] * 24,
        },
        "daily": {
            "time": ["2026-12-16"],
            "weather_code": [0],
            "temperature_2m_max": [5.1],
            "temperature_2m_min": [-3.2],
            "precipitation_probability_max": [10 if pop else None],
        },
    }


def test_parse_open_meteo():
    f = parse_open_meteo(sample())
    assert f.code == 0 and f.tmin == -3.2 and f.tmax == 5.1 and f.pop_max == 10
    assert f.hours[8] == Hour(temp=-1.0, feels=-5.4, pop=0)
    assert f.hours[9].pop == 60 and len(f.hours) == 24


def test_parse_open_meteo_null_pop():
    f = parse_open_meteo(sample(pop=False))
    assert f.pop_max is None and f.hours[8].pop is None


def test_parse_open_meteo_missing_fields():
    with pytest.raises(ValueError):
        parse_open_meteo({"hourly": {}})


def test_forecast_json_roundtrip():
    f = parse_open_meteo(sample())
    assert Forecast.from_json(json.loads(json.dumps(f.to_json()))) == f


def test_sky_ko():
    assert sky_ko(0) == "맑음" and sky_ko(3) == "흐림" and sky_ko(63) == "비" and sky_ko(75) == "눈"
    assert sky_ko(95) == "뇌우" and sky_ko(1234) == "날씨"


async def test_open_meteo_rounds_coords_and_wraps_errors():
    seen = []

    def ok(req):
        seen.append(req)
        return httpx.Response(200, json=sample())

    f = await OpenMeteo(http=httpx.AsyncClient(transport=httpx.MockTransport(ok))).forecast(37.61234, 127.04321)
    assert f.tmax == 5.1
    p = seen[0].url.params
    assert seen[0].url.host == "api.open-meteo.com" and p["latitude"] == "37.61" and p["longitude"] == "127.04"
    assert p["timezone"] == "Asia/Seoul" and p["forecast_days"] == "1"
    assert "precipitation_probability" in p["hourly"] and "temperature_2m_min" in p["daily"]

    bad = OpenMeteo(http=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    with pytest.raises(WeatherUnavailable):
        await bad.forecast(37.6, 127.0)
    junk = OpenMeteo(http=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"x": 1}))))
    with pytest.raises(WeatherUnavailable):
        await junk.forecast(37.6, 127.0)

    def boom(req):
        raise httpx.ConnectError("down")

    with pytest.raises(WeatherUnavailable):
        await OpenMeteo(http=httpx.AsyncClient(transport=httpx.MockTransport(boom))).forecast(37.6, 127.0)


async def test_open_meteo_error_names_the_exception_type():
    # httpx 시간 초과는 메시지가 비어 있어 로그에 이유가 안 남았다(12/16 06:45 "날씨 실패(2642): ")
    def timeout(req):
        raise httpx.ReadTimeout("")

    with pytest.raises(WeatherUnavailable) as e:
        await OpenMeteo(http=httpx.AsyncClient(transport=httpx.MockTransport(timeout))).forecast(37.6, 127.0)
    assert str(e.value) == "ReadTimeout"

    def down(req):
        raise httpx.ConnectError("down")

    with pytest.raises(WeatherUnavailable) as e:
        await OpenMeteo(http=httpx.AsyncClient(transport=httpx.MockTransport(down))).forecast(37.6, 127.0)
    assert str(e.value) == "ConnectError: down"
