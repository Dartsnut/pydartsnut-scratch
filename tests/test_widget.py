"""Exercise the engine CLI with the host's RGB and input shared-memory ABI."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import time
import zipfile
from contextlib import contextmanager
from multiprocessing import shared_memory
from pathlib import Path

import numpy as np
import pytest

import pydartsnut_scratch


WHITE = (255, 255, 255)
BACKDROP = """<svg xmlns="http://www.w3.org/2000/svg" width="128" height="160">
    <rect width="128" height="160" fill="#26384a"/>
    <rect x="32" y="64" width="1" height="1" fill="#00ff00"/>
    <rect x="95" y="95" width="1" height="1" fill="#ffff00"/>
    <rect x="52" y="72" width="1" height="9" fill="#ff0000"/>
</svg>"""
SPRITE = """<svg xmlns="http://www.w3.org/2000/svg" width="8" height="8">
    <rect width="8" height="8" fill="white"/>
</svg>"""


@contextmanager
def segment(size):
    shm = shared_memory.SharedMemory(create=True, size=size)
    try:
        yield shm
    finally:
        shm.close()
        shm.unlink()


@pytest.fixture
def launch(tmp_path):
    def block(opcode, **fields):
        return {"opcode": opcode, **fields}

    project = tmp_path / "edges.sb3"
    targets = [
        {"isStage": True, "name": "Stage", "variables": {"cfg": ["dart_x", -12]},
         "costumes": [{"name": "edges", "md5ext": "edges.svg"}]},
        {"name": "Marker", "x": -12, "y": 0,
         "costumes": [{"name": "marker", "md5ext": "marker.svg",
                       "rotationCenterX": 4, "rotationCenterY": 4}],
         "blocks": {
             "flag": block("event_whenflagclicked", topLevel=True, next="start"),
             "start": block("motion_setx", next="pause", inputs={"X": [1, [12, "dart_x", "cfg"]]}),
             "pause": block("control_wait", next="sense", inputs={"DURATION": [1, [4, "0.2"]]}),
             "sense": block("control_if", inputs={"CONDITION": [2, "touches"], "SUBSTACK": [2, "move"]}),
             "touches": block("sensing_touchingcolor", inputs={"COLOR": [1, [9, "#ff0000"]]}),
             "move": block("motion_setx", inputs={"X": [1, [4, "12"]]}),
             "key": block("event_whenkeypressed", topLevel=True, next="hide",
                          fields={"KEY_OPTION": ["space", None]}),
             "dart": block("event_whenbroadcastreceived", topLevel=True, next="hide",
                           fields={"BROADCAST_OPTION": ["dart", "dart"]}),
             "hide": block("looks_hide"),
         }},
    ]
    with zipfile.ZipFile(project, "w") as archive:
        archive.writestr("project.json", json.dumps({"targets": targets}))
        archive.writestr("edges.svg", BACKDROP)
        archive.writestr("marker.svg", SPRITE)

    # The SDK hardcodes pdoshm. Route only that name to a private real segment
    # so neither a live emulator nor a parallel test can see these events.
    (tmp_path / "sitecustomize.py").write_text(
        "import os\n"
        "from multiprocessing import shared_memory\n"
        "class SharedMemory(shared_memory.SharedMemory):\n"
        "    def __init__(self, name=None, *args, **kwargs):\n"
        "        if name == 'pdoshm':\n"
        "            name = os.environ['TEST_INPUT_SHM']\n"
        "        super().__init__(name, *args, **kwargs)\n"
        "shared_memory.SharedMemory = SharedMemory\n"
    )

    def start(display, input_name, *args):
        display.buf[0] = 1
        return subprocess.Popen(
            [sys.executable, "-m", "pydartsnut_scratch", "--sb3", str(project),
             "--shm", display.name, "--data-store", str(tmp_path), *map(str, args)],
            env=dict(os.environ, PYTHONPATH=os.pathsep.join(
                (str(tmp_path), str(Path(pydartsnut_scratch.__file__).resolve().parents[1]))),
                     TEST_INPUT_SHM=input_name, DARTSNUT_CONTROLLER_MODE="off"),
            stderr=subprocess.PIPE, text=True,
        )

    return start


def read_frame(process, display, width, height, *, ack=True):
    deadline = time.monotonic() + 3
    while display.buf[0] != 0:
        if process.poll() is not None:
            pytest.fail(process.communicate()[1])
        assert time.monotonic() < deadline, "no complete frame published"
        time.sleep(0.002)
    pixels = bytes(display.buf[1:1 + width * height * 3])
    if ack:
        display.buf[0] = 1
    return np.frombuffer(pixels, dtype=np.uint8).reshape(height, width, 3)


def quit_engine(process, sig=signal.SIGTERM):
    if sig is not None and process.poll() is None:
        process.send_signal(sig)
    try:
        return process.communicate(timeout=3)[1]
    except subprocess.TimeoutExpired:
        process.kill()
        process.communicate()
        raise


@pytest.mark.parametrize("mode", ["--widget-size", "--desktop-widget-size"])
@pytest.mark.parametrize("size,guide,markers", [
    ((64, 32), ((0, 0), (63, 31)), (20, 44)),
    ((128, 64), ((32, 16), (95, 47)), (52, 76)),
    ((128, 128), ((32, 48), (95, 79)), (52, 76)),
])
def test_widget_draws_native_pixels_and_moves_sprite_when_touching_colour(launch, size, guide, markers, mode):
    width, height = size
    used = width * height * 3 + 1
    with segment(used) as display:
        padding = b"\x77" * (display.size - used)
        display.buf[used:] = padding
        # No input segment exists for this launch.
        process = launch(display, display.name + "_input", mode, *size)
        try:
            first = read_frame(process, display, *size, ack=False)
            display.buf[0] = 2  # The consumer is still reading; don't publish over it.
            time.sleep(0.075)
            assert display.buf[0] == 2
            assert bytes(display.buf[1:used]) == first.tobytes()
            display.buf[0] = 1
            middle_y = height // 2
            (gx, gy), (yx, yy) = guide
            assert tuple(first[gy, gx]) == (0, 255, 0)
            assert tuple(first[yy, yx]) == (255, 255, 0)
            assert tuple(first[0, width - 1]) == (38, 56, 74)
            left = markers[0] - 4
            assert (first[middle_y - 4:middle_y + 4, left:left + 8] == WHITE).all()
            assert tuple(first[middle_y, left - 1]) == (38, 56, 74)
            assert tuple(first[middle_y, left + 8]) == (38, 56, 74)
            for _ in range(12):
                last = read_frame(process, display, *size)
                if tuple(last[middle_y, markers[1]]) == WHITE:
                    break
            assert tuple(last[middle_y, markers[1]]) == WHITE
            assert tuple(last[middle_y, markers[0]]) == (255, 0, 0)
        finally:
            stderr = quit_engine(process)
        assert process.returncode == 0, stderr
        assert bytes(display.buf[used:]) == padding
        attached = shared_memory.SharedMemory(name=display.name)
        attached.close()


@pytest.mark.parametrize("mode", ["--widget-size", "--desktop-widget-size"])
def test_widget_ignores_hardware_and_host_values(launch, mode):
    with segment(64 * 32 * 3 + 1) as display, segment(64) as inputs:
        inputs.buf[1:49] = b"\xff" * 48
        process = launch(display, inputs.name, mode, 64, 32,
                         "--params", '{"dart_x": 0}')
        try:
            first = read_frame(process, display, 64, 32, ack=False)
            assert tuple(first[16, 20]) == WHITE
            assert tuple(first[16, 32]) == (38, 56, 74)
            inputs.buf[0] = 1  # Button A
            inputs.buf[1:5] = (13162).to_bytes(2, "little") + (16152).to_bytes(2, "little")
            display.buf[0] = 1
            for _ in range(12):
                frame = read_frame(process, display, 64, 32)
                assert WHITE in (tuple(frame[16, 20]), tuple(frame[16, 44]))
            assert tuple(frame[16, 44]) == WHITE
        finally:
            quit_engine(process)


def test_installed_widget_uses_the_page_size_and_ignores_desktop_controls(launch, tmp_path):
    (tmp_path / "control.json").write_text('{"seq":1,"action":"stop"}')
    with segment(72 * 36 * 3 + 1) as display:
        process = launch(display, display.name + "_input", "--widget-size", 72, 36)
        try:
            assert tuple(read_frame(process, display, 72, 36)[18, 24]) == WHITE
            for _ in range(12):
                frame = read_frame(process, display, 72, 36)
                if tuple(frame[18, 48]) == WHITE:
                    break
            assert tuple(frame[18, 48]) == WHITE
        finally:
            stderr = quit_engine(process)
        assert process.returncode == 0, stderr


def test_widget_rejects_short_segment_without_unlinking_it(launch):
    with segment(64 * 32 * 3 + 1) as display:
        process = launch(display, display.name + "_input", "--widget-size", 128, 128)
        stderr = quit_engine(process, sig=None)
        assert process.returncode == 2, stderr
        assert f"{display.size} bytes; widget needs 49153" in stderr
        attached = shared_memory.SharedMemory(name=display.name)
        attached.close()


def test_desktop_widget_controls_and_live_edits_use_the_same_running_scene(launch, tmp_path):
    project = tmp_path / "edges.sb3"
    control = tmp_path / "control.json"

    def action(seq, name):
        staging = control.with_suffix(".tmp")
        staging.write_text(json.dumps({"seq": seq, "action": name}))
        staging.replace(control)

    with segment(64 * 32 * 3 + 1) as display:
        original = project.read_bytes()
        process = launch(display, display.name + "_input", "--desktop-widget-size", 64, 32)
        try:
            assert tuple(read_frame(process, display, 64, 32)[16, 20]) == WHITE
            action(1, "stop")
            for _ in range(10):
                assert tuple(read_frame(process, display, 64, 32)[16, 20]) == WHITE
            assert project.read_bytes() == original

            staging = project.with_suffix(".tmp")
            with zipfile.ZipFile(project) as before, zipfile.ZipFile(staging, "w") as after:
                manifest = json.loads(before.read("project.json"))
                manifest["targets"][1]["y"] = 8
                after.writestr("project.json", json.dumps(manifest))
                for member in ("edges.svg", "marker.svg"):
                    after.writestr(member, before.read(member))
            staging.replace(project)

            for _ in range(8):
                frame = read_frame(process, display, 64, 32)
                if tuple(frame[8, 20]) == WHITE:
                    break
            assert tuple(frame[8, 20]) == WHITE
            for _ in range(10):
                assert tuple(read_frame(process, display, 64, 32)[8, 20]) == WHITE

            # The flag restarts scripts without reverting the live inspector's authored y.
            action(2, "greenflag")
            for _ in range(14):
                frame = read_frame(process, display, 64, 32)
                if tuple(frame[8, 44]) == WHITE:
                    break
            assert tuple(frame[8, 44]) == WHITE
            assert tuple(frame[8, 20]) == (255, 0, 0)
        finally:
            stderr = quit_engine(process)
        assert process.returncode == 0, stderr


def test_default_desktop_frame_retains_full_panel_and_manual_start(launch):
    with segment(128 * 160 * 3 + 1) as display, segment(64) as inputs:
        inputs.buf[1:49] = b"\xff" * 48
        process = launch(display, inputs.name)
        try:
            for _ in range(9):
                frame = read_frame(process, display, 128, 160)
                assert tuple(frame[80, 52]) == WHITE
                assert tuple(frame[80, 76]) == (38, 56, 74)
                assert tuple(frame[159, 127]) == (38, 56, 74)
        finally:
            stderr = quit_engine(process, signal.SIGINT)
        assert process.returncode == 0, stderr
