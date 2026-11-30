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
    if costume is None or costume.empty:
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


def _quantise_cell(effects: dict[str, float]) -> float:
    """Pixelate and mosaic both trade resolution for blockiness; one knob does both."""
    pixelate = max(effects.get("pixelate", 0.0), 0.0)
    mosaic = max(effects.get("mosaic", 0.0), 0.0)
    if pixelate <= 0 and mosaic <= 0:
        return 1.0
    return 1.0 + max(pixelate, mosaic) / 10.0


def _quantise(renderer, image, source, rect, cell: float):
    width = max(1, round(rect.width() / cell))
    height = max(1, round(rect.height() / cell))
    surface = skia.Surface(width, height)
    small = surface.getCanvas()
    small.clear(skia.ColorTRANSPARENT)
    small.drawImageRect(image, source, skia.Rect.MakeWH(width, height), renderer._sampling,
                        renderer._quantise_paint)
    return (
        surface.makeImageSnapshot(),
        skia.Rect.MakeWH(width, height),
        skia.Rect.MakeWH(rect.width(), rect.height()).makeOffset(rect.left(), rect.top()),
    )


def _colour_filter(effects: dict[str, float]):
    """Brightness and colour as one 5x4 matrix, in Scratch's raster stage."""
    brightness = effects.get("brightness", 0.0)
    colour = effects.get("color", 0.0)
    if not brightness and not colour:
        return skia.ColorFilters.Matrix([
            1.0, 0.0, 0.0, 0.0, 0.0,
            0.0, 1.0, 0.0, 0.0, 0.0,
            0.0, 0.0, 1.0, 0.0, 0.0,
            0.0, 0.0, 0.0, 1.0, 0.0,
        ])
    shift = brightness * 2.55
    matrix = _hue_matrix(colour / 200.0)
    matrix[4] = matrix[9] = matrix[14] = shift
    return skia.ColorFilters.Matrix(matrix)


def _hue_matrix(turns: float) -> list[float]:
    """Luminance-preserving hue rotation, as a skia 5x4 colour matrix."""
    angle = turns * 2.0 * math.pi
    cos, sin = math.cos(angle), math.sin(angle)
    lr, lg, lb = 0.213, 0.715, 0.072
    return [
        lr + cos * (1 - lr) - sin * lr,
        lg - cos * lg - sin * lg,
        lb - cos * lb + sin * (1 - lb),
        0.0,
        0.0,
        lr - cos * lr + sin * 0.143,
        lg + cos * (1 - lg) + sin * 0.140,
        lb - cos * lb - sin * 0.283,
        0.0,
        0.0,
        lr - cos * lr - sin * (1 - lr),
        lg - cos * lg + sin * lg,
        lb + cos * (1 - lb) + sin * lb,
        0.0,
        0.0,
        0.0,
        0.0,
        0.0,
        1.0,
        0.0,
    ]


class Renderer:
    def __init__(self, project: Project) -> None:
        self.project = project
        self.surface = skia.Surface(STAGE_WIDTH, STAGE_HEIGHT)
        # Pen marks live between the backdrop and the sprites and outlast a tick.
        self.pen_surface = skia.Surface(STAGE_WIDTH, STAGE_HEIGHT)
        self.frame = np.zeros((PANEL_HEIGHT, STAGE_WIDTH, 3), dtype=np.uint8)
        self._paint = skia.Paint(AntiAlias=False)
        self._sampling = skia.SamplingOptions(skia.FilterMode.kNearest)
        self._text_paint = skia.Paint(AntiAlias=False, Color=skia.ColorBLACK)
        self._balloon_paint = skia.Paint(AntiAlias=False, Color=skia.ColorWHITE)
        self._quantise_paint = skia.Paint(AntiAlias=False)
        self._pen_paint = skia.Paint(AntiAlias=False)
        self._outline_paint = skia.Paint(
            AntiAlias=False, Color=skia.ColorBLACK, Style=skia.Paint.kStroke_Style, StrokeWidth=1.0
        )

    def render(self) -> bytes:
        canvas = self.surface.getCanvas()
        canvas.clear(skia.ColorBLACK)
        self._draw_backdrop(canvas)
        canvas.drawImage(
            self.pen_surface.makeImageSnapshot(), 0.0, 0.0, self._sampling, self._pen_paint
        )
        for sprite in self.project.sprites:
            self._draw_sprite(canvas, sprite)
        for sprite in self.project.sprites:
            self._draw_bubble(canvas, sprite)
        snapshot = self.surface.makeImageSnapshot()
        pixels = snapshot.toarray()  # premultiplied, composited over opaque black
        self.frame[:STAGE_HEIGHT] = pixels[..., :3]
        self.frame[STAGE_HEIGHT:] = 0
        return self.frame.tobytes()

    def clear_pen(self) -> None:
        self.pen_surface.getCanvas().clear(skia.ColorTRANSPARENT)

    def draw_pen_line(self, start, end, colour: tuple[int, int, int], size: float) -> None:
        paint = skia.Paint(AntiAlias=True, Color=skia.Color(*colour))
        paint.setStrokeWidth(max(size * UNIT, 1.0))
        paint.setStrokeCap(skia.Paint.kRound_Cap)
        paint.setStyle(skia.Paint.kStroke_Style)
        canvas = self.pen_surface.getCanvas()
        canvas.drawLine(*stage_to_px(*start), *stage_to_px(*end), paint)

    def draw_pen_dot(self, point, colour: tuple[int, int, int], size: float) -> None:
        paint = skia.Paint(AntiAlias=True, Color=skia.Color(*colour))
        canvas = self.pen_surface.getCanvas()
        radius = max(size * UNIT, 1.0) / 2.0
        canvas.drawCircle(*stage_to_px(*point), radius, paint)

    def stamp(self, sprite: Target) -> None:
        """Draw a sprite onto the pen layer, exactly as it stands this frame."""
        self._draw_sprite(self.pen_surface.getCanvas(), sprite)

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
        if costume is None or costume.empty or not sprite.visible:
            return
        effects = sprite.effects
        ghost = effects.get("ghost", 0.0)
        if ghost >= 100.0:
            return
        bulge = 1.0 + effects.get("fisheye", 0.0) / 100.0
        if bulge <= 0.0:
            return
        image = costume.image
        paint = self._paint
        paint.setAlphaf((100.0 - ghost) / 100.0)
        paint.setColorFilter(_colour_filter(effects))  # None clears the filter
        factor = UNIT * sprite.size / 100.0 / costume.resolution * bulge
        center_x = costume.center[0] * costume.resolution
        center_y = costume.center[1] * costume.resolution
        rect = skia.Rect.MakeLTRB(
            -center_x * factor,
            -center_y * factor,
            (image.width() - center_x) * factor,
            (image.height() - center_y) * factor,
        )
        source = skia.Rect.MakeWH(image.width(), image.height())
        cell = _quantise_cell(effects)
        if cell > 1:
            image, source, rect = _quantise(self, image, source, rect, cell)
        canvas.save()
        canvas.translate(*stage_to_px(sprite.x, sprite.y))
        if sprite.rotation_style == "left-right":
            if sprite.direction < 0:
                canvas.scale(-1.0, 1.0)
        elif sprite.rotation_style == "all around":
            canvas.rotate(90.0 - sprite.direction)
        # Whirl twists the sprite; a whole-sprite rotation is the approximation
        # this renderer can make without a mesh.
        whirl = effects.get("whirl", 0.0)
        if whirl:
            canvas.rotate(whirl)
        canvas.drawImageRect(image, source, rect, self._sampling, paint)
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
