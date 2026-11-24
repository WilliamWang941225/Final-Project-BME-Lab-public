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
    UTILITY_WEAPONS,
    UtilityWeapon,
    WeaponPhase,
    WeaponSnapshot,
    finite_number,
)
from .weapons import ChargeAbility


INITIAL_FOG = 0.0
POSSESSION_FOG_GAIN = 0.1
POSSESSION_FOG_DURATION = 3
FOG_RATE = {BrainState.RELAX: -0.30, BrainState.FOCUS: 0.18, BrainState.STROOP: 0.0}


HIGH_FOG_LOADOUT_THRESHOLD = 0.60
LOW_FOG_LOADOUT_THRESHOLD = 0.45
CHARGING_PHASES = (WeaponPhase.CHARGING, WeaponPhase.READY)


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
        self._high_fog_loadout = self._fog >= HIGH_FOG_LOADOUT_THRESHOLD
        self._slow_remaining = 0.0
        self._attack_slow_remaining = 0.0
        self._pending_attack_slows: list[tuple[float, float]] = []
        self._utility = {kind: ChargeAbility(definition, self.config) for kind, definition in UTILITY_WEAPONS.items()}
        self._boost_until = self._shield_until = 0.0
        self._boost_speed = self._shield_radius = 0.0
        self._ghosts: dict[int, Ghost] = {}
        self._next_ghost_id = 1
        self._next_spawn = self.config.spawn_interval
        self._rng = Random(self.seed)
        self._ghost_speed_rng = Random(f"ghost-speed:{self.seed}")
        self._stats = GameStats()
        self._hands = {
            Hand.LEFT: ChargeAbility(self.config.left_weapon, self.config),
            Hand.RIGHT: ChargeAbility(self.config.right_weapon, self.config),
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
        for weapon in self._utility.values():
            weapon.accept_neutral(0.0)
        return True

    def pause(self) -> bool:
        if self._phase is not GamePhase.RUNNING:
            return False
        self._phase = GamePhase.PAUSED
        for weapon in self._utility.values():
            weapon.interrupt(discard_attack=True)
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
        for (hand, weapon), strength in zip(self._hands.items(), strengths):
            selected = (hand is Hand.RIGHT) == self._high_fog_loadout
            if gapped or (not selected and weapon.phase not in CHARGING_PHASES):
                weapon.interrupt(discard_attack=False)
            weapon.apply_sample(timestamp, strength)
        return True

    def add_ghost(self, ghost: Ghost):
        """Add a ghost to the course, reserving its ID from automatic spawns."""
        if ghost.id in self._ghosts:
            raise ValueError(f"Ghost ID {ghost.id} is already on the course")
        self._ghosts[ghost.id] = ghost
        self._next_ghost_id = max(self._next_ghost_id, ghost.id + 1)

    def set_utility_pressed(self, kind: UtilityWeapon, pressed: bool) -> None:
        if self._phase is not GamePhase.RUNNING:
            return
        weapon = self._utility[kind]
        selected = (kind is UtilityWeapon.SHIELD) == self._high_fog_loadout
        if pressed and not selected:
            return
        weapon.apply_sample(self._elapsed, float(pressed))
        charge = weapon.resolve_attack()
        if charge is None:
            return
        definition = UTILITY_WEAPONS[kind]
        strength = definition.max_strength * charge
        end = self._elapsed + definition.max_duration * charge
        if kind is UtilityWeapon.BOOST:
            self._boost_speed, self._boost_until = strength, end
        else:
            self._shield_radius, self._shield_until = strength, end

    def _target_speed(self) -> float:
        target = self.config.speed_for(self._brain)
        if self._elapsed < self._boost_until:
            target += self._boost_speed
        target *= min(
            (UTILITY_WEAPONS[kind].charge_speed_multiplier
             for kind, ability in self._utility.items()
             if ability.phase in (WeaponPhase.CHARGING, WeaponPhase.READY)),
            default=1.0,
        )
        if self._attack_slow_remaining > 0:
            target *= 0.55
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
            fog=self._fog,
            high_fog_loadout=self._high_fog_loadout,
            boost_charge=self._utility[UtilityWeapon.BOOST].charge_progress,
            shield_charge=self._utility[UtilityWeapon.SHIELD].charge_progress,
            boost_remaining=max(0.0, self._boost_until - self._elapsed),
            shield_remaining=max(0.0, self._shield_until - self._elapsed),
            last_possession_s=self._last_possession_s,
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
        self._resolve_attacks(events)

        initial_s = self._cart_s
        travel_time = self._advance_rail(dt)
        for weapon in self._hands.values():
            weapon.advance_cooldown(travel_time)
        step_start = self._elapsed
        self._elapsed += travel_time
        for kind, weapon in self._utility.items():
            if weapon.phase in (WeaponPhase.CHARGING, WeaponPhase.READY):
                weapon.apply_sample(self._elapsed, 1.0)
            effect_end = self._boost_until if kind is UtilityWeapon.BOOST else self._shield_until
            weapon.advance_cooldown(max(0.0, self._elapsed - max(step_start, effect_end)))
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
        if self._fog >= HIGH_FOG_LOADOUT_THRESHOLD:
            self._high_fog_loadout = True
        elif self._fog <= LOW_FOG_LOADOUT_THRESHOLD:
            self._high_fog_loadout = False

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
        for weapon in self._hands.values():
            weapon.interrupt(discard_attack=True)
        return True

    def _resolve_attacks(self, events: list[GameEvent]) -> None:
        origin = self.track.position_at(self._cart_s)
        tangent = self.track.tangent_at(self._cart_s)
        hit_ids: set[int] = set()
        shot_count = 0
        for hand, weapon in self._hands.items():
            mean = weapon.resolve_attack()
            if mean is None:
                continue
            definition = weapon.definition
            area, target = self._aim_attack(hand, origin, tangent, mean)
            hit_ids.update(ghost.id for ghost in self._ghosts.values()
                           if self._can_target_ghost(definition.tag, ghost)
                           and area.intersects_circle(ghost.pos, ghost.hit_radius))
            events.append(GameEvent(EventKind.ATTACK, area, target.id if target else None, target.pos if target else origin))
            if definition.recoil > 0:
                slow_start = self._elapsed + ATTACK_SLOW_DELAY
                self._pending_attack_slows.append((slow_start, slow_start + definition.recoil))
            shot_count += 1
        for ghost_id in sorted(hit_ids):
            ghost = self._ghosts.pop(ghost_id)
            events.append(GameEvent(EventKind.BANISH, ghost_id=ghost_id, pos=ghost.pos))
        if shot_count:
            self._stats = replace(self._stats, shots=self._stats.shots + shot_count,
                                  banished=self._stats.banished + len(hit_ids))

    def _can_target_ghost(self, weapon_tag: str, ghost: Ghost) -> bool:
        return self.config.cross_color_attacks or ghost.tag == weapon_tag

    def _aim_attack(self, hand: Hand, origin: Position, tangent: Position, mean: float) -> tuple[AttackArea, Ghost | None]:
        weapon = self._hands[hand]
        definition = weapon.definition
        candidates = []
        for ghost in self._ghosts.values():
            if not self._can_target_ghost(definition.tag, ghost):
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
                for ability in self._utility.values():
                    if ability.phase in CHARGING_PHASES:
                        ability.interrupt(discard_attack=True)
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
            return Ghost(self._next_ghost_id, definition.tag, pos, config.ghost_radius, speed=speed)
        return None
