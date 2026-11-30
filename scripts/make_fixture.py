"""Generate ``tests/fixtures/tracer.sb3``.

The fixture uses only the tracer block subset, so the committed zip doubles as
the engine's behavioural test input. Assets are written under their md5 names
with matching ``assetId``, the way Scratch stores them.
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tests" / "fixtures" / "tracer.sb3"

BACKDROP = """<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="480" height="360" viewBox="0 0 480 360">
  <defs>
    <linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#274f86"/>
      <stop offset="1" stop-color="#9ed4f0"/>
    </linearGradient>
  </defs>
  <rect x="0" y="0" width="480" height="360" fill="url(#sky)"/>
  <rect x="0" y="246" width="480" height="114" fill="#3f7a3f"/>
  <rect x="0" y="242" width="480" height="4" fill="#1e3d1c"/>
</svg>
"""

SHAPE_A = """<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="64" height="64" viewBox="0 0 64 64">
  <polygon points="32,3 61,59 3,59" fill="#ffd23f" stroke="#3b2b00" stroke-width="5"/>
</svg>
"""

SHAPE_B = """<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="64" height="64" viewBox="0 0 64 64">
  <polygon points="32,3 61,32 32,61 3,32" fill="#f26d6d" stroke="#3b0000" stroke-width="5"/>
</svg>
"""


def _block(opcode, next=None, parent=None, inputs=None, fields=None, top=False, x=0, y=0):
    return {
        "opcode": opcode,
        "next": next,
        "parent": parent,
        "inputs": inputs or {},
        "fields": fields or {},
        "shadow": False,
        "topLevel": top,
        "x": x,
        "y": y,
    }


def _number(value):
    return [1, [4, str(value)]]


def _text(value):
    return [1, [10, str(value)]]


def _costume(name, svg, center_x, center_y):
    data = svg.encode("utf-8")
    md5 = hashlib.md5(data).hexdigest()
    entry = {
        "name": name,
        "dataFormat": "svg",
        "assetId": md5,
        "md5ext": f"{md5}.svg",
        "rotationCenterX": center_x,
        "rotationCenterY": center_y,
    }
    return entry, (f"{md5}.svg", data)


def build() -> tuple[dict, dict[str, bytes]]:
    backdrop, backdrop_asset = _costume("backdrop", BACKDROP, 240, 180)
    shape_a, asset_a = _costume("shape-a", SHAPE_A, 32, 32)
    shape_b, asset_b = _costume("shape-b", SHAPE_B, 32, 32)

    blocks = {
        # Move 4 steps a tick and bounce off the stage edge.
        "flag": _block("event_whenflagclicked", next="spin", top=True, x=48, y=40),
        "spin": _block("control_forever", parent="flag", inputs={"SUBSTACK": [2, "move"]}),
        "move": _block(
            "motion_movesteps", next="edge_if", parent="spin", inputs={"STEPS": _number(4)}
        ),
        "edge_if": _block(
            "control_if",
            parent="move",
            inputs={"CONDITION": [2, "edge"], "SUBSTACK": [2, "turn"]},
        ),
        "edge": _block(
            "sensing_touchingobject",
            parent="edge_if",
            inputs={"TOUCHINGOBJECTMENU": [1, [8, "_edge_"]]},
        ),
        "turn": _block("motion_turnright", parent="edge_if", inputs={"DEGREES": _number(180)}),
        # A dart landing on the sprite clicks it, which broadcasts ``dart``.
        "click": _block("event_whenthisspriteclicked", next="dart", top=True, x=48, y=220),
        "dart": _block(
            "event_broadcast",
            parent="click",
            inputs={"BROADCAST_INPUT": [1, [11, "dart", "bmsg"]]},
        ),
        "receive": _block(
            "event_whenbroadcastreceived",
            next="score_up",
            fields={"BROADCAST_OPTION": ["dart", "bmsg"]},
            top=True,
            x=48,
            y=300,
        ),
        "score_up": _block(
            "data_changevariableby",
            parent="receive",
            fields={"VARIABLE": ["score", "score_id"]},
            inputs={"VALUE": _number(1)},
        ),
        # Buttons cycle the costume.
        "left_hat": _block(
            "event_whenkeypressed",
            next="left_next",
            fields={"KEY_OPTION": ["left arrow", None]},
            top=True,
            x=420,
            y=40,
        ),
        "left_next": _block("looks_nextcostume", parent="left_hat"),
        "right_hat": _block(
            "event_whenkeypressed",
            next="right_set",
            fields={"KEY_OPTION": ["right arrow", None]},
            top=True,
            x=420,
            y=140,
        ),
        "right_set": _block(
            "looks_switchcostumeto", parent="right_hat", inputs={"COSTUME": _text("shape-a")}
        ),
    }

    stage = {
        "isStage": True,
        "name": "Stage",
        "variables": {"score_id": ["score", 0]},
        "lists": {},
        "broadcasts": {"bmsg": "dart"},
        "blocks": {},
        "comments": {},
        "currentCostume": 0,
        "costumes": [backdrop],
        "sounds": [],
        "volume": 100,
        "layerOrder": 0,
        "tempo": 60,
        "videoTransparency": 50,
        "videoState": "off",
        "textToSpeechLanguage": None,
    }
    sprite = {
        "isStage": False,
        "name": "Tracer",
        "variables": {},
        "lists": {},
        "broadcasts": {},
        "blocks": blocks,
        "comments": {},
        "currentCostume": 0,
        "costumes": [shape_a, shape_b],
        "sounds": [],
        "volume": 100,
        "layerOrder": 1,
        "visible": True,
        "x": 0,
        "y": 0,
        "size": 100,
        "direction": 90,
        "draggable": False,
        "rotationStyle": "all around",
    }

    project = {
        "targets": [stage, sprite],
        "monitors": [],
        "extensions": [],
        "meta": {"semver": "3.0.0", "vm": "4.2.0", "agent": "pydartsnut-scratch fixture generator"},
    }
    assets = dict([backdrop_asset, asset_a, asset_b])
    return project, assets


def main() -> None:
    project, assets = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    payload = {"project.json": json.dumps(project, indent=2, sort_keys=True).encode("utf-8"), **assets}
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data in payload.items():
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, data)
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes, {len(assets)} assets)")


if __name__ == "__main__":
    main()
