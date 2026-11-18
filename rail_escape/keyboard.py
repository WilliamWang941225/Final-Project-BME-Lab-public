"""Translate ordered pygame events into keyboard settings and input samples."""

from enum import Enum, auto

import pygame

from .model import BrainState, InputFrame


BRAIN_KEYS = {
    pygame.K_1: BrainState.RELAX,
    pygame.K_2: BrainState.FOCUS,
    pygame.K_3: BrainState.STROOP,
}
WEAPON_KEYS = (pygame.K_f, pygame.K_j)
FORCE_KEYS = {
    pygame.K_q: (pygame.K_f, -10),
    pygame.K_e: (pygame.K_f, 10),
    pygame.K_u: (pygame.K_j, -10),
    pygame.K_o: (pygame.K_j, 10),
}


class Action(Enum):
    SAMPLE = auto()
    SPACE = auto()
    RESTART = auto()
    HELP = auto()
    QUIT = auto()


COMMAND_KEYS = {
    pygame.K_SPACE: Action.SPACE,
    pygame.K_r: Action.RESTART,
    pygame.K_h: Action.HELP,
    pygame.K_ESCAPE: Action.QUIT,
}
CONTROL_KEYS = {*BRAIN_KEYS, *WEAPON_KEYS, *FORCE_KEYS, *COMMAND_KEYS}


class KeyboardInput:
    def __init__(self):
        self.focused = True
        self._held = set()
        self._must_release = set()
        self.reset_settings()

    def reset_settings(self):
        self.brain = BrainState.FOCUS
        self._force_pct = dict.fromkeys(WEAPON_KEYS, 75)

    @property
    def left_force(self) -> float:
        return self._force_pct[pygame.K_f] / 100

    @property
    def right_force(self) -> float:
        return self._force_pct[pygame.K_j] / 100

    @property
    def neutral(self) -> bool:
        return self.focused and not (self._must_release or self._held.intersection(WEAPON_KEYS))

    @property
    def release_required(self) -> bool:
        return bool(self._must_release or self._held.intersection(WEAPON_KEYS))

    def suspend_weapons(self):
        self._must_release.update(self._held.intersection(WEAPON_KEYS))
        self._held.difference_update(WEAPON_KEYS)

    def lose_focus(self):
        self.suspend_weapons()
        self._held.clear()
        self.focused = False

    def sample(self, timestamp: float) -> InputFrame | None:
        if not self.focused or self._must_release:
            return None
        return InputFrame(
            timestamp, self.brain,
            self.left_force if pygame.K_f in self._held else 0.0,
            self.right_force if pygame.K_j in self._held else 0.0,
        )

    def handle(self, event: pygame.event.Event, *, focus_lost: bool = False) -> Action | None:
        if not self.focused or event.type not in (pygame.KEYDOWN, pygame.KEYUP):
            return None
        key = event.key
        if key not in CONTROL_KEYS:
            return None
        if focus_lost and key in WEAPON_KEYS:
            # SDL may announce a synthetic release before focus loss.
            # Require a release observed in a subsequent focused poll.
            if event.type == pygame.KEYDOWN:
                self._must_release.add(key)
            return None
        if event.type == pygame.KEYUP:
            self._held.discard(key)
            self._must_release.discard(key)
            return Action.SAMPLE if key in WEAPON_KEYS else None
        if key in self._held or key in self._must_release or getattr(event, "repeat", False):
            return None
        self._held.add(key)
        if key in BRAIN_KEYS:
            self.brain = BRAIN_KEYS[key]
        elif key in FORCE_KEYS:
            weapon, change = FORCE_KEYS[key]
            self._force_pct[weapon] = max(20, min(100, self._force_pct[weapon] + change))
        return COMMAND_KEYS.get(key, Action.SAMPLE)
