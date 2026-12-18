"""Replay real Scratch archives while an editor atomically replaces them."""

import json
from zipfile import ZipFile

import pytest
import skia

from pydartsnut_scratch.__main__ import _desktop_frames
from pydartsnut_scratch.live_project import LiveProject
from pydartsnut_scratch.project import load
from pydartsnut_scratch.runtime import Engine


def write_project(path, targets, assets=(), **manifest):
    pending = path.with_suffix(".saving")
    with ZipFile(pending, "w") as archive:
        archive.writestr("project.json", json.dumps({"targets": targets, **manifest}))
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


@pytest.mark.parametrize("invalid", [
    {"extensionURLs": {"custom": "https://example.invalid/custom.js"}},
    {"extensionURLs": []},
    {},
])
def test_bad_live_revision_leaves_last_frame_and_accepts_repair(tmp_path, invalid):
    stage = {"isStage": True}
    sprite = {
        "name": "Square", "x": -20, "costumes": [{"name": "Red", "md5ext": "square.svg"}],
    }
    path = tmp_path / "preview.sb3"
    art = '<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"><rect width="10" height="10" fill="red"/></svg>'
    write_project(path, [stage, sprite], [("square.svg", art)])
    engine = Engine(load(path))
    preview = LiveProject(path)
    original = bytes(engine.tick())
    sprite["x"] = 20
    revised = art.replace('fill="red"', 'fill="blue"')
    bad = revised if invalid else revised.replace("<rect", '<rect transform="matrix(1)"')
    write_project(path, [stage, sprite], [("square.svg", bad)], **invalid)
    preview.refresh(engine)
    assert bytes(engine.tick()) == original
    write_project(path, [stage, sprite], [("square.svg", revised)])
    preview.refresh(engine)
    frame = engine.tick()
    shift = (80 * 128 + 84) * 3
    assert frame[shift:shift + 3] == b"\0\0\xff"


def test_rename_keeps_the_running_sprite_and_its_named_appearance_scripts(tmp_path):
    literal = lambda text: [1, [10, text]]
    stage = {
        "isStage": True, "costumes": [{"name": "Room", "md5ext": "room.svg"}],
        "variables": {"hats": ["hats", 0]},
        "blocks": {
            "hat": block("event_whenbackdropswitchesto", "count", fields={"BACKDROP": [" room ", None]}, top=True),
            "count": block("data_changevariableby", fields={"VARIABLE": ["hats", "hats"]}, inputs={"VALUE": literal("1")}),
        },
    }
    sprite = {
        "name": "Sprite", "x": -20, "costumes": [{"name": "A", "md5ext": "red.svg"}, {"name": "B", "md5ext": "blue.svg"}],
        "blocks": {
            "flag": block("event_whenflagclicked", "clone", top=True),
            "clone": block("control_create_clone_of", inputs={"CLONE_OPTION": literal("_myself_")}),
            "key": block("event_whenkeypressed", "switch", fields={"KEY_OPTION": ["a", None]}, top=True),
            "switch": block("looks_switchcostumeto", "backdrop", inputs={"COSTUME": literal(" b ")}),
            "backdrop": block("looks_switchbackdropto", inputs={"BACKDROP": literal("room")}),
        },
    }
    svg = '<svg width="8" height="8" xmlns="http://www.w3.org/2000/svg"><rect width="8" height="8" fill="{}"/></svg>'
    assets = [(f"{name}.svg", svg.format(colour)) for name, colour in (("red", "red"), ("blue", "blue"), ("room", "white"))]
    path = tmp_path / "rename.sb3"
    write_project(path, [stage, sprite], assets)
    preview = LiveProject(path)
    engine = Engine(load(path))
    engine.green_flag()
    engine.tick()
    original, clone = engine.project.sprites
    stage["costumes"][0].update(name="Garden", dartsnutCostumeId="original:0")
    sprite["costumes"][0]["dartsnutCostumeId"] = "original:0"
    sprite["costumes"][1].update(name="Blue new", dartsnutCostumeId="original:1")
    sprite.update(name="Renamed", x=20, dartsnutTargetId="original:1")
    write_project(path, [stage, {"name": "Sprite", "x": 400, "dartsnutTargetId": "new"}, sprite], assets)
    preview.refresh(engine)
    engine.tick()
    assert (original.name, original.x, clone.name, clone.x) == ("Renamed", 20, "Renamed", -20)
    assert engine.project.stage.variables["hats"][1] == 0
    engine.inputs.buttons["btn_a"] = True
    frame = engine.tick()
    shift = (80 * 128 + 84) * 3
    assert frame[shift:shift + 3] == b"\0\0\xff"
    assert engine.project.stage.variables["hats"][1] >= 1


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


def test_replay_artwork_edits_without_switching_costumes_or_restarting(tmp_path):
    def square(colour, size=8):
        return f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}"><rect width="{size}" height="{size}" fill="{colour}"/></svg>'

    def literal(value):
        return [1, [10, value]]

    def appearance(name, member, x, y):
        return {"name": name, "md5ext": member, "rotationCenterX": x, "rotationCenterY": y}

    stage = {
        "isStage": True, "name": "Stage",
        "costumes": [appearance("Room", "room.svg", 0, 0)],
        "variables": {"count": ["count", 0], "hats": ["hats", 0]},
        "blocks": {
            "hat": block("event_whenbackdropswitchesto", "hat_count", fields={"BACKDROP": ["Room", None]}, top=True),
            "hat_count": block("data_changevariableby", fields={"VARIABLE": ["hats", "hats"]}, inputs={"VALUE": literal("1")}),
        },
    }
    spinner = {
        "name": "Spinner", "x": -24, "costumes": [
            appearance("A", "a.svg", 4, 4), appearance("B", "b.svg", 4, 4),
        ],
        "blocks": {
            "flag": block("event_whenflagclicked", "clone", top=True),
            "clone": block("control_create_clone_of", "loop", inputs={"CLONE_OPTION": literal("_myself_")}),
            "loop": block("control_forever", inputs={"SUBSTACK": [2, "count"]}),
            "count": block("data_changevariableby", fields={"VARIABLE": ["count", "count"]}, inputs={"VALUE": literal("1")}),
            "clone_flag": block("control_start_as_clone", "old_x", top=True),
            "old_x": block("motion_setx", "dress", inputs={"X": literal("0")}),
            "dress": block("looks_switchcostumeto", "old_stamp", inputs={"COSTUME": literal("B")}),
            "old_stamp": block("pen_stamp", "right"),
            "right": block("motion_setx", inputs={"X": literal("24")}),
            "switch": block("event_whenkeypressed", "next", top=True, fields={"KEY_OPTION": ["a", None]}),
            "next": block("looks_nextcostume"),
            "stamp": block("event_whenkeypressed", "up", top=True, fields={"KEY_OPTION": ["b", None]}),
            "up": block("motion_changeyby", "ink", inputs={"DY": literal("20")}),
            "ink": block("pen_stamp", "down"),
            "down": block("motion_changeyby", inputs={"DY": literal("-20")}),
        },
    }
    path = tmp_path / "live.sb3"
    assets = {"a.svg": square("red"), "b.svg": square("blue"), "room.svg": square("white")}
    write_project(path, [stage, spinner], assets.items())
    engine = Engine(load(path))
    frame = _desktop_frames(engine, None, tmp_path, LiveProject(path))

    def control(seq, action):
        (tmp_path / "control.json").write_text(json.dumps({"seq": seq, "action": action}))
        return frame()

    def pixel(pixels, x, y=0):
        i = ((80 - y) * 128 + 64 + x) * 3
        return tuple(pixels[i:i + 3])

    def scene(pixels):
        return [pixel(pixels, x) for x in (-24, 0, 24)]

    red, blue, green = (255, 0, 0), (0, 0, 255), (0, 128, 0)
    black, white, yellow = (0, 0, 0), (255, 255, 255), (255, 255, 0)
    assert scene(control(1, "greenflag")) == [red, blue, blue]

    # Revisions can retain the original archive member name. Edits and history
    # still change only the instances actually wearing the costume.
    for colour, rgb in (("green", green), ("blue", blue), ("green", green)):
        assets["b.svg"] = square(colour)
        count = engine.project.stage.variables["count"][1]
        write_project(path, [stage, spinner], assets.items())
        assert scene(frame()) == [red, blue, rgb]
        assert engine.project.stage.variables["count"][1] == count + 1

    engine.inputs.buttons["btn_b"] = True
    assert pixel(frame(), 24, 20) == green
    engine.inputs.buttons["btn_a"] = True
    assert scene(frame()) == [green, blue, red]

    stopped = control(2, "stop")
    assert scene(stopped) == [green, blue, black]
    assert pixel(stopped, 5, -5) == white  # backdrop outside the old stamp
    spinner["currentCostume"] = 1  # author selects a different starting appearance
    assets["b.svg"] = square("yellow")
    assets["room.svg"] = square("green")
    write_project(path, [stage, spinner], assets.items())
    count = engine.project.stage.variables["count"][1]
    repainted = frame()
    assert scene(repainted) == [yellow, blue, black]
    assert pixel(repainted, 5, -5) == green
    assert pixel(repainted, 24, 20) == green  # the previous stamp is not recoloured
    assert engine.project.stage.variables["count"][1] == count
    assert engine.project.stage.variables["hats"][1] == 0

    # No archive change at the flag. Clone stamps the latest authored
    # artwork again at the origin; neither of the old side stamps survives.
    restarted = control(3, "greenflag")
    assert scene(restarted) == [yellow, yellow, yellow]
    assert pixel(restarted, 24, 20) == black
    assert pixel(restarted, -24, 20) == black
    assert engine.project.stage.variables["count"][1] < count


def test_stopped_widget_rejects_a_partial_artwork_revision_then_repaints(tmp_path):
    def png(colour):
        image = skia.Surface(4, 4)
        image.getCanvas().clear(colour)
        return bytes(image.makeImageSnapshot().encodeToData())

    stage = {"name": "Stage", "isStage": True, "costumes": [{"name": "Room", "md5ext": "room.png"}]}
    marker = {"name": "Marker", "x": 8, "costumes": [
        {"name": "Red", "md5ext": "red.png"}, {"name": "Blue", "md5ext": "blue.png"},
    ]}
    assets = {"room.png": png(skia.ColorWHITE), "red.png": png(skia.ColorRED), "blue.png": png(skia.ColorBLUE)}
    path = tmp_path / "widget.sb3"
    write_project(path, [stage, marker], assets.items())
    engine = Engine(load(path), width=64, height=32)
    frame = _desktop_frames(engine, None, tmp_path, LiveProject(path), auto_start=True)

    def center(pixels, x):
        i = (16 * 64 + 32 + x) * 3
        return tuple(pixels[i:i + 3])

    (tmp_path / "control.json").write_text(json.dumps({"seq": 1, "action": "stop"}))
    original = frame()
    assert center(original, 0) == (255, 255, 255)
    assert center(original, 8) == (255, 0, 0)

    marker["costumes"].reverse()  # retain the running red appearance
    marker["currentCostume"] = 0  # start in blue on the next flag
    assets["room.png"] = png(skia.ColorGREEN)
    assets["red.png"] = b"invalid"
    write_project(path, [stage, marker], assets.items())
    assert frame() == original  # do not paint the valid backdrop of a bad revision

    assets["red.png"] = png(skia.ColorYELLOW)
    write_project(path, [stage, marker], assets.items())
    updated = frame()
    assert center(updated, 0) == (0, 255, 0)
    assert center(updated, 8) == (255, 255, 0)

    (tmp_path / "control.json").write_text(json.dumps({"seq": 2, "action": "greenflag"}))
    assert center(frame(), 8) == (0, 0, 255)
