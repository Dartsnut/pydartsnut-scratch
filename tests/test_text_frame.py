"""Offline font coverage on the native stage (not a font-name assertion)."""

import json
from zipfile import ZipFile

import numpy as np
import skia

from pydartsnut_scratch.project import load
from pydartsnut_scratch.renderer import Renderer


def test_native_frame_contains_distinct_latin_han_kana_and_hangul_glyphs(tmp_path, monkeypatch):
    # The replay must not consult platform font discovery even when a family lacks the glyph.
    def no_system_font(*_args):
        raise AssertionError("consulted system fonts for costume text")

    monkeypatch.setattr(skia.FontMgr, "RefDefault", no_system_font)
    project = tmp_path / "lettering.sb3"
    with ZipFile(project, "w") as archive:
        archive.writestr("project.json", json.dumps({"targets": [{
            "isStage": True, "name": "Stage", "costumes": [{
                "name": "Lettering", "md5ext": "lettering.svg",
                "rotationCenterX": 64, "rotationCenterY": 32,
            }],
        }]}))
        archive.writestr("lettering.svg", '''<svg xmlns="http://www.w3.org/2000/svg" width="128" height="64">
            <rect width="128" height="64" fill="white"/>
            <text x="4" y="26" font-size="20" font-family="Marker" fill="#000000">A</text>
            <text x="28" y="26" font-size="20" font-family="Marker" fill="#000000">漢</text>
            <text x="52" y="26" font-size="20" font-family="Serif" fill="#000000">あ</text>
            <text x="76" y="26" font-size="20" font-family="Pixel" fill="#000000">한</text>
            <text x="2" y="54" font-size="20" font-family="日本語">骨</text>
            <text x="26" y="54" font-size="20" font-family="中文">骨</text>
            <text x="112" y="54" font-size="20" font-family="한국어" text-anchor="end">漢あ한</text>
        </svg>''')
    renderer = Renderer(load(project), width=128, height=64)
    frame = np.frombuffer(renderer.render(), dtype=np.uint8).reshape((64, 128, 3))
    ink = frame[:, :, 0] < 128
    tiles = [ink[5:27, x:x + 24] for x in (4, 28, 52, 76)]
    assert all(25 < tile.sum() < 240 for tile in tiles)
    assert len({tile.tobytes() for tile in tiles}) == 4
    assert not ink[:5].any() and not ink[27:35].any()
    jp = ink[35:, 2:24]
    cn = ink[35:, 26:48]
    assert jp.sum() > 35 and cn.sum() > 35
    assert np.count_nonzero(jp != cn) > 5
    row, col = np.where(ink[35:] & (np.arange(128) >= 50))
    # Three 20px ideographs anchored at x=112; raster hinting can move an edge by one pixel.
    assert 52 <= col.min() <= 55 and 109 <= col.max() <= 111
    assert 36 <= row.min() + 35 <= 39 and 52 <= row.max() + 35 <= 56
