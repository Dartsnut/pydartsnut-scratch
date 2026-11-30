"""Command line entry point: run a .sb3 on the Dartsnut panel."""

from __future__ import annotations

import argparse
import logging
import os
import random
import sys
import time
from multiprocessing import resource_tracker, shared_memory

from .control import ControlFile
from .project import ProjectError, load
from .renderer import PANEL_BYTES


def main(argv: list[str] | None = None) -> int:
    args = _arguments(argv)
    try:
        project = load(args.sb3)
    except ProjectError as exc:
        return _fail(str(exc))

    if args.census:
        return _census(project)

    seed = args.seed if args.seed is not None else _env_seed()
    if seed is not None:
        random.seed(seed)

    missing = _check_segment(args.shm)
    if missing is not None:
        return _fail(missing)

    try:
        from pydartsnut import Dartsnut
    except ImportError:
        return _fail("pydartsnut is not installed; run this from the app's Python runtime")

    # pydartsnut parses sys.argv itself and knows nothing about --sb3/--seed.
    saved = sys.argv
    sys.argv = [saved[0], "--shm", args.shm, "--data-store", args.data_store]
    try:
        device = Dartsnut()
    except SystemExit:
        return _fail(f"could not attach to shared memory {args.shm!r}; is the display running?")
    finally:
        sys.argv = saved

    return _run(project, device, args)


def _run(project, device, args) -> int:
    from .inputs import HardwareInputs
    from .runtime import TICK, Engine

    engine = Engine(project, HardwareInputs(device))
    control = ControlFile(os.path.join(args.data_store, "control.json"))
    frame = bytearray(PANEL_BYTES)  # update_frame_buffer only accepts bytearray or .tobytes()
    deadline = time.perf_counter()
    try:
        while device.running:
            for action in control.poll():
                if action == "greenflag":
                    engine.green_flag()
                else:
                    engine.stop()
            engine.inputs.poll()
            frame[:] = engine.tick()
            device.update_frame_buffer(frame)
            deadline += TICK
            delay = deadline - time.perf_counter()
            if delay > 0:
                time.sleep(delay)
            elif delay < -1.0:
                deadline = time.perf_counter()  # we fell far behind: resync instead of bursting
    except KeyboardInterrupt:
        pass
    finally:
        device.close()
    return 0


def _census(project) -> int:
    """Report which blocks of a project this engine will not run.

    The only honest way to call the engine "feature complete": run it over a
    project and read the list of blocks that would be skipped.
    """
    from .opcodes import census, implemented, SUPPORTED

    findings = census(project.targets())
    print(f"supported vocabulary: {len(SUPPORTED)} opcodes, {len(implemented())} implemented")
    for kind in ("unsupported", "unimplemented"):
        opcodes = findings[kind]
        print(f"{kind}: {len(opcodes)}")
        for opcode in opcodes:
            print(f"  {opcode}")
    return 0 if not findings["unsupported"] and not findings["unimplemented"] else 1


def _check_segment(name: str) -> str | None:
    """Return a user-facing message when the segment is absent, else None.

    pydartsnut exits uncleanly on a missing segment, so check first and keep the
    UI to one line.
    """
    try:
        segment = shared_memory.SharedMemory(name=name, create=False)
    except FileNotFoundError:
        return f"shared memory {name!r} does not exist; the app must create it before launch"
    segment.close()
    # Attaching registers the name for unlink-on-exit, which would delete the app's segment.
    resource_tracker.unregister(segment._name, "shared_memory")
    return None


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="pydartsnut_scratch",
        description="Run a Scratch 3 .sb3 project on the Dartsnut panel.",
    )
    parser.add_argument("--sb3", required=True, help="path to the .sb3 project")
    parser.add_argument(
        "--census",
        action="store_true",
        help="report the project's blocks this engine does not run, then exit",
    )
    parser.add_argument("--shm", default="pdishm", help="PDI shared memory segment created by the app")
    parser.add_argument(
        "--data-store",
        default=os.environ.get("DARTSNUT_DATA_STORE", "."),
        help="data store directory holding control.json",
    )
    parser.add_argument("--seed", type=int, default=None, help="seed for 'pick random'")
    return parser.parse_args(argv)


def _env_seed() -> int | None:
    try:
        return int(os.environ.get("DARTSNUT_SCRATCH_SEED", ""))
    except ValueError:
        return None


def _fail(message: str) -> int:
    print(f"pydartsnut_scratch: {message}", file=sys.stderr, flush=True)
    return 2


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    sys.exit(main())
