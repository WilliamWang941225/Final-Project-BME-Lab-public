from dataclasses import FrozenInstanceError, replace
from math import nextafter, sqrt

import pytest

from rail_escape import (
    AttackArea,
    BrainState,
    EventKind,
    GameConfig,
    GamePhase,
    GameSimulation,
    Ghost,
    Hand,
    InputFrame,
    Track,
    WeaponPhase,
)
from rail_escape.geometry import AttackPattern, AttackShape


def sample(game, t, left=0, right=0, brain=BrainState.FOCUS):
    return game.apply_input(InputFrame(t, brain, left, right))


def running(**options):
    config = GameConfig(track=Track(((0, 0), (100, 0))), spawn_interval=None, press_confirm=0)
    game = GameSimulation(replace(config, **options))
    sample(game, 0)
    assert game.start()
    return game


def hold_both(game):
    for tick in range(1, 8):
        assert sample(game, tick / 5, left=1, right=1)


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


@pytest.mark.parametrize("changes", [{"force_on": 0.05}, {"cart_initial_s": -1}, {"monster_speed": -1}, {"spawn_interval": 0}, {"press_confirm": 2}])
def test_invalid_config_raises(changes):
    with pytest.raises(ValueError):
        GameConfig(**changes)


def test_charge_clips_crossing_interval_and_freezes_weighted_mean():
    game = running(left_weapon=replace(GameConfig().left_weapon, charge_time=1.0))
    for t, strength in [(0.1, 0.4), (0.35, 0.4), (0.6, 0.8), (0.85, 0.8), (1.05, 0.8)]:
        assert sample(game, t, left=strength)
    assert game.snapshot().left_weapon.phase is WeaponPhase.CHARGING
    assert sample(game, 1.25, left=1)
    weapon = game.snapshot().left_weapon
    assert weapon.phase is WeaponPhase.READY
    assert weapon.charge == 1
    assert weapon.mean == pytest.approx(0.6)
    assert sample(game, 1.45, left=0.4)
    assert game.snapshot().left_weapon.mean == pytest.approx(0.6)
    assert sample(game, 1.5)
    event, = game.step(0)
    assert event.area.reach == pytest.approx(2.92)


def test_release_just_before_deadline_cancels():
    game = running()
    for t in (0.1, 0.3, 0.5, 0.7):
        sample(game, t, left=1)
    sample(game, nextafter(0.9, 0))
    assert game.snapshot().left_weapon.phase is WeaponPhase.IDLE
    assert game.step(0) == ()


def test_hysteresis_ignores_brief_press_and_keeps_confirmed_charge():
    game = running(press_confirm=0.06)
    sample(game, 0.1, left=0.8)
    sample(game, 0.13)
    assert game.snapshot().left_weapon.phase is WeaponPhase.IDLE
    sample(game, 0.2, left=0.8)
    sample(game, 0.26, left=0.8)
    assert game.snapshot().left_weapon.phase is WeaponPhase.CHARGING
    sample(game, 0.4, left=0.15)
    assert game.snapshot().left_weapon.phase is WeaponPhase.CHARGING


def test_charge_deadline_starts_from_confirmation_sample():
    game = running(press_confirm=0.06)
    for t in (0.1, 0.18, 0.38, 0.58, 0.78):
        sample(game, t, left=1)
    sample(game, 0.91)
    assert game.step(0) == ()
    assert game.snapshot().left_weapon.phase is WeaponPhase.IDLE


def test_confirmation_samples_are_excluded_from_force_mean():
    game = running(press_confirm=0.06)
    sample(game, 0.1, left=1)
    for t in (0.18, 0.38, 0.58, 0.78):
        sample(game, t, left=0.4)
    sample(game, 0.98)
    event, = game.step(0)
    assert event.area.mean == pytest.approx(0.4)


def test_weapons_charge_independently():
    game = running()
    for tick in range(1, 6):
        sample(game, tick / 5, left=1, right=0.8)
    state = game.snapshot()
    assert state.left_weapon.phase is WeaponPhase.READY
    assert state.right_weapon.phase is WeaponPhase.CHARGING
    sample(game, 1.1, right=0.8)
    event, = game.step(0)
    assert event.area.hand is Hand.LEFT
    assert game.snapshot().right_weapon.phase is WeaponPhase.CHARGING


def test_render_time_duplicate_and_invalid_samples_do_not_advance_charge():
    game = running()
    sample(game, 0.1, left=0.7)
    sample(game, 0.2, left=0.7)
    for _ in range(50):
        assert not sample(game, 0.2, left=0.7)
        game.step(0.02)
    assert not sample(game, 0.2)
    assert not sample(game, 0.1, left=0.7)
    assert not sample(game, float("inf"), left=0.7)
    assert not sample(game, 0.3, left=float("nan"))
    assert not sample(game, 0.3, right=-0.1)
    assert game.snapshot().left_weapon.charge == pytest.approx(0.125)
    assert sample(game, 0.31, left=0.7)


def test_input_outside_finite_float_range_is_rejected():
    game = running()
    assert not sample(game, 10 ** 400, left=0.7)
    assert not sample(game, 0.1, left=10 ** 400)
    assert sample(game, 0.1, left=0.7)


def test_gap_cancels_even_ready_weapon_and_requires_neutral():
    game = running()
    hold_both(game)
    assert game.snapshot().left_weapon.phase is WeaponPhase.READY
    sample(game, 1.8, left=1, right=1)
    assert game.snapshot().left_weapon.phase is WeaponPhase.IDLE
    assert not game.snapshot().left_weapon.armed
    sample(game, 2)
    assert game.step(0) == ()
    assert game.snapshot().left_weapon.armed


def test_cooldown_requires_low_input_to_rearm():
    game = running()
    hold_both(game)
    sample(game, 1.5)
    assert len(game.step(0)) == 2
    sample(game, 1.6, left=0.8)
    game.step(0.8)
    state = game.snapshot()
    assert state.left_weapon.phase is WeaponPhase.IDLE
    assert not state.left_weapon.armed
    assert state.right_weapon.armed
    sample(game, 1.7, left=0.8, right=0.8)
    sample(game, 1.8, left=0.8, right=0.8)
    assert game.snapshot().left_weapon.phase is WeaponPhase.IDLE
    assert game.snapshot().right_weapon.phase is WeaponPhase.CHARGING
    sample(game, 1.9)
    assert game.snapshot().left_weapon.armed


def test_waiting_pause_and_restart_require_fresh_neutral():
    game = GameSimulation()
    assert not game.start()
    sample(game, 0, left=0.8)
    assert not game.start()
    sample(game, 0.1)
    assert game.start()
    for t in (0.2, 0.26, 0.4, 0.6, 0.8, 1.0):
        sample(game, t, left=1, right=1)
    sample(game, 1.07, right=1)
    assert len(game.step(0)) == 1
    assert game.pause()
    assert game.snapshot().right_weapon.phase is WeaponPhase.IDLE
    assert not game.snapshot().right_weapon.armed
    assert game.step(1) == ()
    assert game.snapshot().left_weapon.cooldown_remaining == 0.6
    assert not game.resume()
    sample(game, 1.08, right=1)
    assert not game.resume()
    sample(game, 1.09)
    assert game.resume()
    assert game.snapshot().right_weapon.armed
    game.restart()
    assert game.snapshot().phase is GamePhase.WAITING
    assert not sample(game, 1.09)
    assert not game.start()
    sample(game, 1.1)
    assert game.start()
    assert game.snapshot().stats.shots == 0


def test_pause_discards_released_but_unresolved_attack():
    game = running()
    hold_both(game)
    sample(game, 1.5)
    game.pause()
    sample(game, 1.6)
    assert game.resume()
    assert game.step(0) == ()
    assert game.snapshot().left_weapon.phase is WeaponPhase.IDLE


def test_circle_reaches_inclusive_ghost_hitbox():
    area = AttackPattern(AttackShape.CIRCLE, 1, 4.2).build_area((0, 0), (1, 0), Hand.LEFT, "bell", 1)
    assert area.intersects_circle((4.5, 0), 0.3)
    assert not area.intersects_circle((4.50001, 0), 0.3)


def test_cone_reaches_inclusive_arc_and_side_with_ghost_hitbox():
    pattern = AttackPattern(AttackShape.CONE, 1.5, 6, angle_deg=90, force_exponent=0.5)
    area = pattern.build_area((0, 0), (0, 1), Hand.RIGHT, "lantern", 1)
    offset = 0.3 / sqrt(2)
    assert area.intersects_circle((2 + offset, 2 - offset), 0.3)
    assert not area.intersects_circle((2 + offset + 1e-5, 2 - offset), 0.3)
    assert area.intersects_circle((0, 6.3), 0.3)
    assert not area.intersects_circle((0, -1), 0.3)
    assert pattern.build_area((0, 0), (0, 1), Hand.RIGHT, "lantern", 0.25).reach == 3.75


def test_custom_attack_strategy_uses_one_reach_for_preview_and_cast():
    class DirectionalCircle:
        max_reach = 5.0

        def build_area(self, origin, direction, hand, tag, mean):
            reach = 3.0 if direction[0] > 0 and mean < 0.75 else self.max_reach
            return AttackArea(origin, direction, AttackShape.CIRCLE, reach, None, hand, tag, mean)

    definition = replace(GameConfig().left_weapon, pattern=DirectionalCircle())
    game = running(track=Track(((0, 0), (0, 100))), left_weapon=definition)
    game.add_ghost(Ghost(1, "bell", (3.2, 10)))
    for tick in range(1, 6):
        sample(game, tick / 5, left=0.6)
    weapon = game.snapshot().left_weapon
    assert weapon.phase is WeaponPhase.READY
    assert weapon.max_reach == 5.0
    assert weapon.reach == 3.0
    sample(game, 1.1)
    event, = (event for event in game.step(0) if event.kind is EventKind.ATTACK)
    assert event.area.reach == weapon.reach
    assert event.ghost_id == 1


def test_lantern_autoaims_at_nearest_compatible_ghost_behind_cart():
    game = running()
    game.add_ghost(Ghost(2, "lantern", (7, 4)))
    game.add_ghost(Ghost(1, "lantern", (7, -4)))
    game.add_ghost(Ghost(3, "bell", (10, 2)))
    hold_both(game)
    sample(game, 1.5, left=1)
    event, = (event for event in game.step(0) if event.kind is EventKind.ATTACK)
    assert event.area.direction == pytest.approx((-0.6, -0.8))
    assert event.ghost_id == 1
    assert event.pos == (7, -4)
    assert {ghost.id for ghost in game.snapshot().ghosts} == {2, 3}


@pytest.mark.parametrize(("hand", "tag", "other_tag"), [
    (Hand.LEFT, "bell", "lantern"),
    (Hand.RIGHT, "lantern", "bell"),
])
def test_cast_banishes_all_matching_ghosts_in_area(hand, tag, other_tag):
    game = running()
    game.add_ghost(Ghost(1, tag, (12, 0)))
    game.add_ghost(Ghost(2, tag, (13, 0.4)))
    game.add_ghost(Ghost(3, other_tag, (12, 0.2)))
    game.add_ghost(Ghost(4, tag, (18, 0)))
    hold_both(game)
    sample(game, 1.5, left=0 if hand is Hand.LEFT else 1, right=0 if hand is Hand.RIGHT else 1)
    event, = (event for event in game.step(0) if event.kind is EventKind.ATTACK)
    assert event.ghost_id == 1
    assert {ghost.id for ghost in game.snapshot().ghosts} == {3, 4}
    assert game.snapshot().stats.banished == 2


def test_simultaneous_overlapping_casts_count_each_ghost_once():
    game = running(right_weapon=replace(GameConfig().right_weapon, tag="bell"))
    game.add_ghost(Ghost(1, "bell", (12, 0)))
    game.add_ghost(Ghost(2, "bell", (13, 0.5)))
    hold_both(game)
    sample(game, 1.5)
    left, right, *banishments = game.step(0)
    assert (left.ghost_id, right.ghost_id) == (1, 1)
    assert [(event.kind.value, event.ghost_id, event.pos, event.area) for event in banishments] == [
        ("banish", 1, (12, 0), None),
        ("banish", 2, (13, 0.5), None),
    ]
    state = game.snapshot()
    assert state.ghosts == ()
    assert state.stats.banished == 2
    assert state.stats.shots == 2


def test_simultaneous_attacks_share_origin_and_sum_recoil():
    game = running()
    game.add_ghost(Ghost(2, "bell", (11, 1)))
    game.add_ghost(Ghost(1, "bell", (11, -1)))
    game.add_ghost(Ghost(3, "lantern", (14, 0)))
    game.add_ghost(Ghost(4, "other", (10.9, 0)))
    hold_both(game)
    sample(game, 1.5)
    left, right = (event for event in game.step(0) if event.kind is EventKind.ATTACK)
    assert (left.area.origin, right.area.origin) == ((10, 0), (10, 0))
    assert (left.ghost_id, right.ghost_id) == (1, 3)
    assert game.snapshot().cart_s == pytest.approx(7.9)
    assert {ghost.id for ghost in game.snapshot().ghosts} == {4}
    assert game.snapshot().stats.banished == 3
    assert game.step(0) == ()


def test_wrong_tag_still_spends_shot_and_recoil():
    game = running()
    game.add_ghost(Ghost(1, "lantern", (12, 0)))
    for tick in range(1, 6):
        sample(game, tick / 5, left=1)
    sample(game, 1.1)
    event, = game.step(0)
    assert event.kind is EventKind.ATTACK
    assert event.ghost_id is None
    assert game.snapshot().cart_s == pytest.approx(9.1)
    assert game.snapshot().left_weapon.phase is WeaponPhase.COOLDOWN
    assert game.snapshot().ghosts[0].id == 1


@pytest.mark.parametrize("brain,target", [(BrainState.RELAX, 2.8), (BrainState.FOCUS, 2.2), (BrainState.STROOP, 1.4)])
def test_brain_state_controls_speed_target(brain, target):
    game = running()
    assert game.snapshot().chase_gap == 10
    assert game.snapshot().brain is BrainState.FOCUS
    sample(game, 0.1, brain=brain)
    game.step(1)
    assert game.snapshot().speed == pytest.approx(target)
    assert game.snapshot().target_speed == target


def test_recoil_clamps_before_interpolation_and_detects_capture():
    game = running(cart_initial_s=1)
    hold_both(game)
    sample(game, 1.5)
    events = game.step(0)
    state = game.snapshot()
    assert state.cart_s == 0
    assert state.cart_pos == (0, 0)
    assert state.phase is GamePhase.LOST
    assert events[-1].kind is EventKind.LOST
    assert game.step(3) == ()
    assert game.snapshot() == state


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


def test_possession_sweeps_each_track_segment_and_refreshes_slow():
    game = running(track=Track(((0, 0), (12, 0), (12, 50))),
                   ghost_speed=0, monster_speed=0, v_focus=6, cart_accel=6)
    game.add_ghost(Ghost(10, "bell", (12, 0)))
    events = game.step(1)
    assert [event.kind for event in events] == [EventKind.POSSESSION]
    assert game.snapshot().slow_remaining == 2.5
    assert game.snapshot().target_speed == pytest.approx(3.6)
    game.add_ghost(Ghost(11, "bell", (12, 6)))
    game.step(1)
    state = game.snapshot()
    assert state.slow_remaining == 2.5
    assert state.target_speed == pytest.approx(3.6)
    assert state.stats.possessions == 2
    game.step(2.5)
    assert game.snapshot().slow_remaining == 0


def test_recoil_sweeps_contacts_ahead_of_new_recoil_position():
    game = running(ghost_speed=0)
    game.add_ghost(Ghost(1, "other", (9, 0)))
    hold_both(game)
    sample(game, 1.5)
    events = game.step(0)
    assert [event.kind for event in events] == [EventKind.ATTACK, EventKind.ATTACK, EventKind.POSSESSION]
    assert game.snapshot().slow_remaining == 2.5


def test_spawn_deterministic_and_leaves_reaction_time():
    config = GameConfig(spawn_interval=0.1)
    games = [GameSimulation(config, seed=11) for _ in range(2)]
    for game in games:
        sample(game, 0)
        game.start()
        event, = game.step(0.1)
        assert event.kind is EventKind.SPAWN
        state = game.snapshot()
        ghost, = state.ghosts
        assert ghost.pos == event.pos
        assert 1.6 <= game.track.distance(ghost.pos) <= 3.4
        strength = config.left_weapon if ghost.tag == config.left_weapon.tag else config.right_weapon
        distance = sqrt(sum((a - b) ** 2 for a, b in zip(ghost.pos, state.cart_pos)))
        assert (distance - 0.65) / 4.05 >= strength.charge_time + 0.35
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
    ghost = Ghost(1, "bell", (6, 1))
    game.add_ghost(ghost)
    old_state = game.snapshot()
    with pytest.raises(FrozenInstanceError):
        old_state.ghosts[0].pos = (100, 0)
    event, = game.step(0)
    assert event.kind is EventKind.DESPAWN
    assert game.snapshot().ghosts == ()
    assert old_state.ghosts == (ghost,)
