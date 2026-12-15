"""아침 브리핑 메시지 조립: 날씨 줄, 출근길 줄과 힌트, 🚇 줄, 세상 뉴스, 실패 문구."""

from datetime import date

from commute_mate.brief.compose import NO_COMMUTE_NEWS, OFF_BUTTON, CommuteView, compose_brief, hints, pick_commute
from commute_mate.brief.news import CommuteItem, News
from commute_mate.brief.weather import Forecast, Hour

FC = Forecast(0, -3.2, 5.1, 10, {8: Hour(-1.0, -5.4, 0), 9: Hour(0.2, -3.0, 60), 10: Hour(1.0, -2.0, 0), 11: Hour(2.0, -1.0, 90)})
DAY = date(2026, 12, 16)  # 수요일
NEWS = News(("w1", "w2"), (CommuteItem("1호선 감축 운행", ("1호선",)),), True)


def test_compose_commute_day_full():
    text = compose_brief(DAY, "신도림", FC, NEWS, CommuteView(8 * 3600 + 600, "1호선 감축 운행"))
    assert text.splitlines() == [
        "🌅 12월 16일 (수) 아침 브리핑", "",
        "🌤 날씨 · 신도림역", "맑음 · 최저 -3° / 최고 5° · 비 올 확률 10%",
        "출근길 08:10 -1° (체감 -5°) · ☂️ 우산 챙기세요", "🚇 1호선 감축 운행", "",
        "📰 오늘의 뉴스", "· w1", "· w2",
    ]


def test_compose_station_already_ending_with_yeok():
    assert "🌤 날씨 · 서울역" in compose_brief(DAY, "서울역", FC, NEWS, None)


def test_compose_non_commute_day_has_no_commute_lines():
    text = compose_brief(date(2026, 12, 19), "신도림", FC, NEWS, None)
    assert text.splitlines()[0] == "🌅 12월 19일 (토) 아침 브리핑"
    assert "출근길" not in text and "🚇" not in text and "· w1" in text


def test_compose_already_left_drops_depart_line():
    text = compose_brief(DAY, "신도림", FC, NEWS, CommuteView(None, NO_COMMUTE_NEWS))
    assert "출근길 0" not in text and "🚇 출근길 관련 뉴스 없음" in text


def test_compose_no_news_line_when_headlines_only():
    text = compose_brief(DAY, "신도림", FC, News(("w1",), (), False), CommuteView(8 * 3600, None))
    assert "🚇" not in text and "출근길 08:00" in text


def test_compose_failures():
    text = compose_brief(DAY, "신도림", None, None, CommuteView(8 * 3600, None))
    assert text.splitlines() == ["🌅 12월 16일 (수) 아침 브리핑", "", "🌤 날씨를 불러오지 못했어요", "", "📰 뉴스를 불러오지 못했어요"]
    text = compose_brief(DAY, "신도림", None, NEWS, CommuteView(8 * 3600, "1호선 감축 운행"))
    assert "🌤 날씨를 불러오지 못했어요\n🚇 1호선 감축 운행" in text and "출근길 08" not in text


def test_compose_without_pop():
    fc = Forecast(3, 0.4, 2.6, None, {8: Hour(-0.4, -0.2, None), 9: Hour(1, 1, None)})
    text = compose_brief(DAY, "신도림", fc, NEWS, CommuteView(8 * 3600, None))
    assert "흐림 · 최저 0° / 최고 3°" in text and "비 올 확률" not in text
    assert "출근길 08:00 0° (체감 0°)" in text and "☂️" not in text and "-0°" not in text


def test_compose_depart_hour_missing_in_forecast_skips_line():
    fc = Forecast(0, 1, 2, 0, {})
    assert "출근길" not in compose_brief(DAY, "신도림", fc, NEWS, CommuteView(8 * 3600, None))


def test_pick_commute_prefers_own_line_then_all():
    n = News(("w",), (CommuteItem("폭설", ("전체",)), CommuteItem("2호선 지연", ("2호선",))), True)
    assert pick_commute(n, ["2호선"]) == "2호선 지연"
    assert pick_commute(n, ["5호선"]) == "폭설"
    assert pick_commute(News(("w",), (), True), ["5호선"]) == NO_COMMUTE_NEWS
    assert pick_commute(News(("w",), (), False), ["5호선"]) is None
    assert pick_commute(None, ["2호선"]) is None


def test_pick_commute_matches_second_leg_line():
    n = News(("w",), (CommuteItem("신림선 중단", ("신림선",)),), True)
    assert pick_commute(n, ["2호선", "신림선"]) == "신림선 중단"


def test_hints():
    assert hints(FC, 8 * 3600 + 600) == ["☂️ 우산 챙기세요"]  # 08·09·10시 중 09시 60%
    assert hints(FC, 12 * 3600) == []  # 12·13·14시 값 없음
    cold = Forecast(0, -15, -8, 0, {8: Hour(-12, -10, 49)})
    assert hints(cold, 8 * 3600) == ["🧤 많이 추워요"]
    hot = Forecast(0, 25, 33, 0, {8: Hour(28, 30, 0)})
    assert hints(hot, 8 * 3600) == ["🥵 많이 더워요"]
    mild = Forecast(0, 0, 10, 0, {8: Hour(5, -9.9, 49), 9: Hour(6, 29.9, 0)})
    assert hints(mild, 8 * 3600) == []


def test_off_button():
    assert OFF_BUTTON == [[("내일부터 그만 받기", "bf:off")]]
