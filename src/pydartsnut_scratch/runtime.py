"""Threads, hats and the tick scheduler."""

from __future__ import annotations

import colorsys
import logging
import math
from collections.abc import Callable
from dataclasses import dataclass
from itertools import islice

from . import blocks as impl
from .audio import AudioSink
from .inputs import BUTTON_KEYS, InputState, resolve_key
from .project import Project, Sound, Target
from .renderer import STAGE_HEIGHT, STAGE_WIDTH, Renderer, point_in_sprite
from .values import to_string

# Hats are dispatched by name in this module rather than by a table of handlers,
# so the vocabulary reads them from here (see `opcodes.implemented`).
HATS = frozenset(
    {
        "event_whenflagclicked",
        "event_whenkeypressed",
        "event_whenbroadcastreceived",
        "event_whenthisspriteclicked",
        "control_start_as_clone",
        "event_whenbackdropswitchesto",
        "event_whengreaterthan",
        "event_whenstageclicked",
        "event_whentouchingobject",
    }
)

TICK = 1 / 30
NEW_THREADS_PER_TICK = 1024
log = logging.getLogger(__name__)


class Frame:
    """One cursor into a block sequence; a loop frame re-enters its body."""

    __slots__ = ("block_id", "body", "count", "env", "loop_block")

    def __init__(
        self,
        block_id: str | None,
        loop_block: str | None = None,
        body: str | None = None,
        count: float = 0.0,
    ) -> None:
        self.block_id = block_id
        self.loop_block = loop_block
        # A custom block's frame carries its argument values; argument
        # reporters read the innermost frame that has them.
        self.env: dict[str, object] | None = None
        self.body = body
        self.count = count


class Glide:
    """A glide in progress: from where, to where, and over how long."""

    __slots__ = ("start_x", "start_y", "end_x", "end_y", "started", "ends", "done")

    def __init__(self, start, end, started, ends) -> None:
        self.start_x, self.start_y = start
        self.end_x, self.end_y = end
        self.started = started
        self.ends = ends
        self.done = False


@dataclass(slots=True)
class Playback:
    target: Target
    handle: object | None
    ends: float = 0.0
    playing: bool = True


class Thread:
    __slots__ = (
        "done",
        "engine",
        "frames",
        "glide",
        "on_resume",
        "sleep_until",
        "sound_wait",
        "counters",
        "target",
        "top",
        "waiter",
        "waiting_on",
    )

    def __init__(
        self, engine: Engine, target: Target, block_id: str | None, top: str | None = None
    ) -> None:
        self.engine = engine
        self.target = target
        # The hat block this thread belongs to; a re-fire restarts it rather
        # than running two copies of the same script.
        self.top = top
        self.frames = [Frame(block_id)]
        self.sleep_until = 0.0
        self.sound_wait: Playback | None = None
        # Work a block must do when its sleep ends, before the next block runs:
        # `say for secs` clears its balloon this way.
        self.on_resume: list = []
        # Set by a glide block: the interpolation belongs to the tick loop, not
        # to the block, so a sleeping thread still moves.
        self.glide: Glide | None = None
        # Threads a `and wait` block is waiting for; the block re-enters each
        # tick and lets go once all of them are done.
        self.waiting_on: list = []
        # The `and wait` block that is holding this thread, so its second entry
        # knows the wait is over instead of starting the broadcast again.
        self.waiter: str | None = None
        # `for each` keeps its iteration count here, keyed by its block id.
        self.counters: dict[str, int] = {}
        self.done = block_id is None

    def restart(self, block_id: str | None) -> None:
        self.frames = [Frame(block_id)]
        self.done = block_id is None
        self.sleep_until = 0.0
        self.sound_wait = None
        self.on_resume.clear()
        self.waiting_on.clear()
        self.waiter = None
        self.glide = None
        self.counters.clear()

    def frame(self, block_id: str) -> Frame:
        return Frame(block_id)

    def rewind(self, block_id: str) -> None:
        self.frames[-1].block_id = block_id

    def push_loop(self, block_id: str, body: str | None, count: float | None) -> None:
        self.frames.append(
            Frame(body, loop_block=block_id, body=body, count=math.inf if count is None else count)
        )

    def step(self) -> None:
        self.engine.active_thread = self
        while self.frames:
            frame = self.frames[-1]
            block_id = frame.block_id
            if block_id is None:
                if frame.loop_block is not None and _iterate(frame):
                    frame.block_id = frame.body
                    return  # one loop iteration per tick
                self.frames.pop()
                continue
            block = self.target.blocks.get(block_id)
            if block is None:
                frame.block_id = None
                continue
            frame.block_id = block.get("next")
            if self.engine.exec_block(self, block_id, block):
                return
        self.done = True


def _iterate(frame: Frame) -> bool:
    if frame.count <= 1:
        return False
    if math.isfinite(frame.count):
        frame.count -= 1
    return True


class Engine:
    def __init__(
        self,
        project: Project,
        inputs: InputState | None = None,
        *,
        width: int = STAGE_WIDTH,
        height: int = STAGE_HEIGHT,
        audio_factory: Callable[[], AudioSink | None] | None = None,
    ) -> None:
        self.project = project
        self.inputs = inputs if inputs is not None else InputState()
        self.renderer = Renderer(project, width=width, height=height)
        self.time = 0.0
        self.stopped = False
        # Inputs are inert until the first green flag: nothing has been run yet.
        self._started = False
        self.threads: list[Thread] = []
        self._warned: set[str] = set()
        self._last_buttons: dict[str, bool] = {}
        self._mouse_down = False
        # Edge state for the condition-polled hats (timer, touching a sprite).
        self._hat_state: dict[tuple[str, str], bool] = {}
        # The thread currently running, so a reporter can reach its frames.
        self.active_thread: Thread | None = None
        self._frame: bytes | None = None
        self.backdrop_generation = 0
        self.counter = 0
        self.timer_origin = 0.0
        self.answer = ""
        self.question = ""
        self._reset_pen_style()
        self._audio_factory = audio_factory
        self._audio_sink: AudioSink | None = None
        self._playing: list[Playback] = []

    def _reset_pen_style(self) -> None:
        # Scratch's pen keeps one colour for the whole project, in HSV-ish terms.
        self.pen_hue = 66.66
        self.pen_saturation = 100.0
        self.pen_brightness = 100.0
        self.pen_transparency = 0.0
        self.pen_size = 1.0
        # Scratch 2's shade is a separate dial: 50 is the colour as set.
        self.pen_shade = 50.0

    # --- control ---------------------------------------------------------

    def green_flag(self) -> None:
        self._reset_audio()
        self.stopped = False
        self._started = True
        # A dart or press that landed while nothing ran is gone, not queued: the
        # run must not see a click the user made at a dead panel. (Edge state was
        # kept current while idle, so a button still held is not a fresh press.)
        self.inputs.mouse_down = False
        self._mouse_down = False
        self.project.clear_clones()
        for target in self.project.targets():
            target.restore()
            target.pen_down = False
            target.pen_last = None
        self.renderer.clear_pen()
        self._reset_pen_style()
        self._frame = None
        self.threads.clear()
        self._hat_state.clear()
        self.timer_origin = self.time
        self._start_hats("event_whenflagclicked")

    def stop(self) -> None:
        self.stopped = True
        self.threads.clear()
        self._reset_audio()
        self.project.clear_clones()
        self.invalidate_frame()

    def invalidate_frame(self) -> None:
        """Repaint a stopped scene without discarding running colour-sensing state."""
        if self.stopped:
            self._frame = None

    def tick(self, dt: float = TICK) -> bytes:
        self.step(dt)
        if self.stopped and self._frame is not None:
            return self._frame
        self._frame = self.renderer.render()
        return self._frame

    def step(self, dt: float = TICK) -> None:
        self.time += dt
        if self.stopped:
            self._poll_inputs(fire=False)
            return
        if self._playing:
            self._poll_audio()
        self._poll_hats()
        # Scratch's current pass sees appended hats. Bound new threads so chains of
        # clones that spawn and delete one another still yield to the next frame.
        for thread in islice(self.threads, len(self.threads) + NEW_THREADS_PER_TICK):
            if self.stopped:
                break
            if thread.done:
                continue
            if thread.sound_wait is not None:
                if thread.sound_wait.playing:
                    continue
                thread.sound_wait = None
            if thread.sleep_until <= self.time:
                for callback in thread.on_resume:
                    callback()
                thread.on_resume.clear()
                self._advance_glide(thread)
                if thread.waiting_on and not all(child.done for child in thread.waiting_on):
                    continue
                thread.waiting_on = []
                thread.step()
        self.threads = [thread for thread in self.threads if not thread.done]
        self._stroke_pens()

    # --- sound -----------------------------------------------------------

    def play_sound(self, thread: Thread, sound: Sound | None, *, wait: bool = False) -> bool:
        if sound is None:
            return False
        if self._audio_factory is not None:
            factory, self._audio_factory = self._audio_factory, None
            self._audio_sink = factory()
        sink = self._audio_sink
        if sink is None:
            self.warn("sound: the panel has no audio sink, so sounds are silent")
            if not wait or not math.isfinite(sound.seconds) or sound.seconds <= 0:
                return False
            voice = Playback(thread.target, None, self.time + sound.seconds)
        else:
            samples = sound.samples
            if samples is None:
                self.warn(f"sound: missing or unplayable WAV asset for {sound.name!r}")
                return False
            volume, pitch, pan = _audio_mix(thread.target)
            handle = sink.play(*samples, volume=volume, pitch=pitch, pan=pan)
            if handle is None:
                return False
            voice = Playback(thread.target, handle)
        self._playing.append(voice)
        if wait:
            thread.sound_wait = voice
        return wait

    def sync_sound_effects(self, target: Target) -> None:
        sink = self._audio_sink
        if sink is None or not self._playing:
            return
        volume, pitch, pan = _audio_mix(target)
        for voice in self._playing:
            if voice.target is target:
                sink.set_effects(voice.handle, volume=volume, pitch=pitch, pan=pan)

    def _poll_audio(self) -> None:
        sink = self._audio_sink
        for index in range(len(self._playing) - 1, -1, -1):
            voice = self._playing[index]
            playing = self.time < voice.ends if sink is None else sink.is_playing(voice.handle)
            if not playing:
                voice.playing = False
                del self._playing[index]

    def _forget_playbacks(self) -> None:
        for voice in self._playing:
            voice.playing = False
        self._playing.clear()

    def stop_sounds(self) -> None:
        if self._playing and self._audio_sink is not None:
            self._audio_sink.stop_all()
        self._forget_playbacks()

    def _reset_audio(self) -> None:
        self.stop_sounds()
        for target in self.project.targets():
            target.sound_effects.clear()

    def close_audio(self) -> None:
        self._audio_factory = None
        self._forget_playbacks()
        sink, self._audio_sink = self._audio_sink, None
        if sink is not None:
            sink.close()

    # --- movement --------------------------------------------------------

    def _advance_glide(self, thread: Thread) -> None:
        glide = thread.glide
        if glide is None or glide.done:
            return
        span = glide.ends - glide.started
        if span <= 0 or self.time >= glide.ends:
            thread.target.x = glide.end_x
            thread.target.y = glide.end_y
            glide.done = True
            return
        fraction = (self.time - glide.started) / span
        thread.target.x = glide.start_x + (glide.end_x - glide.start_x) * fraction
        thread.target.y = glide.start_y + (glide.end_y - glide.start_y) * fraction

    # --- hats ------------------------------------------------------------

    def _start_hats(self, opcode: str, match=None, targets=None) -> list[Thread]:
        started = []
        for target in targets if targets is not None else self.project.targets():
            for block_id, block in target.blocks.items():
                if block.get("opcode") != opcode or block.get("shadow"):
                    continue
                if not block.get("topLevel"):
                    continue
                if match is not None and not match(block):
                    continue
                running = Thread(self, target, block.get("next"), block_id)
                # Re-firing a hat replaces its slot, even if the previous script
                # finished this pass. A slot the scheduler has passed runs next tick.
                for index, previous in enumerate(self.threads):
                    if previous.target is target and previous.top == block_id:
                        previous.done = True
                        self.threads[index] = running
                        break
                else:
                    self.threads.append(running)
                started.append(running)
        return started

    def start_broadcast(self, name: str) -> list[Thread]:
        wanted = name.strip().lower()

        def match(block: dict) -> bool:
            field = block.get("fields", {}).get("BROADCAST_OPTION")
            return bool(field) and to_string(field[0]).strip().lower() == wanted

        return self._start_hats("event_whenbroadcastreceived", match)

    def pen_colour(self) -> tuple[int, int, int]:
        # The legacy shade darkens below 50; above it Scratch blends toward
        # white, which HSV cannot express, so it stays at full brightness.
        brightness = self.pen_brightness
        if self.pen_shade < 50.0:
            brightness = min(brightness, self.pen_shade * 2.0)
        red, green, blue = colorsys.hsv_to_rgb(
            (self.pen_hue % 100.0) / 100.0,
            min(max(self.pen_saturation, 0.0), 100.0) / 100.0,
            min(max(brightness, 0.0), 100.0) / 100.0,
        )
        return int(red * 255), int(green * 255), int(blue * 255)

    def _stroke_pens(self) -> None:
        """Join each pen-down sprite's new position to its last one."""
        colour = self.pen_colour()
        for sprite in self.project.sprites:
            if not sprite.pen_down:
                sprite.pen_last = None
                continue
            where = (sprite.x, sprite.y)
            if sprite.pen_last is None:
                if sprite.visible:
                    self.renderer.draw_pen_dot(where, colour, self.pen_size)
            elif sprite.pen_last != where and sprite.visible:
                self.renderer.draw_pen_line(sprite.pen_last, where, colour, self.pen_size)
            sprite.pen_last = where

    def timer(self) -> float:
        return self.time - self.timer_origin

    def remember_frame(self, pixels: bytes) -> None:
        self._frame = pixels

    def last_frame(self) -> bytes | None:
        """The frame most recently rendered, which colour sensing samples."""
        return self._frame

    def start_clone_hats(self, clone) -> list[Thread]:
        return self._start_hats("control_start_as_clone", targets=[clone])

    def delete_clone(self, clone) -> None:
        self.project.remove_clone(clone)
        for thread in self.threads:
            if thread.target is clone:
                thread.done = True

    def switch_backdrop(self, choice: object) -> list[Thread]:
        """Point the stage at a costume, then fire the backdrop hats it wakes."""
        from .blocks import set_costume

        stage = self.project.stage
        set_costume(stage, choice)
        self.backdrop_generation += 1
        return self.start_backdrop_hats(stage.costume.name if stage.costume else "")

    def start_backdrop_hats(self, name: str) -> list[Thread]:
        wanted = name.strip().lower()

        def match(block: dict) -> bool:
            return _field(block, "BACKDROP").strip().lower() == wanted

        return self._start_hats("event_whenbackdropswitchesto", match)

    def _poll_hats(self) -> None:
        # Before the first flag nothing runs, so an input starts nothing either.
        self._poll_inputs(fire=self._started)
        if self._started:
            self._poll_condition_hats()

    def _poll_inputs(self, fire: bool) -> None:
        """Track button and dart edges; start their hats only when `fire`.

        An idle engine (stopped, or not yet flagged) still reads the edges, so
        what was pressed then is already "down" when the run begins and is not
        mistaken for a new press. Nothing is queued.
        """
        buttons = self.inputs.buttons
        for button, pressed in buttons.items():
            if not fire or not pressed or self._last_buttons.get(button):
                continue
            key = BUTTON_KEYS.get(button)
            if key is None:
                continue
            self._start_hats(
                "event_whenkeypressed",
                lambda block, key=key: resolve_key(_field(block, "KEY_OPTION")) in (key, "any"),
            )
        self._last_buttons = dict(buttons)

        down = bool(self.inputs.mouse_down)
        if fire and self.inputs.dart_landed(self._mouse_down) and self.inputs.pointer is not None:
            x, y = self.inputs.pointer
            for sprite in self.project.sprites:
                if point_in_sprite(sprite, x, y):
                    self._start_hats("event_whenthisspriteclicked", targets=[sprite])
            self._start_hats("event_whenstageclicked")
            self.start_broadcast("dart")
        self._mouse_down = down

    def _poll_condition_hats(self) -> None:
        """Hats that fire when their own condition goes from false to true."""
        for target in self.project.targets():
            for block_id, block in target.blocks.items():
                opcode = block.get("opcode")
                if opcode == "event_whengreaterthan":
                    current = self.greater_than(target, block)
                elif opcode == "event_whentouchingobject":
                    current = bool(impl.touching(self, target, block))
                else:
                    continue
                key = (target.name, block_id)
                if current and not self._hat_state.get(key):
                    self._start_hat(target, block_id, block)
                self._hat_state[key] = current

    def _start_hat(self, target: Target, block_id: str, block: dict) -> None:
        for thread in self.threads:
            if thread.target is target and thread.top == block_id and not thread.done:
                thread.restart(block.get("next"))
                return
        self.threads.append(Thread(self, target, block.get("next"), block_id))

    def greater_than(self, target: Target, block: dict) -> bool:
        from . import values

        which = _field(block, "WHENGREATERTHANMENU").strip().lower()
        limit = values.to_number(self.input_value(target, block, "VALUE", 0))
        if which == "timer":
            return self.timer() > limit
        if which == "loudness":
            return 0 > limit  # there is no microphone; loudness reads 0
        return False

    # --- block dispatch --------------------------------------------------

    def exec_block(self, thread: Thread, block_id: str, block: dict) -> bool:
        opcode = block.get("opcode", "")
        handler = impl.BLOCKS.get(opcode)
        if handler is None:
            self.warn(f"unsupported opcode {opcode} on {thread.target.name}")
            return False
        try:
            return bool(handler(self, thread, block_id, block))
        except Exception:
            log.exception("block %s failed on %s", opcode, thread.target.name)
            return False

    def evaluate(self, target: Target, block_id: str) -> object:
        block = target.blocks.get(block_id)
        if not block:
            return None
        opcode = block.get("opcode", "")
        handler = impl.REPORTERS.get(opcode)
        if handler is None:
            self.warn(f"unsupported opcode {opcode} on {target.name}")
            return None
        try:
            return handler(self, target, block)
        except Exception:
            log.exception("reporter %s failed on %s", opcode, target.name)
            return None

    def input_value(self, target: Target, block: dict, name: str, default=None):
        entry = block.get("inputs", {}).get(name)
        if not entry:
            return default
        kind = entry[0] if isinstance(entry, list) else None
        if kind == 1:
            # Usually a literal, but a menu block can be referenced by id here.
            return self._resolve(target, entry[1], default)
        if kind == 12:
            # A variable dropped straight into a slot: [12, name, id].
            return self._variable_value(target, entry[1], default)
        if len(entry) < 2:
            return default
        value = self._resolve(target, entry[1], None)
        if kind == 3 and (value is None or value == ""):
            return self._resolve(target, entry[2], None) if len(entry) > 2 else default
        return default if value is None else value

    def _resolve(self, target: Target, entry, default):
        """One slot's value: a block id, a literal, or a variable shorthand."""
        if isinstance(entry, str):
            return self.evaluate(target, entry)
        if not isinstance(entry, list):
            return default if entry is None else entry
        if entry[0] == 12:
            return self._variable_value(target, entry[1], default)
        if entry[0] == 13:
            # A list dropped into a slot reads as its items joined by spaces.
            for holder in (target, self.project.stage):
                for key, value in holder.lists.items():
                    if key == entry[1] or value[0] == entry[1]:
                        return " ".join(
                            item for item in (to_string(v) for v in value[1]) if item != ""
                        )
            return default
        return entry[1] if len(entry) > 1 else default

    def _variable_value(self, target: Target, name: str, default):
        for holder in (target, self.project.stage):
            for key, value in holder.variables.items():
                if key == name or value[0] == name:
                    return value[1]
        return default

    def warn(self, message: str) -> None:
        if message in self._warned:
            return
        self._warned.add(message)
        log.warning(message)


def _audio_mix(target: Target) -> tuple[float, float, float]:
    # Scratch sound pitch changes by one octave per 120 units.
    pitch = 2.0 ** (target.sound_effects.get("pitch", 0.0) / 120.0)
    return target.sound_volume / 100.0, pitch, target.sound_effects.get("pan", 0.0) / 100.0



def _primitive(entry, default):
    if isinstance(entry, list):
        return entry[1] if len(entry) > 1 else default
    if entry is None:
        return default
    return entry


def _field(block: dict, name: str) -> str:
    field = block.get("fields", {}).get(name)
    return to_string(field[0]) if field else ""
