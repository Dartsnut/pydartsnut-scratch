"""Paint the 128x96 stage and composite it into the 128x160 panel."""

from __future__ import annotations

import math

import numpy as np
import skia

from .project import Project, Target

STAGE_WIDTH = 128
STAGE_HEIGHT = 96
PANEL_HEIGHT = 160
PANEL_BYTES = STAGE_WIDTH * PANEL_HEIGHT * 3
STAGE_UNITS_X = 240.0
STAGE_UNITS_Y = 180.0
UNIT = STAGE_WIDTH / (2 * STAGE_UNITS_X)  # panel pixels per stage unit

# 3x5 pixel font: enough for a say bubble, nothing more.
_FONT: dict[str, str] = {
    " ": ".../.../.../.../...",
    "A": ".#./#.#/###/#.#/#.#",
    "B": "##./#.#/##./#.#/##.",
    "C": ".##/#../#../#../.##",
    "D": "##./#.#/#.#/#.#/##.",
    "E": "###/#../##./#../###",
    "F": "###/#../##./#../#..",
    "G": ".##/#../#.#/#.#/.##",
    "H": "#.#/#.#/###/#.#/#.#",
    "I": "###/.#./.#./.#./###",
    "J": "..#/..#/..#/#.#/.#.",
    "K": "#.#/#.#/##./#.#/#.#",
    "L": "#../#../#../#../###",
    "M": "#.#/###/###/#.#/#.#",
    "N": "#.#/###/###/###/#.#",
    "O": ".#./#.#/#.#/#.#/.#.",
    "P": "##./#.#/##./#../#..",
    "Q": ".#./#.#/#.#/##./.##",
    "R": "##./#.#/##./#.#/#.#",
    "S": ".##/#../.#./..#/##.",
    "T": "###/.#./.#./.#./.#.",
    "U": "#.#/#.#/#.#/#.#/.##",
    "V": "#.#/#.#/#.#/#.#/.#.",
    "W": "#.#/#.#/###/###/#.#",
    "X": "#.#/#.#/.#./#.#/#.#",
    "Y": "#.#/#.#/.#./.#./.#.",
    "Z": "###/..#/.#./#../###",
    "0": "###/#.#/#.#/#.#/###",
    "1": ".#./##./.#./.#./###",
    "2": "##./..#/.#./#../###",
    "3": "##./..#/.#./..#/##.",
    "4": "#.#/#.#/###/..#/..#",
    "5": "###/#../##./..#/##.",
    "6": ".##/#../##./#.#/.#.",
    "7": "###/..#/.#./.#./.#.",
    "8": ".#./#.#/.#./#.#/.#.",
    "9": ".#./#.#/.##/..#/##.",
    ".": ".../.../.../.../.#.",
    ",": ".../.../.../.#./#..",
    "!": ".#./.#./.#./.../.#.",
    "?": "##./..#/.#./.../.#.",
    "-": ".../.../###/.../...",
    ":": ".../.#./.../.#./...",
    "'": ".#./.#./.../.../...",
}
_GLYPH_ADVANCE = 4
_GLYPH_HEIGHT = 5
_BUBBLE_MAX_CHARS = 18


def stage_to_px(x: float, y: float) -> tuple[float, float]:
    return 64.0 + x * UNIT, 48.0 - y * UNIT


def panel_to_stage(px: float, py: float) -> tuple[float, float]:
    return (px - 64.0) / UNIT, (48.0 - py) / UNIT


def sprite_bounds(sprite: Target) -> tuple[float, float, float, float] | None:
    """Axis-aligned stage-unit box of a sprite, with rotation folded in."""
    costume = sprite.costume
    if costume is None:
        return None
    scale = sprite.size / 100.0
    half_w = costume.image.width() / costume.resolution * scale / 2
    half_h = costume.image.height() / costume.resolution * scale / 2
    if sprite.rotation_style == "all around":
        radians = math.radians(sprite.direction)
        cos, sin = abs(math.cos(radians)), abs(math.sin(radians))
        half_w, half_h = half_w * cos + half_h * sin, half_w * sin + half_h * cos
    return (sprite.x - half_w, sprite.y - half_h, sprite.x + half_w, sprite.y + half_h)


def touching_edge(sprite: Target) -> bool:
    bounds = sprite_bounds(sprite)
    if bounds is None:
        return False
    left, bottom, right, top = bounds
    return (
        left < -STAGE_UNITS_X
        or right > STAGE_UNITS_X
        or bottom < -STAGE_UNITS_Y
        or top > STAGE_UNITS_Y
    )


def point_in_sprite(sprite: Target, x: float, y: float) -> bool:
    bounds = sprite_bounds(sprite)
    if bounds is None or not sprite.visible:
        return False
    left, bottom, right, top = bounds
    return left <= x <= right and bottom <= y <= top


class Renderer:
    def __init__(self, project: Project) -> None:
        self.project = project
        self.surface = skia.Surface(STAGE_WIDTH, STAGE_HEIGHT)
        self.frame = np.zeros((PANEL_HEIGHT, STAGE_WIDTH, 3), dtype=np.uint8)
        self._paint = skia.Paint(AntiAlias=False)
        self._sampling = skia.SamplingOptions(skia.FilterMode.kNearest)
        self._text_paint = skia.Paint(AntiAlias=False, Color=skia.ColorBLACK)
        self._balloon_paint = skia.Paint(AntiAlias=False, Color=skia.ColorWHITE)
        self._outline_paint = skia.Paint(
            AntiAlias=False, Color=skia.ColorBLACK, Style=skia.Paint.kStroke_Style, StrokeWidth=1.0
        )

    def render(self) -> bytes:
        canvas = self.surface.getCanvas()
        canvas.clear(skia.ColorBLACK)
        self._draw_backdrop(canvas)
        for sprite in self.project.sprites:
            self._draw_sprite(canvas, sprite)
        for sprite in self.project.sprites:
            self._draw_bubble(canvas, sprite)
        snapshot = self.surface.makeImageSnapshot()
        pixels = snapshot.toarray()  # premultiplied, composited over opaque black
        self.frame[:STAGE_HEIGHT] = pixels[..., :3]
        self.frame[STAGE_HEIGHT:] = 0
        return self.frame.tobytes()

    def _draw_backdrop(self, canvas: skia.Canvas) -> None:
        costume = self.project.stage.costume
        if costume is None:
            return
        image = costume.image
        cover = max(STAGE_WIDTH / image.width(), STAGE_HEIGHT / image.height())
        width, height = image.width() * cover, image.height() * cover
        destination = skia.Rect.MakeXYWH(
            (STAGE_WIDTH - width) / 2, (STAGE_HEIGHT - height) / 2, width, height
        )
        canvas.drawImageRect(
            image,
            skia.Rect.MakeWH(image.width(), image.height()),
            destination,
            self._sampling,
            self._paint,
        )

    def _draw_sprite(self, canvas: skia.Canvas, sprite: Target) -> None:
        costume = sprite.costume
        if costume is None or not sprite.visible:
            return
        image = costume.image
        paint = self._paint
        paint.setAlphaf(1.0)  # ghosting is out of tracer scope
        factor = UNIT * sprite.size / 100.0 / costume.resolution
        center_x = costume.center[0] * costume.resolution
        center_y = costume.center[1] * costume.resolution
        canvas.save()
        canvas.translate(*stage_to_px(sprite.x, sprite.y))
        if sprite.rotation_style == "left-right":
            if sprite.direction < 0:
                canvas.scale(-1.0, 1.0)
        elif sprite.rotation_style == "all around":
            canvas.rotate(90.0 - sprite.direction)
        canvas.drawImageRect(
            image,
            skia.Rect.MakeWH(image.width(), image.height()),
            skia.Rect.MakeLTRB(
                -center_x * factor,
                -center_y * factor,
                (image.width() - center_x) * factor,
                (image.height() - center_y) * factor,
            ),
            self._sampling,
            paint,
        )
        canvas.restore()

    def _draw_bubble(self, canvas: skia.Canvas, sprite: Target) -> None:
        text = sprite.bubble.strip()
        if not text or not sprite.visible:
            return
        text = text[:_BUBBLE_MAX_CHARS].upper()
        width = len(text) * _GLYPH_ADVANCE + 1
        height = _GLYPH_HEIGHT + 2
        bounds = sprite_bounds(sprite)
        top = stage_to_px(sprite.x, bounds[3] if bounds else sprite.y)[1] - height - 1
        left = min(max(stage_to_px(sprite.x, sprite.y)[0] - width / 2, 0), STAGE_WIDTH - width)
        top = min(max(top, 0), STAGE_HEIGHT - height)
        balloon = skia.Rect.MakeXYWH(left, top, width, height)
        canvas.drawRect(balloon, self._balloon_paint)
        canvas.drawRect(balloon, self._outline_paint)
        for index, character in enumerate(text):
            glyph = _FONT.get(character, _FONT["?"])
            origin_x = left + 1 + index * _GLYPH_ADVANCE
            for row, line in enumerate(glyph.split("/")):
                for column, cell in enumerate(line):
                    if cell == "#":
                        canvas.drawRect(
                            skia.Rect.MakeXYWH(
                                origin_x + column, top + 1 + row, 1, 1
                            ),
                            self._text_paint,
                        )
