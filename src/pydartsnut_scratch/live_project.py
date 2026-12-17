"""Apply authored revisions from the desktop preview's own .sb3, without reloading it."""

from __future__ import annotations

import json
import os
import stat
import zlib
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING
from zipfile import BadZipFile, ZipFile

from .costume import Costume, CostumeError, CostumeSpec, decode_costume
from .project import Target, authored_costume, authored_properties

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
                    plans = _prepare(engine, manifest, archive)
                if _revision(os.fstat(source.fileno())) != revision or _revision(self.path.lstat()) != revision:
                    return
        except OSError:
            # The editor may be replacing the file; leave the last good scene alone.
            return
        except (BadZipFile, CostumeError, KeyError, OverflowError, TypeError, ValueError, RuntimeError, zlib.error) as error:
            self._seen = revision
            engine.warn(f"Ignoring invalid live Scratch revision: {error}")
            return
        self._seen = revision
        if _apply(engine, plans):
            engine.invalidate_frame()


@dataclass
class _TargetRevision:
    target: Target
    properties: dict | None
    costumes: list[Costume]
    authored_index: int


def _prepare(engine: Engine, manifest: object, archive: ZipFile) -> list[_TargetRevision]:
    entries = manifest.get("targets") if isinstance(manifest, dict) else None
    if not isinstance(entries, list) or any(not isinstance(entry, dict) for entry in entries):
        raise ValueError("expected Scratch targets")
    stages = [entry for entry in entries if entry.get("isStage")]
    if len(stages) != 1:
        raise ValueError("expected one stage")

    def read(name: str) -> bytes | None:
        try:
            return archive.read(name)
        except KeyError:
            return None

    def version(name: str) -> tuple[int, int] | None:
        try:
            info = archive.getinfo(name)
        except KeyError:
            return None
        return info.file_size, info.CRC

    # Refuse ambiguous sprite names. Clones have their own runtime state and
    # share the original's artwork list, never its authored properties.
    originals = [sprite for sprite in engine.project.sprites if not sprite.is_clone]
    counts = Counter(sprite.name for sprite in originals)
    authored = {}
    for entry in entries:
        if not entry.get("isStage") and isinstance(name := entry.get("name"), str):
            authored[name] = entry if name not in authored else None

    owners = [(engine.project.stage, stages[0])]
    owners.extend((sprite, entry) for sprite in originals
                  if counts[sprite.name] == 1 and (entry := authored.get(sprite.name)) is not None)
    plans = []
    for target, entry in owners:
        previous = {costume.spec: costume for costume in target.costumes}
        costumes = []
        raw_costumes = entry.get("costumes")
        if raw_costumes is not None and (
            not isinstance(raw_costumes, list) or any(not isinstance(raw, dict) for raw in raw_costumes)
        ):
            raise ValueError("expected Scratch costumes")
        for index, raw in enumerate(raw_costumes or ()):
            spec = CostumeSpec.from_entry(raw)
            # Imported entries can share both the same source and name.
            costume = target.costumes[index] if index < len(target.costumes) else None
            if costume is None or costume.spec != spec:
                costume = previous.get(spec)
            if costume is None or any(version(name) != old for name, old in costume.members.items()):
                costume = decode_costume(spec, read)
            costumes.append(costume)
        properties = None if target.is_stage else authored_properties(entry)
        plans.append(_TargetRevision(target, properties, costumes, authored_costume(entry, len(costumes))))
    return plans


def _apply(engine: Engine, plans: list[_TargetRevision]) -> bool:
    updates = {}
    changed = False
    for plan in plans:
        target = plan.target
        target.set_authored_costume(plan.authored_index)
        if plan.properties is not None:
            changed |= target.apply_authored_properties(plan.properties)
        if len(target.costumes) == len(plan.costumes) and all(
            old is new for old, new in zip(target.costumes, plan.costumes)
        ):
            continue
        by_identity = {id(costume): i for i, costume in enumerate(plan.costumes)}
        by_name = {costume.name: i for i, costume in enumerate(plan.costumes)}
        counts = Counter(costume.name for costume in plan.costumes)
        indices = []
        for index, old in enumerate(target.costumes):
            next_index = by_identity.get(id(old))
            if next_index is None and counts[old.name] == 1:
                next_index = by_name[old.name]
            if next_index is None:
                # A rename still occupies its slot; if the slot is gone use the authored default.
                next_index = index if len(target.costumes) == len(plan.costumes) else plan.authored_index
            indices.append(next_index)
        updates[id(target.costumes)] = (target.costumes, plan.costumes, indices, plan.authored_index)

    if updates:
        for instance in engine.project.targets():
            update = updates.get(id(instance.costumes))
            if update is not None:
                _, _, indices, authored_index = update
                instance.current_costume = (
                    indices[min(max(instance.current_costume, 0), len(indices) - 1)] if indices else authored_index
                )
        for shared, costumes, _, _ in updates.values():
            shared[:] = costumes
    return changed or bool(updates)
