"""Stable identities and Eastern release times for the five approved Colab boards."""
from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class NotebookSlot:
    key: str
    report: str
    title: str
    weekday: int
    hour: int

    def target(self, now):
        local = now.astimezone(ET)
        return local.replace(hour=self.hour, minute=0, second=0, microsecond=0)

    def due(self, now):
        local = now.astimezone(ET)
        return local.weekday() == self.weekday and local >= self.target(now)


SLOTS = (
    NotebookSlot("notebook-xg", "xG", "FPL Expected Goals (xG)", 6, 17),
    NotebookSlot("notebook-defcon", "DEFCON", "FPL Defensive Contributions", 6, 20),
    NotebookSlot("notebook-game-state", "GAME_STATE", "FPL Game State", 0, 7),
    NotebookSlot("notebook-opponent-exploit", "OPPONENT_EXPLOIT", "Opponent Exploit Matrix", 0, 11),
    NotebookSlot("notebook-chip-strategy", "CHIP_STRATEGY", "FPL Chip Strategy", 0, 15),
)
BY_KEY = {slot.key: slot for slot in SLOTS}
