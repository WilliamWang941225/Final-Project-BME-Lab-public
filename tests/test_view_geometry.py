"""Pure screen geometry of the off-screen Chaser marker."""

from math import atan2, cos, isclose, sin

import pygame
import pytest

from rail_escape.view import edge_marker


AREA = pygame.Rect(0, 54, 1280, 479)
INSET = 34
ORIGIN = (450, 301)


def test_no_marker_while_the_target_is_inside_the_area():
    assert edge_marker(ORIGIN, (900, 400), AREA, INSET) is None
    assert edge_marker(ORIGIN, ORIGIN, AREA, INSET) is None


@pytest.mark.parametrize("target, edge", [
    ((-300, 280), "left"),
    ((1700, 330), "right"),
    ((500, -200), "top"),
    ((420, 1100), "bottom"),
    ((-500, 1200), "bottom"),            # a far corner: whichever edge the ray meets first
])
def test_marker_sits_on_the_inset_edge_on_the_way_to_the_target(target, edge):
    box = AREA.inflate(-2 * INSET, -2 * INSET)
    x, y, angle = edge_marker(ORIGIN, target, AREA, INSET)
    side = {"left": (x, box.left), "right": (x, box.right), "top": (y, box.top), "bottom": (y, box.bottom)}[edge]
    assert isclose(*side, abs_tol=1e-6)
    assert box.left - 1e-6 <= x <= box.right + 1e-6 and box.top - 1e-6 <= y <= box.bottom + 1e-6
    # On the ray from the origin to the target ...
    ray = atan2(target[1] - ORIGIN[1], target[0] - ORIGIN[0])
    assert isclose(atan2(y - ORIGIN[1], x - ORIGIN[0]), ray, abs_tol=1e-9)
    # ... and pointing at the target.
    assert isclose(cos(angle), cos(ray), abs_tol=1e-9) and isclose(sin(angle), sin(ray), abs_tol=1e-9)


def test_marker_points_at_a_target_hidden_just_behind_the_top_bar():
    x, y, angle = edge_marker(ORIGIN, (200, 30), AREA, INSET)
    assert isclose(y, AREA.top + INSET)
    assert sin(angle) < 0          # upward, toward the target
