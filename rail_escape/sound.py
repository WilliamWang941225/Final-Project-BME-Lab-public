"""Short generated tones for cues the player hears with their eyes closed.

The tones are synthesized with the standard library (no audio files, no numpy).
Without an audio device, or with ``enabled=False`` (headless runs, tests), every
cue is silently ignored.
"""

from array import array
from math import pi, sin

import pygame

RATE = 44100
VOLUME = 0.35
# cue -> notes (Hz, seconds): two rising notes for "the relax recording is over, open your eyes".
TONES = {"end": ((660.0, 0.16), (990.0, 0.30))}


def tone(notes, rate: int = RATE, channels: int = 1) -> bytes:
    """Signed 16-bit samples of the notes, with short fades so they do not click."""
    samples = array("h")
    attack, release = 0.01 * rate, 0.04 * rate
    for frequency, seconds in notes:
        count = int(rate * seconds)
        for i in range(count):
            envelope = min(1.0, i / attack, (count - i) / release)
            value = int(32767 * VOLUME * envelope * sin(2 * pi * frequency * i / rate))
            samples.extend([value] * channels)
    return samples.tobytes()


class Chimes:
    def __init__(self, enabled: bool = True):
        self._sounds: dict[str, pygame.mixer.Sound] = {}
        if not enabled:
            return
        try:
            if not pygame.mixer.get_init():
                pygame.mixer.init(frequency=RATE, size=-16, channels=1)
            rate, size, channels = pygame.mixer.get_init()
            if size != -16:
                return                                    # the device would not take 16-bit samples
            for name, notes in TONES.items():
                self._sounds[name] = pygame.mixer.Sound(buffer=tone(notes, rate, channels))
        except pygame.error:                              # no audio device
            self._sounds.clear()

    @property
    def enabled(self) -> bool:
        return bool(self._sounds)

    def play(self, cue: str):
        sound = self._sounds.get(cue)
        if sound is not None:
            sound.play()
