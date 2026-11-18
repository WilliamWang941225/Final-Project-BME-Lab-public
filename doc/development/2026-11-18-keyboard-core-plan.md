# Keyboard Core Implementation Plan

Goal: implement the approved Plan B game core and a keyboard-playable pygame-ce presentation in Final_Project. This delivery excludes EEG/EMG hardware, TCP, Tiled import, full replay and final art; the domain/input seams remain compatible with those later stages.

Architecture: pure Python model/geometry/weapons/simulation, with a pygame-only input and presentation layer. One fixed-step simulation owns state. Signal-style normalized samples carry timestamps independently from drawing.

Tech: Python 3.12, pygame-ce, Shapely, pytest. Preserve all existing doc/ contents.

## Global constraints

- Core modules never import pygame. Both hands have independent full-charge/release weapons. Mean strength freezes at ready. Early release cancels. Force affects range, not recoil.
- Relax/Focus/Stroop set fast/mid/slow cart target speeds. Monster follows the same track at fixed speed. Arc-length capture, backward recoil clamped at zero, correct ghost tags, temporary nonstacking slow, win/loss/restart.
- Pause/focus loss/stall cancels charging/ready, freezes cooldown and world, and disarms hands until fresh neutral input. No stale attacks after resume.
- Presentation is a readable fixed isometric procedural forest with basic shapes, not final assets. HUD and controls must make the mock input explicit.
- Scope is playable local mock input, not a networking implementation. No training/model or course-data changes.

## Tasks

1. Core: task-1-core.md. Write behavioral tests first, observe RED, implement model/geometry/weapons/simulation, pass full tests; independent review.
2. Playable app: task-2-app.md. Write keyboard/application tests first, implement input, fixed-step host and renderer, launch/config/docs; independent review.
3. Integration: deterministic gameplay smoke, offscreen screenshot inspection, fresh full-project pytest, compile/import checks, final independent review and regression fixes.

## Review focus

- Release immediately before full charge and repeated strength samples must not create false attacks.
- Pause/restart/window focus loss with a held key must not rearm it accidentally.
- Recoil and simultaneous attacks must not change outcome by hand order.
- Contact/capture near track bends and at the endpoint use the correct coordinate rules.
- Terminal phases, restart and non-project working directories remain usable.

## Execution adaptation

The user explicitly selected Final_Project. This folder is not a Git checkout, so work is done in a new rail_escape package in place; do not initialize Git, make commits or create a separate worktree. Record tests/reviews in .work/keyboard-core. The approved conversational Plan B plus this scoped plan is the specification. Core interfaces are finalized before the app task starts.
