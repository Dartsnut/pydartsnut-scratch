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
from .project import Target, authored_costume, authored_properties, validate_extensions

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
    name: str
    properties: dict | None
    costumes: list[Costume]
    authored_index: int
    managed_costumes: bool


def _prepare(engine: Engine, manifest: object, archive: ZipFile) -> list[_TargetRevision]:
    if not isinstance(manifest, dict):
        raise ValueError("expected a Scratch manifest object")
    validate_extensions(manifest)
    entries = manifest.get("targets")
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

    # A managed target is never matched by its editable name. For external
    # revisions without IDs, retain the legacy unique-name lookup.
    originals = [sprite for sprite in engine.project.sprites if not sprite.is_clone]
    ids = Counter(sprite.authored_id for sprite in originals)
    names = Counter(sprite.name for sprite in originals)
    authored_ids = {}
    authored_names = {}
    for entry in entries:
        if entry.get("isStage") or not isinstance(name := entry.get("name"), str):
            continue
        key = entry.get("dartsnutTargetId")
        if isinstance(key, str):
            authored_ids[key] = entry if key not in authored_ids else None
        else:
            authored_names[name] = entry if name not in authored_names else None

    owners = [(engine.project.stage, stages[0])]
    for sprite in originals:
        if sprite.authored_id in authored_ids:
            entry = authored_ids[sprite.authored_id] if ids[sprite.authored_id] == 1 else None
        else:
            entry = authored_names.get(sprite.name) if names[sprite.name] == 1 else None
        if entry is not None:
            owners.append((sprite, entry))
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
            spec = CostumeSpec.from_entry(raw, index)
            # Imported entries can share both the same source and name.
            costume = target.costumes[index] if index < len(target.costumes) else None
            if costume is None or costume.spec != spec:
                costume = previous.get(spec)
            if costume is None or any(version(name) != old for name, old in costume.members.items()):
                costume = decode_costume(spec, read)
            costumes.append(costume)
        properties = None if target.is_stage else authored_properties(entry)
        plans.append(_TargetRevision(
            target, entry.get("name") or target.name, properties, costumes, authored_costume(entry, len(costumes)),
            bool(raw_costumes) and all(isinstance(raw.get("dartsnutCostumeId"), str) for raw in raw_costumes),
        ))
    return plans


def _apply(engine: Engine, plans: list[_TargetRevision]) -> bool:
    updates = {}
    renames = {}
    backdrop_renames = {}
    sprite_renames = {}
    changed = False
    for plan in plans:
        target = plan.target
        target.set_authored_costume(plan.authored_index)
        if plan.properties is not None:
            changed |= target.apply_authored_properties(plan.properties)
            if target.name != plan.name:
                sprite_renames[target.name] = plan.name
                target.name = plan.name
                changed = True
        if len(target.costumes) == len(plan.costumes) and all(
            old is new for old, new in zip(target.costumes, plan.costumes)
        ):
            continue
        by_identity = {id(costume): i for i, costume in enumerate(plan.costumes)}
        by_name = {costume.name: i for i, costume in enumerate(plan.costumes)}
        counts = Counter(costume.name for costume in plan.costumes)
        old_names = Counter(costume.name.strip().lower() for costume in target.costumes)
        by_id = {}
        if plan.managed_costumes:
            for i, costume in enumerate(plan.costumes):
                key = costume.spec.authored_id
                by_id[key] = i if key not in by_id else None
        indices = []
        renamed = {}
        for index, old in enumerate(target.costumes):
            next_index = by_id.get(old.spec.authored_id) if old.spec is not None else None
            if next_index is None:
                next_index = by_identity.get(id(old))
            if next_index is None and not plan.managed_costumes and counts[old.name] == 1:
                next_index = by_name[old.name]
            if next_index is not None:
                name = plan.costumes[next_index].name
                key = old.name.strip().lower()
                if name != old.name and old_names[key] == 1:
                    renamed[key] = name
            elif not plan.managed_costumes and len(target.costumes) == len(plan.costumes):
                next_index = index
            else:
                next_index = plan.authored_index
            indices.append(next_index)
        if renamed:
            if target.is_stage:
                backdrop_renames = renamed
            else:
                renames[id(target)] = renamed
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
    if sprite_renames or renames or backdrop_renames:
        for target in engine.project.targets():
            if target.original is not None:
                target.name = target.original.name
                continue  # The original owns the shared block map.
            _repair_names(target, renames.get(id(target), {}), backdrop_renames, sprite_renames)
    return changed or bool(updates)


def _repair_names(target: Target, costumes: dict, backdrops: dict, sprites: dict) -> None:
    appearance_fields = {
        "looks_costume": ("COSTUME", costumes), "looks_backdrops": ("BACKDROP", backdrops),
        "event_whenbackdropswitchesto": ("BACKDROP", backdrops),
    }
    appearance_inputs = {
        "looks_switchcostumeto": ("COSTUME", costumes),
        "looks_switchbackdropto": ("BACKDROP", backdrops), "looks_switchbackdroptoandwait": ("BACKDROP", backdrops),
    }
    sprite_fields = {
        "motion_goto_menu": "TO", "motion_glideto_menu": "TO", "motion_pointtowards_menu": "TOWARDS",
        "control_create_clone_of_menu": "CLONE_OPTION", "sensing_touchingobjectmenu": "TOUCHINGOBJECTMENU",
        "sensing_distancetomenu": "DISTANCETOMENU", "sensing_of_object_menu": "OBJECT",
    }
    for block in target.blocks.values():
        opcode = block.get("opcode")
        if not isinstance(opcode, str):
            continue
        fields = block.get("fields")
        if isinstance(fields, dict):
            if opcode in appearance_fields:
                field, names = appearance_fields[opcode]
                slot = fields.get(field)
                if isinstance(slot, list) and slot and isinstance(slot[0], str):
                    slot[0] = names.get(slot[0].strip().lower(), slot[0])
            elif opcode in sprite_fields:
                slot = fields.get(sprite_fields[opcode])
                if isinstance(slot, list) and slot and isinstance(slot[0], str):
                    slot[0] = sprites.get(slot[0], slot[0])
        inputs = block.get("inputs")
        if opcode in appearance_inputs and isinstance(inputs, dict):
            field, names = appearance_inputs[opcode]
            slots = inputs.get(field)
            if isinstance(slots, list):
                for literal in slots[1:3]:
                    if isinstance(literal, list) and len(literal) >= 2 and literal[0] == 10 and isinstance(literal[1], str):
                        literal[1] = names.get(literal[1].strip().lower(), literal[1])
