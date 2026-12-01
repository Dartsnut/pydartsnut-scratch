"""Rasterise costume assets once, at their natural size."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

import skia

log = logging.getLogger(__name__)

_VIEWBOX = re.compile(r'viewBox\s*=\s*"\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)"')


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
    data = assets.get(md5ext) or assets.get(md5ext.rsplit("/", 1)[-1])
    if data is None:
        raise CostumeError(f"costume {entry.get('name')!r} is missing asset {md5ext!r}")
    name = str(entry.get("name") or md5ext)
    image = _rasterise(md5ext, data, name)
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


def _rasterise(md5ext: str, data: bytes, name: str) -> skia.Image | None:
    if md5ext.lower().endswith(".svg"):
        return _rasterise_svg(data, name)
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


def _rasterise_svg(data: bytes, name: str) -> skia.Image | None:
    text = data.decode("utf-8", "replace")
    for feature in ("<image", "<text"):
        if feature in text:
            log.warning("costume %s uses %s>; SVGDOM will not rasterise it", name, feature)
    dom = skia.SVGDOM.MakeFromStream(skia.MemoryStream(data))
    if dom is None:
        raise CostumeError(f"costume {name!r} is not valid SVG")
    size = dom.containerSize()
    width, height = int(round(size.width())), int(round(size.height()))  # noqa: RUF046
    if width <= 0 or height <= 0:
        match = _VIEWBOX.search(text)
        if match:
            width, height = int(float(match.group(1))), int(float(match.group(2)))
    if width <= 0 or height <= 0:
        log.info("costume %s is blank: it has no width or height to draw at", name)
        return None
    dom.setContainerSize(skia.Size(width, height))
    surface = skia.Surface(width, height)
    canvas = surface.getCanvas()
    canvas.clear(skia.ColorTRANSPARENT)
    dom.render(canvas)
    return surface.makeImageSnapshot()
