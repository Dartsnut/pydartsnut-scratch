"""Block implementations for the tracer subset.

Each statement handler takes ``(engine, thread, block_id, block)`` and returns
True when the thread must give up the rest of this tick. Each reporter takes
``(engine, target, block)`` and returns a value.
"""

from __future__ import annotations

import colorsys
import math
import re

from . import values
from .inputs import key_pressed
from .renderer import point_in_sprite, sprite_bounds

# --- input helpers -----------------------------------------------------------


def substack(block: dict, name: str = "SUBSTACK") -> str | None:
    entry = block.get("inputs", {}).get(name)
    if entry and len(entry) > 1 and isinstance(entry[1], str) and entry[1]:
        return entry[1]
    return None


def _value(engine, thread, block: dict, name: str, default: object = 0):
    return engine.input_value(getattr(thread, "target", thread), block, name, default)


def _number(engine, thread, block: dict, name: str, default: float = 0.0) -> float:
    return values.to_number(_value(engine, thread, block, name, default))


def _choice(engine, target, block: dict, name: str, default: object = "") -> str:
    """A menu value: a field when the block has one, else an input.

    `target` is whatever the caller has: a thread owns one, a reporter is
    handed one.
    """
    field = block.get("fields", {}).get(name)
    if field:
        return values.to_string(field[0]).strip().lower()
    target = getattr(target, "target", target)
    return values.to_string(_value(engine, target, block, name, default)).strip().lower()


# A `run without screen refresh` body still has to end somewhere; this is how
# many blocks it may run in one tick before the next tick takes over.
ALL_AT_ONCE_BUDGET = 100_000


def _wrap_direction(degrees: float) -> float:
    return ((degrees + 179.0) % 360.0) - 179.0


# --- motion ------------------------------------------------------------------


def movesteps(engine, thread, block_id, block) -> bool:
    target = thread.target
    steps = _number(engine, thread, block, "STEPS")
    radians = math.radians(target.direction)
    target.x += steps * math.sin(radians)
    target.y += steps * math.cos(radians)
    return False


def gotoxy(engine, thread, block_id, block) -> bool:
    thread.target.x = _number(engine, thread, block, "X")
    thread.target.y = _number(engine, thread, block, "Y")
    return False


def changexby(engine, thread, block_id, block) -> bool:
    thread.target.x += _number(engine, thread, block, "DX")
    return False


def changeyby(engine, thread, block_id, block) -> bool:
    thread.target.y += _number(engine, thread, block, "DY")
    return False


def setx(engine, thread, block_id, block) -> bool:
    thread.target.x = _number(engine, thread, block, "X")
    return False


def sety(engine, thread, block_id, block) -> bool:
    thread.target.y = _number(engine, thread, block, "Y")
    return False


def _sprite_position(engine, thread, block, name: str) -> tuple[float, float] | None:
    """Where a `go to`/`glide to` target sits: a sprite by name, or the pointer."""
    wanted = values.to_string(_value(engine, thread, block, name, ""))
    if wanted in ("_mouse_", "mouse-pointer"):
        return engine.inputs.pointer
    for target in engine.project.targets():
        if target.name == wanted:
            return target.x, target.y
    return None


def goto(engine, thread, block_id, block) -> bool:
    position = _sprite_position(engine, thread, block, "TO")
    if position is not None:
        thread.target.x, thread.target.y = position
    return False


def glidesecstoxy(engine, thread, block_id, block) -> bool:
    seconds = max(_number(engine, thread, block, "SECS"), 0.0)
    end = (_number(engine, thread, block, "X"), _number(engine, thread, block, "Y"))
    return _glide(engine, thread, block_id, seconds, end)


def glideto(engine, thread, block_id, block) -> bool:
    end = _sprite_position(engine, thread, block, "TO")
    if end is None:
        return False
    seconds = max(_number(engine, thread, block, "SECS"), 0.0)
    return _glide(engine, thread, block_id, seconds, end)


def _glide(engine, thread, block_id, seconds: float, end: tuple[float, float]) -> bool:
    from .runtime import Glide

    glide = thread.glide
    if glide is None:
        if seconds <= 0:
            thread.target.x, thread.target.y = end
            return False
        thread.glide = Glide(
            (thread.target.x, thread.target.y), end, engine.time, engine.time + seconds
        )
        glide = thread.glide
    if glide.done:
        thread.glide = None
        return False
    thread.rewind(block_id)
    return True


def pointtowards(engine, thread, block_id, block) -> bool:
    target = thread.target
    position = _sprite_position(engine, thread, block, "TOWARDS")
    if position is None:
        return False
    dx = position[0] - target.x
    dy = position[1] - target.y
    # Scratch measures direction clockwise from straight up.
    target.direction = _wrap_direction(90.0 - math.degrees(math.atan2(dy, dx)))
    return False


def setrotationstyle(engine, thread, block_id, block) -> bool:
    style = values.to_string(_value(engine, thread, block, "STYLE", "all around"))
    thread.target.rotation_style = style
    return False


def turnright(engine, thread, block_id, block) -> bool:
    target = thread.target
    target.direction = _wrap_direction(target.direction + _number(engine, thread, block, "DEGREES"))
    return False


def turnleft(engine, thread, block_id, block) -> bool:
    target = thread.target
    target.direction = _wrap_direction(target.direction - _number(engine, thread, block, "DEGREES"))
    return False


def pointindirection(engine, thread, block_id, block) -> bool:
    thread.target.direction = _wrap_direction(_number(engine, thread, block, "DIRECTION"))
    return False


def ifonedgebounce(engine, thread, block_id, block) -> bool:
    """Reflect off the stage edge, moving back inside first.

    The correction keeps the next tick from bouncing again on the same edge:
    without it a sprite pushed past the boundary oscillates in place.
    """
    target = thread.target
    bounds = sprite_bounds(target)
    if bounds is None:
        return False
    left, bottom, right, top = bounds
    half_width, half_height = engine.renderer.width / 2, engine.renderer.height / 2
    hit_side = left < -half_width or right > half_width
    hit_vertical = bottom < -half_height or top > half_height
    if not (hit_side or hit_vertical):
        return False
    if left < -half_width:
        target.x += -half_width - left
    elif right > half_width:
        target.x -= right - half_width
    if bottom < -half_height:
        target.y += -half_height - bottom
    elif top > half_height:
        target.y -= top - half_height
    direction = target.direction
    if hit_side:
        direction = -direction
    if hit_vertical:
        direction = 180.0 - direction
    if target.rotation_style == "left-right":
        # The style only ever faces left or right, so vertical reflection has no
        # visual meaning there.
        direction = 90.0 if math.cos(math.radians(direction)) >= 0 else -90.0
    target.direction = _wrap_direction(direction)
    return False


# --- looks -------------------------------------------------------------------


def set_costume(target, choice: object) -> None:
    count = len(target.costumes)
    if count == 0:
        return
    if isinstance(choice, str):
        wanted = choice.strip()
        folded = wanted.lower()
        for index, costume in enumerate(target.costumes):
            if costume.name.lower() == folded:
                target.current_costume = index
                return
        if folded == "next costume":
            target.current_costume = (target.current_costume + 1) % count
            return
        if folded == "previous costume":
            target.current_costume = (target.current_costume - 1) % count
            return
    index = values.to_number(choice)
    if math.isfinite(index):
        target.current_costume = min(max(round(index) - 1, 0), count - 1)


def switchcostume(engine, thread, block_id, block) -> bool:
    set_costume(thread.target, _value(engine, thread, block, "COSTUME", 0))
    return False


def nextcostume(engine, thread, block_id, block) -> bool:
    target = thread.target
    if target.costumes:
        target.current_costume = (target.current_costume + 1) % len(target.costumes)
    return False


def say(engine, thread, block_id, block) -> bool:
    thread.target.bubble = values.to_string(_value(engine, thread, block, "MESSAGE", ""))
    return False


def sayforsecs(engine, thread, block_id, block) -> bool:
    """Show the balloon, yield for the duration, then clear it.

    Clearing belongs to the resume, not to a following block: the thread is
    asleep while the balloon is up, so nothing else could take it down.
    """
    target = thread.target
    target.bubble = values.to_string(_value(engine, thread, block, "MESSAGE", ""))
    seconds = _number(engine, thread, block, "SECS")
    if seconds <= 0:
        target.bubble = ""
        return False
    thread.sleep_until = engine.time + seconds
    thread.on_resume.append(lambda: setattr(target, "bubble", ""))
    return True


_EFFECT_LIMITS = {
    "color": (-100.0, 100.0),
    "fisheye": (-100.0, 100.0),
    "whirl": (-100.0, 100.0),
    "pixelate": (-100.0, 100.0),
    "mosaic": (0.0, 100.0),
    "brightness": (-100.0, 100.0),
    "ghost": (0.0, 100.0),
}


def _effect(engine, thread, block) -> str | None:
    name = _choice(engine, thread, block, "EFFECT", "ghost")
    return name if name in _EFFECT_LIMITS else None


def _store_effect(target, name: str, value: float) -> None:
    low, high = _EFFECT_LIMITS[name]
    target.effects[name] = min(max(value, low), high)


def seteffect(engine, thread, block_id, block) -> bool:
    name = _effect(engine, thread, block)
    if name is not None:
        _store_effect(thread.target, name, _number(engine, thread, block, "VALUE"))
    return False


def changeeffectby(engine, thread, block_id, block) -> bool:
    name = _effect(engine, thread, block)
    if name is not None:
        target = thread.target
        _store_effect(target, name, target.effects.get(name, 0.0) + _number(engine, thread, block, "VALUE"))
    return False


def cleargraphiceffects(engine, thread, block_id, block) -> bool:
    thread.target.effects.clear()
    return False


def setsizeto(engine, thread, block_id, block) -> bool:
    thread.target.size = max(_number(engine, thread, block, "SIZE"), 0.0)
    return False


def changesizeby(engine, thread, block_id, block) -> bool:
    target = thread.target
    target.size = max(target.size + _number(engine, thread, block, "CHANGE"), 0.0)
    return False


def show(engine, thread, block_id, block) -> bool:
    thread.target.visible = True
    return False


def hide(engine, thread, block_id, block) -> bool:
    thread.target.visible = False
    return False


def _move_layer(engine, thread, steps: int) -> None:
    """Shift a sprite within the draw order; the stage is never in that list."""
    sprites = engine.project.sprites
    sprite = thread.target
    if sprite not in sprites:
        return
    index = sprites.index(sprite)
    sprites.pop(index)
    sprites.insert(min(max(index + steps, 0), len(sprites)), sprite)


def gotofrontback(engine, thread, block_id, block) -> bool:
    where = _choice(engine, thread, block, "FRONT_BACK", "front")
    _move_layer(engine, thread, 1 if where == "front" else -len(engine.project.sprites))
    return False


def goforwardbackwardlayers(engine, thread, block_id, block) -> bool:
    steps = int(_number(engine, thread, block, "NUM"))
    if _choice(engine, thread, block, "FORWARD_BACKWARD", "forward") == "backward":
        steps = -steps
    _move_layer(engine, thread, steps)
    return False


def switchbackdropto(engine, thread, block_id, block) -> bool:
    engine.switch_backdrop(_value(engine, thread, block, "BACKDROP", 0))
    return False


def nextbackdrop(engine, thread, block_id, block) -> bool:
    stage = engine.project.stage
    if not stage.costumes:
        return False
    engine.switch_backdrop((stage.current_costume + 1) % len(stage.costumes) + 1)
    return False


def switchbackdroptoandwait(engine, thread, block_id, block) -> bool:
    if thread.waiter == block_id:
        thread.waiter = None
        return False
    started = engine.switch_backdrop(_value(engine, thread, block, "BACKDROP", 0))
    if not started:
        return False
    thread.waiter = block_id
    thread.waiting_on = started
    thread.rewind(block_id)
    return True


# --- events ------------------------------------------------------------------


def broadcast(engine, thread, block_id, block) -> bool:
    name = values.to_string(_value(engine, thread, block, "BROADCAST_INPUT", ""))
    engine.start_broadcast(name)
    return False


def broadcastandwait(engine, thread, block_id, block) -> bool:
    if thread.waiter == block_id:
        thread.waiter = None
        return False
    name = values.to_string(_value(engine, thread, block, "BROADCAST_INPUT", ""))
    started = engine.start_broadcast(name)
    if not started:
        return False
    thread.waiter = block_id
    thread.waiting_on = started
    thread.rewind(block_id)
    return True


# --- control -----------------------------------------------------------------


def forever(engine, thread, block_id, block) -> bool:
    thread.push_loop(block_id, substack(block), None)
    return False


def repeat(engine, thread, block_id, block) -> bool:
    times = _number(engine, thread, block, "TIMES")
    if times < 1:
        return False
    thread.push_loop(block_id, substack(block), times)
    return False


def wait(engine, thread, block_id, block) -> bool:
    seconds = _number(engine, thread, block, "DURATION")
    if seconds > 0:
        thread.sleep_until = engine.time + seconds
    return True


def wait_until(engine, thread, block_id, block) -> bool:
    if values.to_boolean(_value(engine, thread, block, "CONDITION", False)):
        return False
    thread.rewind(block_id)
    return True


def repeat_until(engine, thread, block_id, block) -> bool:
    """Run the body, then re-enter this block; the condition decides when to stop."""
    if values.to_boolean(_value(engine, thread, block, "CONDITION", False)):
        return False
    body = substack(block)
    thread.rewind(block_id)
    if body:
        thread.frames.append(thread.frame(body))
    return True


def while_(engine, thread, block_id, block) -> bool:
    """Scratch 2's `while`: the body repeats while the condition stays true."""
    if not values.to_boolean(_value(engine, thread, block, "CONDITION", False)):
        return False
    body = substack(block)
    thread.rewind(block_id)
    if body:
        thread.frames.append(thread.frame(body))
    return True


def all_at_once(engine, thread, block_id, block) -> bool:
    """Run the body without yielding to the frame loop.

    A `wait` inside still gives up the tick — it sets `sleep_until`, and the
    budget below is what stops a runaway loop from freezing the engine.
    """
    body = substack(block)
    if not body:
        return False
    depth = len(thread.frames)
    thread.frames.append(thread.frame(body))
    for _ in range(ALL_AT_ONCE_BUDGET):
        if len(thread.frames) <= depth or thread.done:
            break
        thread.step()
        if engine.stopped or thread.sound_wait is not None or thread.sleep_until > engine.time:
            break
    return True


def for_each(engine, thread, block_id, block) -> bool:
    """Scratch 2's `for each`: the variable counts 1..VALUE, body runs each tick."""
    limit = _number(engine, thread, block, "VALUE")
    index = thread.counters.get(block_id, 0) + 1
    if index > limit:
        thread.counters.pop(block_id, None)
        return False
    thread.counters[block_id] = index
    variable = find_variable(engine, thread.target, block)
    if variable is not None:
        variable[1] = index
    body = substack(block)
    thread.rewind(block_id)
    if body:
        thread.frames.append(thread.frame(body))
    return True


def stop(engine, thread, block_id, block) -> bool:
    option = _choice(engine, thread, block, "STOP_OPTION", "all")
    if option == "all":
        engine.stop()
        return True
    if option == "this script":
        thread.frames.clear()
        thread.done = True
        return True
    for other in engine.threads:
        if other is not thread and other.target is thread.target:
            other.done = True
    return False


def create_clone_of(engine, thread, block_id, block) -> bool:
    wanted = _choice(engine, thread, block, "CLONE_OPTION", "_myself_")
    source = thread.target
    if wanted not in ("_myself_", "myself"):
        source = next(
            (
                target
                for target in engine.project.sprites
                if target.name.lower() == wanted and not target.is_clone
            ),
            None,
        )
    if source is None or source.is_stage:
        return False
    clone = engine.project.spawn_clone(source)
    if clone is not None:
        engine.start_clone_hats(clone)
    return False


def delete_this_clone(engine, thread, block_id, block) -> bool:
    target = thread.target
    if target.is_clone:
        engine.delete_clone(target)
        thread.frames.clear()
        thread.done = True
        return True
    return False


def clear_counter(engine, thread, block_id, block) -> bool:
    engine.counter = 0
    return False


def incr_counter(engine, thread, block_id, block) -> bool:
    engine.counter += 1
    return False


def _run_substack(engine, thread, block, name: str = "SUBSTACK") -> bool:
    head = substack(block, name)
    if head:
        thread.frames.append(thread.frame(head))
    return False


def if_(engine, thread, block_id, block) -> bool:
    if values.to_boolean(_value(engine, thread, block, "CONDITION", False)):
        return _run_substack(engine, thread, block)
    return False


def if_else(engine, thread, block_id, block) -> bool:
    name = "SUBSTACK" if values.to_boolean(_value(engine, thread, block, "CONDITION", False)) else "SUBSTACK2"
    return _run_substack(engine, thread, block, name)


# --- sensing -----------------------------------------------------------------


def sensing_keypressed(engine, target, block) -> bool:
    key = engine.input_value(target, block, "KEY_OPTION", "")
    return key_pressed(engine.inputs.buttons, values.to_string(key))


def touching(engine, target, block) -> bool:
    wanted = values.to_string(engine.input_value(target, block, "TOUCHINGOBJECTMENU", "")).strip()
    if wanted == "_edge_":
        return engine.renderer.touching_edge(target)
    if wanted.lower() in ("_mouse_", "mouse-pointer"):
        # A dart impact is the panel's pointer: it lands, and stays there.
        pointer = engine.inputs.pointer
        return pointer is not None and point_in_sprite(target, *pointer)
    bounds = sprite_bounds(target)
    if bounds is None or not target.visible:
        return False
    for other in engine.project.sprites:
        if other is target or (wanted and other.name != wanted):
            continue
        other_bounds = sprite_bounds(other)
        if other_bounds is None or not other.visible:
            continue
        if (
            other_bounds[0] < bounds[2]
            and bounds[0] < other_bounds[2]
            and other_bounds[1] < bounds[3]
            and bounds[1] < other_bounds[3]
            and engine.renderer.masks_overlap(target, other)
        ):
            return True
    return False


# --- data --------------------------------------------------------------------


def find_variable(engine, target, block) -> list | None:
    field = block.get("fields", {}).get("VARIABLE")
    if not field:
        return None
    name = str(field[0])
    variable_id = str(field[1]) if len(field) > 1 and field[1] else name
    for holder in (target, engine.project.stage):
        if variable_id in holder.variables:
            return holder.variables[variable_id]
        for entry in holder.variables.values():
            if entry[0] == name:
                return entry
    target.variables[variable_id] = [name, 0]
    return target.variables[variable_id]


def setvariableto(engine, thread, block_id, block) -> bool:
    entry = find_variable(engine, thread.target, block)
    if entry is not None:
        entry[1] = _value(engine, thread, block, "VALUE", 0)
    return False


def changevariableby(engine, thread, block_id, block) -> bool:
    entry = find_variable(engine, thread.target, block)
    if entry is not None:
        entry[1] = values.add(entry[1], _value(engine, thread, block, "VALUE", 0))
    return False


def showvariable(engine, thread, block_id, block) -> bool:
    return False  # variable monitors are not drawn


def hidevariable(engine, thread, block_id, block) -> bool:
    return False  # variable monitors are not drawn


def find_list(engine, target, block) -> list | None:
    field = block.get("fields", {}).get("LIST")
    if not field:
        return None
    name = str(field[0])
    list_id = str(field[1]) if len(field) > 1 and field[1] else name
    for holder in (target, engine.project.stage):
        if list_id in holder.lists:
            return holder.lists[list_id]
        for entry in holder.lists.values():
            if entry[0] == name:
                return entry
    target.lists[list_id] = [name, []]
    return target.lists[list_id]


def _list_position(raw: object, length: int, allow_end: bool = False) -> int:
    """Scratch's 1-based index, with the words its menus accept, as 0-based."""
    text = values.to_string(raw).strip().lower()
    if text == "last":
        return max(length - 1, 0)
    if text == "random" or text == "any":
        if length == 0:
            return 0
        return values.random_int(1, length) - 1
    index = values.to_number(raw)
    if not math.isfinite(index):
        return 0
    highest = length + 1 if allow_end else length
    return min(max(round(index) - 1, 0), max(highest - 1, 0))


def addtolist(engine, thread, block_id, block) -> bool:
    entry = find_list(engine, thread.target, block)
    if entry is not None:
        entry[1].append(_value(engine, thread, block, "ITEM", ""))
    return False


def deletealloflist(engine, thread, block_id, block) -> bool:
    entry = find_list(engine, thread.target, block)
    if entry is not None:
        entry[1].clear()
    return False


def deleteoflist(engine, thread, block_id, block) -> bool:
    entry = find_list(engine, thread.target, block)
    if entry is not None and entry[1]:
        items = entry[1]
        raw = _value(engine, thread, block, "INDEX", 1)
        if values.to_string(raw).strip().lower() == "all":
            items.clear()
        else:
            position = _list_position(raw, len(items))
            if 0 <= position < len(items):
                del items[position]
    return False


def insertatlist(engine, thread, block_id, block) -> bool:
    entry = find_list(engine, thread.target, block)
    if entry is not None:
        position = _list_position(_value(engine, thread, block, "INDEX", 1), len(entry[1]), True)
        entry[1].insert(position, _value(engine, thread, block, "ITEM", ""))
    return False


def replaceitemoflist(engine, thread, block_id, block) -> bool:
    entry = find_list(engine, thread.target, block)
    if entry is not None and entry[1]:
        position = _list_position(_value(engine, thread, block, "INDEX", 1), len(entry[1]))
        entry[1][position] = _value(engine, thread, block, "ITEM", "")
    return False


def showlist(engine, thread, block_id, block) -> bool:
    return False  # list monitors are not drawn


def hidelist(engine, thread, block_id, block) -> bool:
    return False


def itemoflist(engine, target, block) -> object:
    entry = find_list(engine, target, block)
    if entry is None or not entry[1]:
        return ""
    position = _list_position(engine.input_value(target, block, "INDEX", 1), len(entry[1]))
    return entry[1][position]


def itemnumoflist(engine, target, block) -> object:
    entry = find_list(engine, target, block)
    if entry is None:
        return 0
    wanted = engine.input_value(target, block, "ITEM", "")
    for index, item in enumerate(entry[1]):
        if values.compare(item, wanted) == 0:
            return index + 1
    return 0


def lengthoflist(engine, target, block) -> object:
    entry = find_list(engine, target, block)
    return len(entry[1]) if entry is not None else 0


def listcontainsitem(engine, target, block) -> bool:
    entry = find_list(engine, target, block)
    if entry is None:
        return False
    wanted = engine.input_value(target, block, "ITEM", "")
    return any(values.compare(item, wanted) == 0 for item in entry[1])


def listcontents(engine, target, block) -> object:
    entry = find_list(engine, target, block)
    if entry is None:
        return ""
    # Scratch joins the items when the list is dropped into a slot; the spaces
    # and empty entries are the reason this is not just `" ".join`.
    return " ".join(
        value for value in (values.to_string(item) for item in entry[1]) if value != ""
    )


_MATH_OPERATIONS = {
    "abs": abs,
    "floor": math.floor,
    "ceiling": math.ceil,
    "sqrt": lambda x: math.sqrt(x) if x >= 0 else float("nan"),
    "sin": lambda x: round(math.sin(math.radians(x)), 10),
    "cos": lambda x: round(math.cos(math.radians(x)), 10),
    "tan": lambda x: round(math.tan(math.radians(x)), 10)
    if math.cos(math.radians(x)) != 0
    else float("inf"),
    "asin": lambda x: math.degrees(math.asin(x)) if -1 <= x <= 1 else float("nan"),
    "acos": lambda x: math.degrees(math.acos(x)) if -1 <= x <= 1 else float("nan"),
    "atan": lambda x: math.degrees(math.atan(x)),
    "ln": lambda x: math.log(x) if x > 0 else float("-inf"),
    "log": lambda x: math.log10(x) if x > 0 else float("-inf"),
    "e ^": lambda x: math.exp(x),
    "10 ^": lambda x: 10**x,
}


def mathop(engine, target, block) -> object:
    operation = _choice(engine, target, block, "OPERATOR", "abs")
    function = _MATH_OPERATIONS.get(operation)
    if function is None:
        return 0
    try:
        return function(values.to_number(engine.input_value(target, block, "NUM", 0)))
    except (OverflowError, ValueError):
        return float("nan")


def letter_of(engine, target, block) -> str:
    text = values.to_string(engine.input_value(target, block, "STRING", ""))
    index = values.to_number(engine.input_value(target, block, "LETTER", 1))
    if not text or not math.isfinite(index):
        return ""
    index = round(index)
    return text[index - 1] if 1 <= index <= len(text) else ""


def _current(menu: str) -> object:
    import datetime

    now = datetime.datetime.now()
    return {
        "year": now.year,
        "month": now.month,
        "date": now.day,
        "dayofweek": (now.weekday() + 1) % 7 + 1,
        "hour": now.hour,
        "minute": now.minute,
        "second": now.second,
    }.get(menu, 0)


def _sensing_target(engine, wanted):
    if wanted in ("_stage_", "stage"):
        return engine.project.stage
    return next(
        (sprite for sprite in engine.project.sprites if sprite.name.lower() == wanted), None
    )


def distance_to(engine, target, block) -> float:
    wanted = _choice(engine, target, block, "DISTANCETOMENU", "_mouse_")
    if wanted in ("_mouse_", "mouse-pointer"):
        x, y = engine.inputs.pointer or (0.0, 0.0)
        return math.hypot(x - target.x, y - target.y)
    other = _sensing_target(engine, wanted)
    if other is None:
        return 10000.0
    return math.hypot(other.x - target.x, other.y - target.y)


def sensing_of(engine, target, block) -> object:
    asked = _choice(engine, target, block, "PROPERTY", "x position")
    target = _sensing_target(engine, _choice(engine, target, block, "OBJECT", "_stage_"))
    if target is None:
        return 0
    prop = asked
    if target.is_stage:
        return {
            "background #": target.current_costume + 1,
            "backdrop #": target.current_costume + 1,
            "backdrop name": target.costume.name if target.costume else "",
            "volume": 100,
        }.get(prop, 0)
    return {
        "x position": target.x,
        "y position": target.y,
        "direction": target.direction,
        "costume #": target.current_costume + 1,
        "costume name": target.costume.name if target.costume else "",
        "size": target.size,
        "volume": 100,
    }.get(prop, 0)


def _parse_colour(text: str) -> tuple[int, int, int] | None:
    digits = text.strip().lstrip("#")
    if len(digits) != 6:
        return None
    try:
        return int(digits[0:2], 16), int(digits[2:4], 16), int(digits[4:6], 16)
    except ValueError:
        return None


def _near(pixel, colour, tolerance: int = 8) -> bool:
    return all(abs(int(a) - b) <= tolerance for a, b in zip(pixel, colour))


def _sprite_pixel_box(engine, sprite) -> tuple[int, int, int, int] | None:
    """The sprite's bounds as a half-open pixel box on the rendered panel."""
    bounds = sprite_bounds(sprite)
    if bounds is None or not sprite.visible:
        return None
    renderer = engine.renderer
    left, bottom, right, top = bounds
    x0, y0 = renderer.stage_to_px(left, top)
    x1, y1 = renderer.stage_to_px(right, bottom)
    return (
        max(int(x0), 0), max(int(y0), 0),
        min(int(x1) + 1, renderer.width), min(int(y1) + 1, renderer.height),
    )


def touching_colour(engine, target, block) -> bool:
    colour = _parse_colour(values.to_string(_value(engine, target, block, "COLOR", "")))
    frame = engine.last_frame()
    box = _sprite_pixel_box(engine, target)
    mask = engine.renderer.ink_mask(target)
    if colour is None or frame is None or box is None or mask is None:
        return False
    width = engine.renderer.width
    x0, y0, x1, y1 = box
    for y in range(y0, y1):
        for x in range(x0, x1):
            if not mask[y, x]:
                continue
            offset = (y * width + x) * 3
            if _near(frame[offset : offset + 3], colour):
                return True
    return False


def colour_touching_colour(engine, target, block) -> bool:
    want = _parse_colour(values.to_string(_value(engine, target, block, "COLOR", "")))
    want2 = _parse_colour(values.to_string(_value(engine, target, block, "COLOR2", "")))
    frame = engine.last_frame()
    box = _sprite_pixel_box(engine, target)
    if want is None or want2 is None or frame is None or box is None:
        return False
    width, height = engine.renderer.width, engine.renderer.height
    x0, y0, x1, y1 = box
    for y in range(y0, y1):
        for x in range(x0, x1):
            offset = (y * width + x) * 3
            if not _near(frame[offset : offset + 3], want):
                continue
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    nx, ny = x + dx, y + dy
                    if not (0 <= nx < width and 0 <= ny < height):
                        continue
                    other = (ny * width + nx) * 3
                    if _near(frame[other : other + 3], want2):
                        return True
    return False


def askandwait(engine, thread, block_id, block) -> bool:
    """There is no keyboard on the panel, so the question is shown and the
    script runs on with an empty answer rather than hanging forever."""
    question = values.to_string(_value(engine, thread, block, "QUESTION", ""))
    engine.question = question
    thread.target.bubble = question
    engine.warn("ask and wait: the panel has no keyboard, so the answer stays empty")
    return False


# --- sound -------------------------------------------------------------------


def _sound(engine, thread, block):
    menu = _menu_field(block, "SOUND_MENU")
    wanted = menu or values.to_string(_value(engine, thread, block, "SOUND_MENU", ""))
    sounds = thread.target.sounds
    for sound in sounds:
        if sound.name == wanted:
            return sound
    index = re.match(r"\s*([+-]?[0-9]+)", wanted)
    return sounds[(int(index[1]) - 1) % len(sounds)] if sounds and index else None


def play(engine, thread, block_id, block) -> bool:
    return engine.play_sound(thread, _sound(engine, thread, block))


def playuntildone(engine, thread, block_id, block) -> bool:
    return engine.play_sound(thread, _sound(engine, thread, block), wait=True)


def stopallsounds(engine, thread, block_id, block) -> bool:
    engine.stop_sounds()
    return False


def _sound_number(engine, thread, block, name):
    value = _number(engine, thread, block, name)
    return 0.0 if math.isnan(value) else value


def _set_volume(engine, target, volume) -> bool:
    target.sound_volume = min(max(volume, 0.0), 100.0)
    engine.sync_sound_effects(target)
    # Scratch applies the volume immediately and resumes the script next tick.
    return True


def setvolumeto(engine, thread, block_id, block) -> bool:
    return _set_volume(engine, thread.target, _sound_number(engine, thread, block, "VOLUME"))


def changevolumeby(engine, thread, block_id, block) -> bool:
    change = _sound_number(engine, thread, block, "VOLUME")
    return _set_volume(engine, thread.target, thread.target.sound_volume + change)


_SOUND_EFFECT_LIMITS = {"pitch": 360.0, "pan": 100.0}


def _set_sound_effect(engine, thread, block, *, change=False) -> bool:
    name = _choice(engine, thread, block, "EFFECT", "pitch")
    limit = _SOUND_EFFECT_LIMITS.get(name)
    if limit is not None:
        effects = thread.target.sound_effects
        value = _sound_number(engine, thread, block, "VALUE")
        if change:
            value += effects.get(name, 0.0)
        effects[name] = min(max(value, -limit), limit)
        engine.sync_sound_effects(thread.target)
    return False


def seteffectto_sound(engine, thread, block_id, block) -> bool:
    return _set_sound_effect(engine, thread, block)


def changeeffectby_sound(engine, thread, block_id, block) -> bool:
    return _set_sound_effect(engine, thread, block, change=True)


def cleareffects_sound(engine, thread, block_id, block) -> bool:
    thread.target.sound_effects.clear()
    engine.sync_sound_effects(thread.target)
    return False


def _menu_field(block: dict, name: str) -> str:
    """A menu block carries its value in a field, not an input."""
    field = block.get("fields", {}).get(name)
    return values.to_string(field[0]) if field else ""


def menu(value_name: str):
    """One picker block: the field it carries is the value a slot reads."""

    def read(engine, target, block):
        return _menu_field(block, value_name)

    return read


# --- pen ---------------------------------------------------------------------


def pendown(engine, thread, block_id, block) -> bool:
    thread.target.pen_down = True
    return False


def penup(engine, thread, block_id, block) -> bool:
    thread.target.pen_down = False
    thread.target.pen_last = None
    return False


def pen_clear(engine, thread, block_id, block) -> bool:
    engine.renderer.clear_pen()
    return False


def stamp(engine, thread, block_id, block) -> bool:
    engine.renderer.stamp(thread.target)
    return False


def setsize_pen(engine, thread, block_id, block) -> bool:
    engine.pen_size = max(_number(engine, thread, block, "SIZE"), 1.0)
    return False


def changesize_pen(engine, thread, block_id, block) -> bool:
    engine.pen_size = max(engine.pen_size + _number(engine, thread, block, "CHANGE"), 1.0)
    return False


def setpencolortocolor(engine, thread, block_id, block) -> bool:
    colour = _parse_colour(values.to_string(_value(engine, thread, block, "COLOR", "")))
    if colour is not None:
        hue, saturation, brightness = colorsys.rgb_to_hsv(*(channel / 255 for channel in colour))
        engine.pen_hue = hue * 100.0
        engine.pen_saturation = saturation * 100.0
        engine.pen_brightness = brightness * 100.0
    return False


_PEN_PARAMETERS = ("color", "saturation", "brightness", "transparency")


def _pen_parameter(engine, thread, block) -> str:
    return _choice(engine, thread, block, "COLOR_PARAM", "color")


def setpenparamto(engine, thread, block_id, block) -> bool:
    name = _pen_parameter(engine, thread, block)
    value = _number(engine, thread, block, "VALUE")
    if name == "color":
        engine.pen_hue = value % 100.0
    elif name == "saturation":
        engine.pen_saturation = min(max(value, 0.0), 100.0)
    elif name == "brightness":
        engine.pen_brightness = min(max(value, 0.0), 100.0)
    elif name == "transparency":
        engine.pen_transparency = min(max(value, 0.0), 100.0)
    return False


def changepenparamby(engine, thread, block_id, block) -> bool:
    name = _pen_parameter(engine, thread, block)
    value = _number(engine, thread, block, "VALUE")
    if name == "color":
        engine.pen_hue = (engine.pen_hue + value) % 100.0
    elif name == "saturation":
        engine.pen_saturation = min(max(engine.pen_saturation + value, 0.0), 100.0)
    elif name == "brightness":
        engine.pen_brightness = min(max(engine.pen_brightness + value, 0.0), 100.0)
    elif name == "transparency":
        engine.pen_transparency = min(max(engine.pen_transparency + value, 0.0), 100.0)
    return False


def setpenhueto(engine, thread, block_id, block) -> bool:
    engine.pen_hue = _number(engine, thread, block, "HUE") % 100.0
    return False


def changepenpenhueby(engine, thread, block_id, block) -> bool:
    engine.pen_hue = (engine.pen_hue + _number(engine, thread, block, "HUE")) % 100.0
    return False


def setpenshadeto(engine, thread, block_id, block) -> bool:
    engine.pen_shade = min(max(_number(engine, thread, block, "SHADE"), 0.0), 100.0)
    return False


def changepenshadeby(engine, thread, block_id, block) -> bool:
    engine.pen_shade = min(
        max(engine.pen_shade + _number(engine, thread, block, "SHADE"), 0.0), 100.0
    )
    return False


# --- custom blocks -----------------------------------------------------------


def _mutation(target, block: dict) -> dict:
    """A block's mutation: its own for a call, its prototype's for a definition.

    Scratch writes the mutation onto the `procedures_call` block itself; only a
    `procedures_definition` reaches its mutation through the prototype it holds.
    """
    if block.get("mutation"):
        return block["mutation"]
    entry = block.get("inputs", {}).get("custom_block")
    if not entry or len(entry) < 2 or not isinstance(entry[1], str):
        return {}
    prototype = target.blocks.get(entry[1]) or {}
    return prototype.get("mutation") or {}


def _argument_labels(mutation: dict, field: str) -> list[str]:
    import json

    raw = mutation.get(field) or []
    try:
        entries = json.loads(raw) if isinstance(raw, str) else raw
    except ValueError:
        return []
    return [str(value) for value in entries] if isinstance(entries, list) else []


def _definition_for(target, proccode: str) -> dict | None:
    for block in target.blocks.values():
        if block.get("opcode") != "procedures_definition":
            continue
        if _mutation(target, block).get("proccode") == proccode:
            return block
    return None


def procedures_definition(engine, thread, block_id, block) -> bool:
    return False  # a definition only runs when a call runs it


def procedures_call(engine, thread, block_id, block) -> bool:
    target = thread.target
    mutation = _mutation(target, block)
    proccode = values.to_string(mutation.get("proccode"))
    definition = _definition_for(target, proccode)
    if definition is None:
        engine.warn(f"custom block has no definition: {proccode}")
        return False
    frame = thread.frame(definition.get("next"))
    prototype = _mutation(target, definition)
    ids = _argument_labels(prototype, "argumentids") or _argument_labels(mutation, "argumentids")
    names = _argument_labels(prototype, "argumentnames")
    frame.env = {
        (names[index] if index < len(names) else argument_id): _value(engine, thread, block, argument_id, "")
        for index, argument_id in enumerate(ids)
    }
    thread.frames.append(frame)
    return False


def argument(engine, target, block) -> object:
    thread = engine.active_thread
    if thread is None:
        return ""
    field = block.get("fields", {}).get("VALUE")
    name = values.to_string(field[0]) if field else ""
    for frame in reversed(thread.frames):
        if not frame.env:
            continue
        if name in frame.env:
            return frame.env[name]
        for key, value in frame.env.items():
            if key.lower() == name.lower():
                return value
    return ""


def variable(engine, target, block) -> object:
    entry = find_variable(engine, target, block)
    return entry[1] if entry is not None else 0


# --- operators ---------------------------------------------------------------


def _binary(operation):
    def handler(engine, target, block):
        return operation(
            engine.input_value(target, block, "NUM1", 0),
            engine.input_value(target, block, "NUM2", 0),
        )

    return handler


def _comparison(test):
    def handler(engine, target, block):
        return test(
            engine.input_value(target, block, "OPERAND1", ""),
            engine.input_value(target, block, "OPERAND2", ""),
        )

    return handler


def operator_and(engine, target, block) -> bool:
    return values.to_boolean(engine.input_value(target, block, "OPERAND1", False)) and values.to_boolean(
        engine.input_value(target, block, "OPERAND2", False)
    )


def operator_or(engine, target, block) -> bool:
    return values.to_boolean(engine.input_value(target, block, "OPERAND1", False)) or values.to_boolean(
        engine.input_value(target, block, "OPERAND2", False)
    )


def operator_not(engine, target, block) -> bool:
    return not values.to_boolean(engine.input_value(target, block, "OPERAND", False))


BLOCKS = {
    "motion_movesteps": movesteps,
    "motion_changexby": changexby,
    "motion_changeyby": changeyby,
    "motion_setx": setx,
    "motion_sety": sety,
    "motion_goto": goto,
    "motion_glidesecstoxy": glidesecstoxy,
    "motion_glideto": glideto,
    "motion_pointtowards": pointtowards,
    "motion_setrotationstyle": setrotationstyle,
    "motion_gotoxy": gotoxy,
    "motion_turnright": turnright,
    "motion_turnleft": turnleft,
    "motion_pointindirection": pointindirection,
    "motion_ifonedgebounce": ifonedgebounce,
    "looks_switchcostumeto": switchcostume,
    "looks_nextcostume": nextcostume,
    "looks_say": say,
    "looks_sayforsecs": sayforsecs,
    "looks_think": say,  # same balloon; the tracer does not distinguish think
    "looks_seteffectto": seteffect,
    "looks_changeeffectby": changeeffectby,
    "looks_cleargraphiceffects": cleargraphiceffects,
    "looks_setsizeto": setsizeto,
    "looks_changesizeby": changesizeby,
    "looks_show": show,
    "looks_hide": hide,
    "looks_gotofrontback": gotofrontback,
    "looks_goforwardbackwardlayers": goforwardbackwardlayers,
    "looks_switchbackdropto": switchbackdropto,
    "looks_nextbackdrop": nextbackdrop,
    "looks_switchbackdroptoandwait": switchbackdroptoandwait,
    "looks_thinkforsecs": sayforsecs,
    "event_broadcast": broadcast,
    "control_forever": forever,
    "control_repeat": repeat,
    "control_wait": wait,
    "control_wait_until": wait_until,
    "control_if": if_,
    "control_if_else": if_else,
    "control_repeat_until": repeat_until,
    "control_while": while_,
    "control_all_at_once": all_at_once,
    "control_for_each": for_each,
    "control_stop": stop,
    "control_create_clone_of": create_clone_of,
    "control_delete_this_clone": delete_this_clone,
    "control_clear_counter": clear_counter,
    "control_incr_counter": incr_counter,
    "event_broadcastandwait": broadcastandwait,
    "sensing_resettimer": lambda engine, thread, block_id, block: (
        setattr(engine, "timer_origin", engine.time) or False
    ),
    "sensing_askandwait": askandwait,
    "sound_play": play,
    "sound_playuntildone": playuntildone,
    "sound_stopallsounds": stopallsounds,
    "sound_setvolumeto": setvolumeto,
    "sound_changevolumeby": changevolumeby,
    "sound_seteffectto": seteffectto_sound,
    "sound_changeeffectby": changeeffectby_sound,
    "sound_cleareffects": cleareffects_sound,
    "pen_penDown": pendown,
    "pen_penUp": penup,
    "pen_clear": pen_clear,
    "pen_stamp": stamp,
    "pen_setPenSizeTo": setsize_pen,
    "pen_changePenSizeBy": changesize_pen,
    "pen_setPenColorToColor": setpencolortocolor,
    "pen_setPenColorParamTo": setpenparamto,
    "pen_changePenColorParamBy": changepenparamby,
    "pen_setPenHueToNumber": setpenhueto,
    "pen_changePenHueBy": changepenpenhueby,
    "pen_setPenShadeToNumber": setpenshadeto,
    "pen_changePenShadeBy": changepenshadeby,
    "procedures_definition": procedures_definition,
    "procedures_call": procedures_call,
    "data_setvariableto": setvariableto,
    "data_changevariableby": changevariableby,
    "data_showvariable": showvariable,
    "data_hidevariable": hidevariable,
    "data_addtolist": addtolist,
    "data_deletealloflist": deletealloflist,
    "data_deleteoflist": deleteoflist,
    "data_insertatlist": insertatlist,
    "data_replaceitemoflist": replaceitemoflist,
    "data_showlist": showlist,
    "data_hidelist": hidelist,
}

REPORTERS = {
    "motion_xposition": lambda engine, target, block: target.x,
    "motion_yposition": lambda engine, target, block: target.y,
    "motion_direction": lambda engine, target, block: target.direction,
    "argument_reporter_string_number": argument,
    "argument_reporter_boolean": argument,
    "control_get_counter": lambda engine, target, block: engine.counter,
    "sound_volume": lambda engine, target, block: target.sound_volume,
    "sound_sounds_menu": menu("SOUND_MENU"),
    "sound_beats_menu": menu("BEATS"),
    "sound_effects_menu": menu("EFFECT"),
    "motion_goto_menu": menu("TO"),
    "motion_glideto_menu": menu("TO"),
    "motion_pointtowards_menu": menu("TOWARDS"),
    "looks_costume": menu("COSTUME"),
    "looks_backdrops": menu("BACKDROP"),
    "event_broadcast_menu": menu("BROADCAST_OPTION"),
    "control_create_clone_of_menu": menu("CLONE_OPTION"),
    "sensing_touchingobjectmenu": menu("TOUCHINGOBJECTMENU"),
    "sensing_distancetomenu": menu("DISTANCETOMENU"),
    "sensing_keyoptions": menu("KEY_OPTION"),
    "sensing_of_object_menu": menu("OBJECT"),
    "pen_menu_colorParam": menu("COLOR_PARAM"),
    "sensing_mousex": lambda engine, target, block: (
        engine.inputs.pointer[0] if engine.inputs.pointer else 0
    ),
    "looks_size": lambda engine, target, block: target.size,
    "looks_backdropnumbername": lambda engine, target, block: (
        engine.project.stage.current_costume + 1
        if values.to_string(engine.input_value(target, block, "NUMBER_NAME", "number")).lower()
        == "number"
        else (engine.project.stage.costume.name if engine.project.stage.costume else "")
    ),
    "looks_costumenumbername": lambda engine, target, block: (
        target.current_costume + 1
        if values.to_string(engine.input_value(target, block, "NUMBER_NAME", "number")).lower()
        == "number"
        else (target.costume.name if target.costume else "")
    ),
    "sensing_keypressed": sensing_keypressed,
    "sensing_touchingobject": touching,
    "sensing_mousedown": lambda engine, target, block: engine.inputs.mouse_down,
    "sensing_mousex": lambda engine, target, block: (
        engine.inputs.pointer[0] if engine.inputs.pointer else 0
    ),
    "sensing_mousey": lambda engine, target, block: (
        engine.inputs.pointer[1] if engine.inputs.pointer else 0
    ),
    "data_variable": variable,
    "data_itemoflist": itemoflist,
    "data_itemnumoflist": itemnumoflist,
    "data_lengthoflist": lengthoflist,
    "data_listcontainsitem": listcontainsitem,
    "data_listcontents": listcontents,
    "operator_add": _binary(values.add),
    "operator_subtract": _binary(values.subtract),
    "operator_multiply": _binary(values.multiply),
    "operator_divide": _binary(values.divide),
    "operator_mod": _binary(values.modulo),
    "operator_round": lambda engine, target, block: values.round_half_up(
        engine.input_value(target, block, "NUM", 0)
    ),
    "operator_random": lambda engine, target, block: values.random_int(
        engine.input_value(target, block, "FROM", 1), engine.input_value(target, block, "TO", 10)
    ),
    "operator_lt": _comparison(lambda a, b: values.compare(a, b) < 0),
    "operator_gt": _comparison(lambda a, b: values.compare(a, b) > 0),
    "operator_equals": _comparison(lambda a, b: values.compare(a, b) == 0),
    "operator_and": operator_and,
    "operator_or": operator_or,
    "operator_not": operator_not,
    "operator_join": lambda engine, target, block: (
        values.to_string(engine.input_value(target, block, "STRING1", ""))
        + values.to_string(engine.input_value(target, block, "STRING2", ""))
    ),
    "operator_length": lambda engine, target, block: len(
        values.to_string(engine.input_value(target, block, "STRING", ""))
    ),
    "operator_letter_of": letter_of,
    "operator_contains": lambda engine, target, block: (
        values.to_string(engine.input_value(target, block, "STRING2", "")).lower()
        in values.to_string(engine.input_value(target, block, "STRING1", "")).lower()
    ),
    "operator_mathop": mathop,
    "sensing_timer": lambda engine, target, block: engine.timer(),
    "sensing_answer": lambda engine, target, block: engine.answer,
    "sensing_username": lambda engine, target, block: "",
    "sensing_loudness": lambda engine, target, block: 0,
    "sensing_loud": lambda engine, target, block: False,
    "sensing_current": lambda engine, target, block: _current(
        values.to_string(engine.input_value(target, block, "CURRENTMENU", "year")).lower()
    ),
    "sensing_distanceto": distance_to,
    "sensing_of": sensing_of,
    "sensing_touchingcolor": touching_colour,
    "sensing_coloristouchingcolor": colour_touching_colour,
}
