"""Apply authored revisions from the desktop preview's own .sb3, without reloading it."""

from __future__ import annotations

import json
import os
import stat
import zlib
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING
from zipfile import BadZipFile, ZipFile

from .project import authored_properties

if TYPE_CHECKING:
    from .runtime import Engine


def _revision(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size


class LiveProject:
    """Follow atomic replacement of a single archive, never another launch's path."""

    def __init__(self, path: str | Path) -> None:
        payload = Path(path)
        root = payload.parent.resolve()
        resolved = (root / payload.name).resolve()
        self.path = resolved if resolved.is_relative_to(root) else root / payload.name
        self._seen: tuple[int, ...] | None = None

    def refresh(self, engine: Engine) -> None:
        try:
            info = self.path.lstat()
            revision = _revision(info)
            if revision == self._seen or not stat.S_ISREG(info.st_mode):
                return
            if self.path.resolve(strict=True) != self.path:
                return
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
            with os.fdopen(os.open(self.path, flags), "rb") as source:
                if _revision(os.fstat(source.fileno())) != revision:
                    return
                with ZipFile(source) as archive:
                    manifest = json.loads(archive.read("project.json"))
                if _revision(os.fstat(source.fileno())) != revision:
                    return
        except OSError:
            # The editor may be replacing the file; leave the last good scene alone.
            return
        except (BadZipFile, KeyError, ValueError, RuntimeError, zlib.error) as error:
            self._seen = revision
            engine.warn(f"Ignoring invalid live Scratch revision: {error}")
            return
        self._seen = revision
        entries = manifest.get("targets") if isinstance(manifest, dict) else None
        if not isinstance(entries, list) or not any(isinstance(entry, dict) and entry.get("isStage") for entry in entries):
            engine.warn("Ignoring invalid live Scratch revision: expected a stage")
            return
        if _apply_inspector(engine, entries):
            engine.invalidate_frame()


def _apply_inspector(engine: Engine, entries: list) -> bool:
    # Scratch sprite names are the project-level identifier; clones are never
    # recipients. Refuse ambiguous names rather than editing the wrong sprite.
    sprites = [sprite for sprite in engine.project.sprites if not sprite.is_clone]
    running_counts = Counter(sprite.name for sprite in sprites)
    authored = {}
    for entry in entries:
        if isinstance(entry, dict) and not entry.get("isStage") and isinstance(name := entry.get("name"), str):
            authored[name] = entry if name not in authored else None
    changed = False
    for sprite in sprites:
        entry = authored.get(sprite.name)
        if entry is not None and running_counts[sprite.name] == 1:
            changed |= sprite.apply_authored_properties(authored_properties(entry))
    return changed
