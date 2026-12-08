"""P(Focus) -> Focus / Relax: the state follows the direction of P(Focus) between lo and hi (BUG.md 12/08)."""
import pytest

pytest.importorskip("sklearn")
pytest.importorskip("joblib")

from rail_escape.signal_input.realtime_focus import next_state  # noqa: E402

HI, LO = 0.8, 0.65


def run(values, hi=HI, lo=LO):
    state, previous, states = None, None, []
    for p in values:
        state = next_state(state, previous, p, hi, lo)
        previous = p
        states.append(state)
    return states


def test_bug_report_sequence_gives_the_proposed_states():
    p = [0.90, 0.91, 0.87, 0.80, 0.53, 0.42, 0.37, 0.71, 0.72, 0.85, 0.88, 0.91]
    expected = ["Focus", "Focus", "Focus", "Relax", "Relax", "Relax", "Relax",
                "Focus", "Focus", "Focus", "Focus", "Focus"]
    assert run(p) == expected


def test_first_reading_uses_hi():
    assert run([0.80]) == ["Focus"]
    assert run([0.79]) == ["Relax"]


def test_between_lo_and_hi_the_direction_decides():
    assert run([0.90, 0.75, 0.70]) == ["Focus", "Relax", "Relax"]          # falling below hi
    assert run([0.30, 0.66, 0.70]) == ["Relax", "Focus", "Focus"]          # rising above lo
    assert run([0.30, 0.66, 0.66]) == ["Relax", "Focus", "Focus"]          # flat: keep


def test_outside_the_band_the_state_is_fixed():
    assert run([0.30, 0.50, 0.60]) == ["Relax", "Relax", "Relax"]          # rising but below lo
    assert run([0.95, 0.90, 0.85]) == ["Focus", "Focus", "Focus"]          # falling but above hi
