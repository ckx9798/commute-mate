from commute_mate.domain.departure import Judgment, Pace, TrainETA, auto_train, judge, pace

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


def p(offset, basis="rt2"):
    return pace(NOW, W, R, M, t(offset, basis))


def test_pace_labels_from_home_at_go_time():
    # 빨리 걷기 = (480 + 300) // 2 = 390초. rt2 여유 30초
    assert p(560) is Pace.WALK  # slack 530 ≥ 걷기 480
    assert p(450) is Pace.FAST  # slack 420: 걷기는 안 되고 빨리 걷기 390이면 된다
    assert p(400) is Pace.RUN  # slack 370 < 390
    assert p(250) is Pace.NEAR  # 뛰어도 어려움(집에서 나왔다면). 역 근처면 탈 수 있다


def test_pace_uses_same_tolerance_as_before():
    assert p(560, basis="tt") is Pace.FAST  # tt 여유 120 → slack 440


def test_auto_train_is_first_train_catchable_by_running():
    # 12/17 사용자 요청: 안 고르면 🏃 뛰면 탈 첫 열차(보통 목록 2번째 줄). 전에는 🚶 걸어서 탈 첫 열차였다
    lab = lambda *offs: [(t(o), p(o)) for o in offs]
    assert auto_train(lab(250, 400, 560, 800)).key == "T400"  # 📍 → 🏃(자동) → 🚶
    assert auto_train(lab(560, 800)).key == "T560"  # 첫 줄부터 걸어서 되면 첫 줄
    assert auto_train(lab(250, 450)).key == "T450"
    assert auto_train(lab(250, 400)).key == "T400"
    assert auto_train(lab(250)).key == "T250"
    assert auto_train([]) is None
