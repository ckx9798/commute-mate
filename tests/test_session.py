import pytest

from commute_mate.domain.session import Ev, Session, State, apply


def s(state, **kw):
    base = dict(id=1, chat_id=10, date="2026-12-09", state=state)
    base.update(kw)
    return Session(**base)


def test_go_starts_departing_and_records_time():
    out, changed = apply(s(State.PINGED), Ev.GO, now=100)
    assert changed and out.state is State.DEPARTING and out.left_home_at == 100


def test_go_rescues_skipped_and_expired():
    for st in (State.SKIPPED, State.EXPIRED):
        out, _ = apply(s(st), Ev.GO, now=5)
        assert out.state is State.DEPARTING


def test_second_go_is_ignored():
    out, changed = apply(s(State.DEPARTING, left_home_at=1), Ev.GO, now=50)
    assert not changed and out.left_home_at == 1


def test_board_from_departing_is_tap():
    out, _ = apply(s(State.DEPARTING), Ev.BOARD, now=9, train_key="2138@100")
    assert out.state is State.RIDING and out.board_mode == "tap" and out.train_key == "2138@100"


def test_board_after_auto_confirms_without_changing_train_when_none_given():
    out, changed = apply(s(State.RIDING, board_mode="auto", train_key="2138@100"), Ev.BOARD, now=9)
    assert changed and out.board_mode == "tap" and out.train_key == "2138@100"


def test_auto_board_only_from_departing():
    out, _ = apply(s(State.DEPARTING), Ev.AUTO_BOARD, now=9, train_key="X")
    assert out.state is State.RIDING and out.board_mode == "auto"
    out2, changed = apply(s(State.PINGED), Ev.AUTO_BOARD, now=9, train_key="X")
    assert not changed and out2.state is State.PINGED


def test_next_boarded_switches_train_and_bumps_version():
    out, _ = apply(s(State.ALIGHTING, version=2, train_key="A", acked=True), Ev.NEXT_BOARDED, now=9, train_key="B")
    assert out.state is State.RIDING and out.train_key == "B" and out.version == 3 and out.acked is False


def test_retarget_in_departing():
    out, changed = apply(s(State.DEPARTING, target_key="A"), Ev.RETARGET, now=9, train_key="B")
    assert changed and out.target_key == "B" and out.state is State.DEPARTING


def test_skip_only_before_riding():
    assert apply(s(State.PINGED), Ev.SKIP, now=1)[0].state is State.SKIPPED
    assert apply(s(State.DEPARTING), Ev.SKIP, now=1)[0].state is State.SKIPPED
    assert apply(s(State.RIDING), Ev.SKIP, now=1)[0].state is State.RIDING


def test_ack_marks_acked():
    out, _ = apply(s(State.ALIGHTING), Ev.ACK, now=1)
    assert out.acked and out.state is State.ALIGHTING


def test_alight_phase_and_arrive():
    out, _ = apply(s(State.RIDING), Ev.ALIGHT_PHASE, now=1)
    assert out.state is State.ALIGHTING
    out2, _ = apply(out, Ev.ARRIVE, now=2)
    assert out2.state is State.DONE


@pytest.mark.parametrize("st", [State.DONE, State.CANCELLED])
@pytest.mark.parametrize("ev", list(Ev))
def test_terminal_states_absorb_everything(st, ev):
    out, changed = apply(s(st), ev, now=1, train_key="X")
    assert not changed and out.state is st


def test_cancel_from_active():
    for st in (State.PINGED, State.DEPARTING, State.RIDING, State.ALIGHTING):
        assert apply(s(st), Ev.CANCEL, now=1)[0].state is State.CANCELLED


def test_expire_only_before_riding():
    assert apply(s(State.PINGED), Ev.EXPIRE, now=1)[0].state is State.EXPIRED
    assert apply(s(State.RIDING), Ev.EXPIRE, now=1)[0].state is State.RIDING


# ---- 환승 ----

def test_transfer_moves_to_second_leg_with_new_version():
    out, changed = apply(s(State.ALIGHTING, train_key="6005@100", acked=True, countdown_msg_id=7, judge_seq=2, version=1), Ev.TRANSFER, now=500)
    assert changed and out.state is State.TRANSFERRING and out.leg == 1 and out.xfer_at == 500
    assert out.version == 2 and out.train_key is None and out.target_key is None
    assert not out.acked and out.countdown_msg_id is None and out.judge_seq == 0


def test_transfer_only_once_from_first_leg():
    out, changed = apply(s(State.RIDING, leg=1), Ev.TRANSFER, now=5)
    assert not changed and out.state is State.RIDING


def test_boarding_second_leg_keeps_leg():
    for ev in (Ev.AUTO_BOARD, Ev.BOARD):
        out, changed = apply(s(State.TRANSFERRING, leg=1, target_key="5001@9"), ev, now=9, train_key="5001@9")
        assert changed and out.state is State.RIDING and out.leg == 1 and out.train_key == "5001@9"


def test_transferring_can_retarget_cancel_and_expire():
    assert apply(s(State.TRANSFERRING, leg=1), Ev.RETARGET, now=1, train_key="k")[0].target_key == "k"
    assert apply(s(State.TRANSFERRING, leg=1), Ev.CANCEL, now=1)[0].state is State.CANCELLED
    assert apply(s(State.TRANSFERRING, leg=1), Ev.EXPIRE, now=1)[0].state is State.EXPIRED
    assert not apply(s(State.TRANSFERRING, leg=1), Ev.SKIP, now=1)[1]


def test_go_after_expired_transfer_starts_over_from_first_leg():
    out, changed = apply(s(State.EXPIRED, leg=1, xfer_at=500), Ev.GO, now=900)
    assert changed and out.state is State.DEPARTING and out.leg == 0 and out.xfer_at is None


# ---- 정정: 탑승 풀기, 되돌리기 ----

def test_unboard_first_leg_back_to_departing():
    from commute_mate.domain.session import Ev as E
    out, changed = apply(s(State.RIDING, leg=0, version=2, train_key="2103@1", target_key="2103@1", board_mode="tap", acked=True, judge_seq=3), E.UNBOARD, now=9)
    assert changed and out.state is State.DEPARTING and out.version == 3
    assert out.train_key is None and out.target_key is None and out.board_mode is None
    assert out.acked is False and out.judge_seq == 0 and out.countdown_msg_id is None


def test_unboard_second_leg_back_to_transferring():
    out, changed = apply(s(State.RIDING, leg=1, xfer_at=30000, train_key="4002@1"), Ev.UNBOARD, now=9)
    assert changed and out.state is State.TRANSFERRING and out.xfer_at == 30000 and out.train_key is None


def test_unboard_ignored_when_departing():
    out, changed = apply(s(State.DEPARTING), Ev.UNBOARD, now=9)
    assert changed is False and out.state is State.DEPARTING


def test_restore_leaves_cancelled_and_bumps_version():
    from commute_mate.domain.session import restore, snapshot
    riding = s(State.RIDING, version=1, train_key="2103@1", undo="old")
    snap = snapshot(riding)
    cancelled, _ = apply(riding, Ev.CANCEL, now=9)
    back = restore(cancelled, snap)
    assert back.state is State.RIDING and back.version == 2 and back.undo is None
    assert back.id == cancelled.id and back.train_key == "2103@1"


def test_engine_transitions_clear_undo_but_alert_steps_keep_it():
    # 되돌리기는 직전 정정 하나만. 엔진이 단계를 넘기면(탑승·환승·도착 등) 그 정정은 되돌릴 수 없다
    out, _ = apply(s(State.DEPARTING, undo="x", target_key="T"), Ev.AUTO_BOARD, now=9, train_key="T")
    assert out.undo is None
    out, _ = apply(s(State.RIDING, undo="x", train_key="T"), Ev.ALIGHT_PHASE, now=9)
    assert out.undo == "x"
    out, _ = apply(s(State.ALIGHTING, undo="x", train_key="T"), Ev.ACK, now=9)
    assert out.undo == "x"


def test_unboard_remembers_train_and_starts_walk_clock():
    out, _ = apply(s(State.RIDING, leg=0, train_key="2103@1"), Ev.UNBOARD, now=500)
    assert out.unboarded_key == "2103@1" and out.left_home_at == 500
    out, _ = apply(s(State.RIDING, leg=0, train_key="2103@1", left_home_at=100), Ev.UNBOARD, now=500)
    assert out.left_home_at == 100
