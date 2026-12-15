"""아침 브리핑 메시지 조립(순수 함수). 문구는 설계 문서 §1을 따른다."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Sequence

from commute_mate.brief.news import News
from commute_mate.brief.weather import Forecast, sky_ko
from commute_mate.clock import hhmm

NO_COMMUTE_NEWS = "출근길 관련 뉴스 없음"
WEATHER_FAILED = "🌤 날씨를 불러오지 못했어요"
NEWS_FAILED = "📰 뉴스를 불러오지 못했어요"
OFF_BUTTON = [[("내일부터 그만 받기", "bf:off")]]
RAIN_POP = 50  # 출발 시각부터 3시간(h0·h0+1·h0+2) 중 이 % 이상이면 우산
COLD_FEELS = -10
HOT_FEELS = 30
_WEEKDAYS = "월화수목금토일"


@dataclass(frozen=True)
class CommuteView:
    """출근일에만 있다. depart_s None: 평소 출발 시각이 이미 지나 출근길 줄을 뺀다. news_line None: 🚇 줄을 뺀다."""

    depart_s: int | None
    news_line: str | None


def _deg(x: float) -> str:
    return f"{int(round(x)) or 0}°"  # -0 → 0


def pick_commute(news: News | None, lines: Sequence[str]) -> str | None:
    """그 사람 노선의 출근길 뉴스 → '전체' 뉴스 → '없음'. 요약이 아니면(헤드라인 그대로) None: 🚇 줄을 뺀다."""
    if news is None or not news.summarized:
        return None
    mine = set(lines)
    for item in news.commute:
        if mine & set(item.lines):
            return item.text
    for item in news.commute:
        if "전체" in item.lines:
            return item.text
    return NO_COMMUTE_NEWS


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


def compose_brief(day: date, station: str, forecast: Forecast | None, news: News | None, commute: CommuteView | None) -> str:
    lines = [f"🌅 {day.month}월 {day.day}일 ({_WEEKDAYS[day.weekday()]}) 아침 브리핑", ""]
    if forecast is None:
        lines.append(WEATHER_FAILED)
    else:
        name = station if station.endswith("역") else f"{station}역"
        today = f"{sky_ko(forecast.code)} · 최저 {_deg(forecast.tmin)} / 최고 {_deg(forecast.tmax)}"
        if forecast.pop_max is not None:
            today += f" · 비 올 확률 {forecast.pop_max}%"
        lines += [f"🌤 날씨 · {name}", today]
        if commute is not None and commute.depart_s is not None and (dl := _depart_line(forecast, commute.depart_s)):
            lines.append(dl)
    if commute is not None and commute.news_line is not None:
        lines.append(f"🚇 {commute.news_line}")
    lines.append("")
    if news is None:
        lines.append(NEWS_FAILED)
    else:
        lines += ["📰 오늘의 뉴스", *(f"· {w}" for w in news.world)]
    return "\n".join(lines)
