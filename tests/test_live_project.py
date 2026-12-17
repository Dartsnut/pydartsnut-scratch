"""Replay real Scratch archives while an editor atomically replaces them."""

import json
from zipfile import ZipFile

from pydartsnut_scratch.__main__ import _desktop_frames
from pydartsnut_scratch.live_project import LiveProject
from pydartsnut_scratch.project import load
from pydartsnut_scratch.runtime import Engine


def write_project(path, targets, assets=()):
    pending = path.with_suffix(".saving")
    with ZipFile(pending, "w") as archive:
        archive.writestr("project.json", json.dumps({"targets": targets}))
        for name, body in assets:
            archive.writestr(name, body)
    pending.replace(path)


def block(opcode, next=None, *, inputs=None, fields=None, top=False):
    return {"opcode": opcode, "next": next, "inputs": inputs or {}, "fields": fields or {}, "topLevel": top}


def test_live_revision_changes_one_property_and_keeps_playback_running(tmp_path):
    counter = {"counter": ["counter", 0]}
    spinner = {
        "name": "Tuned", "x": 200, "y": 12, "size": 0, "direction": 0,
        "rotationStyle": "left-right",
        "blocks": {
            "flag": block("event_whenflagclicked", "clone", top=True),
            "clone": block("control_create_clone_of", "move", inputs={"CLONE_OPTION": [1, [10, "_myself_"]]}),
            "move": block("control_forever", inputs={"SUBSTACK": [2, "move_x"]}),
            "move_x": block("motion_changexby", inputs={"DX": [1, [4, "1"]]}),
            "key": block("event_whenkeypressed", "move_y", top=True, fields={"KEY_OPTION": ["a", None]}),
            "move_y": block("motion_changeyby", inputs={"DY": [1, [4, "4"]]}),
        },
    }
    other = {
        "name": "Other", "x": -10,
        "blocks": {
            "flag": block("event_whenflagclicked", "loop", top=True),
            "loop": block("control_forever", inputs={"SUBSTACK": [2, "right"]}),
            "right": block("motion_changexby", "count", inputs={"DX": [1, [4, "2"]]}),
            "count": block("data_changevariableby", inputs={"VALUE": [1, [4, "1"]]}, fields={"VARIABLE": ["counter", "counter"]}),
        },
    }
    targets = [{"name": "Stage", "isStage": True, "variables": counter}, spinner, other]
    path = tmp_path / "game.sb3"
    write_project(path, targets)
    preview = LiveProject(path)
    engine = Engine(load(path))
    frame = _desktop_frames(engine, engine.inputs, tmp_path, preview)
    control = tmp_path / "control.json"
    control.write_text(json.dumps({"seq": 1, "action": "greenflag"}))
    tuned, running_other = engine.project.sprites
    assert (tuned.x, tuned.size, tuned.direction) == (200, 0, 0)
    for _ in range(5):
        frame()
    clone = next(sprite for sprite in engine.project.sprites if sprite.is_clone)
    previous_x = tuned.x
    previous_other_x = running_other.x
    previous_count = engine.project.stage.variables["counter"][1]

    for y in (0, 12, 0):  # Edit, undo, redo.
        spinner["y"] = y
        write_project(path, targets)
        frame()
        assert tuned.y == y
        assert clone.y == 12
        assert tuned.x > previous_x
        assert running_other.x > previous_other_x
        assert engine.project.stage.variables["counter"][1] > previous_count
        previous_x = tuned.x
        previous_other_x = running_other.x
        previous_count = engine.project.stage.variables["counter"][1]

    engine.inputs.buttons["btn_a"] = True
    frame()
    frame()
    assert tuned.y == 4  # scripts can set a new runtime position
    assert load(path).sprites[0].y == 0  # runtime movement never saves

    control.write_text(json.dumps({"seq": 2, "action": "stop"}))
    frame()
    frozen_other = running_other.x
    frozen_count = engine.project.stage.variables["counter"][1]
    spinner["x"] = -200
    write_project(path, targets)
    frame()
    assert (tuned.x, tuned.y) == (-200, 4)
    assert running_other.x == frozen_other
    assert engine.project.stage.variables["counter"][1] == frozen_count
    assert all(not sprite.is_clone for sprite in engine.project.sprites)

    control.write_text(json.dumps({"seq": 3, "action": "greenflag"}))
    frame()
    assert (tuned.x, tuned.y, tuned.size, tuned.direction) == (-199, 0, 0, 0)
    assert load(path).sprites[0].x == -200
    assert engine.project.stage.variables["counter"][1] < frozen_count


def test_live_preview_does_not_read_another_workspaces_archive(tmp_path):
    stage = {"name": "Stage", "isStage": True}
    old = tmp_path / "old" / "game.sb3"
    current = tmp_path / "current" / "game.sb3"
    old.parent.mkdir()
    current.parent.mkdir()
    write_project(old, [stage, {"name": "Same sprite", "x": 200}])
    write_project(current, [stage, {"name": "Same sprite", "x": 0}])
    preview = LiveProject(current)
    engine = Engine(load(current))

    write_project(old, [stage, {"name": "Same sprite", "x": -200}])
    preview.refresh(engine)
    assert engine.project.sprites[0].x == 0

    current.unlink()
    current.symlink_to(old)
    preview.refresh(engine)
    assert engine.project.sprites[0].x == 0

    write_project(current, [stage, {"name": "Same sprite", "x": 15}])
    preview.refresh(engine)
    assert engine.project.sprites[0].x == 15


def test_stopped_preview_repaints_without_removed_clones(tmp_path):
    sprite = {
        "name": "Square", "x": -24, "rotationStyle": "all around",
        "costumes": [{"name": "Red", "md5ext": "square.svg", "rotationCenterX": 10, "rotationCenterY": 10}],
        "blocks": {
            "flag": block("event_whenflagclicked", "clone", top=True),
            "clone": block("control_create_clone_of", inputs={"CLONE_OPTION": [1, [10, "_myself_"]]}),
            "clone_flag": block("control_start_as_clone", "move", top=True),
            "move": block("motion_setx", inputs={"X": [1, [4, "24"]]}),
        },
    }
    assets = [("square.svg", '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"><rect width="20" height="20" fill="#ff0000"/></svg>')]
    targets = [{"name": "Stage", "isStage": True}, sprite]
    path = tmp_path / "game.sb3"
    write_project(path, targets, assets)
    preview = LiveProject(path)
    engine = Engine(load(path))
    frame = _desktop_frames(engine, engine.inputs, tmp_path, preview)
    control = tmp_path / "control.json"
    control.write_text(json.dumps({"seq": 1, "action": "greenflag"}))
    frame()
    playing = bytes(frame())
    control.write_text(json.dumps({"seq": 2, "action": "stop"}))
    stopped = bytes(frame())
    assert stopped.count(b"\xff") > 0
    assert playing.count(b"\xff") == 2 * stopped.count(b"\xff")

    sprite["visible"] = False
    write_project(path, targets, assets)
    assert not any(frame())
    sprite["visible"] = True
    sprite["direction"] = 0
    sprite["rotationStyle"] = "don't rotate"
    write_project(path, targets, assets)
    assert bytes(frame()) == stopped

    # A running rotation block may override an inspector edit. The next flag
    # restores the last authored style, not the live one.
    square = engine.project.sprites[0]
    square.rotation_style = "left-right"
    engine.green_flag()
    assert (square.direction, square.rotation_style) == (0, "don't rotate")
