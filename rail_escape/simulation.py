from dataclasses import replace
from math import hypot, inf
from random import Random

from .geometry import EPSILON, AttackArea, Position, sweep_contact
from .model import (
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
    WeaponSnapshot,
    finite_number,
)
from .weapons import Weapon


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
        self._slow_remaining = 0.0
        self._ghosts: dict[int, Ghost] = {}
        self._next_ghost_id = 1
        self._next_spawn = self.config.spawn_interval
        self._rng = Random(self.seed)
        self._stats = GameStats()
        self._hands = {
            Hand.LEFT: Weapon(self.config.left_weapon, self.config),
            Hand.RIGHT: Weapon(self.config.right_weapon, self.config),
        }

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
        self._hands[Hand.LEFT].accept_neutral(self._last_input.left_strength)
        self._hands[Hand.RIGHT].accept_neutral(self._last_input.right_strength)
        return True

    def pause(self) -> bool:
        if self._phase is not GamePhase.RUNNING:
            return False
        self._phase = GamePhase.PAUSED
        self._neutral_since_suspend = False
        for weapon in self._hands.values():
            weapon.interrupt(discard_attack=True)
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

        gapped = previous is not None and timestamp > previous.timestamp_s + self.config.max_sample_gap
        for weapon, strength in zip(self._hands.values(), strengths):
            if gapped:
                weapon.interrupt(discard_attack=False)
            weapon.apply_sample(timestamp, strength)
        return True

    def add_ghost(self, ghost: Ghost):
        """Add a ghost to the course, reserving its ID from automatic spawns."""
        if ghost.id in self._ghosts:
            raise ValueError(f"Ghost ID {ghost.id} is already on the course")
        self._ghosts[ghost.id] = ghost
        self._next_ghost_id = max(self._next_ghost_id, ghost.id + 1)

    def _target_speed(self) -> float:
        target = self.config.speed_for(self._brain)
        return target * self.config.slow_multiplier if self._slow_remaining > 0 else target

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
            left_weapon=self._weapon_snapshot(Hand.LEFT, origin, tangent),
            right_weapon=self._weapon_snapshot(Hand.RIGHT, origin, tangent),
            slow_remaining=self._slow_remaining,
            elapsed=self._elapsed,
            stats=self._stats,
        )

    def _weapon_snapshot(self, hand: Hand, origin: Position, tangent: Position) -> WeaponSnapshot:
        def reach_for(mean: float) -> float:
            area, _ = self._aim_attack(hand, origin, tangent, mean)
            return area.reach

        return self._hands[hand].snapshot(reach_for)

    def step(self, dt: float) -> tuple[GameEvent, ...]:
        if not finite_number(dt) or dt < 0:
            raise ValueError("Simulation step must be finite, nonnegative seconds")
        if self._phase is not GamePhase.RUNNING:
            return ()
        events: list[GameEvent] = []
        if self._finish_if_needed(events):
            return tuple(events)
        recoil = self._resolve_attacks(events)
        if recoil:
            initial_s = self._cart_s
            self._cart_s = max(0.0, initial_s - recoil)
            self._move_ghosts(initial_s, self._cart_s, 0.0, events)
            if self._finish_if_needed(events):
                return tuple(events)

        initial_s = self._cart_s
        travel_time = self._advance_rail(dt)
        for weapon in self._hands.values():
            weapon.advance_cooldown(travel_time)
        self._elapsed += travel_time
        self._slow_remaining = max(0.0, self._slow_remaining - travel_time)
        self._move_ghosts(initial_s, self._cart_s, travel_time, events)
        if not self._finish_if_needed(events):
            self._despawn_ghosts(events)
            self._spawn_if_due(events)
        return tuple(events)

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
        catch_time = (gap - self.config.catch_distance) / closing_speed if closing_speed > 0 else inf
        travel_time = min(dt, finish_time, catch_time)
        self._cart_s = min(self.track.length, self._cart_s + self._speed * travel_time)
        self._monster_s = min(self.track.length, self._monster_s + self.config.monster_speed * travel_time)
        return travel_time

    def _finish_if_needed(self, events: list[GameEvent]) -> bool:
        if self._cart_s - self._monster_s <= self.config.catch_distance + EPSILON:
            self._phase = GamePhase.LOST
            kind = EventKind.LOST
        elif self._cart_s >= self.track.length - EPSILON:
            self._phase = GamePhase.WON
            kind = EventKind.WON
        else:
            return False
        events.append(GameEvent(kind, pos=self.track.position_at(self._cart_s)))
        for weapon in self._hands.values():
            weapon.interrupt(discard_attack=True)
        return True

    def _resolve_attacks(self, events: list[GameEvent]) -> float:
        origin = self.track.position_at(self._cart_s)
        tangent = self.track.tangent_at(self._cart_s)
        hit_ids: set[int] = set()
        recoil = 0.0
        shot_count = 0
        for hand, weapon in self._hands.items():
            mean = weapon.resolve_attack()
            if mean is None:
                continue
            definition = weapon.definition
            area, target = self._aim_attack(hand, origin, tangent, mean)
            hit_ids.update(ghost.id for ghost in self._ghosts.values()
                           if ghost.tag == definition.tag and area.intersects_circle(ghost.pos, ghost.hit_radius))
            events.append(GameEvent(EventKind.ATTACK, area, target.id if target else None, target.pos if target else origin))
            recoil += definition.recoil
            shot_count += 1
        for ghost_id in sorted(hit_ids):
            ghost = self._ghosts.pop(ghost_id)
            events.append(GameEvent(EventKind.BANISH, ghost_id=ghost_id, pos=ghost.pos))
        if shot_count:
            self._stats = replace(self._stats, shots=self._stats.shots + shot_count,
                                  banished=self._stats.banished + len(hit_ids))
        return recoil

    def _aim_attack(self, hand: Hand, origin: Position, tangent: Position, mean: float) -> tuple[AttackArea, Ghost | None]:
        weapon = self._hands[hand]
        definition = weapon.definition
        candidates = []
        for ghost in self._ghosts.values():
            if ghost.tag != definition.tag:
                continue
            dx, dy = ghost.pos[0] - origin[0], ghost.pos[1] - origin[1]
            distance = hypot(dx, dy)
            if distance <= definition.pattern.max_reach + ghost.hit_radius + EPSILON:
                candidates.append((distance, ghost.id, ghost, dx, dy))

        for distance, _, ghost, dx, dy in sorted(candidates):
            direction = (dx / distance, dy / distance) if distance else tangent
            area = weapon.build_area(origin, direction, hand, mean)
            if area.intersects_circle(ghost.pos, ghost.hit_radius):
                return area, ghost
        return weapon.build_area(origin, tangent, hand, mean), None

    def _move_ghosts(self, s_from: float, s_to: float, dt: float, events: list[GameEvent]):
        if not self._ghosts:
            return
        path = self.track.path_between(s_from, s_to)
        cart_start = path[0][1]
        for ghost in tuple(self._ghosts.values()):
            gx, gy = ghost.pos
            dx, dy = cart_start[0] - gx, cart_start[1] - gy
            separation = hypot(dx, dy)
            max_travel = self.config.ghost_speed * dt
            move_time_fraction = min(1.0, separation / max_travel) if max_travel > 0 else 1.0
            advance = min(1.0, max_travel / separation) if separation > 0 else 0.0
            dx, dy = dx * advance, dy * advance
            if self._touches_ghost(path, ghost, (dx, dy), move_time_fraction):
                self._slow_remaining = self.config.slow_duration
                del self._ghosts[ghost.id]
                self._stats = replace(self._stats, possessions=self._stats.possessions + 1)
                events.append(GameEvent(EventKind.POSSESSION, ghost_id=ghost.id, pos=ghost.pos))
            elif dx or dy:
                self._ghosts[ghost.id] = replace(ghost, pos=(gx + dx, gy + dy))

    def _touches_ghost(self, path: tuple[tuple[float, Position], ...], ghost: Ghost,
                       displacement: Position, stop_at: float) -> bool:
        radius = self.config.cart_radius + ghost.hit_radius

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
        approach_speed = max(config.v_relax, config.v_focus, config.v_stroop) + config.ghost_speed
        for _ in range(config.spawn_attempts):
            definition = self._rng.choice((config.left_weapon, config.right_weapon))
            s = self._cart_s + self._rng.uniform(config.spawn_ahead_min, max_ahead)
            lateral = self._rng.uniform(config.spawn_track_distance, config.spawn_lateral_max)
            lateral *= self._rng.choice((-1, 1))
            x, y = self.track.position_at(s)
            dx, dy = self.track.tangent_at(s)
            pos = (x - dy * lateral, y + dx * lateral)
            if self.track.distance(pos) + EPSILON < config.spawn_track_distance:
                continue
            before_contact = hypot(pos[0] - cart_x, pos[1] - cart_y) - config.cart_radius - config.ghost_radius
            if before_contact < approach_speed * (definition.charge_time + config.reaction_time):
                continue
            # A lateral offset near a bend can project to a different rail segment.
            projected_s = self.track.project(pos)
            projected_ahead = projected_s - self._cart_s
            if not config.spawn_ahead_min - EPSILON <= projected_ahead <= max_ahead + EPSILON:
                continue
            if projected_s >= self.track.length:
                continue
            return Ghost(self._next_ghost_id, definition.tag, pos, config.ghost_radius)
        return None
