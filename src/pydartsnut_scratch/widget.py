"""Display-only Scratch playback into the host's RGB widget segment."""

from __future__ import annotations

import signal
import time

from ._shm import attach_host_segment
from .project import Project
from .runtime import TICK, Engine


class WidgetError(RuntimeError):
    """The host widget segment cannot be used for this launch."""


def run(project: Project, name: str, width: int, height: int, *, configure=None) -> int:
    if width <= 0 or height <= 0:
        raise WidgetError("widget dimensions must be positive")
    expected = 1 + width * height * 3
    try:
        segment = attach_host_segment(name)
    except FileNotFoundError as exc:
        raise WidgetError(f"shared memory {name!r} does not exist; the host must create it") from exc
    try:
        # A platform can expose backing-page padding beyond the host's RGB payload.
        if segment.size < expected:
            raise WidgetError(f"shared memory {name!r} is {segment.size} bytes; widget needs {expected}")
        _animate(project, segment.buf, width, height, configure)
    except KeyboardInterrupt:
        pass
    finally:
        segment.close()
    return 0


def _animate(project: Project, buffer: memoryview, width: int, height: int, configure) -> None:
    engine = Engine(project, width=width, height=height)
    if configure is None:
        engine.green_flag()
        next_frame = engine.tick
    else:
        next_frame = configure(engine)
    end = 1 + width * height * 3
    running = True

    def stop(*_):
        nonlocal running
        running = False

    previous = signal.signal(signal.SIGTERM, stop)
    try:
        previous_frame = None
        while running:
            started = time.perf_counter()
            if buffer[0] == 1:
                frame = next_frame()
                if frame is not previous_frame:
                    buffer[1:end] = frame
                    previous_frame = frame
                buffer[0] = 0  # Publish only after all pixel writes have completed.
            delay = TICK - (time.perf_counter() - started)
            if delay > 0:
                time.sleep(delay)
    finally:
        signal.signal(signal.SIGTERM, previous)
