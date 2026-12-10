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
