"""아침 브리핑 뉴스: RSS 헤드라인(세상 뉴스), GPT 요약 검증, 실패 시 헤드라인 그대로. 노선(출근길) 뉴스는 없다(12/15 사용자 결정)."""

import httpx
import pytest

from commute_mate.brief.news import WORLD_FEEDS, News, NewsUnavailable, RssNews, Titles, fallback, parse_rss, parse_summary, summarize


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


def test_parse_summary_ok_and_ignores_other_keys():
    assert parse_summary('{"world": ["a", "b"], "commute": [{"text": "x", "lines": ["1호선"]}]}') == News(("a", "b"), True)


def test_parse_summary_accepts_fenced_json():
    assert parse_summary('설명\n```json\n{"world": ["a"]}\n```').world == ("a",)


def test_parse_summary_rejects_bad():
    assert parse_summary("없음") is None
    assert parse_summary('{"world": []}') is None
    assert parse_summary('{"world": ["a", "b", "c", "d", "e", "f"]}') is None
    assert parse_summary('{"world": ["a", 3]}') is None
    assert parse_summary('{"world": ["a", " "]}') is None
    assert parse_summary("[1, 2]") is None


def test_parse_summary_cuts_long_line_and_markup():
    n = parse_summary('{"world": ["**' + "가" * 70 + '**", "`b`"]}')
    assert len(n.world[0]) == 60 and n.world[0].endswith("…") and "*" not in n.world[0] and n.world[1] == "b"


async def test_summarize_passes_titles_as_data_and_survives_errors():
    seen = []

    async def ok(msgs):
        seen.append(msgs)
        return '{"world": ["a"]}'

    assert (await summarize(ok, Titles(("t1", "t2")))).world == ("a",)
    system, user = seen[0][0]["content"], seen[0][-1]["content"]
    assert seen[0][0]["role"] == "system" and "t1" in user and "t2" in user
    assert "commute" not in system and "지하철" not in user

    async def boom(msgs):
        raise RuntimeError("down")

    assert await summarize(boom, Titles(("t1",))) is None

    async def junk(msgs):
        return "모르겠어요"

    assert await summarize(junk, Titles(("t1",))) is None


def test_fallback_uses_first_five_headlines():
    assert fallback(Titles(tuple(f"t{i}" for i in range(8)))) == News(("t0", "t1", "t2", "t3", "t4"), False)
    assert len(fallback(Titles(("가" * 80,))).world[0]) == 60


def test_fallback_prefers_ranked_top_over_interleaved_list():
    # 섞은 목록에는 연합뉴스 최신(시간순) 지역 소식이 끼므로, GPT가 실패한 날은 Google 주요 뉴스 순위를 쓴다(12/15 시뮬)
    t = Titles(("g0", "y0", "g1", "y1", "g2", "y2"), ("g0", "g1", "g2", "g3", "g4"))
    assert fallback(t) == News(("g0", "g1", "g2", "g3", "g4"), False)


def test_news_and_titles_json_roundtrip():
    n = News(("a",), True)
    assert News.from_json(n.to_json()) == n
    t = Titles(("a", "b"), ("a",))
    assert Titles.from_json(t.to_json()) == t


def test_titles_from_old_cache_without_top_falls_back_to_world():
    t = Titles.from_json({"world": ["a", "b"]})  # 배포 전 버전이 같은 날 남긴 캐시
    assert t.top == () and fallback(t).world == ("a", "b")


def test_only_world_feeds():
    assert WORLD_FEEDS == ("https://news.google.com/rss?hl=ko&gl=KR&ceid=KR:ko", "https://www.yna.co.kr/rss/news.xml")


def transport(responses: dict[str, httpx.Response | Exception], seen: list | None = None):
    def handler(req):
        if seen is not None:
            seen.append(str(req.url))
        for key, resp in responses.items():
            if key in str(req.url):
                if isinstance(resp, Exception):
                    raise resp
                return resp
        return httpx.Response(404)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_rss_news_skips_failed_feed_and_dedups():
    seen = []
    http = transport({
        "news.google.com": httpx.Response(200, text=rss("A - 한겨레", "B - 조선일보", "A - 중앙일보")),
        "yna.co.kr": httpx.Response(500),
    }, seen)
    t = await RssNews(http=http).titles()
    assert t == Titles(("A", "B"), ("A", "B"))
    assert len(seen) == 2 and not any("rss/search" in u for u in seen)


async def test_rss_news_caps_count():
    http = transport({
        "news.google.com": httpx.Response(200, text=rss(*(f"g{i}" for i in range(25)))),
        "yna.co.kr": httpx.Response(200, text=rss(*(f"y{i}" for i in range(25)))),
    })
    world = (await RssNews(http=http).titles()).world
    assert len(world) == 30 and world[:4] == ("g0", "y0", "g1", "y1")  # 두 피드를 번갈아 섞는다
    assert sum(t.startswith("g") for t in world) == 15 and sum(t.startswith("y") for t in world) == 15


async def test_rss_news_top_is_google_ranked_first_five():
    http = transport({
        "news.google.com": httpx.Response(200, text=rss(*(f"g{i}" for i in range(10)))),
        "yna.co.kr": httpx.Response(200, text=rss(*(f"y{i}" for i in range(10)))),
    })
    t = await RssNews(http=http).titles()
    assert t.top == ("g0", "g1", "g2", "g3", "g4")
    assert t.world[:4] == ("g0", "y0", "g1", "y1")  # GPT에는 그대로 섞은 목록


async def test_rss_news_top_uses_yonhap_when_google_fails():
    http = transport({
        "news.google.com": httpx.ConnectError("down"),
        "yna.co.kr": httpx.Response(200, text=rss(*(f"y{i}" for i in range(10)))),
    })
    assert (await RssNews(http=http).titles()).top == ("y0", "y1", "y2", "y3", "y4")


async def test_rss_news_interleave_fills_from_longer_feed():
    http = transport({
        "news.google.com": httpx.Response(200, text=rss("g0", "g1")),
        "yna.co.kr": httpx.Response(200, text=rss(*(f"y{i}" for i in range(40)))),
    })
    world = (await RssNews(http=http).titles()).world
    assert world[:5] == ("g0", "y0", "g1", "y1", "y2") and len(world) == 30


async def test_rss_news_all_failed_raises():
    http = transport({"news.google.com": httpx.ConnectError("down"), "yna.co.kr": httpx.Response(200, text="<rss")})
    with pytest.raises(NewsUnavailable):
        await RssNews(http=http).titles()


async def test_rss_news_too_big_feed_fails_that_feed():
    big = rss(*(["x" * 100] * 30000))
    http = transport({
        "news.google.com": httpx.Response(200, text=big),
        "yna.co.kr": httpx.Response(200, text=rss("y")),
    })
    assert (await RssNews(http=http).titles()).world == ("y",)
