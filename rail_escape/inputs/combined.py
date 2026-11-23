"""Combine command keys, a brain source and a force source into game input."""

from typing import Any, Protocol

from ..model import InputFrame
from .base import Action, BrainSource, ForceSource, InputStatus


class CommandSource(Protocol):
    def handle_event(self, event: Any) -> Action | None: ...
    def lose_focus(self) -> None: ...


class CombinedInput:
    """Route window events and build ``InputFrame`` samples for the core.

    Commands (start, restart, help, quit) always come from the keyboard.
    Brain state and hand strengths come from interchangeable sources.
    """

    def __init__(self, commands: CommandSource, brain: BrainSource, force: ForceSource):
        self.commands = commands
        self.brain = brain
        self.force = force
        self.focused = True

    @property
    def _sources(self):
        return self.brain, self.force

    def handle(self, event: Any, *, focus_lost: bool = False) -> Action | None:
        if not self.focused:
            return None
        action = self.commands.handle_event(event)
        if action is not None:
            return action
        changed = False
        for source in self._sources:
            changed = source.handle_event(event, focus_lost=focus_lost) or changed
        return Action.SAMPLE if changed else None

    def sample(self, timestamp: float) -> InputFrame | None:
        if not self.focused:
            return None
        brain = self.brain.sample(timestamp)
        force = self.force.sample(timestamp)
        if brain is None or force is None:
            return None
        return InputFrame(timestamp, brain, *force)

    def status(self) -> InputStatus:
        return InputStatus(self.force.status(), self.brain.status(), self.focused)

    @property
    def neutral(self) -> bool:
        return self.status().neutral

    @property
    def connected(self) -> bool:
        return self.status().connected

    def suspend(self):
        for source in self._sources:
            source.suspend()

    def lose_focus(self):
        self.commands.lose_focus()
        for source in self._sources:
            source.lose_focus()
        self.focused = False

    def gain_focus(self):
        self.focused = True

    def reset(self):
        for source in self._sources:
            source.reset()

    def close(self):
        for source in self._sources:
            source.close()
