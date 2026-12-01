"""Costume rasterisation: natural size, PNG passthrough, unsupported SVG features."""

from __future__ import annotations

import json
import logging
import zipfile
from pathlib import Path

import pytest
import skia

from pydartsnut_scratch.costume import load_costume
from pydartsnut_scratch.project import ProjectError, load

TEXT_SVG = b"""<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="40" height="24">
  <rect x="0" y="0" width="40" height="24" fill="#3366cc"/>
  <text x="4" y="16" font-size="10">hi</text>
</svg>"""

FLAT_SVG = b"""<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="40" height="24">
  <rect x="0" y="0" width="40" height="24" fill="#3366cc"/>
</svg>"""


def test_svg_renders_at_its_natural_size():
    costume = load_costume(
        {"name": "flat", "md5ext": "a.svg", "rotationCenterX": 20, "rotationCenterY": 12},
        {"a.svg": FLAT_SVG},
    )
    assert (costume.image.width(), costume.image.height()) == (40, 24)
    pixel = costume.image.toarray()[1, 1]
    assert tuple(pixel[:3]) == (0x33, 0x66, 0xCC)


def test_svg_text_is_logged_but_still_drawn(caplog):
    caplog.set_level(logging.WARNING)
    costume = load_costume({"name": "label", "md5ext": "b.svg"}, {"b.svg": TEXT_SVG})
    assert [record.getMessage() for record in caplog.records] == [
        "costume label uses <text>; SVGDOM will not rasterise it"
    ]
    assert costume.image.width() == 40, "the rectangle must still be painted"
    assert tuple(costume.image.toarray()[1, 1][:3]) == (0x33, 0x66, 0xCC)
    assert tuple(costume.center) == (20.0, 12.0), "centre defaults to the middle"


def test_png_costume_keeps_its_bitmap_resolution(tmp_path: Path):
    surface = skia.Surface(32, 16)
    surface.getCanvas().clear(skia.ColorRED)
    png = bytes(surface.makeImageSnapshot().encodeToData(skia.kPNG, 100))
    costume = load_costume({"name": "bitmap", "md5ext": "c.png", "bitmapResolution": 2}, {"c.png": png})
    assert costume.image.width() == 32
    assert costume.resolution == 2.0


def test_a_decompressed_png_survives_the_bytes_that_carried_it(tmp_path: Path):
    """`MakeFromEncoded` is lazy and borrows its buffer: a costume must not go
    blank when the archive's bytes are collected after load."""
    import gc

    surface = skia.Surface(32, 16)
    surface.getCanvas().clear(skia.ColorRED)
    png = bytes(surface.makeImageSnapshot().encodeToData(skia.kPNG, 100))
    costume = load_costume({"name": "bitmap", "md5ext": "c.png"}, {"c.png": png})
    del png
    gc.collect()
    assert costume.image.toarray()[..., 3].max() == 255, "a decoded costume owns its pixels"


def test_missing_asset_is_reported_not_crashed(tmp_path: Path):

    project = {
        "targets": [
            {
                "isStage": True,
                "name": "Stage",
                "costumes": [{"name": "lost", "md5ext": "gone.svg", "dataFormat": "svg"}],
            }
        ]
    }
    path = tmp_path / "broken.sb3"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps(project))
    with pytest.raises(ProjectError, match="missing asset"):
        load(path)


def test_rotation_centre_is_image_pixels_not_stage_units(tmp_path: Path):
    from types import SimpleNamespace

    from pydartsnut_scratch.renderer import sprite_bounds

    surface = skia.Surface(64, 32)
    surface.getCanvas().clear(skia.ColorRED)
    png = bytes(surface.makeImageSnapshot().encodeToData(skia.kPNG, 100))
    entry = {"name": "b", "md5ext": "c.png", "bitmapResolution": 2, "rotationCenterX": 0, "rotationCenterY": 0}
    costume = load_costume(entry, {"c.png": png})
    sprite = SimpleNamespace(costume=costume, size=100.0, x=10.0, y=20.0, rotation_style="don't rotate", direction=90.0)
    assert sprite_bounds(sprite) == (10.0, 4.0, 42.0, 20.0)  # top-left anchored, 32x16 units
