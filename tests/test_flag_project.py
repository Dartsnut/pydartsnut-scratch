"""The flag/stop project handed to a human must actually demonstrate them."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from pydartsnut_scratch import opcodes
from pydartsnut_scratch.project import load
from pydartsnut_scratch.runtime import Engine

ROOT = Path(__file__).resolve().parent.parent


def build(tmp_path: Path) -> Path:
    subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "make_flag_test.py"), str(tmp_path)],
        check=True,
        capture_output=True,
    )
    return tmp_path / "flag-stop-test.sb3"


def test_the_project_runs_stops_and_restarts(tmp_path):
    project = load(build(tmp_path))
    assert opcodes.census(project.targets()) == {"unsupported": [], "unimplemented": []}
    engine = Engine(project)
    engine.green_flag()
    runner = project.sprites[0]

    start = runner.x
    for _ in range(10):
        engine.tick()
    assert runner.x > start, "the runner moves while the flag is up"

    engine.stop()
    frozen = runner.x
    frames = {engine.tick() for _ in range(10)}
    assert runner.x == frozen, "stop freezes the runner"
    assert len(frames) == 1, "the frame stops changing"

    engine.green_flag()
    assert runner.x == start, "the flag sends it back to the start line"
