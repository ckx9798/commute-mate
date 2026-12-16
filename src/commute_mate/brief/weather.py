"""날씨 조회. 지금은 Open-Meteo(키 없음). 기상청 키를 받으면 WeatherSource를 하나 더 만들어 바꿔 끼운다.

바깥으로 나가는 것은 출발역 좌표(소수 둘째 자리)뿐이다. 집 좌표는 쓰지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import httpx

URL = "https://api.open-meteo.com/v1/forecast"
HOURLY = "temperature_2m,apparent_temperature,precipitation_probability"
DAILY = "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"


class WeatherUnavailable(Exception):
    """날씨를 받지 못함(연결·응답·형식). 다음 준비 때 다시 시도한다."""


@dataclass(frozen=True)
class Hour:
    temp: float
    feels: float
    pop: int | None  # 비(눈) 올 확률 %, 없으면 None


@dataclass(frozen=True)
class Forecast:
    code: int  # 하루 대표 WMO 날씨 코드
    tmin: float
    tmax: float
    pop_max: int | None
    hours: dict[int, Hour]  # KST 시(0~23)

    def to_json(self) -> dict:
        return {
            "code": self.code, "tmin": self.tmin, "tmax": self.tmax, "pop_max": self.pop_max,
            "hours": {str(h): [x.temp, x.feels, x.pop] for h, x in self.hours.items()},
        }

    @classmethod
    def from_json(cls, d: dict) -> "Forecast":
        return cls(d["code"], d["tmin"], d["tmax"], d["pop_max"], {int(h): Hour(*v) for h, v in d["hours"].items()})


def _int_or_none(x) -> int | None:
    return None if x is None else int(round(x))


def parse_open_meteo(data: dict) -> Forecast:
    try:
        hourly, daily = data["hourly"], data["daily"]
        hours: dict[int, Hour] = {}
        for i, t in enumerate(hourly["time"]):
            temp, feels = hourly["temperature_2m"][i], hourly["apparent_temperature"][i]
            if temp is None or feels is None:
                continue
            hours[int(t[11:13])] = Hour(float(temp), float(feels), _int_or_none(hourly["precipitation_probability"][i]))
        return Forecast(
            code=int(daily["weather_code"][0]),
            tmin=float(daily["temperature_2m_min"][0]),
            tmax=float(daily["temperature_2m_max"][0]),
            pop_max=_int_or_none(daily["precipitation_probability_max"][0]),
            hours=hours,
        )
    except (KeyError, IndexError, TypeError, ValueError) as e:
        raise ValueError(f"Open-Meteo 응답 형식이 달라요: {e}") from None


_SKY = [
    ((0,), "맑음"), ((1,), "대체로 맑음"), ((2,), "구름 조금"), ((3,), "흐림"), ((45, 48), "안개"),
    (range(51, 58), "이슬비"), (range(61, 68), "비"), (range(71, 78), "눈"), (range(80, 83), "소나기"),
    ((85, 86), "눈"), (range(95, 100), "뇌우"),
]


def sky_ko(code: int) -> str:
    for codes, name in _SKY:
        if code in codes:
            return name
    return "날씨"


class WeatherSource(Protocol):
    async def forecast(self, lat: float, lon: float) -> Forecast: ...


class OpenMeteo:
    def __init__(self, http: httpx.AsyncClient | None = None, timeout: float = 5.0):
        self.http = http or httpx.AsyncClient(timeout=timeout)

    async def forecast(self, lat: float, lon: float) -> Forecast:
        params = {
            "latitude": f"{lat:.2f}", "longitude": f"{lon:.2f}", "timezone": "Asia/Seoul", "forecast_days": "1",
            "hourly": HOURLY, "daily": DAILY,
        }
        try:
            r = await self.http.get(URL, params=params)
            r.raise_for_status()
            return parse_open_meteo(r.json())
        except (httpx.HTTPError, ValueError) as e:
            # httpx 시간 초과는 메시지가 비어 있어서 오류 종류를 함께 남긴다
            raise WeatherUnavailable(f"{type(e).__name__}: {e}" if str(e) else type(e).__name__) from None
