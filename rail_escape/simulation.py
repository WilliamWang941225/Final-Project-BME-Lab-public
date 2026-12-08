from dataclasses import replace
from math import hypot, inf
from random import Random

from .geometry import EPSILON, AttackArea, Position, sweep_contact
from .model import (
    GHOST_TAG,
    UTILITY_WEAPONS,
    AttackStage,
    BrainState,
    EventKind,
    GameConfig,
    GameEvent,
    GamePhase,
    GameSnapshot,
    GameStats,
    Ghost,
    Hand,
    InputFrame,
    UtilityWeapon,
    WeaponPhase,
    finite_number,
)
from .weapons import LeftHandAbility, StagedWeapon


INITIAL_FOG = 0.0
POSSESSION_FOG_GAIN = 0.1
POSSESSION_FOG_DURATION = 3
FOG_RATE = {BrainState.RELAX: -0.30, BrainState.FOCUS: 0.18, BrainState.STROOP: 0.0}


ATTACK_SLOW_DELAY = 0.15


class GameSimulation:
    def __init__(self, config: GameConfig | None = None, seed: int = 7):
        self.config = config if config is not None else GameConfig()
        self.seed = seed
        self._last_input: InputFrame | None = None
        self.restart()

    @property
    def track(self):
        return self.config.track

    def restart(self):
        """Reset the course and seed, keeping the input clock monotonic."""
        self._phase = GamePhase.WAITING
        self._neutral_since_suspend = False
        self._brain = BrainState.FOCUS
        self._cart_s = self.config.cart_initial_s
        self._monster_s = self.config.monster_initial_s
        self._speed = self.config.v_focus
        self._elapsed = 0.0
        self._last_possession_s: float | None = None
        self._fog = INITIAL_FOG
        self._slow_remaining = 0.0
        self._attack_slow_remaining = 0.0
        self._pending_attack_slows: list[tuple[float, float]] = []
        self._boost_until = self._shield_until = 0.0
        self._boost_total = self._shield_total = 0.0
        self._boost_speed = self._shield_radius = 0.0
        self._ghosts: dict[int, Ghost] = {}
        self._next_ghost_id = 1
        self._next_spawn = self.config.spawn_interval
        self._rng = Random(self.seed)
        self._ghost_speed_rng = Random(f"ghost-speed:{self.seed}")
        self._stats = GameStats()
        self._left = LeftHandAbility(self.config)
        self._right = StagedWeapon(self.config.weapon, self.config)

    @property
    def _hands(self):
        return self._left, self._right

    def start(self) -> bool:
        if self._phase is not GamePhase.WAITING:
            return False
        return self._enter_running()

    def resume(self) -> bool:
        if self._phase is not GamePhase.PAUSED:
            return False
        return self._enter_running()

    def _enter_running(self) -> bool:
        if not self._neutral_since_suspend:
            return False
        self._phase = GamePhase.RUNNING
        self._left.accept_neutral(self._last_input.left_strength)
        self._right.accept_neutral(self._last_input.right_strength)
        return True

    def pause(self) -> bool:
        if self._phase is not GamePhase.RUNNING:
            return False
        self._phase = GamePhase.PAUSED
        self._neutral_since_suspend = False
        for hand in self._hands:
            hand.interrupt(discard_attack=True)
        return True

    def apply_input(self, frame: InputFrame) -> bool:
        """Accept a fresh normalized sample and queue any confirmed releases."""
        if self._phase in (GamePhase.WON, GamePhase.LOST):
            return False
        timestamp = frame.timestamp_s
        strengths = (frame.left_strength, frame.right_strength)
        if not isinstance(frame.brain, BrainState) or not finite_number(timestamp) or timestamp < 0:
            return False
        if not all(finite_number(strength) and 0 <= strength <= 1 for strength in strengths):
            return False
        previous = self._last_input
        if previous is not None and timestamp <= previous.timestamp_s:
            return False
        self._last_input = frame
        self._brain = frame.brain
        if self._phase is not GamePhase.RUNNING:
            self._neutral_since_suspend = all(strength < self.config.force_off for strength in strengths)
            return True

        if previous is not None and timestamp > previous.timestamp_s + self.config.max_sample_gap:
            for hand in self._hands:
                hand.interrupt(discard_attack=False)
        self._left.apply_sample(timestamp, frame.left_strength, frame.brain)
        self._right.apply_sample(timestamp, frame.right_strength)
        return True

    def add_ghost(self, ghost: Ghost):
        """Add a ghost to the course, reserving its ID from automatic spawns."""
        if ghost.id in self._ghosts:
            raise ValueError(f"Ghost ID {ghost.id} is already on the course")
        self._ghosts[ghost.id] = ghost
        self._next_ghost_id = max(self._next_ghost_id, ghost.id + 1)

    def _target_speed(self) -> float:
        target = self.config.speed_for(self._brain)
        if self._elapsed < self._boost_until:
            target += self._boost_speed
        if self._left.charging and self._left.kind is not None:
            target *= UTILITY_WEAPONS[self._left.kind].charge_speed_multiplier
        if self._attack_slow_remaining > 0:
            target *= 0.55
        return target * self.config.slow_multiplier if self._slow_remaining > 0 else target

    def _active_effect(self) -> tuple[UtilityWeapon, float, float] | None:
        if self._elapsed < self._shield_until:
            return UtilityWeapon.SHIELD, self._shield_until - self._elapsed, self._shield_total
        if self._elapsed < self._boost_until:
            return UtilityWeapon.BOOST, self._boost_until - self._elapsed, self._boost_total
        return None

    def snapshot(self) -> GameSnapshot:
        origin = self.track.position_at(self._cart_s)
        tangent = self.track.tangent_at(self._cart_s)
        return GameSnapshot(
            phase=self._phase,
            brain=self._brain,
            cart_pos=origin,
            monster_pos=self.track.position_at(self._monster_s),
            cart_s=self._cart_s,
            monster_s=self._monster_s,
            speed=self._speed,
            target_speed=self._target_speed(),
            chase_gap=self._cart_s - self._monster_s,
            progress=self._cart_s / self.track.length,
            ghosts=tuple(self._ghosts.values()),
            left=self._left.snapshot(self._brain, self._active_effect()),
            right=self._right.snapshot(lambda stage, mean: self._aim_attack(origin, tangent, stage, mean)[0]),
            slow_remaining=self._slow_remaining,
            elapsed=self._elapsed,
            stats=self._stats,
            fog=self._fog,
            boost_remaining=max(0.0, self._boost_until - self._elapsed),
            shield_remaining=max(0.0, self._shield_until - self._elapsed),
            last_possession_s=self._last_possession_s,
            shield_reach=self.config.cart_radius + self._shield_radius if self._elapsed < self._shield_until else 0.0,
            boost_strength=self._boost_speed if self._elapsed < self._boost_until else 0.0,
        )

    def step(self, dt: float) -> tuple[GameEvent, ...]:
        if not finite_number(dt) or dt < 0:
            raise ValueError("Simulation step must be finite, nonnegative seconds")
        if self._phase is not GamePhase.RUNNING:
            return ()
        events: list[GameEvent] = []
        if self._finish_if_needed(events):
            return tuple(events)
        self._resolve_attacks(events)

        initial_s = self._cart_s
        travel_time = self._advance_rail(dt)
        self._right.advance_cooldown(travel_time)
        step_start = self._elapsed
        self._elapsed += travel_time
        # The left hand's cooldown only runs once its effect is over.
        effect_end = max(self._boost_until, self._shield_until)
        self._left.advance_cooldown(max(0.0, self._elapsed - max(step_start, effect_end)))
        self._advance_fog(travel_time)
        self._slow_remaining = max(0.0, self._slow_remaining - travel_time)
        self._attack_slow_remaining = max(0.0, self._attack_slow_remaining - travel_time)
        pending = []
        for start, end in self._pending_attack_slows:
            if start <= self._elapsed + EPSILON:
                self._attack_slow_remaining = max(self._attack_slow_remaining, end - self._elapsed)
            else:
                pending.append((start, end))
        self._pending_attack_slows = pending
        self._move_ghosts(initial_s, self._cart_s, travel_time, events)
        if not self._finish_if_needed(events):
            self._despawn_ghosts(events)
            self._spawn_if_due(events)
        return tuple(events)

    def _advance_fog(self, dt: float) -> None:
        gap = self._cart_s - self._monster_s
        pressure = max(0.0, min(1.0, (12.0 - gap) / 9.0))
        rate = FOG_RATE[self._brain] + 0.12 * pressure
        possession_gain = 0.0
        if self._last_possession_s is not None:
            effect_end = self._last_possession_s + POSSESSION_FOG_DURATION
            step_start = self._elapsed - dt
            active_time = max(
                0.0, min(self._elapsed, effect_end) - max(step_start, self._last_possession_s)
            )
            possession_gain = active_time * POSSESSION_FOG_GAIN / POSSESSION_FOG_DURATION

        self._fog = max(0.0, min(1.0, self._fog + rate * dt + possession_gain))

    def _advance_rail(self, dt: float) -> float:
        # A fixed step first updates velocity within the acceleration limit,
        # then sweeps both track positions at their step velocities.
        target = self._target_speed()
        limit = self.config.cart_accel * dt
        change = max(-limit, min(target - self._speed, limit))
        self._speed += change
        finish_time = (self.track.length - self._cart_s) / self._speed if self._speed > 0 else inf
        closing_speed = self.config.monster_speed - self._speed
        gap = self._cart_s - self._monster_s
        shielded = self._elapsed < self._shield_until
        catch_time = (gap - self.config.catch_distance) / closing_speed if closing_speed > 0 and not shielded else inf
        travel_time = min(dt, finish_time, catch_time)
        self._cart_s = min(self.track.length, self._cart_s + self._speed * travel_time)
        self._monster_s = min(self.track.length, self._monster_s + self.config.monster_speed * travel_time)
        if shielded:
            self._monster_s = min(self._monster_s, self._cart_s - self.config.catch_distance - 1e-6)
        return travel_time

    def _finish_if_needed(self, events: list[GameEvent]) -> bool:
        if self._elapsed >= self._shield_until and self._cart_s - self._monster_s <= self.config.catch_distance + EPSILON:
            self._phase = GamePhase.LOST
            kind = EventKind.LOST
        elif self._cart_s >= self.track.length - EPSILON:
            self._phase = GamePhase.WON
            kind = EventKind.WON
        else:
            return False
        events.append(GameEvent(kind, pos=self.track.position_at(self._cart_s)))
        for hand in self._hands:
            hand.interrupt(discard_attack=True)
        return True

    def _resolve_attacks(self, events: list[GameEvent]) -> None:
        origin = self.track.position_at(self._cart_s)
        tangent = self.track.tangent_at(self._cart_s)
        attack = self._right.resolve_attack()
        if attack is not None:
            stage, mean = attack
            area, target = self._aim_attack(origin, tangent, stage, mean)
            hit_ids = sorted(ghost.id for ghost in self._ghosts.values()
                             if area.intersects_circle(ghost.pos, ghost.hit_radius))
            events.append(GameEvent(EventKind.ATTACK, area, target.id if target else None,
                                    target.pos if target else origin))
            recoil = self.config.weapon.recoil
            if recoil > 0:
                slow_start = self._elapsed + ATTACK_SLOW_DELAY
                self._pending_attack_slows.append((slow_start, slow_start + recoil))
            for ghost_id in hit_ids:
                ghost = self._ghosts.pop(ghost_id)
                events.append(GameEvent(EventKind.BANISH, ghost_id=ghost_id, pos=ghost.pos))
            self._stats = replace(self._stats, shots=self._stats.shots + 1,
                                  banished=self._stats.banished + len(hit_ids))

        ability = self._left.resolve_attack()
        if ability is not None:
            kind, charge = ability
            definition = UTILITY_WEAPONS[kind]
            strength = definition.max_strength * charge
            duration = definition.max_duration * charge
            if kind is UtilityWeapon.BOOST:
                self._boost_speed, self._boost_until, self._boost_total = strength, self._elapsed + duration, duration
                events.append(GameEvent(EventKind.BOOST, pos=origin))
            else:
                self._shield_radius, self._shield_until, self._shield_total = strength, self._elapsed + duration, duration
                events.append(GameEvent(EventKind.SHIELD, pos=origin))

    def _aim_attack(self, origin: Position, tangent: Position, stage: AttackStage,
                    mean: float) -> tuple[AttackArea, Ghost | None]:
        """Circle around the cart, or a cone auto-aimed at the nearest ghost it can reach."""
        weapon = self.config.weapon
        radius = weapon.radius_for(mean)
        candidates = []
        for ghost in self._ghosts.values():
            dx, dy = ghost.pos[0] - origin[0], ghost.pos[1] - origin[1]
            distance = hypot(dx, dy)
            if distance <= radius + ghost.hit_radius + EPSILON:
                candidates.append((distance, ghost.id, ghost, dx, dy))
        candidates.sort()

        if stage is AttackStage.CIRCLE:
            area = AttackArea.circle(origin, radius, direction=tangent, hand=Hand.RIGHT, mean=mean)
            return area, candidates[0][2] if candidates else None
        for distance, _, ghost, dx, dy in candidates:
            direction = (dx / distance, dy / distance) if distance else tangent
            area = AttackArea.cone(origin, direction, radius, weapon.cone_angle_deg, hand=Hand.RIGHT, mean=mean)
            if area.intersects_circle(ghost.pos, ghost.hit_radius):
                return area, ghost
        return AttackArea.cone(origin, tangent, radius, weapon.cone_angle_deg, hand=Hand.RIGHT, mean=mean), None

    def _move_ghosts(self, s_from: float, s_to: float, dt: float, events: list[GameEvent]):
        if not self._ghosts:
            return
        path = self.track.path_between(s_from, s_to)
        cart_start = path[0][1]
        for ghost in tuple(self._ghosts.values()):
            gx, gy = ghost.pos
            dx, dy = cart_start[0] - gx, cart_start[1] - gy
            separation = hypot(dx, dy)
            speed = self.config.ghost_speed if ghost.speed is None else ghost.speed
            max_travel = speed * dt
            move_time_fraction = min(1.0, separation / max_travel) if max_travel > 0 else 1.0
            advance = min(1.0, max_travel / separation) if separation > 0 else 0.0
            dx, dy = dx * advance, dy * advance
            shielded = self._elapsed < self._shield_until
            protection = self._shield_radius if shielded else 0.0
            if self._touches_ghost(path, ghost, (dx, dy), move_time_fraction, protection):
                if shielded:
                    del self._ghosts[ghost.id]
                    events.append(GameEvent(EventKind.BANISH, ghost_id=ghost.id, pos=ghost.pos))
                    self._stats = replace(self._stats, banished=self._stats.banished + 1)
                    continue
                if self._elapsed < self._boost_until:
                    self._boost_until = self._elapsed
                self._slow_remaining = self.config.slow_duration
                self._last_possession_s = self._elapsed
                if self._left.phase is WeaponPhase.CHARGING:
                    self._left.interrupt(discard_attack=True)
                del self._ghosts[ghost.id]
                self._stats = replace(self._stats, possessions=self._stats.possessions + 1)
                events.append(GameEvent(EventKind.POSSESSION, ghost_id=ghost.id, pos=ghost.pos))
            elif dx or dy:
                self._ghosts[ghost.id] = replace(ghost, pos=(gx + dx, gy + dy))

    def _touches_ghost(self, path: tuple[tuple[float, Position], ...], ghost: Ghost,
                       displacement: Position, stop_at: float, protection: float = 0.0) -> bool:
        radius = self.config.cart_radius + ghost.hit_radius + protection

        def relative(fraction: float, cart: Position) -> Position:
            travelled = min(1.0, fraction / stop_at) if stop_at else 0.0
            return (cart[0] - ghost.pos[0] - travelled * displacement[0],
                    cart[1] - ghost.pos[1] - travelled * displacement[1])

        for (t0, start), (t1, end) in zip(path, path[1:]):
            before, after = relative(t0, start), relative(t1, end)
            if t0 < stop_at < t1:
                fraction = (stop_at - t0) / (t1 - t0)
                stop_cart = (start[0] + (end[0] - start[0]) * fraction,
                             start[1] + (end[1] - start[1]) * fraction)
                mid = relative(stop_at, stop_cart)
                if sweep_contact(before, mid, radius):
                    return True
                before = mid
            if sweep_contact(before, after, radius):
                return True
        return False

    def _despawn_ghosts(self, events: list[GameEvent]):
        for ghost in tuple(self._ghosts.values()):
            if self._cart_s - self.track.project(ghost.pos) > self.config.despawn_distance:
                del self._ghosts[ghost.id]
                events.append(GameEvent(EventKind.DESPAWN, ghost_id=ghost.id, pos=ghost.pos))

    def _spawn_if_due(self, events: list[GameEvent]):
        if self._next_spawn is None or self._elapsed + EPSILON < self._next_spawn:
            return
        intervals = 1 + int(max(0.0, self._elapsed + EPSILON - self._next_spawn) / self.config.spawn_interval)
        self._next_spawn += intervals * self.config.spawn_interval
        for _ in range(min(intervals, self.config.max_ghosts - len(self._ghosts))):
            ghost = self._spawn_one()
            if ghost is not None:
                self.add_ghost(ghost)
                events.append(GameEvent(EventKind.SPAWN, ghost_id=ghost.id, pos=ghost.pos))

    def _spawn_one(self) -> Ghost | None:
        config = self.config
        max_ahead = min(config.spawn_ahead_max, self.track.length - self._cart_s - EPSILON)
        if max_ahead < config.spawn_ahead_min:
            return None

        cart_x, cart_y = self.track.position_at(self._cart_s)
        speed = config.ghost_speed * self._ghost_speed_rng.uniform(0.75, 1.5)
        approach_speed = max(config.v_relax, config.v_focus, config.v_stroop) + speed
        # A spawn must leave time to react and charge the quickest attack (the cone).
        min_contact = approach_speed * (config.weapon.cone_time + config.reaction_time)
        for _ in range(config.spawn_attempts):
            s = self._cart_s + self._rng.uniform(config.spawn_ahead_min, max_ahead)
            lateral = self._rng.uniform(config.spawn_track_distance, config.spawn_lateral_max)
            lateral *= self._rng.choice((-1, 1))
            x, y = self.track.position_at(s)
            dx, dy = self.track.tangent_at(s)
            pos = (x - dy * lateral, y + dx * lateral)
            if self.track.distance(pos) + EPSILON < config.spawn_track_distance:
                continue
            before_contact = hypot(pos[0] - cart_x, pos[1] - cart_y) - config.cart_radius - config.ghost_radius
            if before_contact < min_contact:
                continue
            # A lateral offset near a bend can project to a different rail segment.
            projected_s = self.track.project(pos)
            projected_ahead = projected_s - self._cart_s
            if not config.spawn_ahead_min - EPSILON <= projected_ahead <= max_ahead + EPSILON:
                continue
            if projected_s >= self.track.length:
                continue
            return Ghost(self._next_ghost_id, GHOST_TAG, pos, config.ghost_radius, speed=speed)
        return None
