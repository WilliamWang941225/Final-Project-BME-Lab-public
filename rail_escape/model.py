from dataclasses import dataclass, field
from enum import Enum
from math import hypot, inf, sqrt
from random import Random
from numbers import Real
from sys import float_info

from .geometry import AttackArea, Position, Track


class BrainState(str, Enum):
    RELAX = "relax"
    FOCUS = "focus"
    STROOP = "stroop"


class GamePhase(str, Enum):
    WAITING = "waiting"
    RUNNING = "running"
    PAUSED = "paused"
    WON = "won"
    LOST = "lost"


class UtilityWeapon(str, Enum):
    """The left hand's abilities; the brain state picks one when a charge starts."""

    BOOST = "boost"
    SHIELD = "shield"


class Hand(str, Enum):
    LEFT = "left"
    RIGHT = "right"


class WeaponPhase(str, Enum):
    IDLE = "idle"
    CHARGING = "charging"
    COOLDOWN = "cooldown"


class AttackStage(str, Enum):
    """What releasing the right hand does after holding for T seconds."""

    CHARGING = "charging"   # T < T1: releasing does nothing
    CONE = "cone"           # T1 <= T < T2
    CIRCLE = "circle"       # T >= T2 (T3 only ends the strength window)


class EventKind(str, Enum):
    ATTACK = "attack"
    BANISH = "banish"
    SPAWN = "spawn"
    BEND_STOP = "bend_stop"
    CHASER_APPROACH = "chaser_approach"
    CHASER_HIT = "chaser_hit"
    POSSESSION = "possession"
    DESPAWN = "despawn"
    SHIELD = "shield"       # the left hand released a shield (pos: the cart)
    BOOST = "boost"         # the left hand released a boost (pos: the cart)
    WON = "won"
    LOST = "lost"


GHOST_TAG = "ghost"
SLOW_GHOST_TAG = "slow_ghost"
GHOST_SPEED_MULTIPLIER_RANGE = (0.75, 1.1)
POSSESSION_FOG_GAIN = 0.1
POSSESSION_FOG_DURATION = 3.0


def finite_number(value: object) -> bool:
    return isinstance(value, Real) and not isinstance(value, bool) and -float_info.max <= value <= float_info.max


def ability_for(brain: "BrainState") -> UtilityWeapon:
    """Relax shields; Focus and Stroop boost."""
    return UtilityWeapon.SHIELD if brain is BrainState.RELAX else UtilityWeapon.BOOST


@dataclass(frozen=True, slots=True)
class InputFrame:
    timestamp_s: float
    brain: BrainState
    left_strength: float
    right_strength: float


@dataclass(frozen=True, slots=True)
class StrengthLevel:
    """A mean-strength range ``[min_strength, next level's min_strength)`` and its attack radius."""

    min_strength: float
    radius: float


# EMG mean strength -> level -> radius. Add a level by adding an entry.
DEFAULT_LEVELS = (
    StrengthLevel(0.05, 2.0),
    StrengthLevel(0.30, 3.0),
    StrengthLevel(0.50, 4.2),
    StrengthLevel(0.70, 5.5),
)


@dataclass(frozen=True, slots=True)
class StagedWeaponDefinition:
    """The right hand's weapon. Hold time picks the shape; mean strength picks the radius.

    ``cone_time`` (T1), ``circle_time`` (T2) and ``full_time`` (T3) are seconds of
    holding. Past T3 the attack stays a circle and the strength is the best mean
    over any T3-long window of the hold.
    """

    cone_time: float = 0.4
    circle_time: float = 1.0
    full_time: float = 1.6
    cooldown: float = 0.7
    recoil: float = 0.35  # Attack slowdown duration in seconds.
    cone_angle_deg: float = 90.0
    levels: tuple[StrengthLevel, ...] = DEFAULT_LEVELS

    def __post_init__(self):
        times = (self.cone_time, self.circle_time, self.full_time)
        if not all(finite_number(value) for value in (*times, self.cooldown, self.recoil, self.cone_angle_deg)):
            raise ValueError("Weapon timings, recoil and cone angle must be finite")
        if not 0 < self.cone_time < self.circle_time < self.full_time:
            raise ValueError("Weapon stage times need 0 < T1 < T2 < T3")
        if self.cooldown < 0 or self.recoil < 0:
            raise ValueError("Weapon cooldown and recoil must be nonnegative")
        if not 0 < self.cone_angle_deg <= 180:
            raise ValueError("Cone angle must be in (0, 180] degrees")
        levels = tuple(self.levels)
        if not levels or not all(isinstance(level, StrengthLevel) for level in levels):
            raise ValueError("A weapon needs at least one strength level")
        bounds = [level.min_strength for level in levels]
        if not all(finite_number(bound) and 0 <= bound < 1 for bound in bounds):
            raise ValueError("Strength level bounds must lie in [0, 1)")
        if any(low >= high for low, high in zip(bounds, bounds[1:])):
            raise ValueError("Strength level bounds must strictly increase")
        if not all(finite_number(level.radius) and level.radius > 0 for level in levels):
            raise ValueError("Strength level radii must be finite and positive")
        object.__setattr__(self, "levels", levels)

    @property
    def max_reach(self) -> float:
        return max(level.radius for level in self.levels)

    def stage_at(self, held: float) -> AttackStage:
        if held >= self.circle_time:
            return AttackStage.CIRCLE
        if held >= self.cone_time:
            return AttackStage.CONE
        return AttackStage.CHARGING

    def next_stage_at(self, held: float) -> float | None:
        """Hold time at which the next stage starts, or None once the circle is reached."""
        if held < self.cone_time:
            return self.cone_time
        if held < self.circle_time:
            return self.circle_time
        return None

    def level_for(self, mean: float) -> int:
        """1-based level of a mean strength; below the first bound counts as level 1."""
        level = 1
        for number, bound in enumerate(self.levels, start=1):
            if mean >= bound.min_strength:
                level = number
        return level

    def radius_for(self, mean: float) -> float:
        return self.levels[self.level_for(mean) - 1].radius


@dataclass(frozen=True, slots=True)
class UtilityWeaponDefinition:
    charge_time: float
    cooldown: float
    min_charge: float
    max_strength: float
    max_duration: float
    charge_speed_multiplier: float = 0.8


UTILITY_WEAPONS = {
    UtilityWeapon.BOOST: UtilityWeaponDefinition(1.0, 0.4, 0.15, 2.2, 1.4),
    UtilityWeapon.SHIELD: UtilityWeaponDefinition(
        charge_time=1.5,
        cooldown=1.5,
        min_charge=0.15,
        max_strength=1.2,
        max_duration=2.5,
        charge_speed_multiplier=0.7,
    ),
}


def _rounded_route(points: tuple[Position, ...], trim: float = 3.5, *,
                   corner_trims: dict[Position, float] | None = None) -> Track:
    corner_trims = corner_trims or {}
    route = [points[0]]
    for previous, corner, following in zip(points, points[1:], points[2:]):
        in_x, in_y = previous[0] - corner[0], previous[1] - corner[1]
        out_x, out_y = following[0] - corner[0], following[1] - corner[1]
        incoming = hypot(in_x, in_y)
        outgoing = hypot(out_x, out_y)
        corner_trim = min(corner_trims.get(corner, trim), 0.24 * min(incoming, outgoing))
        before = corner_trim / incoming
        after = corner_trim / outgoing
        for i in range(9):
            t = i / 8
            a, b = before * (1 - t) ** 2, after * t ** 2
            route.append((corner[0] + a * in_x + b * out_x, corner[1] + a * in_y + b * out_y))
    route.append(points[-1])
    return Track(tuple(route))


def _zigzag_burst(start: Position, end: Position, *, turns: int, offset: float, seed: int, slow_legs: tuple[int, ...], scale: float = 0.78, random = 0.14) -> tuple[Position, ...]:
    dx, dy = end[0] - start[0], end[1] - start[1]
    length = hypot(dx, dy)
    nx, ny = -dy / length, dx / length
    points = [start]
    rng = Random(seed)
    for index in range(1, turns + 1):
        fraction = (index + rng.uniform(-random, random)) / (turns + 1)
        amplitude = offset * rng.uniform(0.84, 1.16)
        lateral = amplitude if index % 2 else -amplitude
        points.append((start[0] + fraction * dx + lateral * nx,
                       start[1] + fraction * dy + lateral * ny))
    points.append(end)

    # Preserve the angle of slow legs and distribute the removed displacement
    # among the other legs so the burst keeps its original endpoints.
    legs = [(bx - ax, by - ay) for (ax, ay), (bx, by) in zip(points, points[1:])]
    reduction = 0.30
    other_count = len(legs) - len(slow_legs)
    extra_x = reduction * sum(legs[i][0] for i in slow_legs) / other_count
    extra_y = reduction * sum(legs[i][1] for i in slow_legs) / other_count
    shortened = [start]
    for i, (dx, dy) in enumerate(legs[:-1]):
        if i in slow_legs:
            dx, dy = dx * (1 - reduction), dy * (1 - reduction)
        else:
            dx, dy = dx + extra_x, dy + extra_y
        x, y = shortened[-1]
        shortened.append((x + dx, y + dy))
    shortened.append(end)
    # Compress around the midpoint to tighten the burst without moving it along the course.
    center_x, center_y = (start[0] + end[0]) / 2, (start[1] + end[1]) / 2
    return tuple((center_x + scale * (x - center_x), center_y + scale * (y - center_y))
                 for x, y in shortened)


WARMUP_BEND = (22.5, 0.30)
WARMUP_ZIGZAG = _zigzag_burst((34, 0), (45, 0), turns=2, offset=1.0, seed=8, slow_legs=(), scale = 1.0)
FIRST_ZIGZAG = _zigzag_burst((60.46666667, -0.36666667), (88.46666667, 10.13333333), turns=5, offset=2.0, seed=12, slow_legs=(1, 3, 5), scale = 0.6, random = 0.5)
SECOND_ENTRY_ZIGZAG = _zigzag_burst((104.36666667, 17.13333333), (105.66666667, 35.13333333), turns=4, offset=1.35, seed=14, slow_legs=(2,))
SECOND_ZIGZAG = _zigzag_burst((107.67910000, 61.85000000), (108.94910000, 78.85000000), turns=3, offset=1.8, seed=3, slow_legs=(2,))
# The recovery stretch has an intermediate heading, then turns into combat.
DEMO_SECOND_SECTION_ENTRY = (103.46666667, 5.13333333)
DEMO_RECOVERY_SECTION_ENTRY = (109.31910000, 83.85000000)
DEMO_THIRD_SECTION_ENTRY = (137.31910000, 106.51666667)
DEMO_FOURTH_SECTION_ENTRY = (249.31910000, 73.31666667)
DEMO_TRACK = _rounded_route(((0, 0), WARMUP_BEND, *WARMUP_ZIGZAG, *FIRST_ZIGZAG,
                             DEMO_SECOND_SECTION_ENTRY, *SECOND_ENTRY_ZIGZAG, *SECOND_ZIGZAG,
                             DEMO_RECOVERY_SECTION_ENTRY, DEMO_THIRD_SECTION_ENTRY,
                             DEMO_FOURTH_SECTION_ENTRY, (255.56910000, 187.60238095)),
                            trim=8.0, corner_trims=dict.fromkeys(
                                FIRST_ZIGZAG[1:-1] + SECOND_ENTRY_ZIGZAG[1:-1] + SECOND_ZIGZAG[1:-1], 0.35))
OPENING_DECOY_POS = (104.46666667, 5.13333333)
OPENING_DECOY_S = DEMO_TRACK.project(OPENING_DECOY_POS)

DEMO_THIRD_SECTION_S = DEMO_TRACK.project(DEMO_THIRD_SECTION_ENTRY)
DEMO_FOURTH_SECTION_S = DEMO_TRACK.project(DEMO_FOURTH_SECTION_ENTRY)
DEMO_STATION_S = DEMO_THIRD_SECTION_S + 0.60 * (DEMO_FOURTH_SECTION_S - DEMO_THIRD_SECTION_S)

# Track distances for scripted ghosts on the demo route.
WARMUP_GHOST_POINTS = (28.0, 52.0)
SLOW_GHOST_SPACING = 7
SLOW_GHOST_MIN_SPAWN_INTERVAL = 0.35
SLOW_GHOST_SECTION_MARGIN = 8
SLOW_GHOST_LEAD_RANGE = (5.2, 10.2)
SLOW_GHOST_LATERAL_RANGE = (4.5, 6.2)
SLOW_GHOST_CLOSE_SPAWN_CHANCE = 0.7
SLOW_GHOST_CLOSE_CONTACT_MARGIN = (0.42, 2.5)
SLOW_GHOST_MIN_SPEED_MULTIPLIER = 0.65
SLOW_GHOST_STATION_CLEARANCE = 10.0
SLOW_GHOST_LATERAL_OFFSETS = (3.6, -3.6, 4.5, -4.5)
SLOW_GHOST_PROJECTED_AHEAD = (2.0, 8.0)
SLOW_GHOST_MIN_TRACK_DISTANCE = 3.2
SLOW_GHOST_CONTACT_CLEARANCE = 2.0
INTERCEPT_GHOST_EVERY = 10

PREPARATION_FOG_MIN = 0.00
PREPARATION_FOG_MAX = 0.70
FOG_RATE = {BrainState.RELAX: -0.30, BrainState.FOCUS: 0.25, BrainState.STROOP: 0.0}
FOURTH_SECTION_FOG_CLEAR_RATE = 0.05
STATION_DWELL = 5.0
STATION_CHASER_SPEED_MULTIPLIER = 0.2
STATION_BRAKE = 0.85
STATION_DEPART_ACCEL = 0.85
STATION_DEPART_RAMP = 4.0
PREPARATION_FOG_RATE = {BrainState.RELAX: -0.65, BrainState.FOCUS: 0.45, BrainState.STROOP: 0.0}
HIGH_FOG_THRESHOLD = 0.80
LOW_FOG_THRESHOLD = 0.50

# Each spawn window defines start distance, span, and a multiplier of spawn_interval.
# The first window opens after the scripted warmup ghosts.
DEMO_SECOND_SECTION_S = DEMO_TRACK.project(DEMO_SECOND_SECTION_ENTRY)
DEMO_RECOVERY_SECTION_S = DEMO_TRACK.project(DEMO_RECOVERY_SECTION_ENTRY)
DEMO_SECTION_BOUNDARIES = (0.0, DEMO_SECOND_SECTION_S, DEMO_RECOVERY_SECTION_S,
                           DEMO_THIRD_SECTION_S, DEMO_FOURTH_SECTION_S, DEMO_TRACK.length)
DEMO_FIRST_PRESSURE_S = 73.5
DEMO_PRESSURE_WINDOWS = (
    (DEMO_FIRST_PRESSURE_S, DEMO_SECOND_SECTION_S - DEMO_FIRST_PRESSURE_S - 10, 5.0),
    (DEMO_SECOND_SECTION_S + 5, DEMO_RECOVERY_SECTION_S - DEMO_SECOND_SECTION_S - 9, 2.0),
    (DEMO_RECOVERY_SECTION_S + 3, DEMO_THIRD_SECTION_S - DEMO_RECOVERY_SECTION_S - 6, 2.2),
    (DEMO_THIRD_SECTION_S, DEMO_FOURTH_SECTION_S - DEMO_THIRD_SECTION_S - 6, 1.55),
    (DEMO_FOURTH_SECTION_S, DEMO_TRACK.length - DEMO_FOURTH_SECTION_S - 12, 1.45),
)


@dataclass(slots=True)
class StationStop:
    pending: bool
    depart_at: float | None = None

    def dwell_remaining(self, elapsed: float) -> float:
        return max(0.0, self.depart_at - elapsed) if self.depart_at is not None else 0.0

    def speed_limit(self, cart_s: float, elapsed: float) -> float:
        if self.dwell_remaining(elapsed) > 0:
            return 0.0
        if self.pending:
            return sqrt(2 * STATION_BRAKE * max(0.0, DEMO_STATION_S - cart_s))
        return inf

    def acceleration(self, default: float, cart_s: float, elapsed: float,
                     speed: float, target: float) -> float:
        if self.pending and target < speed and target == self.speed_limit(cart_s, elapsed):
            default = min(default, STATION_BRAKE)
        if self.depart_at is not None and elapsed < self.depart_at + STATION_DEPART_RAMP:
            default = min(default, STATION_DEPART_ACCEL)
        return default

    def time_to_arrive(self, cart_s: float, speed: float) -> float:
        if self.pending and speed > 0:
            return (DEMO_STATION_S - cart_s) / speed
        return inf

    def arrive(self, elapsed: float) -> None:
        self.pending = False
        self.depart_at = elapsed + STATION_DWELL


def running_fog_delta(brain: BrainState, gap: float, elapsed: float, dt: float,
                      last_possession: float | None, clearing: bool) -> float:
    pressure = max(0.0, min(1.0, (12.0 - gap) / 9.0))
    rate = FOG_RATE[brain] + 0.12 * pressure
    possession_gain = 0.0
    if last_possession is not None:
        effect_end = last_possession + POSSESSION_FOG_DURATION
        active_time = max(0.0, min(elapsed, effect_end) - max(elapsed - dt, last_possession))
        possession_gain = active_time * POSSESSION_FOG_GAIN / POSSESSION_FOG_DURATION
    delta = rate * dt + possession_gain
    return min(delta, -FOURTH_SECTION_FOG_CLEAR_RATE * dt) if clearing else delta


def resolve_fog(fog: float, delta: float, phase: GamePhase,
                ability: UtilityWeapon) -> tuple[float, UtilityWeapon]:
    low, high = (PREPARATION_FOG_MIN, PREPARATION_FOG_MAX) if phase is GamePhase.WAITING else (0.0, 1.0)
    fog = max(low, min(high, fog + delta))
    if fog >= HIGH_FOG_THRESHOLD:
        ability = UtilityWeapon.SHIELD
    elif fog <= LOW_FOG_THRESHOLD:
        ability = UtilityWeapon.BOOST
    return fog, ability


@dataclass(frozen=True, slots=True)
class GameConfig:
    track: Track = DEMO_TRACK
    cart_initial_s: float = 10.0
    monster_initial_s: float = 0.0
    v_relax: float = 3.5    #2.8
    v_focus: float = 3.2    #2.2
    v_stroop: float = 2.38   #1.4
    cart_accel: float = 3.0
    monster_speed: float = 3
    catch_distance: float = 0.9
    chaser_hit_radius: float = field(default=0.5, kw_only=True)
    chaser_knockback: float = field(default=1.5, kw_only=True)
    chaser_stagger_time: float = field(default=0.65, kw_only=True)
    cart_radius: float = 0.7
    ghost_speed: float = 1.87
    slow_ghost_speed: float = field(default=0.308, kw_only=True)
    ghost_radius: float = 0.3
    spawn_interval: float | None = 1.8  #3.6
    max_ghosts: int = 15
    max_slow_ghosts: int = field(default=15, kw_only=True)
    spawn_attempts: int = 40
    spawn_track_distance: float = 1.6
    spawn_lateral_max: float = 3.4
    spawn_ahead_min: float = 6.0
    spawn_ahead_max: float = 11.0
    reaction_time: float = 0.35
    despawn_distance: float = 18.0
    slow_multiplier: float = 0.6
    slow_duration: float = 2.5
    force_on: float = 0.2
    force_off: float = 0.1
    press_confirm: float = 0.06
    max_sample_gap: float = 0.25
    weapon: StagedWeaponDefinition = StagedWeaponDefinition()
    # Both hands held at the weapon's top strength level this long start or resume the game.
    grip_start_time: float = field(default=1.0, kw_only=True)
    # Possession drains a left-hand charge to 0 over this long; a hand still held then charges anew.
    possession_drain_time: float = field(default=0.2, kw_only=True)

    def __post_init__(self):
        positions = (self.monster_initial_s, self.cart_initial_s)
        nonnegative = (
            *positions, self.v_relax, self.v_focus, self.v_stroop, self.cart_accel, self.monster_speed,
            self.catch_distance, self.ghost_speed, self.slow_ghost_speed, self.reaction_time, self.press_confirm,
            self.spawn_track_distance, self.chaser_hit_radius, self.chaser_knockback, self.chaser_stagger_time,
            self.possession_drain_time,
        )
        positive = (
            self.cart_radius, self.ghost_radius, self.spawn_lateral_max, self.spawn_ahead_min,
            self.spawn_ahead_max, self.despawn_distance, self.slow_duration, self.slow_multiplier,
            self.force_off, self.force_on, self.max_sample_gap, self.grip_start_time,
        )
        if not all(finite_number(value) and value >= 0 for value in nonnegative):
            raise ValueError("Game speeds, distances, and timings must be finite and nonnegative")
        if not all(finite_number(value) and value > 0 for value in positive):
            raise ValueError("Game radii, spawn settings, and input thresholds must be finite and positive")
        if not isinstance(self.track, Track) or not self.monster_initial_s <= self.cart_initial_s <= self.track.length:
            raise ValueError("Initial monster and cart positions must lie in order along the track")
        if self.spawn_interval is not None and not (finite_number(self.spawn_interval) and self.spawn_interval > 0):
            raise ValueError("Spawn interval needs positive seconds or None")
        if type(self.max_ghosts) is not int or self.max_ghosts < 0:
            raise ValueError("Maximum ghosts must be a nonnegative integer")
        if type(self.max_slow_ghosts) is not int or self.max_slow_ghosts < 0:
            raise ValueError("Maximum slow ghosts must be a nonnegative integer")
        if type(self.spawn_attempts) is not int or self.spawn_attempts < 1:
            raise ValueError("Spawn attempts must be a positive integer")
        if self.spawn_ahead_min > self.spawn_ahead_max or self.spawn_track_distance > self.spawn_lateral_max:
            raise ValueError("Ghost spawn bounds are reversed")
        if not 0 < self.force_off < self.force_on <= 1 or self.slow_multiplier > 1:
            raise ValueError("Input thresholds and slow multiplier must be ordered normalized values")
        if not isinstance(self.weapon, StagedWeaponDefinition):
            raise ValueError("The right hand needs a staged weapon definition")
        if self.press_confirm > self.weapon.cone_time:
            raise ValueError("Press confirmation must fit within the weapon's cone time")
        if self.possession_drain_time >= min(definition.cooldown for definition in UTILITY_WEAPONS.values()):
            raise ValueError("The possession drain must be shorter than every left-hand cooldown")

    @property
    def grip_start_strength(self) -> float:
        """Both hands at or above this (the weapon's top strength level) count as a start grip."""
        return self.weapon.levels[-1].min_strength

    @property
    def ghost_spawn_min_separation(self) -> float:
        fastest_cart = max(self.v_relax, self.v_focus, self.v_stroop)
        fastest_ghost = self.ghost_speed * GHOST_SPEED_MULTIPLIER_RANGE[1]
        reaction_window = self.reaction_time + self.weapon.cone_time
        return self.cart_radius + self.ghost_radius + (fastest_cart + fastest_ghost) * reaction_window

    def speed_for(self, brain: BrainState) -> float:
        if brain is BrainState.RELAX:
            return self.v_relax
        if brain is BrainState.STROOP:
            return self.v_stroop
        return self.v_focus


@dataclass(frozen=True, slots=True)
class Ghost:
    id: int
    tag: str
    pos: Position
    hit_radius: float = 0.3
    speed: float | None = None

    def __post_init__(self):
        if self.speed is not None and (not finite_number(self.speed) or self.speed < 0):
            raise ValueError("Ghost speed must be finite and nonnegative")
        pos = tuple(self.pos)
        if len(pos) != 2 or not all(map(finite_number, pos)):
            raise ValueError("Ghost position must be a pair of finite coordinates")
        if not finite_number(self.hit_radius) or self.hit_radius <= 0:
            raise ValueError("Ghost hit radius must be finite and positive")
        if type(self.id) is not int or not isinstance(self.tag, str) or not self.tag.strip():
            raise ValueError("Ghost needs an integer ID and a tag")
        object.__setattr__(self, "pos", pos)


@dataclass(frozen=True, slots=True)
class WeaponSnapshot:
    """The right hand's weapon. ``held`` and the strength fields are zero/None unless charging."""

    phase: WeaponPhase
    stage: AttackStage
    held: float
    next_stage_in: float | None
    mean: float | None
    level: int | None
    radius: float | None
    cooldown_remaining: float
    armed: bool
    definition: StagedWeaponDefinition
    preview: AttackArea | None = None


@dataclass(frozen=True, slots=True)
class AbilitySnapshot:
    """The left hand. ``kind`` is locked while charging or while its effect runs."""

    phase: WeaponPhase
    kind: UtilityWeapon
    locked: bool
    charge: float
    min_charge: float
    cooldown_remaining: float
    cooldown_total: float
    active_remaining: float
    active_total: float
    armed: bool
    draining: float = 0.0       # a possessed charge falling to 0 (shown in place of the cooldown)


@dataclass(frozen=True, slots=True)
class GameStats:
    shots: int = 0
    banished: int = 0
    possessions: int = 0


@dataclass(frozen=True, slots=True)
class GameSnapshot:
    phase: GamePhase
    brain: BrainState
    cart_pos: Position
    monster_pos: Position
    cart_s: float
    monster_s: float
    speed: float
    target_speed: float
    chase_gap: float
    progress: float
    ghosts: tuple[Ghost, ...]
    left: AbilitySnapshot
    right: WeaponSnapshot
    slow_remaining: float
    elapsed: float
    stats: GameStats
    fog: float = 0.0
    boost_remaining: float = 0.0
    shield_remaining: float = 0.0
    last_possession_s: float | None = None
    bend_marker: Position | None = None
    bend_decoy: Position | None = None
    bend_stopped: bool = False
    chaser_staggered: bool = False
    shield_reach: float = 0.0       # world radius around the cart centre that the active shield covers
    boost_strength: float = 0.0     # extra speed (u/s) of the active boost
    start_grip: float = 0.0         # 0-1 progress of the two-hand grip that starts / resumes the game


@dataclass(frozen=True, slots=True)
class GameEvent:
    kind: EventKind
    area: AttackArea | None = None
    ghost_id: int | None = None
    pos: Position | None = None
