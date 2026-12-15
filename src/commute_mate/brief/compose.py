"""아침 브리핑 메시지 조립(순수 함수). 문구는 설계 문서 §1을 따른다. 노선(🚇) 뉴스 줄은 없다(12/15 사용자 결정)."""

from __future__ import annotations

from datetime import date

from commute_mate.brief.news import News
from commute_mate.brief.weather import Forecast, sky_ko
from commute_mate.clock import hhmm

WEATHER_FAILED = "🌤 날씨를 불러오지 못했어요"
NEWS_FAILED = "📰 뉴스를 불러오지 못했어요"
OFF_BUTTON = [[("내일부터 그만 받기", "bf:off")]]
RAIN_POP = 50  # 출발 시각부터 3시간(h0·h0+1·h0+2) 중 이 % 이상이면 우산
COLD_FEELS = -10
HOT_FEELS = 30
_WEEKDAYS = "월화수목금토일"


def _deg(x: float) -> str:
    return f"{int(round(x)) or 0}°"  # -0 → 0


def hints(f: Forecast, depart_s: int) -> list[str]:
    h0 = depart_s // 3600
    out = []
    pops = [f.hours[h].pop for h in (h0, h0 + 1, h0 + 2) if h in f.hours and f.hours[h].pop is not None]
    if any(p >= RAIN_POP for p in pops):
        out.append("☂️ 우산 챙기세요")
    at = f.hours.get(h0)
    if at is not None and at.feels <= COLD_FEELS:
        out.append("🧤 많이 추워요")
    if at is not None and at.feels >= HOT_FEELS:
        out.append("🥵 많이 더워요")
    return out


def _depart_line(f: Forecast, depart_s: int) -> str | None:
    at = f.hours.get(depart_s // 3600)
    if at is None:
        return None
    return " · ".join([f"출근길 {hhmm(depart_s)} {_deg(at.temp)} (체감 {_deg(at.feels)})", *hints(f, depart_s)])


def compose_brief(day: date, station: str, forecast: Forecast | None, news: News | None, depart_s: int | None) -> str:
    """depart_s: 출근길 줄의 평소 출발 시각. None이면(출근일이 아니거나 이미 나갔을 시각) 출근길 줄을 뺀다."""
    lines = [f"🌅 {day.month}월 {day.day}일 ({_WEEKDAYS[day.weekday()]}) 아침 브리핑", ""]
    if forecast is None:
        lines.append(WEATHER_FAILED)
    else:
        name = station if station.endswith("역") else f"{station}역"
        today = f"{sky_ko(forecast.code)} · 최저 {_deg(forecast.tmin)} / 최고 {_deg(forecast.tmax)}"
        if forecast.pop_max is not None:
            today += f" · 비 올 확률 {forecast.pop_max}%"
        lines += [f"🌤 날씨 · {name}", today]
        if depart_s is not None and (dl := _depart_line(forecast, depart_s)):
            lines.append(dl)
    lines.append("")
    if news is None:
        lines.append(NEWS_FAILED)
    else:
        lines += ["📰 오늘의 뉴스", *(f"· {w}" for w in news.world)]
    return "\n".join(lines)
