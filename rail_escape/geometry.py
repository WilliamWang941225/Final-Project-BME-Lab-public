from __future__ import annotations

from bisect import bisect_right
from dataclasses import dataclass, field
from enum import Enum
from math import cos, hypot, isfinite, radians, sin, sqrt
from typing import TYPE_CHECKING, Protocol, runtime_checkable

from shapely.geometry import LineString, Point

if TYPE_CHECKING:
    from .model import Hand

Position = tuple[float, float]
EPSILON = 1e-12


def unit_vector(x: float, y: float) -> Position:
    length = hypot(x, y)
    return x / length, y / length


@dataclass(frozen=True, slots=True)
class Track:
    points: tuple[Position, ...]
    _line: LineString = field(init=False, repr=False, compare=False)
    _vertices: tuple[float, ...] = field(init=False, repr=False)

    def __post_init__(self):
        try:
            points = tuple(tuple(point) for point in self.points)
            if len(points) < 2 or any(len(point) != 2 or not all(map(isfinite, point)) for point in points):
                raise ValueError("A track needs at least two finite two-dimensional points")
        except TypeError as error:
            raise ValueError("Track points must be pairs of finite coordinates") from error
        vertices = [0.0]
        for (x1, y1), (x2, y2) in zip(points, points[1:]):
            endpoint = vertices[-1] + hypot(x2 - x1, y2 - y1)
            if not isfinite(endpoint) or endpoint <= vertices[-1]:
                raise ValueError("Track segments must have finite, positive length")
            vertices.append(endpoint)
        line = LineString(points)
        if not line.is_simple or line.is_closed:
            raise ValueError("A track must be open and cannot intersect itself")
        object.__setattr__(self, "points", points)
        object.__setattr__(self, "_vertices", tuple(vertices))
        object.__setattr__(self, "_line", line)

    @property
    def length(self) -> float:
        return self._vertices[-1]

    def position_at(self, s: float) -> Position:
        point = self._line.interpolate(max(0.0, min(s, self.length)))
        return point.x, point.y

    def tangent_at(self, s: float) -> Position:
        index = min(len(self.points) - 2, bisect_right(self._vertices, max(0.0, s)) - 1)
        x1, y1 = self.points[index]
        x2, y2 = self.points[index + 1]
        return unit_vector(x2 - x1, y2 - y1)

    def distance(self, point: Position) -> float:
        return self._line.distance(Point(point))

    def project(self, point: Position) -> float:
        return self._line.project(Point(point))

    def path_between(self, s_from: float, s_to: float) -> tuple[tuple[float, Position], ...]:
        """Return endpoints and intervening bends, with fractions along the path."""
        start, end = self.position_at(s_from), self.position_at(s_to)
        if s_from == s_to:
            return ((0.0, start), (1.0, end))
        low, high = sorted((s_from, s_to))
        bends = [vertex for vertex in self._vertices[1:-1] if low < vertex < high]
        if s_from > s_to:
            bends.reverse()
        middle = tuple(((s - s_from) / (s_to - s_from), self.position_at(s)) for s in bends)
        return ((0.0, start), *middle, (1.0, end))


class AttackShape(str, Enum):
    CIRCLE = "circle"
    CONE = "cone"


@dataclass(frozen=True, slots=True)
class AttackArea:
    origin: Position
    direction: Position
    shape: AttackShape
    reach: float
    angle_deg: float | None
    hand: Hand
    tag: str
    mean: float

    def intersects_circle(self, center: Position, radius: float) -> bool:
        x = center[0] - self.origin[0]
        y = center[1] - self.origin[1]
        distance = hypot(x, y)
        if self.shape is AttackShape.CIRCLE:
            return distance <= self.reach + radius + EPSILON

        # Reflect the center across the cone axis. Outside the angular span,
        # the closest point is on the nearer radial edge, including its ends.
        dx, dy = self.direction
        along, lateral = x * dx + y * dy, abs(x * dy - y * dx)
        half_angle = radians(self.angle_deg / 2)
        edge_x, edge_y = cos(half_angle), sin(half_angle)
        if along >= distance * edge_x:
            return distance <= self.reach + radius + EPSILON
        on_edge = max(0.0, min(self.reach, along * edge_x + lateral * edge_y))
        return hypot(along - on_edge * edge_x, lateral - on_edge * edge_y) <= radius + EPSILON


@runtime_checkable
class AttackStrategy(Protocol):
    """Build world-space attack areas and describe their maximum reach."""

    @property
    def max_reach(self) -> float:
        """Upper bound on the reach across poses and normalized strength means."""
        ...

    def build_area(self, origin: Position, direction: Position, hand: Hand, tag: str, mean: float) -> AttackArea:
        ...


@dataclass(frozen=True, slots=True)
class AttackPattern:
    """Built-in circle and cone strategy with a power-based reach curve."""

    shape: AttackShape
    min_reach: float
    max_reach: float
    angle_deg: float | None = None
    force_exponent: float = 1.0

    def __post_init__(self):
        if not isinstance(self.shape, AttackShape):
            raise ValueError("Attack pattern needs a supported shape")
        if not all(map(isfinite, (self.min_reach, self.max_reach, self.force_exponent))):
            raise ValueError("Attack reach and force exponent must be finite")
        if not 0 < self.min_reach <= self.max_reach or self.force_exponent <= 0:
            raise ValueError("Attack reach and force exponent must be positive")
        if self.shape is AttackShape.CONE and not (self.angle_deg is not None and 0 < self.angle_deg <= 180):
            raise ValueError("Cone requires a full angle in (0, 180] degrees")
        if self.shape is AttackShape.CIRCLE and self.angle_deg is not None:
            raise ValueError("Circular attack has no angle")

    def reach_at(self, mean: float) -> float:
        return self.min_reach + (self.max_reach - self.min_reach) * mean ** self.force_exponent

    def build_area(self, origin: Position, direction: Position, hand: Hand, tag: str, mean: float) -> AttackArea:
        return AttackArea(tuple(origin), unit_vector(*direction), self.shape, self.reach_at(mean), self.angle_deg,
                          hand, tag, mean)


def sweep_contact(start: Position, end: Position, radius: float) -> bool:
    """Check if a relative displacement passes within radius of the origin."""
    x, y = start
    dx, dy = end[0] - x, end[1] - y
    length_sq = dx * dx + dy * dy
    fraction = max(0.0, min(1.0, -(x * dx + y * dy) / length_sq)) if length_sq else 0.0
    return hypot(x + fraction * dx, y + fraction * dy) <= radius + EPSILON
