"""In-window calibration that runs before play: EMG rest/flex, then EEG relax/focus.

Sources that need calibration expose ``calibration_task(bands=...)``; keyboard
sources do not, so keyboard play (and ``--demo``) skips this screen. The app
drives the flow with its own clock and keys (Space confirm, R redo, S skip) and
the view draws ``CalibrationScreen``. This module must not import pygame.
"""

from dataclasses import dataclass, replace

from .signal_input import eeg_game_calibration as eeg
from .signal_input.emg_calibration import EMG_STEPS, step_value, weak_contrast

Text = tuple[str, str]   # (zh, en)

PREPARE_SECONDS = 2.0    # countdown between Space and an EMG recording
STROOP_PERIOD = 1.5      # seconds per Stroop word during the EEG focus recording
RESEND_AFTER = 1.0       # resend an unanswered EEG command after this many seconds
LEGACY_PREDICTIONS = 3   # predictions without calibration packets: the EEG program calibrated elsewhere

SPACE_START: Text = ("Space  開始", "Space  Start")
SPACE_CONTINUE: Text = ("Space  繼續", "Space  Continue")


@dataclass(frozen=True, slots=True)
class CalibrationScreen:
    """Everything the view draws for one calibration frame."""

    title: Text
    step: int
    steps: int
    lines: tuple[Text, ...]
    prompt: Text | None = None             # the Space action; None while recording or waiting
    hints: tuple[Text, ...] = ()
    message: Text | None = None
    warning: bool = False
    progress: float | None = None          # recording progress 0-1
    countdown: float | None = None         # seconds until recording starts
    visual: str = ""                       # "", "fixation", "stroop" or "emg"
    stimulus: int = 0                      # Stroop word index
    bars: tuple[tuple[Text, float], ...] = ()
    bands: tuple[float, ...] = ()
    part: int = 1
    parts: int = 1


class EMGCalibrationTask:
    """Four 3 s recordings (left rest, left flex, right rest, right flex), then a live check."""

    title: Text = ("肌電校正", "EMG calibration")
    AWAIT, PREPARE, RECORD, REVIEW, VERIFY = "await", "prepare", "record", "review", "verify"

    def __init__(self, reader, bands=()):
        self.reader = reader
        self.bands = tuple(bands)
        self.restart()

    def restart(self):
        self.done = False
        self.index = 0
        self.state = self.AWAIT
        self.message: Text | None = None
        self._prepare_at = 0.0
        self._values: list[float] = []

    @property
    def step(self):
        return EMG_STEPS[self.index] if self.index < len(EMG_STEPS) else None

    def _channel(self, step):
        return self.reader.left if step.hand == "left" else self.reader.right

    def confirm(self, now: float):
        if self.state == self.AWAIT and self.reader.connected:
            self.state, self.message, self._prepare_at = self.PREPARE, None, now
        elif self.state == self.REVIEW:
            self._next_step()
        elif self.state == self.VERIFY:
            self.done = True

    def redo(self, now: float):
        if self.state == self.VERIFY:
            self.restart()
        elif self.state == self.AWAIT and self.index > 0:
            self.index -= 1                                  # measure the previous step again
            self.message = None
        elif self.state in (self.PREPARE, self.RECORD, self.REVIEW):
            self.state, self.message = self.AWAIT, None

    def skip(self, now: float):
        pass

    def update(self, now: float):
        if self.state in (self.PREPARE, self.RECORD) and not self.reader.connected:
            self.state = self.AWAIT
            self.message = ("訊號中斷，請重新開始這一步", "Signal lost: start this step again")
            return
        if self.state == self.PREPARE and now >= self._prepare_at + PREPARE_SECONDS:
            self.state, self._values = self.RECORD, []
        if self.state == self.RECORD:
            step = self.step
            self._values.append(float(self._channel(step).raw))
            if now >= self._prepare_at + PREPARE_SECONDS + step.seconds:
                self._finish(step)

    def _finish(self, step):
        channel = self._channel(step)
        value = step_value(step, self._values)
        if step.kind == "rest":
            channel.rest = value
            self._next_step()
            return
        channel.mvc = value
        if weak_contrast(channel.rest, channel.mvc):
            self.state = self.REVIEW
            self.message = ("用力與放鬆差距太小：請檢查電極接觸或增益", "Flex and rest are too close: check the electrodes or gain")
        else:
            self._next_step()

    def _next_step(self):
        self.index += 1
        self.state = self.AWAIT if self.index < len(EMG_STEPS) else self.VERIFY
        self.message = None

    def screen(self, now: float) -> CalibrationScreen:
        steps = len(EMG_STEPS) + 1
        if self.state == self.VERIFY:
            bars = ((("左手", "Left"), self.reader.left.level), (("右手", "Right"), self.reader.right.level))
            return CalibrationScreen(
                ("確認力量", "Check your strength"), steps, steps,
                (("試著出力：放鬆時接近 0、全力時接近滿格。", "Try it: rest should read near 0 and a full squeeze near full."),
                 ("刻度是武器的力量等級，確認每一級都能達到。", "The marks are the weapon's strength levels; check you can reach each one.")),
                ("Space  完成", "Space  Done"), (("R  全部重做", "R  Redo all"),),
                visual="emg", bars=bars, bands=self.bands,
            )
        step = self.step
        number = self.index + 1
        lines = ((step.zh, step.en),)
        if self.state == self.AWAIT:
            hints = (("R  重錄上一步", "R  Redo previous step"),) if self.index else ()
            if not self.reader.connected:
                return CalibrationScreen(self.title, number, steps, lines, None, hints,
                                         ("等待 EMG 訊號…", "Waiting for the EMG signal…"), True)
            detail = (f"按 Space 後先準備 {PREPARE_SECONDS:g} 秒，再錄 {step.seconds:g} 秒。",
                      f"After Space you get {PREPARE_SECONDS:g} s to get ready, then {step.seconds:g} s are recorded.")
            return CalibrationScreen(self.title, number, steps, (*lines, detail), SPACE_START, hints,
                                     self.message, self.message is not None)
        if self.state == self.PREPARE:
            remaining = max(0.0, self._prepare_at + PREPARE_SECONDS - now)
            return CalibrationScreen(self.title, number, steps, lines, countdown=remaining)
        if self.state == self.RECORD:
            progress = (now - self._prepare_at - PREPARE_SECONDS) / step.seconds
            return CalibrationScreen(self.title, number, steps, lines, progress=max(0.0, min(1.0, progress)))
        return CalibrationScreen(self.title, number, steps, lines, SPACE_CONTINUE,
                                 (("R  重錄這一步", "R  Redo this step"),), self.message, True)


def _answered(msg: dict, status: dict | None) -> bool:
    """Whether the EEG program's latest status shows that it acted on ``msg``."""
    if status is None:
        return False
    state, step = status.get("status"), status.get("step")
    if state not in (eeg.WAITING, eeg.FAILED):
        return True                                  # recording, fitting or done: it moved on
    if msg["cmd"] == eeg.CMD_RECORD:
        return state != eeg.WAITING or step != msg.get("step")
    if msg["cmd"] == eeg.CMD_RESTART:
        return state == eeg.WAITING and step == eeg.RELAX
    return False                                     # skip: answered by "done"


class EEGCalibrationTask:
    """Drives ``realtime_focus.py --game-calibrate`` over the brain source's UDP link."""

    title: Text = ("腦波校正", "EEG calibration")

    def __init__(self, receiver, port: int):
        self.receiver = receiver
        self.port = port
        self._reset()

    def _reset(self):
        self.done = False
        self._legacy = False
        self._sent: tuple[dict, float] | None = None
        self._prediction_floor = self.receiver.n_predictions
        self._done_floor: int | None = None

    def restart(self):
        """Recalibrate (key C): ask a running EEG program to start over."""
        self.receiver.update()
        self.receiver.calibration = None
        self.receiver.send(eeg.command(eeg.CMD_RESTART))
        self._reset()

    @property
    def _status(self) -> dict | None:
        return self.receiver.calibration

    def _send(self, msg: dict, now: float):
        self.receiver.send(msg)
        self._sent = (msg, now)

    def confirm(self, now: float):
        status = self._status
        if self._legacy:
            self.done = True
        elif status is None:
            return
        elif status.get("status") == eeg.WAITING:
            self._send(eeg.command(eeg.CMD_RECORD, status.get("step")), now)
        elif status.get("status") == eeg.FAILED:
            self._send(eeg.command(eeg.CMD_RESTART), now)

    def redo(self, now: float):
        status = self._status
        if status is not None and status.get("status") in (eeg.WAITING, eeg.FAILED):
            self._send(eeg.command(eeg.CMD_RESTART), now)

    def skip(self, now: float):
        status = self._status
        if status is not None and status.get("status") in (eeg.WAITING, eeg.FAILED):
            self._send(eeg.command(eeg.CMD_SKIP), now)

    def update(self, now: float):
        receiver = self.receiver
        receiver.update()
        status = self._status
        if status is not None and status.get("status") == eeg.DONE and self._done_floor is None:
            self._done_floor = receiver.n_predictions
        if self._done_floor is not None:
            # Warm-up: wait for the first valid prediction from the new model.
            if receiver.n_predictions > self._done_floor and receiver.valid and receiver.connected:
                self.done = True
            return
        if status is None and receiver.n_predictions - self._prediction_floor >= LEGACY_PREDICTIONS:
            self._legacy = True
        if self._sent is not None:
            msg, sent_at = self._sent
            if _answered(msg, status):
                self._sent = None
            elif now - sent_at >= RESEND_AFTER:
                self._send(msg, now)

    def screen(self, now: float) -> CalibrationScreen:
        status = self._status
        title = self.title
        if self._done_floor is not None:
            return CalibrationScreen(title, 2, 2, (("腦波暖機中，第一筆判斷約需 5 秒…", "Warming up: the first reading takes about 5 s…"),))
        if self._legacy:
            return CalibrationScreen(
                title, 1, 1,
                (("腦波程式已在輸出判斷結果，沒有使用遊戲內校正。", "The EEG program is already sending readings without in-game calibration."),
                 ("要在這裡校正，請用 --game-calibrate 40 重新啟動它。", "To calibrate here, restart it with --game-calibrate 40.")),
                SPACE_CONTINUE,
            )
        if status is None or not self.receiver.connected:
            command = f"realtime_focus.py … --game-calibrate 40 --udp 127.0.0.1:{self.port}"
            return CalibrationScreen(
                title, 1, 2,
                (("等待腦波程式…請在另一個終端機執行：", "Waiting for the EEG program. Run this in another terminal:"),
                 (command, command)),
                message=("尚未收到腦波資料", "No EEG data yet"), warning=True,
            )
        state, step = status.get("status"), status.get("step")
        total = float(status.get("total") or 0.0)
        done = float(status.get("done") or 0.0)
        number = 2 if step == eeg.FOCUS else 1
        focus = step == eeg.FOCUS
        visual = "stroop" if focus else "fixation"
        stimulus = int(now / STROOP_PERIOD)
        instruction = (("專注：心中默念每個字的「顏色」，不是字本身。", "Focus: silently name each word's INK colour, not the word.")
                       if focus else
                       ("放鬆：看著中央的點，保持不動、不要說話。", "Relax: look at the dot; stay still and quiet."))
        skip = ("S  略過（使用群體模型）", "S  Skip (use the general model)")
        if state == eeg.WAITING:
            waiting = self._sent is not None
            detail = (f"按 Space 開始錄 {total:g} 秒。", f"Press Space to record {total:g} s.")
            hints = ((("R  從放鬆重錄", "R  Redo from relax"),) if focus else ()) + (skip,)
            return CalibrationScreen(title, number, 2, (instruction, detail), None if waiting else SPACE_START, hints,
                                     ("開始中…", "Starting…") if waiting else None, visual=visual, stimulus=stimulus)
        if state == eeg.RECORDING:
            progress = done / total if total else 0.0
            return CalibrationScreen(title, number, 2, (instruction,), progress=min(1.0, progress),
                                     visual=visual, stimulus=stimulus)
        if state == eeg.FITTING:
            return CalibrationScreen(title, 2, 2, (("建立個人模型中…", "Building your personal model…"),))
        if state == eeg.FAILED:
            reason = status.get("message") or ""
            return CalibrationScreen(title, number, 2, (("校正失敗，請重新錄製。", "Calibration failed; please record again."),),
                                     ("Space  重新校正", "Space  Recalibrate"), (skip,), (reason, reason), True)
        return CalibrationScreen(title, 2, 2, (("校正完成。", "Calibration finished."),))


class CalibrationFlow:
    """The calibration tasks of the active sources, run in order before the game."""

    def __init__(self, tasks):
        self.tasks = [task for task in tasks if task is not None]
        self.index = 0

    @classmethod
    def from_sources(cls, *sources, bands=()):
        tasks = []
        for source in sources:
            make = getattr(source, "calibration_task", None)
            if make is not None:
                tasks.append(make(bands=bands))
        return cls(tasks)

    @property
    def available(self) -> bool:
        return bool(self.tasks)

    @property
    def active(self) -> bool:
        return self.index < len(self.tasks)

    def _advance(self):
        while self.active and self.tasks[self.index].done:
            self.index += 1

    def _call(self, name: str, now: float):
        if self.active:
            getattr(self.tasks[self.index], name)(now)
            self._advance()

    def confirm(self, now: float):
        self._call("confirm", now)

    def redo(self, now: float):
        self._call("redo", now)

    def skip(self, now: float):
        self._call("skip", now)

    def update(self, now: float):
        self._call("update", now)

    def restart(self):
        for task in self.tasks:
            task.restart()
        self.index = 0

    def screen(self, now: float) -> CalibrationScreen | None:
        if not self.active:
            return None
        return replace(self.tasks[self.index].screen(now), part=self.index + 1, parts=len(self.tasks))
