"""End-to-end probe: prove the engine paints into a real PDI shared memory segment.

Creates a 61441-byte segment (one status byte plus 128x160 RGB888), runs the
engine in a subprocess against a control file, and fails unless a non-blank
frame lands in the segment.

    .venv/bin/python scripts/probe_e2e.py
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

ROOT = Path(__file__).resolve().parent.parent
FIXTURE = ROOT / "tests" / "fixtures" / "tracer.sb3"
WIDTH, HEIGHT = 128, 160
STAGE_ROW_BYTES = WIDTH * 96 * 3
FRAME_BYTES = WIDTH * HEIGHT * 3


def main() -> int:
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
        with tempfile.TemporaryDirectory() as store:
            (Path(store) / "control.json").write_text(json.dumps({"seq": 1, "action": "greenflag"}))
            environment = dict(os.environ, DARTSNUT_DATA_STORE=store)
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "pydartsnut_scratch",
                    "--sb3",
                    str(FIXTURE),
                    "--shm",
                    name,
                    "--data-store",
                    store,
                ],
                env=environment,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                deadline = time.time() + 10.0
                while time.time() < deadline and display.buf[0] != 0:
                    if process.poll() is not None:
                        break
                    time.sleep(0.02)
                if display.buf[0] != 0:
                    print(f"probe FAILED: no frame written; engine exited {process.returncode}")
                    print(process.communicate(timeout=5)[1])
                    return 1
                frame = bytes(display.buf[1 : FRAME_BYTES + 1])
            finally:
                process.terminate()
                _, stderr = process.communicate(timeout=10)

        stage = frame[:STAGE_ROW_BYTES]
        colours = {stage[index : index + 3] for index in range(0, len(stage), 3)}
        assert len(frame) == FRAME_BYTES, f"frame is {len(frame)} bytes, expected {FRAME_BYTES}"
        assert any(stage), "stage area is blank"
        assert not any(frame[STAGE_ROW_BYTES:]), "rows below the stage are not black"
        assert len(colours) > 8, f"stage looks flat: {len(colours)} colours"

        sample = [tuple(stage[row * WIDTH * 3 : row * WIDTH * 3 + 3]) for row in (0, 48, 90)]
        print(f"probe ok: {len(frame)} bytes, {len(colours)} distinct stage colours")
        print(f"sample pixels (row 0, 48, 90): {sample}")
        print(f"engine stderr: {stderr.strip() or '<empty>'}")
        return 0
    finally:
        display.close()
        display.unlink()
        if inputs is not None:
            inputs.close()
            inputs.unlink()


if __name__ == "__main__":
    sys.exit(main())
