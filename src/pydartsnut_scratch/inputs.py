"""Panel input: buttons and darts, exposed the way blocks read them."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from .renderer import panel_to_stage

BUTTON_KEYS = {
    "btn_up": "up arrow",
    "btn_down": "down arrow",
    "btn_left": "left arrow",
    "btn_right": "right arrow",
    "btn_a": "a",
    "btn_b": "b",
}
_KEY_BUTTONS = {key: button for button, key in BUTTON_KEYS.items()}

# The panel has six buttons and no space bar, and the device has the same six.
# A project authored in Scratch to start on `space` starts on A. One table,
# applied to both the `when key pressed` hat and the `key pressed?` reporter, so
# the two cannot disagree about what a press means.
KEY_ALIASES = {"space": "a"}


def resolve_key(key: str) -> str:
    """The key the panel actually has, for a key a project asks about."""
    key = key.strip().lower()
    return KEY_ALIASES.get(key, key)


@dataclass
class InputState:
    buttons: dict[str, bool] = field(default_factory=dict)
    pointer: tuple[float, float] | None = None  # stage units
    mouse_down: bool = False

    def poll(self) -> None:
        """Refresh from hardware; tests drive the fields directly."""

    def dart_landed(self, was_down: bool) -> bool:
        return self.mouse_down and not was_down


class HardwareInputs(InputState):
    def __init__(self, device) -> None:
        super().__init__()
        self.device = device

    def poll(self, *, route_dart: Callable[[int, int], bool] | None = None) -> None:
        self.buttons = {name: bool(value) for name, value in self.device.get_buttons().items()}
        hits = self.device.get_dart_hits()
        if route_dart is None:
            hit = hits[-1] if hits else None
        else:
            hit = None
            self._discard_dart_hits = False
            # Route every impact, then expose the last stage hit as usual.
            for candidate in hits:
                discarded_before = getattr(self, "_discard_dart_hits", False)
                accepted = route_dart(candidate[1], candidate[2])
                if getattr(self, "_discard_dart_hits", False) and not discarded_before:
                    hit = None
                if accepted:
                    hit = candidate
        self.mouse_down = bool(hit)
        if hit is not None:
            _, px, py = hit
            # The SDK reports physical pixels in the panel's top 128x128.
            self.pointer = panel_to_stage(px, py)

    def dart_landed(self, was_down: bool) -> bool:
        # The SDK consumes new impacts on every poll, even on adjacent ticks.
        return self.mouse_down


def key_pressed(buttons: dict[str, bool], key: str) -> bool:
    if key.strip().lower() == "any":
        # The six panel buttons; the device also reports home/reserved, which
        # no Scratch key stands for.
        return any(buttons.get(button) for button in BUTTON_KEYS)
    key = resolve_key(key)
    button = _KEY_BUTTONS.get(key)
    return bool(buttons.get(button)) if button else False
