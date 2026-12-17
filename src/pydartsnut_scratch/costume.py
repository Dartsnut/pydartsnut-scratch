"""Rasterise costume assets once, at their natural size."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from zlib import crc32

import skia

from .costume_svg import rasterise_svg


class CostumeError(Exception):
    """A costume that cannot be turned into pixels."""


@dataclass(frozen=True)
class CostumeSpec:
    member: str
    name: str
    resolution: float
    center_x: float | None
    center_y: float | None

    @classmethod
    def from_entry(cls, entry: dict) -> CostumeSpec:
        member = str(entry.get("md5ext") or "")
        if member in (".", "..") or any(c in member for c in "/\\:\0"):
            raise CostumeError(f"unsafe costume asset reference: {member!r}")
        x, y = entry.get("rotationCenterX"), entry.get("rotationCenterY")
        return cls(
            member,
            str(entry.get("name") or member),
            float(entry.get("bitmapResolution") or 1.0) or 1.0,
            None if x is None else float(x),
            None if y is None else float(y),
        )


@dataclass(frozen=True)
class Costume:
    name: str
    image: skia.Image
    resolution: float  # image pixels per stage unit (Scratch's bitmapResolution)
    center: tuple[float, float]  # rotation centre in image pixels, as sb3 stores it
    # A costume with no pixels at all — an empty SVG in the editor is a real
    # costume there, and it draws nothing. Refusing the whole project over one
    # would leave a usable project unopenable.
    empty: bool = False
    spec: CostumeSpec | None = field(default=None, compare=False, repr=False)
    members: dict[str, tuple[int, int] | None] = field(default_factory=dict, compare=False, repr=False)


def load_costume(entry: dict, assets: dict[str, bytes]) -> Costume:
    return decode_costume(CostumeSpec.from_entry(entry), assets.get)


def decode_costume(spec: CostumeSpec, read_asset: Callable[[str], bytes | None]) -> Costume:
    members: dict[str, tuple[int, int] | None] = {}

    def read(name: str) -> bytes | None:
        data = read_asset(name)
        members[name] = None if data is None else (len(data), crc32(data))
        return data

    data = read(spec.member)
    if data is None:
        raise CostumeError(f"costume {spec.name!r} is missing asset {spec.member!r}")
    image = _rasterise(spec.member, data, spec.name, read)
    empty = image is None
    if image is None:
        image = _blank()
    x = image.width() / 2 if spec.center_x is None else spec.center_x
    y = image.height() / 2 if spec.center_y is None else spec.center_y
    return Costume(spec.name, image, spec.resolution, (x, y), empty, spec, members)


def _blank() -> skia.Image:
    """The 1x1 transparent stand-in a blank costume draws with (it draws nothing)."""
    surface = skia.Surface(1, 1)
    surface.getCanvas().clear(skia.ColorTRANSPARENT)
    return surface.makeImageSnapshot()


def _rasterise(md5ext: str, data: bytes, name: str, read_asset: Callable[[str], bytes | None]) -> skia.Image | None:
    if md5ext.lower().endswith(".svg"):
        try:
            return rasterise_svg(data, name, read_asset)
        except ValueError as err:
            raise CostumeError(f"costume {name!r} is not valid SVG") from err
    image = skia.Image.MakeFromEncoded(data)
    if image is None:
        raise CostumeError(f"costume {name!r} is not a decodable image")
    # `MakeFromEncoded` returns a lazy image that borrows the encoded buffer:
    # once the archive's bytes are collected the decode reads freed memory and
    # every PNG costume comes back blank. Materialise it onto a surface so the
    # pixels are ours.
    surface = skia.Surface(image.width(), image.height())
    canvas = surface.getCanvas()
    canvas.clear(skia.ColorTRANSPARENT)
    canvas.drawImage(image, 0, 0)
    return surface.makeImageSnapshot()
