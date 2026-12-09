"""realtime_focus.py output modes: fast is the default, --slow is the old 1 s smoothed output (BUG.md 12/09)."""
import pytest

pytest.importorskip("sklearn")
pytest.importorskip("joblib")

from rail_escape.signal_input.realtime_focus import DEFAULT_MODE, MODES, apply_mode, build_parser  # noqa: E402

FAST = (0.5, 1.0, 0.85, 0.65)
SLOW = (1.0, 0.5, 0.8, 0.65)


def parse(*argv):
    args = apply_mode(build_parser().parse_args(list(argv)))
    return args.mode, (args.hop, args.ema, args.hi, args.lo)


def test_presets():
    assert DEFAULT_MODE == "fast"
    assert tuple(MODES["fast"].values()) == FAST
    assert tuple(MODES["slow"].values()) == SLOW


def test_fast_is_the_default_and_fast_flag_is_kept():
    assert parse() == ("fast", FAST)
    assert parse("--fast") == ("fast", FAST)


def test_slow_restores_the_old_defaults():
    assert parse("--slow") == ("slow", SLOW)


def test_explicit_values_override_the_mode():
    assert parse("--slow", "--hi", "0.9") == ("slow", (1.0, 0.5, 0.9, 0.65))
    assert parse("--fast", "--hop", "0.25", "--ema", "0.7") == ("fast", (0.25, 0.7, 0.85, 0.65))


def test_fast_and_slow_are_exclusive():
    with pytest.raises(SystemExit):
        build_parser().parse_args(["--fast", "--slow"])
