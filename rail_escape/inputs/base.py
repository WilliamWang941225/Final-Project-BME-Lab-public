"""Contracts between input sources and the game.

Sources report *normalized* values only: a brain state and a 0-1 strength per
hand. Thresholds, charge timing and hysteresis belong to the game core
(``GameConfig.force_on`` / ``force_off`` / ``press_confirm``), so they are
tuned in exactly one place.

This module must not import pygame, so hardware receivers can depend on it
without opening a window.
"""

from dataclasses import dataclass
from enum import Enum, auto
from typing import Any, Protocol

from ..model import BrainState


class InputSourceError(RuntimeError):
    """A requested input source cannot be created or opened."""


class Action(Enum):
    """What the app should do after an input event."""

    SAMPLE = auto()
    SPACE = auto()
    RESTART = auto()
    HELP = auto()
    QUIT = auto()
    SKIP = auto()        # calibration: skip the optional EEG step
    CALIBRATE = auto()   # run the calibration again (waiting / paused / finished)


@dataclass(frozen=True, slots=True)
class SourceStatus:
    name: str                # shown in the HUD, e.g. "Keyboard" or "EMG COM5"
    keyboard: bool           # True when values come from mock keys
    connected: bool = True   # False after a hardware timeout or disconnect
    hint: str = ""           # key hint appended to the name only in keyboard-assist mode, e.g. " · 3=Stroop"

    def label(self, key_hints: bool) -> str:
        return self.name + self.hint if key_hints else self.name


@dataclass(frozen=True, slots=True)
class ForceStatus:
    source: SourceStatus
    left: float              # keyboard: configured strength; hardware: live level
    right: float
    # The player must return to rest before input is accepted again.
    # Keyboard: a weapon key is still held. Hardware: a level is at or above
    # the game's ``force_off``.
    release_required: bool


@dataclass(frozen=True, slots=True)
class InputStatus:
    """Everything the view needs to know about input, whatever its source."""

    force: ForceStatus
    brain: SourceStatus
    focused: bool

    @property
    def left_force(self) -> float:
        return self.force.left

    @property
    def right_force(self) -> float:
        return self.force.right

    @property
    def connected(self) -> bool:
        return self.force.source.connected and self.brain.connected

    @property
    def release_required(self) -> bool:
        return self.force.release_required

    @property
    def neutral(self) -> bool:
        """Safe to start or resume: focused, connected and at rest."""
        return self.focused and self.connected and not self.release_required


class InputSource(Protocol):
    """Lifecycle shared by every source. ``SignalSourceBase`` gives no-op defaults."""

    def handle_event(self, event: Any, *, focus_lost: bool) -> bool:
        """Consume a window event. Return True if this source's values changed."""
        ...

    def suspend(self) -> None:
        """The game paused: require a return to rest before new input counts."""
        ...

    def lose_focus(self) -> None:
        """The window lost focus: forget held keys and suspend."""
        ...

    def reset(self) -> None:
        """Restart: restore default settings."""
        ...

    def close(self) -> None:
        """Release hardware resources (serial ports, threads)."""
        ...


class ForceSource(InputSource, Protocol):
    def sample(self, timestamp: float) -> tuple[float, float] | None:
        """(left, right) strengths in 0-1, or None when no valid input exists.

        ``timestamp`` is the app's game clock. Hardware sources keep their own
        receive times for staleness checks and must report
        ``connected=False`` when data stops arriving.
        """
        ...

    def status(self) -> ForceStatus:
        ...


class BrainSource(InputSource, Protocol):
    def sample(self, timestamp: float) -> BrainState | None:
        ...

    def status(self) -> SourceStatus:
        ...


class SignalSourceBase:
    """No-op event and lifecycle hooks for sources that do not read the window."""

    def handle_event(self, event: Any, *, focus_lost: bool) -> bool:
        return False

    def suspend(self) -> None:
        pass

    def lose_focus(self) -> None:
        self.suspend()

    def reset(self) -> None:
        pass

    def close(self) -> None:
        pass
