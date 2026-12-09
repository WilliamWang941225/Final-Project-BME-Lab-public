"""Pygame event loop and fixed-step integration for Forest Rail Escape."""

import argparse
import os
from collections.abc import Callable, Iterable
from array import array
from math import nextafter, inf, sin, tau
from pathlib import Path

import pygame

from .inputs import (
    Action, BrainSource, CombinedInput, ForceSource, InputSourceError, create_brain_source, create_force_source,
)
from .calibration import CalibrationFlow, CalibrationScreen
from .inputs.keyboard import KeyboardBrain, KeyboardCommands, KeyboardForce
from .model import EventKind, GameConfig, GameEvent, GamePhase
from .simulation import GameSimulation


STEP = 1 / 60


class GameApp:
    """Advance the core using observed input edges and periodic input samples.

    Brain state and hand strengths come from pluggable sources (keyboard mocks
    by default; EEG / EMG receivers). Commands always use the keyboard. A
    ``calibration`` flow, when given, runs before the game and again on C.
    The game starts or resumes on Space (hands at rest) or on a two-hand grip
    held at the top strength level (``GameSimulation.grip_start``).
    """

    def __init__(self, game: GameSimulation, *, force: ForceSource | None = None,
                 brain: BrainSource | None = None, calibration: CalibrationFlow | None = None,
                 cue: Callable[[str], None] | None = None):
        self.game = game
        self.input = CombinedInput(KeyboardCommands(), brain or KeyboardBrain(), force or KeyboardForce())
        self.calibration = calibration if calibration is not None and calibration.available else None
        self._cue = cue or (lambda _: None)        # plays a calibration sound cue
        self.running = True
        self.help_open = False
        self.pause_reason = ""
        self._clock_s = 0.0
        self._last_sample_s = -inf
        self._next_step_s: float | None = None

    @property
    def calibrating(self) -> bool:
        return self.calibration is not None and self.calibration.active

    def calibration_screen(self) -> CalibrationScreen | None:
        return self.calibration.screen(self._clock_s) if self.calibrating else None

    def _advance_calibration(self, events: tuple[pygame.event.Event, ...]) -> tuple[GameEvent, ...]:
        """Calibration owns the window: only Space / R / S / Esc act; the game does not sample or step."""
        now = self._clock_s
        for event in events:
            if event.type == pygame.QUIT:
                self.running = False
                return ()
            if event.type == pygame.WINDOWFOCUSLOST:
                self.input.lose_focus()
            elif event.type == pygame.WINDOWFOCUSGAINED:
                self.input.gain_focus()
            action = self.input.handle(event)
            if action is Action.QUIT:
                self.running = False
                return ()
            if action is Action.SPACE:
                self.calibration.confirm(now)
            elif action is Action.RESTART:
                self.calibration.redo(now)
            elif action is Action.SKIP:
                self.calibration.skip(now)
        self.calibration.update(now)
        for cue in self.calibration.pop_cues():
            self._cue(cue)
        return ()

    def _send_sample(self, timestamp: float):
        # SDL may deliver several edges together. Keep their poll-time order
        # without assigning a frame's worth of charge time to each edge.
        timestamp = max(timestamp, nextafter(self._last_sample_s, inf))
        frame = self.input.sample(timestamp)
        if frame is not None and self.game.apply_input(frame):
            self._last_sample_s = timestamp

    def _suspend(self, reason: str):
        if self.game.pause():
            self.pause_reason = reason
        self.input.suspend()
        self._next_step_s = None

    def _step_until_poll(self) -> list[GameEvent]:
        events = []
        while self._next_step_s is not None and self._next_step_s <= self._clock_s + 1e-12:
            events.extend(self.game.step(STEP))
            if self.game.snapshot().phase is not GamePhase.RUNNING:
                self._next_step_s = None
            else:
                self._next_step_s += STEP
        return events

    def advance(self, elapsed: float, events: Iterable[pygame.event.Event]) -> tuple[GameEvent, ...]:
        self._clock_s += elapsed
        events = tuple(events)
        if self.calibrating:
            return self._advance_calibration(events)
        emitted = []
        focus_lost = any(event.type == pygame.WINDOWFOCUSLOST for event in events)
        stalled = elapsed >= self.game.config.max_sample_gap
        signal_lost = not self.input.connected
        if focus_lost:
            self._suspend("focus")
        elif stalled:
            self._suspend("stall")
        elif signal_lost and self._next_step_s is not None:
            # A hardware source stopped delivering data. Never keep running
            # on its last value; resume needs reconnection and rest.
            self._suspend("signal")
        elif (self._next_step_s is not None or self.game.phase in (GamePhase.WAITING, GamePhase.PAUSED)) and (
            self._clock_s > self._last_sample_s
        ):
            # Sample during preparation and pauses as well as during play:
            # a two-hand grip can start or resume the game.
            self._send_sample(self._clock_s)

        for event in events:
            if event.type == pygame.QUIT:
                self.running = False
                break
            if event.type == pygame.WINDOWFOCUSLOST:
                self.input.lose_focus()
            elif event.type == pygame.WINDOWFOCUSGAINED:
                self.input.gain_focus()

            action = self.input.handle(event, focus_lost=focus_lost)
            if action is Action.SAMPLE:
                self._send_sample(self._clock_s)
            elif action is Action.SPACE and not (focus_lost or stalled):
                self.help_open = False
                phase = self.game.snapshot().phase
                if phase is GamePhase.RUNNING:
                    # A release earlier in this batch still belongs to the
                    # running game. Resolve it before a deliberate pause.
                    emitted.extend(self.game.step(0))
                    self._suspend("manual")
                elif self.input.neutral:
                    self._send_sample(self._clock_s)
                    if self.game.start() or self.game.resume():
                        self.pause_reason = ""
                        self._next_step_s = self._clock_s + STEP
            elif action is Action.RESTART:
                self._next_step_s = None
                self.input.suspend()
                self.input.reset()
                self.game.restart()
                self.help_open = False
                self.pause_reason = ""
                emitted.clear()
            elif action is Action.CALIBRATE and self.calibration is not None and not (focus_lost or stalled):
                if self.game.snapshot().phase is GamePhase.RUNNING:
                    emitted.extend(self.game.step(0))
                    self._suspend("manual")
                self.help_open = False
                self.calibration.restart()
                return tuple(emitted)
            elif action is Action.HELP:
                self.help_open = not self.help_open
                if self.help_open and self._next_step_s is not None:
                    emitted.extend(self.game.step(0))
                    self._suspend("manual")
            elif action is Action.QUIT:
                self.running = False
                break
        # Both hands held at the top strength level start or resume, like Space.
        if (self.running and not (focus_lost or stalled) and self._next_step_s is None
                and self.input.connected and self.game.grip_start()):
            self.help_open = False
            self.pause_reason = ""
            self._next_step_s = self._clock_s + STEP
        # Consume the observed edges at the committed world position.
        # Catch-up can otherwise end the run before a queued release casts.
        if self.running and not (focus_lost or stalled):
            emitted.extend(self._step_until_poll())
        return tuple(emitted)


def _demo_events(frame_number: int):
    """A short scripted keyboard sequence for reproducible render checks."""
    for event_type, key in _DEMO_KEYS.get(frame_number, ()):
        yield pygame.event.Event(event_type, key=key)


_DEMO_KEYS = {
    0: [(pygame.KEYDOWN, pygame.K_1), (pygame.KEYUP, pygame.K_1),
        (pygame.KEYDOWN, pygame.K_SPACE), (pygame.KEYUP, pygame.K_SPACE)],
    146: [(pygame.KEYDOWN, pygame.K_f), (pygame.KEYDOWN, pygame.K_j)],
    200: [(pygame.KEYUP, pygame.K_f)],        # release the left-hand ability
    232: [(pygame.KEYUP, pygame.K_j)],        # right hand held ~1.4 s: a circle
}


def _bend_sounds() -> dict[EventKind, pygame.mixer.Sound]:
    rate = 22050
    try:
        pygame.mixer.init(frequency=rate, size=-16, channels=1, allowedchanges=0)
    except pygame.error:
        return {}

    sounds = {}
    for kind, frequency, duration in (
        (EventKind.BEND_STOP, 155, 0.21),
        (EventKind.CHASER_APPROACH, 55, 0.24),
        (EventKind.CHASER_HIT, 90, 0.14),
    ):
        count = round(rate * duration)
        samples = array("h", (round(6000 * (1 - i / count) ** 2
                                     * sin(tau * frequency * (i / rate - 0.4 * (i / rate) ** 2 / duration)))
                              for i in range(count)))
        sounds[kind] = pygame.mixer.Sound(buffer=samples.tobytes())
    return sounds


def run(*, seed: int, headless: bool, frames: int | None, screenshot: Path | None, demo: bool,
        force: ForceSource | None = None, brain: BrainSource | None = None, key_hints: bool = False) -> int:
    from .sound import Chimes
    from .view import GameView, WINDOW_SIZE

    app = None
    if headless:
        os.environ["SDL_VIDEODRIVER"] = "dummy"
    try:
        pygame.display.init()
        pygame.font.init()
        screen = pygame.display.set_mode(WINDOW_SIZE)
        pygame.display.set_caption("Forest Rail Escape")
        # The Windows IME can consume gameplay keys in text-entry mode.
        pygame.key.stop_text_input()
        pygame.key.set_repeat()
        clock = pygame.time.Clock()
        game = GameSimulation(seed=seed)
        bands = tuple(level.min_strength for level in game.config.weapon.levels)
        calibration = CalibrationFlow.from_sources(force, brain, bands=bands)
        chimes = Chimes(enabled=not headless and calibration.available)
        app = GameApp(game, force=force, brain=brain, calibration=calibration, cue=chimes.play)
        view = GameView(screen, app.game.track, seed=seed, key_hints=key_hints)
        sounds = {} if headless else _bend_sounds()
        rendered = 0
        while app.running and (frames is None or rendered < frames):
            elapsed = STEP if headless else clock.tick(60) / 1000
            events = pygame.event.get()
            if demo:
                events.extend(_demo_events(rendered))
            effects = app.advance(elapsed, events)
            if not app.running:
                break
            for effect in effects:
                sound = sounds.get(effect.kind)
                if sound is not None:
                    sound.play()
            view.draw(app.game.snapshot(), app.input.status(), effects,
                      help_open=app.help_open, pause_reason=app.pause_reason,
                      calibration=app.calibration_screen(), can_calibrate=app.calibration is not None)
            pygame.display.flip()
            rendered += 1
        if screenshot is not None:
            screenshot.parent.mkdir(parents=True, exist_ok=True)
            pygame.image.save(screen, str(screenshot))
        return rendered
    finally:
        if app is not None:
            app.input.close()
        else:
            for source in (force, brain):
                if source is not None:
                    source.close()
        pygame.quit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Play Forest Rail Escape with keyboard EEG/EMG controls.")
    parser.add_argument("--seed", type=int, default=7, help="seed for the course's ghost spawns")
    parser.add_argument("--headless", action="store_true", help="render with a dummy SDL window")
    parser.add_argument("--frames", type=int, help="stop after this many rendered frames")
    parser.add_argument("--screenshot", type=Path, help="save the final rendered frame")
    parser.add_argument("--demo", action="store_true", help="run a scripted keyboard preview")
    parser.add_argument("--emg", default="keyboard", metavar="SOURCE",
                        help="hand strength source: keyboard (default) or a serial port such as COM5")
    parser.add_argument("--eeg", default="keyboard", metavar="SOURCE",
                        help="brain state source: keyboard (default), or udp / udp:PORT to receive "
                             "realtime_focus.py --udp 127.0.0.1:PORT (default port 9000)")
    parser.add_argument("--keyboard-assist", action="store_true",
                        help="show the gameplay key hints (F / J / 1-3 / Q-E / U-O) on screen; by default only "
                             "the setting keys are shown, though the gameplay keys still work")
    args = parser.parse_args(argv)
    if args.frames is not None and args.frames < 1:
        parser.error("--frames must be positive")
    if args.headless and args.frames is None:
        parser.error("--headless requires --frames")
    if args.demo and (args.emg.lower() != "keyboard" or args.eeg.lower() != "keyboard"):
        parser.error("--demo uses scripted keyboard input; omit --emg and --eeg")
    brain = None
    try:
        brain = create_brain_source(args.eeg)
        # Open hardware sources before the window: a bad port fails here with a CLI error.
        # Their calibration then runs in the window before the game starts.
        force = create_force_source(args.emg, rest_threshold=GameConfig().force_off)
    except InputSourceError as exc:
        if brain is not None:
            brain.close()
        parser.error(str(exc))
    rendered = run(seed=args.seed, headless=args.headless, frames=args.frames,
                   screenshot=args.screenshot, demo=args.demo, force=force, brain=brain,
                   key_hints=args.keyboard_assist)
    if args.frames is not None:
        print(f"Rendered {rendered} frames.")
    return 0
