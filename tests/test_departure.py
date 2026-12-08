from commute_mate.domain.departure import Judgment, TrainETA, judge, plan_departure

NOW = 8 * 3600  # 08:00:00
W, R, M = 480, 300, 60


def t(offset, basis="rt2", key=None):
    return TrainETA(key or f"T{offset}", f"T{offset}", NOW + offset, basis)


def j(offset, elapsed=0, basis="rt2"):
    return judge(NOW, NOW - elapsed, W, R, M, t(offset, basis))


def test_calm_when_walking_leaves_margin():
    assert j(700) is Judgment.CALM  # slack 670 ≥ 480 + 60


def test_hurry_inside_margin():
    assert j(560) is Judgment.HURRY  # slack 530


def test_run_between_run_and_walk_time():
    assert j(400) is Judgment.RUN  # slack 370


def test_miss_only_when_even_on_time_train_and_running_now_fails():
    # 낙관 기준(열차 정시 + 정차 30초): 250 + 30 = 280 < 뛰기 300 → MISS
    assert j(250) is Judgment.MISS


def test_run_kept_while_optimistic_bound_still_allows():
    # 비관 여유(30초)를 빼면 270 < 300이지만, 정시+정차 기준 330 ≥ 300 → 아직 RUN
    assert j(300) is Judgment.RUN


def test_tolerance_grows_for_weaker_basis():
    assert j(560, basis="rt2") is Judgment.HURRY
    assert j(560, basis="tt") is Judgment.RUN  # tol 120 → slack 440


def test_after_walk_time_elapsed_remaining_walk_never_below_60s():
    # 걷기 시간을 다 썼어도 승강장까지 최소 60초는 남았다고 본다 → 100초 뒤 열차는 CALM이 아님
    assert j(100, elapsed=600) is Judgment.HURRY


def test_progress_reduces_remaining_time():
    # 240초 걸었으면 남은 걷기 240초 → 400초 뒤 열차(slack 370)는 CALM
    assert j(400, elapsed=240) is Judgment.CALM


def test_plan_picks_first_walkable_and_reports_next():
    trains = [t(250), t(560), t(800)]
    target, judgment, nxt, run_opt = plan_departure(NOW, NOW, W, R, M, trains, held_key=None)
    assert target.key == "T560" and judgment is Judgment.HURRY and nxt.key == "T800" and run_opt is None


def test_plan_prefers_walkable_train_and_offers_earlier_run_option():
    trains = [t(400), t(700)]
    target, judgment, nxt, run_opt = plan_departure(NOW, NOW, W, R, M, trains, held_key=None)
    assert target.key == "T700" and judgment is Judgment.CALM and run_opt.key == "T400"


def test_plan_falls_back_to_run_when_nothing_walkable():
    target, judgment, _, run_opt = plan_departure(NOW, NOW, W, R, M, [t(400)], held_key=None)
    assert target.key == "T400" and judgment is Judgment.RUN and run_opt is None


def test_plan_keeps_held_target_while_catchable():
    trains = [t(400), t(700)]
    target, _, _, _ = plan_departure(NOW, NOW, W, R, M, trains, held_key="T700")
    assert target.key == "T700"


def test_plan_moves_on_when_held_target_becomes_miss():
    trains = [t(250), t(700)]
    target, judgment, _, _ = plan_departure(NOW, NOW, W, R, M, trains, held_key="T250")
    assert target.key == "T700" and judgment is Judgment.CALM


def test_plan_with_no_trains():
    assert plan_departure(NOW, NOW, W, R, M, [], held_key=None) == (None, None, None, None)
