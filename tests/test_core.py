from dataclasses import FrozenInstanceError, replace
from math import nextafter, sqrt

import pytest

from rail_escape import (
    AttackArea,
    AttackShape,
    AttackStage,
    BrainState,
    EventKind,
    GameConfig,
    GamePhase,
    GameSimulation,
    Ghost,
    Hand,
    InputFrame,
    StagedWeaponDefinition,
    StrengthLevel,
    Track,
    UtilityWeapon,
    WeaponPhase,
)
from rail_escape.model import GHOST_TAG, UTILITY_WEAPONS
from rail_escape.simulation import ATTACK_SLOW_DELAY

WEAPON = GameConfig().weapon
T1, T2, T3 = WEAPON.cone_time, WEAPON.circle_time, WEAPON.full_time


def sample(game, t, left=0, right=0, brain=BrainState.FOCUS):
    return game.apply_input(InputFrame(t, brain, left, right))


def running(**options):
    config = GameConfig(track=Track(((0, 0), (100, 0))), spawn_interval=None, press_confirm=0)
    game = GameSimulation(replace(config, **options))
    sample(game, 0)
    assert game.start()
    return game


def hold(game, start, end, *, left=0, right=0, brain=BrainState.FOCUS, step=0.05):
    """Sample every ``step`` seconds from ``start`` through ``end``; return the last time."""
    t = start
    while t <= end + 1e-9:
        assert sample(game, t, left=left, right=right, brain=brain)
        last, t = t, round(t + step, 10)
    return last


def cast(game, release_at, **strengths):
    """Hold the right hand from 0.05 until just before ``release_at``, then release and resolve."""
    hold(game, 0.05, release_at - 0.05, **strengths)
    sample(game, release_at)
    return game.step(0)


# ---- track, config and geometry ------------------------------------------------

def test_track_interpolates_by_arc_length_and_clamps():
    track = Track(((2, 3), (5, 3), (5, 7)))
    assert track.length == 7
    assert track.position_at(-1) == (2, 3)
    assert track.position_at(4.5) == (5, 4.5)
    assert track.position_at(10) == (5, 7)
    assert track.tangent_at(3) == (0, 1)
    assert track.tangent_at(10) == (0, 1)
    assert track.distance((8, 6)) == 3


@pytest.mark.parametrize("points", [(), ((0, 0),), ((0, 0), (0, 0)), ((0, 0), (1, float('inf')))])
def test_invalid_track_raises(points):
    with pytest.raises(ValueError):
        Track(points)


def test_track_rejects_self_intersections():
    with pytest.raises(ValueError):
        Track(((0, 0), (4, 4), (0, 4), (4, 0)))


@pytest.mark.parametrize("changes", [{"force_on": 0.05}, {"cart_initial_s": -1}, {"monster_speed": -1}, {"spawn_interval": 0}, {"press_confirm": 2},
                                     {"grip_start_time": 0},
                                     {"possession_drain_time": -0.1},
                                     {"possession_drain_time": 0.4}])    # must stay shorter than every cooldown
def test_invalid_config_raises(changes):
    with pytest.raises(ValueError):
        GameConfig(**changes)


@pytest.mark.parametrize("changes", [
    {"cone_time": 0}, {"circle_time": 0.3}, {"full_time": 1.0}, {"cooldown": -1}, {"cone_angle_deg": 200},
    {"levels": ()}, {"levels": (StrengthLevel(0.5, 2), StrengthLevel(0.3, 3))},
    {"levels": (StrengthLevel(1.0, 2),)}, {"levels": (StrengthLevel(0.1, 0),)},
])
def test_invalid_weapon_definition_raises(changes):
    with pytest.raises(ValueError):
        replace(WEAPON, **changes)


def test_circle_reaches_inclusive_ghost_hitbox():
    area = AttackArea.circle((0, 0), 4.2)
    assert area.intersects_circle((4.5, 0), 0.3)
    assert not area.intersects_circle((4.50001, 0), 0.3)


def test_cone_reaches_inclusive_arc_and_side_with_ghost_hitbox():
    area = AttackArea.cone((0, 0), (0, 1), 6, 90)
    offset = 0.3 / sqrt(2)
    assert area.intersects_circle((2 + offset, 2 - offset), 0.3)
    assert not area.intersects_circle((2 + offset + 1e-5, 2 - offset), 0.3)
    assert area.intersects_circle((0, 6.3), 0.3)
    assert not area.intersects_circle((0, -1), 0.3)


# ---- stages and strength levels --------------------------------------------------

@pytest.mark.parametrize("held, stage, next_at", [
    (0.0, AttackStage.CHARGING, T1), (nextafter(T1, 0), AttackStage.CHARGING, T1),
    (T1, AttackStage.CONE, T2), (nextafter(T2, 0), AttackStage.CONE, T2),
    (T2, AttackStage.CIRCLE, None), (T3 + 5, AttackStage.CIRCLE, None),
])
def test_hold_time_picks_the_stage(held, stage, next_at):
    assert WEAPON.stage_at(held) is stage
    assert WEAPON.next_stage_at(held) == next_at


@pytest.mark.parametrize("mean, level", [
    (0.0, 1), (0.05, 1), (0.2999, 1), (0.30, 2), (0.4999, 2), (0.50, 3), (0.6999, 3), (0.70, 4), (1.0, 4),
])
def test_default_strength_levels(mean, level):
    assert WEAPON.level_for(mean) == level
    assert WEAPON.radius_for(mean) == WEAPON.levels[level - 1].radius


def test_strength_levels_extend_by_adding_an_entry():
    levels = (*WEAPON.levels, StrengthLevel(0.9, 6.5))
    weapon = replace(WEAPON, levels=levels)
    assert weapon.level_for(0.89) == 4
    assert weapon.level_for(0.95) == 5
    assert weapon.radius_for(0.95) == 6.5
    assert weapon.max_reach == 6.5


def test_release_before_t1_does_nothing_and_starts_no_cooldown():
    game = running()
    assert cast(game, T1, right=1) == ()
    weapon = game.snapshot().right
    assert weapon.phase is WeaponPhase.IDLE
    assert weapon.armed and weapon.cooldown_remaining == 0
    assert game.snapshot().stats.shots == 0


def test_release_between_t1_and_t2_fires_a_cone_sized_by_mean_strength():
    game = running()
    event, = cast(game, (T1 + T2) / 2, right=0.6)
    assert event.area.shape is AttackShape.CONE
    assert event.area.angle_deg == WEAPON.cone_angle_deg
    assert event.area.mean == pytest.approx(0.6)
    assert event.area.reach == WEAPON.radius_for(0.6)
    assert event.area.hand is Hand.RIGHT
    assert game.snapshot().right.phase is WeaponPhase.COOLDOWN


def test_release_after_t2_fires_a_circle():
    game = running()
    event, = cast(game, T2 + 0.2, right=0.35)
    assert event.area.shape is AttackShape.CIRCLE
    assert event.area.reach == WEAPON.levels[1].radius


def test_snapshot_shows_stage_time_to_next_stage_and_level():
    game = running()
    hold(game, 0.05, 0.25, right=0.8)
    weapon = game.snapshot().right
    assert (weapon.phase, weapon.stage) == (WeaponPhase.CHARGING, AttackStage.CHARGING)
    assert weapon.held == pytest.approx(0.2)
    assert weapon.next_stage_in == pytest.approx(T1 - 0.2)
    assert (weapon.level, weapon.radius, weapon.preview) == (4, WEAPON.levels[3].radius, None)
    hold(game, 0.3, 0.65, right=0.8)
    weapon = game.snapshot().right
    assert weapon.stage is AttackStage.CONE
    assert weapon.next_stage_in == pytest.approx(T2 - 0.6)
    assert weapon.preview.shape is AttackShape.CONE
    hold(game, 0.7, 1.25, right=0.8)
    weapon = game.snapshot().right
    assert weapon.stage is AttackStage.CIRCLE and weapon.next_stage_in is None
    assert weapon.preview.shape is AttackShape.CIRCLE
    assert weapon.preview.reach == weapon.radius


def test_past_t3_the_strength_is_the_best_t3_window():
    game = running()
    hold(game, 0.05, 1.05, right=0.2)              # weak for the first second of holding
    last = hold(game, 1.10, 0.05 + T3, right=0.9)
    assert game.snapshot().right.held == pytest.approx(T3)
    early = (0.2 * 1.05 + 0.9 * (T3 - 1.05)) / T3
    assert game.snapshot().right.mean == pytest.approx(early)
    assert game.snapshot().right.level == 2
    hold(game, last + 0.05, 2.70, right=0.9)        # the window [1.05, 2.65] is all strong
    weapon = game.snapshot().right
    assert weapon.mean == pytest.approx(0.9)
    assert (weapon.stage, weapon.level) == (AttackStage.CIRCLE, 4)
    sample(game, 2.75)
    event, = game.step(0)
    assert event.area.shape is AttackShape.CIRCLE
    assert event.area.mean == pytest.approx(0.9)


def test_past_t3_a_tiring_hand_keeps_its_best_level():
    game = running()
    hold(game, 0.05, 0.05 + T3, right=0.9)
    hold(game, 0.10 + T3, 3.5, right=0.2)
    weapon = game.snapshot().right
    assert weapon.mean == pytest.approx(0.9)
    assert weapon.level == 4


def test_first_full_window_counts_when_a_sample_steps_over_t3():
    game = running()
    for t in (0.1, 0.3, 0.5, 0.7, 0.9, 1.1, 1.3, 1.5):
        sample(game, t, right=1.0)
    sample(game, 1.6, right=0.2)                     # held 1.5 at full strength
    sample(game, 1.8, right=0.2)                     # held 1.7: the window steps over T3
    assert game.snapshot().right.mean == pytest.approx((1.5 + 0.2 * (T3 - 1.5)) / T3)


# ---- press confirmation, gaps and suspension -------------------------------------

def test_hysteresis_ignores_brief_press_and_keeps_confirmed_charge():
    game = running(press_confirm=0.06)
    sample(game, 0.1, right=0.8)
    sample(game, 0.13)
    assert game.snapshot().right.phase is WeaponPhase.IDLE
    sample(game, 0.2, right=0.8)
    sample(game, 0.26, right=0.8)
    assert game.snapshot().right.phase is WeaponPhase.CHARGING
    sample(game, 0.4, right=0.15)
    assert game.snapshot().right.phase is WeaponPhase.CHARGING


def test_stage_times_start_from_the_confirmation_sample():
    game = running(press_confirm=0.06)
    for t in (0.1, 0.18, 0.38, 0.5):
        sample(game, t, right=1)
    sample(game, nextafter(0.18 + T1, 0))
    assert game.step(0) == ()
    assert game.snapshot().right.phase is WeaponPhase.IDLE


def test_confirmation_samples_are_excluded_from_force_mean():
    game = running(press_confirm=0.06)
    sample(game, 0.1, right=1)
    for t in (0.18, 0.38, 0.58, 0.78):
        sample(game, t, right=0.4)
    sample(game, 0.98)
    event, = game.step(0)
    assert event.area.mean == pytest.approx(0.4)


def test_render_time_duplicate_and_invalid_samples_do_not_advance_charge():
    game = running()
    sample(game, 0.1, right=0.7)
    sample(game, 0.2, right=0.7)
    for _ in range(50):
        assert not sample(game, 0.2, right=0.7)
        game.step(0.02)
    assert not sample(game, 0.2)
    assert not sample(game, 0.1, right=0.7)
    assert not sample(game, float("inf"), right=0.7)
    assert not sample(game, 0.3, right=float("nan"))
    assert not sample(game, 0.3, left=-0.1)
    assert game.snapshot().right.held == pytest.approx(0.1)
    assert sample(game, 0.31, right=0.7)


def test_input_outside_finite_float_range_is_rejected():
    game = running()
    assert not sample(game, 10 ** 400, right=0.7)
    assert not sample(game, 0.1, right=10 ** 400)
    assert sample(game, 0.1, right=0.7)


def test_gap_cancels_even_a_circle_and_requires_neutral():
    game = running()
    last = hold(game, 0.05, T2 + 0.1, right=1)
    assert game.snapshot().right.stage is AttackStage.CIRCLE
    sample(game, last + 0.4, right=1)
    assert game.snapshot().right.phase is WeaponPhase.IDLE
    assert not game.snapshot().right.armed
    sample(game, last + 0.45)
    assert game.step(0) == ()
    assert game.snapshot().right.armed


def test_start_and_resume_do_not_wait_for_rest_but_a_squeezed_hand_arms_only_once_relaxed():
    game = GameSimulation(GameConfig(spawn_interval=None))
    sample(game, 0, right=0.8)
    assert game.start()                                 # Space no longer waits for the hands to relax
    state = game.snapshot()
    assert state.left.armed and not state.right.armed
    hold(game, 0.05, 0.6, right=0.8)                    # the squeeze held through the start never charges
    state = game.snapshot()
    assert state.right.phase is WeaponPhase.IDLE and not state.right.armed
    sample(game, 0.65)
    assert game.snapshot().right.armed
    for t in (0.7, 0.76, 0.9, 1.1, 1.3):
        sample(game, t, right=1)
    assert game.snapshot().right.stage is AttackStage.CONE
    assert game.pause()
    assert game.snapshot().right.phase is WeaponPhase.IDLE
    assert not game.snapshot().right.armed
    assert game.step(1) == ()
    sample(game, 1.4, right=1)                          # still squeezing
    assert game.resume()
    state = game.snapshot()
    assert state.phase is GamePhase.RUNNING
    assert state.left.armed and not state.right.armed
    game.restart()
    assert game.snapshot().phase is GamePhase.WAITING
    assert not sample(game, 1.4)                        # input time never rewinds
    assert game.start()                                 # no sample since the restart: neither hand arms yet
    state = game.snapshot()
    assert not state.left.armed and not state.right.armed
    sample(game, 1.5)
    state = game.snapshot()
    assert state.left.armed and state.right.armed
    assert state.stats.shots == 0


# ---- two-hand grip: start or resume without Space ------------------------------

GRIP = GameConfig().grip_start_strength


def waiting():
    return GameSimulation(GameConfig(track=Track(((0, 0), (100, 0))), spawn_interval=None, press_confirm=0))


def test_grip_strength_is_the_top_weapon_level():
    assert GRIP == WEAPON.levels[-1].min_strength == 0.70


def test_both_hands_held_at_the_top_level_for_the_grip_time_start_the_game():
    game = waiting()
    sample(game, 0)
    hold(game, 0.05, 1.0, left=0.8, right=GRIP)
    assert game.snapshot().start_grip == pytest.approx(0.95)
    assert not game.grip_start()
    assert game.snapshot().phase is GamePhase.WAITING
    sample(game, 1.1, left=0.8, right=GRIP)
    assert game.snapshot().start_grip == 1.0
    assert game.grip_start()
    assert game.snapshot().phase is GamePhase.RUNNING
    assert game.snapshot().start_grip == 0.0
    assert not game.grip_start()


def jitter(game, start, end, high=0.95, low=0.55, step=1 / 60):
    """Real EMG around a full squeeze: every other sample dips below the top level (means 0.75)."""
    t, i = start, 0
    while t <= end + 1e-9:
        left, right = (high, low) if i % 2 else (low, high)
        assert sample(game, t, left=left, right=right)
        t, i = round(t + step, 10), i + 1


def test_a_jittery_full_squeeze_starts_the_game():
    # Each hand's mean over the hold is at the top level even though no two samples in a row are.
    game = waiting()
    sample(game, 0)
    jitter(game, 0.05, 0.9)
    assert 0.8 < game.snapshot().start_grip < 1
    assert not game.grip_start()
    jitter(game, 0.9 + 1 / 60, 1.1)
    assert game.grip_start()
    assert game.snapshot().phase is GamePhase.RUNNING


def test_a_squeeze_that_dips_while_held_through_a_pause_does_not_resume():
    game = waiting()
    sample(game, 0)
    assert game.start()
    hold(game, 0.05, 0.5, left=0.9, right=0.9)
    assert game.pause()
    hold(game, 0.55, 1.0, left=0.9, right=0.9)
    sample(game, 1.05, left=0.5, right=0.9)             # EMG jitter below the top level is not a release
    hold(game, 1.1, 3.0, left=0.9, right=0.9)
    assert game.snapshot().start_grip == 0.0
    assert not game.grip_start()
    assert game.snapshot().phase is GamePhase.PAUSED


@pytest.mark.parametrize("left, right", [(0.65, 1), (0.5, 0.5)])
def test_a_grip_below_the_top_level_fills_part_of_the_bar_but_never_starts(left, right):
    game = waiting()
    sample(game, 0)
    hold(game, 0.05, 3.0, left=left, right=right)
    assert game.snapshot().start_grip == pytest.approx(min(left, right) / GRIP)
    assert not game.grip_start()


def test_releasing_a_hand_or_a_sample_gap_restarts_the_grip():
    game = waiting()
    sample(game, 0)
    hold(game, 0.05, 0.8, left=0.9, right=0.9)
    sample(game, 0.85, left=0.05, right=0.9)           # the left hand lets go (below force_off)
    assert game.snapshot().start_grip == 0.0
    hold(game, 0.9, 1.5, left=0.9, right=0.9)
    assert game.snapshot().start_grip == pytest.approx(0.6)
    sample(game, 1.5 + 0.3, left=0.9, right=0.9)       # longer than max_sample_gap
    assert game.snapshot().start_grip == 0.0
    assert not game.grip_start()


def test_a_squeeze_held_through_a_pause_or_restart_does_not_count():
    game = waiting()
    sample(game, 0)
    assert game.start()
    hold(game, 0.05, 0.5, left=0.9, right=0.9)
    assert game.pause()
    hold(game, 0.55, 2.0, left=0.9, right=0.9)          # still squeezing from the run
    assert game.snapshot().start_grip == 0.0
    assert not game.grip_start()
    sample(game, 2.05, left=0, right=0.9)               # let go, then grip again
    hold(game, 2.1, 3.2, left=0.9, right=0.9)
    assert game.grip_start()
    assert game.snapshot().phase is GamePhase.RUNNING
    game.restart()
    hold(game, 3.25, 5.0, left=0.9, right=0.9)
    assert game.snapshot().start_grip == 0.0
    assert not game.grip_start()


def test_after_a_grip_start_the_hands_arm_only_once_relaxed():
    game = waiting()
    sample(game, 0)
    hold(game, 0.05, 1.1, left=0.9, right=0.9)
    assert game.grip_start()
    last = hold(game, 1.15, 1.15 + T2 + 0.2, left=0.9, right=0.9)
    state = game.snapshot()
    assert state.right.phase is WeaponPhase.IDLE and not state.right.armed
    assert state.left.phase is WeaponPhase.IDLE and not state.left.armed
    sample(game, last + 0.05)                           # relaxed
    assert game.step(0) == ()
    assert game.snapshot().stats.shots == 0
    assert game.snapshot().right.armed and game.snapshot().left.armed
    hold(game, last + 0.1, last + 0.1 + T1 + 0.1, right=1)
    assert game.snapshot().right.phase is WeaponPhase.CHARGING
    assert game.snapshot().right.stage is AttackStage.CONE


def test_pause_discards_released_but_unresolved_attack():
    game = running()
    last = hold(game, 0.05, T2, right=1)
    sample(game, last + 0.05)
    game.pause()
    sample(game, last + 0.1)
    assert game.resume()
    assert game.step(0) == ()
    assert game.snapshot().right.phase is WeaponPhase.IDLE


# ---- holding through a cooldown --------------------------------------------------

def test_holding_through_cooldown_charges_from_the_moment_it_ends():
    game = running()
    cast(game, T1 + 0.1, right=1)
    assert game.snapshot().right.cooldown_remaining == WEAPON.cooldown
    hold(game, T1 + 0.15, T1 + 0.3, right=1)        # pressed again during the cooldown
    assert game.snapshot().right.phase is WeaponPhase.COOLDOWN
    assert game.snapshot().right.held == 0
    game.step(WEAPON.cooldown - 0.1)
    assert game.snapshot().right.phase is WeaponPhase.COOLDOWN
    game.step(0.1)                                   # cooldown ends while still held
    assert game.snapshot().right.phase is WeaponPhase.CHARGING
    assert game.snapshot().right.held == 0
    restart = T1 + 0.35
    last = hold(game, restart, restart + T1 + 0.05, right=1)
    weapon = game.snapshot().right
    assert weapon.held == pytest.approx(last - restart)
    assert weapon.stage is AttackStage.CONE
    sample(game, last + 0.05)
    event, = game.step(0)
    assert event.area.shape is AttackShape.CONE
    assert game.snapshot().stats.shots == 2


def test_releasing_before_the_cooldown_ends_leaves_the_hand_idle():
    game = running()
    cast(game, T1 + 0.1, right=1)
    hold(game, T1 + 0.15, T1 + 0.3, right=1)
    sample(game, T1 + 0.35)
    game.step(WEAPON.cooldown)
    weapon = game.snapshot().right
    assert weapon.phase is WeaponPhase.IDLE and weapon.armed
    sample(game, T1 + 0.4, right=1)
    assert game.snapshot().right.phase is WeaponPhase.CHARGING


def test_left_hand_also_charges_when_its_cooldown_ends_mid_hold():
    game = running()
    hold(game, 0.05, 1.05, left=1)
    sample(game, 1.10)
    game.step(0)
    boost = UTILITY_WEAPONS[UtilityWeapon.BOOST]
    assert game.snapshot().boost_remaining == pytest.approx(boost.max_duration)
    sample(game, 1.15, left=1)
    game.step(boost.max_duration)                    # the effect runs first
    assert game.snapshot().left.phase is WeaponPhase.COOLDOWN
    game.step(boost.cooldown)
    assert game.snapshot().left.phase is WeaponPhase.CHARGING
    sample(game, 1.20, left=1, brain=BrainState.RELAX)
    sample(game, 1.40, left=1, brain=BrainState.RELAX)
    left = game.snapshot().left
    assert left.kind is UtilityWeapon.BOOST and left.locked
    assert left.charge == pytest.approx(0.2 / boost.charge_time)


# ---- left hand -------------------------------------------------------------------

@pytest.mark.parametrize("brain, kind", [
    (BrainState.RELAX, UtilityWeapon.BOOST),
    (BrainState.FOCUS, UtilityWeapon.BOOST),
    (BrainState.STROOP, UtilityWeapon.BOOST),
])
def test_left_hand_uses_boost_in_low_fog(brain, kind):
    game = running()
    sample(game, 0.01, brain=brain)
    assert game.snapshot().left.kind is kind and not game.snapshot().left.locked
    hold(game, 0.05, 0.80, left=1, brain=brain)
    left = game.snapshot().left
    assert (left.phase, left.kind, left.locked) == (WeaponPhase.CHARGING, kind, True)
    definition = UTILITY_WEAPONS[kind]
    target = game.config.speed_for(brain) * definition.charge_speed_multiplier
    assert game.snapshot().target_speed == pytest.approx(target)
    sample(game, 0.85, brain=brain)
    events = game.step(0)
    shield = kind is UtilityWeapon.SHIELD
    assert [event.kind for event in events] == [EventKind.SHIELD if shield else EventKind.BOOST]
    assert events[0].pos == game.snapshot().cart_pos
    duration = definition.max_duration * 0.8 / definition.charge_time
    strength = definition.max_strength * 0.8 / definition.charge_time
    state = game.snapshot()
    remaining = state.shield_remaining if shield else state.boost_remaining
    other = state.boost_remaining if shield else state.shield_remaining
    assert remaining == pytest.approx(duration)
    assert other == 0
    assert state.left.kind is kind and state.left.active_remaining == pytest.approx(duration)
    assert state.stats.shots == 0
    if shield:
        assert (state.shield_reach, state.boost_strength) == (pytest.approx(game.config.cart_radius + strength), 0)
    else:
        assert (state.shield_reach, state.boost_strength) == (0, pytest.approx(strength))
    game.step(duration + 0.01)                       # both fields fall back to 0 when the effect ends
    assert (game.snapshot().shield_reach, game.snapshot().boost_strength) == (0, 0)


@pytest.mark.parametrize("initial_fog, changed_fog, original, next_kind, event_kind", [
    (0.0, 0.85, UtilityWeapon.BOOST, UtilityWeapon.SHIELD, EventKind.BOOST),
    (0.85, 0.0, UtilityWeapon.SHIELD, UtilityWeapon.BOOST, EventKind.SHIELD),
])
def test_fog_switch_waits_until_left_hand_releases(initial_fog, changed_fog, original, next_kind, event_kind):
    game = running(monster_speed=0)
    game._change_fog(initial_fog - game.snapshot().fog)
    hold(game, 0.05, 0.60, left=1)
    charge = game.snapshot().left.charge
    game._change_fog(changed_fog - game.snapshot().fog)
    game._change_fog(0.65 - game.snapshot().fog)
    left = game.snapshot().left
    assert (left.phase, left.kind, left.locked) == (WeaponPhase.CHARGING, original, True)
    assert left.charge == pytest.approx(charge)
    sample(game, 0.65, brain=BrainState.STROOP)
    assert [event.kind for event in game.step(0)] == [event_kind]
    assert game.snapshot().left.kind is original
    game.step(game.snapshot().left.active_remaining + 0.01)
    assert game.snapshot().left.kind is next_kind


def test_waiting_fog_carries_into_the_round_without_advancing_the_world():
    game = GameSimulation()
    before = game.snapshot()
    hold(game, 0.0, 3.5)
    prepared = game.snapshot()
    assert prepared.fog >= 0.60
    assert prepared.left.kind is UtilityWeapon.BOOST
    assert (prepared.elapsed, prepared.cart_s, prepared.monster_s) == (
        before.elapsed, before.cart_s, before.monster_s
    )
    assert game.start()
    assert game.snapshot().fog == prepared.fog


def test_left_hand_release_below_min_charge_does_nothing():
    game = running()
    sample(game, 0.05, left=1)
    sample(game, 0.10)
    game.step(0)
    assert game.snapshot().left.phase is WeaponPhase.IDLE
    assert game.snapshot().boost_remaining == 0


def test_high_fog_allows_both_hands_to_charge():
    game = running()
    game.step(5)
    assert game.snapshot().fog >= 0.6
    hold(game, 0.05, 0.5, left=1, right=1)
    state = game.snapshot()
    assert state.left.phase is WeaponPhase.CHARGING
    assert state.right.phase is WeaponPhase.CHARGING


# ---- targeting -------------------------------------------------------------------

def test_cone_autoaims_at_nearest_ghost_behind_cart():
    game = running()
    game.add_ghost(Ghost(2, GHOST_TAG, (7, 4)))
    game.add_ghost(Ghost(1, GHOST_TAG, (7, -4)))
    hold(game, 0.05, T1 + 0.1, right=1)
    preview = game.snapshot().right.preview
    sample(game, T1 + 0.15)
    event, = (event for event in game.step(0) if event.kind is EventKind.ATTACK)
    assert event.area.direction == pytest.approx((-0.6, -0.8))
    assert event.area == preview
    assert event.ghost_id == 1
    assert event.pos == (7, -4)
    assert {ghost.id for ghost in game.snapshot().ghosts} == {2}


def test_circle_banishes_every_ghost_within_its_radius():
    game = running()
    radius = WEAPON.radius_for(1.0)
    game.add_ghost(Ghost(1, GHOST_TAG, (12, 0)))
    game.add_ghost(Ghost(2, "any-tag", (10, -3)))
    game.add_ghost(Ghost(3, GHOST_TAG, (10 - radius - 0.29, 0)))
    game.add_ghost(Ghost(4, GHOST_TAG, (10 + radius + 0.5, 0)))
    attack, *banished = cast(game, T2 + 0.1, right=1)
    assert attack.area.shape is AttackShape.CIRCLE
    assert attack.ghost_id == 1
    assert [event.ghost_id for event in banished] == [1, 2, 3]
    assert {ghost.id for ghost in game.snapshot().ghosts} == {4}
    assert game.snapshot().stats.banished == 3
    assert game.snapshot().stats.shots == 1


def test_attack_recoil_slows_the_cart_after_a_short_delay():
    game = running()
    cast(game, T1 + 0.1, right=1)
    game.step(ATTACK_SLOW_DELAY + 0.01)
    assert game.snapshot().target_speed == pytest.approx(game.config.v_focus * 0.55)
    game.step(WEAPON.recoil)
    assert game.snapshot().target_speed == pytest.approx(game.config.v_focus)


# ---- rail, chase and ghosts ------------------------------------------------------

@pytest.mark.parametrize("brain", list(BrainState))
def test_brain_state_controls_speed_target(brain):
    game = running(cart_accel=100)
    assert game.snapshot().chase_gap == 10
    assert game.snapshot().brain is BrainState.FOCUS
    sample(game, 0.1, brain=brain)
    game.step(1)
    target = game.config.speed_for(brain)
    assert game.snapshot().speed == pytest.approx(target)
    assert game.snapshot().target_speed == target


def test_finish_before_capture_wins_even_with_large_step():
    game = running(track=Track(((0, 0), (12, 0))), monster_initial_s=8)
    game.step(5)
    assert game.snapshot().phase is GamePhase.WON
    assert game.snapshot().cart_s == 12
    assert game.snapshot().chase_gap > 0.9


def test_capture_at_finish_has_priority():
    game = running(track=Track(((0, 0), (12, 0))), monster_initial_s=8.1,
                   monster_speed=3, v_focus=2)
    game.step(1)
    assert game.snapshot().phase is GamePhase.LOST


def test_capture_freezes_the_world():
    game = running(monster_initial_s=9.0, monster_speed=5)
    events = game.step(1)
    assert events[-1].kind is EventKind.LOST
    state = game.snapshot()
    assert game.step(3) == ()
    assert game.snapshot() == state


def test_possession_sweeps_each_track_segment_and_refreshes_slow():
    game = running(track=Track(((0, 0), (12, 0), (12, 50))),
                   ghost_speed=0, monster_speed=0, v_focus=6, cart_accel=6)
    game.add_ghost(Ghost(10, GHOST_TAG, (12, 0)))
    events = game.step(1)
    assert [event.kind for event in events] == [EventKind.POSSESSION]
    assert game.snapshot().slow_remaining == 2.5
    assert game.snapshot().target_speed == pytest.approx(3.6)
    game.add_ghost(Ghost(11, GHOST_TAG, (12, 6)))
    game.step(1)
    state = game.snapshot()
    assert state.slow_remaining == 2.5
    assert state.target_speed == pytest.approx(3.6)
    assert state.stats.possessions == 2
    game.step(2.5)
    assert game.snapshot().slow_remaining == 0


def test_possession_drains_a_left_hand_charge_then_recharges_while_held():
    game = running(ghost_speed=0, monster_speed=0)
    boost = UTILITY_WEAPONS[UtilityWeapon.BOOST]
    drain = game.config.possession_drain_time
    hold(game, 0.05, 0.5, left=1)
    charge = game.snapshot().left.charge
    game.add_ghost(Ghost(1, GHOST_TAG, (10.5, 0)))
    assert [event.kind for event in game.step(0.01)] == [EventKind.POSSESSION]
    left = game.snapshot().left
    assert (left.phase, left.armed, left.charge) == (WeaponPhase.COOLDOWN, True, 0)
    assert left.draining == pytest.approx(charge)
    game.step(drain / 2)
    assert game.snapshot().left.draining == pytest.approx(charge / 2)
    sample(game, 0.55, left=1)                       # held through the drain: nothing accumulates
    assert game.snapshot().left.charge == 0
    game.step(drain / 2)
    left = game.snapshot().left
    assert (left.phase, left.draining) == (WeaponPhase.CHARGING, 0)
    hold(game, 0.60, 0.90, left=1)                   # the new charge starts once the drain reached 0
    assert game.snapshot().left.charge == pytest.approx(0.30 / boost.charge_time)
    sample(game, 0.95)
    assert [event.kind for event in game.step(0)] == [EventKind.BOOST]
    assert game.snapshot().boost_remaining == pytest.approx(boost.max_duration * 0.35 / boost.charge_time)


def test_releasing_during_a_possession_drain_fires_nothing():
    game = running(ghost_speed=0, monster_speed=0)
    drain = game.config.possession_drain_time
    hold(game, 0.05, 0.5, left=1)
    game.add_ghost(Ghost(1, GHOST_TAG, (10.5, 0)))
    game.step(0.01)
    sample(game, 0.55)                               # let go while the charge is falling
    assert game.step(0) == ()
    assert game.snapshot().left.draining > 0         # the bar keeps falling
    game.step(drain)
    state = game.snapshot()
    assert (state.left.phase, state.left.armed, state.left.draining) == (WeaponPhase.IDLE, True, 0)
    assert state.boost_remaining == 0 and state.shield_remaining == 0


def test_possession_while_a_left_press_is_still_confirming_does_not_drain():
    game = running(ghost_speed=0, monster_speed=0, press_confirm=0.06)
    sample(game, 0.05, left=1)                       # not charging yet
    game.add_ghost(Ghost(1, GHOST_TAG, (10.5, 0)))
    assert [event.kind for event in game.step(0.01)] == [EventKind.POSSESSION]
    left = game.snapshot().left
    assert (left.phase, left.draining) == (WeaponPhase.IDLE, 0)
    hold(game, 0.10, 0.50, left=1)
    assert game.snapshot().left.phase is WeaponPhase.CHARGING


def test_spawn_deterministic_single_type_and_leaves_reaction_time():
    # The demo route only spawns inside its pressure windows, so use the old open route.
    track = Track(((0, 0), (22, 0), (34, 8), (56, 8), (68, 20), (88, 20), (110, 35)))
    config = GameConfig(spawn_interval=0.1, track=track)
    games = [GameSimulation(config, seed=11) for _ in range(2)]
    for game in games:
        sample(game, 0)
        game.start()
        event, = game.step(0.1)
        assert event.kind is EventKind.SPAWN
        state = game.snapshot()
        ghost, = state.ghosts
        assert ghost.tag == GHOST_TAG
        assert ghost.pos == event.pos
        assert 1.6 <= game.track.distance(ghost.pos) <= 3.4
        distance = sqrt(sum((a - b) ** 2 for a, b in zip(ghost.pos, state.cart_pos)))
        approach = max(config.v_relax, config.v_focus, config.v_stroop) + ghost.speed
        before_contact = distance - config.cart_radius - config.ghost_radius
        assert before_contact / approach >= config.weapon.cone_time + config.reaction_time
    assert games[0].snapshot() == games[1].snapshot()


def test_spawn_projects_ahead_on_hairpin_track():
    track = Track(((0, 0), (35, 0), (35, 4), (0, 4)))
    config = GameConfig(track=track, cart_initial_s=37, spawn_interval=0.1,
                        v_relax=0, v_focus=0, v_stroop=0, ghost_speed=0, monster_speed=0)
    game = GameSimulation(config, seed=0)
    sample(game, 0)
    assert game.start()
    event, = game.step(0.1)
    assert event.kind is EventKind.SPAWN
    assert 6 <= track.project(event.pos) - 37 <= 11


def test_ghost_far_behind_despawns_and_snapshot_is_read_only():
    game = running(cart_initial_s=25)
    ghost = Ghost(1, GHOST_TAG, (6, 1))
    game.add_ghost(ghost)
    old_state = game.snapshot()
    with pytest.raises(FrozenInstanceError):
        old_state.ghosts[0].pos = (100, 0)
    event, = game.step(0)
    assert event.kind is EventKind.DESPAWN
    assert game.snapshot().ghosts == ()
    assert old_state.ghosts == (ghost,)
