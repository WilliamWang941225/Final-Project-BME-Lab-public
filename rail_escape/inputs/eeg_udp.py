"""EEG brain source: Focus / Relax sent by realtime_focus.py over local UDP.

Run the classifier in another terminal (its own Python 3.11 env for a real
BrainLink headset, see rail_escape/signal_input/README_eeg.md):

    python rail_escape/signal_input/realtime_focus.py --source brainlink --port <COM> --game-calibrate 40 --udp 127.0.0.1:9000

With ``--game-calibrate`` the relax / focus calibration is driven from the game
window (``calibration_task``); packets of type "calibration" carry its status.
The classifier only knows Focus and Relax; ``keyboard.StroopOverrideBrain``
adds the game's Stroop state on key 3. Standard library only: this module
must not import pygame.
"""

from ..model import BrainState
from ..signal_input.brain_receiver import BrainReceiver
from .base import SignalSourceBase, SourceStatus

DEFAULT_PORT = 9000
STATES = {"Focus": BrainState.FOCUS, "Relax": BrainState.RELAX}


class EEGBrainSource(SignalSourceBase):
    """Latest classifier state; no input while packets are stale or flagged invalid."""

    def __init__(self, port: int = DEFAULT_PORT, *, host: str = "127.0.0.1", timeout: float = 2.0):
        self.receiver = BrainReceiver(port=port, host=host, timeout=timeout)
        self.port = self.receiver.sock.getsockname()[1]      # the real port when port=0

    def _live(self) -> bool:
        """Drain pending packets; True when recent data says the headset signal is valid."""
        self.receiver.update()
        # valid=False means a flat / broken signal: realtime_focus repeats the old state then.
        return self.receiver.connected and self.receiver.valid

    def sample(self, timestamp: float) -> BrainState | None:
        if not self._live():
            return None
        return STATES.get(self.receiver.state)

    def status(self) -> SourceStatus:
        return SourceStatus(f"EEG {self.port}", keyboard=False, connected=self._live())

    def calibration_task(self, **_):
        """Relax / focus recording shown in the game window (realtime_focus.py --game-calibrate)."""
        from ..calibration import EEGCalibrationTask
        return EEGCalibrationTask(self.receiver, self.port)

    def close(self) -> None:
        self.receiver.close()
