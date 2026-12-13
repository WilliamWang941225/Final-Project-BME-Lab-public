"""Input-source seam: hardware-style sources drive the same core as the keyboard."""

import os
import re
import subprocess
import sys
from pathlib import Path

import pygame
import pytest

from rail_escape import AttackStage, EventKind, GameConfig, GamePhase, GameSimulation, UtilityWeapon, WeaponPhase
from rail_escape.app import GameApp
from rail_escape.inputs import (
    CombinedInput, ForceStatus, InputSourceError, SignalSourceBase, SourceStatus, create_force_source,
)
from rail_escape.inputs.keyboard import KeyboardBrain, KeyboardCommands, KeyboardForce


class FakeEMG(SignalSourceBase):
    """Stands in for a serial EMG receiver: live levels and a connection flag."""

    def __init__(self):
        self.left = self.right = 0.0
        self.connected = True
        self.closed = False

    def sample(self, timestamp):
        return (self.left, self.right) if self.connected else None

    def status(self):
        return ForceStatus(SourceStatus("Fake EMG", keyboard=False, connected=self.connected), self.left, self.right)

    def close(self):
        self.closed = True


@pytest.fixture
def emg():
    return FakeEMG()


@pytest.fixture
def app(monkeypatch, emg):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    pygame.display.init()
    pygame.display.set_mode((1, 1))
    pygame.event.clear()
    try:
        yield GameApp(GameSimulation(GameConfig(spawn_interval=None)), force=emg)
    finally:
        pygame.display.quit()


def pump(app, *events, elapsed=1 / 60):
    for event in events:
        pygame.event.post(event)
    return app.advance(elapsed, pygame.event.get())


def tap(key):
    return pygame.event.Event(pygame.KEYDOWN, key=key), pygame.event.Event(pygame.KEYUP, key=key)


def hold(app, frames):
    events = []
    for _ in range(frames):
        events.extend(pump(app))
    return events


def test_hardware_strength_charges_and_casts_without_weapon_keys(app, emg):
    pump(app, *tap(pygame.K_SPACE))
    pump(app, *tap(pygame.K_j))  # J belongs to the keyboard mock, not this source
    assert app.game.snapshot().right.phase is WeaponPhase.IDLE
    emg.right = 0.6
    hold(app, 70)
    weapon = app.game.snapshot().right
    assert weapon.phase is WeaponPhase.CHARGING
    assert weapon.stage is AttackStage.CIRCLE
    assert weapon.mean == pytest.approx(0.6)
    assert weapon.level == 3
    emg.right = 0.0
    events = hold(app, 2)
    attacks = [event.area for event in events if event.kind is EventKind.ATTACK]
    assert len(attacks) == 1 and attacks[0].reach == weapon.radius
    assert app.game.snapshot().stats.shots == 1


def test_left_hand_uses_fog_accumulated_during_preparation(app, emg):
    pump(app, *tap(pygame.K_2))
    hold(app, 220)
    prepared = app.game.snapshot()
    assert prepared.fog >= 0.60
    assert prepared.left.kind is UtilityWeapon.BOOST
    pump(app, *tap(pygame.K_SPACE))
    hold(app, 90)
    assert app.game.snapshot().left.kind is UtilityWeapon.SHIELD
    emg.left = 0.8
    hold(app, 30)
    assert app.game.snapshot().left.kind is UtilityWeapon.SHIELD
    assert app.game.snapshot().left.locked
    emg.left = 0.0
    hold(app, 2)
    assert app.game.snapshot().shield_remaining > 0
    assert app.game.snapshot().left.locked


def test_signal_loss_pauses_and_resume_needs_reconnection(app, emg):
    pump(app, *tap(pygame.K_SPACE))
    emg.right = 0.75
    hold(app, 20)
    emg.connected = False
    pump(app)
    frozen = app.game.snapshot()
    assert frozen.phase is GamePhase.PAUSED
    assert app.pause_reason == "signal"
    assert frozen.right.phase is WeaponPhase.IDLE

    pump(app, *tap(pygame.K_SPACE))
    assert app.game.snapshot() == frozen
    emg.connected = True
    pump(app, *tap(pygame.K_SPACE))  # still flexed: Space resumes anyway
    assert app.game.snapshot().phase is GamePhase.RUNNING
    assert not app.game.snapshot().right.armed
    hold(app, 60)                    # the squeeze from before the loss never charges
    state = app.game.snapshot()
    assert state.right.phase is WeaponPhase.IDLE and not state.right.armed
    emg.right = 0.0
    hold(app, 2)
    assert app.game.snapshot().right.armed
    assert app.game.snapshot().stats.shots == 0


def test_squeezing_both_hands_to_the_top_level_starts_the_run(app, emg):
    hold(app, 2)                                            # the grip counts once the hands were seen at rest
    emg.left = emg.right = 0.9
    hold(app, 30)
    waiting = app.game.snapshot()
    assert waiting.phase is GamePhase.WAITING
    assert 0.3 < waiting.start_grip < 1
    events = hold(app, 40)
    state = app.game.snapshot()
    assert state.phase is GamePhase.RUNNING
    assert state.elapsed > 0                                # the world steps without a Space press
    # The starting squeeze is not an attack: the hands arm only once relaxed.
    assert not [event for event in events if event.kind is EventKind.ATTACK]
    assert state.right.phase is WeaponPhase.IDLE and not state.right.armed
    assert state.left.phase is WeaponPhase.IDLE and not state.left.armed
    emg.left = emg.right = 0.0
    hold(app, 2)
    assert app.game.snapshot().right.armed and app.game.snapshot().stats.shots == 0


def test_a_jittery_full_squeeze_starts_the_run(app, emg):
    # Hardware levels jump around a full squeeze; a single sample below the top level must not cancel it.
    hold(app, 2)
    for frame in range(75):
        emg.left, emg.right = (0.95, 0.55) if frame % 2 else (0.55, 0.95)
        pump(app)
    assert app.game.snapshot().phase is GamePhase.RUNNING


def test_squeezing_both_hands_resumes_after_a_pause(app, emg):
    pump(app, *tap(pygame.K_SPACE))
    emg.left = emg.right = 0.9
    hold(app, 20)
    pump(app, *tap(pygame.K_SPACE))
    assert app.game.snapshot().phase is GamePhase.PAUSED
    hold(app, 90)                                           # the squeeze from the run does not resume
    assert app.game.snapshot().phase is GamePhase.PAUSED
    emg.left = emg.right = 0.0
    hold(app, 2)
    emg.left = emg.right = 0.9
    hold(app, 70)
    assert app.game.snapshot().phase is GamePhase.RUNNING
    assert app.pause_reason == ""


def test_grip_does_not_start_while_the_source_is_disconnected(app, emg):
    hold(app, 2)
    emg.left = emg.right = 0.9
    emg.connected = False
    hold(app, 90)
    assert app.game.snapshot().phase is GamePhase.WAITING
    assert app.game.snapshot().start_grip == 0.0


def test_disconnected_source_cannot_start_a_run(app, emg):
    emg.connected = False
    pump(app, *tap(pygame.K_SPACE))
    assert app.game.snapshot().phase is GamePhase.WAITING
    assert not app.input.status().ready


def test_status_reports_source_and_live_levels(app, emg):
    emg.left, emg.right = 0.4, 0.05
    status = app.input.status()
    assert status.force.source.name == "Fake EMG"
    assert not status.force.source.keyboard
    assert (status.left_force, status.right_force) == (0.4, 0.05)
    assert status.ready                          # a squeezed hand does not block Space


def test_view_draws_hardware_sources_and_signal_loss(app, emg):
    from rail_escape.view import GameView, WINDOW_SIZE

    pygame.font.init()
    try:
        screen = pygame.Surface(WINDOW_SIZE)
        view = GameView(screen, app.game.track, seed=7)
        pump(app, *tap(pygame.K_SPACE))
        view.draw(app.game.snapshot(), app.input.status(), ())
        connected = pygame.image.tobytes(screen, "RGB")
        emg.connected = False
        pump(app)
        view.draw(app.game.snapshot(), app.input.status(), (), pause_reason=app.pause_reason)
        assert pygame.image.tobytes(screen, "RGB") != connected
    finally:
        pygame.font.quit()


def test_keyboard_assist_start_button_offers_space_or_the_hardware_grip(app, emg, monkeypatch):
    from rail_escape import view as view_module
    from rail_escape.view import GameView, WINDOW_SIZE

    pygame.font.init()
    try:
        texts = []
        original = view_module.GameView._text
        monkeypatch.setattr(view_module.GameView, "_text",
                            lambda self, text, *a, **k: (texts.append(text), original(self, text, *a, **k)))
        view = GameView(pygame.Surface(WINDOW_SIZE), app.game.track, seed=7, key_hints=True)
        emg.right = 0.6                              # a squeezed hand no longer turns the button into "relax"
        view.draw(app.game.snapshot(), app.input.status(), ())
        assert view.label("Space 或雙手握緊開始", "Space or squeeze both to start") in texts
        assert view.label("先放鬆雙手", "Relax both hands") not in texts
    finally:
        pygame.font.quit()


def test_restart_resets_keyboard_settings_but_keeps_the_source(app, emg):
    pump(app, *tap(pygame.K_3), *tap(pygame.K_r))
    assert app.input.force is emg
    assert app.input.brain.brain.value == "focus"


def test_close_releases_sources():
    emg = FakeEMG()
    CombinedInput(KeyboardCommands(), KeyboardBrain(), emg).close()
    assert emg.closed


# Works with or without pyserial: either the package is missing or the port cannot be opened.
UNAVAILABLE_PORT = "COM_DOES_NOT_EXIST"
UNAVAILABLE_EMG = f"{UNAVAILABLE_PORT}|requirements-hardware"


def test_factory_creates_keyboard_and_reports_unavailable_emg_port():
    assert isinstance(create_force_source("keyboard"), KeyboardForce)
    with pytest.raises(InputSourceError, match=UNAVAILABLE_EMG):
        create_force_source(UNAVAILABLE_PORT)


def test_cli_rejects_unavailable_emg_source_before_opening_a_window():
    project = Path(__file__).resolve().parents[1]
    # The child prints Chinese; without UTF-8 mode a Windows pipe uses the locale code page (e.g. cp950).
    result = subprocess.run([sys.executable, "-B", str(project / "run_game.py"), "--emg", UNAVAILABLE_PORT],
                            capture_output=True, timeout=20, text=True, encoding="utf-8",
                            env={**os.environ, "PYTHONUTF8": "1"})
    assert result.returncode == 2
    assert re.search(UNAVAILABLE_EMG, result.stderr), result.stderr


def test_input_contracts_do_not_import_pygame():
    code = ("import sys; import rail_escape.inputs, rail_escape.inputs.factory; "
            "assert 'pygame' not in sys.modules, 'pygame imported'")
    project = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, "-B", "-c", code], cwd=project, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
