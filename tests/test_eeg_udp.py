"""EEG brain source over real localhost UDP, the Stroop key override and the --eeg factory."""

import json
import socket
import time

import pygame
import pytest

from rail_escape import BrainState, GameConfig, GamePhase, GameSimulation
from rail_escape.app import GameApp
from rail_escape.inputs import InputSourceError, create_brain_source
from rail_escape.inputs.eeg_udp import EEGBrainSource
from rail_escape.inputs.keyboard import KeyboardBrain, StroopOverrideBrain


@pytest.fixture
def sources():
    made = []

    def make(**kwargs):
        source = EEGBrainSource(0, **kwargs)        # port 0: any free port
        made.append(source)
        return source

    yield make
    for source in made:
        source.close()


@pytest.fixture
def sender():
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    yield sock
    sock.close()


def send(sock, source, state="Focus", valid=True, p_focus=0.7):
    """One packet in realtime_focus.py's --udp format."""
    msg = {"t": 1.0, "valid": valid, "p_raw": p_focus, "p_focus": p_focus, "state": state}
    sock.sendto(json.dumps(msg).encode(), ("127.0.0.1", source.port))


def wait_for(get, expected, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if get() == expected:
            return True
        time.sleep(0.005)
    return get() == expected


def key(k):
    return pygame.event.Event(pygame.KEYDOWN, key=k), pygame.event.Event(pygame.KEYUP, key=k)


def test_no_packets_means_no_input_and_disconnected(sources):
    source = sources()
    assert source.sample(0.0) is None
    status = source.status()
    assert not status.connected and not status.keyboard
    assert status.name == f"EEG {source.port}"


@pytest.mark.parametrize("state, brain", [("Focus", BrainState.FOCUS), ("Relax", BrainState.RELAX)])
def test_classifier_states_map_to_brain_states(sources, sender, state, brain):
    source = sources()
    send(sender, source, state)
    assert wait_for(lambda: source.sample(0.0), brain)
    assert source.status().connected


def test_invalid_signal_counts_as_disconnected(sources, sender):
    source = sources()
    send(sender, source, "Focus")
    assert wait_for(lambda: source.sample(0.0), BrainState.FOCUS)
    send(sender, source, "Focus", valid=False)       # flat signal: realtime_focus repeats the old state
    assert wait_for(lambda: source.status().connected, False)
    assert source.sample(0.0) is None


def test_stale_packets_time_out(sources, sender):
    source = sources(timeout=0.1)
    send(sender, source, "Relax")
    assert wait_for(lambda: source.sample(0.0), BrainState.RELAX)
    time.sleep(0.15)
    assert source.sample(0.0) is None
    assert not source.status().connected


def test_key_3_forces_stroop_and_1_or_2_return_to_eeg(sources, sender):
    brain = StroopOverrideBrain(sources())
    send(sender, brain.inner, "Focus")
    assert wait_for(lambda: brain.sample(0.0), BrainState.FOCUS)
    assert brain.status().label(True) == brain.status().label(False)     # the HUD does not advertise Stroop
    assert "Stroop" not in brain.status().label(True)

    assert any([brain.handle_event(e, focus_lost=False) for e in key(pygame.K_3)])
    assert brain.sample(0.0) is BrainState.STROOP
    assert "Stroop (1/2=EEG)" in brain.status().label(True)
    assert brain.status().label(False).endswith("Stroop") and "1/2" not in brain.status().label(False)

    for k in (pygame.K_1, pygame.K_2):               # either key hands control back; neither forces Relax
        for e in key(pygame.K_3):
            brain.handle_event(e, focus_lost=False)
        for e in key(k):
            brain.handle_event(e, focus_lost=False)
        assert brain.sample(0.0) is BrainState.FOCUS


def test_stroop_override_still_needs_a_live_eeg_signal(sources, sender):
    brain = StroopOverrideBrain(sources())
    send(sender, brain.inner, "Relax")
    assert wait_for(lambda: brain.sample(0.0), BrainState.RELAX)
    for e in key(pygame.K_3):
        brain.handle_event(e, focus_lost=False)
    send(sender, brain.inner, "Relax", valid=False)
    assert wait_for(lambda: brain.sample(0.0), None)
    assert not brain.status().connected


def test_restart_clears_the_stroop_override(sources, sender):
    brain = StroopOverrideBrain(sources())
    send(sender, brain.inner, "Focus")
    assert wait_for(lambda: brain.sample(0.0), BrainState.FOCUS)
    for e in key(pygame.K_3):
        brain.handle_event(e, focus_lost=False)
    brain.reset()
    assert brain.sample(0.0) is BrainState.FOCUS


def test_factory_builds_keyboard_and_udp_sources():
    assert isinstance(create_brain_source("keyboard"), KeyboardBrain)
    brain = create_brain_source("udp:0")
    try:
        assert isinstance(brain, StroopOverrideBrain)
        assert isinstance(brain.inner, EEGBrainSource)
    finally:
        brain.close()


@pytest.mark.parametrize("spec", ["eeg", "udp:abc", "udp:70000", "keyboard:1"])
def test_factory_rejects_bad_specs(spec):
    with pytest.raises(InputSourceError):
        create_brain_source(spec)


def test_eeg_source_does_not_import_pygame():
    import subprocess
    import sys
    from pathlib import Path

    code = ("import sys; import rail_escape.inputs.eeg_udp; "
            "assert 'pygame' not in sys.modules, 'pygame imported'")
    project = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, "-B", "-c", code], cwd=project, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.fixture
def eeg_app(monkeypatch, sources):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    pygame.display.init()
    pygame.display.set_mode((1, 1))
    pygame.event.clear()
    try:
        brain = StroopOverrideBrain(sources())
        yield GameApp(GameSimulation(GameConfig(spawn_interval=None)), brain=brain), brain.inner
    finally:
        pygame.display.quit()


def pump(app, *events, elapsed=1 / 60):
    for event in events:
        pygame.event.post(event)
    return app.advance(elapsed, pygame.event.get())


def test_game_follows_eeg_states_and_pauses_on_bad_signal(eeg_app, sender):
    app, eeg = eeg_app
    pump(app, *key(pygame.K_SPACE))
    assert app.game.snapshot().phase is GamePhase.WAITING        # no EEG data yet: cannot start

    send(sender, eeg, "Relax")
    assert wait_for(lambda: eeg.sample(0.0), BrainState.RELAX)
    pump(app, *key(pygame.K_SPACE))
    assert app.game.snapshot().phase is GamePhase.RUNNING
    pump(app)
    assert app.game.snapshot().brain is BrainState.RELAX

    send(sender, eeg, "Focus")
    assert wait_for(lambda: eeg.sample(0.0), BrainState.FOCUS)
    pump(app)
    assert app.game.snapshot().brain is BrainState.FOCUS

    pump(app, *key(pygame.K_3))
    pump(app)
    assert app.game.snapshot().brain is BrainState.STROOP

    send(sender, eeg, "Focus", valid=False)
    assert wait_for(lambda: eeg.status().connected, False)
    pump(app)
    assert app.game.snapshot().phase is GamePhase.PAUSED
    assert app.pause_reason == "signal"
