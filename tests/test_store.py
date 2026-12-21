from dataclasses import replace

from commute_mate.domain.session import State
from commute_mate.store import Store


def store():
    return Store(":memory:")


def test_session_unique_per_day():
    st = store()
    a = st.get_or_create_session(10, "2026-12-09")
    b = st.get_or_create_session(10, "2026-12-09")
    assert a.id == b.id and a.state is State.PINGED


def test_save_and_reload_session():
    st = store()
    s = st.get_or_create_session(10, "2026-12-09")
    from dataclasses import replace
    st.save_session(replace(s, state=State.DEPARTING, left_home_at=123))
    again = st.get_session(10, "2026-12-09")
    assert again.state is State.DEPARTING and again.left_home_at == 123


def test_outbox_claim_once():
    st = store()
    assert st.claim(1, 0, "alight1", 1)
    assert not st.claim(1, 0, "alight1", 1)
    assert st.done_set(1, 0) == {("alight1", 1)}


def test_orphan_claims_become_unknown_and_leave_done_set():
    st = store()
    st.claim(1, 0, "alight2", 1)
    st.claim(1, 0, "ping", 1)
    st.mark_sent(1, 0, "ping", 1, message_id=5)
    assert st.recover_orphans() == 1
    assert st.status(1, 0, "alight2", 1) == "unknown"
    assert st.status(1, 0, "ping", 1) == "sent"


def test_route_and_onboarding_roundtrip():
    st = store()
    st.save_route(10, {"line": "02호선", "weekdays": [0, 1]})
    assert st.get_route(10)["line"] == "02호선"
    st.save_onboarding(10, {"step": "alight"})
    assert st.get_onboarding(10)["step"] == "alight"
    st.clear_onboarding(10)
    assert st.get_onboarding(10) is None


def test_api_count_per_day():
    st = store()
    st.record_api("2026-12-09", "position", ok=True)
    st.record_api("2026-12-09", "position", ok=False)
    st.record_api("2026-12-10", "position", ok=True)
    assert st.api_count("2026-12-09") == 2


def test_timetable_cache():
    st = store()
    assert st.get_timetable("0234", 1, 1) is None
    st.put_timetable("0234", 1, 1, [{"TRAIN_NO": "1"}])
    assert st.get_timetable("0234", 1, 1) == [{"TRAIN_NO": "1"}]


def test_store_loads_rows_without_new_fields():
    import json
    st = store()
    old = {"chat_id": 10, "date": "2026-12-09", "state": "riding", "version": 1, "train_key": "2103@1"}
    st.db.execute("INSERT INTO sessions (chat_id, date, state, data) VALUES (?,?,?,?)", (10, "2026-12-09", "riding", json.dumps(old)))
    s = st.get_session(10, "2026-12-09")
    assert s.undo is None and s.depart_at is None and s.quiet_before is None and s.train_key == "2103@1"


def test_delete_session_removes_its_outbox_and_events():
    st = store()
    a = st.get_or_create_session(10, "2026-12-09")
    b = st.get_or_create_session(11, "2026-12-09")
    for s in (a, b):
        st.claim(s.id, 0, "ping", 1)
        st.log_event(s.id, "boarded")
    st.delete_session(a.id)
    assert st.get_session(10, "2026-12-09") is None and st.outbox_for(a.id) == [] and st.events_for(a.id) == []
    assert st.get_session(11, "2026-12-09") is not None and st.outbox_for(b.id) and st.events_for(b.id)


def test_kv_delete():
    st = Store(":memory:")
    st.kv_set("a", "1")
    st.kv_del("a")
    st.kv_del("없는 키")
    assert st.kv_get("a") is None


# ---------------------------------------------------------------- 아침 브리핑: 하루 단위 발송 기록, 첫 등록일, 끄기
def test_daily_claim_once():
    s = Store(":memory:")
    assert s.daily_claim(1, "2026-12-16", "brief") and not s.daily_claim(1, "2026-12-16", "brief")
    s.daily_mark(1, "2026-12-16", "brief", "sent", message_id=7, body="B")
    assert s.daily_status(1, "2026-12-16", "brief") == "sent" and s.daily_body(1, "2026-12-16", "brief") == "B"
    assert s.daily_count("2026-12-16", "brief", "sent") == 1
    s.daily_drop(1, "2026-12-16", "brief")
    assert s.daily_status(1, "2026-12-16", "brief") is None


def test_daily_body_only_when_sent():
    s = Store(":memory:")
    s.daily_claim(1, "2026-12-16", "brief")
    s.daily_mark(1, "2026-12-16", "brief", "unknown")
    assert s.daily_body(1, "2026-12-16", "brief") is None


def test_recover_orphans_marks_daily_claimed_unknown():
    s = Store(":memory:")
    s.daily_claim(1, "2026-12-16", "brief")
    assert s.recover_orphans() == 1 and s.daily_status(1, "2026-12-16", "brief") == "unknown"


def test_registered_set_once_and_brief_off():
    from datetime import date

    s = Store(":memory:")
    s.set_registered(1, date(2026, 12, 15))
    s.set_registered(1, date(2026, 12, 20))
    assert s.registered_on(1) == date(2026, 12, 15) and s.registered_on(2) is None
    s.set_brief_off(1, True)
    assert s.brief_off(1)
    s.set_brief_off(1, False)
    assert not s.brief_off(1)


def test_kv_prune_keeps_today():
    s = Store(":memory:")
    s.kv_set("brief:2026-12-15:news", "a")
    s.kv_set("brief:2026-12-16:news", "b")
    s.kv_set("home_loc:1", "c")
    assert s.kv_prune("brief:", "brief:2026-12-16:") == 1
    assert s.kv_get("brief:2026-12-16:news") == "b" and s.kv_get("home_loc:1") == "c"


def test_delete_user_clears_brief_state():
    from datetime import date

    s = Store(":memory:")
    s.set_registered(1, date(2026, 12, 15))
    s.set_brief_off(1, True)
    s.daily_claim(1, "2026-12-16", "brief")
    s.set_registered(2, date(2026, 12, 15))
    s.kv_set("trip_ask:1", "x")
    s.delete_user(1)
    assert s.registered_on(1) is None and not s.brief_off(1) and s.daily_status(1, "2026-12-16", "brief") is None
    assert s.kv_get("trip_ask:1") is None
    assert s.registered_on(2) == date(2026, 12, 15)


def test_trips_live_beside_commute():
    st = store()
    c = st.get_or_create_session(10, "2026-12-09")
    t1 = st.create_trip(10, "2026-12-09", {"line": "02호선"}, 100)
    t2 = st.create_trip(10, "2026-12-09", {"line": "02호선"}, 200)
    assert len({c.id, t1.id, t2.id}) == 3
    assert t1.kind == "trip" and t1.state is State.DEPARTING and t1.left_home_at == 100 and t1.route == {"line": "02호선"}
    assert st.get_session(10, "2026-12-09").id == c.id and st.get_or_create_session(10, "2026-12-09").id == c.id
    assert len(st.sessions_on("2026-12-09")) == 3
    assert st.live_trip(10, "2026-12-09").id == t2.id
    st.save_session(replace(t2, state=State.DONE))
    assert st.live_trip(10, "2026-12-09").id == t1.id
    st.save_session(replace(t1, state=State.CANCELLED))
    assert st.live_trip(10, "2026-12-09") is None


def test_recent_sessions_skip_trips():
    st = store()
    st.get_or_create_session(10, "2026-12-09")
    st.create_trip(10, "2026-12-09", {}, 0)
    assert [s.kind for s in st.recent_sessions(10, "2026-12-01")] == ["commute"]


def test_old_sessions_table_moves_over(tmp_path):
    import sqlite3

    path = str(tmp_path / "old.db")
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE sessions (id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER NOT NULL, date TEXT NOT NULL, "
               "state TEXT NOT NULL, data TEXT NOT NULL, updated_at TEXT, UNIQUE(chat_id, date))")
    db.execute("INSERT INTO sessions VALUES (7, 10, '2026-12-09', 'done', ?, NULL)",
               ('{"chat_id": 10, "date": "2026-12-09", "state": "done", "version": 2}',))
    db.commit()
    db.close()
    st = Store(path)
    old = st.get_session(10, "2026-12-09")
    assert old.id == 7 and old.kind == "commute" and old.state is State.DONE and old.version == 2
    assert st.get_or_create_session(10, "2026-12-09").id == 7  # 출근은 여전히 사람·날짜당 하나
    trip = st.create_trip(10, "2026-12-09", {}, 0)  # 같은 날 일회용은 막히지 않는다
    assert trip.id > 7
    Store(path)  # 두 번 열어도 다시 옮기지 않는다
