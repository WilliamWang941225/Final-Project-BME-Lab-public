"""In-window calibration that runs before play: EMG rest/flex, then EEG relax/focus.

Sources that need calibration expose ``calibration_task(bands=...)``; keyboard
sources do not, so keyboard play (and ``--demo``) skips this screen. The app
drives the flow with its own clock and keys (Space confirm, R redo, S skip) and
the view draws ``CalibrationScreen``. Tasks may queue sound cues (``pop_cues``)
that the app plays. This module must not import pygame.
"""

from dataclasses import dataclass, replace
from random import Random

from .dot_task import PASS_RATE, DotResult, DotTask
from .signal_input import eeg_game_calibration as eeg
from .signal_input.emg_calibration import EMG_STEPS, step_value, weak_contrast

Text = tuple[str, str]   # (zh, en)

PREPARE_SECONDS = 2.0    # countdown between Space and an EMG recording
RESEND_AFTER = 1.0       # resend an unanswered EEG command after this many seconds
LEGACY_PREDICTIONS = 3   # predictions after our restart without any calibration packet: no --game-calibrate
CUE_RELAX_END = "end"    # sound cue: the eyes-closed relax recording is over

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
    visual: str = ""                       # "", "eyes_closed", "dot" or "emg"
    dot_visible: bool = True               # the focus task's red dot is showing (not vanished)
    bars: tuple[tuple[Text, float], ...] = ()
    bands: tuple[float, ...] = ()
    part: int = 1
    parts: int = 1
    readings: tuple[tuple[Text, float], ...] = ()   # labelled results shown in large type (EMG RMS)


class EMGCalibrationTask:
    """Four 3 s recordings (left rest, left flex, right rest, right flex), then a live check.

    Each recording ends on a result screen (REVIEW) with its RMS (a flex step
    also shows that hand's rest RMS): Space continues, R records the step again.
    """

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
        self.state, self.message = self.REVIEW, None
        if step.kind == "rest":
            channel.rest = value
            return
        channel.mvc = value
        if weak_contrast(channel.rest, channel.mvc):
            self.message = ("用力與放鬆差距太小：請檢查電極接觸或增益", "Flex and rest are too close: check the electrodes or gain")

    def _next_step(self):
        self.index += 1
        self.state = self.AWAIT if self.index < len(EMG_STEPS) else self.VERIFY
        self.message = None

    def _readings(self, step) -> tuple[tuple[Text, float], ...]:
        """The RMS just recorded; a flex step also shows that hand's rest for contrast."""
        channel = self._channel(step)
        rest = (("放鬆 RMS", "Rest RMS"), float(channel.rest))
        if step.kind == "rest":
            return (rest,)
        return rest, (("用力 RMS", "Flex RMS"), float(channel.mvc))

    def _summary(self) -> Text:
        left, right = self.reader.left, self.reader.right
        return (f"RMS　左手 放鬆 {left.rest:.2f} / 用力 {left.mvc:.2f}　·　右手 放鬆 {right.rest:.2f} / 用力 {right.mvc:.2f}",
                f"RMS   Left rest {left.rest:.2f} / flex {left.mvc:.2f}   ·   Right rest {right.rest:.2f} / flex {right.mvc:.2f}")

    def screen(self, now: float) -> CalibrationScreen:
        steps = len(EMG_STEPS) + 1
        if self.state == self.VERIFY:
            bars = ((("左手", "Left"), self.reader.left.level), (("右手", "Right"), self.reader.right.level))
            return CalibrationScreen(
                ("確認力量", "Check your strength"), steps, steps,
                (("試著出力：放鬆時接近 0、全力時接近滿格。", "Try it: rest should read near 0 and a full squeeze near full."),
                 ("刻度是武器的力量等級，確認每一級都能達到。", "The marks are the weapon's strength levels; check you can reach each one.")),
                ("Space  完成", "Space  Done"), (("R  全部重做", "R  Redo all"),), self._summary(),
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
        zh, en = step.short                                  # REVIEW: the step's result
        return CalibrationScreen(self.title, number, steps, ((f"{zh}錄製完成", f"{en} recorded"),), SPACE_CONTINUE,
                                 (("R  重錄這一步", "R  Redo this step"),), self.message, self.message is not None,
                                 readings=self._readings(step))


def _answered(msg: dict, status: dict | None) -> bool:
    """Whether the EEG program's latest status shows that it acted on ``msg``."""
    if status is None:
        return False
    state, step, stage = status.get("status"), status.get("step"), status.get("stage", 1)
    cmd = msg["cmd"]
    if cmd == eeg.CMD_RESTART:                       # back at the very first stage
        return state == eeg.WAITING and step == eeg.RELAX and stage == 1
    if cmd == eeg.CMD_RECORD:                        # still waiting (or reviewing) at that stage: not yet
        return not (state in (eeg.WAITING, eeg.REVIEW) and step == msg.get("step") and stage == msg.get("stage"))
    if cmd == eeg.CMD_ACCEPT:                        # moved on from that stage's review
        return not (state == eeg.REVIEW and stage == msg.get("stage"))
    return state not in (eeg.WAITING, eeg.REVIEW, eeg.FAILED)   # skip: answered by "done"


def _percent(result: DotResult) -> Text:
    rate = round(result.rate * 100)
    return (f"命中率 {rate}%（{result.hits}/{result.vanishes}，誤按 {result.false_presses} 次）",
            f"Hit rate {rate}% ({result.hits}/{result.vanishes}, {result.false_presses} extra presses)")


class EEGCalibrationTask:
    """Drives ``realtime_focus.py --game-calibrate`` over the brain source's UDP link.

    * Sync: every session (and key C) first sends ``restart`` until the EEG program
      reports relax/waiting at stage 1, so a calibration left over from an earlier
      game window never carries over. Statuses seen before that are ignored.
    * Stages: relax, focus, relax, focus (``eeg.SEQUENCE``), each recorded on Space.
    * Relax: eyes closed for the whole recording; a beep (cue) marks its end.
    * Focus: a red dot vanishes now and then and stays gone until Space brings it
      back (``DotTask``); Space within 1 s is a hit. At each focus review the stage
      is accepted only with a hit rate >= 80% (the last one then fits the model),
      otherwise that focus stage is recorded again. Stroop is not calibrated.
    """

    title: Text = ("腦波校正", "EEG calibration")

    def __init__(self, receiver, port: int, *, rng: Random | None = None):
        self.receiver = receiver
        self.port = port
        self._rng = rng or Random()
        self.cues: list[str] = []
        self._reset()

    def _reset(self):
        self.done = False
        self._legacy = False
        self._synced = False
        self._sent: tuple[dict, float | None] | None = None
        self._prediction_floor = self.receiver.n_predictions
        self._done_floor: int | None = None
        self._dot: DotTask | None = None
        self._result: DotResult | None = None
        self._seen: tuple[str, str] | None = None     # (step, status) at the previous update

    def restart(self):
        """Recalibrate (key C): ask the running EEG program to start over at Relax."""
        self.receiver.update()
        self.receiver.calibration = None
        self._reset()
        self._request_sync()

    def pop_cues(self) -> list[str]:
        cues, self.cues = self.cues, []
        return cues

    @property
    def _status(self) -> dict | None:
        return self.receiver.calibration

    def _send(self, msg: dict, now: float | None):
        """Send now and resend every RESEND_AFTER s until answered (``now`` None: time it from the next update)."""
        self.receiver.send(msg)
        self._sent = (msg, now)

    def _request_sync(self, now: float | None = None):
        if self.receiver.peer is None:
            return                                        # nothing heard yet: update() asks once it is
        self._prediction_floor = self.receiver.n_predictions
        self._send(eeg.command(eeg.CMD_RESTART), now)

    def _state(self) -> tuple[str | None, str | None]:
        status = self._status
        return (None, None) if status is None else (status.get("status"), status.get("step"))

    def _stage(self) -> tuple[int, int]:
        """(stage, stages) of the EEG program's latest status; stage counts from 1."""
        status = self._status or {}
        return int(status.get("stage") or 1), int(status.get("stages") or eeg.STAGES)

    def confirm(self, now: float):
        if self._legacy:
            self.done = True
            return
        if not self._synced:
            return
        state, step = self._state()
        stage, _ = self._stage()
        if state == eeg.WAITING:
            self._send(eeg.command(eeg.CMD_RECORD, step, stage), now)
        elif state == eeg.RECORDING and step == eeg.FOCUS and self._dot is not None:
            self._dot.press(now)                          # Space answers a vanish (or is a false press)
        elif state == eeg.REVIEW and self._result is not None and not self._result.passed:
            self._dot, self._result = None, None
            self._send(eeg.command(eeg.CMD_RECORD, eeg.FOCUS, stage), now)
        elif state == eeg.FAILED:
            self._send(eeg.command(eeg.CMD_RESTART), now)

    def redo(self, now: float):
        if self._synced and self._state()[0] in (eeg.WAITING, eeg.REVIEW, eeg.FAILED):
            self._send(eeg.command(eeg.CMD_RESTART), now)

    def skip(self, now: float):
        if self._synced and self._state()[0] in (eeg.WAITING, eeg.REVIEW, eeg.FAILED):
            self._send(eeg.command(eeg.CMD_SKIP), now)

    def update(self, now: float):
        receiver = self.receiver
        receiver.update()
        status = self._status
        if self._done_floor is not None:
            # Warm-up: wait for the first valid prediction from the new model.
            if receiver.n_predictions > self._done_floor and receiver.valid and receiver.connected:
                self.done = True
            return
        if not self._synced and not self._legacy:
            if self._sent is None:
                self._request_sync(now)
            elif status is None and receiver.n_predictions - self._prediction_floor >= LEGACY_PREDICTIONS:
                self._legacy, self._sent = True, None     # predictions but no calibration packets
        if self._legacy:
            return
        if self._sent is not None:
            msg, sent_at = self._sent
            if _answered(msg, status):
                self._sent = None
                if msg["cmd"] == eeg.CMD_RESTART:
                    self._synced = True
            elif sent_at is None:
                self._sent = (msg, now)
            elif now - sent_at >= RESEND_AFTER:
                self._send(msg, now)
        if self._synced:
            self._follow(now)

    def _follow(self, now: float):
        """Track the EEG program's steps: the relax-end beep, the focus dot and the review."""
        state, step = self._state()
        status = self._status
        if self._seen == (eeg.RELAX, eeg.RECORDING) and (step, state) != (eeg.RELAX, eeg.RECORDING) \
                and step == eeg.FOCUS:
            self.cues.append(CUE_RELAX_END)
        self._seen = (step, state)
        if state == eeg.DONE:                             # fitted, or skipped at either step
            self._done_floor = self.receiver.n_predictions
        elif step == eeg.RELAX:
            self._dot, self._result = None, None
        elif state == eeg.RECORDING and self._dot is None and self._result is None:
            self._dot = DotTask(now, float(status.get("total") or eeg.DEFAULT_SECONDS), self._rng)
        elif state == eeg.REVIEW and self._result is None and not self._awaiting(eeg.CMD_RECORD):
            # (A retest was just requested: this REVIEW is the old one, not a new recording.)
            self._result = self._dot.result(now) if self._dot is not None else DotResult(0, 0, 0, 0)
            self._dot = None
            if self._result.passed:
                self._send(eeg.command(eeg.CMD_ACCEPT, stage=self._stage()[0]), now)

    def _awaiting(self, cmd: str) -> bool:
        return self._sent is not None and self._sent[0]["cmd"] == cmd

    def screen(self, now: float) -> CalibrationScreen:
        status = self._status
        title = self.title
        stage, stages = self._stage()
        if self._done_floor is not None:
            return CalibrationScreen(title, stages, stages,
                                     (("腦波暖機中，第一筆判斷約需 5 秒…", "Warming up: the first reading takes about 5 s…"),))
        if self._legacy:
            return CalibrationScreen(
                title, 1, 1,
                (("腦波程式已在輸出判斷結果，沒有使用遊戲內校正。", "The EEG program is already sending readings without in-game calibration."),
                 ("要在這裡校正，請加 --game-calibrate 重新啟動它。", "To calibrate here, restart it with --game-calibrate.")),
                SPACE_CONTINUE,
            )
        if not self.receiver.connected or (status is None and self._sent is None):
            command = f"realtime_focus.py … --game-calibrate --udp 127.0.0.1:{self.port}"
            return CalibrationScreen(
                title, 1, eeg.STAGES,
                (("等待腦波程式…請在另一個終端機執行：", "Waiting for the EEG program. Run this in another terminal:"),
                 (command, command)),
                message=("尚未收到腦波資料", "No EEG data yet"), warning=True,
            )
        if not self._synced:
            return CalibrationScreen(title, 1, eeg.STAGES, (("與腦波程式同步中…", "Syncing with the EEG program…"),))
        state, step = self._state()
        total = float(status.get("total") or 0.0)
        done = float(status.get("done") or 0.0)
        focus = step == eeg.FOCUS
        skip = ("S  略過（使用群體模型）", "S  Skip (use the general model)")
        redo = ("R  從第 1 段重錄", "R  Start over from stage 1")
        zh, en = f"第 {stage}/{stages} 段　", f"Stage {stage}/{stages} · "
        if focus:
            visual = "dot"
            instruction = (f"{zh}專注：盯著紅點，紅點一消失就按 Space（1 秒內算命中），按下後紅點會回來。",
                           f"{en}Focus: watch the red dot; when it vanishes, press Space (within 1 s) to bring it back.")
        else:
            visual = "eyes_closed"
            instruction = (f"{zh}放鬆：閉上眼睛、保持不動，聽到「嗶」一聲再睜開。",
                           f"{en}Relax: close your eyes and stay still; open them at the beep.")
        dot_visible = self._dot.visible(now) if self._dot is not None else True
        if state == eeg.WAITING:
            waiting = self._sent is not None
            detail = ((f"按 Space 後閉上眼睛，錄 {total:g} 秒。", f"Press Space, then close your eyes for {total:g} s.")
                      if not focus else
                      (f"按 Space 開始錄 {total:g} 秒；紅點會消失好幾次。",
                       f"Press Space to record {total:g} s; the dot vanishes several times."))
            hints = ((redo,) if stage > 1 else ()) + (skip,)
            return CalibrationScreen(title, stage, stages, (instruction, detail), None if waiting else SPACE_START, hints,
                                     ("開始中…", "Starting…") if waiting else None, visual=visual)
        if state == eeg.RECORDING:
            progress = done / total if total else 0.0
            return CalibrationScreen(title, stage, stages, (instruction,), progress=min(1.0, progress),
                                     visual=visual, dot_visible=dot_visible)
        if state == eeg.REVIEW:
            result = self._result
            if self._awaiting(eeg.CMD_RECORD):            # retest requested; the program has not started yet
                return CalibrationScreen(title, stage, stages, (instruction,), message=("開始中…", "Starting…"), visual="dot")
            if result is None or result.passed:
                after = (("建立個人模型中…", "Building your personal model…") if stage >= stages else
                         ("進入下一段…", "On to the next stage…"))
                lines = ((_percent(result),) if result is not None else ()) + (after,)
                return CalibrationScreen(title, stage, stages, lines)
            target = round(PASS_RATE * 100)
            return CalibrationScreen(
                title, stage, stages,
                (_percent(result), (f"命中率需達 {target}%，請再測一次這段專注。", f"You need {target}%: record this focus stage again.")),
                ("Space  重測專注", "Space  Retest focus"), (redo, skip),
                (f"命中率低於 {target}%", f"Hit rate below {target}%"), True, visual="dot",
            )
        if state == eeg.FITTING:
            lines = ((_percent(self._result),) if self._result is not None else ()) + (("建立個人模型中…", "Building your personal model…"),)
            return CalibrationScreen(title, stages, stages, lines)
        if state == eeg.FAILED:
            reason = status.get("message") or ""
            return CalibrationScreen(title, stage, stages, (("校正失敗，請重新錄製。", "Calibration failed; please record again."),),
                                     ("Space  重新校正", "Space  Recalibrate"), (skip,), (reason, reason), True)
        return CalibrationScreen(title, stages, stages, (("校正完成。", "Calibration finished."),))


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

    def pop_cues(self) -> list[str]:
        """Sound cues the tasks queued since the last call (e.g. the end of the eyes-closed relax)."""
        cues = []
        for task in self.tasks:
            pop = getattr(task, "pop_cues", None)
            if pop is not None:
                cues.extend(pop())
        return cues

    def screen(self, now: float) -> CalibrationScreen | None:
        if not self.active:
            return None
        return replace(self.tasks[self.index].screen(now), part=self.index + 1, parts=len(self.tasks))
