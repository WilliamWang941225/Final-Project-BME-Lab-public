"""FocusEngine.calibrate: the in-game calibration's two segments per class (BUG.md 12/09-1)."""
import numpy as np
import pytest

pytest.importorskip("scipy")
pytest.importorskip("sklearn")
joblib = pytest.importorskip("joblib")

from rail_escape.signal_input import bci_core as core                   # noqa: E402
from rail_escape.signal_input.realtime_focus import HERE as SRC, FocusEngine  # noqa: E402

FS = 512


def segment(rng, alpha, seconds=20):
    """A 512 Hz recording: a 10 Hz sine of amplitude ``alpha`` + a 20 Hz sine + noise + DC offset."""
    t = np.arange(FS * seconds) / FS
    return alpha * np.sin(2 * np.pi * 10 * t) + 6 * np.sin(2 * np.pi * 20 * t) + rng.normal(0, 5, len(t)) + 100


@pytest.fixture
def bundle():
    return joblib.load(SRC / "focus_relax_model_3s.joblib")


def test_each_segment_drops_its_own_transition_and_no_window_spans_two(bundle):
    rng = np.random.default_rng(3)
    relax = [segment(rng, 25), segment(rng, 25)]
    focus = [segment(rng, 6), segment(rng, 6)]
    engine = FocusEngine(bundle)
    n = engine.calibrate(relax, focus)

    def windows(seg):
        return len(core.recording_to_features(seg[3 * FS:], engine.window_seconds, engine.overlap_ratio,
                                              engine.mode, engine.nperseg))

    assert n == sum(windows(seg) for seg in (*relax, *focus))
    assert engine.personal is not None
    # The same data joined into one recording per class keeps more (it drops 3 s once and spans the joint).
    joined = FocusEngine(bundle).calibrate(np.concatenate(relax), np.concatenate(focus))
    assert joined > n


def test_a_single_recording_per_class_still_works(bundle):
    rng = np.random.default_rng(4)
    engine = FocusEngine(bundle)
    assert engine.calibrate(segment(rng, 25, 40), segment(rng, 6, 40)) > 0


def test_too_little_data_is_rejected_per_class(bundle):
    rng = np.random.default_rng(5)
    with pytest.raises(ValueError):
        FocusEngine(bundle).calibrate([segment(rng, 25, 4), segment(rng, 25, 4)], [segment(rng, 6, 20)])
