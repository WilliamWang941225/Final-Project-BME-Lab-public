import os
import re
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

import pygame
import pytest

from rail_escape import AttackStage, BrainState, EventKind, GameConfig, GameEvent, GamePhase, GameSimulation, Ghost, Hand, WeaponPhase
from rail_escape.app import GameApp, run
from rail_escape.calibration import CalibrationFlow, CalibrationScreen
from rail_escape.inputs.keyboard import KeyboardBrain, KeyboardForce


@pytest.fixture
def app(monkeypatch):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    pygame.display.init()
    pygame.display.set_mode((1, 1))
    pygame.event.clear()
    try:
        yield GameApp(GameSimulation(GameConfig(spawn_interval=None)))
    finally:
        pygame.display.quit()


def press(key, **attributes):
    return pygame.event.Event(pygame.KEYDOWN, key=key, **attributes)


def release(key):
    return pygame.event.Event(pygame.KEYUP, key=key)


def tap(key):
    return press(key), release(key)


def pump(app, *events, elapsed=1 / 60):
    for event in events:
        pygame.event.post(event)
    return app.advance(elapsed, pygame.event.get())


def hold(app, frames):
    for _ in range(frames):
        pump(app)


def ready_to_strike(weapon):
    return weapon.phase is WeaponPhase.CHARGING and weapon.stage is not AttackStage.CHARGING


def test_keyboard_maps_modes_to_cart_target(app):
    pump(app, *tap(pygame.K_SPACE))
    assert app.game.snapshot().phase is GamePhase.RUNNING
    for key, state in ((pygame.K_1, BrainState.RELAX), (pygame.K_3, BrainState.STROOP), (pygame.K_2, BrainState.FOCUS)):
        pump(app, *tap(key))
        assert app.game.snapshot().brain is state
        assert app.game.snapshot().target_speed == app.game.config.speed_for(state)


def test_force_controls_are_independent_clamped_and_ignore_repeats(app):
    assert app.input.status().left_force == app.input.status().right_force == 0.75
    pump(app, press(pygame.K_q), press(pygame.K_q), press(pygame.K_q, repeat=True), release(pygame.K_q))
    pump(app, *tap(pygame.K_o))
    assert app.input.status().left_force == 0.65
    assert app.input.status().right_force == 0.85
    for _ in range(9):
        pump(app, *tap(pygame.K_q), *tap(pygame.K_o))
    assert app.input.status().left_force == 0.20
    assert app.input.status().right_force == 1.00
    pump(app, *tap(pygame.K_e), *tap(pygame.K_u))
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_f), press(pygame.K_j))
    hold(app, 84)
    state = app.game.snapshot()
    assert state.right.mean == pytest.approx(0.90)
    assert state.right.level == 4
    assert state.left.phase is WeaponPhase.CHARGING


def test_holding_f_and_j_starts_the_game_only_at_the_top_strength_level(app):
    pump(app, *tap(pygame.K_q))                     # left hand 65%: below the top level
    pump(app, press(pygame.K_f), press(pygame.K_j))
    hold(app, 90)
    assert app.game.snapshot().phase is GamePhase.WAITING
    assert app.game.snapshot().start_grip == pytest.approx(0.65 / 0.70)     # the bar stops short of full
    pump(app, release(pygame.K_f), release(pygame.K_j), *tap(pygame.K_e))   # back to 75%
    pump(app, press(pygame.K_f), press(pygame.K_j))
    hold(app, 62)
    state = app.game.snapshot()
    assert state.phase is GamePhase.RUNNING
    assert state.stats.shots == 0 and not state.right.armed


def test_release_edges_in_one_frame_and_holding_through_the_cooldown(app):
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_f), press(pygame.K_j))
    hold(app, 84)
    assert app.game.snapshot().right.stage is AttackStage.CIRCLE
    assert app.game.snapshot().left.charge == 1
    # F is released and pressed again in the same poll, then held through the boost and its cooldown.
    events = pump(app, release(pygame.K_f), press(pygame.K_f), release(pygame.K_j), elapsed=0)
    events += pump(app)
    attacks = [event.area for event in events if event.kind is EventKind.ATTACK]
    assert [attack.hand for attack in attacks] == [Hand.RIGHT]
    assert app.game.snapshot().boost_remaining > 0
    assert app.game.snapshot().left.phase is WeaponPhase.COOLDOWN
    hold(app, 130)
    state = app.game.snapshot()
    assert state.stats.shots == 1
    assert state.left.phase is WeaponPhase.CHARGING and state.left.charge > 0


def test_early_release_cancels_charge(app):
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_j))
    hold(app, 12)
    assert app.game.snapshot().right.phase is WeaponPhase.CHARGING
    assert app.game.snapshot().right.stage is AttackStage.CHARGING
    pump(app, release(pygame.K_j))
    assert app.game.snapshot().right.phase is WeaponPhase.IDLE
    assert app.game.snapshot().stats.shots == 0


def held_j_is_disarmed(app):
    """J held through a pause or start: the game runs, but J neither charges nor arms until released."""
    hold(app, 30)
    state = app.game.snapshot()
    return (state.phase is GamePhase.RUNNING and state.right.phase is WeaponPhase.IDLE
            and not state.right.armed and state.stats.shots == 0)


@pytest.mark.parametrize("suspend", ["space", "focus", "stall"])
def test_suspend_cancels_the_charge_and_space_resumes_while_j_is_held(app, suspend):
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_j))
    hold(app, 60)
    assert ready_to_strike(app.game.snapshot().right)
    if suspend == "space":
        pump(app, *tap(pygame.K_SPACE))
    elif suspend == "focus":
        pump(app, pygame.event.Event(pygame.WINDOWFOCUSLOST))
        # SDL can synthesize a release when the window loses keyboard focus.
        pump(app, release(pygame.K_j), *tap(pygame.K_SPACE))
        pump(app, pygame.event.Event(pygame.WINDOWFOCUSGAINED))
    else:
        before = app.game.snapshot()
        pump(app, *tap(pygame.K_SPACE), elapsed=0.5)
        assert app.game.snapshot().elapsed == before.elapsed
    frozen = app.game.snapshot()
    assert frozen.phase is GamePhase.PAUSED
    assert frozen.right.phase is WeaponPhase.IDLE
    hold(app, 10)
    assert app.game.snapshot() == frozen
    # J is still held: Space resumes at once, and its auto-repeat does not pause again.
    pump(app, press(pygame.K_SPACE), press(pygame.K_SPACE, repeat=True))
    assert held_j_is_disarmed(app)
    pump(app, release(pygame.K_j), release(pygame.K_SPACE))
    pump(app)
    assert app.game.snapshot().right.armed
    pump(app, press(pygame.K_j))
    hold(app, 60)
    assert ready_to_strike(app.game.snapshot().right)


def test_focus_loss_requires_release_of_weapon_pressed_earlier_in_the_same_poll(app):
    pump(app, *tap(pygame.K_SPACE))
    pump(app, press(pygame.K_j), pygame.event.Event(pygame.WINDOWFOCUSLOST))
    assert app.game.snapshot().phase is GamePhase.PAUSED
    pump(app, pygame.event.Event(pygame.WINDOWFOCUSGAINED), *tap(pygame.K_SPACE))
    assert held_j_is_disarmed(app)
    pump(app, release(pygame.K_j))
    pump(app)
    assert app.game.snapshot().right.armed


def test_sdl_release_before_focus_loss_cannot_rearm_weapon(app):
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_j))
    hold(app, 60)
    assert ready_to_strike(app.game.snapshot().right)
    pump(app, release(pygame.K_j), pygame.event.Event(pygame.WINDOWFOCUSLOST))
    pump(app, pygame.event.Event(pygame.WINDOWFOCUSGAINED), *tap(pygame.K_SPACE))
    assert held_j_is_disarmed(app)
    pump(app, release(pygame.K_j))
    pump(app)
    assert app.game.snapshot().right.armed


def test_focus_loss_without_weapon_held_allows_resume(app):
    pump(app, *tap(pygame.K_SPACE))
    pump(app, pygame.event.Event(pygame.WINDOWFOCUSLOST))
    pump(app, pygame.event.Event(pygame.WINDOWFOCUSGAINED), *tap(pygame.K_SPACE))
    assert app.game.snapshot().phase is GamePhase.RUNNING


def test_last_moment_release_knocks_back_the_chaser(app):
    app.game = GameSimulation(GameConfig(spawn_interval=None, monster_speed=2.3, monster_initial_s=9.0, v_focus=2.2))
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_j))
    hold(app, 54)
    before = app.game.snapshot()
    assert ready_to_strike(before.right)
    assert before.chase_gap == pytest.approx(0.91)
    # The release is cast before the catch check, and an attack that reaches the chaser saves the player.
    events = pump(app, release(pygame.K_j), elapsed=0.12)
    assert [event.kind for event in events] == [EventKind.ATTACK, EventKind.CHASER_HIT]
    assert app.game.snapshot().phase is GamePhase.RUNNING
    assert app.game.snapshot().chase_gap > before.chase_gap
    assert events[0].area.origin == before.cart_pos
    assert app.game.snapshot().stats.shots == 1


def test_release_before_manual_pause_casts_in_queue_order(app):
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_j))
    hold(app, 60)
    events = pump(app, release(pygame.K_j), *tap(pygame.K_SPACE))
    assert [event.kind for event in events] == [EventKind.ATTACK]
    assert app.game.snapshot().phase is GamePhase.PAUSED
    assert app.game.snapshot().stats.shots == 1


def test_substep_poll_keeps_near_limit_release_fresh(app):
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_j))
    hold(app, 60)
    before = app.game.snapshot()
    assert ready_to_strike(before.right)

    assert pump(app, elapsed=0.010) == ()
    assert app.game.snapshot().elapsed == before.elapsed

    events = pump(app, release(pygame.K_j), elapsed=0.245)
    assert [event.kind for event in events] == [EventKind.ATTACK]
    assert events[0].area.origin == before.cart_pos
    assert app.game.snapshot().stats.shots == 1


def test_stalled_poll_discards_weapon_release(app):
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_j))
    hold(app, 60)
    assert ready_to_strike(app.game.snapshot().right)
    assert pump(app, release(pygame.K_j), elapsed=0.5) == ()
    assert app.game.snapshot().phase is GamePhase.PAUSED
    assert app.game.snapshot().stats.shots == 0


def test_launched_window_disables_sdl_text_entry(monkeypatch):
    # pygame-ce exposes start/stop but no query for SDL's text-entry state.
    # Observe the call boundary and still run the real SDL operation and app.
    stop_text_input = pygame.key.stop_text_input
    display_modes = []

    def observe_stop():
        display_modes.append(pygame.display.get_surface().get_size())
        stop_text_input()

    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    monkeypatch.setattr(pygame.key, "stop_text_input", observe_stop)
    assert run(seed=7, headless=True, frames=1, screenshot=None, demo=False) == 1
    assert display_modes == [(1280, 720)]


def test_banishment_feedback_draws_every_reported_ghost(app):
    from rail_escape.view import GameView, WINDOW_SIZE

    pump(app, *tap(pygame.K_SPACE))
    screen = pygame.Surface(WINDOW_SIZE)
    pygame.font.init()
    try:
        snapshot = app.game.snapshot()
        x, y = snapshot.cart_pos
        events = (
            GameEvent(EventKind.BANISH, ghost_id=1, pos=(x - 3, y - 3)),
            GameEvent(EventKind.BANISH, ghost_id=2, pos=(x + 3, y + 3)),
        )
        view = GameView(screen, app.game.track, seed=7)
        regions = (pygame.Rect(184, 222, 112, 67), pygame.Rect(604, 222, 112, 67))
        view.draw(snapshot, app.input.status(), ())
        before = [pygame.image.tobytes(screen.subsurface(region), "RGB") for region in regions]
        view.draw(snapshot, app.input.status(), events)
        after = [pygame.image.tobytes(screen.subsurface(region), "RGB") for region in regions]
        assert all(empty != shown for empty, shown in zip(before, after))
    finally:
        pygame.font.quit()


def test_hud_draws_every_weapon_stage_and_left_ability(app):
    from rail_escape.view import GameView, LEFT_CARD, RIGHT_CARD, WINDOW_SIZE

    pygame.font.init()
    try:
        screen = pygame.Surface(WINDOW_SIZE)
        view = GameView(screen, app.game.track, seed=7)
        pump(app, *tap(pygame.K_1), *tap(pygame.K_SPACE), press(pygame.K_f), press(pygame.K_j))
        frames = {}
        for stage, frames_held in ((AttackStage.CHARGING, 10), (AttackStage.CONE, 20), (AttackStage.CIRCLE, 40)):
            hold(app, frames_held)
            state = app.game.snapshot()
            assert state.right.stage is stage
            view.draw(state, app.input.status(), ())
            frames[stage] = pygame.image.tobytes(screen.subsurface(RIGHT_CARD), "RGB")
        assert len(set(frames.values())) == 3
        shield = pygame.image.tobytes(screen.subsurface(LEFT_CARD), "RGB")
        pump(app, release(pygame.K_f), release(pygame.K_j), *tap(pygame.K_2))
        pump(app)
        view.draw(app.game.snapshot(), app.input.status(), ())
        assert pygame.image.tobytes(screen.subsurface(LEFT_CARD), "RGB") != shield
    finally:
        pygame.font.quit()


def test_pause_freezes_cooldown_slowdown_and_world_ticks(app):
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_j))
    hold(app, 60)
    pump(app, release(pygame.K_j))
    pump(app)
    app.game.add_ghost(Ghost(1, "ghost", app.game.snapshot().cart_pos))
    pump(app)
    pump(app, *tap(pygame.K_SPACE))
    frozen = app.game.snapshot()
    assert frozen.right.cooldown_remaining > 0
    assert frozen.slow_remaining > 0
    hold(app, 40)
    assert app.game.snapshot() == frozen
    pump(app, *tap(pygame.K_SPACE))
    pump(app)
    assert app.game.snapshot().elapsed - frozen.elapsed == pytest.approx(1 / 60)


def test_restart_rearms_on_neutral_without_rewinding_input_time(app):
    pump(app, *tap(pygame.K_SPACE), press(pygame.K_j))
    hold(app, 60)
    pump(app, *tap(pygame.K_r), *tap(pygame.K_SPACE))   # J still held: the new run starts at once
    assert app.game.snapshot().phase is GamePhase.RUNNING
    assert app.game.snapshot().elapsed == 0
    assert held_j_is_disarmed(app)
    pump(app, release(pygame.K_j))
    pump(app, press(pygame.K_j))
    hold(app, 60)
    pump(app, release(pygame.K_j))
    pump(app)
    assert app.game.snapshot().stats.shots == 1


def test_restart_and_start_in_one_poll_clear_previous_run_effects(app):
    from rail_escape.view import GameView, WINDOW_SIZE

    pygame.font.init()
    try:
        screen = pygame.Surface(WINDOW_SIZE)
        view = GameView(screen, app.game.track, seed=7)
        pump(app, *tap(pygame.K_SPACE), press(pygame.K_j))
        hold(app, 120)
        attacks = pump(app, release(pygame.K_j))
        assert [event.kind for event in attacks] == [EventKind.ATTACK]
        view.draw(app.game.snapshot(), app.input.status(), attacks)

        events = pump(app, *tap(pygame.K_r), *tap(pygame.K_SPACE))
        restarted = app.game.snapshot()
        assert restarted.phase is GamePhase.RUNNING
        assert restarted.elapsed == 0
        view.draw(restarted, app.input.status(), events)

        clean_screen = pygame.Surface(WINDOW_SIZE)
        clean_view = GameView(clean_screen, app.game.track, seed=7)
        clean_view.draw(restarted, app.input.status(), ())
        assert pygame.image.tobytes(screen, "RGB") == pygame.image.tobytes(clean_screen, "RGB")
    finally:
        pygame.font.quit()


def test_help_toggle_ignores_repeats_and_escape_quits(app):
    pump(app, press(pygame.K_h), press(pygame.K_h, repeat=True), press(pygame.K_h))
    assert app.help_open
    pump(app, release(pygame.K_h), *tap(pygame.K_h))
    assert not app.help_open
    pump(app, press(pygame.K_ESCAPE))
    assert not app.running


# ---- calibration before play -----------------------------------------------------

class FakeTask:
    """Records the keys routed to it; finishes after two confirms."""

    def __init__(self):
        self.calls = []
        self.done = False
        self.restarts = 0

    def confirm(self, now):
        self.calls.append(("confirm", now))
        self.done = sum(call[0] == "confirm" for call in self.calls) >= 2

    def redo(self, now):
        self.calls.append(("redo", now))

    def skip(self, now):
        self.calls.append(("skip", now))

    def update(self, now):
        pass

    def restart(self):
        self.restarts += 1
        self.done = False
        self.calls.clear()

    def screen(self, now):
        return CalibrationScreen(("校正", "Calibration"), 1, 1, (("說明", "Instructions"),), ("Space", "Space"))


@pytest.fixture
def calibrating(app):
    task = FakeTask()
    app.calibration = CalibrationFlow([task])
    return app, task


def test_calibration_runs_before_the_game_and_ignores_play_input(calibrating):
    app, task = calibrating
    assert app.calibrating
    pump(app, *tap(pygame.K_r), *tap(pygame.K_s), press(pygame.K_j))
    pump(app, release(pygame.K_j), *tap(pygame.K_SPACE))
    assert [call[0] for call in task.calls] == ["redo", "skip", "confirm"]
    assert app.game.snapshot().phase is GamePhase.WAITING
    assert app.calibration_screen() is not None
    pump(app, *tap(pygame.K_SPACE))
    assert not app.calibrating and app.calibration_screen() is None
    assert app.game.snapshot().phase is GamePhase.WAITING
    pump(app, *tap(pygame.K_SPACE))
    assert app.game.snapshot().phase is GamePhase.RUNNING


def test_c_recalibrates_and_pauses_a_running_game(calibrating):
    app, task = calibrating
    pump(app, *tap(pygame.K_SPACE))
    pump(app, *tap(pygame.K_SPACE))
    pump(app, *tap(pygame.K_SPACE))
    assert app.game.snapshot().phase is GamePhase.RUNNING
    pump(app, *tap(pygame.K_c))
    assert app.calibrating and task.restarts == 1
    assert app.game.snapshot().phase is GamePhase.PAUSED
    assert app.pause_reason == "manual"


def test_calibration_cues_are_played_through_the_app(app):
    class Beeping(FakeTask):
        def __init__(self):
            super().__init__()
            self.cues = ["end"]

        def pop_cues(self):
            cues, self.cues = self.cues, []
            return cues

    played = []
    app.calibration = CalibrationFlow([Beeping()])
    app._cue = played.append
    pump(app)
    pump(app)
    assert played == ["end"]


def test_chimes_make_click_free_16_bit_tones_and_stay_silent_when_disabled():
    from array import array
    from rail_escape.sound import Chimes, TONES, tone

    samples = array("h")
    samples.frombytes(tone(TONES["end"], rate=8000))
    assert len(samples) == int(8000 * 0.16) + int(8000 * 0.30)
    assert abs(samples[0]) < 50 and abs(samples[-1]) < 500 and max(samples) > 10000
    stereo = array("h")
    stereo.frombytes(tone(((440.0, 0.01),), rate=8000, channels=2))
    assert len(stereo) == 2 * 80 and stereo[10] == stereo[11]
    chimes = Chimes(enabled=False)
    assert not chimes.enabled
    chimes.play("end")                                      # no device, no error


def test_escape_quits_during_calibration(calibrating):
    app, _ = calibrating
    pump(app, press(pygame.K_ESCAPE))
    assert not app.running


def test_keyboard_sources_need_no_calibration():
    assert not CalibrationFlow.from_sources(KeyboardForce(), KeyboardBrain()).available
    assert not CalibrationFlow.from_sources(None, None).available


def test_view_draws_the_calibration_screen(calibrating):
    from rail_escape.view import DOT_RED, GameView, WINDOW_SIZE

    app, _ = calibrating
    pygame.font.init()
    try:
        screen = pygame.Surface(WINDOW_SIZE)
        view = GameView(screen, app.game.track, seed=7)
        view.draw(app.game.snapshot(), app.input.status(), ())
        plain = pygame.image.tobytes(screen, "RGB")
        drawn = {}
        for visual in ("", "eyes_closed", "dot", "emg"):
            calibration = CalibrationScreen(("校正", "Calibration"), 2, 5, (("說明", "Instructions"),), None,
                                            (("R", "R"),), ("提示", "Note"), True, 0.5, 1.2, visual, True,
                                            ((("左手", "Left"), 0.6),), (0.05, 0.3, 0.5, 0.7), 1, 2)
            view.draw(app.game.snapshot(), app.input.status(), (), calibration=calibration, can_calibrate=True)
            drawn[visual] = pygame.image.tobytes(screen, "RGB")
            assert drawn[visual] != plain
        assert drawn["eyes_closed"] != drawn[""] and drawn["dot"] != drawn[""]
        showing = CalibrationScreen(("校正", "Calibration"), 2, 4, (), visual="dot", dot_visible=True)
        vanished = replace(showing, dot_visible=False)
        colours = []
        for calibration in (showing, vanished):
            view.draw(app.game.snapshot(), app.input.status(), (), calibration=calibration)
            colours.append(tuple(screen.get_at((640, 310)))[:3])
        assert colours[0] == DOT_RED                           # the red dot, at full red
        assert colours[1] == (6, 16, 18)                       # gone: only the dark well is left
        result = CalibrationScreen(("校正", "Calibration"), 2, 5, (("左手用力錄製完成", "Left flex recorded"),))
        view.draw(app.game.snapshot(), app.input.status(), (), calibration=result)
        without = pygame.image.tobytes(screen, "RGB")
        view.draw(app.game.snapshot(), app.input.status(), (),
                  calibration=replace(result, readings=((("放鬆 RMS", "Rest RMS"), 0.1), (("用力 RMS", "Flex RMS"), 0.79))))
        assert pygame.image.tobytes(screen, "RGB") != without   # the RMS results are drawn
    finally:
        pygame.font.quit()


def test_view_draws_shield_and_boost_effects_and_their_endings(app):
    from dataclasses import replace
    from rail_escape.view import GameView, WINDOW_SIZE

    pygame.font.init()
    try:
        screen = pygame.Surface(WINDOW_SIZE)
        view = GameView(screen, app.game.track, seed=7)
        base = replace(app.game.snapshot(), phase=GamePhase.RUNNING, elapsed=1.0)
        view.draw(base, app.input.status(), ())
        plain = pygame.image.tobytes(screen, "RGB")
        cart = base.cart_pos
        frames = (
            (replace(base, elapsed=1.1, shield_remaining=2.0, shield_reach=1.6), (GameEvent(EventKind.SHIELD, pos=cart),)),
            (replace(base, elapsed=1.2, shield_remaining=1.9, shield_reach=1.6), ()),
            (replace(base, elapsed=1.3, shield_remaining=0.3, shield_reach=1.6), ()),           # flickering
            (replace(base, elapsed=1.4), ()),                                                       # shatter
            (replace(base, elapsed=1.5, boost_remaining=1.0, boost_strength=2.2), (GameEvent(EventKind.BOOST, pos=cart),)),
            (replace(base, elapsed=1.6, boost_remaining=0.9, boost_strength=2.2), ()),
            (replace(base, elapsed=1.7), ()),                                                       # cut short: fizzle
        )
        endings = []
        for snapshot, events in frames:
            view.draw(snapshot, app.input.status(), events)
            assert pygame.image.tobytes(screen, "RGB") != plain
            endings.append([kind for kind, *_ in view._endings])
        assert "shatter" in endings[3] and "fizzle" in endings[6]
        view.draw(replace(base, elapsed=3.0), app.input.status(), ())                            # everything has faded
        assert view._endings == [] and view._effects == []
    finally:
        pygame.font.quit()


def test_clean_hud_is_the_default_and_keyboard_assist_adds_key_hints(app, monkeypatch):
    from rail_escape import view as view_module
    from rail_escape.view import GameView, WINDOW_SIZE

    pygame.font.init()
    try:
        drawn = {}
        for hints in (False, True):
            texts = []
            original = view_module.GameView._text
            monkeypatch.setattr(view_module.GameView, "_text",
                                lambda self, text, *a, **k: (texts.append(text), original(self, text, *a, **k)))
            view = GameView(pygame.Surface(WINDOW_SIZE), app.game.track, seed=7, key_hints=hints)
            for help_open in (False, True):
                view.draw(app.game.snapshot(), app.input.status(), (), help_open=help_open, can_calibrate=True)
            drawn[hints] = " | ".join(texts)
            monkeypatch.setattr(view_module.GameView, "_text", original)
        clean, assist = drawn[False], drawn[True]
        for gameplay_key in ("J", "F", "1  Relax", "Q / E", "1 / 2"):
            assert re.search(rf"(^|[\s|]){re.escape(gameplay_key)}([\s:：|]|$)", assist), gameplay_key
            assert not re.search(rf"(^|[\s|]){re.escape(gameplay_key)}([\s:：|]|$)", clean), gameplay_key
        assert "Stroop" not in clean and "Stroop" not in assist      # EEG never reports it: the HUD does not offer it
        for setting_key in ("Space", "R ", "C ", "H ", "Esc"):     # setting keys stay in both modes
            assert setting_key in clean and setting_key in assist
    finally:
        pygame.font.quit()


@pytest.mark.parametrize("hints", (False, True))
def test_start_button_offers_the_grip_and_space_only_in_keyboard_assist(app, monkeypatch, hints):
    from rail_escape import view as view_module
    from rail_escape.view import GameView, WINDOW_SIZE

    pygame.font.init()
    try:
        texts = spy_texts(monkeypatch, view_module)
        view = GameView(pygame.Surface(WINDOW_SIZE), app.game.track, seed=7, key_hints=hints)
        if hints:
            start = view.label("Space 或按住 F＋J 開始", "Space or hold F + J to start")
            resume = view.label("Space 或按住 F＋J 繼續", "Space or hold F + J to resume")
        else:
            start = view.label("雙手握緊開始", "Squeeze both hands to start")
            resume = view.label("雙手握緊繼續", "Squeeze both hands to resume")
        stale = (view.label("Space  開始", "Space  Start"), view.label("Space  繼續", "Space  Resume"),
                 view.label("先放鬆雙手", "Relax both hands"), view.label("先放開 F 與 J", "Release F and J"))

        pump(app, press(pygame.K_f))                 # a held key no longer blocks the button
        view.draw(app.game.snapshot(), app.input.status(), ())
        assert start in texts
        pump(app, release(pygame.K_f), *tap(pygame.K_SPACE))
        pump(app, *tap(pygame.K_SPACE))
        assert app.game.snapshot().phase is GamePhase.PAUSED
        view.draw(app.game.snapshot(), app.input.status(), ())
        assert resume in texts
        assert not set(stale) & set(texts)
    finally:
        pygame.font.quit()


def chaser_behind(snapshot, distance=40.0):
    """The snapshot with the Chaser ``distance`` units behind the cart, far off screen."""
    (cx, cy), (mx, my) = snapshot.cart_pos, snapshot.monster_pos
    norm = ((mx - cx) ** 2 + (my - cy) ** 2) ** 0.5
    return replace(snapshot, monster_pos=(cx + (mx - cx) / norm * distance, cy + (my - cy) / norm * distance))


def spy_texts(monkeypatch, view_module):
    texts = []
    original = view_module.GameView._text
    monkeypatch.setattr(view_module.GameView, "_text",
                        lambda self, text, *a, **k: (texts.append(text), original(self, text, *a, **k)))
    return texts


@pytest.mark.parametrize("hints", (False, True))
def test_hud_covers_at_most_40_percent_of_the_screen_during_play(app, monkeypatch, hints):
    from rail_escape import view as view_module
    from rail_escape.view import GameView, WINDOW_SIZE

    pygame.font.init()
    try:
        pump(app, *tap(pygame.K_SPACE))
        state = replace(chaser_behind(app.game.snapshot()), slow_remaining=1.5, brain=BrainState.STROOP)
        assert state.phase is GamePhase.RUNNING
        # Leave the world unpainted: whatever is drawn now is the HUD (top bar, brain row, cards, legend, marker).
        for name in ("_terrain", "_draw_cliff", "_draw_track", "_world_effects", "_draw_actors",
                     "_draw_fog", "_ability_air", "_world_callouts"):
            monkeypatch.setattr(view_module.GameView, name, lambda self, *a, **k: None)
        screen = pygame.Surface(WINDOW_SIZE)
        view = GameView(screen, app.game.track, seed=7, key_hints=hints)
        sentinel = (255, 0, 255)
        screen.fill(sentinel)
        view.draw(state, app.input.status(), (), can_calibrate=True)
        untouched = pygame.mask.from_threshold(screen, sentinel, (1, 1, 1, 255)).count()
        covered = 1 - untouched / (WINDOW_SIZE[0] * WINDOW_SIZE[1])
        assert 0.2 < covered <= 0.40, covered
    finally:
        pygame.font.quit()


def test_top_bar_shows_only_the_game_name_and_route_progress(app, monkeypatch):
    from rail_escape import view as view_module
    from rail_escape.view import GameView, WINDOW_SIZE

    pygame.font.init()
    try:
        pump(app, *tap(pygame.K_SPACE))
        hold(app, 30)
        state = app.game.snapshot()
        view = GameView(pygame.Surface(WINDOW_SIZE), app.game.track, seed=7)
        texts = spy_texts(monkeypatch, view_module)
        view._header(state)
        assert texts == [view.label("森林礦車逃脫", "Forest Rail Escape"), f"{state.progress:.0%}"]
    finally:
        pygame.font.quit()


def spy_sized_texts(monkeypatch, view_module):
    drawn = []
    original = view_module.GameView._text
    monkeypatch.setattr(view_module.GameView, "_text",
                        lambda self, text, x, y, size, *a, **k: (drawn.append((text, size)),
                                                                 original(self, text, x, y, size, *a, **k)))
    return drawn


def test_brain_bar_lists_relax_and_focus_tags_stroop_and_possession_at_card_text_size(app, monkeypatch):
    from rail_escape import view as view_module
    from rail_escape.view import GameView, LEFT_CARD, WINDOW_SIZE

    pygame.font.init()
    try:
        view = GameView(pygame.Surface(WINDOW_SIZE), app.game.track, seed=7)
        drawn = spy_sized_texts(monkeypatch, view_module)
        view._ability_card(LEFT_CARD, app.game.snapshot().left, keyboard=True)
        card_size = next(size for text, size in drawn if text == view.label("加速", "Boost"))
        state = app.game.snapshot()
        for changes in ({"brain": BrainState.RELAX}, {"brain": BrainState.FOCUS}, {"brain": BrainState.STROOP},
                        {"slow_remaining": 1.25}):
            drawn.clear()
            view._brain_row(replace(state, **changes), app.input.status())
            texts = [text for text, _ in drawn]
            assert "Relax" in texts and "Focus" in texts
            assert texts.count("Stroop") == (changes.get("brain") is BrainState.STROOP)
            possessed = [text for text in texts if text.startswith(view.label("附身", "Possessed"))]
            assert possessed == ([view.label("附身 1.2s", "Possessed 1.2s")] if "slow_remaining" in changes else [])
            assert {size for _, size in drawn} == {card_size}       # thinner bar, same text size as the boost card

        drawn.clear()
        pump(app, *tap(pygame.K_SPACE))
        view.draw(app.game.snapshot(), app.input.status(), ())
        assert not any("u/s" in text for text, _ in drawn)           # the cart's speed is not shown
    finally:
        pygame.font.quit()


def test_left_card_bar_shows_the_charge_falling_after_a_possession(app, monkeypatch):
    from rail_escape.view import GameView, LEFT_CARD, WINDOW_SIZE

    pygame.font.init()
    try:
        view = GameView(pygame.Surface(WINDOW_SIZE), app.game.track, seed=7)
        fills = []
        monkeypatch.setattr(view, "_cycle_bar", lambda rect, fill, color, *, tick=None: fills.append(fill))
        left = replace(app.game.snapshot().left, phase=WeaponPhase.COOLDOWN, draining=0.3,
                       cooldown_remaining=0.1, cooldown_total=0.2)
        view._ability_card(LEFT_CARD, left, keyboard=True)
        assert fills == [0.3]                                         # not the cooldown's 0.1 / 0.2
    finally:
        pygame.font.quit()


def test_bottom_hud_stacks_brain_bar_over_boost_beside_the_weapon_card():
    from rail_escape.view import BRAIN_ROW, LEFT_CARD, RIGHT_CARD

    assert BRAIN_ROW.height < LEFT_CARD.height                     # the state bar is the thinner one
    assert (BRAIN_ROW.x, BRAIN_ROW.width) == (LEFT_CARD.x, LEFT_CARD.width)
    assert BRAIN_ROW.bottom < LEFT_CARD.top
    assert (RIGHT_CARD.top, RIGHT_CARD.bottom) == (BRAIN_ROW.top, LEFT_CARD.bottom)
    assert RIGHT_CARD.width == LEFT_CARD.width and RIGHT_CARD.left > LEFT_CARD.right


@pytest.mark.parametrize("hints", (False, True))
def test_brain_bar_items_fit_even_with_both_tags(app, hints):
    from rail_escape.view import BRAIN_ROW, GameView, WINDOW_SIZE

    pygame.font.init()
    try:
        view = GameView(pygame.Surface(WINDOW_SIZE), app.game.track, seed=7, key_hints=hints)
        state = app.game.snapshot()
        for changes in ({}, {"brain": BrainState.STROOP}, {"slow_remaining": 9.9},
                        {"brain": BrainState.STROOP, "slow_remaining": 9.9}):
            items = view._brain_layout(replace(state, **changes), app.input.status())
            assert sum(style.startswith("chip") for *_, style in items) == 2      # Relax and Focus, always
            for text, rect, _ in items:
                assert BRAIN_ROW.contains(rect), (text, rect)
            if not changes:
                assert items[0][2] == "title"                        # the title shows whenever there is room
    finally:
        pygame.font.quit()


def test_off_screen_chaser_gets_an_edge_marker_with_the_chase_gap(app, monkeypatch):
    from rail_escape import view as view_module
    from rail_escape.view import GameView, MARKER_AREA, WINDOW_SIZE

    pygame.font.init()
    try:
        pump(app, *tap(pygame.K_SPACE))
        markers = []
        original = view_module.edge_marker
        monkeypatch.setattr(view_module, "edge_marker", lambda *a: markers.append(original(*a)) or markers[-1])
        screen = pygame.Surface(WINDOW_SIZE)
        view = GameView(screen, app.game.track, seed=7)

        near = app.game.snapshot()                               # the Chaser starts in view: no marker
        view.draw(near, app.input.status(), ())
        assert not markers or markers[-1] is None
        texts = spy_texts(monkeypatch, view_module)

        far = chaser_behind(near)
        view.draw(far, app.input.status(), ())
        x, y, angle = markers[-1]
        assert MARKER_AREA.collidepoint(x, y)
        assert f"{far.chase_gap:.1f} u" in texts
        region = pygame.Rect(round(x) - 30, round(y) - 30, 60, 60)
        marked = pygame.image.tobytes(screen.subsurface(region), "RGB")

        markers.clear()
        view._chaser_marker(replace(far, phase=GamePhase.WAITING))          # only during play
        assert markers == []
        monkeypatch.setattr(view_module.GameView, "_chaser_marker", lambda self, snapshot: None)
        view.draw(far, app.input.status(), ())
        assert pygame.image.tobytes(screen.subsurface(region), "RGB") != marked
    finally:
        pygame.font.quit()


def test_launcher_headless_renders_exactly_requested_frames_from_another_cwd():
    project = Path(__file__).resolve().parents[1]
    screenshot = project / ".work" / f"app-smoke-{uuid4().hex}.png"
    command = [sys.executable, "-B", str(project / "run_game.py"), "--headless"]
    try:
        result = subprocess.run(
            [*command, "--frames", "13", "--screenshot", str(screenshot), "--seed", "19", "--demo", "--keyboard-assist"],
            cwd=project.parent, capture_output=True, timeout=20,
            text=True, encoding="utf-8", env={**os.environ, "PYGAME_HIDE_SUPPORT_PROMPT": "1"},
        )
        assert result.returncode == 0, result.stderr
        assert re.search(r"\b13 frames\b", result.stdout)
        assert pygame.image.load(screenshot).get_size() == (1280, 720)
    finally:
        screenshot.unlink(missing_ok=True)
    unbounded = subprocess.run(command, cwd=project.parent, capture_output=True, timeout=20)
    assert unbounded.returncode == 2
