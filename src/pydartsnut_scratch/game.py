"""Device-mode controls for the Scratch game panel."""

from __future__ import annotations

import skia

from .renderer import STAGE_HEIGHT, STAGE_WIDTH
from .runtime import Engine

PLAY_HEIGHT = 128  # the physical square addressed by dart hits
HALF_WIDTH = STAGE_WIDTH // 2
STAGE_BYTES = STAGE_WIDTH * STAGE_HEIGHT * 3


def route_dart(engine: Engine, x: int, y: int) -> bool:
    """Handle a band hit; return true only for hits that reach the stage."""
    if y < STAGE_HEIGHT:
        return True
    if y < PLAY_HEIGHT:
        if x < HALF_WIDTH:
            engine.green_flag()
        else:
            engine.stop()
        engine.inputs._discard_dart_hits = True
    return False


def paint_controls(frame: bytearray) -> None:
    """Initialize the static control band without modifying the stage or footer."""
    height = PLAY_HEIGHT - STAGE_HEIGHT
    surface = skia.Surface(STAGE_WIDTH, height)
    canvas = surface.getCanvas()
    canvas.clear(skia.Color(60, 60, 60))

    def paint(center: int, colour: int, points: tuple[tuple[int, int], ...]) -> None:
        path = skia.Path()
        x0, y0 = center - 9, height // 2 - 9
        path.moveTo(x0 + points[0][0], y0 + points[0][1])
        for x, y in points[1:]:
            path.lineTo(x0 + x, y0 + y)
        path.close()
        canvas.drawPath(path, skia.Paint(Color=colour))

    flag_x, stop_x = HALF_WIDTH // 2, HALF_WIDTH + HALF_WIDTH // 2
    paint(flag_x, skia.Color(76, 191, 75), (
        (3, 0), (13, 0), (15, 2), (10, 4), (15, 6), (13, 9), (5, 9),
        (5, 15), (9, 15), (9, 17), (2, 17), (2, 15), (3, 15),
    ))
    paint(stop_x, skia.Color(235, 235, 235), (
        (4, 0), (14, 0), (18, 4), (18, 14), (14, 18), (4, 18), (0, 14), (0, 4),
    ))
    paint(stop_x, skia.Color(207, 66, 56), (
        (5, 2), (13, 2), (16, 5), (16, 13), (13, 16), (5, 16), (2, 13), (2, 5),
    ))
    rgba = surface.makeImageSnapshot().toarray(colorType=skia.ColorType.kRGBA_8888_ColorType)
    frame[STAGE_BYTES : STAGE_WIDTH * PLAY_HEIGHT * 3] = rgba[..., :3].tobytes()
