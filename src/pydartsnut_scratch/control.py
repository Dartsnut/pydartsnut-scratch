"""The control file the app writes: ``<data-store>/control.json``."""

from __future__ import annotations

import json
from pathlib import Path

ACTIONS = ("greenflag", "stop")


class ControlFile:
    """Poll a control file; apply each ``seq`` exactly once."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.seq = -1

    def poll(self) -> list[str]:
        try:
            data = json.loads(self.path.read_text())
        except (OSError, ValueError):
            return []
        seq = data.get("seq") if isinstance(data, dict) else None
        if not isinstance(seq, int) or seq <= self.seq:
            return []
        self.seq = seq
        action = data.get("action")
        return [action] if action in ACTIONS else []
