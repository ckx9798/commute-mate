"""아침 브리핑 메시지 조립: 날씨 줄, 출근길 줄과 힌트, 세상 뉴스, 실패 문구. 노선(🚇) 뉴스 줄은 없다(12/15 사용자 결정)."""

from datetime import date

from commute_mate.brief.compose import OFF_BUTTON, compose_brief, hints
from commute_mate.brief.news import News
from commute_mate.brief.weather import Forecast, Hour

FC = Forecast(0, -3.2, 5.1, 10, {8: Hour(-1.0, -5.4, 0), 9: Hour(0.2, -3.0, 60), 10: Hour(1.0, -2.0, 0), 11: Hour(2.0, -1.0, 90)})
DAY = date(2026, 12, 16)  # 수요일
NEWS = News(("w1", "w2"), True)


def test_compose_commute_day_full():
    text = compose_brief(DAY, "신도림", FC, NEWS, 8 * 3600 + 600)
    assert text.splitlines() == [
        "🌅 12월 16일 (수) 아침 브리핑", "",
        "🌤 날씨 · 신도림역", "맑음 · 최저 -3° / 최고 5° · 비 올 확률 10%",
        "출근길 08:10 -1° (체감 -5°) · ☂️ 우산 챙기세요", "",
        "📰 오늘의 뉴스", "· w1", "· w2",
    ]
    assert "🚇" not in text


def test_compose_station_already_ending_with_yeok():
    assert "🌤 날씨 · 서울역" in compose_brief(DAY, "서울역", FC, NEWS, None)


def test_compose_without_depart_has_no_depart_line():
    text = compose_brief(date(2026, 12, 19), "신도림", FC, NEWS, None)  # 토요일, 또는 이미 나간 시각
    assert text.splitlines()[0] == "🌅 12월 19일 (토) 아침 브리핑"
    assert "출근길" not in text and "· w1" in text


def test_compose_failures():
    text = compose_brief(DAY, "신도림", None, None, 8 * 3600)
    assert text.splitlines() == ["🌅 12월 16일 (수) 아침 브리핑", "", "🌤 날씨를 불러오지 못했어요", "", "📰 뉴스를 불러오지 못했어요"]


def test_compose_headlines_only_news_looks_the_same():
    assert "· t0" in compose_brief(DAY, "신도림", FC, News(("t0",), False), 8 * 3600)


def test_compose_without_pop():
    fc = Forecast(3, 0.4, 2.6, None, {8: Hour(-0.4, -0.2, None), 9: Hour(1, 1, None)})
    text = compose_brief(DAY, "신도림", fc, NEWS, 8 * 3600)
    assert "흐림 · 최저 0° / 최고 3°" in text and "비 올 확률" not in text
    assert "출근길 08:00 0° (체감 0°)" in text and "☂️" not in text and "-0°" not in text


def test_compose_depart_hour_missing_in_forecast_skips_line():
    assert "출근길" not in compose_brief(DAY, "신도림", Forecast(0, 1, 2, 0, {}), NEWS, 8 * 3600)


def test_hints():
    assert hints(FC, 8 * 3600 + 600) == ["☂️ 우산 챙기세요"]  # 08·09·10시 중 09시 60%
    assert hints(FC, 12 * 3600) == []  # 12·13·14시 값 없음
    assert hints(Forecast(0, -15, -8, 0, {8: Hour(-12, -10, 49)}), 8 * 3600) == ["🧤 많이 추워요"]
    assert hints(Forecast(0, 25, 33, 0, {8: Hour(28, 30, 0)}), 8 * 3600) == ["🥵 많이 더워요"]
    assert hints(Forecast(0, 0, 10, 0, {8: Hour(5, -9.9, 49), 9: Hour(6, 29.9, 0)}), 8 * 3600) == []


def test_off_button():
    assert OFF_BUTTON == [[("내일부터 그만 받기", "bf:off")]]
