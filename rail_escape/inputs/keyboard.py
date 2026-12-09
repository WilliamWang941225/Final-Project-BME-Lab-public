"""Keyboard commands plus keyboard mocks of the brain and force sources."""

import pygame

from ..model import BrainState
from .base import Action, ForceStatus, SourceStatus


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
COMMAND_KEYS = {
    pygame.K_SPACE: Action.SPACE,
    pygame.K_r: Action.RESTART,
    pygame.K_h: Action.HELP,
    pygame.K_ESCAPE: Action.QUIT,
    pygame.K_s: Action.SKIP,
    pygame.K_c: Action.CALIBRATE,
}
KEYBOARD = SourceStatus("Keyboard", keyboard=True)


def _key_event(event: pygame.event.Event, keys) -> bool:
    return event.type in (pygame.KEYDOWN, pygame.KEYUP) and event.key in keys


class _HeldKeys:
    """Track held keys so auto-repeat and duplicate presses count once."""

    def __init__(self):
        self._held = set()

    def press(self, event: pygame.event.Event) -> bool:
        """Record a key edge. Return True only for a fresh press."""
        if event.type == pygame.KEYUP:
            self._held.discard(event.key)
            return False
        if event.key in self._held or getattr(event, "repeat", False):
            return False
        self._held.add(event.key)
        return True

    def clear(self):
        self._held.clear()


class KeyboardCommands:
    """Space, R, H and Esc. Always read from the keyboard."""

    def __init__(self):
        self._keys = _HeldKeys()

    def handle_event(self, event: pygame.event.Event) -> Action | None:
        if not _key_event(event, COMMAND_KEYS) or not self._keys.press(event):
            return None
        return COMMAND_KEYS[event.key]

    def lose_focus(self):
        self._keys.clear()


class KeyboardBrain:
    """1 / 2 / 3 select Relax / Focus / Stroop."""

    def __init__(self):
        self._keys = _HeldKeys()
        self.reset()

    def reset(self):
        self.brain = BrainState.FOCUS

    def handle_event(self, event: pygame.event.Event, *, focus_lost: bool) -> bool:
        if not _key_event(event, BRAIN_KEYS) or not self._keys.press(event):
            return False
        self.brain = BRAIN_KEYS[event.key]
        return True

    def sample(self, timestamp: float) -> BrainState:
        return self.brain

    def status(self) -> SourceStatus:
        return KEYBOARD

    def suspend(self):
        pass

    def lose_focus(self):
        self._keys.clear()

    def close(self):
        pass


class StroopOverrideBrain:
    """A hardware brain source plus the keyboard Stroop state it cannot detect.

    The EEG classifier only reports Relax / Focus. Key 3 forces Stroop; key 1
    or 2 hands control back to the hardware source. Connection status always
    comes from the hardware source, so signal loss still pauses the game.
    """

    def __init__(self, inner):
        self.inner = inner
        self._keys = _HeldKeys()
        self.stroop = False

    def handle_event(self, event: pygame.event.Event, *, focus_lost: bool) -> bool:
        changed = self.inner.handle_event(event, focus_lost=focus_lost)
        if _key_event(event, BRAIN_KEYS) and self._keys.press(event):
            stroop = BRAIN_KEYS[event.key] is BrainState.STROOP
            changed = changed or stroop != self.stroop
            self.stroop = stroop
        return changed

    def sample(self, timestamp: float) -> BrainState | None:
        state = self.inner.sample(timestamp)
        if state is None:          # no valid hardware data: no input, even during Stroop
            return None
        return BrainState.STROOP if self.stroop else state

    def status(self) -> SourceStatus:
        # The HUD does not advertise Stroop (EEG never reports it); while key 3 forces it,
        # the name says so and keyboard-assist mode shows the way back.
        inner = self.inner.status()
        name = f"{inner.name} · Stroop" if self.stroop else inner.name
        hint = " (1/2=EEG)" if self.stroop else ""
        return SourceStatus(name, keyboard=False, connected=inner.connected, hint=hint)

    def suspend(self):
        self.inner.suspend()

    def lose_focus(self):
        self._keys.clear()
        self.inner.lose_focus()

    def reset(self):
        self.stroop = False
        self.inner.reset()

    def calibration_task(self, **options):
        make = getattr(self.inner, "calibration_task", None)
        return make(**options) if make is not None else None

    def close(self):
        self.inner.close()


class KeyboardForce:
    """Hold F / J to apply a configurable mock strength; Q/E and U/O adjust it."""

    def __init__(self):
        self._held = set()
        self._must_release = set()
        self.reset()

    def reset(self):
        self._force_pct = dict.fromkeys(WEAPON_KEYS, 75)

    @property
    def left_force(self) -> float:
        return self._force_pct[pygame.K_f] / 100

    @property
    def right_force(self) -> float:
        return self._force_pct[pygame.K_j] / 100

    @property
    def release_required(self) -> bool:
        return bool(self._must_release or self._held.intersection(WEAPON_KEYS))

    def handle_event(self, event: pygame.event.Event, *, focus_lost: bool) -> bool:
        if not (_key_event(event, WEAPON_KEYS) or _key_event(event, FORCE_KEYS)):
            return False
        key = event.key
        if focus_lost and key in WEAPON_KEYS:
            # SDL may announce a synthetic release before focus loss.
            # Require a release observed in a subsequent focused poll.
            if event.type == pygame.KEYDOWN:
                self._must_release.add(key)
            return False
        if event.type == pygame.KEYUP:
            self._held.discard(key)
            self._must_release.discard(key)
            return key in WEAPON_KEYS
        if key in self._held or key in self._must_release or getattr(event, "repeat", False):
            return False
        self._held.add(key)
        if key in FORCE_KEYS:
            weapon, change = FORCE_KEYS[key]
            self._force_pct[weapon] = max(20, min(100, self._force_pct[weapon] + change))
        return True

    def sample(self, timestamp: float) -> tuple[float, float] | None:
        if self._must_release:
            return None
        return (
            self.left_force if pygame.K_f in self._held else 0.0,
            self.right_force if pygame.K_j in self._held else 0.0,
        )

    def status(self) -> ForceStatus:
        return ForceStatus(KEYBOARD, self.left_force, self.right_force, self.release_required)

    def suspend(self):
        self._must_release.update(self._held.intersection(WEAPON_KEYS))
        self._held.difference_update(WEAPON_KEYS)

    def lose_focus(self):
        self.suspend()
        self._held.clear()

    def close(self):
        pass
