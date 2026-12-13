"""Procedural forest, chase HUD and feedback. Input arrives as ``InputStatus``."""

from collections.abc import Callable
from dataclasses import dataclass
from math import hypot, atan2, ceil, cos, floor, pi, radians, sin, tau, asin, degrees, sqrt
from random import Random

import pygame

from .calibration import CalibrationScreen
from .geometry import AttackArea, AttackShape, Position, Track
from .inputs import InputStatus
from .model import (
    DEMO_FOURTH_SECTION_S, DEMO_RECOVERY_SECTION_S, DEMO_SECOND_SECTION_S,
    DEMO_STATION_S, DEMO_THIRD_SECTION_ENTRY, DEMO_TRACK,
    AbilitySnapshot, AttackStage, BrainState, EventKind, GameEvent, GamePhase, GameSnapshot, UtilityWeapon,
    WeaponPhase, WeaponSnapshot,
    UTILITY_WEAPONS, AbilitySnapshot, AttackStage, BrainState, EventKind, GameEvent, GamePhase, GameSnapshot,
    UtilityWeapon, WeaponPhase, WeaponSnapshot,
)


WINDOW_SIZE = (1280, 720)
WORLD = pygame.Rect(0, 0, 1280, 533)
CAMERA_HEADING_DEG = -20.0
CAMERA_PITCH_DEG = 15  # degrees(asin(15 / 35))
CAMERA_SIN = sin(radians(CAMERA_HEADING_DEG))
CAMERA_COS = cos(radians(CAMERA_HEADING_DEG))
PITCH_SCALE = sin(radians(CAMERA_PITCH_DEG))
FOREST_CELL_SIZE = 12
PIXELS_PER_UNIT = 40
MAX_FOG_PIXELS_PER_UNIT = 100
FLOOR_TILE_SIZE = 3
FOG_CLEAR_DISTANCE = 3.0
FOG_OPAQUE_DISTANCE = 10.0
FOG_DENSE_OPAQUE_DISTANCE = 7.0
FOG_BASE_OPACITY = 0.25
FOG_MAX_OPACITY = 0.816
FOG_NEAR_FACTOR = 0.165
FOG_COLOR = (245, 248, 250)
TEXT = (232, 247, 238)
MUTED = (155, 185, 176)
TEAL = (116, 222, 174)
BLUE = (117, 218, 253)
AMBER = (255, 194, 115)
PURPLE = (217, 150, 254)
PANEL = (15, 34, 36)
BORDER = (49, 80, 74)
INK = (8, 20, 25)
BLOCKED_BUTTON = (44, 70, 64)     # overlay button that cannot act yet (also the grip bar's track)
FLOOR = ((42, 68, 62), (40, 64, 60), (39, 63, 58), (44, 70, 63), (41, 66, 61))
# Ground offset and fog color, ordered by the route's five sections.
ZONE_PALETTES = (
    ((-5, -10, 7), (201, 216, 235)),     # cool blue woodland
    ((8, -2, -5), (220, 232, 222)),     # muted fern green
    ((12, 2, -1), (224, 236, 226)),     # slightly brighter recovery stretch
    ((14, -10, -13), (202, 207, 186)),    # damp stone and old moss
    ((14, 3, -10), (232, 225, 206)),     # muted amber near the exit
)
ZONE_BLEND_DISTANCE = 10.0
HEADER = pygame.Rect(22, 14, 520, 40)        # slim top bar: the game's name and the route progress only
HUD_TEXT = 26                                 # the hand cards' names; the brain-state bar uses the same size
MARKER_INSET = 34                             # the off-screen Chaser marker's distance from the screen edge
MARKER_AREA = pygame.Rect(0, HEADER.bottom, WORLD.width, WORLD.bottom - HEADER.bottom)   # the world below the top bar

GHOST = (206, 226, 236)
BAR_BG = (32, 61, 61)
DIM_BAR = (110, 132, 128)

# EEG never reports Stroop, so the HUD lists only these; key 3 (forced Stroop) shows a small tag instead.
MODE_LABELS = {
    BrainState.RELAX: ("1", "Relax"),
    BrainState.FOCUS: ("2", "Focus"),
}

# Bottom strip: the left column stacks a thin brain-state bar over the boost card;
# the weapon card fills the right column, the same width.
BRAIN_ROW = pygame.Rect(22, 543, 612, 50)
LEFT_CARD = pygame.Rect(22, 601, 612, 82)
RIGHT_CARD = pygame.Rect(646, 543, 612, 140)
ABILITY_STYLE = {
    UtilityWeapon.SHIELD: (("護盾", "Shield"), BLUE),
    UtilityWeapon.BOOST: (("加速", "Boost"), AMBER),
}
STAGES = (AttackStage.CHARGING, AttackStage.CONE, AttackStage.CIRCLE)
STAGE_COLORS = {AttackStage.CHARGING: (168, 186, 180), AttackStage.CONE: AMBER, AttackStage.CIRCLE: TEAL}
SHAPE_COLORS = {AttackShape.CONE: AMBER, AttackShape.CIRCLE: TEAL}
# Strength level bands run from cool to hot; more levels interpolate along these stops.
LEVEL_RAMP = ((96, 168, 196), (116, 218, 174), (236, 214, 110), (255, 140, 96))
DOT_RED = (235, 64, 64)       # the focus calibration dot (vanishes and comes back, never changes shade)

# ---- left-hand ability effects --------------------------------------------------
# Shield (Relax): a calm blue bubble of hex cells that breathes, warns by flickering and shatters.
# Boost (Focus / Stroop): a hot amber burst forward, wind streaks, afterimages and embers behind the cart.
SHIELD_GLOW = (196, 240, 255)
BOOST_HOT = (255, 236, 170)
EFFECT_LIFE = {
    EventKind.ATTACK: 0.66, EventKind.BANISH: 0.66, EventKind.POSSESSION: 0.66,
    EventKind.SHIELD: 0.55, EventKind.BOOST: 0.5,
}
SHIELD_CELLS = 12
SHIELD_WARN = 0.6          # seconds before the shield ends that it starts to flicker
SHIELD_PRESS_GAP = 1.05    # chase gap at which the chaser is pressing on the shield
SHATTER_LIFE = 0.45
FIZZLE_LIFE = 0.35
BOOST_FADE = 0.3
BOOST_MAX = UTILITY_WEAPONS[UtilityWeapon.BOOST].max_strength
STREAK_LANES = (-1.25, -0.85, -0.45, 0.5, 0.9, 1.3, -1.05, 1.1)
# The cart's outline relative to its ground anchor (see GameView._cart), for afterimages.
CART_SILHOUETTE = ((-43, -24), (16, -44), (48, -30), (37, -8), (-13, 12), (-35, 1))


def mix(a, b, t: float):
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b))


def level_color(index: int, count: int):
    """Colour of strength level ``index`` (0-based) among ``count`` levels."""
    if count <= 1:
        return LEVEL_RAMP[-1]
    position = index / (count - 1) * (len(LEVEL_RAMP) - 1)
    low = min(int(position), len(LEVEL_RAMP) - 2)
    return mix(LEVEL_RAMP[low], LEVEL_RAMP[low + 1], position - low)


def edge_marker(origin: Position, target: Position, area: pygame.Rect, inset: float):
    """Where to point at an off-screen ``target``: ``(x, y, angle)`` or None when it is inside ``area``.

    The point is where the ray from ``origin`` toward ``target`` meets ``area`` shrunk by ``inset``
    (clamped inside it), and ``angle`` (radians, screen axes) points from there toward the target.
    """
    if area.collidepoint(target):
        return None
    box = area.inflate(-2 * inset, -2 * inset)
    ox, oy = origin
    dx, dy = target[0] - ox, target[1] - oy
    scales = []
    if dx:
        scales.append(((box.right if dx > 0 else box.left) - ox) / dx)
    if dy:
        scales.append(((box.bottom if dy > 0 else box.top) - oy) / dy)
    t = max(0.0, min(scales)) if scales else 0.0
    x = min(max(ox + dx * t, box.left), box.right)
    y = min(max(oy + dy * t, box.top), box.bottom)
    return x, y, atan2(target[1] - y, target[0] - x)


@dataclass(frozen=True, slots=True)
class Prop:
    pos: Position
    size: float
    kind: int


@dataclass(frozen=True, slots=True)
class Effect:
    event: GameEvent
    start: float


class GameView:
    """``key_hints`` (keyboard-assist mode) shows the gameplay keys F / J / 1-3 / Q-E / U-O.

    Without it (the default) only the setting keys Space / R / C / H / Esc and the
    calibration keys appear on screen; the gameplay keys still work.
    """

    def __init__(self, screen: pygame.Surface, track: Track, seed: int, *, key_hints: bool = False):
        self.screen = screen
        self.track = track
        self.seed = seed
        self.key_hints = key_hints
        self.camera = (0.0, 0.0)
        self.pixels_per_unit = PIXELS_PER_UNIT
        self._soft_layer = pygame.Surface(WORLD.size, pygame.SRCALPHA)
        self._chinese_font = pygame.font.match_font("microsoftjhenghei,msjhenghei,notosanscjktc")
        self._font_file = self._chinese_font or pygame.font.match_font("segoeui,dejavusans,arial")
        self._fonts = {}
        self._effects: list[Effect] = []
        self._endings: list[tuple[str, float, float]] = []   # ("shatter" / "fizzle", start, shield reach)
        self._shield_before = (0.0, 0.0)                     # (remaining, reach) at the previous draw
        self._boost_before = 0.0
        self._last_elapsed = 0.0
        self._forest = self._plant_forest(Random(seed))
        self._forest_cells: dict[tuple[int, int], list[int]] = {}
        for index, prop in enumerate(self._forest):
            x, y = prop.pos
            right = -x * CAMERA_SIN + y * CAMERA_COS
            forward = x * CAMERA_COS + y * CAMERA_SIN
            cell = (floor(right / FOREST_CELL_SIZE), floor(forward / FOREST_CELL_SIZE))
            self._forest_cells.setdefault(cell, []).append(index)
        self._zones = ()
        self._landmarks: list[tuple[Position, str]] = []
        self._cliff: list[tuple[Position, float]] = []
        if track == DEMO_TRACK:
            self._zones = (DEMO_SECOND_SECTION_S, DEMO_RECOVERY_SECTION_S,
                           track.project(DEMO_THIRD_SECTION_ENTRY), DEMO_FOURTH_SECTION_S)
            second, rest, third, fourth = self._zones
            rock_rng = Random(seed + 617)
            for distance in range(3, int(fourth - third) - 2, 4):
                s = third + distance
                x, y = track.position_at(s)
                dx, dy = track.tangent_at(s)
                offset = rock_rng.uniform(3.2, 4.5)
                height = rock_rng.uniform(52, 94)
                self._cliff.append(((x + offset * dy, y - offset * dx), height))
            for s, lateral, kind in (
                (39, 2.0, "dim_lantern"), (second + 11, -2.1, "snag"),
                (second + 32, 2.4, "snag"), (rest + 12, 2.1, "dim_lantern"),
                (third + 7, 2.1, "grave"),
                (third + 10, 2.7, "leaning_grave"), (third + 15, 2.2, "grave"),
                (third + 46, 2.4, "leaning_grave"), (third + 63, 2.1, "grave"),
                (DEMO_STATION_S, -2.8, "station"),
                (fourth + 12, 2.3, "stones"),
                (track.length - 9, -2.1, "lantern"),
            ):
                x, y = track.position_at(s)
                dx, dy = track.tangent_at(s)
                self._landmarks.append(((x - lateral * dy, y + lateral * dx), kind))
        self._cart_surface = pygame.Surface((100, 90), pygame.SRCALPHA)
        self._track_offsets = self._track_normals()
        self._fog_layer = pygame.Surface(WORLD.size, pygame.SRCALPHA)
        self._sleepers = [
            (track.position_at(i * 0.72), track.tangent_at(i * 0.72))
            for i in range(ceil(track.length / 0.72))
        ]

    def label(self, zh: str, en: str) -> str:
        return zh if self._chinese_font else en

    def _font(self, size: int, bold=False) -> pygame.font.Font:
        key = size, bold
        if key not in self._fonts:
            font = pygame.font.Font(self._font_file, size)
            font.set_bold(bold)
            self._fonts[key] = font
        return self._fonts[key]

    def _fit(self, text: str, size: int, max_width: int, *, bold=False) -> str:
        """Shorten text with an ellipsis so it renders within max_width pixels."""
        font = self._font(size, bold)
        if font.size(text)[0] <= max_width:
            return text
        while text and font.size(text + "…")[0] > max_width:
            text = text[:-1]
        return text.rstrip(" ·") + "…"

    def _text(self, text: str, x: int, y: int, size: int, color=TEXT, *, bold=False, center=False):
        glyph = self._font(size, bold).render(text, True, color)
        if center:
            x -= glyph.get_width() // 2
        self.screen.blit(glyph, (x, y))

    def _project(self, pos: Position, z=0) -> tuple[int, int]:
        dx = pos[0] - self.camera[0]
        dy = pos[1] - self.camera[1]

        right = -dx * CAMERA_SIN + dy * CAMERA_COS
        forward = dx * CAMERA_COS + dy * CAMERA_SIN

        return (
            round(450 + self.pixels_per_unit * right),
            round(301 - self.pixels_per_unit * PITCH_SCALE * forward - z),
        )

    def _visible(self, x: int, y: int, margin: int) -> bool:
        return -margin < x < WORLD.width + margin and -margin < y < WORLD.height + margin

    def _plant_forest(self, rng: Random) -> list[Prop]:
        xs, ys = zip(*self.track.points)
        props = []
        demo = self.track == DEMO_TRACK
        if demo:
            rest_start = DEMO_RECOVERY_SECTION_S
            third_start = self.track.project(DEMO_THIRD_SECTION_ENTRY)
            corridor_min_x = self.track.position_at(rest_start)[0] - 12
            corridor_max_x = self.track.position_at(DEMO_FOURTH_SECTION_S)[0] + 12
            station_x, station_y = self.track.position_at(DEMO_STATION_S)
            station_dx, station_dy = self.track.tangent_at(DEMO_STATION_S)
        for x in range(floor(min(xs)) - 30, ceil(max(xs)) + 31, 3):
            for y in range(floor(min(ys)) - 30, ceil(max(ys)) + 31, 3):
                pos = x + rng.uniform(-1.1, 1.1), y + rng.uniform(-1.1, 1.1)
                distance = self.track.distance(pos)
                if distance < 1.45:
                    continue
                kind = rng.randrange(6) if distance > 2.5 else rng.randrange(2)
                size = rng.uniform(0.76, 1.39)
                if demo and distance < 12 and corridor_min_x <= pos[0] <= corridor_max_x:
                    rail_s = self.track.project(pos)
                    pattern = (x * 17) ^ (y * 31)
                    if rest_start <= rail_s < third_start and kind >= 2 and pattern % 4 != 0:
                        kind = 0
                    elif third_start <= rail_s < DEMO_FOURTH_SECTION_S and distance > 1.65:
                        if kind < 2 and pattern % 4 != 0:
                            kind = 2 + pattern % 4
                        if kind >= 2:
                            size *= 1.10
                if demo and kind >= 2 and abs(pos[0] - station_x) < 20 and abs(pos[1] - station_y) < 20:
                    dx, dy = pos[0] - station_x, pos[1] - station_y
                    along = dx * station_dx + dy * station_dy
                    across = -dx * station_dy + dy * station_dx
                    if -17 < along < 15 and -10 < across < 6:
                        kind = 0
                props.append(Prop(pos, size, kind))
        return props

    def _floor_tiles(self):
        size = FLOOR_TILE_SIZE
        cx, cy = (floor(coordinate / size) for coordinate in self.camera)
        for i in range(cx - 10, cx + 11):
            for j in range(cy - 10, cy + 11):
                x, y = size * i, size * j
                corners = ((x, y), (x + size, y), (x + size, y + size), (x, y + size))
                tile = [self._project(point) for point in corners]
                xs, ys = zip(*tile)
                if max(xs) < 0 or min(xs) >= WORLD.width or max(ys) < 0 or min(ys) >= WORLD.height:
                    continue
                yield i, j, (x + size / 2, y + size / 2), tile

    def _visible_forest(self, margin: int) -> list[tuple[Prop, int, int]]:
        x, y = self.camera
        right = -x * CAMERA_SIN + y * CAMERA_COS
        forward = x * CAMERA_COS + y * CAMERA_SIN
        scale = self.pixels_per_unit
        margin += 1  # Include points that round onto the visible pixel range.
        left = floor((right + (-margin - 450) / scale) / FOREST_CELL_SIZE)
        rightmost = floor((right + (WORLD.width + margin - 450) / scale) / FOREST_CELL_SIZE)
        back = floor((forward + (301 - WORLD.height - margin) / (scale * PITCH_SCALE)) / FOREST_CELL_SIZE)
        front = floor((forward + (301 + margin) / (scale * PITCH_SCALE)) / FOREST_CELL_SIZE)
        indices = [index for i in range(left, rightmost + 1) for j in range(back, front + 1)
                   for index in self._forest_cells.get((i, j), ())]
        visible = []
        for index in sorted(indices):
            prop = self._forest[index]
            px, py = self._project(prop.pos)
            if self._visible(px, py, margin - 1):
                visible.append((prop, px, py))
        return visible

    def _zone_colors(self, cart_s: float):
        if not self._zones:
            return FLOOR, FOG_COLOR
        second, rest, third, fourth = self._zones
        transitions = (
            (second, second + ZONE_BLEND_DISTANCE),
            (rest, rest + ZONE_BLEND_DISTANCE),
            ((rest + third) / 2, third),
            (fourth, fourth + ZONE_BLEND_DISTANCE),
        )
        index = 0
        for start, end in transitions:
            if cart_s < end:
                break
            index += 1
        tint, fog = ZONE_PALETTES[index]
        if index < len(transitions):
            blend = max(0.0, (cart_s - start) / (end - start))
            next_tint, next_fog = ZONE_PALETTES[index + 1]
            tint = tuple(round(a + (b - a) * blend) for a, b in zip(tint, next_tint))
            fog = tuple(round(a + (b - a) * blend) for a, b in zip(fog, next_fog))
        # Use the original neutral fog as the base, with a small tint for each area.
        fog = tuple(round(base + 0.25 * (local - base)) for base, local in zip(FOG_COLOR, fog))
        floor = tuple(tuple(channel + round(0.5 * shift) for channel, shift in zip(color, tint))
                      for color in FLOOR)
        return floor, fog

    def _terrain(self, tiles, forest: list[tuple[Prop, int, int]], floor):
        self.screen.fill(floor[1], WORLD)
        for i, j, _, tile in tiles:
            shade = (i * 13 ^ j * 19 ^ self.seed) % len(floor)
            pygame.draw.polygon(self.screen, floor[shade], tile)
        zoom = self.pixels_per_unit / PIXELS_PER_UNIT
        for prop, x, y in forest:
            if not self._visible(x, y, round(90 * zoom)):
                continue
            if prop.kind >= 2:
                size = prop.size * zoom
                pygame.draw.ellipse(self.screen, (19, 41, 38),
                                    (x - 23 * zoom, y - 9 * zoom, 64 * size, 20 * size))

    def _draw_cliff(self):
        zoom = self._actor_zoom()
        for i, ((a, a_height), (b, b_height)) in enumerate(zip(self._cliff, self._cliff[1:])):
            base_a, base_b = self._project(a), self._project(b)
            if not (self._visible(*base_a, 260) or self._visible(*base_b, 260)):
                continue
            top_a = (base_a[0] - 9, base_a[1] - round(a_height * zoom))
            top_b = (base_b[0] - 9, base_b[1] - round(b_height * zoom))
            face = (68, 75, 75) if i % 2 else (72, 79, 79)
            pygame.draw.polygon(self.screen, face, (base_a, base_b, top_b, top_a))
            pygame.draw.line(self.screen, (109, 119, 120), top_a, top_b, 2)
            pygame.draw.line(self.screen, (48, 56, 57), top_a, base_a, 2)

    def _track_normals(self) -> list[pygame.Vector2]:
        points = [pygame.Vector2(point) for point in self.track.points]
        edge_normals = [(end - start).normalize().rotate(90) for start, end in zip(points, points[1:])]
        normals = [edge_normals[0]]
        for first, second in zip(edge_normals, edge_normals[1:]):
            joined = first + second
            normals.append(joined / max(0.35, joined.dot(first)))
        return [*normals, edge_normals[-1]]

    def _draw_fog(self, snapshot: GameSnapshot, tiles, fog_color) -> None:
        self._fog_layer.fill((0, 0, 0, 0))
        max_opacity = FOG_BASE_OPACITY + (FOG_MAX_OPACITY - FOG_BASE_OPACITY) * snapshot.fog
        opaque_distance = FOG_OPAQUE_DISTANCE + (FOG_DENSE_OPAQUE_DISTANCE - FOG_OPAQUE_DISTANCE) * snapshot.fog
        transition_width = opaque_distance - FOG_CLEAR_DISTANCE
        cart_x, cart_y = snapshot.cart_pos
        half = FLOOR_TILE_SIZE / 2
        subdivisions = 3
        size = FLOOR_TILE_SIZE / subdivisions

        for _, _, (x, y), tile in tiles:
            dx, dy = abs(x - cart_x), abs(y - cart_y)
            nearest = hypot(max(0.0, dx - half), max(0.0, dy - half))
            farthest = hypot(dx + half, dy + half)
            if farthest <= FOG_CLEAR_DISTANCE or nearest >= opaque_distance:
                factor = FOG_NEAR_FACTOR if farthest <= FOG_CLEAR_DISTANCE else 1.0
                pygame.draw.polygon(self._fog_layer, (*fog_color, round(255 * max_opacity * factor)), tile)
                continue

            for i in range(subdivisions):
                for j in range(subdivisions):
                    x0, y0 = x - half + i * size, y - half + j * size
                    distance = hypot(x0 + size / 2 - cart_x, y0 + size / 2 - cart_y)
                    t = max(0.0, min(1.0, (distance - FOG_CLEAR_DISTANCE) / transition_width))
                    blend = t * t * (3.0 - 2.0 * t)
                    opacity = max_opacity * (FOG_NEAR_FACTOR + (1.0 - FOG_NEAR_FACTOR) * blend)
                    corners = ((x0, y0), (x0 + size, y0), (x0 + size, y0 + size), (x0, y0 + size))
                    points = [self._project(point) for point in corners]
                    pygame.draw.polygon(self._fog_layer, (*fog_color, round(255 * opacity)), points)

        self.screen.blit(self._fog_layer, WORLD.topleft)

    def _rail_edge(self, offset: float) -> list[tuple[int, int]]:
        return [
            self._project((point[0] + offset * normal.x, point[1] + offset * normal.y))
            for point, normal in zip(self.track.points, self._track_offsets)
        ]

    def _draw_track(self):
        for width, color in ((1.06, (20, 38, 38)), (0.90, (57, 67, 61))):
            pygame.draw.polygon(self.screen, color, self._rail_edge(-width) + self._rail_edge(width)[::-1])
        for (x, y), (dx, dy) in self._sleepers:
            if not self._visible(*self._project((x, y)), 55):
                continue
            corners = [
                self._project((x + along * dx - across * dy, y + along * dy + across * dx))
                for along, across in ((-0.14, -0.78), (0.14, -0.78), (0.14, 0.78), (-0.14, 0.78))
            ]
            pygame.draw.polygon(self.screen, (30, 32, 31), [(sx, sy + 3) for sx, sy in corners])
            pygame.draw.polygon(self.screen, (100, 83, 65), corners)
            pygame.draw.line(self.screen, (127, 105, 78), corners[0], corners[3], 2)
        for offset in (-0.43, 0.43):
            points = self._rail_edge(offset)
            pygame.draw.lines(self.screen, (31, 39, 42), False, [(x, y + 2) for x, y in points], 7)
            pygame.draw.lines(self.screen, (151, 173, 167), False, points, 4)
            pygame.draw.aalines(self.screen, (199, 211, 195), False, [(x, y - 1) for x, y in points])

    def _tree_or_rock(self, x: int, y: int, prop: Prop):
        if prop.kind == 1:
            shade = (94, 120, 107)
            pygame.draw.polygon(self.screen, (37, 63, 58), ((x - 12, y), (x - 4, y - 11), (x + 9, y - 9), (x + 15, y + 1), (x + 2, y + 5)))
            pygame.draw.polygon(self.screen, shade, ((x - 10, y - 1), (x - 4, y - 11), (x + 9, y - 9), (x + 3, y - 3)))
            return
        zoom = self.pixels_per_unit / PIXELS_PER_UNIT
        s = prop.size * zoom
        pygame.draw.polygon(self.screen, (79, 74, 53), ((x - 4 * zoom, y), (x + 5 * zoom, y + zoom),
                             (x + 4 * zoom, y - 43 * s), (x - 3 * zoom, y - 43 * s)))
        tree_tints = ((-3, -1, 1), (2, 0, -2), (-1, -2, -1), (1, 2, 0), (0, -1, 2))
        tree_x, tree_y = prop.pos
        tint_key = (round(tree_x * 13) * 17) ^ (round(tree_y * 13) * 31)
        r, g, b = tree_tints[tint_key % len(tree_tints)]
        for level in range(3):
            width, height = (30 - level * 5) * s, (27 + level * 19) * s
            peak = (x, y - height - 39 * s)
            left, middle, right = (x - width, y - height), (x + 1, y - height + 8 * s), (x + width, y - height)
            bright = (44 + (prop.kind - 2) * 7 + level * 6 + r, 94 + level * 9 + g, 73 + level * 5 + b)
            shade = (bright[0] - 16, bright[1] - 22, bright[2] - 12)
            pygame.draw.polygon(self.screen, bright, (peak, left, middle))
            pygame.draw.polygon(self.screen, shade, (peak, middle, right))
            pygame.draw.aaline(self.screen, (80 + r, 124 + g, 94 + b), peak, left)

    def _actor_zoom(self) -> float:
        return (self.pixels_per_unit / PIXELS_PER_UNIT) ** 0.5

    def _cart(self, x: int, y: int, slowed: bool, forward: Position, gaze: Position):
        anchor_x, anchor_y = x, y
        zoom = self._actor_zoom()
        surface = self._cart_surface
        surface.fill((0, 0, 0, 0))
        x, y = 45, 75
        pygame.draw.ellipse(surface, (14, 30, 32), (x - 42, y - 9, 89, 24))
        for wheel_x, wheel_y in ((x - 23, y + 5), (x + 23, y - 6)):
            pygame.draw.circle(surface, (18, 28, 32), (wheel_x, wheel_y), 10)
            pygame.draw.circle(surface, (131, 147, 139), (wheel_x, wheel_y), 6, 2)
            pygame.draw.circle(surface, TEXT, (wheel_x, wheel_y), 2)
        rim = ((x - 43, y - 24), (x + 16, y - 44), (x + 48, y - 30), (x - 12, y - 9))
        pygame.draw.polygon(surface, (99, 68, 53), (rim[0], rim[3], (x - 13, y + 12), (x - 35, y + 1)))
        pygame.draw.polygon(surface, (156, 106, 68), (rim[3], rim[2], (x + 37, y - 8), (x - 13, y + 12)))
        pygame.draw.polygon(surface, (34, 37, 36), rim)
        pygame.draw.lines(surface, (210, 161, 106), True, rim, 4)
        pygame.draw.polygon(surface, (37, 66, 67), ((x - 15, y - 18), (x - 12, y - 43), (x + 8, y - 49), (x + 18, y - 26)))
        pygame.draw.line(surface, TEAL, (x - 17, y - 39), (x + 14, y - 44), 6)
        pygame.draw.circle(surface, (211, 155, 113), (x + 2, y - 54), 11)
        pygame.draw.arc(surface, (231, 182, 105), (x - 11, y - 69, 26, 25), 0.0, pi, 8)
        gaze_x = gaze[0] if forward[0] >= 0 else -gaze[0]
        brim_x = x + round(15 * gaze_x)
        pygame.draw.line(surface, (231, 182, 105), (x + 2, y - 54), (brim_x, y - 54), 4)
        pygame.draw.circle(surface, (255, 219, 135), (brim_x, y - 58 + round(3 * gaze[1])), 4)
        if forward[0] < 0:
            surface = pygame.transform.flip(surface, True, False)
            x = surface.get_width() - 1 - x
        if zoom != 1:
            size = tuple(round(dimension * zoom) for dimension in surface.get_size())
            surface = pygame.transform.smoothscale(surface, size)
        self.screen.blit(surface, (anchor_x - round(x * zoom), anchor_y - round(y * zoom)))
        nose = (anchor_x + round(36 * zoom * forward[0]),
                anchor_y - round(22 * zoom) + round(14 * zoom * forward[1]))
        pygame.draw.circle(self.screen, PURPLE if slowed else AMBER, nose, round(5 * zoom))
        self._text(self.label("礦車", "CART"), anchor_x + 1, anchor_y - round(95 * zoom), 15, TEXT, bold=True, center=True)

    def _monster(self, x: int, y: int, facing: Position, *, decoy: bool = False, staggered: bool = False):
        if not decoy:
            pygame.draw.ellipse(self.screen, (11, 26, 30), (x - 45, y - 10, 91, 27))
        body = [(x - 44, y - 10), (x - 37, y - 40), (x - 25, y - 78), (x - 8, y - 65),
                (x + 14, y - 71), (x + 27, y - 85), (x + 34, y - 53), (x + 47, y - 14),
                (x + 26, y - 7), (x + 11, y - 19), (x - 6, y + 5), (x - 20, y - 11)]
        fill = (45, 40, 57) if decoy else (20, 25, 38)
        outline = (118, 99, 142) if decoy else (67, 57, 77)
        pygame.draw.polygon(self.screen, fill, body)
        pygame.draw.lines(self.screen, outline, True, body, 3)
        eye_x = x + round(12 * facing[0])
        eye_y = y - 50 + round(5 * facing[1])
        eyes = AMBER if staggered else PURPLE
        pygame.draw.line(self.screen, eyes, (eye_x - 16, eye_y - 3), (eye_x - 5, eye_y + 1), 4)
        pygame.draw.line(self.screen, eyes, (eye_x + 5, eye_y + 1), (eye_x + 16, eye_y - 3), 4)
        if decoy:
            return
        self._text(self.label("追逐者", "CHASER"), x, y - 109, 15, PURPLE, bold=True, center=True)

    def _ghost(self, x: int, y: int, elapsed: float, ghost_id: int):
        cloth = (170, 187, 189)
        zoom = self._actor_zoom()
        bob = round(4 * zoom * sin(4 * elapsed + ghost_id))
        pygame.draw.ellipse(self.screen, (15, 34, 41),
                            (x - 20 * zoom, y - 5 * zoom, 40 * zoom, 11 * zoom))
        y += bob
        outline = ((-16, -29), (16, -29), (15, -9), (6, -13), (0, -6), (-7, -13), (-16, -10))
        pygame.draw.polygon(self.screen, cloth, [(x + dx * zoom, y + dy * zoom) for dx, dy in outline])
        pygame.draw.ellipse(self.screen, cloth, (x - 16 * zoom, y - 47 * zoom, 32 * zoom, 32 * zoom))
        for dx in (-6, 6):
            pygame.draw.ellipse(self.screen, INK,
                                (x + round((dx - 4) * zoom), y - round(37 * zoom),
                                 round(8 * zoom), round(12 * zoom)))

    def _station(self, center: Position):
        dx, dy = self.track.tangent_at(DEMO_STATION_S)
        zoom = self._actor_zoom()

        def point(along: float, across: float, height: float = 0.0):
            return self._project((center[0] + dx * along - dy * across,
                                  center[1] + dy * along + dx * across), z=height * zoom)

        deck = [point(-11, -1.45), point(11, -1.45), point(11, 1.45), point(-11, 1.45)]
        pygame.draw.polygon(self.screen, (79, 74, 66), deck)
        pygame.draw.lines(self.screen, (146, 133, 105), True, deck, 2)
        pygame.draw.line(self.screen, (196, 172, 127), deck[3], deck[2], max(2, round(2 * zoom)))
        for along in (-9, -4.5, 0, 4.5, 9):
            for across in (-1.05, 1.05):
                pygame.draw.line(self.screen, (71, 63, 56), point(along, across),
                                 point(along, across, 63), max(2, round(3 * zoom)))

        near = point(-10, 1.35, 62), point(10, 1.35, 62)
        ridge = point(-10, 0, 83), point(10, 0, 83)
        far = point(-10, -1.35, 62), point(10, -1.35, 62)
        pygame.draw.polygon(self.screen, (77, 82, 78), (*near, ridge[1], ridge[0]))
        pygame.draw.polygon(self.screen, (51, 57, 56), (*far, ridge[1], ridge[0]))
        pygame.draw.line(self.screen, (184, 179, 153), *ridge, max(2, round(2 * zoom)))
        pygame.draw.line(self.screen, (212, 184, 124), *near, max(3, round(3 * zoom)))
        sign_x, sign_y = point(0, 1.38, 64)
        sign = pygame.Rect(0, 0, round(68 * zoom), round(23 * zoom))
        sign.midtop = (sign_x, sign_y)
        pygame.draw.rect(self.screen, (55, 49, 42), sign, border_radius=3)
        pygame.draw.rect(self.screen, (212, 184, 124), sign, width=1, border_radius=3)
        self._text(self.label("車站", "STATION"), sign.centerx, sign.top + round(3 * zoom),
                   round(13 * zoom), (241, 224, 175), bold=True, center=True)
        for along in (-7, 0, 7):
            px, py = point(along, 1.18, 48)
            pygame.draw.circle(self.screen, (161, 140, 101), (px, py), max(2, round(3 * zoom)))

    def _landmark(self, x: int, y: int, kind: str):
        zoom = self._actor_zoom()

        def point(dx, dy):
            return x + round(dx * zoom), y + round(dy * zoom)

        if kind in ("lantern", "dim_lantern"):
            pygame.draw.line(self.screen, (52, 43, 40), point(0, 0), point(-2, -50), 4)
            pygame.draw.line(self.screen, (68, 59, 50), point(-2, -50), point(9, -50), 3)
            dim = kind == "dim_lantern"
            halo = (70, 65, 54) if dim else (94, 69, 43)
            flame = (163, 147, 117) if dim else (231, 166, 84)
            pygame.draw.circle(self.screen, halo, point(9, -43), round((7 if dim else 10) * zoom))
            pygame.draw.circle(self.screen, flame, point(9, -43), round((3 if dim else 4) * zoom))
        elif kind == "snag":
            pygame.draw.polygon(self.screen, (48, 43, 49), [point(*p) for p in
                                ((-7, 0), (6, 0), (3, -68), (-3, -84), (-5, -42))])
            for a, b in (((-3, -49), (-22, -68)), ((0, -42), (18, -61)), ((1, -60), (10, -81))):
                pygame.draw.line(self.screen, (61, 55, 62), point(*a), point(*b), 3)
        elif kind in ("grave", "leaning_grave"):
            lean = 5 if kind == "leaning_grave" else 0
            pygame.draw.ellipse(self.screen, (62, 61, 49), (*point(-13, -4),
                                round(28 * zoom), round(9 * zoom)))
            stone = [point(-7, 0), point(-7 + lean, -23), point(-2 + lean, -30),
                     point(4 + lean, -30), point(9 + lean, -24), point(9, 0)]
            pygame.draw.polygon(self.screen, (105, 109, 91), stone)
            pygame.draw.lines(self.screen, (64, 69, 56), True, stone, 2)
            for height in (-20, -15):
                pygame.draw.line(self.screen, (74, 83, 79), point(-3 + lean, height), point(5 + lean, height))
        else:
            for dx, dy, size in ((0, 0, 13), (-6, -6, 9), (2, -11, 7)):
                pygame.draw.polygon(self.screen, (101, 99, 85), [point(*p) for p in
                                    ((dx-size, dy), (dx-4, dy-9), (dx+5, dy-8), (dx+size, dy))])

    def _finish(self, posts: tuple[tuple[int, int], tuple[int, int]]):
        (x1, y1), (x2, y2) = posts
        for x, y in posts:
            pygame.draw.line(self.screen, (49, 61, 56), (x, y + 4), (x, y - 90), 13)
            pygame.draw.line(self.screen, TEAL, (x + 2, y - 6), (x + 2, y - 85), 3)
            pygame.draw.circle(self.screen, AMBER, (x, y - 86), 6)
        pygame.draw.line(self.screen, PANEL, (x1, y1 - 94), (x2, y2 - 94), 22)
        pygame.draw.line(self.screen, TEAL, (x1, y1 - 104), (x2, y2 - 104), 3)
        self._text(self.label("森林出口", "EXIT"), (x1 + x2) // 2, (y1 + y2) // 2 - 105,
                   18, TEAL, bold=True, center=True)

    def _screen_direction(self, origin: Position, target: Position) -> Position:
        x, y = self._project(origin)
        tx, ty = self._project(target)
        length = hypot(tx - x, ty - y)
        return ((tx - x) / length, (ty - y) / length) if length else (0.0, 0.0)

    def _draw_actors(self, snapshot: GameSnapshot, forest: list[tuple[Prop, int, int]]):
        actors: list[tuple[int, Callable[[], None]]] = []
        for prop, x, y in forest:
            if prop.kind:
                actors.append((y, lambda x=x, y=y, prop=prop: self._tree_or_rock(x, y, prop)))

        x, y = self._project(snapshot.cart_pos)
        forward = self._screen_direction(self.track.position_at(snapshot.cart_s - 0.6),
                                         self.track.position_at(snapshot.cart_s + 0.6))
        gaze_target = self.track.position_at(snapshot.cart_s + 2.0)
        if snapshot.bend_stopped:
            gaze_target = snapshot.monster_pos
        elif snapshot.bend_marker is not None:
            gaze_target = snapshot.bend_marker
        elif snapshot.bend_decoy is not None:
            gaze_target = snapshot.bend_decoy
        for effect in reversed(self._effects):
            if effect.event.kind is EventKind.ATTACK and effect.event.pos != snapshot.cart_pos:
                gaze_target = effect.event.pos or gaze_target
                break
        gaze = self._screen_direction(snapshot.cart_pos, gaze_target)
        actors.append((y, lambda x=x, y=y: self._cart(x, y, snapshot.slow_remaining > 0, forward, gaze)))
        x, y = self._project(snapshot.monster_pos)
        if self._visible(x, y, 100):
            facing = self._screen_direction(snapshot.monster_pos, snapshot.cart_pos)
            actors.append((y, lambda x=x, y=y: self._monster(x, y, facing, staggered=snapshot.chaser_staggered)))
        if snapshot.bend_marker is not None:
            mx, my = self._project(snapshot.bend_marker)
            pulse = round(3 * (1 + sin(snapshot.elapsed * 7)))
            pygame.draw.ellipse(self.screen, (114, 75, 31), (mx - 13 - pulse, my - 5, 26 + 2 * pulse, 10))
            pygame.draw.ellipse(self.screen, AMBER, (mx - 8, my - 3, 16, 6))
        if snapshot.bend_decoy is not None:
            x, y = self._project(snapshot.bend_decoy)
            decoy_facing = self._screen_direction(snapshot.bend_decoy, snapshot.cart_pos)
            actors.append((y, lambda x=x, y=y: self._monster(x, y, decoy_facing, decoy=True)))
        for ghost in snapshot.ghosts:
            x, y = self._project(ghost.pos)
            if self._visible(x, y, round(51 * self._actor_zoom()) + 29):
                actors.append((y, lambda x=x, y=y, ghost=ghost:
                               self._ghost(x, y, snapshot.elapsed, ghost.id)))

        finish = self.track.points[-1]
        fx, fy = self._project(finish)
        if self._visible(fx, fy, 120):
            dx, dy = self.track.tangent_at(self.track.length)
            x, y = finish
            posts = self._project((x - 1.35 * dy, y + 1.35 * dx)), self._project((x + 1.35 * dy, y - 1.35 * dx))
            actors.append((fy, lambda: self._finish(posts)))
        for pos, kind in self._landmarks:
            x, y = self._project(pos)
            if kind == "station":
                if abs(snapshot.cart_s - DEMO_STATION_S) < 45:
                    actors.append((y, lambda pos=pos: self._station(pos)))
            elif self._visible(x, y, 110):
                actors.append((y, lambda x=x, y=y, kind=kind: self._landmark(x, y, kind)))
        for _, draw in sorted(actors, key=lambda actor: actor[0]):
            draw()

    def _attack_outline(self, area: AttackArea) -> list[tuple[int, int]]:
        start, sweep = 0.0, tau
        if area.shape is AttackShape.CONE:
            sweep = radians(area.angle_deg)
            start = atan2(area.direction[1], area.direction[0]) - sweep / 2
        x, y = area.origin
        points = [
            self._project((x + area.reach * cos(angle), y + area.reach * sin(angle)))
            for angle in (start + sweep * i / 48 for i in range(49))
        ]
        return [self._project(area.origin), *points] if area.shape is AttackShape.CONE else points

    def _world_effects(self, snapshot: GameSnapshot):
        self._soft_layer.fill((0, 0, 0, 0))
        preview = snapshot.right.preview
        if preview is not None and snapshot.phase is GamePhase.RUNNING:
            # Where a release would strike now: a faint outline that firms up at the circle.
            accent = SHAPE_COLORS[preview.shape]
            points = self._attack_outline(preview)
            pygame.draw.polygon(self._soft_layer, (*accent, 26), points)
            pygame.draw.lines(self._soft_layer, (*accent, 120), True, points, 2)
        self._shield_ground(snapshot, self._soft_layer)
        self._boost_ground(snapshot, self._soft_layer)
        for effect in self._effects:
            event = effect.event
            life = max(0.0, 1.0 - (snapshot.elapsed - effect.start) / EFFECT_LIFE[event.kind])
            if event.kind is EventKind.ATTACK:
                accent = SHAPE_COLORS[event.area.shape]
                points = self._attack_outline(event.area)
                pygame.draw.polygon(self._soft_layer, (*accent, round(63 * life)), points)
                pygame.draw.lines(self._soft_layer, (*accent, round(232 * life)), True, points, 3)
            if event.kind is EventKind.POSSESSION:
                x, y = self._project(event.pos)
                width = 34 + (1 - life) * 64
                pygame.draw.ellipse(self._soft_layer, (*PURPLE, round(235 * life)),
                                    (x - width, y - width / 2, 2 * width, width), 4)
        self.screen.blit(self._soft_layer, (0, 0))

    # ---- left-hand ability effects ---------------------------------------------------
    def _ring(self, center: Position, radius: float, *, start=0.0, sweep=tau, count=40, z=0):
        return [self._project((center[0] + radius * cos(a), center[1] + radius * sin(a)), z)
                for a in (start + sweep * i / count for i in range(count + 1))]

    @staticmethod
    def _hexagon(layer: pygame.Surface, center, size: float, color, width=0):
        x, y = center
        points = [(x + size * cos(a), y + size * 0.8 * sin(a)) for a in (pi / 6 + i * pi / 3 for i in range(6))]
        pygame.draw.polygon(layer, color, points, width)

    def _bubble(self, snapshot: GameSnapshot, reach: float) -> tuple[pygame.Rect, float, float]:
        """Screen rect of the shield bubble around the cart, and its horizontal / vertical radii."""
        sx, sy = self._project(snapshot.cart_pos)
        rx = reach * self.pixels_per_unit
        rz = rx * 0.78
        cy = sy - 30 * self._actor_zoom()
        return pygame.Rect(round(sx - rx), round(cy - rz), round(2 * rx), round(2 * rz)), rx, rz

    @staticmethod
    def _shield_alpha(snapshot: GameSnapshot) -> float:
        breathing = 0.78 + 0.22 * sin(snapshot.elapsed * 2.2)
        if snapshot.shield_remaining < SHIELD_WARN and int(snapshot.elapsed * 14) % 2:
            breathing *= 0.3                                    # about to end: flicker
        return breathing

    def _boost_intensity(self, snapshot: GameSnapshot) -> float:
        if snapshot.boost_remaining <= 0 or snapshot.boost_strength <= 0:
            return 0.0
        return min(1.0, 0.35 + 0.65 * snapshot.boost_strength / BOOST_MAX) * min(1.0, snapshot.boost_remaining / BOOST_FADE)

    def _shield_ground(self, snapshot: GameSnapshot, layer: pygame.Surface):
        """The protected ground: a breathing disc whose rim is a ring of slowly turning hex cells."""
        reach = snapshot.shield_reach
        if reach <= 0:
            return
        alpha = self._shield_alpha(snapshot)
        ring = self._ring(snapshot.cart_pos, reach)
        pygame.draw.polygon(layer, (*BLUE, round(48 * alpha)), ring)
        pygame.draw.lines(layer, (*SHIELD_GLOW, round(170 * alpha)), True, ring, 2)
        cx, cy = snapshot.cart_pos
        for i in range(SHIELD_CELLS):
            a = snapshot.elapsed * 0.5 + i * tau / SHIELD_CELLS
            cell = self._project((cx + reach * cos(a), cy + reach * sin(a)))
            self._hexagon(layer, cell, 6, (*BLUE, round(120 * alpha)))
            self._hexagon(layer, cell, 6, (*SHIELD_GLOW, round(220 * alpha)), 2)

    def _boost_ground(self, snapshot: GameSnapshot, layer: pygame.Surface):
        """Two fading afterimages of the cart along the track behind it."""
        k = self._boost_intensity(snapshot)
        if k <= 0:
            return
        zoom = self._actor_zoom()
        for back, alpha in ((0.65, 115), (1.3, 65)):
            x, y = self._project(self.track.position_at(max(0.0, snapshot.cart_s - back)))
            outline = [(x + dx * zoom, y + dy * zoom) for dx, dy in CART_SILHOUETTE]
            pygame.draw.polygon(layer, (*AMBER, round(alpha * k)), outline)
            pygame.draw.circle(layer, (*AMBER, round(alpha * k)), (x + 2 * zoom, y - 54 * zoom), 11 * zoom)

    def _ability_air(self, snapshot: GameSnapshot):
        """Shield bubble, boost streaks / embers, release bursts and endings, drawn above the actors and fog."""
        busy = snapshot.shield_reach > 0 or snapshot.boost_remaining > 0 or self._endings or any(
            effect.event.kind in (EventKind.SHIELD, EventKind.BOOST) for effect in self._effects)
        if not busy:
            return
        layer = self._soft_layer
        layer.fill((0, 0, 0, 0))
        self._shield_air(snapshot, layer)
        self._boost_air(snapshot, layer)
        for effect in self._effects:
            age = snapshot.elapsed - effect.start
            u = min(1.0, age / EFFECT_LIFE[effect.event.kind])
            if effect.event.kind is EventKind.SHIELD:
                self._shield_burst(snapshot, layer, u)
            elif effect.event.kind is EventKind.BOOST:
                self._boost_burst(snapshot, layer, u, age)
        for kind, start, reach in self._endings:
            age = snapshot.elapsed - start
            if kind == "shatter":
                self._shield_shatter(snapshot, layer, age / SHATTER_LIFE, reach)
            else:
                self._boost_fizzle(snapshot, layer, age / FIZZLE_LIFE)
        self.screen.blit(layer, (0, 0))

    def _shield_air(self, snapshot: GameSnapshot, layer: pygame.Surface):
        reach = snapshot.shield_reach
        if reach <= 0:
            return
        alpha = self._shield_alpha(snapshot)
        bubble, rx, rz = self._bubble(snapshot, reach)
        pygame.draw.ellipse(layer, (*BLUE, round(30 * alpha)), bubble)
        pygame.draw.ellipse(layer, (*SHIELD_GLOW, round(130 * alpha)), bubble, 2)
        shine = bubble.inflate(-rx * 0.45, -rz * 0.45)
        pygame.draw.arc(layer, (*SHIELD_GLOW, round(170 * alpha)), shine, radians(105), radians(160), 3)
        if snapshot.chase_gap <= SHIELD_PRESS_GAP:
            # The chaser is held off: ripples where it presses on the bubble.
            dx = snapshot.monster_pos[0] - snapshot.cart_pos[0]
            dy = snapshot.monster_pos[1] - snapshot.cart_pos[1]
            distance = hypot(dx, dy) or 1.0
            x, y = self._project((snapshot.cart_pos[0] + dx / distance * reach, snapshot.cart_pos[1] + dy / distance * reach))
            y -= round(30 * self._actor_zoom())
            for k in range(3):
                phase = (snapshot.elapsed * 2.5 + k / 3) % 1.0
                r = 6 + 22 * phase
                pygame.draw.ellipse(layer, (*SHIELD_GLOW, round(210 * (1 - phase))),
                                    (x - r, y - r * 1.3, 2 * r, 2.6 * r), 2)

    def _shield_burst(self, snapshot: GameSnapshot, layer: pygame.Surface, u: float):
        """Release: a ring sweeps out to the shield's edge and six hex plates fly out to lock into the rim."""
        reach = snapshot.shield_reach
        if reach <= 0:
            return
        ease = 1 - (1 - u) ** 3
        ring = self._ring(snapshot.cart_pos, reach * (0.3 + 0.7 * ease))
        pygame.draw.lines(layer, (*SHIELD_GLOW, round(255 * (1 - u))), True, ring, 4)
        bubble, rx, rz = self._bubble(snapshot, reach)
        pygame.draw.ellipse(layer, (*SHIELD_GLOW, round(80 * (1 - u))), bubble)
        cx, cy = bubble.center
        for i in range(6):
            a = snapshot.elapsed * 0.5 + i * tau / 6
            x, y = cx + cos(a) * rx * ease, cy + sin(a) * rz * ease
            self._hexagon(layer, (x, y), 10 - 4 * ease, (*SHIELD_GLOW, round(235 * (1 - 0.6 * u))))

    def _shield_shatter(self, snapshot: GameSnapshot, layer: pygame.Surface, u: float, reach: float):
        """End: the bubble breaks into shards that fly out, fall and fade."""
        if u >= 1:
            return
        bubble, rx, rz = self._bubble(snapshot, reach)
        cx, cy = bubble.center
        for i in range(12):
            a = i * tau / 12 + 0.3
            spread = 1 + 0.55 * u
            x = cx + cos(a) * rx * spread
            y = cy + sin(a) * rz * spread + 46 * u * u
            size = 8 * (1 - u) + 2
            spin = a + u * 5
            shard = [(x + size * cos(spin + b), y + size * 0.7 * sin(spin + b)) for b in (0, 2.3, 4.0)]
            pygame.draw.polygon(layer, (*SHIELD_GLOW, round(230 * (1 - u))), shard)

    def _boost_air(self, snapshot: GameSnapshot, layer: pygame.Surface):
        """While boosting: wind streaks rush backwards past the cart and embers trail from its rear."""
        k = self._boost_intensity(snapshot)
        if k <= 0:
            return
        tx, ty = self.track.tangent_at(snapshot.cart_s)
        nx, ny = -ty, tx
        cx, cy = snapshot.cart_pos
        for i, lane in enumerate(STREAK_LANES):
            phase = (snapshot.elapsed * 2.2 + i * 0.37) % 1.0
            along = 1.0 - phase * 3.6
            z = 12 + 13 * (i % 3)
            start = (cx + tx * along + nx * lane, cy + ty * along + ny * lane)
            end = (start[0] - tx * 1.4, start[1] - ty * 1.4)
            pygame.draw.line(layer, (*BOOST_HOT, round(225 * k * (1 - phase))),
                             self._project(start, z), self._project(end, z), 3 if i % 2 else 2)
        rear = (cx - tx * 0.55, cy - ty * 0.55)
        for j in range(9):
            a = (snapshot.elapsed * 2.2 + j / 9) % 1.0
            side = sin(j * 2.3) * 0.4 * a
            ember = (rear[0] - tx * a * 1.3 + nx * side, rear[1] - ty * a * 1.3 + ny * side)
            radius = max(1, round(5 * (1 - a)))
            pygame.draw.circle(layer, (*mix(BOOST_HOT, AMBER, a), round(230 * (1 - a) * k)),
                               self._project(ember, 12 + a * 22), radius)

    def _boost_burst(self, snapshot: GameSnapshot, layer: pygame.Surface, u: float, age: float):
        """Release: three chevrons shoot ahead, a shock wave opens behind and the cart flashes."""
        tx, ty = self.track.tangent_at(snapshot.cart_s)
        nx, ny = -ty, tx
        cx, cy = snapshot.cart_pos
        for i in range(3):
            d = 0.5 + i * 0.45 + u * 2.6
            alpha = round(255 * (1 - u) * (1 - 0.22 * i))
            tip = self._project((cx + tx * (d + 0.32), cy + ty * (d + 0.32)), 22)
            for side in (-1, 1):
                wing = self._project((cx + tx * d + nx * 0.42 * side, cy + ty * d + ny * 0.42 * side), 22)
                pygame.draw.line(layer, (*BOOST_HOT, alpha), wing, tip, 4)
        back = atan2(-ty, -tx)
        shock = self._ring(snapshot.cart_pos, 0.5 + u * 1.8, start=back - pi / 2, sweep=pi, count=20)
        pygame.draw.lines(layer, (*AMBER, round(210 * (1 - u))), False, shock, 3)
        if age < 0.15:
            x, y = self._project(snapshot.cart_pos)
            zoom = self._actor_zoom()
            pygame.draw.circle(layer, (*BOOST_HOT, round(170 * (1 - age / 0.15))), (x, y - 30 * zoom), 36 * zoom)

    def _boost_fizzle(self, snapshot: GameSnapshot, layer: pygame.Surface, u: float):
        """A boost cut short (possession): sparks sputter out of the cart and drop."""
        if u >= 1:
            return
        x, y = self._project(snapshot.cart_pos)
        y -= 20 * self._actor_zoom()
        for j in range(8):
            a = j * tau / 8 + 0.4
            px = x + cos(a) * (10 + 26 * u)
            py = y + sin(a) * (6 + 12 * u) + 38 * u * u
            pygame.draw.circle(layer, (*mix(AMBER, PURPLE, u), round(220 * (1 - u))), (px, py), max(1, round(3 * (1 - u))))

    def _track_ability_endings(self, snapshot: GameSnapshot, reset: bool):
        """Start a shatter when the shield ends and a fizzle when a boost is cut short."""
        shield_left, reach = self._shield_before
        if not reset and shield_left > 0 and snapshot.shield_remaining == 0 and reach > 0:
            self._endings.append(("shatter", snapshot.elapsed, reach))
        if not reset and self._boost_before > 0.1 and snapshot.boost_remaining == 0:
            self._endings.append(("fizzle", snapshot.elapsed, 0.0))
        self._shield_before = (snapshot.shield_remaining, snapshot.shield_reach)
        self._boost_before = snapshot.boost_remaining
        life = {"shatter": SHATTER_LIFE, "fizzle": FIZZLE_LIFE}
        self._endings = [ending for ending in self._endings if 0.0 <= snapshot.elapsed - ending[1] < life[ending[0]]]

    def _chaser_marker(self, snapshot: GameSnapshot):
        """Point at the Chaser from the screen edge while it is off screen or hidden behind the top bar."""
        if snapshot.phase not in (GamePhase.RUNNING, GamePhase.PAUSED):
            return
        x, y = self._project(snapshot.monster_pos)
        body = (x, y - 35)
        if WORLD.collidepoint(body) and not HEADER.collidepoint(body):
            return
        marker = edge_marker(self._project(snapshot.cart_pos), body, MARKER_AREA, MARKER_INSET)
        if marker is None:
            return
        mx, my, angle = marker
        cx, cy = round(mx), round(my)
        close = snapshot.chase_gap < 4
        pulse = 0.5 + 0.5 * sin(snapshot.elapsed * 8) if close else 0.0
        ux, uy = cos(angle), sin(angle)
        tip = (mx + ux * 29, my + uy * 29)
        base = (mx + ux * 18, my + uy * 18)
        pygame.draw.polygon(self.screen, PURPLE, [tip, (base[0] - uy * 8, base[1] + ux * 8),
                                                  (base[0] + uy * 8, base[1] - ux * 8)])
        pygame.draw.circle(self.screen, (20, 25, 38), (cx, cy), 17)
        pygame.draw.circle(self.screen, mix(PURPLE, TEXT, pulse), (cx, cy), 17 + round(3 * pulse), 2)
        pygame.draw.line(self.screen, PURPLE, (cx - 10, cy - 3), (cx - 3, cy + 1), 3)     # the Chaser's slanted eyes
        pygame.draw.line(self.screen, PURPLE, (cx + 3, cy + 1), (cx + 10, cy - 3), 3)
        gap = f"{snapshot.chase_gap:.1f} u"
        width, height = self._font(14, True).size(gap)
        plate = pygame.Rect(0, 0, width + 12, height + 2)
        reach = 17 + 6 + abs(ux) * plate.width / 2 + abs(uy) * plate.height / 2   # clear of the disc, on the inward side
        lx, ly = round(mx - ux * reach), round(my - uy * reach)
        plate.center = (lx, ly)
        pygame.draw.rect(self.screen, (20, 25, 38), plate, border_radius=6)
        self._text(gap, lx, plate.y + 1, 14, PURPLE if close else TEXT, bold=True, center=True)

    def _world_callouts(self, snapshot: GameSnapshot):
        for effect in self._effects:
            event = effect.event
            age = snapshot.elapsed - effect.start
            if event.kind is EventKind.POSSESSION:
                x, y = self._project(event.pos)
                self._text(self.label("附身減速", "POSSESSED"), x, y - 120 - round(age * 32), 18, PURPLE, bold=True, center=True)
            if event.kind is EventKind.ATTACK:
                accent = SHAPE_COLORS[event.area.shape]
                x, y = self._project(event.area.origin)
                self._text(self.label("\u6e1b\u901f", "SLOWDOWN"), x - 35, y + 30 + round(age * 15), 14, accent, bold=True)
            if event.kind is EventKind.BANISH:
                x, y = self._project(event.pos)
                spread = 9 + age * 46
                for dx, dy in ((-1, -0.7), (-0.5, -1), (0, -0.6), (0.65, -1), (1, -0.25)):
                    sx, sy = round(x + dx * spread), round(y - 25 + dy * spread)
                    pygame.draw.line(self.screen, TEAL, (sx - 3, sy), (sx + 3, sy), 2)
                    pygame.draw.line(self.screen, TEAL, (sx, sy - 3), (sx, sy + 3), 2)
                self._text(self.label("已驅散", "BANISHED"), x, y - 70 - round(age * 25), 15, TEAL, bold=True, center=True)

    def _panel(self, rect, color=PANEL, radius=12):
        pygame.draw.rect(self.screen, color, rect, border_radius=radius)
        pygame.draw.rect(self.screen, BORDER, rect, width=1, border_radius=radius)

    def _header(self, snapshot: GameSnapshot):
        """The slim top bar: the game's name and the route to the exit, nothing else.

        Phase and connection show in the overlays, the chase gap on the off-screen
        Chaser marker and a possession slowdown in the brain row.
        """
        self._panel(HEADER, radius=10)
        pygame.draw.rect(self.screen, TEAL, (HEADER.x, HEADER.y + 9, 3, HEADER.height - 18), border_radius=1)
        title = self.label("森林礦車逃脫", "Forest Rail Escape")
        self._text(title, HEADER.x + 16, HEADER.y + 7, 20, bold=True)
        percent = f"{snapshot.progress:.0%}"
        percent_font = self._font(15, True)
        left = HEADER.x + 30 + self._font(20, True).size(title)[0]
        right = HEADER.right - 24 - percent_font.size("100%")[0]
        bar = pygame.Rect(left, HEADER.centery - 3, right - left, 6)
        progress = max(0.0, min(snapshot.progress, 1.0))
        pygame.draw.rect(self.screen, BAR_BG, bar, border_radius=3)
        filled = round(progress * bar.width)
        if filled:
            pygame.draw.rect(self.screen, TEAL, (bar.x, bar.y, filled, bar.height), border_radius=3)
        pygame.draw.line(self.screen, TEAL, (bar.right, bar.y - 9), (bar.right, bar.bottom + 3), 2)   # the exit
        pygame.draw.polygon(self.screen, TEAL, [(bar.right, bar.y - 9), (bar.right + 9, bar.y - 6), (bar.right, bar.y - 3)])
        cart = (bar.x + filled, bar.centery)                                                         # the cart on its way
        pygame.draw.circle(self.screen, INK, cart, 7)
        pygame.draw.circle(self.screen, AMBER, cart, 5)
        width = percent_font.size(percent)[0]
        self._text(percent, HEADER.right - 14 - width, HEADER.y + 10, 15, TEAL, bold=True)

    # ---- HUD: graphical hand cards ------------------------------------------------
    def _hand_badge(self, x: int, y: int, key: str, accent, *, left: bool):
        """The hand's key letter in keyboard-assist mode, otherwise a fist glyph."""
        pygame.draw.rect(self.screen, accent, (x, y, 37, 32), border_radius=7)
        if self.key_hints:
            self._text(key, x + 18, y + 3, 21, INK, bold=True, center=True)
            return
        fist = pygame.Rect(x + 10, y + 7, 17, 15)
        pygame.draw.rect(self.screen, INK, (x + 14, fist.bottom - 2, 9, 7))          # wrist
        pygame.draw.rect(self.screen, INK, fist, border_radius=5)
        for i in (1, 2, 3):                                                            # finger gaps
            gx = fist.x + round(i * fist.width / 4)
            pygame.draw.line(self.screen, accent, (gx, fist.y + 1), (gx, fist.y + 6), 1)
        thumb_x = fist.right - 1 if left else fist.x - 4                              # thumb toward the body
        pygame.draw.rect(self.screen, INK, (thumb_x, fist.y + 7, 5, 8), border_radius=2)

    def _shield_icon(self, cx: int, cy: int, color):
        outline = [(cx - 11, cy - 12), (cx, cy - 15), (cx + 11, cy - 12), (cx + 10, cy + 2), (cx, cy + 14), (cx - 10, cy + 2)]
        pygame.draw.polygon(self.screen, color, outline)
        inner = [(x + (cx - x) * 0.45, y + (cy - y) * 0.45) for x, y in outline]
        pygame.draw.polygon(self.screen, INK, inner, 2)

    def _boost_icon(self, cx: int, cy: int, color):
        for dx in (-9, 3):
            pygame.draw.lines(self.screen, color, False, [(cx + dx - 4, cy - 11), (cx + dx + 6, cy), (cx + dx - 4, cy + 11)], 5)

    def _lock_icon(self, x: int, y: int, color):
        pygame.draw.arc(self.screen, color, (x + 2, y, 12, 14), 0, pi, 2)
        pygame.draw.rect(self.screen, color, (x, y + 7, 16, 12), border_radius=3)

    def _stage_icon(self, stage: AttackStage, cx: int, cy: int, size: int, color, *, angle_deg: float = 90.0):
        if stage is AttackStage.CHARGING:
            pygame.draw.circle(self.screen, color, (cx, cy), max(3, size // 3))
        elif stage is AttackStage.CONE:
            half = radians(angle_deg / 2)
            apex = (cx, cy + size)
            arc = [(cx + 2 * size * sin(a), cy + size - 2 * size * cos(a))
                   for a in (-half + 2 * half * i / 8 for i in range(9))]
            pygame.draw.polygon(self.screen, color, [apex, *arc])
        else:
            pygame.draw.circle(self.screen, color, (cx, cy), size)

    def _cycle_bar(self, rect: pygame.Rect, fill: float, color, *, tick: float | None = None):
        pygame.draw.rect(self.screen, BAR_BG, rect, border_radius=5)
        width = round(max(0.0, min(fill, 1.0)) * rect.width)
        if width:
            pygame.draw.rect(self.screen, color, (rect.x, rect.y, width, rect.height), border_radius=5)
        if tick is not None:
            x = rect.x + round(tick * rect.width)
            pygame.draw.line(self.screen, TEXT, (x, rect.y - 4), (x, rect.bottom + 3), 2)

    def _ability_card(self, rect: pygame.Rect, ability: AbilitySnapshot, keyboard: bool):
        """Left hand: the fog-selected ability on the left, its cycle bar filling the rest of the card."""
        title, accent = ABILITY_STYLE[ability.kind]
        x, cy = rect.x, rect.centery
        self._panel(rect)
        busy = ability.phase is WeaponPhase.COOLDOWN and not ability.active_remaining
        self._hand_badge(x + 15, cy - 16, "F", mix(accent, PANEL, 0.55) if busy else accent, left=True)
        icon = self._shield_icon if ability.kind is UtilityWeapon.SHIELD else self._boost_icon
        icon(x + 76, cy, accent)
        name = self.label(*title)
        self._text(name, x + 100, cy - 17, HUD_TEXT, bold=True)
        if ability.locked:
            self._lock_icon(x + 108 + self._font(HUD_TEXT, True).size(name)[0], cy - 9, accent)

        bar = pygame.Rect(x + 236, cy - 8, rect.right - 20 - (x + 236), 16)
        if ability.draining > 0:                     # possessed: the lost charge falls to 0
            self._cycle_bar(bar, ability.draining, mix(accent, PANEL, 0.55), tick=ability.min_charge)
        elif ability.phase is WeaponPhase.CHARGING:
            self._cycle_bar(bar, ability.charge, accent, tick=ability.min_charge)
        elif ability.active_remaining > 0 and ability.active_total > 0:
            self._cycle_bar(bar, ability.active_remaining / ability.active_total, mix(accent, TEXT, 0.25))
        elif ability.phase is WeaponPhase.COOLDOWN and ability.cooldown_total > 0:
            self._cycle_bar(bar, ability.cooldown_remaining / ability.cooldown_total, DIM_BAR)
        else:
            self._cycle_bar(bar, 0.0, accent, tick=ability.min_charge)
        if not ability.armed and ability.phase is WeaponPhase.IDLE:
            text = self.label("放開以備妥", "Release to arm") if keyboard else self.label("放鬆以備妥", "Relax to arm")
            self._text(text, bar.x, bar.bottom + 7, 14, MUTED)

    def _timeline(self, rect: pygame.Rect, weapon: WeaponSnapshot, elapsed: float):
        """Hold time 0..T3 split at T1 / T2; the unfilled part of a segment is the time to the next stage."""
        d = weapon.definition
        bounds = (0.0, d.cone_time, d.circle_time, d.full_time)
        xs = [rect.x + round(rect.width * bound / d.full_time) for bound in bounds]
        charging = weapon.phase is WeaponPhase.CHARGING
        filled = min(weapon.held, d.full_time) if charging else 0.0
        current = STAGES.index(weapon.stage) if charging else -1
        for i, stage in enumerate(STAGES):
            segment = pygame.Rect(xs[i], rect.y, xs[i + 1] - xs[i], rect.height)
            pygame.draw.rect(self.screen, mix(STAGE_COLORS[stage], BAR_BG, 0.78), segment)
            if filled > bounds[i]:
                end = rect.x + round(rect.width * min(filled, bounds[i + 1]) / d.full_time)
                pygame.draw.rect(self.screen, STAGE_COLORS[stage], (xs[i], rect.y, end - xs[i], rect.height))
        if weapon.phase is WeaponPhase.COOLDOWN and d.cooldown > 0:
            width = round(rect.width * min(1.0, weapon.cooldown_remaining / d.cooldown))
            pygame.draw.rect(self.screen, DIM_BAR, (rect.x, rect.y, width, rect.height))
        if charging and weapon.held >= d.full_time:
            glow = 0.5 + 0.5 * sin(elapsed * 6)
            pygame.draw.rect(self.screen, mix(TEAL, TEXT, glow), rect.inflate(6, 6), width=2, border_radius=6)
        for x in xs[1:3]:
            pygame.draw.line(self.screen, TEXT, (x, rect.y - 5), (x, rect.bottom + 4), 2)

        for i, stage in enumerate(STAGES):
            cx, cy = (xs[i] + xs[i + 1]) // 2, rect.bottom + 17
            reached = i <= current
            color = STAGE_COLORS[stage] if reached else mix(STAGE_COLORS[stage], PANEL, 0.7)
            size = 7
            since = weapon.held - bounds[i]
            if reached and i and since < 0.25:
                size += round(4 * (1 - since / 0.25))     # pulse as the stage is reached
            self._stage_icon(stage, cx, cy, size, color, angle_deg=d.cone_angle_deg)
            if i == current:
                pygame.draw.circle(self.screen, color, (cx, cy), 14, 1)

    def _strength_bar(self, rect: pygame.Rect, weapon: WeaponSnapshot, live: float, elapsed: float):
        """Level bands; the fill is the mean strength, the needle the live force, the bright tick the next level."""
        levels = weapon.definition.levels
        count = len(levels)
        pygame.draw.rect(self.screen, BAR_BG, rect)
        mean = weapon.mean if weapon.phase is WeaponPhase.CHARGING else None
        for i, level in enumerate(levels):
            high = levels[i + 1].min_strength if i + 1 < count else 1.0
            x0 = rect.x + round(rect.width * level.min_strength)
            x1 = rect.x + round(rect.width * high)
            color = level_color(i, count)
            pygame.draw.rect(self.screen, mix(color, BAR_BG, 0.72), (x0, rect.y, x1 - x0, rect.height))
            if mean is not None and mean > level.min_strength:
                end = rect.x + round(rect.width * min(mean, high))
                pygame.draw.rect(self.screen, color, (x0, rect.y, end - x0, rect.height))
            if i:
                pygame.draw.line(self.screen, PANEL, (x0, rect.y), (x0, rect.bottom - 1), 2)
        if mean is not None and weapon.level is not None and weapon.level < count:
            target = levels[weapon.level].min_strength
            x = rect.x + round(rect.width * target)
            pulse = 0.5 + 0.5 * sin(elapsed * 8)
            pygame.draw.line(self.screen, mix(level_color(weapon.level, count), TEXT, pulse),
                             (x, rect.y - 6), (x, rect.bottom + 5), 3)
        x = rect.x + round(rect.width * max(0.0, min(live, 1.0)))
        pygame.draw.line(self.screen, TEXT, (x, rect.y - 3), (x, rect.bottom + 2), 2)
        pygame.draw.polygon(self.screen, TEXT, [(x - 5, rect.y - 9), (x + 5, rect.y - 9), (x, rect.y - 3)])

    def _radar(self, center: tuple[int, int], size: int, weapon: WeaponSnapshot):
        """One ring per level to scale; the current shape is filled at the current radius."""
        d = weapon.definition
        layer = pygame.Surface((2 * size + 8, 2 * size + 8), pygame.SRCALPHA)
        c = (size + 4, size + 4)
        charging = weapon.phase is WeaponPhase.CHARGING and weapon.radius is not None
        if charging and weapon.stage is not AttackStage.CHARGING:
            color = STAGE_COLORS[weapon.stage]
            radius = size * weapon.radius / d.max_reach
            if weapon.stage is AttackStage.CIRCLE:
                pygame.draw.circle(layer, (*color, 110), c, round(radius))
            else:
                half = radians(d.cone_angle_deg / 2)
                arc = [(c[0] + radius * sin(a), c[1] - radius * cos(a))
                       for a in (-half + 2 * half * i / 12 for i in range(13))]
                pygame.draw.polygon(layer, (*color, 120), [c, *arc])
        for i, level in enumerate(d.levels):                # rings on top so the fill never hides them
            radius = max(2, round(size * level.radius / d.max_reach))
            current = charging and i + 1 == weapon.level
            color = (*level_color(i, len(d.levels)), 230 if current else 70)
            pygame.draw.circle(layer, color, c, radius, 2 if current else 1)
        pygame.draw.circle(layer, (*TEXT, 255), c, 3)
        self.screen.blit(layer, (center[0] - c[0], center[1] - c[1]))

    def _weapon_card(self, rect: pygame.Rect, weapon: WeaponSnapshot, live: float, keyboard: bool, elapsed: float):
        """Right hand, the full column height: title, stage timeline, strength levels and a mini-radar."""
        x = rect.x
        self._panel(rect)
        cooling = weapon.phase is WeaponPhase.COOLDOWN
        # Idle reads as the neutral "charging" grey; the badge takes a stage colour once that stage is reached.
        accent = STAGE_COLORS[weapon.stage] if weapon.phase is WeaponPhase.CHARGING else STAGE_COLORS[AttackStage.CHARGING]
        self._hand_badge(x + 15, rect.y + 14, "J", mix(accent, PANEL, 0.55) if cooling else accent, left=False)
        title = self.label("武器", "Weapon")
        self._text(title, x + 63, rect.y + 13, HUD_TEXT, bold=True)
        if not weapon.armed and weapon.phase is WeaponPhase.IDLE:
            text = self.label("放開以備妥", "Release to arm") if keyboard else self.label("放鬆以備妥", "Relax to arm")
            self._text(text, x + 79 + self._font(HUD_TEXT, True).size(title)[0], rect.y + 22, 14, MUTED)
        track = pygame.Rect(x + 18, rect.y + 60, rect.width - 150, 14)
        self._timeline(track, weapon, elapsed)
        self._strength_bar(pygame.Rect(track.x, rect.y + 112, track.width, 11), weapon, live, elapsed)
        self._radar((rect.right - 62, rect.centery + 2), 52, weapon)

    def _brain_layout(self, snapshot: GameSnapshot, inputs: InputStatus) -> list[tuple[str, pygame.Rect, str]]:
        """Place the brain-state bar's items: ``(text, rect, style)``, left to right, all at ``HUD_TEXT``.

        Styles: ``title``, ``chip`` / ``chip_on`` (Relax, Focus), ``stroop`` (forced with key 3; EEG
        never reports it) and ``possessed`` (the possession slowdown's countdown). When everything
        cannot fit, the title goes first: the chips explain themselves.
        """
        row, pad, gap = BRAIN_ROW, 14, 8
        font = self._font(HUD_TEXT, True)
        hints = inputs.brain.keyboard and self.key_hints
        chips = [(brain, f"{key}  {label}" if hints else label) for brain, (key, label) in MODE_LABELS.items()]
        chip_width = max(font.size(text)[0] for _, text in chips) + 24
        tags = []
        if snapshot.brain is BrainState.STROOP:
            tags.append(("Stroop", "stroop"))
        if snapshot.slow_remaining > 0:
            seconds = f"{snapshot.slow_remaining:.1f}s"
            tags.append((self.label(f"附身 {seconds}", f"Possessed {seconds}"), "possessed"))
        tags = [(text, style, font.size(text)[0] + 20) for text, style in tags]
        title = self.label("腦波狀態", "Brain state")
        title_width = font.size(title)[0]
        body = len(chips) * (chip_width + gap) + sum(width + gap for *_, width in tags) - gap
        items = []
        x = row.x + pad
        if pad + title_width + 16 + body + pad <= row.width:
            items.append((title, pygame.Rect(x, row.y, title_width, row.height), "title"))
            x += title_width + 16
        top, height = row.y + 5, row.height - 10
        for brain, text in chips:
            items.append((text, pygame.Rect(x, top, chip_width, height), "chip_on" if brain is snapshot.brain else "chip"))
            x += chip_width + gap
        for text, style, width in tags:
            items.append((text, pygame.Rect(x, top, width, height), style))
            x += width + gap
        return items

    def _brain_row(self, snapshot: GameSnapshot, inputs: InputStatus):
        """Thin brain-state bar: Relax / Focus chips, plus Stroop and possession tags; text as big as the cards'."""
        self._panel(BRAIN_ROW, radius=10)
        line = self._font(HUD_TEXT, True).get_height()
        for text, rect, style in self._brain_layout(snapshot, inputs):
            top = rect.centery - line // 2
            if style == "title":
                self._text(text, rect.x, top, HUD_TEXT, bold=True)
            elif style in ("stroop", "possessed"):
                pygame.draw.rect(self.screen, mix(PURPLE, PANEL, 0.7), rect, border_radius=8)
                self._text(text, rect.centerx, top, HUD_TEXT, PURPLE, bold=True, center=True)
            else:
                active = style == "chip_on"
                pygame.draw.rect(self.screen, (38, 84, 68) if active else (23, 49, 48), rect, border_radius=8)
                self._text(text, rect.centerx, top, HUD_TEXT, TEAL if active else MUTED, bold=active, center=True)

    def _hud(self, snapshot: GameSnapshot, inputs: InputStatus, can_calibrate: bool = False):
        """Bottom strip: brain-state bar over the boost card on the left, the weapon card on the right."""
        self.screen.fill((9, 24, 27), (0, WORLD.bottom, WINDOW_SIZE[0], WINDOW_SIZE[1] - WORLD.bottom))
        pygame.draw.line(self.screen, BORDER, WORLD.bottomleft, WORLD.bottomright, 2)
        self._brain_row(snapshot, inputs)
        keyboard = inputs.force.source.keyboard
        self._ability_card(LEFT_CARD, snapshot.left, keyboard)
        self._weapon_card(RIGHT_CARD, snapshot.right, inputs.right_force, keyboard, snapshot.elapsed)
        calibrate = self.label("    ·    C  校正", "    ·    C  Calibrate") if can_calibrate else ""
        legend = self.label(f"Space  開始／暫停／繼續    ·    R  重新開始{calibrate}    ·    H  說明    ·    Esc  離開",
                            f"Space  Start / pause / resume    ·    R  Restart{calibrate}    ·    H  Help    ·    Esc  Quit")
        self._text(legend, 640, LEFT_CARD.bottom + 8, 14, MUTED, center=True)

    def _overlay(self, snapshot: GameSnapshot, inputs: InputStatus, help_open: bool, pause_reason: str,
                 can_calibrate: bool = False):
        if snapshot.phase is GamePhase.RUNNING and not help_open:
            return
        self._soft_layer.fill((5, 17, 19, 153))
        self.screen.blit(self._soft_layer, (0, 0))
        phase = snapshot.phase
        scale = 1.0 + 0.25 * snapshot.fog if phase is GamePhase.WAITING and not help_open else 1.0
        panel = pygame.Rect(0, 0, round(740 * scale), round(324 * scale))
        panel.center = (640, 286)

        def y_at(y: int) -> int:
            return panel.centery + round((y - 286) * scale)

        self._panel(panel, (14, 34, 37), radius=round(19 * scale))
        accent = pygame.Rect(0, y_at(146), round(76 * scale), round(4 * scale))
        accent.centerx = panel.centerx
        pygame.draw.rect(self.screen, TEAL, accent, border_radius=round(2 * scale))

        calibrate = self.label("   ·   C 重新校正", "   ·   C recalibrate") if can_calibrate else ""
        keys = self.key_hints
        keyboard_keys = inputs.force.source.keyboard and keys
        if help_open:
            title = self.label("操作說明", "Controls")
            lines = [
                self.label("1 / 2   Relax／Focus，控制礦車速度", "1 / 2   Relax / Focus set the cart speed.")
                if keys else
                self.label("腦波狀態 Relax／Focus 控制礦車速度", "The brain state (Relax / Focus) sets the cart speed."),
                *self._force_help(inputs),
                self.label("施放武器與被鬼附身都會暫時減速", "Casting and ghost contact temporarily slow the cart."),
            ]
            prompt = self.label("H  關閉說明", "H  Close help")
        elif phase is GamePhase.WAITING:
            title = self.label("森林礦車逃脫", "Forest Rail Escape")
            if keys:
                lines = [
                    self.label("右手 J：按越久，扇形 → 圓形；越用力，範圍越大。", "Right hand J: hold longer for cone → circle; push harder for more range."),
                    self.label("左手 F：Relax 時是護盾，Focus 時是加速。", "Left hand F: a shield in Relax, a boost in Focus."),
                    self.label(f"1 / 2 選擇車速   ·   H 查看說明{calibrate}", f"1 / 2 choose cart speed   ·   H opens help{calibrate}"),
                ]
            else:
                lines = [
                    self.label("右手：握越久，扇形 → 圓形；越用力，範圍越大。", "Right hand: hold longer for cone → circle; squeeze harder for more range."),
                    self.label("左手：Relax 時是護盾，Focus 時是加速。", "Left hand: a shield in Relax, a boost in Focus."),
                    self.label(f"腦波狀態決定車速   ·   H 查看說明{calibrate}", f"Your brain state sets the speed   ·   H opens help{calibrate}"),
                ]
            lines.insert(0, self.label("沿鐵軌逃離追逐者，抵達森林出口。", "Ride the rails to the forest exit before the chaser reaches you."))
            prompt = self._start_prompt(inputs, resume=False)
        elif phase is GamePhase.PAUSED:
            title = self.label("遊戲暫停", "Paused")
            if keyboard_keys:
                how = self.label("按 Space，或同時按住 F 與 J，即可繼續。", "Press Space, or hold F and J together, to resume.")
            elif keys:
                how = self.label("按 Space，或雙手全力握緊並保持，即可繼續。",
                                 "Press Space, or squeeze both hands fully and hold, to resume.")
            else:
                how = self.label("雙手全力握緊並保持，即可繼續。", "Squeeze both hands fully and hold to resume.")
            lines = [
                how,
                self.label(f"H 查看操作說明   ·   R 重新開始{calibrate}", f"H for controls   ·   R to restart{calibrate}"),
            ]
            if pause_reason == "focus":
                lines.insert(0, self.label("遊戲視窗失去焦點。", "The game window lost focus."))
            if pause_reason == "stall":
                lines.insert(0, self.label("畫面更新中斷，遊戲已暫停。", "The game paused after a frame stall."))
            if pause_reason == "signal":
                lines.insert(0, self.label("訊號中斷，遊戲已暫停。", "The game paused after the signal was lost."))
            prompt = self._start_prompt(inputs, resume=True)
        else:
            title = self.label("逃出森林", "You escaped") if phase is GamePhase.WON else self.label("被追上了", "The chaser caught you")
            stats = snapshot.stats
            lines = [
                self.label(f"行駛 {snapshot.elapsed:.1f} 秒   ·   完成 {snapshot.progress:.0%}",
                           f"{snapshot.elapsed:.1f} seconds ridden   ·   {snapshot.progress:.0%} of route"),
                self.label(f"攻擊 {stats.shots} 次   ·   驅散 {stats.banished} 隻   ·   附身 {stats.possessions} 次",
                           f"{stats.shots} casts   ·   {stats.banished} banished   ·   {stats.possessions} possessions"),
            ]
            prompt = self.label("R  重新開始", "R  Restart")

        self._text(title, panel.centerx, y_at(164), round(39 * scale), bold=True, center=True)
        pitch = 31 if len(lines) <= 4 else 28        # five lines still clear the button
        for i, line in enumerate(lines):
            self._text(line, panel.centerx, y_at(226 + i * pitch), round(18 * scale), MUTED, center=True)
        button = pygame.Rect(0, y_at(381), round(294 * scale), round(44 * scale))
        button.centerx = panel.centerx
        radius = round(10 * scale)
        grip = snapshot.start_grip if phase in (GamePhase.WAITING, GamePhase.PAUSED) and not help_open else 0.0
        if grip > 0:
            # The two-hand grip fills the button; the game starts (or resumes) when it is full.
            pygame.draw.rect(self.screen, BLOCKED_BUTTON, button, border_radius=radius)
            fill = round(min(grip, 1.0) * button.width)
            if fill:
                pygame.draw.rect(self.screen, TEAL, (button.x, button.y, fill, button.height), border_radius=radius)
            self._text(self.label("握緊中…", "Keep squeezing…"), panel.centerx, y_at(391), round(19 * scale),
                       INK if grip >= 0.5 else TEXT, bold=True, center=True)
            return
        ready = inputs.ready or help_open or phase in (GamePhase.WON, GamePhase.LOST)
        if not ready:
            prompt = self._blocked_prompt(inputs)
        pygame.draw.rect(self.screen, TEAL if ready else BLOCKED_BUTTON, button, border_radius=radius)
        size = round(19 * scale)
        self._text(self._fit(prompt, size, button.width - 16, bold=True), panel.centerx, y_at(391), size,
                   INK if ready else TEXT, bold=True, center=True)

    def _start_prompt(self, inputs: InputStatus, *, resume: bool) -> str:
        """The start / resume button: the grip only, or Space as well in keyboard-assist mode."""
        if not self.key_hints:
            return (self.label("雙手握緊繼續", "Squeeze both hands to resume") if resume
                    else self.label("雙手握緊開始", "Squeeze both hands to start"))
        if inputs.force.source.keyboard:
            return (self.label("Space 或按住 F＋J 繼續", "Space or hold F + J to resume") if resume
                    else self.label("Space 或按住 F＋J 開始", "Space or hold F + J to start"))
        return (self.label("Space 或雙手握緊繼續", "Space or squeeze both to resume") if resume
                else self.label("Space 或雙手握緊開始", "Space or squeeze both to start"))

    def _force_help(self, inputs: InputStatus) -> list[str]:
        if inputs.force.source.keyboard and self.key_hints:
            return [
                self.label("J   右手武器：按住越久，扇形 → 圓形；放開攻擊", "J   Right-hand weapon: hold for cone → circle, release to strike."),
                self.label("F   左手：高霧切護盾，低霧切加速", "F   Left hand: shield in high fog, boost in low fog."),
                self.label("Q / E   調整左手力量       U / O   調整右手力量", "Q / E   Left force down/up       U / O   Right force down/up"),
            ]
        return [
            self.label("右手用力：越久由扇形變圓形，平均力量決定範圍", "Right hand: hold for cone → circle; mean strength sets the range."),
            self.label("左手用力：高霧切護盾，低霧切加速", "Left hand: shield in high fog, boost in low fog."),
            self.label(f"力量來源：{inputs.force.source.name}", f"Strength source: {inputs.force.source.name}"),
        ]

    def _blocked_prompt(self, inputs: InputStatus) -> str:
        if not inputs.connected:
            return self.label("等待訊號恢復", "Waiting for signal")
        return self.label("切回遊戲視窗", "Return to the game window")

    # ---- calibration screen ---------------------------------------------------------
    def _calibration(self, screen: CalibrationScreen):
        self._soft_layer.fill((5, 17, 19, 200))
        self.screen.blit(self._soft_layer, (0, 0))
        panel = pygame.Rect(190, 104, 900, 410)
        self._panel(panel, (14, 34, 37), radius=19)
        pygame.draw.rect(self.screen, TEAL, (602, 124, 76, 4), border_radius=2)
        part = f"{screen.part}/{screen.parts}   " if screen.parts > 1 else ""
        self._text(f"{part}{self.label(*screen.title)}", 640, 138, 30, bold=True, center=True)
        for i in range(screen.steps):                       # step pips
            x = 640 + (i - (screen.steps - 1) / 2) * 22
            done = i + 1 < screen.step
            current = i + 1 == screen.step
            pygame.draw.circle(self.screen, TEAL if done or current else BORDER, (round(x), 186), 6 if current else 4)
        for i, line in enumerate(screen.lines):
            self._text(self._fit(self.label(*line), 18, panel.width - 60), 640, 204 + i * 28, 18, TEXT if i == 0 else MUTED,
                       center=True)

        middle = 330
        if screen.visual == "eyes_closed":
            self._closed_eye(640, middle - 30)
        elif screen.visual == "dot":
            # A red dot on a dark well: it vanishes at once and comes back, the same red, on Space.
            pygame.draw.circle(self.screen, (6, 16, 18), (640, middle - 20), 30)
            if screen.dot_visible:
                pygame.draw.circle(self.screen, DOT_RED, (640, middle - 20), 12)
        elif screen.visual == "emg":
            for i, (name, level) in enumerate(screen.bars):
                self._calibration_bar(pygame.Rect(400, middle - 52 + i * 40, 520, 18), self.label(*name), level, screen.bands)
        for i, (name, value) in enumerate(screen.readings):  # a step's result, e.g. the recorded RMS
            x = round(640 + (i - (len(screen.readings) - 1) / 2) * 260)
            self._text(self.label(*name), x, middle - 62, 16, MUTED, center=True)
            self._text(f"{value:.2f}", x, middle - 40, 44, AMBER if screen.warning else TEAL, bold=True, center=True)
        if screen.countdown is not None:
            self._text(f"{ceil(screen.countdown)}", 640, middle - 58, 64, AMBER, bold=True, center=True)
            self._text(self.label("準備…", "Get ready…"), 640, middle + 14, 16, MUTED, center=True)
        if screen.progress is not None:
            self._cycle_bar(pygame.Rect(440, middle + 40, 400, 14), screen.progress, TEAL)
        if screen.message is not None:
            self._text(self._fit(self.label(*screen.message), 16, panel.width - 60), 640, middle + 64, 16,
                       AMBER if screen.warning else MUTED, center=True)

        if screen.prompt is not None:
            pygame.draw.rect(self.screen, TEAL, (493, 434, 294, 44), border_radius=10)
            self._text(self.label(*screen.prompt), 640, 444, 19, INK, bold=True, center=True)
        hints = "    ·    ".join(self.label(*hint) for hint in (*screen.hints, ("Esc  離開", "Esc  Quit")))
        self._text(hints, 640, 488, 15, MUTED, center=True)

    def _closed_eye(self, cx: int, cy: int):
        """A closed eye: a downward lid curve with lashes (the relax step is recorded with eyes closed)."""
        lid = pygame.Rect(cx - 44, cy - 26, 88, 44)
        pygame.draw.arc(self.screen, TEXT, lid, pi + 0.25, 2 * pi - 0.25, 4)
        for t in (-0.62, -0.31, 0.0, 0.31, 0.62):
            a = 1.5 * pi + t                                  # points along the lower half of the lid
            x, y = cx + 44 * cos(a), cy - 4 - 22 * sin(a)
            pygame.draw.line(self.screen, TEXT, (x, y), (x + 9 * sin(t), y + 11), 3)

    def _calibration_bar(self, rect: pygame.Rect, name: str, level: float, bands: tuple[float, ...]):
        self._text(name, rect.x - 70, rect.y - 3, 18, TEXT, bold=True)
        pygame.draw.rect(self.screen, BAR_BG, rect, border_radius=4)
        count = len(bands)
        for i, low in enumerate(bands):
            high = bands[i + 1] if i + 1 < count else 1.0
            x0, x1 = rect.x + round(rect.width * low), rect.x + round(rect.width * high)
            pygame.draw.rect(self.screen, mix(level_color(i, count), BAR_BG, 0.7), (x0, rect.y, x1 - x0, rect.height))
        width = round(rect.width * max(0.0, min(level, 1.0)))
        if width:
            reached = sum(level >= low for low in bands)
            color = level_color(max(0, reached - 1), max(1, count)) if count else TEAL
            pygame.draw.rect(self.screen, color, (rect.x, rect.y + 3, width, rect.height - 6), border_radius=3)
        for low in bands:
            x = rect.x + round(rect.width * low)
            pygame.draw.line(self.screen, TEXT, (x, rect.y - 4), (x, rect.bottom + 3), 1)

    def draw(self, snapshot: GameSnapshot, inputs: InputStatus, events: tuple[GameEvent, ...],
             *, help_open: bool = False, pause_reason: str = "",
             calibration: CalibrationScreen | None = None, can_calibrate: bool = False):
        self.camera = snapshot.cart_pos
        self.pixels_per_unit = PIXELS_PER_UNIT + (MAX_FOG_PIXELS_PER_UNIT - PIXELS_PER_UNIT) * snapshot.fog
        # Restart and start can both arrive before the next draw.
        reset = snapshot.phase is GamePhase.WAITING or snapshot.elapsed < self._last_elapsed
        if reset:
            self._effects.clear()
            self._endings.clear()
        self._track_ability_endings(snapshot, reset)
        self._last_elapsed = snapshot.elapsed
        self._effects = [effect for effect in self._effects
                         if 0.0 <= snapshot.elapsed - effect.start < EFFECT_LIFE[effect.event.kind]]
        self._effects.extend(Effect(event, snapshot.elapsed) for event in events if event.kind in EFFECT_LIFE)
        self.screen.set_clip(WORLD)
        tiles = list(self._floor_tiles())
        forest = self._visible_forest(round(110 * self.pixels_per_unit / PIXELS_PER_UNIT))
        floor, fog_color = self._zone_colors(snapshot.cart_s)
        self._terrain(tiles, forest, floor)
        if self._cliff:
            self._draw_cliff()
        self._draw_track()
        self._world_effects(snapshot)
        self._draw_actors(snapshot, forest)
        self._draw_fog(snapshot, tiles, fog_color)
        self._ability_air(snapshot)
        self._world_callouts(snapshot)
        self._chaser_marker(snapshot)
        if calibration is None:
            self._overlay(snapshot, inputs, help_open, pause_reason, can_calibrate)
        self._header(snapshot)
        self.screen.set_clip(None)
        self._hud(snapshot, inputs, can_calibrate)
        if calibration is not None:
            self._calibration(calibration)
