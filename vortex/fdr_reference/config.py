"""Load the versioned, single-source configuration."""
import json
from pathlib import Path
from typing import Any


def load(path: Path | None = None) -> dict[str, Any]:
    """Return the model and export parameters, rejecting invalid rating bands."""
    config = json.loads((path or Path(__file__).with_name("config.json")).read_text())
    for name in ("attack_thresholds", "defence_thresholds"):
        bands = config["probability"][name]
        if len(bands) != 4 or bands != sorted(set(bands), reverse=True):
            raise ValueError(f"Expected four strictly descending {name}")
    return config
