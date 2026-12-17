"""Command line entry point: run a .sb3 on the Dartsnut panel."""

from __future__ import annotations

import argparse
import logging
import os
import random
import sys
import time
from contextlib import ExitStack

from ._shm import attach_host_segment
from .control import ControlFile
from .project import ProjectError, load
from .renderer import PANEL_BYTES


def main(argv: list[str] | None = None) -> int:
    args = _arguments(argv)
    if args.vocabulary:
        return _vocabulary()
    if not args.sb3:
        return _fail("--sb3 is required unless --vocabulary is given")
    try:
        project = load(args.sb3)
    except ProjectError as exc:
        return _fail(str(exc))

    if args.census:
        return _census(project)

    seed = args.seed if args.seed is not None else _env_seed()
    if seed is not None:
        random.seed(seed)

    widget_size = args.desktop_widget_size or args.widget_size
    if widget_size is not None:
        from .widget import WidgetError, run

        configure = None
        if args.desktop_widget_size is not None:
            from .live_project import LiveProject

            if tuple(widget_size) not in ((128, 128), (128, 64), (64, 32)):
                return _fail("unsupported desktop widget size")
            live = LiveProject(args.sb3)

            def configure(engine):
                return _desktop_frames(engine, None, args.data_store, live, auto_start=True)

        try:
            return run(project, args.shm, *widget_size, configure=configure)
        except WidgetError as exc:
            return _fail(str(exc))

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
    from .audio import open_audio
    from .inputs import HardwareInputs
    from .runtime import TICK, Engine

    try:
        with ExitStack() as cleanup:
            cleanup.callback(device.close)
            inputs = HardwareInputs(device)
            engine = Engine(project, inputs, audio_factory=open_audio)
            cleanup.callback(engine.close_audio)
            if args.game:
                next_frame = _game_frames(engine, inputs)
            else:
                from .live_project import LiveProject

                next_frame = _desktop_frames(engine, inputs, args.data_store, LiveProject(args.sb3))
            frame = bytearray(PANEL_BYTES)  # The SDK requires a bytearray.
            deadline = time.perf_counter()
            while device.running:
                frame[:] = next_frame()
                device.update_frame_buffer(frame)
                deadline += TICK
                delay = deadline - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
                elif delay < -1.0:
                    deadline = time.perf_counter()  # we fell far behind: resync instead of bursting
    except KeyboardInterrupt:
        pass
    return 0


def _desktop_frames(engine, inputs, data_store, live, *, auto_start=False):
    control = ControlFile(os.path.join(data_store, "control.json"))

    def next_frame():
        nonlocal auto_start
        # Consume the latest authored state before a flag can restore it.
        actions = control.poll()
        live.refresh(engine)
        if auto_start and not actions:
            engine.green_flag()
        auto_start = False
        for action in actions:
            if action == "greenflag":
                engine.green_flag()
            else:
                engine.stop()
        if inputs is not None:
            inputs.poll()
        return engine.tick()

    return next_frame


def _game_frames(engine, inputs):
    engine.green_flag()

    def next_frame():
        inputs.poll()
        return engine.tick()

    return next_frame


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


def _vocabulary() -> int:
    """Print the vocabulary as JSON, for the editor that marks unsupported blocks.

    `supported` is the claim, `implemented` is dispatch. The editor marks a block
    whenever it is not in `implemented`, so a gap shows up as a mark rather than
    as a surprise at run time.
    """
    import json

    from . import __version__
    from .opcodes import SUPPORTED, implemented

    payload = {
        "engine": __version__,
        "supported": sorted(SUPPORTED),
        "implemented": sorted(implemented()),
    }
    print(json.dumps(payload, indent=2))
    return 0


def _check_segment(name: str) -> str | None:
    """Return a user-facing message when the segment is absent, else None.

    pydartsnut exits uncleanly on a missing segment, so check first and keep the
    UI to one line.
    """
    try:
        segment = attach_host_segment(name)
    except FileNotFoundError:
        return f"shared memory {name!r} does not exist; the app must create it before launch"
    segment.close()
    return None


def _arguments(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="pydartsnut_scratch",
        description="Run a Scratch 3 .sb3 project on the Dartsnut panel.",
    )
    parser.add_argument("--sb3", help="path to the .sb3 project")
    parser.add_argument(
        "--vocabulary",
        action="store_true",
        help="print the block vocabulary as JSON: what the engine claims and what it runs, then exit",
    )
    parser.add_argument(
        "--census",
        action="store_true",
        help="report the project's blocks this engine does not run, then exit",
    )
    parser.add_argument("--shm", default="pdishm", help="PDI shared memory segment created by the app")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--widget-size", nargs=2, type=int, metavar=("WIDTH", "HEIGHT"),
        help="auto-start a native-size stage in the host's RGB widget segment without game input",
    )
    mode.add_argument(
        "--desktop-widget-size", nargs=2, type=int, metavar=("WIDTH", "HEIGHT"),
        help="preview a native display-only widget with desktop editing and playback controls",
    )
    mode.add_argument("--game", action="store_true", help="auto-start a game without desktop control commands")
    parser.add_argument("--params", help="host widget parameters (ignored by Scratch)")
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
