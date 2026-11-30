"""Panel input: buttons and darts, exposed the way blocks read them."""

from __future__ import annotations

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
            self.pointer = panel_to_stage(px, py)


def key_pressed(buttons: dict[str, bool], key: str) -> bool:
    key = key.strip().lower()
    if key == "any":
        return any(buttons.values())
    button = _KEY_BUTTONS.get(key)
    return bool(buttons.get(button)) if button else False
