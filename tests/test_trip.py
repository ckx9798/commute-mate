"""일회용 경로 안내(12/21): 경로 만들기, 일회용 세션 안내, 시작, 지금 세션 고르기."""

from dataclasses import replace as dc_replace

from commute_mate import messages as M
from commute_mate.clock import FakeClock
from commute_mate.domain.onboarding import UPDN_FOR_INOUT
from commute_mate.domain.session import State
from commute_mate.domain.stations import Station
from commute_mate.engine import Engine, EngineConfig
from commute_mate.messenger.fake import FakeMessenger
from commute_mate.store import Store
from commute_mate.transfer_info import transfer_seconds
from commute_mate.trip import TripPlanner
from tests.test_engine import (
    DEV, LINE, LINE_SL, ROUTE, ROUTE_X, STRANGER, USER, FakeDirectory, FakePositions, FakeTimetables, cb_for, kst, run_until,
)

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


# ---------------------------------------------------------------- 일회용 세션 안내


def trip_route(base):
    """등록 경로에서 출근 전용 값을 빼고 걷기·뛰기 0초로 만든 일회용 경로."""
    return {**{k: v for k, v in base.items() if k not in ("distance_m", "depart_time", "weekdays", "baseline")}, "walk_s": 0, "run_s": 0}


TRIP, TRIP_X = trip_route(ROUTE), trip_route(ROUTE_X)
SAT = "2026-12-12"


def make_env(when=None, directory=None, **cfg):
    clock = FakeClock(when or kst(2026, 12, 12, 7, 50))  # 기본은 토요일: 출근 알림이 끼지 않는다
    store = Store(":memory:")
    store.save_route(USER, ROUTE)
    msgr, pos = FakeMessenger(), FakePositions()
    pos.fail = True
    eng = Engine(store, msgr, clock, FakeTimetables(), pos, directory or TripDirectory(),
                 EngineConfig(allowed={USER, DEV}, dev_chat_id=DEV, **cfg))
    return eng, store, msgr, clock, pos


async def begin(eng, store, route=TRIP):
    sd, now = eng._now()
    t = store.create_trip(USER, str(sd), route, now)
    await eng.tick()
    return t


async def test_trip_list_has_no_labels_and_auto_is_second():
    eng, store, msgr, *_ = make_env()
    await begin(eng, store)
    sent = [x for x in msgr.sent if x.text.startswith("🧭")][0]
    assert sent.text.split("\n") == [
        "🧭 신도림 → 신림", "🚪 07:50 출발 · 신도림", "", "▫️ 08:00", "▫️ 08:04  자동", "▫️ 08:08", "", "안 고르면 08:04 열차로 안내해요",
    ]
    assert [[t for t, _ in row] for row in sent.buttons] == [["08:00", "08:04", "08:08"], ["탔어요", "그만"]]
    assert store.get_session(USER, SAT) is None  # 출근 세션은 생기지 않는다


async def test_trip_single_train_is_auto():
    eng, store, msgr, *_ = make_env(kst(2026, 12, 12, 8, 54))
    await begin(eng, store)
    assert "▫️ 08:56  자동" in [x for x in msgr.sent if x.text.startswith("🧭")][0].text


async def test_trip_picked_view_keeps_head_and_stop_label():
    eng, store, msgr, *_ = make_env()
    await begin(eng, store)
    listing = [x for x in msgr.sent if x.text.startswith("🧭")][0]
    await eng.on_callback(USER, listing.buttons[0][2][1])  # 08:08 시각 버튼
    assert listing.edits[-1].split("\n")[:4] == ["🧭 신도림 → 신림", "🚪 07:50 출발 · 신도림", "", "✅ 08:08 열차로 안내할게요"]
    assert [t for t, _ in listing.buttons[-1]] == ["그만"]


async def test_trip_full_ride_with_transfer():
    eng, store, msgr, clock, _ = make_env()
    t = await begin(eng, store, TRIP_X)
    assert msgr.texts(USER)[0].startswith("🧭 신도림 → 서울대벤처타운 (신림에서 신림선 환승)\n")
    await run_until(eng, clock, kst(2026, 12, 12, 8, 30))
    s = store.get_session_by_id(t.id)
    assert s.state is State.DONE
    xfer = [x for x in msgr.sent if x.text.startswith("🔁")][0]
    assert all(line.startswith("▫️") for line in xfer.text.split("\n")[2:5])  # 환승 목록도 라벨 없음
    assert msgr.texts(USER)[-1] == M.END
    assert store.get_route(USER) == ROUTE  # 등록 경로는 그대로


async def test_trip_uses_its_own_route():
    eng, store, msgr, clock, _ = make_env()
    short = trip_route({**ROUTE, "alight_cd": "0231", "stations": ROUTE["stations"][:4]})  # 신도림 → 신대방
    await begin(eng, store, short)
    await run_until(eng, clock, kst(2026, 12, 12, 8, 6))
    boarded = [t for t in msgr.texts(USER) if "탄 걸로 볼게요" in t][0]
    assert "신대방" in boarded and "신림" not in boarded


async def test_trip_survives_restart():
    eng, store, msgr, clock, pos = make_env()
    t = await begin(eng, store)
    eng2 = Engine(store, msgr, clock, FakeTimetables(), pos, TripDirectory(), EngineConfig(allowed={USER, DEV}, dev_chat_id=DEV))
    await run_until(eng2, clock, kst(2026, 12, 12, 8, 6))
    s = store.get_session_by_id(t.id)
    assert s.state is State.RIDING and s.train_key.startswith("2101@")  # 08:04 자동 열차


async def test_trip_no_train_offers_stop():
    eng, store, msgr, *_ = make_env(kst(2026, 12, 12, 9, 30))  # 시험 시간표의 마지막 열차는 08:56
    await begin(eng, store)
    assert msgr.sent[-1].text == M.NO_TRAIN and [t for t, _ in msgr.sent[-1].buttons[-1]] == ["그만"]


async def test_trip_stop_button():
    eng, store, msgr, *_ = make_env()
    t = await begin(eng, store)
    await eng.on_callback(USER, cb_for(msgr, "cancel"))
    assert store.get_session_by_id(t.id).state is State.CANCELLED and M.TRIP_STOPPED in msgr.texts(USER)


async def test_old_commute_stop_button_leaves_trip_alone():
    eng, store, msgr, *_ = make_env(kst(2026, 12, 9, 7, 50))  # 수요일
    c = store.get_or_create_session(USER, "2026-12-09")
    store.save_session(dc_replace(c, state=State.DONE))
    t = await begin(eng, store)
    assert await eng.on_callback(USER, M.cb(c.id, c.version, "cancel")) == M.ALREADY_DONE
    assert store.get_session_by_id(t.id).state is State.DEPARTING


async def test_trip_realtime_stops_at_600_commute_goes_on():
    eng, store, msgr, clock, pos = make_env()
    pos.fail = False
    for _ in range(600):
        store.record_api(SAT, "position", True)
    await begin(eng, store)
    assert pos.calls == 0
    c = dc_replace(store.get_or_create_session(USER, SAT), state=State.DEPARTING, left_home_at=eng._now()[1])
    store.save_session(c)
    await eng.tick()
    assert pos.calls == 1  # 출근은 900까지 쓴다


# ---------------------------------------------------------------- 시작


async def test_text_starts_trip_and_leaves_registration():
    eng, store, msgr, *_ = make_env()
    await eng.on_text(USER, "신도림역에서 신림역까지 안내")
    t = store.live_trip(USER, SAT)
    assert t.route["stations"][-1]["name"] == "신림" and msgr.sent[-1].text.startswith("🧭 신도림 → 신림\n")
    assert store.get_route(USER) == ROUTE and store.get_session(USER, SAT) is None
    assert [e["type"] for e in store.events_for(t.id)] == ["trip_start"]


def test_claims_trip_text():
    eng, *_ = make_env()
    assert eng.claims_text(USER, "월곡역에서 교대역까지 안내") and eng.claims_text(USER, "월곡에서 교대 안내")
    assert not eng.claims_text(USER, "월곡에서 교대 가는 길") and not eng.claims_text(STRANGER, "월곡에서 교대 안내")
    assert Engine.claims_callback("tp:0") and Engine.claims_callback("tp:x")


async def test_transfer_choice_buttons_then_pick():
    eng, store, msgr, *_ = make_env(directory=TripDirectory(LINE_SL2))
    await eng.on_text(USER, "신도림에서 서원 안내")
    ask = msgr.sent[-1]
    assert ask.text == "🧭 신도림 → 서원\n어디서 갈아탈까요?"
    assert [[t for t, _ in row] for row in ask.buttons] == [["신림 · 신림선"], ["구로디지털단지 · 신림선"], ["그만"]]
    assert store.live_trip(USER, SAT) is None
    assert await eng.on_callback(USER, "tp:0") is None
    t = store.live_trip(USER, SAT)
    assert t.route["leg2"]["stations"][0]["name"] == "신림"
    assert msgr.sent[-1].text.startswith("🧭 신도림 → 서원 (신림에서 신림선 환승)")
    assert store.kv_get(f"trip_ask:{USER}") is None


async def test_transfer_choice_expires_and_cancels():
    eng, store, msgr, clock, _ = make_env(directory=TripDirectory(LINE_SL2))
    await eng.on_text(USER, "신도림에서 서원 안내")
    clock.advance(601)
    assert await eng.on_callback(USER, "tp:0") == M.TRIP_ASK_EXPIRED and store.live_trip(USER, SAT) is None
    await eng.on_text(USER, "신도림에서 서원 안내")
    await eng.on_callback(USER, "tp:x")
    assert msgr.texts(USER)[-1] == M.TRIP_ASK_CANCELLED and store.kv_get(f"trip_ask:{USER}") is None


async def test_refused_while_something_is_live():
    eng, store, msgr, *_ = make_env(kst(2026, 12, 9, 7, 50))
    await eng.on_text(USER, "나가요")  # 출근 DEPARTING
    await eng.on_text(USER, "신도림에서 신림 안내")
    assert msgr.texts(USER)[-1] == M.TRIP_BUSY and store.live_trip(USER, "2026-12-09") is None
    eng, store, msgr, *_ = make_env()
    await eng.on_text(USER, "신도림에서 신림 안내")
    await eng.on_text(USER, "신도림에서 구로디지털단지 안내")
    assert msgr.texts(USER)[-1] == M.TRIP_BUSY
    assert [s.kind for s in store.sessions_on(SAT)] == ["trip"]


async def test_pinged_commute_becomes_skipped():
    eng, store, msgr, clock, _ = make_env(kst(2026, 12, 9, 7, 50))
    await run_until(eng, clock, kst(2026, 12, 9, 7, 56))  # 07:55 출근 알림
    await eng.on_text(USER, "신도림에서 신림 안내")
    assert store.get_session(USER, "2026-12-09").state is State.SKIPPED
    await run_until(eng, clock, kst(2026, 12, 9, 8, 16))
    assert not any("나가셨어요" in t for t in msgr.texts(USER))  # 다시 묻지 않는다


async def test_member_and_no_route():
    eng, store, msgr, *_ = make_env()
    store.add_member(777)
    store.save_route(777, ROUTE)
    await eng.on_text(777, "신도림에서 신림 안내")
    assert store.live_trip(777, SAT) is not None
    await eng.on_text(DEV, "신도림에서 신림 안내")  # 허용 목록이지만 경로 없음
    assert msgr.texts(DEV)[-1] == M.NO_ROUTE


async def test_unknown_station_is_answered():
    eng, store, msgr, *_ = make_env()
    await eng.on_text(USER, "없는역에서 신림 안내")
    assert "찾지 못했어요" in msgr.texts(USER)[-1] and store.live_trip(USER, SAT) is None


# ---------------------------------------------------------------- 지금 세션 고르기·출근 알림 미루기


async def test_ping_waits_while_trip_is_live():
    eng, store, msgr, clock, _ = make_env(kst(2026, 12, 9, 7, 50))
    await eng.on_text(USER, "신도림에서 신림 안내")
    await run_until(eng, clock, kst(2026, 12, 9, 7, 58))
    assert not any("곧 출근 시간" in t for t in msgr.texts(USER))
    await eng.on_callback(USER, cb_for(msgr, "cancel"))
    await run_until(eng, clock, kst(2026, 12, 9, 7, 59, 30))
    assert sum("곧 출근 시간" in t for t in msgr.texts(USER)) == 1


async def test_words_and_change_go_to_live_trip():
    eng, store, msgr, clock, _ = make_env()
    await eng.on_text(USER, "신도림에서 신림 안내")
    r = await eng.change(USER, "target", train="08:08")
    t = store.live_trip(USER, SAT)
    assert r.ok and t.target_key.startswith("2102@") and t.target_judgment == "user"
    clock.advance(13 * 60)  # 08:03
    await eng.on_text(USER, "탔어요")
    assert store.get_session_by_id(t.id).state is State.RIDING and store.get_session(USER, SAT) is None
    await eng.on_text(USER, "나가요")
    assert msgr.texts(USER)[-1] == M.TRIP_BUSY and store.get_session(USER, SAT) is None


async def test_old_ping_go_refused_while_trip_live():
    eng, store, msgr, clock, _ = make_env(kst(2026, 12, 9, 7, 50))
    await run_until(eng, clock, kst(2026, 12, 9, 7, 56))
    go = cb_for(msgr, "go")
    await eng.on_text(USER, "신도림에서 신림 안내")  # 출근은 SKIPPED
    assert await eng.on_callback(USER, go) == M.TRIP_BUSY
    assert store.get_session(USER, "2026-12-09").state is State.SKIPPED


async def test_setting_change_during_trip_keeps_trip():
    eng, store, msgr, clock, _ = make_env()
    await eng.on_text(USER, "신도림에서 신림 안내")
    before = store.live_trip(USER, SAT)
    assert (await eng.change(USER, "walk_time", value="12")).ok
    after = store.live_trip(USER, SAT)
    assert after.target_key == before.target_key and after.route["walk_s"] == 0 and store.get_route(USER)["walk_s"] == 720
    await run_until(eng, clock, kst(2026, 12, 12, 8, 6))
    assert store.get_session_by_id(before.id).state is State.RIDING


async def test_status_context_tells_gpt_about_trip():
    eng, store, *_ = make_env()
    await eng.on_text(USER, "신도림에서 신림 안내")
    text = await eng.status_context(USER)
    assert "일회용 경로 안내 중 · 신도림 → 신림" in text and "탈 열차: 08:04" in text


# ---------------------------------------------------------------- 최종 리뷰에서 나온 것


async def test_unpinged_commute_is_not_skipped_and_pings_later():
    """오늘만 출발 시각을 바꾸면 알림 없이 PINGED가 된다. 알림을 받지 않은 출근은 쉼으로 바꾸지 않는다."""
    eng, store, msgr, clock, _ = make_env(kst(2026, 12, 9, 7, 0))
    assert (await eng.change(USER, "depart_time", time="09:30")).ok
    await eng.on_text(USER, "신도림에서 신림 안내")
    assert store.live_trip(USER, "2026-12-09") is not None
    assert store.get_session(USER, "2026-12-09").state is State.PINGED
    await eng.on_callback(USER, cb_for(msgr, "cancel"))
    await run_until(eng, clock, kst(2026, 12, 9, 9, 15, 30))
    assert sum("곧 출근 시간" in t for t in msgr.texts(USER)) == 1


async def test_commute_undo_refused_while_trip_live():
    eng, store, msgr, *_ = make_env(kst(2026, 12, 9, 7, 50))
    await eng.on_text(USER, "나가요")
    await eng.on_callback(USER, cb_for(msgr, "cancel"))  # 출근 CANCELLED, 확인 메시지에 [되돌리기]
    undo = cb_for(msgr, "undo")
    await eng.on_text(USER, "신도림에서 신림 안내")
    assert await eng.on_callback(USER, undo) == M.TRIP_BUSY
    assert store.get_session(USER, "2026-12-09").state is State.CANCELLED
    assert store.live_trip(USER, "2026-12-09") is not None


async def test_old_trip_board_refused_while_commute_live():
    eng, store, msgr, *_ = make_env(kst(2026, 12, 9, 7, 50))
    t = await begin(eng, store)
    store.save_session(dc_replace(store.get_session_by_id(t.id), state=State.EXPIRED))
    await eng.on_text(USER, "나가요")  # 출근 DEPARTING
    assert await eng.on_callback(USER, M.cb(t.id, t.version, "board")) == M.TRIP_BUSY
    assert store.get_session_by_id(t.id).state is State.EXPIRED


async def test_trip_waits_past_40_min_for_its_train():
    """배차가 드문 노선은 자동 2번째 열차가 40분 뒤일 수 있다. 정한 열차가 지나기 전에는 안내를 끝내지 않는다."""
    eng, store, msgr, clock, _ = make_env()
    t = await begin(eng, store)
    assert (await eng.change(USER, "target", train="08:44")).ok  # 07:50에서 54분 뒤
    await run_until(eng, clock, kst(2026, 12, 12, 8, 46))
    s = store.get_session_by_id(t.id)
    assert s.state is State.RIDING and s.train_key.startswith("2111@")
