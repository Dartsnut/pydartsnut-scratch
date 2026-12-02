"""Display-only Scratch playback into the host's RGB widget segment."""

from __future__ import annotations

import signal
import time

import numpy as np
import skia

from ._shm import attach_host_segment
from .project import Project
from .renderer import STAGE_HEIGHT, STAGE_WIDTH
from .runtime import TICK, Engine


class WidgetError(RuntimeError):
    """The host widget segment cannot be used for this launch."""


def run(project: Project, name: str, width: int, height: int) -> int:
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
        _animate(project, segment.buf, width, height)
    except KeyboardInterrupt:
        pass
    finally:
        segment.close()
    return 0


def _animate(project: Project, buffer: memoryview, width: int, height: int) -> None:
    engine = Engine(project)
    engine.green_flag()

    draw_width = min(width, max(1, height * STAGE_WIDTH // STAGE_HEIGHT))
    draw_height = min(height, max(1, width * STAGE_HEIGHT // STAGE_WIDTH))
    x, y = (width - draw_width) // 2, (height - draw_height) // 2
    scaled = None
    if (draw_width, draw_height) != (STAGE_WIDTH, STAGE_HEIGHT):
        scaled = skia.Surface(draw_width, draw_height)
        canvas = scaled.getCanvas()
        destination = skia.Rect.MakeWH(draw_width, draw_height)
        sampling = skia.SamplingOptions(skia.FilterMode.kNearest)

    frame = np.ndarray((height, width, 3), dtype=np.uint8, buffer=buffer, offset=1)
    stage = frame[y:y + draw_height, x:x + draw_width]
    running = True

    def stop(*_):
        nonlocal running
        running = False

    previous = signal.signal(signal.SIGTERM, stop)
    try:
        first_frame = True
        while running:
            started = time.perf_counter()
            if buffer[0] == 1:
                engine.step()
                if first_frame or not engine.stopped:
                    image = engine.renderer.render_stage()
                    color_type = skia.ColorType.kRGBA_8888_ColorType
                    pixels = image.toarray(colorType=color_type)[..., :3]
                    engine.remember_frame(pixels.tobytes())
                    if scaled is not None:
                        canvas.drawImageRect(image, destination, sampling)
                        pixels = scaled.makeImageSnapshot().toarray(colorType=color_type)[..., :3]
                    if first_frame and (draw_width, draw_height) != (width, height):
                        frame.fill(0)
                    stage[:] = pixels
                    first_frame = False
                buffer[0] = 0  # Publish only after all pixel writes have completed.
            delay = TICK - (time.perf_counter() - started)
            if delay > 0:
                time.sleep(delay)
    finally:
        signal.signal(signal.SIGTERM, previous)
        del stage, frame
