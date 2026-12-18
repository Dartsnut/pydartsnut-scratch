"""Resolve SVG artwork fonts from the engine wheel, never from the host."""

import functools
import json
from pathlib import Path

import skia

_DIRECTORY = Path(__file__).with_name("paint_fonts")
_CATALOG = json.loads((_DIRECTORY / "catalog.json").read_text(encoding="utf-8"))
_FAMILIES = {key.lower(): key for key in _CATALOG}
_FAMILIES.update({
    "sans-serif": "Sans Serif", "scratch": "Sans Serif", "helvetica": "Sans Serif",
    "arial": "Sans Serif", "times": "Serif", "times new roman": "Serif",
    "courier": "Monospace", "courier new": "Monospace",
    "noto sans cjk sc": "中文", "noto sans cjk jp": "日本語", "noto sans cjk kr": "한국어",
})


@functools.cache
def _font_manager() -> skia.FontMgr:
    # Apple's default manager ignores nonzero collection indices.
    return skia.FontMgr.New_Custom_Empty()


@functools.cache
def _face(family: str) -> skia.Typeface:
    entry = _CATALOG[family]
    path = _DIRECTORY / entry["file"]
    face = _font_manager().makeFromFile(str(path), entry.get("index", 0))
    if face is None:
        raise ValueError(f"Bundled Scratch paint font is missing or unreadable: {path.name}")
    return face


def resolve_fonts(family: str) -> tuple[tuple[str, ...], bool]:
    requested = [n.strip().strip("'\"").lower() for n in family.split(",")]
    named = tuple(_FAMILIES[n] for n in requested if n in _FAMILIES)
    return tuple(dict.fromkeys((*named, "Sans Serif", "中文"))), requested[0] not in _FAMILIES


@functools.lru_cache(maxsize=4096)
def glyph_family(families: tuple[str, ...], codepoint: int) -> str | None:
    for key in families:
        if _face(key).unicharToGlyph(codepoint):
            return key
    return None


@functools.lru_cache(maxsize=128)
def text_font(family: str, size: float, bold: bool, italic: bool) -> skia.Font:
    font = skia.Font(_face(family), size)
    font.setEmbolden(bold)
    font.setSkewX(-0.25 if italic else 0.0)
    font.setSubpixel(True)
    return font
