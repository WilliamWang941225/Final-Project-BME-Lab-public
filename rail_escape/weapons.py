"""Hold/release state machines for the two hands.

Both hands share press confirmation, arming and cooldown (``_HandMachine``):

* A press counts once the strength reaches ``force_on`` and stays above
  ``force_off`` for ``press_confirm`` seconds; a sample below ``force_off``
  is a release.
* Holding during a cooldown adds no charge. If the hand is still held
  (``>= force_on``) when the cooldown ends, a new charge starts with the
  next sample instead of waiting for a release.
* ``interrupt()`` (pause, sample gap) disarms the hand until it is seen at
  rest again.
* Possession ``drain()``s a left-hand charge instead: the charge falls to 0
  over ``possession_drain_time`` like a short cooldown, and a hand still held
  then starts a new charge without first being released.

``StagedWeapon`` is the right hand: hold time picks nothing / cone / circle and
the mean strength picks the radius. ``LeftHandAbility`` is the left hand: the
fog selects shield or boost before each charge starts. ``StartGrip`` is the
two-hand squeeze that starts or resumes the game, measured like a weapon hold.
"""

from collections import deque
from collections.abc import Callable

from .geometry import EPSILON, AttackArea
from .model import (
    UTILITY_WEAPONS,
    AbilitySnapshot,
    AttackStage,
    GameConfig,
    StagedWeaponDefinition,
    UtilityWeapon,
    WeaponPhase,
    WeaponSnapshot,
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
        """Disarm on pause or a sample gap, preserving any active cooldown."""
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
    """A charge retains the ability selected when it starts."""

    def __init__(self, config: GameConfig):
        self.selected_kind = UtilityWeapon.BOOST
        self.queued: tuple[UtilityWeapon, float] | None = None
        self.cooldown_total = 0.0
        self._drain_from = 0.0
        super().__init__(config)

    @property
    def kind(self) -> UtilityWeapon:
        return self._charge_kind if self._charge_kind is not None else self.selected_kind

    @property
    def definition(self):
        return UTILITY_WEAPONS[self.kind]

    def _reset_charge(self):
        self._charge_kind: UtilityWeapon | None = None
        self._last_charge_at = 0.0
        self._progress = 0.0

    def _begin_charge(self, timestamp: float):
        self._charge_kind = self.selected_kind
        self._last_charge_at = timestamp
        self._progress = 0.0
        self._drain_from = 0.0

    def drain(self, duration: float):
        """Possession: the charge falls to 0 over ``duration`` and nothing accumulates or fires meanwhile.

        The hand stays armed. Like the end of a cooldown, a hand still held at
        ``force_on`` when the drain ends starts a new charge with its next sample.
        """
        self._drain_from = self.charge_progress
        self._reset_charge()
        self._confirm_at = None
        self._resume_pending = False
        self.phase = WeaponPhase.COOLDOWN
        self.cooldown_total = self.cooldown_remaining = duration

    @property
    def draining(self) -> float:
        """The drained charge still shown, falling linearly to 0."""
        if self.phase is not WeaponPhase.COOLDOWN or self._drain_from <= 0 or self.cooldown_total <= 0:
            return 0.0
        return self._drain_from * self.cooldown_remaining / self.cooldown_total

    def _accumulate(self, timestamp: float, strength: float):
        dt = timestamp - self._last_charge_at
        self._last_charge_at = timestamp
        self._progress = min(1.0, self._progress + dt / self.definition.charge_time)

    @property
    def charge_progress(self) -> float:
        return self._progress if self.charging else 0.0

    def _release(self) -> bool:
        progress = self.charge_progress
        if progress + EPSILON < self.definition.min_charge:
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

    def snapshot(self, active: tuple[UtilityWeapon, float, float] | None) -> AbilitySnapshot:
        """``active`` is the running effect as (kind, remaining, total), if any."""
        if active is not None:
            kind, locked = active[0], True
        elif self.queued is not None:
            kind, locked = self.queued[0], True
        else:
            kind, locked = self.kind, self.charging
        remaining, total = (active[1], active[2]) if active is not None else (0.0, 0.0)
        return AbilitySnapshot(
            self.phase, kind, locked, self.charge_progress, UTILITY_WEAPONS[kind].min_charge,
            self.cooldown_remaining, self.cooldown_total, remaining, total, self.armed, self.draining,
        )


class StartGrip:
    """Both hands squeezed at the weapon's top strength level start or resume the game.

    The grip is measured the way a weapon hold is, not sample by sample: real
    EMG jitters around a full squeeze (its top is the calibration's 95th
    percentile), so single samples below the top level are normal.

    * A hold starts when both hands reach ``force_on`` and ends when either
      drops below ``force_off`` or a sample gap occurs.
    * Each hand's strength is its time-weighted mean over the last
      ``grip_start_time`` seconds of the hold; the weaker hand must reach
      ``grip_start_strength``.
    * After ``reset()`` (restart, pause, start) a hold only starts once a hand
      has been seen at rest, so a squeeze held through a pause never resumes.
    """

    _TOLERANCE = 1e-9

    def __init__(self, config: GameConfig):
        self.config = config
        self.reset()

    def reset(self):
        self._armed = False
        self._end_hold()

    def _end_hold(self):
        self._start: float | None = None
        self._last: tuple[float, float, float] | None = None   # (timestamp, left, right)
        # Segments (t0, t1, left, right) covering the last grip_start_time seconds of the hold.
        self._segments: deque[tuple[float, float, float, float]] = deque()

    def apply_sample(self, timestamp: float, left: float, right: float, *, gap: bool):
        config = self.config
        if min(left, right) < config.force_off:
            self._armed = True                       # a hand at rest: the next squeeze is a fresh grip
            self._end_hold()
            return
        if gap:
            self._end_hold()
        if self._start is None:
            if self._armed and min(left, right) >= config.force_on:
                self._start, self._last = timestamp, (timestamp, left, right)
            return
        t0, held_left, held_right = self._last
        if timestamp > t0:
            self._segments.append((t0, timestamp, held_left, held_right))
            window_start = timestamp - config.grip_start_time
            while self._segments and self._segments[0][1] <= window_start:
                self._segments.popleft()
        self._last = (timestamp, left, right)

    def _held(self) -> float:
        return 0.0 if self._start is None else self._last[0] - self._start

    def _weaker_mean(self) -> float | None:
        """The weaker hand's time-weighted mean over the trailing window of the hold."""
        held = self._held()
        if held <= 0:
            return None
        span = min(held, self.config.grip_start_time)
        window_start = self._last[0] - span
        left = right = 0.0
        for t0, t1, held_left, held_right in self._segments:
            width = t1 - max(t0, window_start)
            left += held_left * width
            right += held_right * width
        return min(left, right) / span

    @property
    def progress(self) -> float:
        """0-1: hold time towards ``grip_start_time`` times strength towards the top level; 1 starts."""
        mean = self._weaker_mean()
        if mean is None:
            return 0.0
        config = self.config
        time_part = min(1.0, self._held() / config.grip_start_time + self._TOLERANCE)
        strength_part = min(1.0, mean / config.grip_start_strength + self._TOLERANCE)
        return time_part * strength_part
