"""In-window calibration: EMG steps, the EEG UDP protocol and the EEG-side loop. No pygame needed."""

import json
import socket
import subprocess
import sys
import time
from pathlib import Path
from random import Random
from types import SimpleNamespace

import pytest

from rail_escape.calibration import (
    CUE_RELAX_END, PREPARE_SECONDS, SPACE_CONTINUE, SPACE_START, CalibrationFlow, EEGCalibrationTask,
    EMGCalibrationTask,
)
from rail_escape.dot_task import GAP
from rail_escape.signal_input import eeg_game_calibration as eeg
from rail_escape.signal_input.brain_receiver import BrainReceiver
from rail_escape.signal_input.emg_calibration import EMG_STEPS, flex_value, rest_value, step_value, weak_contrast


# ---- shared EMG helpers --------------------------------------------------------------

def test_emg_step_values_match_the_terminal_calibration():
    assert [(step.hand, step.kind) for step in EMG_STEPS] == [
        ("left", "rest"), ("left", "flex"), ("right", "rest"), ("right", "flex")]
    values = [0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0]
    assert rest_value(values) == 5.0
    assert flex_value(values) == pytest.approx(9.5)       # numpy.percentile(values, 95)
    assert step_value(EMG_STEPS[0], values) == 5.0
    assert step_value(EMG_STEPS[1], values) == pytest.approx(9.5)
    assert [step.short for step in EMG_STEPS] == [
        ("左手放鬆", "Left rest"), ("左手用力", "Left flex"), ("右手放鬆", "Right rest"), ("右手用力", "Right flex")]
    assert weak_contrast(2.0, 3.0) and not weak_contrast(2.0, 3.1)
    with pytest.raises(ValueError):
        flex_value([])


# ---- EMG task --------------------------------------------------------------------------

def emg_reader():
    channel = lambda: SimpleNamespace(raw=0.0, rest=0.0, mvc=1.0, level=0.0)
    return SimpleNamespace(left=channel(), right=channel(), connected=True)


def record_step(task, channel, values, start, *, accept=True):
    """Space at ``start``, the countdown, one raw value per 0.1 s until the step ends, then
    the step's result screen (REVIEW), which Space accepts unless ``accept`` is False."""
    task.confirm(start)
    for i, value in enumerate(values):
        channel.raw = value
        task.update(start + PREPARE_SECONDS + i * 0.1)
    end = start + PREPARE_SECONDS + (len(values) - 1) * 0.1
    assert task.state == task.REVIEW
    if accept:
        task.confirm(end)
    return end


REST = [0.10] * 31
FLEX = [0.5 + 0.01 * i for i in range(31)]


def test_emg_task_records_rest_and_flex_for_each_hand_then_shows_live_levels():
    reader = emg_reader()
    task = EMGCalibrationTask(reader, bands=(0.05, 0.3, 0.5, 0.7))
    now = 0.0
    for step in EMG_STEPS:
        channel = reader.left if step.hand == "left" else reader.right
        now = record_step(task, channel, REST if step.kind == "rest" else FLEX, now + 1)
    assert (reader.left.rest, reader.right.rest) == (pytest.approx(0.10), pytest.approx(0.10))
    assert reader.left.mvc == reader.right.mvc == pytest.approx(flex_value(FLEX))
    assert task.state == task.VERIFY and not task.done
    reader.left.level, reader.right.level = 0.4, 0.8
    screen = task.screen(now)
    assert screen.visual == "emg"
    assert [level for _, level in screen.bars] == [0.4, 0.8]
    assert screen.bands == (0.05, 0.3, 0.5, 0.7)
    assert screen.step == screen.steps == len(EMG_STEPS) + 1
    task.confirm(now)
    assert task.done


def test_emg_task_counts_down_before_recording_and_shows_progress():
    reader = emg_reader()
    task = EMGCalibrationTask(reader)
    assert task.screen(0.0).prompt == SPACE_START
    task.confirm(10.0)
    reader.left.raw = 99.0                      # still pressing Space with that hand: not recorded
    task.update(11.5)
    screen = task.screen(11.5)
    assert screen.countdown == pytest.approx(0.5) and screen.prompt is None and screen.progress is None
    reader.left.raw = 0.2
    task.update(12.0)
    task.update(13.5)
    assert task.screen(13.5).progress == pytest.approx(0.5)
    task.update(15.0)
    assert reader.left.rest == pytest.approx(0.2)
    screen = task.screen(15.0)                  # the rest step's result: its RMS, then Space
    assert task.index == 0 and task.state == task.REVIEW
    assert screen.readings == ((("放鬆 RMS", "Rest RMS"), pytest.approx(0.2)),)
    assert screen.prompt == SPACE_CONTINUE and not screen.warning and screen.message is None
    task.confirm(15.5)
    assert task.index == 1 and task.state == task.AWAIT


def test_emg_task_warns_about_weak_contrast_and_can_redo_the_step():
    reader = emg_reader()
    task = EMGCalibrationTask(reader)
    now = record_step(task, reader.left, REST, 0.0)
    now = record_step(task, reader.left, [0.12] * 31, now + 1, accept=False)
    screen = task.screen(now)
    assert task.state == task.REVIEW and screen.warning and screen.message is not None
    assert [value for _, value in screen.readings] == [pytest.approx(0.10), pytest.approx(0.12)]
    task.redo(now)
    assert (task.index, task.state) == (1, task.AWAIT)
    now = record_step(task, reader.left, [0.12] * 31, now + 1, accept=False)
    task.confirm(now)                            # keep the weak recording anyway
    assert (task.index, task.state) == (2, task.AWAIT)
    task.redo(now)                               # R in AWAIT measures the previous step again
    assert task.index == 1


def test_emg_task_shows_each_flex_result_with_its_rest_and_can_record_it_again():
    reader = emg_reader()
    task = EMGCalibrationTask(reader)
    now = record_step(task, reader.left, REST, 0.0)
    now = record_step(task, reader.left, FLEX, now + 1, accept=False)
    screen = task.screen(now)
    assert screen.lines == (("左手用力錄製完成", "Left flex recorded"),)
    assert screen.readings == ((("放鬆 RMS", "Rest RMS"), pytest.approx(0.10)),
                               (("用力 RMS", "Flex RMS"), pytest.approx(flex_value(FLEX))))
    assert not screen.warning and screen.message is None and screen.prompt == SPACE_CONTINUE
    task.redo(now)                               # R on the result: record this step again
    assert (task.index, task.state) == (1, task.AWAIT)
    now = record_step(task, reader.left, [0.9] * 31, now + 1, accept=False)
    assert task.screen(now).readings[1][1] == pytest.approx(0.9) == reader.left.mvc
    task.confirm(now)
    assert (task.index, task.state) == (2, task.AWAIT)


def test_emg_task_check_screen_lists_all_four_rms_values():
    reader = emg_reader()
    task = EMGCalibrationTask(reader)
    now = 0.0
    for step, values in zip(EMG_STEPS, (REST, FLEX, [0.2] * 31, [0.8] * 31)):
        now = record_step(task, reader.left if step.hand == "left" else reader.right, values, now + 1)
    screen = task.screen(now)
    assert task.state == task.VERIFY and not screen.warning
    zh, en = screen.message
    for text in (zh, en):
        assert all(value in text for value in ("0.10", f"{flex_value(FLEX):.2f}", "0.20", "0.80"))


def test_emg_task_resets_a_step_when_the_signal_drops():
    reader = emg_reader()
    task = EMGCalibrationTask(reader)
    task.confirm(0.0)
    task.update(2.5)
    reader.connected = False
    task.update(2.6)
    screen = task.screen(2.6)
    assert task.state == task.AWAIT and screen.warning and screen.prompt is None
    task.confirm(3.0)
    assert task.state == task.AWAIT              # cannot start without a signal
    reader.connected = True
    assert task.screen(3.0).prompt == SPACE_START


def test_emg_task_redo_all_from_the_check_screen():
    reader = emg_reader()
    task = EMGCalibrationTask(reader)
    now = 0.0
    for step in EMG_STEPS:
        channel = reader.left if step.hand == "left" else reader.right
        now = record_step(task, channel, REST if step.kind == "rest" else FLEX, now + 1)
    task.redo(now)
    assert (task.index, task.state, task.done) == (0, task.AWAIT, False)


# ---- BrainReceiver --------------------------------------------------------------------

@pytest.fixture
def link():
    receiver = BrainReceiver(port=0)
    peer = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    peer.bind(("127.0.0.1", 0))
    peer.settimeout(1.0)
    try:
        yield receiver, peer
    finally:
        receiver.close()
        peer.close()


def deliver(link, msg):
    """Send ``msg`` from the fake EEG program and wait until the receiver has read it."""
    receiver, peer = link
    count = receiver.n_received
    peer.sendto(json.dumps(msg).encode("utf-8"), receiver.sock.getsockname())
    end = time.monotonic() + 2.0
    while receiver.n_received == count:
        assert time.monotonic() < end, "packet not delivered"
        receiver.update()
        time.sleep(0.001)


def received(link, timeout=1.0):
    _, peer = link
    peer.settimeout(timeout)
    data, _ = peer.recvfrom(4096)
    return eeg.parse_command(data)


def nothing_received(link):
    with pytest.raises(socket.timeout):
        received(link, timeout=0.05)
    return True


PREDICTION = {"t": 1.0, "valid": True, "p_focus": 0.7, "state": "Focus"}


def test_receiver_keeps_calibration_status_apart_from_predictions(link):
    receiver, peer = link
    assert receiver.send({"cmd": "skip"}) is False          # no peer yet
    deliver(link, eeg.status_message(eeg.RELAX, eeg.WAITING, total=40))
    assert receiver.calibration["status"] == eeg.WAITING
    assert receiver.connected and not receiver.valid and receiver.state is None
    assert receiver.n_predictions == 0
    deliver(link, PREDICTION)
    assert (receiver.n_predictions, receiver.valid, receiver.state) == (1, True, "Focus")
    peer.sendto(b"[1, 2, 3]", receiver.sock.getsockname())   # not an object: ignored
    deliver(link, PREDICTION)
    assert (receiver.n_received, receiver.n_predictions) == (3, 2)
    assert receiver.send(eeg.command(eeg.CMD_SKIP))
    assert received(link) == {"cmd": "skip"}


@pytest.fixture
def task(link):
    receiver, _ = link
    return EEGCalibrationTask(receiver, receiver.sock.getsockname()[1], rng=Random(7))


def status(link, task, now, step, state, **fields):
    deliver(link, eeg.status_message(step, state, total=fields.pop("total", 20), **fields))
    task.update(now)
    return task.screen(now)


def synced(link, task, now=0.0, step=eeg.RELAX):
    """First contact with a program at relax/waiting: the restart is answered at once. Optionally move to focus (stage 2)."""
    status(link, task, now, eeg.RELAX, eeg.WAITING)
    assert received(link) == {"cmd": "restart"}
    if step == eeg.FOCUS:
        status(link, task, now, eeg.FOCUS, eeg.WAITING, stage=2)


def answer_dot(task, delays, step=0.05):
    """Through the whole recording, Space ``delays[i]`` s after the i-th vanish (sent through the task)."""
    dot, t, i = task._dot, 0.0, 0
    while t <= dot.duration and i < len(delays):
        now = dot.start + t
        if dot.hidden(now) and now >= dot.start + dot.next_onset + delays[i]:
            task.confirm(now)
            i += 1
        t = round(t + step, 6)


def record_focus(link, task, start, delays, *, space=True, stage=2, false_presses=0):
    """Space (unless already sent), a focus recording answering the vanishes after ``delays``
    (0.3 = hit, 1.5 = late, a miss), with ``false_presses`` presses before the first vanish, then the review."""
    if space:
        task.confirm(start)
        assert received(link) == {"cmd": "record", "step": "focus", "stage": stage}
    status(link, task, start + 0.1, eeg.FOCUS, eeg.RECORDING, stage=stage)
    dot = task._dot
    assert dot is not None and dot.start == start + 0.1 and dot.duration == 20
    for i in range(false_presses):
        task.confirm(dot.start + 0.1 * (i + 1))             # the dot is still showing (GAP[0] > 1 s)
    answer_dot(task, delays)
    end = dot.start + 20.2
    return status(link, task, end, eeg.FOCUS, eeg.REVIEW, done=20, stage=stage), end


def rate_text(task):
    return f"{round(task._result.rate * 100)}%"


def test_eeg_task_waits_for_the_program_and_shows_the_command(task):
    screen = task.screen(0.0)
    assert screen.warning and screen.prompt is None
    assert any(f"--udp 127.0.0.1:{task.port}" in line[1] for line in screen.lines)
    task.confirm(0.0)                                        # nothing to answer yet
    assert not task.done


def test_eeg_task_restarts_a_left_over_calibration_before_anything_else(link, task):
    # An earlier game window got as far as stage 3 (the second relax); this one must start at stage 1.
    screen = status(link, task, 0.0, eeg.RELAX, eeg.WAITING, stage=3)
    assert received(link) == {"cmd": "restart"}
    assert screen.prompt is None and "Syncing" in screen.lines[0][1]
    task.confirm(0.1)
    assert nothing_received(link)                            # Space waits for the sync
    task.update(1.2)
    assert received(link) == {"cmd": "restart"}              # resent until answered
    screen = status(link, task, 1.3, eeg.RELAX, eeg.WAITING)
    assert screen.prompt == SPACE_START and screen.visual == "eyes_closed"
    assert (screen.step, screen.steps) == (1, 4)
    task.update(3.0)
    assert nothing_received(link)


def test_eeg_task_round_trip_relax_focus_relax_focus_then_warm_up(link, task):
    synced(link, task)
    screen = task.screen(0.05)
    assert (screen.step, screen.steps) == (1, 4) and "1/4" in screen.lines[0][0]
    assert all("R  " not in hint[1] for hint in screen.hints)          # nothing to start over yet
    task.confirm(0.1)
    assert received(link) == {"cmd": "record", "step": "relax", "stage": 1}
    task.update(0.6)
    assert task.screen(0.6).prompt is None and nothing_received(link)   # "Starting…", not resent yet
    task.update(1.2)
    assert received(link) == {"cmd": "record", "step": "relax", "stage": 1}   # resent after 1 s
    screen = status(link, task, 1.3, eeg.RELAX, eeg.RECORDING, done=5)
    assert screen.progress == pytest.approx(0.25) and screen.visual == "eyes_closed"
    task.update(3.0)
    assert nothing_received(link) and task.pop_cues() == []

    # Stage 2: the first focus; one vanish answered late (a miss) still passes.
    screen = status(link, task, 21.5, eeg.FOCUS, eeg.WAITING, stage=2)
    assert task.pop_cues() == [CUE_RELAX_END]                           # the beep: open your eyes
    assert task.pop_cues() == []
    assert screen.visual == "dot" and screen.prompt == SPACE_START and screen.step == 2
    screen, end = record_focus(link, task, 22.0, [1.5] + [0.3] * 5)
    assert task._result.passed and task._result.misses == 1
    assert received(link) == {"cmd": "accept", "stage": 2}              # on to stage 3, not a fit yet
    assert rate_text(task) in screen.lines[0][0] and screen.lines[-1][1] == "On to the next stage…"

    # Stage 3: the second relax.
    screen = status(link, task, end + 0.2, eeg.RELAX, eeg.WAITING, stage=3)
    assert nothing_received(link)                                       # the accept was answered
    assert screen.step == 3 and screen.visual == "eyes_closed" and screen.prompt == SPACE_START
    assert ("R  從第 1 段重錄", "R  Start over from stage 1") in screen.hints
    task.confirm(end + 0.3)
    assert received(link) == {"cmd": "record", "step": "relax", "stage": 3}
    status(link, task, end + 0.4, eeg.RELAX, eeg.RECORDING, done=1, stage=3)

    # Stage 4: the second focus, then the personal model.
    screen = status(link, task, end + 20.5, eeg.FOCUS, eeg.WAITING, stage=4)
    assert task.pop_cues() == [CUE_RELAX_END] and screen.step == 4
    screen, end = record_focus(link, task, end + 21.0, [0.3] * 6, stage=4)
    assert received(link) == {"cmd": "accept", "stage": 4}
    assert screen.lines[-1][1] == "Building your personal model…"
    status(link, task, end + 0.2, eeg.FOCUS, eeg.FITTING, stage=4)
    status(link, task, end + 0.5, eeg.FOCUS, eeg.DONE, stage=4)
    assert not task.done                                     # warm-up: wait for the new model
    assert task.screen(end + 0.5).step == 4
    deliver(link, {**PREDICTION, "valid": False})
    task.update(end + 1.0)
    assert not task.done
    deliver(link, PREDICTION)
    task.update(end + 2.0)
    assert task.done


def test_eeg_task_red_dot_stays_hidden_until_space_brings_it_back(link, task):
    synced(link, task, step=eeg.FOCUS)
    task.confirm(1.0)
    assert received(link) == {"cmd": "record", "step": "focus", "stage": 2}
    status(link, task, 1.1, eeg.FOCUS, eeg.RECORDING, stage=2)
    dot = task._dot
    vanish = dot.start + dot.next_onset
    assert GAP[0] <= dot.next_onset <= GAP[1]
    assert task.screen(vanish - 0.01).dot_visible
    assert not task.screen(vanish).dot_visible
    assert not task.screen(vanish + 4.0).dot_visible         # no press: still gone
    task.confirm(vanish + 4.0)                               # late, so a miss, but it comes back
    assert task.screen(vanish + 4.0).dot_visible
    assert task._dot.result(vanish + 4.0).misses == 1


def test_eeg_task_low_hit_rate_records_only_that_focus_stage_again(link, task):
    synced(link, task, step=eeg.FOCUS)
    screen, end = record_focus(link, task, 1.0, [1.5, 1.5] + [0.3] * 4)            # two late answers
    assert not task._result.passed and nothing_received(link)                       # no accept
    assert screen.warning and screen.prompt == ("Space  重測專注", "Space  Retest focus")
    assert rate_text(task) in screen.lines[0][0] and screen.step == 2
    task.confirm(end + 0.1)
    assert received(link) == {"cmd": "record", "step": "focus", "stage": 2}
    screen = status(link, task, end + 0.2, eeg.FOCUS, eeg.REVIEW, stage=2)          # the old review: not scored again
    assert screen.message == ("開始中…", "Starting…") and task._result is None
    task.confirm(end + 0.25)
    assert nothing_received(link)                                                    # Space does not send it twice
    screen, _ = record_focus(link, task, end + 0.3, [0.3] * 6, space=False)
    assert received(link) == {"cmd": "accept", "stage": 2}


def test_eeg_task_false_presses_can_fail_the_focus_stage(link, task):
    synced(link, task, step=eeg.FOCUS)
    screen, _ = record_focus(link, task, 1.0, [0.3] * 6, false_presses=2)          # every vanish answered
    result = task._result
    assert result.false_presses == 2 and result.hits == result.vanishes and not result.passed
    assert screen.warning and rate_text(task) in screen.lines[0][0] and nothing_received(link)


def test_eeg_task_skip_uses_the_general_model(link, task):
    synced(link, task)
    task.skip(0.1)
    assert received(link) == {"cmd": "skip"}
    status(link, task, 0.2, eeg.RELAX, eeg.DONE, message="skipped")
    deliver(link, PREDICTION)
    task.update(0.3)
    assert task.done


def test_eeg_task_failed_fit_restarts_and_offers_space_again(link, task):
    synced(link, task)
    screen = status(link, task, 0.5, eeg.RELAX, eeg.FAILED, message="too few windows")
    assert screen.warning and screen.message == ("too few windows", "too few windows")
    task.confirm(0.6)
    assert received(link) == {"cmd": "restart"}
    screen = status(link, task, 0.7, eeg.RELAX, eeg.WAITING)
    assert screen.prompt == SPACE_START                      # the restart was answered
    task.update(2.0)
    assert nothing_received(link)


def test_eeg_task_redo_from_focus_restarts_at_relax(link, task):
    synced(link, task, step=eeg.FOCUS)
    task.redo(0.1)
    assert received(link) == {"cmd": "restart"}
    screen = status(link, task, 0.5, eeg.RELAX, eeg.WAITING)
    assert screen.prompt == SPACE_START and screen.visual == "eyes_closed"


def test_eeg_task_detects_a_program_without_game_calibration(link, task):
    deliver(link, PREDICTION)
    task.update(0.0)
    assert received(link) == {"cmd": "restart"}              # first contact: always ask for a restart
    assert "Syncing" in task.screen(0.0).lines[0][1]
    for _ in range(2):
        deliver(link, PREDICTION)
    task.update(0.5)
    assert "Syncing" in task.screen(0.5).lines[0][1]         # not yet: a --game-calibrate program answers first
    deliver(link, PREDICTION)
    task.update(0.9)
    screen = task.screen(0.9)
    assert any("--game-calibrate" in line[1] for line in screen.lines)
    task.confirm(1.0)
    assert task.done


def test_eeg_task_counts_legacy_predictions_only_after_its_restart(link, task):
    receiver, _ = link
    for _ in range(5):                                       # e.g. read by the HUD during EMG calibration
        deliver(link, PREDICTION)
    task.update(0.0)
    assert received(link) == {"cmd": "restart"} and not task._legacy
    status(link, task, 0.1, eeg.RELAX, eeg.WAITING)          # a --game-calibrate program in its prediction loop
    assert task.screen(0.1).prompt == SPACE_START


def test_eeg_task_restart_asks_the_running_program_to_recalibrate(link, task):
    synced(link, task)
    status(link, task, 0.5, eeg.FOCUS, eeg.DONE)
    deliver(link, PREDICTION)
    task.update(0.6)
    assert task.done
    task.restart()
    assert received(link) == {"cmd": "restart"}
    assert not task.done and "Syncing" in task.screen(0.7).lines[0][1]
    task.update(1.0)
    task.update(2.1)
    assert received(link) == {"cmd": "restart"}              # resent until answered
    screen = status(link, task, 2.2, eeg.RELAX, eeg.WAITING)
    assert screen.prompt == SPACE_START


# ---- flow ------------------------------------------------------------------------------

def test_flow_runs_tasks_in_order_and_numbers_the_parts():
    first, second = EMGCalibrationTask(emg_reader()), EMGCalibrationTask(emg_reader())
    flow = CalibrationFlow([first, None, second])
    assert flow.available and flow.active
    assert (flow.screen(0.0).part, flow.screen(0.0).parts) == (1, 2)
    first.done = True
    flow.update(0.0)
    assert flow.screen(0.0).part == 2
    second.done = True
    flow.update(0.0)
    assert not flow.active and flow.screen(0.0) is None
    flow.restart()
    assert flow.active and flow.screen(0.0).part == 1 and not first.done


def test_flow_collects_sound_cues_from_tasks_that_have_them():
    class Beeping(EMGCalibrationTask):
        def pop_cues(self):
            return ["end"]

    flow = CalibrationFlow([EMGCalibrationTask(emg_reader()), Beeping(emg_reader())])
    assert flow.pop_cues() == ["end"]


# ---- EEG program side ------------------------------------------------------------------

try:
    import numpy as np
except ImportError:          # the EEG-side loop needs numpy; the game side does not
    np = None
needs_numpy = pytest.mark.skipif(np is None, reason="numpy is not installed")


class ScriptedGame:
    """A fake UDP socket for run_game_calibration that answers status packets like the game does."""

    def __init__(self, *, skip=False, retests=0):
        self.inbox, self.sent = [], []
        self.asked = set()
        self.skip = skip
        self.retests = retests          # focus reviews to fail (low hit rate) before answering "accept"
        self.reviewing = False

    def recvfrom(self, size):
        if not self.inbox:
            raise BlockingIOError
        return self.inbox.pop(0), ("127.0.0.1", 9000)

    def sendto(self, data, addr):
        msg = json.loads(data)
        self.sent.append(msg)
        state, step, stage = msg["status"], msg["step"], msg["stage"]
        if state == eeg.WAITING and self.skip:
            self.inbox.append(eeg.encode(eeg.command(eeg.CMD_SKIP)))
        elif state == eeg.FAILED:
            self.asked.clear()                                  # after the restart, record every stage again
            self.inbox.append(eeg.encode(eeg.command(eeg.CMD_RESTART)))
        elif state == eeg.WAITING and stage not in self.asked:
            self.asked.add(stage)
            self.inbox.append(b"not json")                      # ignored
            self.inbox.append(eeg.encode(eeg.command(eeg.CMD_RECORD, step, stage)))
        elif state == eeg.REVIEW and not self.reviewing:        # answer each review once
            if self.retests:
                self.retests -= 1
                self.inbox.append(eeg.encode(eeg.command(eeg.CMD_RECORD, eeg.FOCUS, stage)))
            else:
                self.inbox.append(eeg.encode(eeg.command(eeg.CMD_ACCEPT, stage=stage)))
        self.reviewing = state == eeg.REVIEW

    def states(self):
        return [(msg["stage"], msg["step"], msg["status"]) for msg in self.sent]

    def entered(self, status):
        """Stages in the order they entered ``status`` (a run of repeated packets counts once)."""
        states = self.states()
        return [stage for i, (stage, _, state) in enumerate(states)
                if state == status and (i == 0 or states[i - 1] != states[i])]


class FakeSource:
    """10 samples per read, numbered so the recordings can be checked."""

    def __init__(self, limit=10_000):
        self.counter = 0
        self.clears = 0
        self.limit = limit

    def read(self):
        if self.counter >= self.limit:
            return None
        chunk = np.arange(self.counter, self.counter + 10, dtype=float)
        self.counter += 10
        return chunk

    def clear(self):
        self.clears += 1


class FakeEngine:
    fs = 100

    def __init__(self, fail_first=False):
        self.calls = []
        self.fail = fail_first
        self.resets = 0
        self.personal = "model from an earlier calibration"

    def calibrate(self, relax, focus):
        self.calls.append((relax, focus))
        if self.fail:
            self.fail = False
            raise ValueError("too few windows")
        return 7

    def reset(self):
        self.resets += 1


def run_loop(game, engine, source=None, seconds=1.0):
    ticks = iter(range(100_000))
    return eeg.run_game_calibration(source or FakeSource(), engine, game, ("127.0.0.1", 9000), seconds,
                                    clock=lambda: next(ticks), sleep=lambda _: None, log=lambda *_: None)


@needs_numpy
def test_game_calibration_records_relax_focus_relax_focus_and_fits_both_segments_of_each():
    game, engine = ScriptedGame(), FakeEngine()
    assert run_loop(game, engine) is True
    (relax, focus), = engine.calls
    assert len(relax) == len(focus) == 2 and all(len(seg) == 100 for seg in (*relax, *focus))
    order = [relax[0], focus[0], relax[1], focus[1]]           # recorded in this order
    assert all(a[-1] < b[0] for a, b in zip(order, order[1:]))
    assert all(np.all(np.diff(seg) == 1) for seg in order)
    assert game.entered(eeg.RECORDING) == [1, 2, 3, 4]
    recorded = {(stage, step) for stage, step, state in game.states() if state == eeg.RECORDING}
    assert recorded == {(1, eeg.RELAX), (2, eeg.FOCUS), (3, eeg.RELAX), (4, eeg.FOCUS)}
    assert game.entered(eeg.REVIEW) == [2, 4]                  # each focus waits for the game's verdict
    assert game.entered(eeg.FITTING) == [4]                    # the first focus moves on; only the last fits
    assert game.states()[-1] == (4, eeg.FOCUS, eeg.DONE)
    assert all(msg["stages"] == eeg.STAGES == 4 for msg in game.sent)
    assert engine.resets == 1
    for stage in range(1, 5):
        done = [msg["done"] for msg in game.sent if (msg["stage"], msg["status"]) == (stage, eeg.RECORDING)]
        assert done and done == sorted(done) and 0 < done[0] and done[-1] <= 1.0


@needs_numpy
def test_game_calibration_retest_records_only_that_focus_stage_again():
    game, engine, source = ScriptedGame(retests=1), FakeEngine(), FakeSource()
    assert run_loop(game, engine, source) is True
    (relax, focus), = engine.calls
    assert focus[0][0] > relax[0][-1] + 100                 # the first stage-2 recording (100 samples) was dropped
    assert relax[0][-1] < focus[0][0] < relax[1][0] < focus[1][0]
    assert game.entered(eeg.RECORDING) == [1, 2, 2, 3, 4]    # relax was not recorded again
    assert game.entered(eeg.REVIEW) == [2, 2, 4]


@needs_numpy
def test_game_calibration_ignores_a_command_meant_for_another_stage():
    class LateResend(ScriptedGame):
        """At the stage-2 review a stale "record focus" for stage 4 arrives before the accept."""

        def sendto(self, data, addr):
            msg = json.loads(data)
            if (msg["stage"], msg["status"]) == (2, eeg.REVIEW) and not self.reviewing:
                self.inbox.append(eeg.encode(eeg.command(eeg.CMD_RECORD, eeg.FOCUS, 4)))
            super().sendto(data, addr)

    game, engine = LateResend(), FakeEngine()
    assert run_loop(game, engine) is True
    assert game.entered(eeg.RECORDING) == [1, 2, 3, 4]      # stage 2 was not recorded again


@needs_numpy
def test_game_calibration_skip_returns_false_and_drops_an_old_personal_model():
    game, engine = ScriptedGame(skip=True), FakeEngine()
    assert run_loop(game, engine) is False
    assert game.sent[-1]["status"] == eeg.DONE and game.sent[-1]["message"] == "skipped"
    assert engine.calls == [] and engine.personal is None


@needs_numpy
def test_game_calibration_reports_a_failed_fit_and_records_again_after_restart():
    game, engine = ScriptedGame(), FakeEngine(fail_first=True)
    assert run_loop(game, engine) is True
    failed = [msg for msg in game.sent if msg["status"] == eeg.FAILED]
    assert failed and failed[0]["message"] == "too few windows"
    assert (failed[0]["step"], failed[0]["stage"]) == (eeg.RELAX, 1)
    assert len(engine.calls) == 2
    assert game.entered(eeg.RECORDING) == [1, 2, 3, 4, 1, 2, 3, 4]   # every stage recorded again


@needs_numpy
def test_game_calibration_stream_end_raises():
    with pytest.raises(RuntimeError):
        run_loop(ScriptedGame(), FakeEngine(), FakeSource(limit=50))


def test_command_parser_rejects_malformed_commands():
    assert eeg.parse_command(b'{"cmd": "record", "step": "relax"}') == {"cmd": "record", "step": "relax"}
    assert eeg.parse_command(b'{"cmd": "record", "step": "focus", "stage": 4}') == eeg.command(eeg.CMD_RECORD, eeg.FOCUS, 4)
    assert eeg.parse_command(b'{"cmd": "accept", "stage": 2}') == {"cmd": "accept", "stage": 2}
    for data in (b'{"cmd": "record"}', b'{"cmd": "record", "step": "sleep"}', b'{"cmd": "dance"}',
                 b'{"cmd": "fit"}', b'{"cmd": "accept", "stage": 0}', b'{"cmd": "accept", "stage": 5}',
                 b'{"cmd": "accept", "stage": "2"}', b'{"cmd": "accept", "stage": true}',
                 b"[1]", b"\xff", b"nope"):
        assert eeg.parse_command(data) is None


def test_calibration_module_does_not_import_pygame():
    code = ("import sys; import rail_escape.calibration; "
            "assert 'pygame' not in sys.modules, 'pygame imported'")
    project = Path(__file__).resolve().parents[1]
    result = subprocess.run([sys.executable, "-B", "-c", code], cwd=project, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
