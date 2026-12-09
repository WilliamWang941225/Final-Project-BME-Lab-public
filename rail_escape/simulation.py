from dataclasses import replace
from math import dist, hypot, inf
from random import Random

from .geometry import EPSILON, AttackArea, Position, sweep_contact
from .model import (
    DEMO_FOURTH_SECTION_S,
    DEMO_PRESSURE_WINDOWS,
    DEMO_SECTION_BOUNDARIES,
    DEMO_STATION_S,
    DEMO_TRACK,
    GHOST_SPEED_MULTIPLIER_RANGE,
    GHOST_TAG,
    INTERCEPT_GHOST_EVERY,
    OPENING_DECOY_POS,
    OPENING_DECOY_S,
    PREPARATION_FOG_MIN,
    PREPARATION_FOG_RATE,
    SLOW_GHOST_CLOSE_CONTACT_MARGIN,
    SLOW_GHOST_CLOSE_SPAWN_CHANCE,
    SLOW_GHOST_CONTACT_CLEARANCE,
    SLOW_GHOST_LATERAL_OFFSETS,
    SLOW_GHOST_LATERAL_RANGE,
    SLOW_GHOST_LEAD_RANGE,
    SLOW_GHOST_MIN_SPAWN_INTERVAL,
    SLOW_GHOST_MIN_TRACK_DISTANCE,
    SLOW_GHOST_PROJECTED_AHEAD,
    SLOW_GHOST_SECTION_MARGIN,
    SLOW_GHOST_SPACING,
    SLOW_GHOST_MIN_SPEED_MULTIPLIER,
    SLOW_GHOST_STATION_CLEARANCE,
    SLOW_GHOST_TAG,
    UTILITY_WEAPONS,
    WARMUP_GHOST_POINTS,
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
    StationStop,
    STATION_CHASER_SPEED_MULTIPLIER,
    UtilityWeapon,
    WeaponPhase,
    finite_number,
    resolve_fog,
    running_fog_delta,
)
from .weapons import LeftHandAbility, StagedWeapon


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

    @property
    def phase(self) -> GamePhase:
        return self._phase

    def restart(self):
        """Reset the course and seed, keeping the input clock monotonic."""
        self._phase = GamePhase.WAITING
        self._neutral_since_suspend = False
        self._reset_grip()
        self._brain = BrainState.FOCUS
        self._cart_s = self.config.cart_initial_s
        self._monster_s = self.config.monster_initial_s
        self._speed = self.config.v_focus
        self._elapsed = 0.0
        self._station = StationStop(self.track == DEMO_TRACK and self._cart_s < DEMO_STATION_S)
        self._warmup_points = [s for s in WARMUP_GHOST_POINTS if self.track == DEMO_TRACK and self._cart_s < s]
        self._slow_ghost_points = []
        if self.track == DEMO_TRACK:
            self._slow_ghost_points = [
                start + offset
                for start, end in zip(DEMO_SECTION_BOUNDARIES, DEMO_SECTION_BOUNDARIES[1:])
                for offset in range(SLOW_GHOST_SECTION_MARGIN, int(end - start) - SLOW_GHOST_SECTION_MARGIN, SLOW_GHOST_SPACING)
                if start + offset > self._cart_s
                and abs(start + offset - DEMO_STATION_S) > SLOW_GHOST_STATION_CLEARANCE
            ]
        self._pressure_window: tuple[float, float, float] | None = None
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
        self._slow_ghosts_since_intercept = 0
        self._next_spawn = self.config.spawn_interval
        self._rng = Random(self.seed)
        self._ghost_speed_rng = Random(f"ghost-speed:{self.seed}")
        self._slow_ghost_rng = Random(f"slow-ghost:{self.seed}")
        self._next_slow_spawn = 0.0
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
        self._reset_grip()
        self._left.accept_neutral(self._last_input.left_strength)
        self._right.accept_neutral(self._last_input.right_strength)
        return True

    # ---- two-hand grip: start or resume without Space ------------------------
    def _reset_grip(self):
        # A grip only counts after a hand was seen below the top level, so a
        # squeeze held through a pause or a restart never starts the game.
        self._grip_armed = False
        self._grip_since: float | None = None

    def _track_grip(self, timestamp: float, strengths: tuple[float, float], previous: InputFrame | None):
        if min(strengths) < self.config.grip_start_strength:
            self._grip_armed = True
            self._grip_since = None
        elif self._grip_armed and (
            self._grip_since is None or previous is None
            or timestamp - previous.timestamp_s > self.config.max_sample_gap
        ):
            self._grip_since = timestamp

    @property
    def grip_progress(self) -> float:
        """0-1 progress of the both-hands grip at the top strength level (waiting or paused)."""
        if self._grip_since is None or self._last_input is None:
            return 0.0
        held = self._last_input.timestamp_s - self._grip_since
        return min(1.0, held / self.config.grip_start_time)

    def grip_start(self) -> bool:
        """Start or resume once both hands held the top level for ``grip_start_time``.

        Unlike Space, the hands are not armed here: each arms when it is next
        seen at rest, so the starting squeeze never charges an attack.
        """
        if self._phase not in (GamePhase.WAITING, GamePhase.PAUSED) or self.grip_progress < 1.0:
            return False
        self._phase = GamePhase.RUNNING
        self._reset_grip()
        return True

    def pause(self) -> bool:
        if self._phase is not GamePhase.RUNNING:
            return False
        self._phase = GamePhase.PAUSED
        self._neutral_since_suspend = False
        self._reset_grip()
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
            self._track_grip(timestamp, strengths, previous)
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
        target = self.config.speed_for(self._brain)
        if self._elapsed < self._boost_until:
            target += self._boost_speed
        if self._left.charging:
            target *= UTILITY_WEAPONS[self._left.kind].charge_speed_multiplier
        if self._attack_slow_remaining > 0:
            target *= 0.55
        if self._slow_remaining > 0:
            target *= self.config.slow_multiplier
        return min(target, self._station.speed_limit(self._cart_s, self._elapsed))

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
            bend_decoy=self._visible_decoy(),
            chaser_staggered=self._elapsed < self._chaser_stagger_until,
            shield_reach=self.config.cart_radius + self._shield_radius if self._elapsed < self._shield_until else 0.0,
            boost_strength=self._boost_speed if self._elapsed < self._boost_until else 0.0,
            start_grip=self.grip_progress,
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
            travel_time = self._advance_world(remaining, events)
            if travel_time <= 0:
                break
            remaining -= travel_time
        return tuple(events)

    def _visible_decoy(self) -> Position | None:
        if self.track == DEMO_TRACK and OPENING_DECOY_S - 7.0 <= self._cart_s < OPENING_DECOY_S + 1.5:
            return OPENING_DECOY_POS
        return None

    def _spawn_warmup_ghosts(self, events: list[GameEvent]) -> None:
        while self._warmup_points and self._cart_s >= self._warmup_points[0] - EPSILON:
            self._warmup_points.pop(0)
            self._spawn_course_ghost(events)

    def _spawn_trackside_ghosts(self, events: list[GameEvent]) -> None:
        while self._slow_ghost_points and self._slow_ghost_points[0] <= self._cart_s + EPSILON:
            self._slow_ghost_points.pop(0)
            self._spawn_course_ghost(events)

    def _spawn_course_ghost(self, events: list[GameEvent]) -> None:
        slots = self.config.max_ghosts - len(self._ghosts)
        if slots <= 0:
            return
        station_stop = self._station.dwell_remaining(self._elapsed) > 0
        slow_per_intercept = INTERCEPT_GHOST_EVERY - 1
        if station_stop or self._slow_ghosts_since_intercept >= slow_per_intercept:
            ghost = self._spawn_one()
            if ghost is not None:
                self.add_ghost(ghost)
                if not station_stop:
                    self._slow_ghosts_since_intercept -= slow_per_intercept
                events.append(GameEvent(EventKind.SPAWN, ghost_id=ghost.id, pos=ghost.pos))
            return

        if self._elapsed + EPSILON < self._next_slow_spawn:
            return
        slow_count = sum(ghost.tag == SLOW_GHOST_TAG for ghost in self._ghosts.values())
        if slow_count >= self.config.max_slow_ghosts:
            return
        ghost = self._spawn_slow_ghost()
        if ghost is None:
            return
        self.add_ghost(ghost)
        self._next_slow_spawn = self._elapsed + SLOW_GHOST_MIN_SPAWN_INTERVAL
        self._slow_ghosts_since_intercept += 1
        events.append(GameEvent(EventKind.SPAWN, ghost_id=ghost.id, pos=ghost.pos))

    def _spawn_slow_ghost(self) -> Ghost | None:
        cart_pos = self.track.position_at(self._cart_s)
        min_separation = self.config.ghost_spawn_min_separation
        lead_min, lead_max = SLOW_GHOST_LEAD_RANGE
        lead_max = min(lead_max, self.track.length - self._cart_s - EPSILON)
        if lead_max < lead_min:
            return None
        side = -1 if self._next_ghost_id % 2 else 1
        min_ahead, max_ahead = SLOW_GHOST_PROJECTED_AHEAD
        contact_radius = self.config.cart_radius + self.config.ghost_radius
        min_distance = max(SLOW_GHOST_MIN_TRACK_DISTANCE, contact_radius + SLOW_GHOST_CONTACT_CLEARANCE)
        preferred = self._slow_ghost_rng.uniform(*SLOW_GHOST_LATERAL_RANGE)
        candidates = [(offset, min_distance) for offset in (preferred, -preferred, *SLOW_GHOST_LATERAL_OFFSETS)]
        if self._slow_ghost_rng.random() < SLOW_GHOST_CLOSE_SPAWN_CHANCE:
            low, high = SLOW_GHOST_CLOSE_CONTACT_MARGIN
            close_offset = contact_radius + self._slow_ghost_rng.uniform(low, high)
            close_min = contact_radius + low
            candidates = [(close_offset, close_min), (-close_offset, close_min), *candidates]
        for _ in range(self.config.spawn_attempts):
            s = self._cart_s + self._slow_ghost_rng.uniform(lead_min, lead_max)
            x, y = self.track.position_at(s)
            dx, dy = self.track.tangent_at(s)
            for offset, clearance in candidates:
                lateral = offset * side
                pos = (x - lateral * dy, y + lateral * dx)
                if dist(pos, cart_pos) < min_separation:
                    continue
                projected = self.track.project(pos)
                if not self._cart_s + min_ahead <= projected <= self._cart_s + max_ahead:
                    continue
                if self.track.distance(pos) < clearance:
                    continue
                maximum = self.config.ghost_speed * GHOST_SPEED_MULTIPLIER_RANGE[1]
                minimum = min(maximum, self.config.slow_ghost_speed * SLOW_GHOST_MIN_SPEED_MULTIPLIER)
                speed = self._slow_ghost_rng.uniform(minimum, maximum)
                return Ghost(self._next_ghost_id, SLOW_GHOST_TAG, pos, self.config.ghost_radius, speed=speed)
        return None

    def _advance_world(self, dt: float, events: list[GameEvent]) -> float:
        if self._elapsed < self._chaser_stagger_until:
            dt = min(dt, self._chaser_stagger_until - self._elapsed)
        dwell_remaining = self._station.dwell_remaining(self._elapsed)
        if dwell_remaining > 0:
            dt = min(dt, dwell_remaining)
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
            self._spawn_warmup_ghosts(events)
            self._despawn_ghosts(events)
            self._spawn_if_due(events)
            self._spawn_trackside_ghosts(events)
        return travel_time

    def _advance_fog(self, dt: float) -> None:
        delta = running_fog_delta(
            self._brain, self._cart_s - self._monster_s, self._elapsed, dt, self._last_possession_s,
            self.track == DEMO_TRACK and self._cart_s >= DEMO_FOURTH_SECTION_S,
        )
        self._change_fog(delta)

    def _change_fog(self, delta: float) -> None:
        self._fog, self._left.selected_kind = resolve_fog(
            self._fog, delta, self.phase, self._left.selected_kind,
        )

    def _advance_rail(self, dt: float) -> float:
        # A fixed step first updates velocity within the acceleration limit,
        # then sweeps both track positions at their step velocities.
        target = self._target_speed()
        accel = self._station.acceleration(
            self.config.cart_accel, self._cart_s, self._elapsed, self._speed, target,
        )
        limit = accel * dt
        change = max(-limit, min(target - self._speed, limit))
        self._speed += change
        finish_time = (self.track.length - self._cart_s) / self._speed if self._speed > 0 else inf
        monster_speed = 0.0 if self._elapsed < self._chaser_stagger_until else self.config.monster_speed
        if self._station.dwell_remaining(self._elapsed) > 0:
            monster_speed *= STATION_CHASER_SPEED_MULTIPLIER
        closing_speed = monster_speed - self._speed
        gap = self._cart_s - self._monster_s
        shielded = self._elapsed < self._shield_until
        catch_time = (gap - self.config.catch_distance) / closing_speed if closing_speed > 0 and not shielded else inf
        station_time = self._station.time_to_arrive(self._cart_s, self._speed)
        travel_time = min(dt, finish_time, catch_time, station_time)
        self._cart_s = min(self.track.length, self._cart_s + self._speed * travel_time)
        self._monster_s = min(self.track.length, self._monster_s + monster_speed * travel_time)
        if station_time <= travel_time:
            self._cart_s = DEMO_STATION_S
            self._speed = 0.0
            self._station.arrive(self._elapsed + travel_time)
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
            monster_hit = area.intersects_circle(monster_pos, self.config.chaser_hit_radius)
            impact = target.pos if target else (monster_pos if monster_hit else origin)
            events.append(GameEvent(EventKind.ATTACK, area, target.id if target else None, impact))
            if monster_hit:
                self._monster_s = max(0.0, self._monster_s - self.config.chaser_knockback)
                self._chaser_stagger_until = self._elapsed + self.config.chaser_stagger_time
                events.append(GameEvent(EventKind.CHASER_HIT, pos=monster_pos))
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
                self._slow_remaining = self._attack_slow_remaining = 0.0
                self._pending_attack_slows.clear()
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
        x, y = self.track.position_at(self._monster_s)
        dx, dy = x - origin[0], y - origin[1]
        distance = hypot(dx, dy)
        if 0 < distance <= radius + self.config.chaser_hit_radius:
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
            if self.track == DEMO_TRACK:
                self._spawn_course_ghost(events)
                continue
            ghost = self._spawn_one()
            if ghost is not None:
                self.add_ghost(ghost)
                events.append(GameEvent(EventKind.SPAWN, ghost_id=ghost.id, pos=ghost.pos))

    def _spawn_one(self) -> Ghost | None:
        config = self.config
        max_ahead = min(config.spawn_ahead_max, self.track.length - self._cart_s - EPSILON)
        if max_ahead < config.spawn_ahead_min:
            return None

        cart_pos = self.track.position_at(self._cart_s)
        speed = config.ghost_speed * self._ghost_speed_rng.uniform(*GHOST_SPEED_MULTIPLIER_RANGE)
        min_separation = config.ghost_spawn_min_separation
        for _ in range(config.spawn_attempts):
            s = self._cart_s + self._rng.uniform(config.spawn_ahead_min, max_ahead)
            lateral = self._rng.uniform(config.spawn_track_distance, config.spawn_lateral_max)
            lateral *= self._rng.choice((-1, 1))
            x, y = self.track.position_at(s)
            dx, dy = self.track.tangent_at(s)
            pos = (x - dy * lateral, y + dx * lateral)
            if self.track.distance(pos) + EPSILON < config.spawn_track_distance:
                continue
            if dist(pos, cart_pos) < min_separation:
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
