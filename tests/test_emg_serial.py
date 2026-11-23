"""EMGSerialForce with a fake reader: the serial EMG source honours the ForceSource contract."""

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pygame
import pytest

pytest.importorskip("numpy")
pytest.importorskip("serial")

from rail_escape import GameConfig, GamePhase, GameSimulation, WeaponPhase  # noqa: E402
from rail_escape.app import GameApp  # noqa: E402
from rail_escape.inputs import InputSourceError  # noqa: E402
from rail_escape.inputs.emg_serial import EMGSerialForce  # noqa: E402

REST = GameConfig().force_off


class FakeReader:
    """Stands in for EMGReader: live levels, a connection flag and close()."""

    def __init__(self, left=0.0, right=0.0, connected=True):
        self.left = SimpleNamespace(level=left, active=False)
        self.right = SimpleNamespace(level=right, active=False)
        self.connected = connected
        self.stale_after = None
        self.closed = False

    def close(self):
        self.closed = True


def make(reader=None, **kwargs):
    return EMGSerialForce("COM5", rest_threshold=REST, reader=reader or FakeReader(), **kwargs)


def test_reports_clamped_live_levels():
    reader = FakeReader(left=1.3, right=-0.2)
    source = make(reader)
    assert source.sample(0.0) == (1.0, 0.0)
    status = source.status()
    assert status.source.name == "EMG COM5"
    assert status.source.connected and not status.source.keyboard
    assert (status.left, status.right) == (1.0, 0.0)


def test_stale_reader_gives_no_sample_and_disconnected_status():
    reader = FakeReader(left=0.8)
    source = make(reader)
    reader.connected = False                     # cable pulled: level is frozen at 0.8
    assert source.sample(1.0) is None
    status = source.status()
    assert not status.source.connected
    assert (status.left, status.right) == (0.0, 0.0)


@pytest.mark.parametrize("level, required", [(0.0, False), (REST * 0.9, False), (REST, True), (0.6, True)])
def test_release_required_follows_rest_threshold(level, required):
    assert make(FakeReader(right=level)).status().release_required is required


def test_passes_staleness_window_to_reader_and_closes_it():
    reader = FakeReader()
    source = make(reader, stale_after=0.5)
    assert reader.stale_after == 0.5
    source.close()
    assert reader.closed


def test_port_without_data_is_rejected_and_released():
    reader = FakeReader(connected=False)         # e.g. the BrainLink's port instead of the Arduino
    with pytest.raises(InputSourceError, match="COM5"):
        make(reader, first_data_timeout=0.05)
    assert reader.closed


def test_emg_source_does_not_import_pygame():
    code = ("import sys; import rail_escape.inputs.emg_serial; "
            "assert 'pygame' not in sys.modules, 'pygame imported'")
    project = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, "-B", "-c", code], cwd=project, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.fixture
def app_with(monkeypatch):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    pygame.display.init()
    pygame.display.set_mode((1, 1))
    pygame.event.clear()
    try:
        yield lambda force: GameApp(GameSimulation(GameConfig(spawn_interval=None)), force=force)
    finally:
        pygame.display.quit()


def pump(app, *events, elapsed=1 / 60):
    for event in events:
        pygame.event.post(event)
    return app.advance(elapsed, pygame.event.get())


def space():
    return pygame.event.Event(pygame.KEYDOWN, key=pygame.K_SPACE), pygame.event.Event(pygame.KEYUP, key=pygame.K_SPACE)


def test_game_charges_from_emg_and_pauses_when_the_cable_is_pulled(app_with):
    reader = FakeReader()
    app = app_with(make(reader))
    pump(app, *space())
    assert app.game.snapshot().phase is GamePhase.RUNNING
    reader.left.level = 0.6
    for _ in range(20):
        pump(app)
    assert app.game.snapshot().left_weapon.phase is WeaponPhase.CHARGING
    reader.connected = False
    pump(app)
    assert app.game.snapshot().phase is GamePhase.PAUSED
    assert app.pause_reason == "signal"
    assert app.game.snapshot().stats.shots == 0
