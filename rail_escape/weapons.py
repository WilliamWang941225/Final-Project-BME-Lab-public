"""Hold/release state machines for the two hands.

Both hands share press confirmation, arming and cooldown (``_HandMachine``):

* A press counts once the strength reaches ``force_on`` and stays above
  ``force_off`` for ``press_confirm`` seconds; a sample below ``force_off``
  is a release.
* Holding during a cooldown adds no charge. If the hand is still held
  (``>= force_on``) when the cooldown ends, a new charge starts with the
  next sample instead of waiting for a release.
* ``interrupt()`` (pause, sample gap, possession) disarms the hand until it is
  seen at rest again.

``StagedWeapon`` is the right hand: hold time picks nothing / cone / circle and
the mean strength picks the radius. ``LeftHandAbility`` is the left hand: the
brain state at the start of a charge locks shield (Relax) or boost.
"""

from collections import deque
from collections.abc import Callable

from .geometry import EPSILON, AttackArea
from .model import (
    UTILITY_WEAPONS,
    AbilitySnapshot,
    AttackStage,
    BrainState,
    GameConfig,
    StagedWeaponDefinition,
    UtilityWeapon,
    WeaponPhase,
    WeaponSnapshot,
    ability_for,
)


class _HandMachine:
    """Shared press / release / cooldown logic. Subclasses own the charge itself."""

    def __init__(self, config: GameConfig):
        self.config = config
        self.phase = WeaponPhase.IDLE
        self.armed = False
        self.cooldown_remaining = 0.0
        self._strength: float | None = None
        self._confirm_at: float | None = None
        self._resume_pending = False
        self._reset_charge()

    # ---- hooks -----------------------------------------------------------
    def _reset_charge(self):
        raise NotImplementedError

    def _begin_charge(self, timestamp: float):
        raise NotImplementedError

    def _accumulate(self, timestamp: float, strength: float):
        raise NotImplementedError

    def _release(self) -> bool:
        """Queue the result of a release. Return False if the release does nothing."""
        raise NotImplementedError

    def _has_queued(self) -> bool:
        raise NotImplementedError

    def _discard_queued(self):
        raise NotImplementedError

    # ---- lifecycle ---------------------------------------------------------
    def interrupt(self, *, discard_attack: bool):
        """Disarm on pause, a sample gap or possession, preserving any active cooldown."""
        self.armed = False
        self._strength = None
        self._confirm_at = None
        self._resume_pending = False
        self._reset_charge()
        if discard_attack:
            self._discard_queued()
        if self.cooldown_remaining == 0 and not self._has_queued():
            self.phase = WeaponPhase.IDLE

    def accept_neutral(self, strength: float):
        """The hand was seen at rest (game start or resume)."""
        self._strength = strength
        self.armed = True

    @property
    def charging(self) -> bool:
        """A charge is running (not just waiting for its first sample after a cooldown)."""
        return self.phase is WeaponPhase.CHARGING and not self._resume_pending

    def apply_sample(self, timestamp: float, strength: float):
        held_strength = self._strength
        self._strength = strength
        neutral = strength < self.config.force_off

        if self.phase is WeaponPhase.COOLDOWN:
            if neutral:
                self.armed = True
            return
        if not self.armed:
            if neutral:
                self.accept_neutral(strength)
            return
        if self.phase is WeaponPhase.IDLE:
            self._confirm_press(timestamp, strength)
            return

        if self._resume_pending:
            # The cooldown ended while the hand was held: charge from this sample.
            self._resume_pending = False
            if neutral:
                self.phase = WeaponPhase.IDLE
            else:
                self._begin_charge(timestamp)
            return

        self._accumulate(timestamp, held_strength)
        if neutral:
            self.phase = WeaponPhase.COOLDOWN if self._release() else WeaponPhase.IDLE
            self._reset_charge()

    def _confirm_press(self, timestamp: float, strength: float):
        if strength < self.config.force_off:
            self._confirm_at = None
            return
        if self._confirm_at is None and strength >= self.config.force_on:
            self._confirm_at = timestamp
        if self._confirm_at is not None and timestamp >= self._confirm_at + self.config.press_confirm:
            # Start the charge at the confirmation sample; confirmation samples
            # do not count towards the mean.
            self._confirm_at = None
            self.phase = WeaponPhase.CHARGING
            self._begin_charge(timestamp)
        elif strength < self.config.force_on:
            self._confirm_at = None

    def advance_cooldown(self, dt: float):
        if self.phase is not WeaponPhase.COOLDOWN or self._has_queued():
            return
        self.cooldown_remaining = max(0.0, self.cooldown_remaining - dt)
        if self.cooldown_remaining > EPSILON:
            return
        self.cooldown_remaining = 0.0
        held = self.armed and self._strength is not None and self._strength >= self.config.force_on
        if held:
            self.phase = WeaponPhase.CHARGING
            self._resume_pending = True
        else:
            self.phase = WeaponPhase.IDLE


class StagedWeapon(_HandMachine):
    """Right hand: T < T1 nothing, T1..T2 cone, T >= T2 circle; mean strength sets the radius."""

    def __init__(self, definition: StagedWeaponDefinition, config: GameConfig):
        self.definition = definition
        self.queued: tuple[AttackStage, float] | None = None
        super().__init__(config)

    def _reset_charge(self):
        self._start: float | None = None
        self._held = 0.0
        self._integral = 0.0
        # Segments (t0, t1, strength) in hold time covering the last T3 seconds.
        self._segments: deque[tuple[float, float, float]] = deque()
        self._window_integral = 0.0
        self._best: float | None = None

    def _begin_charge(self, timestamp: float):
        self._reset_charge()
        self._start = timestamp

    def _accumulate(self, timestamp: float, strength: float):
        t0, t1 = self._held, timestamp - self._start
        if t1 <= t0:
            return
        full = self.definition.full_time
        if t0 < full < t1:
            # Score the first complete window [0, T3] before sliding past it.
            self._consider((self._integral + strength * (full - t0)) / full)
        self._held = t1
        area = strength * (t1 - t0)
        self._integral += area
        self._segments.append((t0, t1, strength))
        self._window_integral += area
        if t1 < full:
            return
        start = t1 - full
        while self._segments and self._segments[0][1] <= start:
            s0, s1, value = self._segments.popleft()
            self._window_integral -= value * (s1 - s0)
        s0, _, value = self._segments[0]
        window = self._window_integral - value * max(0.0, start - s0)
        self._consider(window / full)

    def _consider(self, mean: float):
        self._best = mean if self._best is None else max(self._best, mean)

    def mean(self) -> float | None:
        if self._held <= 0:
            return None
        value = self._best if self._best is not None else self._integral / self._held
        return max(0.0, min(1.0, value))

    def _release(self) -> bool:
        stage = self.definition.stage_at(self._held)
        if stage is AttackStage.CHARGING:
            return False
        self.queued = (stage, self.mean())
        return True

    def _has_queued(self) -> bool:
        return self.queued is not None

    def _discard_queued(self):
        self.queued = None

    def resolve_attack(self) -> tuple[AttackStage, float] | None:
        queued = self.queued
        if queued is not None:
            self.queued = None
            self.cooldown_remaining = self.definition.cooldown
        return queued

    def snapshot(self, preview_for: Callable[[AttackStage, float], AttackArea]) -> WeaponSnapshot:
        definition = self.definition
        held, stage, next_in, mean, level, radius, preview = 0.0, AttackStage.CHARGING, None, None, None, None, None
        if self.phase is WeaponPhase.CHARGING:
            held = self._held
            stage = definition.stage_at(held)
            next_at = definition.next_stage_at(held)
            next_in = None if next_at is None else next_at - held
            mean = self.mean()
            if mean is not None:
                level = definition.level_for(mean)
                radius = definition.radius_for(mean)
                if stage is not AttackStage.CHARGING:
                    preview = preview_for(stage, mean)
        return WeaponSnapshot(self.phase, stage, held, next_in, mean, level, radius,
                              self.cooldown_remaining, self.armed, definition, preview)


class LeftHandAbility(_HandMachine):
    """Left hand: charge time scales a shield (Relax) or a boost (Focus / Stroop).

    The ability is locked when the charge starts, so a brain state that changes
    mid-charge does not swap or cancel it.
    """

    def __init__(self, config: GameConfig):
        self.kind: UtilityWeapon | None = None
        self.queued: tuple[UtilityWeapon, float] | None = None
        self.cooldown_total = 0.0
        self._brain = BrainState.FOCUS
        super().__init__(config)

    @property
    def definition(self):
        return UTILITY_WEAPONS[self.kind or ability_for(self._brain)]

    def apply_sample(self, timestamp: float, strength: float, brain: BrainState = BrainState.FOCUS):
        self._brain = brain
        super().apply_sample(timestamp, strength)

    def _reset_charge(self):
        self._start: float | None = None
        self._held = 0.0

    def _begin_charge(self, timestamp: float):
        self._start = timestamp
        self._held = 0.0
        self.kind = ability_for(self._brain)

    def _accumulate(self, timestamp: float, strength: float):
        self._held = max(self._held, timestamp - self._start)

    @property
    def charge_progress(self) -> float:
        if not self.charging or self.kind is None:
            return 0.0
        return min(1.0, self._held / UTILITY_WEAPONS[self.kind].charge_time)

    def _release(self) -> bool:
        progress = self.charge_progress
        if progress < UTILITY_WEAPONS[self.kind].min_charge:
            return False
        self.queued = (self.kind, progress)
        return True

    def _has_queued(self) -> bool:
        return self.queued is not None

    def _discard_queued(self):
        self.queued = None

    def resolve_attack(self) -> tuple[UtilityWeapon, float] | None:
        queued = self.queued
        if queued is not None:
            self.queued = None
            self.cooldown_total = self.cooldown_remaining = UTILITY_WEAPONS[queued[0]].cooldown
        return queued

    def snapshot(self, brain: BrainState, active: tuple[UtilityWeapon, float, float] | None) -> AbilitySnapshot:
        """``active`` is the running effect as (kind, remaining, total), if any."""
        if self.charging and self.kind is not None:
            kind, locked = self.kind, True
        elif active is not None:
            kind, locked = active[0], True
        else:
            kind, locked = ability_for(brain), False
        remaining, total = (active[1], active[2]) if active is not None else (0.0, 0.0)
        return AbilitySnapshot(
            self.phase, kind, locked, self.charge_progress, UTILITY_WEAPONS[kind].min_charge,
            self.cooldown_remaining, self.cooldown_total, remaining, total, self.armed,
        )
