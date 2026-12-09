"""The focus calibration's red dot: vanishes, comes back on Space, hits / misses / false presses, the 80% rule."""

import subprocess
import sys
from pathlib import Path
from random import Random

import pytest

from rail_escape.dot_task import GAP, PASS_RATE, RESPONSE_WINDOW, TAIL, VANISHES, DotResult, DotTask


def play(task, delays, step=0.05):
    """Run the whole recording; answer the i-th vanish ``delays[i]`` s after it (None: never answer)."""
    t, i = 0.0, 0
    while t <= task.duration:
        now = task.start + t
        if task.hidden(now) and i < len(delays):
            delay = delays[i]
            if delay is None:
                break                                        # never answered: stays hidden to the end
            if now >= task.start + task.next_onset + delay:
                task.press(now)
                i += 1
        t = round(t + step, 6)
    return task.result(task.start + task.duration)


@pytest.mark.parametrize("seed", range(20))
def test_vanishes_follow_the_gap_and_stay_inside_the_recording(seed):
    task = DotTask(100.0, 20.0, Random(seed))
    play(task, [0.3] * VANISHES)
    onsets = [onset for onset, _ in task.answered]
    assert 1 <= len(onsets) <= VANISHES
    assert GAP[0] <= onsets[0] <= GAP[1]
    for (_, press), onset in zip(task.answered, onsets[1:]):
        assert GAP[0] - 1e-9 <= onset - press <= GAP[1] + 1e-9        # counted from the press that brought it back
    assert all(onset <= 20.0 - TAIL for onset in onsets)
    assert TAIL >= RESPONSE_WINDOW


def test_quick_answers_fit_all_six_vanishes_in_twenty_seconds():
    counts = [play(DotTask(0.0, 20.0, Random(seed)), [0.3] * VANISHES).vanishes for seed in range(20)]
    assert max(counts) == VANISHES and min(counts) >= 5


def test_the_dot_stays_hidden_until_space_and_comes_back_on_the_press():
    task = DotTask(0.0, 20.0, Random(1))
    onset = task.next_onset
    assert task.visible(onset - 0.01) and task.hidden(onset)
    assert task.hidden(onset + 5.0)                          # no press: still gone
    assert task.press(onset + 0.4)                           # hit
    assert task.visible(onset + 0.4)
    assert task.next_onset >= onset + 0.4 + GAP[0]


def test_late_answer_is_a_miss_and_still_brings_the_dot_back():
    task = DotTask(0.0, 20.0, Random(2))
    onset = task.next_onset
    assert not task.press(onset + RESPONSE_WINDOW + 0.2)     # late
    assert task.visible(onset + RESPONSE_WINDOW + 0.2)
    result = task.result(onset + RESPONSE_WINDOW + 0.3)
    assert (result.hits, result.misses, result.false_presses, result.vanishes) == (0, 1, 0, 1)


def test_press_window_edge_and_false_presses():
    task = DotTask(0.0, 20.0, Random(3))
    onset = task.next_onset
    assert not task.press(onset - 0.05)                      # dot still showing: false press
    assert task.press(onset + RESPONSE_WINDOW)               # last moment of the window: hit
    assert not task.press(onset + RESPONSE_WINDOW + 0.1)     # dot is back: false press
    result = task.result(onset + 1.2)
    assert (result.hits, result.misses, result.false_presses, result.vanishes) == (1, 0, 2, 1)


def test_five_of_six_passes_and_four_of_six_fails():
    passing = play(DotTask(0.0, 20.0, Random(4)), [1.5] + [0.3] * 5)
    failing = play(DotTask(0.0, 20.0, Random(4)), [1.5, 1.5] + [0.3] * 4)
    assert passing.vanishes == failing.vanishes == 6
    assert passing.rate == pytest.approx(5 / 6) and passing.passed
    assert failing.rate == pytest.approx(4 / 6) and not failing.passed


def test_false_presses_count_against_the_rate():
    task = DotTask(0.0, 20.0, Random(4))
    task.press(0.2)
    task.press(0.4)                                          # two presses before anything vanished
    result = play(task, [0.3] * VANISHES)
    assert result.hits == result.vanishes == 6
    assert result.rate == pytest.approx(6 / 8) and not result.passed


def test_a_vanish_still_hidden_at_the_end_is_a_miss():
    task = DotTask(0.0, 20.0, Random(5))
    result = play(task, [0.3, 0.3, None])
    assert (result.hits, result.misses, result.vanishes) == (2, 1, 3)
    assert task.hidden(20.0)
    assert not DotResult(0, 0, 0, 0).passed and PASS_RATE == 0.8


def test_dot_task_module_does_not_import_pygame():
    code = "import sys; import rail_escape.dot_task; assert 'pygame' not in sys.modules"
    project = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, "-B", "-c", code], cwd=project, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
