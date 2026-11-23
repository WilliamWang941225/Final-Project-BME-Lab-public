"""EMGWeaponInput with a fake reader: a dropped connection cancels charging instead of firing."""
import threading
import time
from types import SimpleNamespace

from rail_escape.signal_input.emg_bridge import EMGWeaponInput


def wait_until(condition, timeout=3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.01)
    return False


def run_bridge_with(fake):
    bridge = EMGWeaponInput(sim=False, rate=200)
    bridge._emg = fake                      # skip start(): no serial port, no terminal calibration
    bridge._running = True
    thread = threading.Thread(target=bridge._loop, daemon=True)
    thread.start()
    return bridge, thread


def test_disconnect_while_ready_cancels_without_attacking():
    fake = SimpleNamespace(left=SimpleNamespace(level=0.8, active=True),
                           right=SimpleNamespace(level=0.0, active=False),
                           connected=True, close=lambda: None)
    bridge, thread = run_bridge_with(fake)
    try:
        assert wait_until(lambda: bridge.state()["bell"]["state"] == "ready")   # bell charges in 0.8 s
        fake.connected = False              # cable pulled while the player is still holding
        time.sleep(0.3)                     # longer than release_debounce (0.10 s)
        state = bridge.state()
        assert bridge.poll_attacks() == []
        assert state["bell"]["state"] == "idle"
        assert state["connected"] is False
        assert state["live"] == {"left": 0.0, "right": 0.0}
    finally:
        bridge._running = False
        thread.join(timeout=1)


def test_sim_mode_is_always_connected():
    assert EMGWeaponInput(sim=True).connected
