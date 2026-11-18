"""End-to-end rule checks using the same normalized input as the keyboard."""

from math import hypot

from rail_escape.model import BrainState, EventKind, GamePhase, InputFrame, WeaponPhase
from rail_escape.simulation import GameSimulation


def test_relaxed_player_can_finish_with_both_charge_weapons():
    """A legal hold/release player can complete the seeded demo course."""
    game = GameSimulation(seed=7)
    game.apply_input(InputFrame(0.0, BrainState.RELAX, 0.0, 0.0))
    assert game.start()
    attacks = 0
    for tick in range(1, 7201):
        snapshot = game.snapshot()
        if snapshot.phase in (GamePhase.WON, GamePhase.LOST):
            break
        forces = []
        for weapon in (snapshot.left_weapon, snapshot.right_weapon):
            if weapon.phase is WeaponPhase.COOLDOWN:
                forces.append(0.0)
            elif weapon.phase is WeaponPhase.IDLE:
                forces.append(0.75 if weapon.armed else 0.0)
            elif weapon.phase is WeaponPhase.READY:
                reachable = any(
                    ghost.tag == weapon.tag
                    and hypot(
                        ghost.pos[0] - snapshot.cart_pos[0],
                        ghost.pos[1] - snapshot.cart_pos[1],
                    ) <= weapon.reach * 0.90
                    for ghost in snapshot.ghosts
                )
                forces.append(0.0 if reachable else 0.75)
            else:
                forces.append(0.75)
        game.apply_input(InputFrame(tick / 60, BrainState.RELAX, *forces))
        attacks += sum(event.kind is EventKind.ATTACK for event in game.step(1 / 60))
    assert game.snapshot().phase is GamePhase.WON
    assert attacks >= 2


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
