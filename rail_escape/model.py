from dataclasses import dataclass
from enum import Enum
from numbers import Real
from sys import float_info

from .geometry import AttackArea, AttackPattern, AttackShape, AttackStrategy, Position, Track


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
    BOOST = "boost"
    SHIELD = "shield"


class Hand(str, Enum):
    LEFT = "left"
    RIGHT = "right"


class WeaponPhase(str, Enum):
    IDLE = "idle"
    CHARGING = "charging"
    READY = "ready"
    COOLDOWN = "cooldown"


class EventKind(str, Enum):
    ATTACK = "attack"
    BANISH = "banish"
    SPAWN = "spawn"
    POSSESSION = "possession"
    DESPAWN = "despawn"
    WON = "won"
    LOST = "lost"


def finite_number(value: object) -> bool:
    return isinstance(value, Real) and not isinstance(value, bool) and -float_info.max <= value <= float_info.max


@dataclass(frozen=True, slots=True)
class InputFrame:
    timestamp_s: float
    brain: BrainState
    left_strength: float
    right_strength: float


@dataclass(frozen=True, slots=True)
class WeaponDefinition:
    name: str
    tag: str
    charge_time: float
    cooldown: float
    recoil: float  # Attack slowdown duration in seconds.
    pattern: AttackStrategy

    def __post_init__(self):
        if not all(isinstance(text, str) and text.strip() for text in (self.name, self.tag)):
            raise ValueError("A weapon needs a name and a ghost tag")
        values = (self.charge_time, self.cooldown, self.recoil)
        if not all(finite_number(value) and value >= 0 for value in values) or self.charge_time == 0:
            raise ValueError("Weapon timings and recoil must be finite, with a positive charge time")
        if not isinstance(self.pattern, AttackStrategy) or not callable(self.pattern.build_area):
            raise ValueError("A weapon needs an attack pattern")
        reach = self.pattern.max_reach
        if not finite_number(reach) or reach <= 0:
            raise ValueError("An attack pattern needs a finite, positive maximum reach")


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


DEMO_TRACK = Track(((0, 0), (22, 0), (34, 8), (56, 8), (68, 20), (88, 20), (110, 35)))
BELL = WeaponDefinition("Bell", "bell", 0.8/3, 0.6, 0.9/3, AttackPattern(AttackShape.CIRCLE, 1.0, 4.2))
LANTERN = WeaponDefinition("Lantern", "lantern", 1.2/3, 0.8, 1.2/3,
                           AttackPattern(AttackShape.CONE, 1.5, 6.0, 90, 0.5))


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
    cart_radius: float = 0.35
    ghost_speed: float = 1.7
    ghost_radius: float = 0.3
    spawn_interval: float | None = 1.8  #3.6
    max_ghosts: int = 10 #4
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
    left_weapon: WeaponDefinition = BELL
    right_weapon: WeaponDefinition = LANTERN
    cross_color_attacks: bool = True

    def __post_init__(self):
        positions = (self.monster_initial_s, self.cart_initial_s)
        nonnegative = (
            *positions, self.v_relax, self.v_focus, self.v_stroop, self.cart_accel, self.monster_speed,
            self.catch_distance, self.ghost_speed, self.reaction_time, self.press_confirm,
            self.spawn_track_distance,
        )
        positive = (
            self.cart_radius, self.ghost_radius, self.spawn_lateral_max, self.spawn_ahead_min,
            self.spawn_ahead_max, self.despawn_distance, self.slow_duration, self.slow_multiplier,
            self.force_off, self.force_on, self.max_sample_gap,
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
        if type(self.spawn_attempts) is not int or self.spawn_attempts < 1:
            raise ValueError("Spawn attempts must be a positive integer")
        if self.spawn_ahead_min > self.spawn_ahead_max or self.spawn_track_distance > self.spawn_lateral_max:
            raise ValueError("Ghost spawn bounds are reversed")
        if not 0 < self.force_off < self.force_on <= 1 or self.slow_multiplier > 1:
            raise ValueError("Input thresholds and slow multiplier must be ordered normalized values")
        if not all(isinstance(weapon, WeaponDefinition) for weapon in (self.left_weapon, self.right_weapon)):
            raise ValueError("Both hands need weapon definitions")
        if self.press_confirm > min(self.left_weapon.charge_time, self.right_weapon.charge_time):
            raise ValueError("Press confirmation must fit within weapon charge time")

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
    phase: WeaponPhase
    name: str
    tag: str
    charge: float
    mean: float | None
    cooldown_remaining: float
    reach: float | None
    max_reach: float
    armed: bool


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
    left_weapon: WeaponSnapshot
    right_weapon: WeaponSnapshot
    slow_remaining: float
    elapsed: float
    stats: GameStats
    fog: float = 0.0
    high_fog_loadout: bool = False
    boost_charge: float = 0.0
    shield_charge: float = 0.0
    boost_remaining: float = 0.0
    shield_remaining: float = 0.0
    last_possession_s: float | None = None


@dataclass(frozen=True, slots=True)
class GameEvent:
    kind: EventKind
    area: AttackArea | None = None
    ghost_id: int | None = None
    pos: Position | None = None
