"""Paint a native Scratch stage, one stage unit per pixel."""

from __future__ import annotations

import math

import numpy as np
import skia

from .project import Project, Target

STAGE_WIDTH = 128
STAGE_HEIGHT = 160
PANEL_BYTES = STAGE_WIDTH * STAGE_HEIGHT * 3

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


def sprite_bounds(sprite: Target) -> tuple[float, float, float, float] | None:
    """Axis-aligned stage-unit box of a sprite, with rotation folded in."""
    costume = sprite.costume
    if costume is None or costume.empty or sprite.size <= 0.0:
        return None
    scale = sprite.size / 100.0 / costume.resolution
    cx, cy = costume.center
    # Offsets of the image edges from the rotation centre, in stage units (y up).
    left, right = -cx * scale, (costume.image.width() - cx) * scale
    top, bottom = cy * scale, (cy - costume.image.height()) * scale
    if sprite.rotation_style == "all around":
        radians = math.radians(90.0 - sprite.direction)
        cos, sin = math.cos(radians), math.sin(radians)
        corners = [(x * cos - y * sin, x * sin + y * cos) for x in (left, right) for y in (top, bottom)]
        xs, ys = [c[0] for c in corners], [c[1] for c in corners]
        left, right, bottom, top = min(xs), max(xs), min(ys), max(ys)
    elif sprite.rotation_style == "left-right" and sprite.direction < 0:
        left, right = -right, -left
    return (sprite.x + left, sprite.y + bottom, sprite.x + right, sprite.y + top)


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
    def __init__(self, project: Project, *, width: int = STAGE_WIDTH, height: int = STAGE_HEIGHT) -> None:
        self.project = project
        self.width, self.height = width, height
        self.surface = skia.Surface(width, height)
        self._colour_surface: skia.Surface | None = None
        # Pen marks live between the backdrop and the sprites and outlast a tick.
        self.pen_surface = skia.Surface(width, height)
        self._paint = skia.Paint(AntiAlias=False)
        self._sampling = skia.SamplingOptions(skia.FilterMode.kNearest)
        self._text_paint = skia.Paint(AntiAlias=False, Color=skia.ColorBLACK)
        self._balloon_paint = skia.Paint(AntiAlias=False, Color=skia.ColorWHITE)
        self._quantise_paint = skia.Paint(AntiAlias=False)
        self._mask_paint = skia.Paint(AntiAlias=False)
        self._mask_cache: dict[int, tuple[Target, tuple, np.ndarray]] = {}
        self._pen_paint = skia.Paint(AntiAlias=False)
        self._outline_paint = skia.Paint(
            AntiAlias=False, Color=skia.ColorBLACK, Style=skia.Paint.kStroke_Style, StrokeWidth=1.0
        )

    def stage_to_px(self, x: float, y: float) -> tuple[float, float]:
        return self.width / 2 + x, self.height / 2 - y

    def touching_edge(self, sprite: Target) -> bool:
        bounds = sprite_bounds(sprite)
        if bounds is None:
            return False
        left, bottom, right, top = bounds
        return (
            left < -self.width / 2 or right > self.width / 2
            or bottom < -self.height / 2 or top > self.height / 2
        )

    def render_stage(self) -> skia.Image:
        """Paint the stage on the same lattice used for collision sensing."""
        self._mask_cache.clear()
        self._draw_scene(self.surface.getCanvas())
        return self.surface.makeImageSnapshot()

    def _draw_scene(self, canvas: skia.Canvas, *, exclude: Target | None = None) -> None:
        canvas.clear(skia.ColorBLACK)
        self._draw_backdrop(canvas)
        canvas.drawImage(
            self.pen_surface.makeImageSnapshot(), 0.0, 0.0, self._sampling, self._pen_paint
        )
        for sprite in self.project.sprites:
            if sprite is not exclude:
                self._draw_sprite(canvas, sprite)
        if exclude is None:
            for sprite in self.project.sprites:
                self._draw_bubble(canvas, sprite)

    def touches_colour(self, sprite: Target, colour: tuple[int, int, int], ink: tuple[int, int, int] | None = None) -> bool:
        mask = self.ink_mask(sprite)
        if mask is None or not mask.any():
            return False
        if self._colour_surface is None:
            self._colour_surface = skia.Surface(self.width, self.height)
        surface = self._colour_surface
        canvas = surface.getCanvas()

        def matches(rgb: tuple[int, int, int]) -> np.ndarray:
            pixels = surface.makeImageSnapshot().toarray(colorType=skia.ColorType.kRGBA_8888_ColorType)
            return (pixels[..., 3] > 0) & np.all(
                np.abs(pixels[..., :3].astype(np.int16) - np.array(rgb, dtype=np.int16)) <= 8,
                axis=-1,
            )

        if ink is not None:
            canvas.clear(skia.ColorTRANSPARENT)
            self._draw_sprite(canvas, sprite)
            mask = mask & matches(ink)
            if not mask.any():
                return False
        self._draw_scene(canvas, exclude=sprite)
        return bool((mask & matches(colour)).any())

    def render(self) -> bytes:
        pixels = self.render_stage().toarray(colorType=skia.ColorType.kRGBA_8888_ColorType)
        return pixels[..., :3].tobytes()

    def clear_pen(self) -> None:
        self.pen_surface.getCanvas().clear(skia.ColorTRANSPARENT)

    def draw_pen_line(self, start, end, colour: tuple[int, int, int], size: float) -> None:
        paint = skia.Paint(AntiAlias=True, Color=skia.Color(*colour))
        paint.setStrokeWidth(max(size, 1.0))
        paint.setStrokeCap(skia.Paint.kRound_Cap)
        paint.setStyle(skia.Paint.kStroke_Style)
        canvas = self.pen_surface.getCanvas()
        canvas.drawLine(*self.stage_to_px(*start), *self.stage_to_px(*end), paint)

    def draw_pen_dot(self, point, colour: tuple[int, int, int], size: float) -> None:
        paint = skia.Paint(AntiAlias=True, Color=skia.Color(*colour))
        canvas = self.pen_surface.getCanvas()
        radius = max(size, 1.0) / 2.0
        canvas.drawCircle(*self.stage_to_px(*point), radius, paint)

    def stamp(self, sprite: Target) -> None:
        """Draw a sprite onto the pen layer, exactly as it stands this frame."""
        self._draw_sprite(self.pen_surface.getCanvas(), sprite)

    def _draw_backdrop(self, canvas: skia.Canvas) -> None:
        costume = self.project.stage.costume
        if costume is None:
            return
        image = costume.image
        density = costume.resolution
        left, top = self.stage_to_px(-costume.center[0] / density, costume.center[1] / density)
        destination = skia.Rect.MakeXYWH(left, top, image.width() / density, image.height() / density)
        effects = self.project.stage.effects
        self._paint.setAlphaf((100.0 - effects.get("ghost", 0.0)) / 100.0)
        self._paint.setColorFilter(_colour_filter(effects))
        canvas.drawImageRect(
            image,
            skia.Rect.MakeWH(image.width(), image.height()),
            destination,
            self._sampling,
            self._paint,
        )

    def _draw_sprite(self, canvas: skia.Canvas, sprite: Target, *, mask: bool = False) -> None:
        costume = sprite.costume
        if costume is None or costume.empty or not sprite.visible or sprite.size <= 0.0:
            return
        effects = sprite.effects
        bulge = 1.0 + effects.get("fisheye", 0.0) / 100.0
        if bulge <= 0.0:
            return
        if mask:
            paint = self._mask_paint
        else:
            ghost = effects.get("ghost", 0.0)
            if ghost >= 100.0:
                return
            paint = self._paint
            paint.setAlphaf((100.0 - ghost) / 100.0)
            paint.setColorFilter(_colour_filter(effects))
        image = costume.image
        factor = sprite.size / 100.0 / costume.resolution * bulge
        center_x, center_y = costume.center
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
        self._place(canvas, sprite)
        canvas.drawImageRect(image, source, rect, self._sampling, paint)
        canvas.restore()

    def _place(self, canvas: skia.Canvas, sprite: Target) -> None:
        canvas.translate(*self.stage_to_px(sprite.x, sprite.y))
        if sprite.rotation_style == "left-right":
            if sprite.direction < 0:
                canvas.scale(-1.0, 1.0)
        elif sprite.rotation_style == "all around":
            canvas.rotate(sprite.direction - 90.0)
        # Whirl twists the sprite; a whole-sprite rotation is the approximation
        # this renderer can make without a mesh.
        whirl = sprite.effects.get("whirl", 0.0)
        if whirl:
            canvas.rotate(whirl)

    def ink_mask(self, sprite: Target) -> np.ndarray | None:
        """Sample the sprite's alpha silhouette on the same grid as drawing."""
        costume = sprite.costume
        if costume is None or costume.empty or not sprite.visible or sprite.size <= 0.0:
            return None
        key = (
            id(costume), sprite.x, sprite.y, sprite.size, sprite.direction, sprite.rotation_style,
            tuple(sorted(sprite.effects.items())),
        )
        # Keyed by id, but a clone can be deleted and another created inside one
        # tick and land on the same id: the identity check keeps a stale mask
        # from being handed to a different sprite.
        cached = self._mask_cache.get(id(sprite))
        if cached is not None and cached[0] is sprite and cached[1] == key:
            return cached[2]
        surface = skia.Surface(self.width, self.height)
        canvas = surface.getCanvas()
        canvas.clear(skia.ColorTRANSPARENT)
        self._draw_sprite(canvas, sprite, mask=True)
        mask = surface.makeImageSnapshot().toarray()[..., 3] > 0
        self._mask_cache[id(sprite)] = (sprite, key, mask)
        return mask

    def masks_overlap(self, a: Target, b: Target) -> bool:
        first, second = self.ink_mask(a), self.ink_mask(b)
        if first is None or second is None:
            return False
        return bool((first & second).any())

    def _draw_bubble(self, canvas: skia.Canvas, sprite: Target) -> None:
        text = sprite.bubble.strip()
        if not text or not sprite.visible:
            return
        text = text[:_BUBBLE_MAX_CHARS].upper()
        width = len(text) * _GLYPH_ADVANCE + 1
        height = _GLYPH_HEIGHT + 2
        bounds = sprite_bounds(sprite)
        top = self.stage_to_px(sprite.x, bounds[3] if bounds else sprite.y)[1] - height - 1
        left = min(max(self.stage_to_px(sprite.x, sprite.y)[0] - width / 2, 0), self.width - width)
        top = min(max(top, 0), self.height - height)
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
