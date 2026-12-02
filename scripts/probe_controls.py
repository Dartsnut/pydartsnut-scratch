"""Prove a running engine obeys flag and stop through control.json.

The app writes the file (ADR-0005); this is the engine's half of that promise,
measured against a real PDI shared segment and a real subprocess:

    .venv/bin/python scripts/make_flag_test.py /tmp/flag && \
    .venv/bin/python scripts/probe_controls.py /tmp/flag/flag-stop-test.sb3

It fails when a frame stops changing while running, when stop leaves the frame
moving, or when the flag does not restart the project.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import time
from multiprocessing import shared_memory
from pathlib import Path

WIDTH, HEIGHT = 128, 160
STAGE_ROW_BYTES = WIDTH * 96 * 3
FRAME_BYTES = WIDTH * HEIGHT * 3


def stage_of(buffer) -> bytes:
    """Read the stage rows and let the engine publish its next frame."""
    frame = bytes(buffer[1 : 1 + STAGE_ROW_BYTES])
    buffer[0] = 1  # the consumer acknowledges, as the app's renderer does
    return frame


def settle(display, seconds: float) -> bytes:
    """Let the engine paint at 30 fps, acknowledging every frame, then sample."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        if display.buf[0] in (0, 1):
            display.buf[0] = 1
        time.sleep(0.02)
    return stage_of(display.buf)


def main(argv: list[str]) -> int:
    project = Path(argv[1])
    name = f"pdi_probe_{os.getpid()}"
    display = shared_memory.SharedMemory(name=name, create=True, size=FRAME_BYTES + 1)
    inputs = None
    try:
        try:
            inputs = shared_memory.SharedMemory(name="pdoshm", create=True, size=64)
        except FileExistsError:
            print("probe cannot run while pdoshm exists; stop the emulator first", file=sys.stderr)
            return 1
        display.buf[0] = 1
        store = tempfile.mkdtemp()
        control = Path(store) / "control.json"

        def send(seq: int, action: str) -> None:
            control.write_text(json.dumps({"seq": seq, "action": action}))
            print(f"  -> wrote seq={seq} {action}")

        send(1, "greenflag")
        process = subprocess.Popen(
            [sys.executable, "-m", "pydartsnut_scratch", "--sb3", str(project),
             "--shm", name, "--data-store", store],
            env=dict(os.environ, DARTSNUT_DATA_STORE=store),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            first = settle(display, 1.2)
            moving = settle(display, 0.4)
            print(f"running: frame changed while running = {first != moving}")

            send(2, "stop")
            frozen_a = settle(display, 0.5)
            frozen_b = settle(display, 0.5)
            print(f"stopped: frame frozen = {frozen_a == frozen_b}")
            print(f"stopped: frame is not blank = {any(frozen_a)}")

            send(3, "greenflag")
            restarted_a = settle(display, 0.6)
            restarted_b = settle(display, 0.4)
            print(f"flag: frame changed after flag = {restarted_a != frozen_b}")
            print(f"flag: running again = {restarted_a != restarted_b}")
            print(f"flags: distinct frames = {len({first, moving, frozen_a, restarted_a, restarted_b})}")
            problems = [
                name
                for name, ok in [
                    ("the engine never animated", first != moving),
                    ("stop did not freeze the frame", frozen_a == frozen_b),
                    ("the stopped frame went blank", any(frozen_a)),
                    ("the flag did not restart the project", restarted_a != frozen_b),
                    ("the project is not running after the flag", restarted_a != restarted_b),
                ]
                if not ok
            ]
            if problems:
                print("probe FAILED: " + "; ".join(problems))
                return 1
            print("probe ok: flag starts, stop freezes, flag restarts")
        finally:
            process.terminate()
            _, stderr = process.communicate(timeout=10)
            print("engine stderr:", stderr.strip() or "<empty>")
        return 0
    finally:
        display.close()
        display.unlink()
        if inputs is not None:
            inputs.close()
            inputs.unlink()


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
