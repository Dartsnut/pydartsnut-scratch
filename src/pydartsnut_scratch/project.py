"""Load a .sb3 into targets and rasterised costumes."""

from __future__ import annotations

import json
import sys
import zipfile
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path

from .audio import decode_wav
from .costume import Costume, CostumeError, asset_member, load_costume


class ProjectError(Exception):
    """A project that cannot be opened; the message is shown to the user."""


CLONE_LIMIT = 300

_SPRITE_DEFAULTS = {
    "x": 0.0, "y": 0.0, "size": 100.0, "direction": 90.0,
    "visible": True, "rotation_style": "all around",
}


def authored_properties(entry: dict) -> dict:
    properties = {}
    for key, default in _SPRITE_DEFAULTS.items():
        value = entry.get("rotationStyle" if key == "rotation_style" else key)
        if key == "visible":
            valid = isinstance(value, bool)
        elif key == "rotation_style":
            valid = value in ("all around", "left-right", "don't rotate")
        else:
            valid = (type(value) in (int, float) and abs(value) <= sys.float_info.max
                     and (key != "size" or value >= 0))
            if valid:
                value = float(value)
        properties[key] = value if valid else default
    return properties


def authored_costume(entry: dict, count: int) -> int:
    return min(max(int(entry.get("currentCostume") or 0), 0), max(0, count - 1))


@dataclass
class Sound:
    """A sound's headless duration and optional embedded WAV asset."""

    name: str
    seconds: float = 0.0
    _wav: bytes | None = field(default=None, repr=False, compare=False)

    @cached_property
    def samples(self) -> tuple[bytes, int, int] | None:
        asset, self._wav = self._wav, None
        return decode_wav(asset) if asset is not None else None


@dataclass
class Target:
    name: str
    is_stage: bool = False
    x: float = 0.0
    y: float = 0.0
    direction: float = 90.0
    size: float = 100.0
    visible: bool = True
    rotation_style: str = "all around"
    current_costume: int = 0
    layer_order: int = 0
    costumes: list[Costume] = field(default_factory=list)
    sounds: list[Sound] = field(default_factory=list)
    sound_volume: float = 100.0
    sound_effects: dict[str, float] = field(default_factory=dict)
    blocks: dict[str, dict] = field(default_factory=dict)
    variables: dict[str, list] = field(default_factory=dict)
    lists: dict[str, list] = field(default_factory=dict)
    bubble: str = ""
    effects: dict[str, float] = field(default_factory=dict)
    pen_down: bool = False
    pen_last: tuple[float, float] | None = None
    is_clone: bool = False
    original: Target | None = None
    authored_id: str | None = None
    _saved: tuple | None = None

    @property
    def costume(self) -> Costume | None:
        if not self.costumes:
            return None
        return self.costumes[min(max(self.current_costume, 0), len(self.costumes) - 1)]

    def save_state(self) -> None:
        """Snapshot what a green flag restores."""
        self._saved = (
            {key: getattr(self, key) for key in _SPRITE_DEFAULTS},
            self.current_costume,
            self.bubble,
            dict(self.effects),
            {key: [entry[0], entry[1]] for key, entry in self.variables.items()},
            {key: [entry[0], list(entry[1])] for key, entry in self.lists.items()},
        )

    def apply_authored_properties(self, properties: dict) -> bool:
        if self._saved is None:
            return False
        authored = self._saved[0]
        changed = False
        for key, value in properties.items():
            if authored[key] != value:
                authored[key] = value
                setattr(self, key, value)
                changed = True
        return changed

    def set_authored_costume(self, index: int) -> None:
        if self._saved is not None and self._saved[1] != index:
            self._saved = (self._saved[0], index, *self._saved[2:])

    def restore(self) -> None:
        if self._saved is None:
            return
        (
            authored,
            self.current_costume,
            self.bubble,
            effects,
            variables,
            lists,
        ) = self._saved
        for key, value in authored.items():
            setattr(self, key, value)
        self.effects = dict(effects)
        self.lists = {key: [entry[0], list(entry[1])] for key, entry in lists.items()}
        self.variables = {key: [entry[0], entry[1]] for key, entry in variables.items()}


@dataclass
class Project:
    stage: Target
    sprites: list[Target]

    def targets(self) -> list[Target]:
        return [self.stage, *self.sprites]

    def spawn_clone(self, source: Target) -> Target | None:
        """A clone inherits its original's state and shares its scripts.

        Scratch caps clones at 300 across the project; past that `create clone`
        does nothing rather than dropping a random one.
        """
        if source.is_stage or sum(sprite.is_clone for sprite in self.sprites) >= CLONE_LIMIT:
            return None
        clone = Target(
            name=source.name,
            x=source.x,
            y=source.y,
            direction=source.direction,
            size=source.size,
            visible=source.visible,
            rotation_style=source.rotation_style,
            current_costume=source.current_costume,
            layer_order=source.layer_order,
            costumes=source.costumes,
            sounds=source.sounds,
            sound_volume=source.sound_volume,
            sound_effects=dict(source.sound_effects),
            blocks=source.blocks,
            variables={key: [entry[0], entry[1]] for key, entry in source.variables.items()},
            effects=dict(source.effects),
            is_clone=True,
            original=source,
        )
        index = self.sprites.index(source) if source in self.sprites else len(self.sprites)
        self.sprites.insert(index + 1, clone)
        return clone

    def remove_clone(self, target: Target) -> None:
        if target in self.sprites:
            self.sprites.remove(target)

    def clear_clones(self) -> None:
        self.sprites = [sprite for sprite in self.sprites if not sprite.is_clone]


def load(path: str | Path) -> Project:
    try:
        with zipfile.ZipFile(path) as archive:
            data = json.loads(archive.read("project.json"))
            assets = {
                info.filename: archive.read(info.filename)
                for info in archive.infolist()
                if not info.is_dir() and info.filename != "project.json"
            }
    except (OSError, KeyError, zipfile.BadZipFile, ValueError) as exc:
        raise ProjectError(f"cannot read {path}: {exc}") from exc
    try:
        return from_json(data, assets)
    except (KeyError, TypeError, ValueError, CostumeError) as exc:
        raise ProjectError(f"{path} is not a usable Scratch 3 project: {exc}") from exc


def validate_extensions(data: dict) -> None:
    urls = data.get("extensionURLs", {})
    if not isinstance(urls, dict):
        raise ValueError("invalid extensionURLs: expected an object")
    if urls:
        raise ValueError("project loads custom extensions; external extensions are not allowed")


def from_json(data: dict, assets: dict[str, bytes]) -> Project:
    validate_extensions(data)
    raw_targets = data.get("targets") or []
    stage_json = next((entry for entry in raw_targets if entry.get("isStage")), None)
    if stage_json is None:
        raise ValueError("no stage target")
    stage = _target(stage_json, assets)
    sprites = [_target(entry, assets, index) for index, entry in enumerate(raw_targets) if not entry.get("isStage")]

    order = stage_json.get("layerOrder")
    if isinstance(order, list) and order and all(isinstance(name, str) for name in order):
        rank = {name: index for index, name in enumerate(order)}
        sprites.sort(key=lambda sprite: rank.get(sprite.name, len(rank) + sprite.layer_order))
    else:
        sprites.sort(key=lambda sprite: sprite.layer_order)

    for target in [stage, *sprites]:
        target.save_state()
    return Project(stage, sprites)


def _blocks(entries: dict) -> dict[str, dict]:
    if not isinstance(entries, dict):
        raise ValueError("blocks must be an object")
    # Scratch stores standalone variable/list reporters as [type, name, id, x, y].
    blocks = {}
    for block_id, entry in entries.items():
        if isinstance(entry, dict):
            blocks[block_id] = entry
        elif isinstance(entry, list) and len(entry) >= 3 and entry[0] in (12, 13):
            opcode, field = ("data_variable", "VARIABLE") if entry[0] == 12 else ("data_listcontents", "LIST")
            blocks[block_id] = {
                "opcode": opcode,
                "next": None,
                "parent": None,
                "fields": {field: entry[1:3]},
                "topLevel": True,
            }
        else:
            raise ValueError(f"invalid block entry {block_id!r}")
    return blocks


def _load_sound(entry: dict, assets: dict[str, bytes]) -> Sound:
    key = asset_member(entry)
    # Scratch stores hash-named assets at the archive root. Never interpret a reference as a path.
    asset = None
    if key.lower().endswith(".wav") and not any(c in key for c in "/\\:\0"):
        asset = assets.get(key)
    try:
        rate = float(entry.get("rate") or 0)
        seconds = float(entry.get("sampleCount") or 0) / rate if rate > 0 else 0.0
    except (TypeError, ValueError, OverflowError):
        seconds = 0.0
    return Sound(str(entry.get("name") or "sound"), seconds, asset)


def _target(entry: dict, assets: dict[str, bytes], index: int | None = None) -> Target:
    # Each costume is rasterised exactly once, at load; the centre is per entry,
    # so entries sharing an md5 are deliberately not shared.
    costumes = [load_costume(costume, assets, i) for i, costume in enumerate(entry.get("costumes") or [])]
    authored_id = entry.get("dartsnutTargetId")
    if not isinstance(authored_id, str):
        authored_id = None if index is None else f"original:{index}"
    sounds = [
        _load_sound(sound, assets)
        for sound in entry.get("sounds") or []
        if isinstance(sound, dict)
    ]
    volume = entry.get("volume")
    if not isinstance(volume, (int, float)):
        volume = 100.0
    return Target(
        name=str(entry.get("name") or "target"),
        is_stage=bool(entry.get("isStage")),
        authored_id=authored_id,
        **authored_properties(entry),
        current_costume=authored_costume(entry, len(costumes)),
        layer_order=int(entry.get("layerOrder") or 0),
        costumes=costumes,
        sounds=sounds,
        sound_volume=float(min(max(0.0, volume), 100.0)),
        blocks=_blocks(entry.get("blocks") or {}),
        variables={
            str(key): [str(value[0]), value[1]]
            for key, value in (entry.get("variables") or {}).items()
        },
        lists={
            str(key): [str(value[0]), list(value[1])]
            for key, value in (entry.get("lists") or {}).items()
        },
    )
