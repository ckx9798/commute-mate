from commute_mate.assemble import build_engine
from commute_mate.kric import KricClient
from commute_mate.messenger.fake import FakeMessenger


def test_build_engine_wires_kric_when_key_given():
    eng = build_engine(db_path=":memory:", general_key="g", realtime_key=None, messenger=FakeMessenger(), allowed=set(), dev_chat_id=None, kric_key="k")
    assert eng.directory.kric_enabled is True and isinstance(eng.timetables.kric, KricClient)


def test_build_engine_without_kric_key_keeps_new_lines_off():
    eng = build_engine(db_path=":memory:", general_key="g", realtime_key=None, messenger=FakeMessenger(), allowed=set(), dev_chat_id=None)
    assert eng.directory.kric_enabled is False and eng.timetables.kric is None


def test_build_engine_hands_brief_blocks_to_engine():
    eng = build_engine(db_path=":memory:", general_key="g", realtime_key=None, messenger=FakeMessenger(), allowed=set(), dev_chat_id=None)
    assert eng.brief.blocked == eng.note_blocked
