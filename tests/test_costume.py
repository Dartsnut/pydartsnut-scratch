"""Costume rasterisation: natural size, PNG passthrough, unsupported SVG features."""

from __future__ import annotations

import base64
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
  <g transform="translate(3 2)"><rect width="30" height="20" fill="#3366cc"/></g>
</svg>"""


def test_svg_without_viewbox_keeps_natural_size_transform_and_centre():
    costume = load_costume(
        {"name": "flat", "md5ext": "a.svg", "rotationCenterX": 0, "rotationCenterY": 7},
        {"a.svg": FLAT_SVG},
    )
    assert (costume.image.width(), costume.image.height()) == (40, 24)
    assert costume.center == (0, 7)
    pixels = costume.image.toarray()
    assert pixels[1, 1, 3] == 0
    assert tuple(pixels[3, 4]) == (0x33, 0x66, 0xCC, 255)


def test_costume_resolves_the_standard_asset_id_without_rewriting(tmp_path):
    project = tmp_path / "asset-id.sb3"
    with zipfile.ZipFile(project, "w") as archive:
        archive.writestr("project.json", json.dumps({"targets": [{
            "isStage": True, "costumes": [{"assetId": "a", "dataFormat": "svg"}],
        }]}))
        archive.writestr("a.svg", FLAT_SVG)
    original = project.read_bytes()
    pixels = load(project).stage.costume.image.toarray()
    assert tuple(pixels[3, 4]) == (0x33, 0x66, 0xCC, 255)
    assert project.read_bytes() == original


def test_svg_text_is_drawn(caplog):
    caplog.set_level(logging.WARNING)
    costume = load_costume({"name": "label", "md5ext": "b.svg"}, {"b.svg": TEXT_SVG})
    assert not caplog.records, "a Sans costume is not an approximation"
    pixels = costume.image.toarray()
    assert (costume.image.width(), costume.image.height()) == (40, 24)
    assert tuple(pixels[1, 1][:3]) == (0x33, 0x66, 0xCC), "the rectangle must still be painted"
    assert (pixels[..., :3] != (0x33, 0x66, 0xCC)).any(), "the glyphs must be ink on top of it"
    assert tuple(costume.center) == (20.0, 12.0), "centre defaults to the middle"


def test_text_alone_reaches_ink():
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="60" height="30"><text x="2" y="22" font-size="20" fill="#ff0000">Hi</text></svg>'
    costume = load_costume({"name": "t", "md5ext": "t.svg"}, {"t.svg": svg})
    assert costume.image.toarray()[..., 3].max() == 255 and not costume.empty


def test_unknown_face_is_reported_and_uses_bundled_sans(caplog):
    caplog.set_level(logging.WARNING)
    entry = {"name": "label", "md5ext": "b.svg"}
    expected = load_costume(entry, {"b.svg": TEXT_SVG})
    svg = TEXT_SVG.replace(b"<text ", b'<text font-family="Missing Font" ')
    actual = load_costume(entry, {"b.svg": svg})
    assert (actual.image.toarray() == expected.image.toarray()).all()
    assert "costume label: font 'Missing Font' uses bundled Sans Serif" in caplog.text


def _png_data_uri(rgb: int, size: int = 10) -> str:
    surface = skia.Surface(size, size)
    surface.getCanvas().clear(skia.ColorSetRGB(rgb >> 16, rgb >> 8 & 255, rgb & 255))
    return "data:image/png;base64," + base64.b64encode(bytes(surface.makeImageSnapshot().encodeToData())).decode()


def test_data_uri_image_reaches_ink_through_its_transform():
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" width="40" height="40">'
        f'<g transform="translate(10,10)"><image x="0" y="0" width="10" height="10" xlink:href="{_png_data_uri(0xFF0000)}"/></g></svg>'
    )
    costume = load_costume({"name": "pic", "md5ext": "i.svg"}, {"i.svg": svg.encode()})
    alpha = costume.image.toarray()[..., 3]
    assert alpha[15, 15] == 255 and alpha[5, 5] == 0 and alpha[25, 25] == 0


def test_image_and_shapes_keep_document_order():
    uri = _png_data_uri(0xFF0000, 20)
    over = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20">'
        f'<image width="20" height="20" href="{uri}"/><rect width="20" height="20" fill="#0000ff"/></svg>'
    )
    under = over.replace("<image", "<rect width='20' height='20' fill='#0000ff'/><image", 1).replace(
        '<rect width="20" height="20" fill="#0000ff"/></svg>', "</svg>"
    )
    top = load_costume({"name": "a", "md5ext": "a.svg"}, {"a.svg": over.encode()})
    bottom = load_costume({"name": "b", "md5ext": "b.svg"}, {"b.svg": under.encode()})
    assert tuple(top.image.toarray()[10, 10][:3]) == (0, 0, 255), "a rect after the image covers it"
    assert tuple(bottom.image.toarray()[10, 10][:3]) == (255, 0, 0), "an image after the rect covers it"


def test_asset_href_image_is_resolved_from_the_archive():
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><image width="8" height="8" href="x.png"/></svg>'
    surface = skia.Surface(4, 4)
    surface.getCanvas().clear(skia.ColorGREEN)
    png = bytes(surface.makeImageSnapshot().encodeToData())
    costume = load_costume({"name": "a", "md5ext": "a.svg"}, {"a.svg": svg, "x.png": png})
    assert costume.image.toarray()[4, 4][3] == 255


@pytest.mark.parametrize("href", [
    "{path}", "file://{path}", "{dir}/x.png", "../x.png", "https://example.invalid/x.png",
])
def test_image_href_outside_the_archive_is_refused_not_read(tmp_path: Path, caplog, href: str):
    """A shared project must not paint a file off the viewer's disk onto the panel."""
    surface = skia.Surface(4, 4)
    surface.getCanvas().clear(skia.ColorGREEN)
    on_disk = tmp_path / "secret.png"
    on_disk.write_bytes(bytes(surface.makeImageSnapshot().encodeToData()))
    href = href.format(path=on_disk, dir=tmp_path)
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8"><image width="8" height="8" href="{href}"/></svg>'
    caplog.set_level(logging.WARNING)
    costume = load_costume({"name": "evil", "md5ext": "a.svg"}, {"a.svg": svg.encode(), "x.png": on_disk.read_bytes()})
    assert costume.image.toarray()[..., 3].max() == 0, "nothing outside the archive may be drawn"
    assert any("evil" in r.getMessage() and href[:40] in r.getMessage() for r in caplog.records)


def test_zero_width_stroke_draws_no_outline():
    def ring(width: str) -> int:
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"><g transform="scale(1,1)" '
            f'stroke-width="{width}"><rect x="5" y="5" width="10" height="10" fill="#00ff00" stroke="#ff0000"/></g></svg>'
        )
        return int(load_costume({"name": "s", "md5ext": "s.svg"}, {"s.svg": svg.encode()}).image.toarray()[10, 4][3])

    assert ring("2") > 0, "a real stroke does reach outside the fill"
    assert ring("0") == 0, "stroke-width 0 is no stroke, not a hairline"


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


@pytest.mark.parametrize("reference", ["../a.svg", "https://example.invalid/a.svg", "file:///a.svg"])
def test_unsafe_costume_reference_cannot_alias_an_archive_member(tmp_path, reference):
    path = tmp_path / "unsafe.sb3"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps({
            "targets": [{"isStage": True, "costumes": [{"md5ext": reference}]}],
        }))
        archive.writestr("a.svg", FLAT_SVG)
    with pytest.raises(ProjectError, match="unsafe costume"):
        load(path)


def test_builtin_extension_cannot_load_a_url(tmp_path):
    path = tmp_path / "unsafe.sb3"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps({
            "targets": [{"isStage": True}],
            "extensions": ["music"],
            "extensionURLs": {"music": "https://example.invalid/extension.js"},
        }))
    with pytest.raises(ProjectError, match="custom extension"):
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
