"""Domain API for Forest Rail Escape."""

from .geometry import AttackArea, AttackPattern, AttackShape, AttackStrategy, Track
from .model import (
    BrainState,
    EventKind,
    GameConfig,
    GameEvent,
    GamePhase,
    GameSnapshot,
    GameStats,
    Ghost,
    Hand,
    InputFrame,
    WeaponDefinition,
    WeaponPhase,
    WeaponSnapshot,
)
from .simulation import GameSimulation

__all__ = [
    "AttackArea", "AttackPattern", "AttackShape", "AttackStrategy", "BrainState", "EventKind", "GameConfig", "GameEvent",
    "GamePhase", "GameSimulation", "GameSnapshot", "GameStats", "Ghost", "Hand", "InputFrame", "Track",
    "WeaponDefinition", "WeaponPhase", "WeaponSnapshot",
]
