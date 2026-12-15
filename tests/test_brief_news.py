"""아침 브리핑 뉴스: RSS 헤드라인, GPT 요약 검증, 실패 시 헤드라인 그대로."""

import httpx
import pytest

from commute_mate.brief.news import (
    COMMUTE_FEED,
    WORLD_FEEDS,
    CommuteItem,
    News,
    NewsUnavailable,
    RssNews,
    Titles,
    fallback,
    parse_rss,
    parse_summary,
    summarize,
)


def rss(*titles: str) -> str:
    def item(t):
        tail = t.rpartition(" - ")[2] if " - " in t else ""
        src = f"<source>{tail}</source>" if tail and len(tail) <= 10 else ""  # Google 뉴스 항목처럼 언론사 표시
        return f"<item><title>{t}</title>{src}</item>"

    items = "".join(item(t) for t in titles)
    return f'<?xml version="1.0" encoding="UTF-8"?><rss><channel><title>피드</title>{items}</channel></rss>'


def test_parse_rss_cdata_entities_and_source_suffix():
    xml = (
        '<rss><channel><item><title><![CDATA[파업 &amp; 지연 - 연합뉴스]]></title><source url="x">연합뉴스</source></item>'
        "<item><title> </title></item><item><title>환율 1,400원 돌파 &amp; 증시 하락</title></item></channel></rss>"
    )
    assert parse_rss(xml) == ["파업 & 지연", "환율 1,400원 돌파 & 증시 하락"]


def test_parse_rss_keeps_dash_without_matching_source():
    assert parse_rss(rss("삼성전자 - 애플 특허 분쟁 재점화")) == ["삼성전자 - 애플 특허 분쟁 재점화"]


def test_parse_rss_keeps_dash_inside_long_tail():
    t = "여야 - 예산안 합의 불발로 본회의 연기, 내일 다시 협상하기로 하고 원내대표 회동 예정"
    assert parse_rss(rss(t)) == [t]


def test_parse_rss_bad_xml_raises():
    with pytest.raises(ValueError):
        parse_rss("<rss><item>")


def test_parse_summary_ok_and_drops_bad_commute_items():
    n = parse_summary('{"world": ["a", "b"], "commute": [{"text": "1호선 지연", "lines": ["1호선"]}, {"text": 3}, {"lines": []}]}')
    assert n.world == ("a", "b") and n.commute == (CommuteItem("1호선 지연", ("1호선",)),) and n.summarized


def test_parse_summary_accepts_fenced_json():
    assert parse_summary('설명\n```json\n{"world": ["a"], "commute": []}\n```').world == ("a",)


def test_parse_summary_rejects_bad():
    assert parse_summary("없음") is None
    assert parse_summary('{"world": []}') is None
    assert parse_summary('{"world": ["a", "b", "c", "d", "e", "f"]}') is None
    assert parse_summary('{"world": ["a", 3]}') is None
    assert parse_summary('{"world": ["a", " "]}') is None
    assert parse_summary("[1, 2]") is None


def test_parse_summary_caps_commute_at_three():
    items = ", ".join(f'{{"text": "c{i}", "lines": ["전체"]}}' for i in range(5))
    assert len(parse_summary('{"world": ["a"], "commute": [' + items + "]}").commute) == 3


def test_parse_summary_cuts_long_line_and_markup():
    n = parse_summary('{"world": ["**' + "가" * 70 + '**"], "commute": [{"text": "`2호선` 지연", "lines": [" 2호선 "]}]}')
    assert len(n.world[0]) == 60 and n.world[0].endswith("…") and "*" not in n.world[0]
    assert n.commute[0] == CommuteItem("2호선 지연", ("2호선",))


async def test_summarize_passes_titles_as_data_and_survives_errors():
    seen = []

    async def ok(msgs):
        seen.append(msgs)
        return '{"world": ["a"], "commute": []}'

    assert (await summarize(ok, Titles(("t1",), ("c1",)))).world == ("a",)
    assert seen[0][0]["role"] == "system" and "t1" in seen[0][-1]["content"] and "c1" in seen[0][-1]["content"]

    async def boom(msgs):
        raise RuntimeError("down")

    assert await summarize(boom, Titles(("t1",), ())) is None

    async def junk(msgs):
        return "모르겠어요"

    assert await summarize(junk, Titles(("t1",), ())) is None


def test_fallback_uses_first_five_headlines():
    n = fallback(Titles(tuple(f"t{i}" for i in range(8)), ("c",)))
    assert n.world == ("t0", "t1", "t2", "t3", "t4") and n.commute == () and not n.summarized
    assert len(fallback(Titles(("가" * 80,), ())).world[0]) == 60


def test_news_and_titles_json_roundtrip():
    n = News(("a",), (CommuteItem("c", ("1호선", "전체")),), True)
    assert News.from_json(n.to_json()) == n
    t = Titles(("a", "b"), ("c",))
    assert Titles.from_json(t.to_json()) == t


def test_feed_urls():
    assert WORLD_FEEDS[0].startswith("https://news.google.com/rss?") and "yna.co.kr" in WORLD_FEEDS[1]
    q = httpx.URL(COMMUTE_FEED).params["q"]
    assert "지하철" in q and "파업" in q and "when:1d" in q


def transport(responses: dict[str, httpx.Response | Exception]):
    def handler(req):
        for key, resp in responses.items():
            if key in str(req.url):
                if isinstance(resp, Exception):
                    raise resp
                return resp
        return httpx.Response(404)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_rss_news_skips_failed_feed_and_dedups():
    http = transport({
        "news.google.com/rss/search": httpx.Response(200, text=rss("2호선 지연 - 뉴스1", "파업 예고 - KBS")),
        "news.google.com/rss?": httpx.Response(200, text=rss("A - 한겨레", "B - 조선일보", "A - 중앙일보")),
        "yna.co.kr": httpx.Response(500),
    })
    t = await RssNews(http=http).titles()
    assert t.world == ("A", "B") and t.commute == ("2호선 지연", "파업 예고")


async def test_rss_news_caps_counts():
    http = transport({
        "news.google.com/rss/search": httpx.Response(200, text=rss(*(f"c{i}" for i in range(30)))),
        "news.google.com/rss?": httpx.Response(200, text=rss(*(f"g{i}" for i in range(25)))),
        "yna.co.kr": httpx.Response(200, text=rss(*(f"y{i}" for i in range(25)))),
    })
    t = await RssNews(http=http).titles()
    assert len(t.world) == 30 and len(t.commute) == 15


async def test_rss_news_all_failed_raises():
    http = transport({"news.google.com": httpx.ConnectError("down"), "yna.co.kr": httpx.Response(200, text="<rss")})
    with pytest.raises(NewsUnavailable):
        await RssNews(http=http).titles()


async def test_rss_news_too_big_feed_fails_that_feed():
    big = rss(*(["x" * 100] * 30000))
    http = transport({
        "news.google.com/rss/search": httpx.Response(200, text=rss("c")),
        "news.google.com/rss?": httpx.Response(200, text=big),
        "yna.co.kr": httpx.Response(200, text=rss("y")),
    })
    t = await RssNews(http=http).titles()
    assert t.world == ("y",)


async def test_rss_news_world_feeds_failed_raises_even_with_commute():
    http = transport({
        "news.google.com/rss/search": httpx.Response(200, text=rss("2호선 지연")),
        "news.google.com/rss?": httpx.Response(500),
        "yna.co.kr": httpx.Response(500),
    })
    with pytest.raises(NewsUnavailable):
        await RssNews(http=http).titles()
