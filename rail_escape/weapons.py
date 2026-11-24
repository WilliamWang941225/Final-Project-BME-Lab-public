from collections.abc import Callable

from .geometry import EPSILON, AttackArea, Position
from .model import GameConfig, Hand, UtilityWeaponDefinition, WeaponDefinition, WeaponPhase, WeaponSnapshot


class ChargeAbility:
    def __init__(self, definition: WeaponDefinition | UtilityWeaponDefinition, config: GameConfig):
        self.definition = definition
        self.config = config
        self.phase = WeaponPhase.IDLE
        self.armed = False
        self.cooldown_remaining = 0.0
        self.queued_mean: float | None = None
        self._strength: float | None = None
        self._press_at: float | None = None
        self._integral = 0.0
        self._measured = 0.0

    def interrupt(self, *, discard_attack: bool):
        """Disarm on pause or a sample gap, preserving any active cooldown."""
        self.armed = False
        self._strength = None
        self._clear_press()
        if discard_attack:
            self.queued_mean = None
        if self.cooldown_remaining == 0 and self.queued_mean is None:
            self.phase = WeaponPhase.IDLE

    def accept_neutral(self, strength: float):
        self._strength = strength
        if self.phase is WeaponPhase.IDLE:
            self.armed = True

    def apply_sample(self, timestamp: float, strength: float):
        held_strength = self._strength
        self._strength = strength
        neutral = strength < self.config.force_off

        if self.phase is WeaponPhase.COOLDOWN:
            return
        if not self.armed:
            if neutral:
                self.accept_neutral(strength)
            return

        if self.phase is WeaponPhase.IDLE:
            self._confirm_press(timestamp, strength)
            return

        if self.phase is WeaponPhase.CHARGING:
            duration = self.definition.charge_time
            elapsed = timestamp - self._press_at
            ready = timestamp >= self._press_at + duration
            measured = duration if ready else min(elapsed, duration)
            self._integral += held_strength * (measured - self._measured)
            self._measured = measured
            if ready:
                self.phase = WeaponPhase.READY

        if neutral:
            if isinstance(self.definition, UtilityWeaponDefinition):
                if self.charge_progress >= self.definition.min_charge:
                    self.queued_mean = self.charge_progress
            elif self.phase is WeaponPhase.READY:
                self.queued_mean = self._mean()
            if self.queued_mean is not None:
                self.phase = WeaponPhase.COOLDOWN
                self.armed = False
            else:
                self.phase = WeaponPhase.IDLE
            self._clear_press()

    def _confirm_press(self, timestamp: float, strength: float):
        if strength < self.config.force_off:
            self._clear_press()
            return
        confirm = 0.0 if isinstance(self.definition, UtilityWeaponDefinition) else self.config.press_confirm
        if self._press_at is None and strength >= self.config.force_on:
            self._press_at = timestamp
        if self._press_at is not None and timestamp >= self._press_at + confirm:
            # Start charge at the confirmation sample and use its strength
            # for the first held interval.
            self._press_at = timestamp
            self.phase = WeaponPhase.CHARGING
        elif strength < self.config.force_on:
            self._clear_press()

    @property
    def charge_progress(self) -> float:
        return self._measured / self.definition.charge_time

    def _clear_press(self):
        self._press_at = None
        self._integral = 0.0
        self._measured = 0.0

    def _mean(self) -> float:
        return min(1.0, self._integral / self._measured)

    def resolve_attack(self) -> float | None:
        mean = self.queued_mean
        if mean is not None:
            self.queued_mean = None
            self.cooldown_remaining = self.definition.cooldown
        return mean

    def advance_cooldown(self, dt: float):
        if self.phase is not WeaponPhase.COOLDOWN or self.queued_mean is not None:
            return
        self.cooldown_remaining = max(0.0, self.cooldown_remaining - dt)
        if self.cooldown_remaining <= EPSILON:
            self.cooldown_remaining = 0.0
            self.phase = WeaponPhase.IDLE
            self.armed = self._strength is not None and self._strength < self.config.force_off

    def build_area(self, origin: Position, direction: Position, hand: Hand, mean: float) -> AttackArea:
        return self.definition.pattern.build_area(origin, direction, hand, self.definition.tag, mean)

    def snapshot(self, reach_for: Callable[[float], float]) -> WeaponSnapshot:
        mean = None
        charge = 0.0
        if self.phase is WeaponPhase.READY:
            charge = 1.0
            mean = self._mean()
        elif self.phase is WeaponPhase.CHARGING:
            charge = self._measured / self.definition.charge_time
            if self._measured:
                mean = self._mean()
        pattern = self.definition.pattern
        reach = reach_for(mean) if mean is not None else None
        return WeaponSnapshot(self.phase, self.definition.name, self.definition.tag, charge, mean,
                              self.cooldown_remaining, reach, pattern.max_reach, self.armed)
