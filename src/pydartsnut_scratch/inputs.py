"""Panel input: buttons and darts, exposed the way blocks read them."""

from __future__ import annotations

from dataclasses import dataclass, field

from .renderer import PANEL_HEIGHT, panel_to_stage

# The dartboard square the SDK maps dart coordinates onto; the panel draws its
# whole 128x160 frame into it.
DART_DISPLAY_SIZE = 128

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


class HardwareInputs(InputState):
    def __init__(self, device) -> None:
        super().__init__()
        self.device = device

    def poll(self) -> None:
        self.buttons = {name: bool(value) for name, value in self.device.get_buttons().items()}
        hits = self.device.get_dart_hits()
        self.mouse_down = bool(hits)
        if hits:
            _, px, py = hits[-1]
            # A dart's coordinates are 0..127 over the square the panel draws its
            # whole frame into, so a row lands at 160/128 of the row number.
            self.pointer = panel_to_stage(px, py * PANEL_HEIGHT / DART_DISPLAY_SIZE)


def key_pressed(buttons: dict[str, bool], key: str) -> bool:
    if key.strip().lower() == "any":
        return any(buttons.values())
    key = resolve_key(key)
    button = _KEY_BUTTONS.get(key)
    return bool(buttons.get(button)) if button else False
