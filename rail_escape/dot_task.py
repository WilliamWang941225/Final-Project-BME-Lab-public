"""Focus calibration task: watch a still bright dot and press Space each time it dims.

During the focus recording the dot dims ``DIM_STEPS`` times at random moments
and never brightens again. A press within ``RESPONSE_WINDOW`` seconds of a dim
is a hit; any other press is a false press. The recording is kept only when
hits / (dims + false presses) reaches ``PASS_RATE``; otherwise the focus step
is recorded again. Pure logic: no pygame.
"""

from dataclasses import dataclass
from random import Random

DIM_STEPS = 6
RESPONSE_WINDOW = 1.0     # seconds after a dim in which a press is a hit
PASS_RATE = 0.8
LEAD = 1.5                # no dim during the first / last LEAD seconds of the recording
MIN_GAP = 2.0             # seconds between two dims; >= RESPONSE_WINDOW so response windows never overlap
DIM_STEP = 0.11           # brightness lost at each dim: 1.0 -> 0.34 after six dims


def schedule(duration: float, rng: Random, steps: int = DIM_STEPS) -> tuple[float, ...]:
    """Dim times (seconds after the start): one random moment in each of ``steps`` equal slots.

    Jitter inside a slot is limited so neighbouring dims stay at least MIN_GAP apart.
    A recording too short for ``steps`` such dims gets fewer.
    """
    span = duration - 2 * LEAD
    steps = min(steps, int(span // MIN_GAP))
    if steps <= 0:
        return ()
    slot = span / steps
    jitter = max(0.0, slot - MIN_GAP)
    return tuple(LEAD + i * slot + rng.uniform(0.0, jitter) for i in range(steps))


@dataclass(frozen=True, slots=True)
class DotResult:
    hits: int
    misses: int
    false_presses: int
    dims: int                 # dims shown before the recording ended

    @property
    def rate(self) -> float:
        total = self.dims + self.false_presses
        return self.hits / total if total else 0.0

    @property
    def passed(self) -> bool:
        return self.dims > 0 and self.rate >= PASS_RATE


class DotTask:
    """One focus recording's dot: its dim schedule, brightness and the player's presses."""

    def __init__(self, start: float, duration: float, rng: Random | None = None, *, steps: int = DIM_STEPS):
        self.start = start
        self.duration = duration
        self.onsets = schedule(duration, rng or Random(), steps)
        self._hit = [False] * len(self.onsets)
        self.false_presses = 0

    def dims_before(self, now: float) -> int:
        elapsed = now - self.start
        return sum(onset <= elapsed for onset in self.onsets)

    def brightness(self, now: float) -> float:
        """1.0 at the start; one DIM_STEP lower after each dim, never brighter again."""
        return 1.0 - DIM_STEP * self.dims_before(now)

    def press(self, now: float) -> bool:
        """Record a Space press. True for a hit, False for a false press."""
        elapsed = now - self.start
        for i, onset in enumerate(self.onsets):
            if not self._hit[i] and onset <= elapsed <= onset + RESPONSE_WINDOW:
                self._hit[i] = True
                return True
        self.false_presses += 1
        return False

    def result(self, now: float) -> DotResult:
        """Score the dims shown before ``now`` (the recording may end before the last one)."""
        elapsed = now - self.start
        shown = [hit for onset, hit in zip(self.onsets, self._hit) if onset <= elapsed]
        hits = sum(shown)
        return DotResult(hits, len(shown) - hits, self.false_presses, len(shown))
