"""Focus calibration task: watch a red dot and press Space each time it vanishes.

During a focus recording the dot vanishes instantly at random moments (at most
``VANISHES`` times) and stays gone until Space is pressed; the press brings the
same red dot back. A press within ``RESPONSE_WINDOW`` seconds of the vanish is
a hit, a later one a miss, and a press while the dot is showing a false press.
The next vanish comes a random ``GAP`` after the dot is back (or after the
start), never in the last ``TAIL`` seconds. The recording is kept only when
hits / (vanishes + false presses) reaches ``PASS_RATE``; otherwise the focus
stage is recorded again. Pure logic: no pygame.
"""

from dataclasses import dataclass
from random import Random

VANISHES = 6              # at most this many vanishes per recording
RESPONSE_WINDOW = 1.0     # seconds after a vanish in which a press is a hit
PASS_RATE = 0.8
GAP = (1.5, 3.0)          # seconds the dot shows before it vanishes (random in this range)
TAIL = 1.5                # no vanish during the last TAIL seconds; >= RESPONSE_WINDOW


@dataclass(frozen=True, slots=True)
class DotResult:
    hits: int
    misses: int               # answered late, or still hidden when the recording ended
    false_presses: int
    vanishes: int             # vanishes shown before the recording ended

    @property
    def rate(self) -> float:
        total = self.vanishes + self.false_presses
        return self.hits / total if total else 0.0

    @property
    def passed(self) -> bool:
        return self.vanishes > 0 and self.rate >= PASS_RATE


class DotTask:
    """One focus recording's dot: when it vanishes, whether it is showing, and the player's presses."""

    def __init__(self, start: float, duration: float, rng: Random | None = None, *, count: int = VANISHES):
        self.start = start
        self.duration = duration
        self.count = count
        self._rng = rng or Random()
        self.answered: list[tuple[float, float]] = []   # (vanish, press) in seconds after the start
        self.false_presses = 0
        self.next_onset: float | None = self._schedule(0.0)

    def _schedule(self, after: float) -> float | None:
        """The next vanish, a random GAP after ``after``; None when no more fit in the recording."""
        if len(self.answered) >= self.count:
            return None
        onset = after + self._rng.uniform(*GAP)
        return onset if onset <= self.duration - TAIL else None

    def hidden(self, now: float) -> bool:
        return self.next_onset is not None and now - self.start >= self.next_onset

    def visible(self, now: float) -> bool:
        return not self.hidden(now)

    def press(self, now: float) -> bool:
        """Record a Space press. True for a hit; a late answer or a press on a showing dot is False."""
        if not self.hidden(now):
            self.false_presses += 1
            return False
        elapsed = now - self.start
        onset = self.next_onset
        self.answered.append((onset, elapsed))
        self.next_onset = self._schedule(elapsed)      # the dot is back; schedule the next vanish
        return elapsed - onset <= RESPONSE_WINDOW

    def result(self, now: float) -> DotResult:
        """Score the recording at ``now``; a vanish still unanswered then counts as a miss."""
        hits = sum(press - onset <= RESPONSE_WINDOW for onset, press in self.answered)
        pending = int(self.hidden(now))
        vanishes = len(self.answered) + pending
        return DotResult(hits, vanishes - hits, self.false_presses, vanishes)
