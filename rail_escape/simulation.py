from dataclasses import replace
from math import hypot, inf, sqrt
from random import Random

from .geometry import EPSILON, AttackArea, Position, sweep_contact
from .model import (
    BEND_STOP_S,
    DEMO_PRESSURE_WINDOWS,
    DEMO_TRACK,
    GHOST_TAG,
    OPENING_DECOY_POS,
    OPENING_DECOY_S,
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


PREPARATION_FOG_MIN = 0.00
PREPARATION_FOG_MAX = 0.70
POSSESSION_FOG_GAIN = 0.1
POSSESSION_FOG_DURATION = 3
FOG_RATE = {BrainState.RELAX: -0.30, BrainState.FOCUS: 0.18, BrainState.STROOP: 0.0}

PREPARATION_FOG_RATE = {BrainState.RELAX: -0.65, BrainState.FOCUS: 0.45, BrainState.STROOP: 0.0}


HIGH_FOG_THRESHOLD = 0.60
LOW_FOG_THRESHOLD = 0.45
ATTACK_SLOW_DELAY = 0.15
WARMUP_GHOST_POINTS = (28.0, 76.0)
BEND_MARKER_DISTANCE = 9.0
BEND_WARNING_DISTANCE = 6.0
BEND_BRAKE_ACCEL = 2.0
BEND_CRAWL_SPEED = 1.0
BEND_SECOND_GHOST_DELAY = 0.7
BEND_MIN_STOP = 1.5
BEND_MAX_STOP = 2.25
CHASER_HIT_RADIUS = 0.5
CHASER_KNOCKBACK = 1.5
CHASER_STAGGER_TIME = 0.65


class GameSimulation:
    def __init__(self, config: GameConfig | None = None, seed: int = 7):
        self.config = config if config is not None else GameConfig()
        self.seed = seed
        self._last_input: InputFrame | None = None
        self.restart()

    @property
    def track(self):
        return self.config.track

    @property
    def phase(self) -> GamePhase:
        return self._phase

    def restart(self):
        """Reset the course and seed, keeping the input clock monotonic."""
        self._phase = GamePhase.WAITING
        self._neutral_since_suspend = False
        self._brain = BrainState.FOCUS
        self._cart_s = self.config.cart_initial_s
        self._monster_s = self.config.monster_initial_s
        self._speed = self.config.v_focus
        self._elapsed = 0.0
        self._bend_pending = self.track == DEMO_TRACK and self._cart_s < BEND_STOP_S
        self._warmup_points = [s for s in WARMUP_GHOST_POINTS if self._bend_pending and self._cart_s < s]
        self._pressure_window: tuple[float, float, int] | None = None
        self._bend_started: float | None = None
        self._bend_spawned = 0
        self._bend_uncleared: set[int] = set()
        self._chaser_stagger_until = 0.0
        self._last_possession_s: float | None = None
        self._fog = PREPARATION_FOG_MIN
        self._waiting_sample_at: float | None = None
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
        if self._phase is GamePhase.WAITING:
            if self._waiting_sample_at is not None:
                dt = timestamp - self._waiting_sample_at
                if dt <= self.config.max_sample_gap:
                    self._change_fog(PREPARATION_FOG_RATE[self._brain] * dt)
            self._waiting_sample_at = timestamp
        self._last_input = frame
        self._brain = frame.brain
        if self._phase is not GamePhase.RUNNING:
            self._neutral_since_suspend = all(strength < self.config.force_off for strength in strengths)
            return True

        if previous is not None and timestamp > previous.timestamp_s + self.config.max_sample_gap:
            for hand in self._hands:
                hand.interrupt(discard_attack=False)
        self._left.apply_sample(timestamp, frame.left_strength)
        self._right.apply_sample(timestamp, frame.right_strength)
        return True

    def add_ghost(self, ghost: Ghost):
        """Add a ghost to the course, reserving its ID from automatic spawns."""
        if ghost.id in self._ghosts:
            raise ValueError(f"Ghost ID {ghost.id} is already on the course")
        self._ghosts[ghost.id] = ghost
        self._next_ghost_id = max(self._next_ghost_id, ghost.id + 1)

    def _target_speed(self) -> float:
        if self._bend_started is not None:
            return 0.0
        target = self.config.speed_for(self._brain)
        if self._elapsed < self._boost_until:
            target += self._boost_speed
        if self._left.charging:
            target *= UTILITY_WEAPONS[self._left.kind].charge_speed_multiplier
        if self._attack_slow_remaining > 0:
            target *= 0.55
        if self._slow_remaining > 0:
            target *= self.config.slow_multiplier
        if self._bend_pending:
            remaining = max(0.0, BEND_STOP_S - self._cart_s)
            target = min(target, sqrt(BEND_CRAWL_SPEED ** 2 + 2 * BEND_BRAKE_ACCEL * remaining))
        return target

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
            left=self._left.snapshot(self._active_effect()),
            right=self._right.snapshot(lambda stage, mean: self._aim_attack(origin, tangent, stage, mean)[0]),
            slow_remaining=self._slow_remaining,
            elapsed=self._elapsed,
            stats=self._stats,
            fog=self._fog,
            boost_remaining=max(0.0, self._boost_until - self._elapsed),
            shield_remaining=max(0.0, self._shield_until - self._elapsed),
            last_possession_s=self._last_possession_s,
            bend_marker=(self.track.position_at(BEND_STOP_S)
                         if self._bend_started is not None or (
                             self._bend_pending and BEND_STOP_S - self._cart_s <= BEND_MARKER_DISTANCE
                         ) else None),
            bend_decoy=self._visible_decoy(),
            bend_stopped=self._bend_started is not None,
            chaser_staggered=self._elapsed < self._chaser_stagger_until,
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

        if dt == 0:
            self._advance_world(0, events)
            return tuple(events)

        remaining = dt
        while remaining > 0 and self._phase is GamePhase.RUNNING:
            self._update_bend_wave(events)
            travel_time = self._advance_world(remaining, events)
            if travel_time <= 0:
                break
            remaining -= travel_time
        return tuple(events)

    def _visible_decoy(self) -> Position | None:
        if self._bend_warning:
            return self.track.position_at(BEND_STOP_S)
        if self.track == DEMO_TRACK and OPENING_DECOY_S - 7.0 <= self._cart_s < OPENING_DECOY_S + 1.5:
            return OPENING_DECOY_POS
        return None

    @property
    def _bend_warning(self) -> bool:
        return self._bend_pending and BEND_STOP_S - self._cart_s <= BEND_WARNING_DISTANCE

    def _update_bend_wave(self, events: list[GameEvent]) -> None:
        while self._warmup_points and self._cart_s >= self._warmup_points[0] - EPSILON:
            launch = self._warmup_points.pop(0)
            x, y = self.track.position_at(launch)
            dx, dy = self.track.tangent_at(launch)
            lateral = 1.8 if launch == WARMUP_GHOST_POINTS[0] else -2.2
            ghost = Ghost(self._next_ghost_id, GHOST_TAG,
                          (x + 4.0 * dx - lateral * dy, y + 4.0 * dy + lateral * dx),
                          self.config.ghost_radius, speed=0.8)
            self.add_ghost(ghost)
            events.append(GameEvent(EventKind.SPAWN, ghost_id=ghost.id, pos=ghost.pos))

        if self._bend_pending and self._cart_s >= BEND_STOP_S - EPSILON:
            self._cart_s = BEND_STOP_S
            self._speed = 0.0
            self._bend_pending = False
            self._bend_started = self._elapsed
            events.append(GameEvent(EventKind.BEND_STOP, pos=self.track.position_at(BEND_STOP_S)))

        if self._bend_started is None:
            return
        age = self._elapsed - self._bend_started
        if self._bend_spawned == 0:
            self._spawn_bend_ghost(1, events)
        if self._bend_spawned == 1 and age + EPSILON >= BEND_SECOND_GHOST_DELAY:
            self._spawn_bend_ghost(-1, events)
            events.append(GameEvent(EventKind.CHASER_APPROACH, pos=self.track.position_at(self._monster_s)))
        if age + EPSILON >= BEND_MAX_STOP or (age + EPSILON >= BEND_MIN_STOP and not self._bend_uncleared):
            self._bend_started = None

    def _spawn_bend_ghost(self, side: int, events: list[GameEvent]) -> None:
        x, y = self.track.position_at(BEND_STOP_S)
        dx, dy = self.track.tangent_at(BEND_STOP_S)
        lateral = side * 2.2
        ahead = 2.1 if side > 0 else 0.7
        ghost = Ghost(self._next_ghost_id, GHOST_TAG,
                      (x + ahead * dx - lateral * dy, y + ahead * dy + lateral * dx),
                      self.config.ghost_radius, speed=1.05)
        self.add_ghost(ghost)
        self._bend_spawned += 1
        self._bend_uncleared.add(ghost.id)
        events.append(GameEvent(EventKind.SPAWN, ghost_id=ghost.id, pos=ghost.pos))

    def _advance_world(self, dt: float, events: list[GameEvent]) -> float:
        if self._bend_started is not None:
            age = self._elapsed - self._bend_started
            if self._bend_spawned < 2:
                until = BEND_SECOND_GHOST_DELAY
            elif not self._bend_uncleared and age + EPSILON < BEND_MIN_STOP:
                until = BEND_MIN_STOP
            else:
                until = BEND_MAX_STOP
            dt = min(dt, until - age)
        if self._elapsed < self._chaser_stagger_until:
            dt = min(dt, self._chaser_stagger_until - self._elapsed)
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
            self._update_bend_wave(events)
            self._despawn_ghosts(events)
            self._spawn_if_due(events)
        return travel_time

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

        self._change_fog(rate * dt + possession_gain)

    def _change_fog(self, delta: float) -> None:
        low, high = (PREPARATION_FOG_MIN, PREPARATION_FOG_MAX) if self.phase is GamePhase.WAITING else (0.0, 1.0)
        self._fog = max(low, min(high, self._fog + delta))
        if self._fog >= HIGH_FOG_THRESHOLD:
            self._left.kind = UtilityWeapon.SHIELD
        elif self._fog <= LOW_FOG_THRESHOLD:
            self._left.kind = UtilityWeapon.BOOST

    def _advance_rail(self, dt: float) -> float:
        # A fixed step first updates velocity within the acceleration limit,
        # then sweeps both track positions at their step velocities.
        target = self._target_speed()
        limit = self.config.cart_accel * dt
        change = max(-limit, min(target - self._speed, limit))
        self._speed += change
        finish_time = (self.track.length - self._cart_s) / self._speed if self._speed > 0 else inf
        if self._bend_pending and self._speed > 0:
            finish_time = min(finish_time, (BEND_STOP_S - self._cart_s) / self._speed)
        monster_speed = 0.0 if self._elapsed < self._chaser_stagger_until else self.config.monster_speed
        closing_speed = monster_speed - self._speed
        gap = self._cart_s - self._monster_s
        shielded = self._elapsed < self._shield_until
        catch_time = (gap - self.config.catch_distance) / closing_speed if closing_speed > 0 and not shielded else inf
        travel_time = min(dt, finish_time, catch_time)
        self._cart_s = min(self.track.length, self._cart_s + self._speed * travel_time)
        self._monster_s = min(self.track.length, self._monster_s + monster_speed * travel_time)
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
            monster_pos = self.track.position_at(self._monster_s)
            monster_hit = area.intersects_circle(monster_pos, CHASER_HIT_RADIUS)
            impact = target.pos if target else (monster_pos if monster_hit else origin)
            events.append(GameEvent(EventKind.ATTACK, area, target.id if target else None, impact))
            if monster_hit:
                self._monster_s = max(0.0, self._monster_s - CHASER_KNOCKBACK)
                self._chaser_stagger_until = self._elapsed + CHASER_STAGGER_TIME
                events.append(GameEvent(EventKind.CHASER_HIT, pos=monster_pos))
            recoil = self.config.weapon.recoil
            if recoil > 0:
                slow_start = self._elapsed + ATTACK_SLOW_DELAY
                self._pending_attack_slows.append((slow_start, slow_start + recoil))
            for ghost_id in hit_ids:
                self._bend_uncleared.discard(ghost_id)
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
            else:
                self._shield_radius, self._shield_until, self._shield_total = strength, self._elapsed + duration, duration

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
        x, y = self.track.position_at(self._monster_s)
        dx, dy = x - origin[0], y - origin[1]
        distance = hypot(dx, dy)
        if 0 < distance <= radius + CHASER_HIT_RADIUS:
            tangent = (dx / distance, dy / distance)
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
                    self._bend_uncleared.discard(ghost.id)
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
        interval = self.config.spawn_interval
        if interval is None:
            return
        if self.track == DEMO_TRACK:
            window = next((window for window in DEMO_PRESSURE_WINDOWS
                           if window[0] <= self._cart_s < window[0] + window[1]), None)
            if window is None:
                self._pressure_window = None
                return
            if window != self._pressure_window:
                self._pressure_window = window
                self._next_spawn = self._elapsed
            interval *= window[2]
        if self._elapsed + EPSILON < self._next_spawn:
            return
        intervals = 1 + int(max(0.0, self._elapsed + EPSILON - self._next_spawn) / interval)
        self._next_spawn += intervals * interval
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
