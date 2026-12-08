"""The focus calibration's dot: dim schedule, brightness, hits, false presses and the 80% pass rule."""

import subprocess
import sys
from pathlib import Path
from random import Random

import pytest

from rail_escape.dot_task import (
    DIM_STEP, DIM_STEPS, LEAD, MIN_GAP, PASS_RATE, RESPONSE_WINDOW, DotResult, DotTask, schedule,
)


@pytest.mark.parametrize("seed", range(20))
def test_six_dims_inside_the_recording_and_far_enough_apart(seed):
    onsets = schedule(20.0, Random(seed))
    assert len(onsets) == DIM_STEPS == 6
    assert LEAD <= onsets[0] and onsets[-1] <= 20.0 - LEAD
    assert all(b - a >= MIN_GAP - 1e-9 for a, b in zip(onsets, onsets[1:]))
    assert MIN_GAP >= RESPONSE_WINDOW


def test_short_recordings_get_fewer_dims():
    assert len(schedule(8.0, Random(0))) == 2
    assert schedule(3.0, Random(0)) == ()


def test_brightness_only_ever_drops_one_step_per_dim():
    task = DotTask(100.0, 20.0, Random(1))
    levels = [task.brightness(100.0 + t / 10) for t in range(0, 201)]
    assert levels[0] == 1.0
    assert all(b <= a for a, b in zip(levels, levels[1:]))
    assert levels[-1] == pytest.approx(1.0 - DIM_STEP * 6)
    first = task.onsets[0]
    assert task.brightness(100.0 + first - 0.01) == 1.0
    assert task.brightness(100.0 + first) == pytest.approx(1.0 - DIM_STEP)


def test_press_window_edges_and_one_hit_per_dim():
    task = DotTask(0.0, 20.0, Random(2))
    first = task.onsets[0]
    assert not task.press(first - 0.05)                    # before the dim: false press
    assert task.press(first + RESPONSE_WINDOW)             # last moment of the window: hit
    assert not task.press(first + 0.5)                     # this dim was already answered
    result = task.result(20.0)
    assert (result.hits, result.misses, result.false_presses, result.dims) == (1, 5, 2, 6)


def press_all(task, skip=0, extra=0):
    for onset in task.onsets[skip:]:
        task.press(task.start + onset + 0.4)
    for i in range(extra):
        task.press(task.start + task.onsets[0] - 1.0 + 0.01 * i)


def test_five_of_six_passes_and_four_of_six_fails():
    passing, failing = DotTask(0.0, 20.0, Random(3)), DotTask(0.0, 20.0, Random(3))
    press_all(passing, skip=1)
    press_all(failing, skip=2)
    assert passing.result(20.0).rate == pytest.approx(5 / 6) and passing.result(20.0).passed
    assert failing.result(20.0).rate == pytest.approx(4 / 6) and not failing.result(20.0).passed


def test_false_presses_count_against_the_rate():
    task = DotTask(0.0, 20.0, Random(4))
    press_all(task, extra=2)                                # 6 hits but 2 extra presses: 6 / 8
    result = task.result(20.0)
    assert result.rate == pytest.approx(6 / 8) and not result.passed


def test_dims_after_an_early_end_are_not_counted():
    task = DotTask(0.0, 20.0, Random(5))
    end = task.onsets[3] + RESPONSE_WINDOW + 0.1
    press_all(task)
    assert task.result(end).dims == 4 and task.result(end).rate == 1.0
    assert not DotResult(0, 0, 0, 0).passed and PASS_RATE == 0.8


def test_dot_task_module_does_not_import_pygame():
    code = "import sys; import rail_escape.dot_task; assert 'pygame' not in sys.modules"
    project = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, "-B", "-c", code], cwd=project, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
