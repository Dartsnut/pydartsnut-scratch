"""Rasterise an SVG costume, doing by hand what Skia's SVGDOM cannot.

Measured on skia-python 144: `SVGDOM` draws no `<image>` (no resource provider is
bound, a data URI included), no `<text>` (it takes no `FontMgr`, and the build
binds no SkParagraph), and draws `stroke-width="0"` as a one-pixel stroke — which
is how scratch-paint outlines almost every shape in its stroke colour.

So the document is walked once, at open. Shapes still go through `SVGDOM`, but only
the run of shapes between two `<image>`/`<text>` elements at a time; the image or
text is composited onto the same surface under its cumulative transform in between.
That keeps document z-order exact. The limits are named at their sites below.

An `<image>` reads only a `data:` URI or a member of the project archive (by its
md5ext name). Any other href — absolute, `file://`, relative — is refused by name:
opening a project never reads the viewer's disk.
"""

from __future__ import annotations

import base64
import copy
import functools
import logging
import math
import re
import urllib.parse
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import skia

log = logging.getLogger(__name__)

_SVG_NS = "http://www.w3.org/2000/svg"
_XLINK_NS = "http://www.w3.org/1999/xlink"
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
ET.register_namespace("", _SVG_NS)
ET.register_namespace("xlink", _XLINK_NS)

# Drawn by SVGDOM, kept in a run. `use` is one of them: it stays with its run.
_SHAPES = {"path", "rect", "circle", "ellipse", "line", "polyline", "polygon", "use"}
# Never drawn where they stand; shapes inside them are not part of any run.
_UNRENDERED = {
    "defs", "clipPath", "mask", "symbol", "pattern", "marker", "filter",
    "linearGradient", "radialGradient", "style", "title", "desc", "metadata",
}  # fmt: skip
_INHERITED = (
    "fill", "fill-opacity", "stroke", "stroke-width", "stroke-opacity",
    "font-family", "font-size", "font-weight", "font-style", "text-anchor",
)  # fmt: skip

_NUMBER = re.compile(r"\s*[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?")
_TRANSFORM = re.compile(r"(translate|scale|rotate|matrix|skewX|skewY)\s*\(([^)]*)\)")
_SAMPLING = skia.SamplingOptions(skia.FilterMode.kLinear, skia.MipmapMode.kLinear)

_BLEND = {
    "normal": skia.BlendMode.kSrcOver,
    "multiply": skia.BlendMode.kMultiply,
    "screen": skia.BlendMode.kScreen,
    "overlay": skia.BlendMode.kOverlay,
    "darken": skia.BlendMode.kDarken,
    "lighten": skia.BlendMode.kLighten,
}
_NAMED = {
    "black": 0x000000, "white": 0xFFFFFF, "red": 0xFF0000, "green": 0x008000,
    "blue": 0x0000FF, "yellow": 0xFFFF00, "gray": 0x808080, "grey": 0x808080,
    "orange": 0xFFA500, "purple": 0x800080, "pink": 0xFFC0CB, "brown": 0xA52A2A,
    "cyan": 0x00FFFF, "magenta": 0xFF00FF, "transparent": None,
}  # fmt: skip


# --- fonts -----------------------------------------------------------------
# No font ships with the engine (and none may be copied into it): a family is
# resolved to the first system file that exists, per class, and cached. Scratch's
# own faces are not on any system, so Handwriting/Marker/Curly/Pixel are an
# *approximation* — a face of the same character, or Sans — and say so when used.
_SYSTEM = "/System/Library/Fonts/"
_SUPPLEMENTAL = "/System/Library/Fonts/Supplemental/"
_LINUX = ("/usr/share/fonts/truetype/dejavu/", "/usr/share/fonts/truetype/liberation/")
_CANDIDATES: dict[str, tuple[str, ...]] = {
    "sans": (
        _SYSTEM + "Helvetica.ttc", _SUPPLEMENTAL + "Arial.ttf",
        _LINUX[0] + "DejaVuSans.ttf", _LINUX[1] + "LiberationSans-Regular.ttf",
        "C:/Windows/Fonts/arial.ttf",
    ),
    "serif": (
        _SYSTEM + "Times.ttc", _SUPPLEMENTAL + "Times New Roman.ttf",
        _LINUX[0] + "DejaVuSerif.ttf", _LINUX[1] + "LiberationSerif-Regular.ttf",
        "C:/Windows/Fonts/times.ttf",
    ),
    "mono": (
        _SYSTEM + "Monaco.ttf", _SUPPLEMENTAL + "Courier New.ttf",
        _LINUX[0] + "DejaVuSansMono.ttf", _LINUX[1] + "LiberationMono-Regular.ttf",
        "C:/Windows/Fonts/cour.ttf",
    ),
    "handwriting": (_SUPPLEMENTAL + "Bradley Hand Bold.ttf", _SYSTEM + "Noteworthy.ttc"),
    "marker": (_SYSTEM + "MarkerFelt.ttc", _SUPPLEMENTAL + "Chalkduster.ttf"),
    "curly": (_SUPPLEMENTAL + "SnellRoundhand.ttc", _SUPPLEMENTAL + "Apple Chancery.ttf"),
}  # fmt: skip
_FAMILY_CLASS = {
    "sans serif": "sans", "sans-serif": "sans", "scratch": "sans", "helvetica": "sans",
    "arial": "sans", "serif": "serif", "times": "serif", "times new roman": "serif",
    "monospace": "mono", "courier": "mono", "courier new": "mono", "pixel": "mono",
    "handwriting": "handwriting", "marker": "marker", "curly": "curly",
}  # fmt: skip
# Classes whose face we reproduce; `pixel` shares "mono" but is not a pixel face.
_EXACT = {"sans", "serif", "mono"}


@functools.cache
def _load_face(path: str) -> skia.Typeface | None:
    return skia.Typeface.MakeFromFile(path, 0) if Path(path).is_file() else None


@functools.cache
def _resolve(family: str) -> tuple[skia.Typeface | None, bool]:
    """The face for a CSS `font-family` list, and whether it is only an approximation."""
    names = [n.strip().strip("'\"").lower() for n in family.split(",")]
    known = next((n for n in names if n in _FAMILY_CLASS), None)
    klass = _FAMILY_CLASS[known] if known else "sans"
    approximate = known is None or known == "pixel" or klass not in _EXACT
    for tried, candidates in ((klass, _CANDIDATES[klass]), ("sans", _CANDIDATES["sans"])):
        for path in candidates:
            face = _load_face(path)
            if face is not None:
                return face, approximate or tried != klass
    return None, True


@functools.cache
def _glyph_fallback(codepoint: int) -> skia.Typeface | None:
    """Some installed face that has this character (CJK, symbols), if the OS knows one."""
    return skia.FontMgr.RefDefault().matchFamilyStyleCharacter(
        "", skia.FontStyle(), [], codepoint
    )


def _font(face: skia.Typeface, size: float, bold: bool, italic: bool) -> skia.Font:
    font = skia.Font(face, size)
    font.setEmbolden(bold)  # one regular face stands in for every weight
    font.setSkewX(-0.25 if italic else 0.0)
    font.setSubpixel(True)
    return font


# --- small parsers ---------------------------------------------------------
def _local(tag: object) -> str:
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _num(value: str | None, default: float | None = None) -> float | None:
    match = _NUMBER.match(value or "")
    return float(match.group()) if match else default


def _own(el: ET.Element) -> dict[str, str]:
    """An element's presentation properties: attributes, then its `style` over them."""
    props = {k: v for k, v in el.attrib.items() if not k.startswith("{")}
    for declaration in props.get("style", "").split(";"):
        key, _, value = declaration.partition(":")
        if value:
            props[key.strip()] = value.strip()
    return props


def _matrix(value: str | None) -> skia.Matrix:
    result = skia.Matrix.I()
    for fn, args in _TRANSFORM.findall(value or ""):
        a = [float(v) for v in re.split(r"[\s,]+", args.strip()) if v]
        if fn == "translate":
            step = skia.Matrix.Translate(a[0], a[1] if len(a) > 1 else 0.0)
        elif fn == "scale":
            step = skia.Matrix.Scale(a[0], a[1] if len(a) > 1 else a[0])
        elif fn == "rotate":
            step = skia.Matrix.RotateDeg(a[0], skia.Point(a[1], a[2])) if len(a) == 3 else (
                skia.Matrix.RotateDeg(a[0])
            )
        elif fn == "matrix":
            step = skia.Matrix.MakeAll(a[0], a[2], a[4], a[1], a[3], a[5], 0, 0, 1)
        elif fn == "skewX":
            step = skia.Matrix.MakeAll(1, math.tan(math.radians(a[0])), 0, 0, 1, 0, 0, 0, 1)
        else:
            step = skia.Matrix.MakeAll(1, 0, 0, math.tan(math.radians(a[0])), 1, 0, 0, 0, 1)
        result = skia.Matrix.Concat(result, step)
    return result


def _color(value: str, alpha: float) -> int | None:
    """ARGB for a CSS colour, or None for `none`. Raises ValueError if it is not one we read."""
    value = value.strip().lower()
    if value == "none":
        return None
    rgb: int | None
    if value in _NAMED:
        rgb = _NAMED[value]
        if rgb is None:
            return None
    elif re.fullmatch(r"#[0-9a-f]{6}", value):
        rgb = int(value[1:], 16)
    elif re.fullmatch(r"#[0-9a-f]{3}", value):
        rgb = int("".join(c * 2 for c in value[1:]), 16)
    elif match := re.fullmatch(r"rgb\(\s*(\d+)[\s,]+(\d+)[\s,]+(\d+)\s*\)", value):
        r, g, b = (min(255, int(v)) for v in match.groups())
        rgb = r << 16 | g << 8 | b
    else:
        raise ValueError(value)
    return skia.ColorSetARGB(round(255 * max(0.0, min(1.0, alpha))), rgb >> 16 & 255, rgb >> 8 & 255, rgb & 255)


# --- the walk --------------------------------------------------------------
@dataclass
class _Special:
    """An `<image>` or `<text>`: composited by us, in document order."""

    el: ET.Element
    ctm: skia.Matrix
    props: dict[str, str]  # inherited, then the element's own
    opacity: float  # cumulative over the element and its ancestors


def _collect(
    node: ET.Element, ctm: skia.Matrix, inherited: dict[str, str], opacity: float,
    layers: list, counter: list[int],
) -> None:  # fmt: skip
    for child in node:
        tag = _local(child.tag)
        if not tag or tag in _UNRENDERED:
            continue
        own = _own(child)
        if own.get("display") == "none":
            continue
        props = {**inherited, **{k: own[k] for k in _INHERITED if k in own}}
        leaf = tag in _SHAPES or tag in ("image", "text")
        if leaf and _num(props.get("stroke-width")) == 0:
            # Skia draws a zero-width stroke as a hairline; SVG draws nothing.
            child.set("stroke", "none")
            if "style" in child.attrib:
                child.set("style", child.get("style", "") + ";stroke:none")
            props["stroke"] = "none"
        child_ctm = skia.Matrix.Concat(ctm, _matrix(own.get("transform")))
        child_opacity = opacity * (_num(own.get("opacity"), 1.0) or 0.0)
        if tag in ("image", "text"):
            layers.append(_Special(child, child_ctm, {**props, **own}, child_opacity))
        elif tag in _SHAPES:
            child.set("data-z", str(counter[0]))
            if layers and isinstance(layers[-1], set):
                layers[-1].add(str(counter[0]))
            else:
                layers.append({str(counter[0])})
            counter[0] += 1
        else:
            _collect(child, child_ctm, props, child_opacity, layers, counter)


def _dom(data: bytes) -> skia.SVGDOM:
    dom = skia.SVGDOM.MakeFromStream(skia.MemoryStream(data))
    if dom is None:
        raise ValueError("not valid SVG")
    return dom


def _size(root: ET.Element, data: bytes) -> tuple[int, int]:
    size = _dom(data).containerSize()
    width, height = int(round(size.width())), int(round(size.height()))  # noqa: RUF046
    if width <= 0 or height <= 0:
        box = [_num(v) for v in re.split(r"[\s,]+", root.get("viewBox", "").strip())]
        if len(box) == 4 and box[2] and box[3]:
            width, height = int(box[2]), int(box[3])
    return width, height


def _root_matrix(root: ET.Element, width: int, height: int) -> skia.Matrix:
    """viewBox to container, as SVGDOM does it (xMidYMid meet; other aspect modes: shortcut)."""
    box = [_num(v) for v in re.split(r"[\s,]+", root.get("viewBox", "").strip())]
    if len(box) != 4 or not box[2] or not box[3]:
        return skia.Matrix.I()
    scale = min(width / box[2], height / box[3])
    tx = (width - box[2] * scale) / 2 - box[0] * scale
    ty = (height - box[3] * scale) / 2 - box[1] * scale
    return skia.Matrix.MakeAll(scale, 0, tx, 0, scale, ty, 0, 0, 1)


def _draw_shapes(canvas: skia.Canvas, root: ET.Element, keep: set[str], size: tuple[int, int]) -> None:
    doc = copy.deepcopy(root)
    for parent in doc.iter():
        for child in list(parent):
            if _local(child.tag) in ("image", "text") or child.get("data-z", "") not in keep and "data-z" in child.attrib:
                parent.remove(child)
    dom = _dom(ET.tostring(doc))
    dom.setContainerSize(skia.Size(*size))
    dom.render(canvas)


# --- composited elements ---------------------------------------------------
def _paint(special: _Special, name: str) -> skia.Paint:
    paint = skia.Paint(AntiAlias=True)
    mode = special.props.get("mix-blend-mode", "normal")
    if mode not in _BLEND:
        log.warning("costume %s: mix-blend-mode %r is not supported; drawn as normal", name, mode)
    paint.setBlendMode(_BLEND.get(mode, skia.BlendMode.kSrcOver))
    return paint


def _href_bytes(href: str, read_asset: Callable[[str], bytes | None]) -> bytes | None:
    if href.startswith("data:"):
        head, _, payload = href.partition(",")
        if ";base64" in head:
            return base64.b64decode(payload + "=" * (-len(payload) % 4))
        return urllib.parse.unquote_to_bytes(payload)
    # Only members of the archive being opened: a project must not read the viewer's disk.
    return read_asset(href)


def _draw_image(canvas: skia.Canvas, special: _Special, name: str, read_asset: Callable[[str], bytes | None]) -> None:
    el = special.el
    href = el.get(f"{{{_XLINK_NS}}}href") or el.get("href") or ""
    data = _href_bytes(href, read_asset)
    if data is None:
        log.warning("costume %s: <image> href %.60r is neither a data URI nor a member of the project archive; not drawn", name, href)
        return
    if data.lstrip().startswith((b"<svg", b"<?xml")):
        try:
            image = rasterise_svg(data, name, read_asset)
        except ValueError:
            image = None
    else:
        image = skia.Image.MakeFromEncoded(data)  # lazy, borrows `data`: drawn before it goes
    if image is None:
        log.warning("costume %s: <image> href %.60r is not a decodable image; not drawn", name, href)
        return
    x, y = _num(el.get("x"), 0.0), _num(el.get("y"), 0.0)
    width = _num(el.get("width")) or image.width()
    height = _num(el.get("height")) or image.height()
    if not el.get("preserveAspectRatio", "").startswith("none"):
        fit = min(width / image.width(), height / image.height())
        x += (width - image.width() * fit) / 2  # shortcut: xMidYMid only
        y += (height - image.height() * fit) / 2
        width, height = image.width() * fit, image.height() * fit
    paint = _paint(special, name)
    paint.setAlphaf(special.opacity)
    canvas.save()
    canvas.concat(special.ctm)
    canvas.drawImageRect(image, skia.Rect.MakeXYWH(x, y, width, height), _SAMPLING, paint)
    canvas.restore()


def _pieces(text: ET.Element):
    yield text, text.text
    for child in text:
        if _local(child.tag) == "tspan":  # shortcut: tspans nested deeper contribute no text
            yield child, child.text
        yield None, child.tail


def _runs(string: str, font: skia.Font, bold: bool, italic: bool, missing: list[str]) -> list[tuple[str, skia.Font]]:
    """Split by which face has each character; a character no face has is recorded."""
    runs: list[list] = []
    for ch, glyph in zip(string, font.textToGlyphs(string)):
        use = font
        if glyph == 0 and not ch.isspace():
            alt = _glyph_fallback(ord(ch))
            if alt is None:
                missing.append(ch)
            else:
                use = _font(alt, font.getSize(), bold, italic)
        if runs and runs[-1][1] is use:
            runs[-1][0] += ch
        else:
            runs.append([ch, use])
    return [(s, f) for s, f in runs]


def _draw_text(canvas: skia.Canvas, special: _Special, name: str) -> None:
    text, props = special.el, special.props
    family = props.get("font-family", "sans-serif")
    face, approximate = _resolve(family)
    if face is None:
        log.warning("costume %s: <text> in %r has no usable font on this system; text not drawn", name, family)
        return
    if approximate:
        log.warning("costume %s: font %r is approximated by %s", name, family, face.getFamilyName())
    weight = props.get("font-weight", "normal")
    bold = weight in ("bold", "bolder") or (_num(weight) or 0) >= 600
    italic = props.get("font-style", "normal") in ("italic", "oblique")
    font = _font(face, _num(props.get("font-size"), 16.0) or 16.0, bold, italic)
    anchor = props.get("text-anchor", "start")
    try:
        fill = _color(props.get("fill", "black"), special.opacity * (_num(props.get("fill-opacity"), 1.0) or 0.0))
        stroke = _color(props.get("stroke", "none"), special.opacity * (_num(props.get("stroke-opacity"), 1.0) or 0.0))
    except ValueError as err:
        log.warning("costume %s: text colour %s is not one we read; text not drawn", name, err)
        return
    preserve = text.get(_XML_SPACE) == "preserve"
    pen_x, pen_y = 0.0, 0.0
    missing: list[str] = []
    canvas.save()
    canvas.concat(special.ctm)
    for el, raw in _pieces(text):
        chunk_start = el is text
        if el is not None:
            xs, ys = el.get("x"), el.get("y")
            if xs is not None:
                pen_x, chunk_start = _num(xs, pen_x), True
            if ys is not None:
                pen_y = _num(ys, pen_y)
            pen_x += _num(el.get("dx"), 0.0)
            pen_y += _num(el.get("dy"), 0.0)
        string = raw or ""
        if not preserve:
            string = re.sub(r"\s+", " ", string)
            if chunk_start:
                string = string.lstrip()
        if not string.strip():
            continue
        runs = _runs(string, font, bold, italic, missing)
        width = sum(f.measureText(s) for s, f in runs)
        left = pen_x - (width if anchor == "end" else width / 2 if anchor == "middle" else 0.0) if chunk_start else pen_x
        cursor = left
        for s, f in runs:
            blob = skia.TextBlob.MakeFromString(s, f)
            for argb, style in ((fill, skia.Paint.kFill_Style), (stroke, skia.Paint.kStroke_Style)):
                if argb is None:
                    continue
                paint = _paint(special, name)
                paint.setStyle(style)
                paint.setColor(argb)
                if style == skia.Paint.kStroke_Style:
                    paint.setStrokeWidth(_num(props.get("stroke-width"), 1.0) or 0.0)
                canvas.drawTextBlob(blob, cursor, pen_y, paint)
            cursor += f.measureText(s)
        pen_x = left + width
    canvas.restore()
    if missing:
        log.warning("costume %s: no installed font has %r; drawn as missing glyphs", name, "".join(dict.fromkeys(missing)))


# --- entry -----------------------------------------------------------------
def rasterise_svg(data: bytes, name: str, read_asset: Callable[[str], bytes | None]) -> skia.Image | None:
    """The costume at its natural size, or None when it has no size to draw at.

    Raises ValueError when `data` is not an SVG at all.
    """
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        # Not XML we can walk; SVGDOM is more forgiving, so let it have the bytes.
        log.warning("costume %s: SVG is not well-formed XML; <image>, <text> and zero-width strokes are not handled", name)
        root = None
    if root is None:
        dom = _dom(data)
        size = dom.containerSize()
        width, height = int(round(size.width())), int(round(size.height()))  # noqa: RUF046
        if width <= 0 or height <= 0:
            return None
        dom.setContainerSize(skia.Size(width, height))
        surface = skia.Surface(width, height)
        surface.getCanvas().clear(skia.ColorTRANSPARENT)
        dom.render(surface.getCanvas())
        return surface.makeImageSnapshot()
    width, height = _size(root, data)
    if width <= 0 or height <= 0:
        log.info("costume %s is blank: it has no width or height to draw at", name)
        return None
    if any(_local(el.tag) == "style" for el in root.iter()):
        # shortcut: <style> rules are not applied (Skia ignores them too); upgrade
        # to a selector pass when a real costume needs it.
        log.warning("costume %s has a <style> block; its rules are not applied, so it may draw with default fill and stroke", name)
    layers: list = []
    _collect(root, _root_matrix(root, width, height), {}, 1.0, layers, [0])
    surface = skia.Surface(width, height)
    canvas = surface.getCanvas()
    canvas.clear(skia.ColorTRANSPARENT)
    for layer in layers:
        if not isinstance(layer, _Special):
            _draw_shapes(canvas, root, layer, (width, height))
        elif _local(layer.el.tag) == "image":
            _draw_image(canvas, layer, name, read_asset)
        else:
            _draw_text(canvas, layer, name)
    return surface.makeImageSnapshot()
