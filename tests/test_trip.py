"""일회용 경로 안내(12/21): 경로 만들기, 일회용 세션 안내, 시작, 지금 세션 고르기."""

from commute_mate import messages as M
from commute_mate.domain.onboarding import UPDN_FOR_INOUT
from commute_mate.domain.stations import Station
from commute_mate.transfer_info import transfer_seconds
from commute_mate.trip import TripPlanner
from tests.test_engine import LINE, LINE_SL, FakeDirectory

LINE_SL2 = [Station(s.cd, "구로디지털단지" if s.cd == "4403" else s.name, s.fr, s.line) for s in LINE_SL]  # 환승역 후보가 둘
LINE7 = [Station(f"27{n}", name, str(n), "07호선") for n, name in ((50, "가산"), (51, "철산"), (52, "광명사거리"))]  # 이어지는 역 없음


class TripDirectory(FakeDirectory):
    """2호선 + 신림선(+ 7호선 조각). find는 모든 노선에서 찾는다(신림은 2호선·신림선 둘 다)."""

    def __init__(self, sl=LINE_SL):
        self.sl, self.inout_none, self.trains = sl, False, True

    async def find(self, name):
        q = name.strip().removesuffix("역")
        return [s for s in LINE + self.sl + LINE7 if s.name == q]

    async def stations(self, line):
        return {"신림선": self.sl, "07호선": LINE7}.get(line, LINE)

    async def inout(self, line, board_cd, next_cd):
        return None if self.inout_none else 1

    async def has_trains(self, line, path_cds, inout=0):
        return self.trains


# ---------------------------------------------------------------- 경로 만들기


async def test_plan_direct_same_line():
    p = await TripPlanner(TripDirectory()).plan("신도림역", "신림역")
    assert p.error is None and (p.origin, p.dest) == ("신도림", "신림") and len(p.options) == 1
    o = p.options[0]
    assert o["line1"] == "02호선" and "stations2" not in o
    assert [x["cd"] for x in o["stations1"]] == ["0234", "0233", "0232", "0231", "0230"]


async def test_plan_one_transfer_starts_without_asking():
    p = await TripPlanner(TripDirectory()).plan("신도림", "서원")
    assert [(o["t_name"], o["line"], o["n1"], o["n2"]) for o in p.options] == [("신림", "신림선", 4, 1)]


async def test_plan_several_transfers_sorted_by_stops():
    p = await TripPlanner(TripDirectory(LINE_SL2)).plan("신도림", "서원")
    assert [o["t_name"] for o in p.options] == ["신림", "구로디지털단지"]  # 4+1 < 2+4


async def test_plan_via_picks_that_transfer():
    p = await TripPlanner(TripDirectory(LINE_SL2)).plan("신도림", "서원", via="구로디지털단지역")
    assert [o["t_name"] for o in p.options] == ["구로디지털단지"]


async def test_plan_errors():
    pl = TripPlanner(TripDirectory())
    assert "찾지 못했어요" in (await pl.plan("없는역", "신림")).error
    assert (await pl.plan("신도림", "신도림역")).error == M.TRIP_SAME
    assert (await pl.plan("신도림", "철산")).error == M.trip_no_path("신도림", "철산")


async def test_route_from_transfer_option():
    pl = TripPlanner(TripDirectory())
    r = await pl.route((await pl.plan("신도림", "서원")).options[0])
    assert r["walk_s"] == r["run_s"] == 0 and r["inout_tag"] == 1 and r["updn_line"] == UPDN_FOR_INOUT[1]
    assert not {"depart_time", "weekdays", "baseline", "distance_m"} & r.keys()
    assert r["stations"][-1]["name"] == "신림" and r["leg2"]["stations"][-1]["name"] == "서원"
    assert (r["leg2"]["transfer_s"], r["leg2"]["xfer_src"]) == (transfer_seconds("02호선", "신림", "신림선"), "data")


async def test_route_default_transfer_and_failures():
    d = TripDirectory(LINE_SL2)
    pl = TripPlanner(d)
    opt = (await pl.plan("신도림", "서원", via="구로디지털단지")).options[0]
    assert transfer_seconds("02호선", "구로디지털단지", "신림선") is None
    r = await pl.route(opt)
    assert (r["leg2"]["transfer_s"], r["leg2"]["xfer_src"]) == (180, "default")
    d.inout_none = True
    assert await pl.route(opt) == M.TRIP_RETRY
    d.inout_none, d.trains = False, False
    assert await pl.route(opt) == M.TRIP_NO_TRAINS
