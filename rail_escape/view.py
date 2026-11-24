"""Procedural forest, chase HUD and feedback. Input arrives as ``InputStatus``."""

from collections.abc import Callable
from dataclasses import dataclass
from math import hypot, atan2, ceil, cos, floor, pi, radians, sin, tau, asin, degrees, sqrt
from random import Random

import pygame

from .geometry import AttackArea, AttackShape, Position, Track
from .inputs import InputStatus
from .model import BrainState, EventKind, GameEvent, GamePhase, GameSnapshot, WeaponPhase, WeaponSnapshot


WINDOW_SIZE = (1280, 720)
WORLD = pygame.Rect(0, 0, 1280, 533)
CAMERA_HEADING_DEG = -20.0
CAMERA_PITCH_DEG = 15  # degrees(asin(15 / 35))
PIXELS_PER_UNIT = 40
MAX_FOG_PIXELS_PER_UNIT = 100
FLOOR_TILE_SIZE = 3
FOG_CLEAR_DISTANCE = 3.0
FOG_OPAQUE_DISTANCE = 10.0
FOG_BASE_OPACITY = 0.25
FOG_NEAR_FACTOR = 0.35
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
FLOOR = ((30, 58, 51), (28, 54, 49), (27, 53, 47), (32, 60, 52), (29, 56, 50))
HEADER_MODE_WIDTH = 280   # input-source line under the title; the progress label starts at x=333
BRAIN_GUIDE_WIDTH = 400   # caption under the brain-state buttons, inside the right panel

MODE_LABELS = {
    BrainState.RELAX: ("1", "Relax"),
    BrainState.FOCUS: ("2", "Focus"),
    BrainState.STROOP: ("3", "Stroop"),
}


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
    def __init__(self, screen: pygame.Surface, track: Track, seed: int):
        self.screen = screen
        self.track = track
        self.seed = seed
        self.camera = (0.0, 0.0)
        self.pixels_per_unit = PIXELS_PER_UNIT
        self._soft_layer = pygame.Surface(WORLD.size, pygame.SRCALPHA)
        self._chinese_font = pygame.font.match_font("microsoftjhenghei,msjhenghei,notosanscjktc")
        self._font_file = self._chinese_font or pygame.font.match_font("segoeui,dejavusans,arial")
        self._fonts = {}
        self._effects: list[Effect] = []
        self._last_elapsed = 0.0
        self._forest = self._plant_forest(Random(seed))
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

        heading = radians(CAMERA_HEADING_DEG)
        pitch = radians(CAMERA_PITCH_DEG)

        right = -dx * sin(heading) + dy * cos(heading)
        forward = dx * cos(heading) + dy * sin(heading)

        return (
            round(450 + self.pixels_per_unit * right),
            round(301 - self.pixels_per_unit * sin(pitch) * forward - z),
        )

    def _visible(self, x: int, y: int, margin: int) -> bool:
        return -margin < x < WORLD.width + margin and -margin < y < WORLD.height + margin

    def _plant_forest(self, rng: Random) -> list[Prop]:
        xs, ys = zip(*self.track.points)
        props = []
        for x in range(floor(min(xs)) - 30, ceil(max(xs)) + 31, 3):
            for y in range(floor(min(ys)) - 30, ceil(max(ys)) + 31, 3):
                pos = x + rng.uniform(-1.1, 1.1), y + rng.uniform(-1.1, 1.1)
                distance = self.track.distance(pos)
                if distance < 1.45:
                    continue
                kind = rng.randrange(6) if distance > 2.5 else rng.randrange(2)
                props.append(Prop(pos, rng.uniform(0.76, 1.39), kind))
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

    def _terrain(self, tiles):
        self.screen.fill(FLOOR[1], WORLD)
        for i, j, _, tile in tiles:
            shade = (i * 13 ^ j * 19 ^ self.seed) % len(FLOOR)
            pygame.draw.polygon(self.screen, FLOOR[shade], tile)
            if shade == 0:
                pygame.draw.polygon(self.screen, FLOOR[2], [tile[0], tile[1], tile[3]])
        zoom = self.pixels_per_unit / PIXELS_PER_UNIT
        for prop in self._forest:
            x, y = self._project(prop.pos)
            if not self._visible(x, y, round(90 * zoom)):
                continue
            if prop.kind >= 2:
                size = prop.size * zoom
                pygame.draw.ellipse(self.screen, (19, 41, 38),
                                    (x - 23 * zoom, y - 9 * zoom, 64 * size, 20 * size))
            elif prop.kind == 0:
                for dx, dy in ((-6, 1), (1, 4), (9, 0)):
                    pygame.draw.line(self.screen, (58, 101, 78), (x + dx, y + dy), (x + dx - 3, y + dy - 7), 2)

    def _track_normals(self) -> list[pygame.Vector2]:
        points = [pygame.Vector2(point) for point in self.track.points]
        edge_normals = [(end - start).normalize().rotate(90) for start, end in zip(points, points[1:])]
        normals = [edge_normals[0]]
        for first, second in zip(edge_normals, edge_normals[1:]):
            joined = first + second
            normals.append(joined / max(0.35, joined.dot(first)))
        return [*normals, edge_normals[-1]]

    def _draw_fog(self, snapshot: GameSnapshot, tiles) -> None:
        self._fog_layer.fill((0, 0, 0, 0))
        max_opacity = FOG_BASE_OPACITY + (1.0 - FOG_BASE_OPACITY) * snapshot.fog
        transition_width = FOG_OPAQUE_DISTANCE - FOG_CLEAR_DISTANCE
        cart_x, cart_y = snapshot.cart_pos
        half = FLOOR_TILE_SIZE / 2
        subdivisions = 3
        size = FLOOR_TILE_SIZE / subdivisions

        for _, _, (x, y), tile in tiles:
            dx, dy = abs(x - cart_x), abs(y - cart_y)
            nearest = hypot(max(0.0, dx - half), max(0.0, dy - half))
            farthest = hypot(dx + half, dy + half)
            if farthest <= FOG_CLEAR_DISTANCE or nearest >= FOG_OPAQUE_DISTANCE:
                factor = FOG_NEAR_FACTOR if farthest <= FOG_CLEAR_DISTANCE else 1.0
                pygame.draw.polygon(self._fog_layer, (*FOG_COLOR, round(255 * max_opacity * factor)), tile)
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
                    pygame.draw.polygon(self._fog_layer, (*FOG_COLOR, round(255 * opacity)), points)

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
        for level in range(3):
            width, height = (30 - level * 5) * s, (27 + level * 19) * s
            peak = (x, y - height - 39 * s)
            left, middle, right = (x - width, y - height), (x + 1, y - height + 8 * s), (x + width, y - height)
            bright = (44 + (prop.kind - 2) * 7 + level * 6, 94 + level * 9, 73 + level * 5)
            shade = (bright[0] - 16, bright[1] - 22, bright[2] - 12)
            pygame.draw.polygon(self.screen, bright, (peak, left, middle))
            pygame.draw.polygon(self.screen, shade, (peak, middle, right))
            pygame.draw.aaline(self.screen, (80, 128, 96), peak, left)

    def _actor_zoom(self) -> float:
        return (self.pixels_per_unit / PIXELS_PER_UNIT) ** 0.5

    def _cart(self, x: int, y: int, slowed: bool):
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
        pygame.draw.line(surface, (231, 182, 105), (x - 10, y - 54), (x + 17, y - 54), 4)
        pygame.draw.circle(surface, (255, 219, 135), (x + 16, y - 58), 4)
        pygame.draw.circle(surface, PURPLE if slowed else AMBER, (x + 39, y - 23), 5)
        if zoom != 1:
            size = tuple(round(dimension * zoom) for dimension in surface.get_size())
            surface = pygame.transform.smoothscale(surface, size)
        self.screen.blit(surface, (anchor_x - round(x * zoom), anchor_y - round(y * zoom)))
        self._text(self.label("礦車", "CART"), anchor_x + 1, anchor_y - round(95 * zoom), 15, TEXT, bold=True, center=True)

    def _monster(self, x: int, y: int):
        pygame.draw.ellipse(self.screen, (11, 26, 30), (x - 45, y - 10, 91, 27))
        body = [(x - 44, y - 10), (x - 37, y - 40), (x - 25, y - 78), (x - 8, y - 65),
                (x + 14, y - 71), (x + 27, y - 85), (x + 34, y - 53), (x + 47, y - 14),
                (x + 26, y - 7), (x + 11, y - 19), (x - 6, y + 5), (x - 20, y - 11)]
        pygame.draw.polygon(self.screen, (20, 25, 38), body)
        pygame.draw.lines(self.screen, (67, 57, 77), True, body, 3)
        pygame.draw.line(self.screen, PURPLE, (x - 9, y - 50), (x + 2, y - 46), 4)
        pygame.draw.line(self.screen, PURPLE, (x + 14, y - 47), (x + 26, y - 54), 4)
        self._text(self.label("追逐者", "CHASER"), x, y - 109, 15, PURPLE, bold=True, center=True)

    def _ghost(self, x: int, y: int, tag: str, elapsed: float, ghost_id: int):
        blue = tag == "bell"
        accent, key = (BLUE, "F") if blue else (AMBER, "J")
        zoom = self._actor_zoom()
        bob = round(4 * zoom * sin(4 * elapsed + ghost_id))
        pygame.draw.ellipse(self.screen, (15, 34, 41),
                            (x - 20 * zoom, y - 5 * zoom, 40 * zoom, 11 * zoom))
        y += bob
        outline = ((-16, -29), (16, -29), (15, -9), (6, -13), (0, -6), (-7, -13), (-16, -10))
        pygame.draw.polygon(self.screen, accent,
                            [(x + dx * zoom, y + dy * zoom) for dx, dy in outline])
        pygame.draw.ellipse(self.screen, accent, (x - 16 * zoom, y - 47 * zoom, 32 * zoom, 32 * zoom))
        for dx in (-5, 6):
            pygame.draw.circle(self.screen, INK, (x + round(dx * zoom), y - round(31 * zoom)), round(3 * zoom))
        label_y = y - round(47 * zoom) - 27
        pygame.draw.rect(self.screen, INK, (x - 12, label_y, 24, 22), border_radius=6)
        pygame.draw.rect(self.screen, accent, (x - 12, label_y, 24, 22), width=1, border_radius=6)
        self._text(key, x, label_y + 2, 15, accent, bold=True, center=True)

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

    def _draw_actors(self, snapshot: GameSnapshot):
        actors: list[tuple[int, Callable[[], None]]] = []
        zoom = self.pixels_per_unit / PIXELS_PER_UNIT
        for prop in self._forest:
            x, y = self._project(prop.pos)
            if prop.kind and self._visible(x, y, round(110 * zoom)):
                actors.append((y, lambda x=x, y=y, prop=prop: self._tree_or_rock(x, y, prop)))

        x, y = self._project(snapshot.cart_pos)
        actors.append((y, lambda x=x, y=y: self._cart(x, y, snapshot.slow_remaining > 0)))
        x, y = self._project(snapshot.monster_pos)
        if self._visible(x, y, 100):
            actors.append((y, lambda x=x, y=y: self._monster(x, y)))
        for ghost in snapshot.ghosts:
            x, y = self._project(ghost.pos)
            if self._visible(x, y, round(51 * self._actor_zoom()) + 29):
                actors.append((y, lambda x=x, y=y, ghost=ghost:
                               self._ghost(x, y, ghost.tag, snapshot.elapsed, ghost.id)))

        finish = self.track.points[-1]
        fx, fy = self._project(finish)
        if self._visible(fx, fy, 120):
            dx, dy = self.track.tangent_at(self.track.length)
            x, y = finish
            posts = self._project((x - 1.35 * dy, y + 1.35 * dx)), self._project((x + 1.35 * dy, y - 1.35 * dx))
            actors.append((fy, lambda: self._finish(posts)))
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
        for effect in self._effects:
            event = effect.event
            life = max(0.0, 1.0 - (snapshot.elapsed - effect.start) / 0.66)
            if event.kind is EventKind.ATTACK:
                accent = BLUE if event.area.tag == "bell" else AMBER
                points = self._attack_outline(event.area)
                pygame.draw.polygon(self._soft_layer, (*accent, round(63 * life)), points)
                pygame.draw.lines(self._soft_layer, (*accent, round(232 * life)), True, points, 3)
            if event.kind is EventKind.POSSESSION:
                x, y = self._project(event.pos)
                width = 34 + (1 - life) * 64
                pygame.draw.ellipse(self._soft_layer, (*PURPLE, round(235 * life)),
                                    (x - width, y - width / 2, 2 * width, width), 4)
        self.screen.blit(self._soft_layer, (0, 0))

    def _world_callouts(self, snapshot: GameSnapshot):
        for effect in self._effects:
            event = effect.event
            age = snapshot.elapsed - effect.start
            if event.kind is EventKind.POSSESSION:
                x, y = self._project(event.pos)
                self._text(self.label("附身減速", "POSSESSED"), x, y - 120 - round(age * 32), 18, PURPLE, bold=True, center=True)
            if event.kind is EventKind.ATTACK:
                accent = BLUE if event.area.tag == "bell" else AMBER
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

    def _bar(self, rect: pygame.Rect, fill: float, accent):
        pygame.draw.rect(self.screen, (32, 61, 61), rect, border_radius=4)
        w = round(max(0.0, min(fill, 1.0)) * rect.width)
        if w:
            pygame.draw.rect(self.screen, accent, (rect.x, rect.y, w, rect.height), border_radius=4)

    def _header(self, snapshot: GameSnapshot, inputs: InputStatus, demo: bool):
        self._panel(pygame.Rect(22, 16, 1236, 70))
        pygame.draw.rect(self.screen, TEAL, (22, 29, 3, 44), border_radius=1)
        self._text(self.label("森林礦車逃脫", "Forest Rail Escape"), 40, 24, 25, bold=True)
        mode_color = MUTED
        if demo:
            mode = self.label("鍵盤腳本演示", "SCRIPTED KEYBOARD DEMO")
        elif inputs.force.source.keyboard and inputs.brain.keyboard:
            mode = self.label("鍵盤模擬", "KEYBOARD CONTROLS")
        else:
            if inputs.connected:
                state = self.label(" · 已連線", " · CONNECTED")
            else:
                state = self.label(" · 訊號中斷", " · SIGNAL LOST")
                mode_color = PURPLE
            # Long source names (ports, EEG mode hints) must not run into the progress bar;
            # shorten the names, never the connection state.
            room = HEADER_MODE_WIDTH - self._font(14).size(state)[0]
            mode = self._fit(f"{inputs.force.source.name} · {inputs.brain.name}", 14, room) + state
        self._text(mode, 41, 55, 14, mode_color)
        self._text(self.label("沿軌道前往出口", "ROUTE TO EXIT"), 333, 31, 15, MUTED)
        self._text(f"{snapshot.progress:.0%}", 700, 26, 21, TEAL, bold=True)
        self._bar(pygame.Rect(333, 58, 416, 9), snapshot.progress, TEAL)
        self._text(self.label("追逐距離", "CHASE GAP"), 788, 29, 14, MUTED)
        gap_color = PURPLE if snapshot.chase_gap < 4 else TEXT
        self._text(f"{snapshot.chase_gap:.1f} u", 788, 46, 23, gap_color, bold=True)
        label = self.label("附身減速", "POSSESSED") if snapshot.slow_remaining else self.label("礦車速度", "CART SPEED")
        self._text(label, 925, 29, 14, PURPLE if snapshot.slow_remaining else MUTED)
        self._text(f"{snapshot.speed:.1f} u/s", 925, 46, 23, bold=True)
        self._text(self.label("迷霧", "FOG"), 1025, 29, 14, MUTED)
        self._text(f"{snapshot.fog:.0%}", 1025, 46, 23, bold=True)
        phases = {
            GamePhase.WAITING: ("待開始", "WAITING"),
            GamePhase.RUNNING: ("行駛中", "RUNNING"),
            GamePhase.PAUSED: ("已暫停", "PAUSED"),
            GamePhase.WON: ("已通關", "ESCAPED"),
            GamePhase.LOST: ("被追上", "CAUGHT"),
        }
        pygame.draw.rect(self.screen, (28, 63, 55), (1100, 33, 138, 34), border_radius=17)
        self._text(self.label(*phases[snapshot.phase]), 1169, 40, 16, TEAL, bold=True, center=True)

    def _weapon_card(self, x: int, weapon: WeaponSnapshot, force: float, *, left: bool, keyboard: bool, selected: bool):
        accent, key, adjust = (BLUE, "F", "Q / E") if left else (AMBER, "J", "U / O")
        if not selected and weapon.phase not in (WeaponPhase.CHARGING, WeaponPhase.READY):
            accent = MUTED
        self._panel(pygame.Rect(x, 548, 389, 132))
        pygame.draw.rect(self.screen, accent, (x + 15, 562, 37, 32), border_radius=7)
        self._text(key, x + 33, 565, 21, INK, bold=True, center=True)
        title = self.label("左手鈴鐺", "Bell · left") if left else self.label("右手提燈", "Lantern · right")
        self._text(title, x + 63, 561, 22, bold=True)
        if weapon.phase is WeaponPhase.READY:
            state = self.label("放開施放", "RELEASE TO CAST")
        elif weapon.phase is WeaponPhase.COOLDOWN:
            state = self.label(f"冷卻 {weapon.cooldown_remaining:.1f} 秒", f"COOLDOWN {weapon.cooldown_remaining:.1f}s")
        elif weapon.phase is WeaponPhase.CHARGING:
            state = self.label(f"蓄力 {weapon.charge:.0%}", f"CHARGING {weapon.charge:.0%}")
        elif not weapon.armed:
            state = self.label("放開以備妥", "RELEASE TO ARM") if keyboard else self.label("放鬆以備妥", "RELAX TO ARM")
        else:
            state = self.label("按住蓄力", "HOLD TO CHARGE") if keyboard else self.label("用力蓄力", "FLEX TO CHARGE")
        self._text(state, x + 16, 602, 16, accent, bold=weapon.phase is WeaponPhase.READY)
        if keyboard:
            force_text = self.label(f"力量 {force:.0%}", f"Force {force:.0%}")
        else:
            force_text = self.label(f"即時 {force:.0%}", f"Live {force:.0%}")
            adjust = "EMG"
        self._text(force_text, x + 270, 564, 17, accent, bold=True)
        self._text(adjust, x + 314, 605, 14, MUTED)
        self._bar(pygame.Rect(x + 16, 631, 357, 8), weapon.charge, accent)
        if weapon.mean is not None:
            detail = self.label(f"平均力量 {weapon.mean:.0%}   ·   範圍 {weapon.reach:.1f} u",
                                f"Mean force {weapon.mean:.0%}   ·   Reach {weapon.reach:.1f} u")
        else:
            detail = self.label("圓形 · 對應 F 幽靈", "Circle · F ghosts") if left else self.label("扇形 · 對應 J 幽靈", "Cone · J ghosts")
        self._text(detail, x + 16, 648, 14, MUTED)

    def _hud(self, snapshot: GameSnapshot, inputs: InputStatus):
        self.screen.fill((9, 24, 27), (0, WORLD.bottom, WINDOW_SIZE[0], WINDOW_SIZE[1] - WORLD.bottom))
        pygame.draw.line(self.screen, BORDER, WORLD.bottomleft, WORLD.bottomright, 2)
        keyboard = inputs.force.source.keyboard
        self._weapon_card(22, snapshot.left_weapon, inputs.left_force, left=True, keyboard=keyboard, selected=not snapshot.high_fog_loadout)
        self._weapon_card(423, snapshot.right_weapon, inputs.right_force, left=False, keyboard=keyboard, selected=snapshot.high_fog_loadout)
        self._panel(pygame.Rect(824, 548, 434, 132))
        self._text(self.label("腦波狀態", "Brain state"), 840, 561, 22, bold=True)
        self._text(self.label(f"目標 {snapshot.target_speed:.1f} u/s", f"Target {snapshot.target_speed:.1f} u/s"),
                   1099, 569, 16, MUTED)
        for i, (brain, (key, label)) in enumerate(MODE_LABELS.items()):
            x = 840 + 134 * i
            active = brain is snapshot.brain
            pygame.draw.rect(self.screen, (38, 84, 68) if active else (23, 49, 48),
                             (x, 601, 126, 33), border_radius=8)
            text = f"{key}  {label}" if inputs.brain.keyboard else label
            self._text(text, x + 63, 608, 16, TEAL if active else MUTED, bold=active, center=True)
        mode_guide = self.label("快／中／慢", "Fast / medium / slow")
        if not inputs.brain.keyboard:
            speeds = self.label("  ·  快／中／慢", "  ·  Fast / medium / slow")
            room = BRAIN_GUIDE_WIDTH - self._font(14).size(speeds)[0]
            mode_guide = self._fit(inputs.brain.name, 14, room) + speeds
        if snapshot.slow_remaining:
            mode_guide = self.label(f"附身減速剩餘 {snapshot.slow_remaining:.1f} 秒",
                                    f"Possessed for {snapshot.slow_remaining:.1f} s")
        self._text(mode_guide, 840, 648, 14, PURPLE if snapshot.slow_remaining else MUTED)
        legend = self.label("Space  開始／暫停／繼續    ·    R  重新開始    ·    H  說明    ·    Esc  離開",
                            "Space  Start / pause / resume    ·    R  Restart    ·    H  Help    ·    Esc  Quit")
        self._text(legend, 640, 690, 15, MUTED, center=True)

    def _overlay(self, snapshot: GameSnapshot, inputs: InputStatus, help_open: bool, pause_reason: str):
        if snapshot.phase is GamePhase.RUNNING and not help_open:
            return
        self._soft_layer.fill((5, 17, 19, 153))
        self.screen.blit(self._soft_layer, (0, 0))
        self._panel(pygame.Rect(310, 124, 660, 324), (14, 34, 37), radius=19)
        pygame.draw.rect(self.screen, TEAL, (602, 146, 76, 4), border_radius=2)

        phase = snapshot.phase
        if help_open:
            title = self.label("鍵盤操作", "Keyboard controls")
            lines = [
                self.label("1 / 2 / 3   Relax／Focus／Stroop，控制礦車速度", "1 / 2 / 3   Relax / Focus / Stroop set the cart speed."),
                *self._force_help(inputs),
                self.label("\u65bd\u653e\u6b66\u5668\u8207\u88ab\u9b3c\u9644\u8eab\u90fd\u6703\u66ab\u6642\u6e1b\u901f", "Casting and ghost contact temporarily slow the cart."),
            ]
            prompt = self.label("H  關閉說明", "H  Close help")
        elif phase is GamePhase.WAITING:
            title = self.label("森林礦車逃脫", "Forest Rail Escape")
            lines = [
                self.label("沿鐵軌逃離追逐者，抵達森林出口。", "Ride the rails to the forest exit before the chaser reaches you."),
                self.label("按住 F 或 J 蓄力，蓄滿後放開以驅散對應幽靈。", "Charge with F or J, then release to banish matching ghosts."),
                self.label("1 / 2 / 3 選擇車速   ·   H 查看說明", "1 / 2 / 3 choose cart speed   ·   H opens help"),
            ]
            prompt = self.label("Space  開始", "Space  Start")
        elif phase is GamePhase.PAUSED:
            title = self.label("遊戲暫停", "Paused")
            lines = [
                self.label("先放開 F 與 J，再按 Space 繼續。", "Release F and J, then press Space to resume."),
                self.label("H 查看操作說明   ·   R 重新開始", "H for controls   ·   R to restart"),
            ]
            if pause_reason == "focus":
                lines.insert(0, self.label("遊戲視窗失去焦點。", "The game window lost focus."))
            if pause_reason == "stall":
                lines.insert(0, self.label("畫面更新中斷，遊戲已暫停。", "The game paused after a frame stall."))
            if pause_reason == "signal":
                lines.insert(0, self.label("訊號中斷，遊戲已暫停。", "The game paused after the signal was lost."))
            if not inputs.force.source.keyboard:
                lines[-2] = self.label("先放鬆雙手，再按 Space 繼續。", "Relax both hands, then press Space to resume.")
            prompt = self.label("Space  繼續", "Space  Resume")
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

        self._text(title, 640, 164, 39, bold=True, center=True)
        for i, line in enumerate(lines):
            self._text(line, 640, 230 + i * 31, 18, MUTED, center=True)
        ready = inputs.neutral or help_open or phase in (GamePhase.WON, GamePhase.LOST)
        if not ready:
            prompt = self._blocked_prompt(inputs)
        pygame.draw.rect(self.screen, TEAL if ready else (44, 70, 64), (493, 381, 294, 44), border_radius=10)
        self._text(prompt, 640, 391, 19, INK if ready else TEXT, bold=True, center=True)

    def _force_help(self, inputs: InputStatus) -> list[str]:
        if inputs.force.source.keyboard:
            return [
                self.label("F / J   按住蓄力，蓄滿後放開驅散對應幽靈", "F / J   Hold to charge, then release to banish matching ghosts."),
                self.label("Q / E   調整左手力量       U / O   調整右手力量", "Q / E   Left force down/up       U / O   Right force down/up"),
            ]
        return [
            self.label("左手／右手用力蓄力，蓄滿後放鬆驅散對應幽靈", "Flex a hand to charge, then relax to banish matching ghosts."),
            self.label(f"力量來源：{inputs.force.source.name}", f"Strength source: {inputs.force.source.name}"),
        ]

    def _blocked_prompt(self, inputs: InputStatus) -> str:
        if not inputs.connected:
            return self.label("等待訊號恢復", "Waiting for signal")
        if inputs.release_required:
            if inputs.force.source.keyboard:
                return self.label("先放開 F 與 J", "Release F and J")
            return self.label("先放鬆雙手", "Relax both hands")
        return self.label("切回遊戲視窗", "Return to the game window")

    def draw(self, snapshot: GameSnapshot, inputs: InputStatus, events: tuple[GameEvent, ...],
             *, help_open: bool = False, pause_reason: str = "", demo: bool = False):
        self.camera = snapshot.cart_pos
        self.pixels_per_unit = PIXELS_PER_UNIT + (MAX_FOG_PIXELS_PER_UNIT - PIXELS_PER_UNIT) * snapshot.fog
        # Restart and start can both arrive before the next draw.
        if snapshot.phase is GamePhase.WAITING or snapshot.elapsed < self._last_elapsed:
            self._effects.clear()
        self._last_elapsed = snapshot.elapsed
        self._effects = [effect for effect in self._effects if 0.0 <= snapshot.elapsed - effect.start < 0.66]
        self._effects.extend(Effect(event, snapshot.elapsed) for event in events
                             if event.kind in (EventKind.ATTACK, EventKind.BANISH, EventKind.POSSESSION))
        self.screen.set_clip(WORLD)
        tiles = list(self._floor_tiles())
        self._terrain(tiles)
        self._draw_track()
        self._world_effects(snapshot)
        self._draw_actors(snapshot)
        self._draw_fog(snapshot, tiles)
        self._world_callouts(snapshot)
        if snapshot.phase in (GamePhase.WAITING, GamePhase.RUNNING):
            self._panel(pygame.Rect(22, 479, 390, 38))
            for x, title, charge, remaining, color in (
                (36, self.label("加速", "Boost"), snapshot.boost_charge, snapshot.boost_remaining, AMBER),
                (227, self.label("護盾", "Shield"), snapshot.shield_charge, snapshot.shield_remaining, BLUE),
            ):
                key = "D" if x == 36 else "K"
                amount = f"  {remaining:.1f}s" if remaining else f"  {charge:.0%}" if charge else ""
                selected = (key == "K") == snapshot.high_fog_loadout
                accent = color if selected or charge or remaining else MUTED
                self._text(f"{key}  {title}{amount}", x, 488, 17, accent, bold=True)
        self._overlay(snapshot, inputs, help_open, pause_reason)
        self._header(snapshot, inputs, demo)
        self.screen.set_clip(None)
        self._hud(snapshot, inputs)
