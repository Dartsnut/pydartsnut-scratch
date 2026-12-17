"""The public engine launch, SDK input, and RGB shared-memory presentation."""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import time
import zipfile
from contextlib import ExitStack, contextmanager
from multiprocessing import shared_memory
from pathlib import Path

TRACER = Path(__file__).parent / "fixtures" / "tracer.sb3"
FRAME_BYTES = 128 * 160 * 3

# Give each subprocess its own PDO segment and allow exactly one tick per
# request. The CLI and SDK still read/write the real shared-memory buffers.
STEPPED_CLI = """
import runpy
import sys
from multiprocessing import shared_memory
import pydartsnut

pdo_name = sys.argv.pop(1)
attach = shared_memory.SharedMemory
def shared_segment(name, **kwargs):
    return attach(pdo_name if name == 'pdoshm' else name, **kwargs)
shared_memory.SharedMemory = shared_segment

class SteppedDevice(pydartsnut.Dartsnut):
    def get_buttons(self):
        if not sys.stdin.readline():
            raise KeyboardInterrupt
        return super().get_buttons()

pydartsnut.Dartsnut = SteppedDevice
runpy.run_module('pydartsnut_scratch', run_name='__main__', alter_sys=True)
"""


@contextmanager
def launch(project: Path, store: Path, *flags: str):
    with ExitStack() as resources:
        display = shared_memory.SharedMemory(create=True, size=1 + FRAME_BYTES)
        resources.callback(display.unlink)
        resources.callback(display.close)
        display.buf[1:1 + FRAME_BYTES] = b"\xff" * FRAME_BYTES
        inputs = shared_memory.SharedMemory(create=True, size=64)
        resources.callback(inputs.unlink)
        resources.callback(inputs.close)
        inputs.buf[1:49] = b"\xff" * 48  # 12 empty dart slots
        process = resources.enter_context(subprocess.Popen(
            [sys.executable, "-c", STEPPED_CLI, inputs.name, "--sb3", str(project),
             "--shm", display.name, "--data-store", str(store), "--seed", "1", *flags],
            env=dict(os.environ, DARTSNUT_CONTROLLER_MODE="off"),
            stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
        ))

        def frame() -> bytes:
            display.buf[0] = 1
            process.stdin.write(b"\n")
            process.stdin.flush()
            deadline = time.monotonic() + 5
            while display.buf[0] != 0:
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise AssertionError("engine did not publish an RGB frame")
                time.sleep(0.002)
            return bytes(display.buf[1:1 + FRAME_BYTES])

        try:
            yield frame, inputs.buf
        finally:
            try:
                _, stderr = process.communicate(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.communicate()
                raise
            assert process.returncode == 0, stderr.decode()


def land(inputs, slot: int, x: int, y: int) -> None:
    struct.pack_into("<HH", inputs, 1 + slot * 4, 1800 + x * 299, 1800 + y * 299)


def pixel(frame: bytes, x: int, y: int) -> bytes:
    start = (y * 128 + x) * 3
    return frame[start:start + 3]


def test_game_autostarts_and_preserves_the_full_logical_stage(tmp_path):
    (tmp_path / "control.json").write_text('{"seq":1,"action":"stop"}')
    with launch(TRACER, tmp_path, "--game") as (frame, _):
        first = frame()
        moving = frame()
        assert first != moving
        assert len(first) == FRAME_BYTES
        # The formerly reserved control rows and the physically hidden footer
        # pixels still contain the authored backdrop, not controls or padding.
        assert pixel(first, 30, 120) == pixel(first, 96, 120) == pixel(first, 0, 120)
        assert pixel(first, 0, 120) != bytes(3)
        assert pixel(first, 100, 150) == bytes.fromhex("3f7a3f")

    with launch(TRACER, tmp_path, "--game") as (frame, _):
        assert frame() == first
        assert frame() == moving


def test_desktop_still_waits_for_control_file(tmp_path):
    with launch(TRACER, tmp_path) as (frame, _):
        idle = frame()
        assert frame() == idle
        (tmp_path / "control.json").write_text('{"seq":1,"action":"greenflag"}')
        frame()  # control may have been sampled before the next GPIO poll blocked
        assert frame() != idle
        (tmp_path / "control.json").write_text('{"seq":2,"action":"stop"}')
        frame()
        stopped = frame()
        assert frame() == stopped


def input_project(path: Path) -> Path:
    targets = [{
        "isStage": True,
        "name": "Stage",
        "variables": {"dx": ["dart_x", 47], "dy": ["dart_y", 20], "di": ["dart_index", 40]},
        "broadcasts": {"dart": "dart"},
    }]
    costumes = {}

    def sprite(name, colour, *script, x=0, y=0, visible=False):
        filename = f"{name}.svg"
        costumes[filename] = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="30" height="30">'
            f'<rect width="30" height="30" fill="{colour}"/></svg>'
        )
        blocks = {
            str(index): {
                "opcode": opcode, "topLevel": index == 0,
                "next": str(index + 1) if index + 1 < len(script) else None,
                **options,
            }
            for index, (opcode, options) in enumerate(script)
        }
        blocks.update({"mx": {"opcode": "sensing_mousex"}, "my": {"opcode": "sensing_mousey"}})
        targets.append({
            "isStage": False, "name": name, "x": x, "y": y, "visible": visible,
            "blocks": blocks,
            "costumes": [{"name": name, "md5ext": filename, "rotationCenterX": 15, "rotationCenterY": 15}],
        })

    show = ("looks_show", {})
    sprite("click", "#0000ff", ("event_whenthisspriteclicked", {}), ("looks_hide", {}), y=16, visible=True)
    sprite(
        "pointer", "#ff0000", ("event_whenstageclicked", {}),
        ("motion_gotoxy", {"inputs": {"X": [2, "mx"], "Y": [2, "my"]}}), show,
    )
    sprite(
        "dart", "#ffffff", ("event_whenbroadcastreceived", {"fields": {"BROADCAST_OPTION": ["dart", "dart"]}}),
        ("motion_gotoxy", {"inputs": {"X": [2, [12, "dart_x", "dx"]], "Y": [2, [12, "dart_y", "dy"]]}}),
        ("looks_setsizeto", {"inputs": {"SIZE": [2, [12, "dart_index", "di"]]}}), show,
    )
    sprite(
        "b", "#00ff00", ("event_whenkeypressed", {"fields": {"KEY_OPTION": ["b", None]}}),
        ("motion_setx", {"inputs": {"X": [2, "mx"]}}), show, y=-70,
    )
    sprite("space", "#ffff00", ("event_whenkeypressed", {"fields": {"KEY_OPTION": ["space", None]}}),
           show, x=40, y=-65)
    for key, x, colour in (
        ("up", -46, "#01aab0"), ("right", -18, "#c010bb"),
        ("left", 10, "#b0dd10"), ("down", 38, "#de8010"),
    ):
        sprite(key, colour, ("event_whenkeypressed", {"fields": {"KEY_OPTION": [f"{key} arrow", None]}}),
               show, x=x, y=68)
    sprite("pulse", "#ff00ff", ("event_whenflagclicked", {}),
           ("control_forever", {"inputs": {"SUBSTACK": [2, "if"]}}), x=-45, y=-65)
    targets[-1]["blocks"].update({
        "if": {"opcode": "control_if_else", "inputs": {
            "CONDITION": [2, "down"], "SUBSTACK": [2, "show"], "SUBSTACK2": [2, "hide"],
        }},
        "down": {"opcode": "sensing_mousedown"},
        "show": {"opcode": "looks_show"},
        "hide": {"opcode": "looks_hide"},
    })
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps({"targets": targets}))
        for name, data in costumes.items():
            archive.writestr(name, data)
    return path


def test_game_routes_native_dart_and_button_inputs(tmp_path):
    with launch(input_project(tmp_path / "input.sb3"), tmp_path, "--game") as (frame, inputs):
        black, red, blue, white, green = b"\0\0\0", b"\xff\0\0", b"\0\0\xff", b"\xff" * 3, b"\0\xff\0"
        assert pixel(frame(), 64, 64) == blue
        land(inputs, 3, 64, 64)
        clicked = frame()
        assert pixel(clicked, 64, 64) == red  # stage click moved to the landing
        assert pixel(clicked, 111, 60) == white  # the dart broadcast also fired
        assert pixel(clicked, 19, 145) == bytes.fromhex("ff00ff")
        assert pixel(frame(), 19, 145) == black  # mouse down lasted one poll

        # The SDK reserves (0, 0) as a no-hit sentinel.
        for slot, x, y in ((4, 92, 95), (5, 8, 96), (6, 0, 127), (7, 127, 0), (8, 127, 127)):
            land(inputs, slot, x, y)
            moved = frame()
            assert pixel(moved, x, y) == red
            assert pixel(moved, 64, 64) == black  # click hid blue; later hits did not reset it

        inputs[0] = 0b00111111  # SDK bits for the six physical gameplay buttons
        frame()  # GPIO debounce starts when the SDK first reads the new level
        time.sleep(0.04)
        pressed = frame()
        assert pixel(pressed, 127, 150) == green  # B reads the retained native pointer
        assert pixel(pressed, 104, 145) == bytes.fromhex("ffff00")  # Space aliases A
        for x, colour in ((18, "01aab0"), (46, "c010bb"), (74, "b0dd10"), (102, "de8010")):
            assert pixel(pressed, x, 12) == bytes.fromhex(colour)
