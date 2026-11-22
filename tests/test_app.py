import os
import re
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

import pygame
import pytest

from rail_escape import BrainState, EventKind, GameConfig, GameEvent, GamePhase, GameSimulation, Ghost, Hand, WeaponPhase
from rail_escape.app import GameApp, run


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    pygame.display.init()
    pygame.display.set_mode((1, 1))
    pygame.event.clear()
    try:
        yield GameApp(GameSimulation(GameConfig(spawn_interval=None)))
    finally:
        pygame.display.quit()


def press(key, **attributes):
    return pygame.event.Event(pygame.KEYDOWN, key=key, **attributes)


def release(key):
    return pygame.event.Event(pygame.KEYUP, key=key)


def tap(key):
    return press(key), release(key)


def pump(app, *events, elapsed=1 / 60):
    for event in events:
        pygame.event.post(event)
    return app.advance(elapsed, pygame.event.get())


def hold(app, frames):
    for _ in range(frames):
        pump(app)


def test_keyboard_maps_modes_to_cart_target(app):
    pump(app, *tap(pygame.K_SPACE))
    assert app.game.snapshot().phase is GamePhase.RUNNING
    for key, state, speed in (
        (pygame.K_1, BrainState.RELAX, 2.8),
        (pygame.K_3, BrainState.STROOP, 1.4),
        (pygame.K_2, BrainState.FOCUS, 2.2),
    ):
        pump(app, *tap(key))
        assert app.game.snapshot().brain is state
        assert app.game.snapshot().target_speed == speed


def test_force_controls_are_independent_clamped_and_ignore_repeats(app):
    assert app.input.status().left_force == app.input.status().right_force == 0.75
    pump(app, press(pygame.K_q), press(pygame.K_q), press(pygame.K_q, repeat=True), release(pygame.K_q))
    pump(app, *tap(pygame.K_o))
    assert app.input.status().left_force == 0.65
    assert app.input.status().right_force == 0.85
    for _ in range(9):
        pump(app, *tap(pygame.K_q), *tap(pygame.K_o))
    assert app.input.status().left_force == 0.20
    assert app.input.status().right_force == 1.00
    pump(app, *tap(pygame.K_e), *tap(pygame.K_u))
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_f), press(pygame.K_j))
    hold(app, 84)
    assert app.game.snapshot().left_weapon.mean == pytest.approx(0.30)
    assert app.game.snapshot().right_weapon.mean == pytest.approx(0.90)


def test_two_release_edges_in_one_frame_cast_once_each_from_the_same_pose(app):
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_f), press(pygame.K_j))
    hold(app, 84)
    assert app.game.snapshot().left_weapon.phase is WeaponPhase.READY
    assert app.game.snapshot().right_weapon.phase is WeaponPhase.READY
    events = pump(app, release(pygame.K_f), press(pygame.K_f), release(pygame.K_j), elapsed=0)
    events += pump(app)
    attacks = [event.area for event in events if event.kind is EventKind.ATTACK]
    assert [attack.hand for attack in attacks] == [Hand.LEFT, Hand.RIGHT]
    assert attacks[0].origin == attacks[1].origin
    assert app.game.snapshot().stats.shots == 2
    hold(app, 110)
    assert app.game.snapshot().stats.shots == 2
    assert app.game.snapshot().left_weapon.phase is WeaponPhase.IDLE
    assert not app.game.snapshot().left_weapon.armed


def test_early_release_cancels_charge(app):
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_j))
    hold(app, 12)
    assert app.game.snapshot().right_weapon.phase is WeaponPhase.CHARGING
    pump(app, release(pygame.K_j))
    assert app.game.snapshot().right_weapon.phase is WeaponPhase.IDLE
    assert app.game.snapshot().stats.shots == 0


@pytest.mark.parametrize("suspend", ["space", "focus", "stall"])
def test_suspend_requires_release_and_a_new_space_press(app, suspend):
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_f))
    hold(app, 60)
    assert app.game.snapshot().left_weapon.phase is WeaponPhase.READY
    if suspend == "space":
        pump(app, *tap(pygame.K_SPACE))
    elif suspend == "focus":
        pump(app, pygame.event.Event(pygame.WINDOWFOCUSLOST))
        # SDL can synthesize a release when the window loses keyboard focus.
        pump(app, release(pygame.K_f), *tap(pygame.K_SPACE))
        pump(app, pygame.event.Event(pygame.WINDOWFOCUSGAINED))
    else:
        before = app.game.snapshot()
        pump(app, *tap(pygame.K_SPACE), elapsed=0.5)
        assert app.game.snapshot().elapsed == before.elapsed
    frozen = app.game.snapshot()
    assert frozen.phase is GamePhase.PAUSED
    assert frozen.left_weapon.phase is WeaponPhase.IDLE
    pump(app, press(pygame.K_SPACE), press(pygame.K_SPACE, repeat=True))
    pump(app, release(pygame.K_f), press(pygame.K_SPACE))
    assert app.game.snapshot() == frozen
    pump(app, release(pygame.K_SPACE), *tap(pygame.K_SPACE))
    hold(app, 60)
    resumed = app.game.snapshot()
    assert resumed.phase is GamePhase.RUNNING
    assert resumed.stats.shots == 0
    assert resumed.left_weapon.phase is WeaponPhase.IDLE


def test_focus_loss_requires_release_of_weapon_pressed_earlier_in_the_same_poll(app):
    pump(app, *tap(pygame.K_SPACE))
    pump(app, press(pygame.K_j), pygame.event.Event(pygame.WINDOWFOCUSLOST))
    pump(app, pygame.event.Event(pygame.WINDOWFOCUSGAINED), *tap(pygame.K_SPACE))
    assert app.game.snapshot().phase is GamePhase.PAUSED
    pump(app, release(pygame.K_j), *tap(pygame.K_SPACE))
    assert app.game.snapshot().phase is GamePhase.RUNNING


def test_sdl_release_before_focus_loss_cannot_rearm_weapon(app):
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_f))
    hold(app, 60)
    assert app.game.snapshot().left_weapon.phase is WeaponPhase.READY
    pump(app, release(pygame.K_f), pygame.event.Event(pygame.WINDOWFOCUSLOST))
    pump(app, pygame.event.Event(pygame.WINDOWFOCUSGAINED), *tap(pygame.K_SPACE))
    assert app.game.snapshot().phase is GamePhase.PAUSED
    assert app.game.snapshot().stats.shots == 0
    pump(app, release(pygame.K_f), *tap(pygame.K_SPACE))
    assert app.game.snapshot().phase is GamePhase.RUNNING
    assert app.game.snapshot().left_weapon.armed


def test_focus_loss_without_weapon_held_allows_resume(app):
    pump(app, *tap(pygame.K_SPACE))
    pump(app, pygame.event.Event(pygame.WINDOWFOCUSLOST))
    pump(app, pygame.event.Event(pygame.WINDOWFOCUSGAINED), *tap(pygame.K_SPACE))
    assert app.game.snapshot().phase is GamePhase.RUNNING


def test_observed_release_casts_before_catchup_can_end_game(app):
    app.game = GameSimulation(GameConfig(spawn_interval=None, monster_speed=2.3, monster_initial_s=9.0))
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_f))
    hold(app, 54)
    before = app.game.snapshot()
    assert before.left_weapon.phase is WeaponPhase.READY
    assert before.chase_gap == pytest.approx(0.91)
    events = pump(app, release(pygame.K_f), elapsed=0.12)
    assert [event.kind for event in events] == [EventKind.ATTACK, EventKind.LOST]
    assert events[0].area.origin == before.cart_pos
    assert app.game.snapshot().stats.shots == 1


def test_release_before_manual_pause_casts_in_queue_order(app):
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_f))
    hold(app, 60)
    events = pump(app, release(pygame.K_f), *tap(pygame.K_SPACE))
    assert [event.kind for event in events] == [EventKind.ATTACK]
    assert app.game.snapshot().phase is GamePhase.PAUSED
    assert app.game.snapshot().stats.shots == 1


def test_substep_poll_keeps_near_limit_release_fresh(app):
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_f))
    hold(app, 60)
    before = app.game.snapshot()
    assert before.left_weapon.phase is WeaponPhase.READY

    assert pump(app, elapsed=0.010) == ()
    assert app.game.snapshot().elapsed == before.elapsed

    events = pump(app, release(pygame.K_f), elapsed=0.245)
    assert [event.kind for event in events] == [EventKind.ATTACK]
    assert events[0].area.origin == before.cart_pos
    assert app.game.snapshot().stats.shots == 1


def test_stalled_poll_discards_weapon_release(app):
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_f))
    hold(app, 60)
    assert app.game.snapshot().left_weapon.phase is WeaponPhase.READY
    assert pump(app, release(pygame.K_f), elapsed=0.5) == ()
    assert app.game.snapshot().phase is GamePhase.PAUSED
    assert app.game.snapshot().stats.shots == 0


def test_launched_window_disables_sdl_text_entry(monkeypatch):
    # pygame-ce exposes start/stop but no query for SDL's text-entry state.
    # Observe the call boundary and still run the real SDL operation and app.
    stop_text_input = pygame.key.stop_text_input
    display_modes = []

    def observe_stop():
        display_modes.append(pygame.display.get_surface().get_size())
        stop_text_input()

    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    monkeypatch.setattr(pygame.key, "stop_text_input", observe_stop)
    assert run(seed=7, headless=True, frames=1, screenshot=None, demo=False) == 1
    assert display_modes == [(1280, 720)]


def test_banishment_feedback_draws_every_reported_ghost(app):
    from rail_escape.view import GameView, WINDOW_SIZE

    pump(app, *tap(pygame.K_SPACE))
    screen = pygame.Surface(WINDOW_SIZE)
    pygame.font.init()
    try:
        snapshot = app.game.snapshot()
        x, y = snapshot.cart_pos
        events = (
            GameEvent(EventKind.BANISH, ghost_id=1, pos=(x - 3, y - 3)),
            GameEvent(EventKind.BANISH, ghost_id=2, pos=(x + 3, y + 3)),
        )
        view = GameView(screen, app.game.track, seed=7)
        regions = (pygame.Rect(184, 222, 112, 67), pygame.Rect(604, 222, 112, 67))
        view.draw(snapshot, app.input.status(), ())
        before = [pygame.image.tobytes(screen.subsurface(region), "RGB") for region in regions]
        view.draw(snapshot, app.input.status(), events)
        after = [pygame.image.tobytes(screen.subsurface(region), "RGB") for region in regions]
        assert all(empty != shown for empty, shown in zip(before, after))
    finally:
        pygame.font.quit()


def test_pause_freezes_cooldown_slowdown_and_world_ticks(app):
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_f))
    hold(app, 60)
    pump(app, release(pygame.K_f))
    pump(app)
    app.game.add_ghost(Ghost(1, "lantern", app.game.snapshot().cart_pos))
    pump(app)
    pump(app, *tap(pygame.K_SPACE))
    frozen = app.game.snapshot()
    assert frozen.left_weapon.cooldown_remaining > 0
    assert frozen.slow_remaining > 0
    hold(app, 40)
    assert app.game.snapshot() == frozen
    pump(app, *tap(pygame.K_SPACE))
    pump(app)
    assert app.game.snapshot().elapsed - frozen.elapsed == pytest.approx(1 / 60)


def test_restart_rearms_on_neutral_without_rewinding_input_time(app):
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_f))
    hold(app, 60)
    pump(app, *tap(pygame.K_r), *tap(pygame.K_SPACE))
    assert app.game.snapshot().phase is GamePhase.WAITING
    assert app.game.snapshot().elapsed == 0
    pump(app, release(pygame.K_f), *tap(pygame.K_SPACE), press(pygame.K_f))
    hold(app, 60)
    pump(app, release(pygame.K_f))
    pump(app)
    assert app.game.snapshot().stats.shots == 1


def test_restart_and_start_in_one_poll_clear_previous_run_effects(app):
    from rail_escape.view import GameView, WINDOW_SIZE

    pygame.font.init()
    try:
        screen = pygame.Surface(WINDOW_SIZE)
        view = GameView(screen, app.game.track, seed=7)
        pump(app, *tap(pygame.K_SPACE), press(pygame.K_f))
        hold(app, 120)
        attacks = pump(app, release(pygame.K_f))
        assert [event.kind for event in attacks] == [EventKind.ATTACK]
        view.draw(app.game.snapshot(), app.input.status(), attacks)

        events = pump(app, *tap(pygame.K_r), *tap(pygame.K_SPACE))
        restarted = app.game.snapshot()
        assert restarted.phase is GamePhase.RUNNING
        assert restarted.elapsed == 0
        view.draw(restarted, app.input.status(), events)

        clean_screen = pygame.Surface(WINDOW_SIZE)
        clean_view = GameView(clean_screen, app.game.track, seed=7)
        clean_view.draw(restarted, app.input.status(), ())
        assert pygame.image.tobytes(screen, "RGB") == pygame.image.tobytes(clean_screen, "RGB")
    finally:
        pygame.font.quit()


def test_help_toggle_ignores_repeats_and_escape_quits(app):
    pump(app, press(pygame.K_h), press(pygame.K_h, repeat=True), press(pygame.K_h))
    assert app.help_open
    pump(app, release(pygame.K_h), *tap(pygame.K_h))
    assert not app.help_open
    pump(app, press(pygame.K_ESCAPE))
    assert not app.running


def test_launcher_headless_renders_exactly_requested_frames_from_another_cwd():
    project = Path(__file__).resolve().parents[1]
    screenshot = project / ".work" / f"app-smoke-{uuid4().hex}.png"
    command = [sys.executable, "-B", str(project / "run_game.py"), "--headless"]
    try:
        result = subprocess.run(
            [*command, "--frames", "13", "--screenshot", str(screenshot), "--seed", "19", "--demo"],
            cwd=project.parent, capture_output=True, timeout=20,
            text=True, encoding="utf-8", env={**os.environ, "PYGAME_HIDE_SUPPORT_PROMPT": "1"},
        )
        assert result.returncode == 0, result.stderr
        assert re.search(r"\b13 frames\b", result.stdout)
        assert pygame.image.load(screenshot).get_size() == (1280, 720)
    finally:
        screenshot.unlink(missing_ok=True)
    unbounded = subprocess.run(command, cwd=project.parent, capture_output=True, timeout=20)
    assert unbounded.returncode == 2
