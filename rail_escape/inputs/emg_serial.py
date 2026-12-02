"""Serial EMG strength source: Arduino RMS -> calibrated 0-1 level per hand.

Wraps ``rail_escape.signal_input.emg_game_input_dual.EMGReader`` (needs numpy
and pyserial: ``pip install -r requirements-hardware.txt``). Only the
normalized ``level`` is reported; the reader's own ``active`` flag is ignored
because press/release thresholds belong to ``GameConfig``.

Calibration (left rest / flex, right rest / flex) runs in the game window
before play: see ``calibration_task`` and ``rail_escape/calibration.py``.

This module must not import pygame.
"""

import time

from ..signal_input.emg_game_input_dual import STALE_AFTER, EMGReader
from .base import ForceStatus, InputSourceError, SignalSourceBase, SourceStatus

FIRST_DATA_TIMEOUT = 3.0   # seconds to wait for the first line after opening the port


def _clamp(value: float) -> float:
    return min(max(float(value), 0.0), 1.0)


class EMGSerialForce(SignalSourceBase):
    """Left/right hand strength from the dual-channel EMG Arduino.

    Opening the port waits for the Arduino to reboot and send its first data;
    the window then calibrates the reader through ``calibration_task``.
    """

    def __init__(self, port: str, *, rest_threshold: float, stale_after: float = STALE_AFTER,
                 reader=None, first_data_timeout: float = FIRST_DATA_TIMEOUT):
        """``reader`` replaces the serial reader (tests)."""
        self.port = port
        self.rest_threshold = rest_threshold
        if reader is None:
            reader = EMGReader(port)
        reader.stale_after = stale_after
        self.reader = reader
        if not self._wait_for_data(first_data_timeout):
            reader.close()
            raise InputSourceError(
                f"{port} 沒有送出 EMG 資料：請確認這是 Arduino 的序列埠，且已燒錄 emg_to_pc_dual.ino")

    def _wait_for_data(self, timeout: float) -> bool:
        end = time.monotonic() + timeout
        while not self.reader.connected:
            if time.monotonic() >= end:
                return False
            time.sleep(0.02)
        return True

    @property
    def connected(self) -> bool:
        return self.reader.connected

    def calibration_task(self, bands=()):
        """The 4-step rest / flex calibration, shown in the game window."""
        from ..calibration import EMGCalibrationTask
        return EMGCalibrationTask(self.reader, bands)

    def _levels(self) -> tuple[float, float]:
        return _clamp(self.reader.left.level), _clamp(self.reader.right.level)

    def sample(self, timestamp: float) -> tuple[float, float] | None:
        # Levels freeze at their last value when the cable is pulled; never report them as live.
        if not self.reader.connected:
            return None
        return self._levels()

    def status(self) -> ForceStatus:
        connected = self.reader.connected
        left, right = self._levels() if connected else (0.0, 0.0)
        source = SourceStatus(f"EMG {self.port}", keyboard=False, connected=connected)
        return ForceStatus(source, left, right, max(left, right) >= self.rest_threshold)

    def close(self) -> None:
        self.reader.close()
