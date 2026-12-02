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

ROOT = Path(__file__).resolve().parents[1]
TRACER = Path(__file__).parent / "fixtures" / "tracer.sb3"
FRAME_BYTES = 128 * 160 * 3
STAGE_BYTES = 128 * 96 * 3
PLAY_BYTES = 128 * 128 * 3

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
            env=dict(os.environ, PYTHONPATH=str(ROOT / "src"), DARTSNUT_CONTROLLER_MODE="off"),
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


def test_game_autostarts_stops_and_restarts_from_full_width_controls(tmp_path):
    (tmp_path / "control.json").write_text('{"seq":1,"action":"stop"}')
    with launch(TRACER, tmp_path, "--game") as (frame, inputs):
        first = frame()
        moving = frame()
        assert first[:STAGE_BYTES] != moving[:STAGE_BYTES]
        assert len(first) == FRAME_BYTES
        assert pixel(first, 30, 108) == bytes((76, 191, 75))
        assert pixel(first, 96, 111) == bytes((207, 66, 56))
        assert first[PLAY_BYTES:] == bytes(FRAME_BYTES - PLAY_BYTES)

        land(inputs, 0, 64, 96)
        assert frame() == frame() == moving

        land(inputs, 1, 0, 127)
        assert frame() == first
        assert frame() == moving
        land(inputs, 2, 127, 127)
        assert frame() == moving

    with launch(TRACER, tmp_path, "--game") as (frame, _):
        assert frame() == first
        assert frame() == moving


def test_desktop_still_waits_for_control_file(tmp_path):
    with launch(TRACER, tmp_path) as (frame, _):
        idle = frame()
        assert frame() == idle
        (tmp_path / "control.json").write_text('{"seq":1,"action":"greenflag"}')
        frame()  # control may have been sampled before the next GPIO poll blocked
        assert frame()[:STAGE_BYTES] != idle[:STAGE_BYTES]
        assert frame()[STAGE_BYTES:] == bytes(FRAME_BYTES - STAGE_BYTES)


def input_project(path: Path) -> Path:
    targets = [{
        "isStage": True,
        "name": "Stage",
        "variables": {"dx": ["dart_x", 120], "dy": ["dart_y", 60], "di": ["dart_index", 200]},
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
    sprite("click", "#0000ff", ("event_whenthisspriteclicked", {}), ("looks_hide", {}), visible=True)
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
        ("motion_setx", {"inputs": {"X": [2, "mx"]}}), show, y=-80,
    )
    sprite(
        "x", "#ffff00", ("event_whenkeypressed", {"fields": {"KEY_OPTION": ["x", None]}}), show, x=-180, y=-80,
    )
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps({"targets": targets}))
        for name, data in costumes.items():
            archive.writestr(name, data)
    return path


def test_game_routes_native_dart_and_button_inputs(tmp_path):
    with launch(input_project(tmp_path / "input.sb3"), tmp_path, "--game") as (frame, inputs):
        black, red, blue, white, green = b"\0\0\0", b"\xff\0\0", b"\0\0\xff", b"\xff" * 3, b"\0\xff\0"
        assert pixel(frame(), 64, 48) == blue

        land(inputs, 3, 64, 48)
        clicked = frame()
        assert pixel(clicked, 64, 48) == red  # stage click moved to the landing
        assert pixel(clicked, 102, 32) == white  # dart hat read the original x/y/index variables

        land(inputs, 4, 92, 95)
        moved = frame()
        assert pixel(moved, 64, 48) == black  # the first dart had also clicked and hidden the blue sprite
        assert pixel(moved, 92, 95) == red

        land(inputs, 5, 64, 127)
        assert frame() == moved
        land(inputs, 6, 63, 96)
        restarted = frame()
        assert pixel(restarted, 64, 48) == blue
        assert pixel(restarted, 92, 95) == pixel(restarted, 102, 32) == black  # no click or dart hat on flag hit

        inputs[0] = 2  # SDK bit for the physical B button
        frame()  # GPIO debounce starts when the SDK first reads the new level
        time.sleep(0.04)
        pressed = frame()
        assert pixel(pressed, 92, 69) == green  # B sees the last stage pointer, not either control hit
        assert pixel(pressed, 16, 69) == black  # B is not the legacy "x" key

        land(inputs, 7, 0, 96)  # flag must work even when it isn't the last hit
        land(inputs, 8, 48, 56)  # the other hit in this tick still reaches the stage
        both = frame()
        assert pixel(both, 92, 69) == black  # the flag reset the B marker
        assert pixel(both, 48, 56) == red
