"""EMGReader without hardware: fake serial ports stand in for the Arduino.

Run from the repo root:  python -m pytest tests/signal_input -q
"""
import time

import pytest

pytest.importorskip("numpy")
serial = pytest.importorskip("serial")

from rail_escape.signal_input import emg_game_input_dual as emg_mod  # noqa: E402


class FakePort:
    """Sends `good_lines` valid lines at 50 Hz, then behaves like an unplugged USB cable."""

    def __init__(self, good_lines=10**9, line=b"12.0,8.0\r\n"):
        self.good_lines = good_lines
        self.line = line
        self.reads = 0
        self.failed_reads = 0
        self.reopens = 0

    def readline(self):
        self.reads += 1
        if self.reads <= self.good_lines:
            time.sleep(0.02)
            return self.line
        self.failed_reads += 1
        raise serial.SerialException("ClearCommError failed (device unplugged)")

    def close(self):
        pass

    def open(self):
        self.reopens += 1
        raise serial.SerialException("could not open port")


def wait_until(condition, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def make_reader():
    readers = []

    def make(port):
        reader = emg_mod.EMGReader(ser=port)
        readers.append(reader)
        return reader

    yield make
    for reader in readers:
        reader.close()


def test_live_data_is_connected_and_updates_levels(make_reader):
    reader = make_reader(FakePort())
    assert wait_until(lambda: reader.connected)
    assert reader.left.raw == 12.0 and reader.right.raw == 8.0
    assert reader.left.level > 0 and reader.right.level > 0   # default rest=0, mvc=1 -> clamps to 1


def test_no_data_yet_is_not_connected(make_reader):
    reader = make_reader(FakePort(good_lines=0))
    assert not reader.connected
    assert reader.age is None


def test_unplugged_cable_backs_off_and_reports_disconnect(make_reader):
    port = FakePort(good_lines=5)
    reader = make_reader(port)
    assert wait_until(lambda: reader.connected)
    assert wait_until(lambda: port.failed_reads > 0)
    start = port.failed_reads
    time.sleep(1.0)
    # Before the fix this loop retried ~3.5 million times per second.
    assert port.failed_reads - start < 50
    assert port.reopens > 0
    assert not reader.connected
    assert isinstance(reader.error, serial.SerialException)


def test_close_stops_the_reader_thread(make_reader):
    reader = make_reader(FakePort())
    reader.close()
    assert not reader._thread.is_alive()


class _Port:
    def __init__(self, device):
        self.device = device


def test_pick_port_requires_choice_when_several_ports(monkeypatch):
    monkeypatch.setattr(emg_mod.serial.tools.list_ports, "comports", lambda: [_Port("COM3"), _Port("COM5")])
    with pytest.raises(RuntimeError, match="COM3, COM5"):
        emg_mod.pick_port()


def test_pick_port_uses_the_only_port(monkeypatch):
    monkeypatch.setattr(emg_mod.serial.tools.list_ports, "comports", lambda: [_Port("COM5")])
    assert emg_mod.pick_port() == "COM5"


def test_pick_port_without_ports(monkeypatch):
    monkeypatch.setattr(emg_mod.serial.tools.list_ports, "comports", lambda: [])
    with pytest.raises(RuntimeError, match="找不到序列埠"):
        emg_mod.pick_port()
