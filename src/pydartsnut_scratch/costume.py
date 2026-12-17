"""Rasterise costume assets once, at their natural size."""

from __future__ import annotations

from dataclasses import dataclass

import skia

from .costume_svg import rasterise_svg


class CostumeError(Exception):
    """A costume that cannot be turned into pixels."""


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


def load_costume(entry: dict, assets: dict[str, bytes]) -> Costume:
    md5ext = str(entry.get("md5ext") or "")
    if md5ext in (".", "..") or any(c in md5ext for c in "/\\:\0"):
        raise CostumeError(f"unsafe costume asset reference: {md5ext!r}")
    data = assets.get(md5ext)
    if data is None:
        raise CostumeError(f"costume {entry.get('name')!r} is missing asset {md5ext!r}")
    name = str(entry.get("name") or md5ext)
    image = _rasterise(md5ext, data, name, assets)
    empty = image is None
    if empty:
        image = _blank()
    resolution = float(entry.get("bitmapResolution") or 1.0) or 1.0
    center_x = entry.get("rotationCenterX")
    center_y = entry.get("rotationCenterY")
    if center_x is None:
        center_x = image.width() / 2
    if center_y is None:
        center_y = image.height() / 2
    return Costume(name, image, resolution, (float(center_x), float(center_y)), empty)


def _blank() -> skia.Image:
    """The 1x1 transparent stand-in a blank costume draws with (it draws nothing)."""
    surface = skia.Surface(1, 1)
    surface.getCanvas().clear(skia.ColorTRANSPARENT)
    return surface.makeImageSnapshot()


def _rasterise(md5ext: str, data: bytes, name: str, assets: dict[str, bytes]) -> skia.Image | None:
    if md5ext.lower().endswith(".svg"):
        return _rasterise_svg(data, name, assets)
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


def _rasterise_svg(data: bytes, name: str, assets: dict[str, bytes]) -> skia.Image | None:
    try:
        return rasterise_svg(data, name, assets)
    except ValueError as err:
        raise CostumeError(f"costume {name!r} is not valid SVG") from err
