"""Generate the flag/stop verification project.

A project whose two controls are impossible to confuse: the flag sends one
sprite left to right while it paints a trail, and a second sprite counts the
seconds it has been running so a frozen frame is obvious at a glance. Stop must
freeze both; flag must send them back to the start line.

Usage::

    .venv/bin/python scripts/make_flag_test.py ~/dev/dartsnut/scratch-demo
"""

from __future__ import annotations

import hashlib
import json
import sys
import zipfile
from pathlib import Path

BACKDROP = """<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="480" height="360" viewBox="0 0 480 360">
  <rect x="0" y="0" width="480" height="360" fill="#101a2b"/>
  <rect x="0" y="0" width="480" height="8" fill="#2b3d5c"/>
  <rect x="0" y="352" width="480" height="8" fill="#2b3d5c"/>
  <rect x="236" y="0" width="8" height="360" fill="#2b3d5c"/>
</svg>
"""

RUNNER = """<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="24" height="24" viewBox="0 0 24 24">
  <circle cx="12" cy="12" r="10" fill="#ffd23f" stroke="#3b2b00" stroke-width="2"/>
</svg>
"""

CLOCK = """<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="32" height="32" viewBox="0 0 32 32">
  <rect x="2" y="2" width="28" height="28" rx="4" fill="#4fd2a2" stroke="#06301f" stroke-width="2"/>
</svg>
"""


def asset(name: str, data: bytes) -> dict:
    digest = hashlib.md5(data).hexdigest()
    suffix = Path(name).suffix
    return {
        "name": name,
        "md5ext": f"{digest}{suffix}",
        "assetId": digest,
        "data": data,
    }


def block(opcode, next_id=None, parent=None, inputs=None, fields=None, top=False, x=0, y=0):
    return {
        "opcode": opcode,
        "next": next_id,
        "parent": parent,
        "inputs": inputs or {},
        "fields": fields or {},
        "shadow": False,
        "topLevel": top,
        "x": x,
        "y": y,
    }


def literal(value: str) -> list:
    return [1, [10, str(value)]]


def number(value: str) -> list:
    return [1, [4, str(value)]]


def backdrops() -> list:
    return [asset("dark.svg", BACKDROP.encode())]


def stage() -> dict:
    return {
        "isStage": True,
        "name": "Stage",
        "variables": {},
        "lists": {},
        "broadcasts": {},
        "blocks": {},
        "comments": {},
        "currentCostume": 0,
        "costumes": [
            {
                "name": "dark",
                "md5ext": backdrops()[0]["md5ext"],
                "assetId": backdrops()[0]["assetId"],
                "rotationCenterX": 240,
                "rotationCenterY": 180,
            }
        ],
        "sounds": [],
        "volume": 100,
        "layerOrder": 0,
        "tempo": 60,
        "videoTransparency": 50,
        "videoState": "off",
        "textToSpeechLanguage": None,
    }


def runner() -> dict:
    ball = asset("ball.svg", RUNNER.encode())
    blocks = {
        "hat": block(
            "event_whenflagclicked",
            next_id="go_home",
            top=True,
            x=40,
            y=40,
        ),
        "go_home": block(
            "motion_gotoxy",
            next_id="pen_clear",
            parent="hat",
            inputs={"X": number("-100"), "Y": number("0")},
        ),
        "pen_clear": block("pen_clear", next_id="pen_size", parent="go_home"),
        "pen_size": block(
            "pen_setPenSizeTo",
            next_id="pen_down",
            parent="pen_clear",
            inputs={"SIZE": number("3")},
        ),
        "pen_down": block("pen_penDown", next_id="forever", parent="pen_size"),
        "forever": block(
            "control_forever",
            inputs={"SUBSTACK": [2, "step"]},
            parent="pen_down",
        ),
        "step": block(
            "motion_changexby",
            next_id="bounce",
            parent="forever",
            inputs={"DX": number("3")},
        ),
        "bounce": block("motion_ifonedgebounce", parent="step"),
    }
    return {
        "isStage": False,
        "name": "Runner",
        "variables": {},
        "lists": {},
        "broadcasts": {},
        "blocks": blocks,
        "comments": {},
        "currentCostume": 0,
        "costumes": [
            {
                "name": "ball",
                "md5ext": ball["md5ext"],
                "assetId": ball["assetId"],
                "rotationCenterX": 12,
                "rotationCenterY": 12,
            }
        ],
        "sounds": [],
        "volume": 100,
        "layerOrder": 1,
        "visible": True,
        "x": -100,
        "y": 0,
        "size": 100,
        "direction": 90,
        "draggable": False,
        "rotationStyle": "all around",
    }


def clock() -> dict:
    sprite = asset("clock.svg", CLOCK.encode())
    blocks = {
        "hat": block("event_whenflagclicked", next_id="reset", top=True, x=340, y=40),
        "reset": block(
            "data_setvariableto",
            next_id="forever",
            parent="hat",
            inputs={"VALUE": number("0")},
            fields={"VARIABLE": ["seconds", "seconds"]},
        ),
        "forever": block("control_forever", inputs={"SUBSTACK": [2, "tick"]}, parent="reset"),
        "tick": block(
            "control_wait",
            next_id="bump",
            parent="forever",
            inputs={"DURATION": number("1")},
        ),
        "bump": block(
            "data_changevariableby",
            next_id="show",
            parent="tick",
            inputs={"VALUE": number("1")},
            fields={"VARIABLE": ["seconds", "seconds"]},
        ),
        "show": block(
            "looks_say",
            next_id="turn",
            parent="bump",
            inputs={"MESSAGE": [3, [12, "seconds", "seconds"], [10, ""]]},
        ),
        "turn": block(
            "motion_pointindirection",
            parent="show",
            inputs={"DIRECTION": [3, "spin", [4, "90"]]},
        ),
        "spin": {
            "opcode": "operator_multiply",
            "next": None,
            "parent": "turn",
            "inputs": {
                "NUM1": [3, [12, "seconds", "seconds"], [4, "0"]],
                "NUM2": [1, [4, "30"]],
            },
            "fields": {},
            "shadow": False,
            "topLevel": False,
        },
    }
    return {
        "isStage": False,
        "name": "Clock",
        "variables": {"seconds": ["seconds", 0]},
        "lists": {},
        "broadcasts": {},
        "blocks": blocks,
        "comments": {},
        "currentCostume": 0,
        "costumes": [
            {
                "name": "clock",
                "md5ext": sprite["md5ext"],
                "assetId": sprite["assetId"],
                "rotationCenterX": 16,
                "rotationCenterY": 16,
            }
        ],
        "sounds": [],
        "volume": 100,
        "layerOrder": 2,
        "visible": True,
        "x": 150,
        "y": 60,
        "size": 250,
        "direction": 90,
        "draggable": False,
        "rotationStyle": "all around",
    }


def build() -> tuple[dict, list[dict]]:
    assets = [asset("dark.svg", BACKDROP.encode()),
              asset("ball.svg", RUNNER.encode()),
              asset("clock.svg", CLOCK.encode())]
    project = {
        "targets": [stage(), runner(), clock()],
        "monitors": [],
        "extensions": ["pen"],
        "meta": {"semver": "3.0.0", "vm": "11.1.0", "agent": "dartsnut flag test"},
    }
    return project, assets


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    target = Path(argv[1]).expanduser()
    target.mkdir(parents=True, exist_ok=True)
    project, assets = build()
    out = target / "flag-stop-test.sb3"
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("project.json", json.dumps(project))
        for entry in assets:
            archive.writestr(entry["md5ext"], entry["data"])
    print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
