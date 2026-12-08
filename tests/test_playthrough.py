"""End-to-end rule checks using the same normalized input as the keyboard."""

from math import hypot

from rail_escape.model import AttackStage, BrainState, EventKind, GamePhase, InputFrame, WeaponPhase
from rail_escape.simulation import GameSimulation

STRENGTH = 0.8
SHIELD_DISTANCE = 4.0


def bot_forces(snapshot) -> tuple[float, float]:
    """Right: hold to the circle, release once a ghost is inside it. Left: use the selected ability when a ghost is near."""
    x, y = snapshot.cart_pos
    distances = [hypot(ghost.pos[0] - x, ghost.pos[1] - y) for ghost in snapshot.ghosts]
    nearest = min(distances, default=float("inf"))

    right = snapshot.right
    if right.phase is WeaponPhase.CHARGING and right.stage is AttackStage.CIRCLE:
        right_force = 0.0 if nearest <= right.radius * 0.9 else STRENGTH
    elif right.phase is WeaponPhase.IDLE and not right.armed:
        right_force = 0.0
    else:
        right_force = STRENGTH          # also held through the cooldown: charging resumes as it ends

    left = snapshot.left
    if left.phase is WeaponPhase.CHARGING:
        left_force = 0.0 if left.charge >= 1.0 else STRENGTH
    elif left.phase is WeaponPhase.IDLE and left.armed and nearest <= SHIELD_DISTANCE:
        left_force = STRENGTH
    else:
        left_force = 0.0
    return left_force, right_force


def test_relaxed_player_can_finish_with_the_weapon_and_boost():
    """A legal hold/release player can complete the seeded demo course."""
    game = GameSimulation(seed=7)
    game.apply_input(InputFrame(0.0, BrainState.RELAX, 0.0, 0.0))
    assert game.start()
    attacks = boosts = 0
    for tick in range(1, 12001):    # 200 s: the bot needs about 157 s on the redesigned route
        snapshot = game.snapshot()
        if snapshot.phase in (GamePhase.WON, GamePhase.LOST):
            break
        game.apply_input(InputFrame(tick / 60, BrainState.RELAX, *bot_forces(snapshot)))
        attacks += sum(event.kind is EventKind.ATTACK for event in game.step(1 / 60))
        boosts += snapshot.boost_remaining == 0 and game.snapshot().boost_remaining > 0
    final = game.snapshot()
    assert final.phase is GamePhase.WON, (final.progress, final.stats, final.chase_gap)
    assert attacks >= 2
    assert boosts >= 1


def test_stroop_without_defence_is_caught_and_terminal_world_freezes():
    game = GameSimulation(seed=7)
    game.apply_input(InputFrame(0.0, BrainState.STROOP, 0.0, 0.0))
    assert game.start()
    for tick in range(1, 3601):
        game.apply_input(InputFrame(tick / 60, BrainState.STROOP, 0.0, 0.0))
        game.step(1 / 60)
        if game.snapshot().phase is GamePhase.LOST:
            break
    assert game.snapshot().phase is GamePhase.LOST
    before = game.snapshot()
    game.step(5.0)
    after = game.snapshot()
    assert after.cart_s == before.cart_s
    assert after.monster_s == before.monster_s
