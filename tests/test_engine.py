"""Behavioural checks for the tracer engine against the committed fixture."""

from __future__ import annotations

import io
import json
import logging
import wave
import zipfile
from pathlib import Path

import pytest
import skia

from pydartsnut_scratch import blocks, opcodes
from pydartsnut_scratch.costume import Costume
from pydartsnut_scratch.inputs import InputState
from pydartsnut_scratch.project import Target, load
from pydartsnut_scratch.renderer import PANEL_BYTES
from pydartsnut_scratch.runtime import Engine

FIXTURE = Path(__file__).parent / "fixtures" / "tracer.sb3"
HAT = {
    "opcode": "event_whenflagclicked",
    "next": None,
    "parent": None,
    "inputs": {},
    "fields": {},
    "shadow": False,
    "topLevel": True,
    "x": 0,
    "y": 0,
}


def make_engine() -> Engine:
    return Engine(load(FIXTURE), InputState())


def block(opcode, next=None, parent=None, inputs=None, fields=None, top=False):
    return {
        "opcode": opcode,
        "next": next,
        "parent": parent,
        "inputs": inputs or {},
        "fields": fields or {},
        "shadow": False,
        "topLevel": top,
        "x": 0,
        "y": 0,
    }


BALL_SVG = b"""<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="20" height="20">
  <rect x="0" y="0" width="20" height="20" fill="#3366cc"/>
</svg>"""


def project_from_blocks(
    tmp_path: Path,
    blocks: dict,
    name: str = "Tester",
    costume: bool = False,
    variables: dict | None = None,
    stage_lists: dict | None = None,
    *,
    size=(128, 160),
    sounds: list[dict] | None = None,
    sound_assets: dict[str, bytes] | None = None,
    audio_sink=None,
    extensions: tuple[str, ...] = (),
) -> Engine:
    costumes = (
        [{"name": "ball", "md5ext": "ball.svg", "rotationCenterX": 10, "rotationCenterY": 10}]
        if costume
        else []
    )
    project = {
        "targets": [
            {
                "isStage": True,
                "name": "Stage",
                "variables": {"score": ["score", 0]},
                "lists": stage_lists or {},
                "blocks": {},
                "costumes": [],
                "currentCostume": 0,
                "layerOrder": 0,
            },
            {
                "isStage": False,
                "name": name,
                "variables": variables or {},
                "blocks": blocks,
                "costumes": costumes,
                "sounds": sounds or [],
                "currentCostume": 0,
                "layerOrder": 1,
                "x": 0,
                "y": 0,
            },
        ],
        "extensions": extensions,
    }
    path = tmp_path / "inline.sb3"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps(project))
        if costume:
            archive.writestr("ball.svg", BALL_SVG)
        for filename, data in (sound_assets or {}).items():
            archive.writestr(filename, data)
    return Engine(load(path), InputState(), width=size[0], height=size[1], audio_factory=audio_sink)


def test_frames_are_panel_sized_and_animate():
    engine = make_engine()
    engine.green_flag()
    frames = [engine.tick() for _ in range(60)]
    assert all(len(frame) == PANEL_BYTES for frame in frames)
    assert frames[0] != bytes(PANEL_BYTES), "the backdrop should paint something"
    assert len({frames[0], frames[30], frames[-1]}) > 1, "nothing moved"


@pytest.mark.parametrize("color_type", [skia.kRGBA_8888_ColorType, skia.kBGRA_8888_ColorType])
def test_panel_frame_preserves_rgb_on_either_surface_format(tmp_path, color_type):
    engine = project_from_blocks(tmp_path, {}, costume=True)
    surface = engine.renderer.surface
    engine.renderer.surface = skia.Surface.MakeRaster(
        skia.ImageInfo.Make(surface.width(), surface.height(), color_type, skia.kPremul_AlphaType)
    )
    pixel = (surface.width() * (surface.height() // 2) + surface.width() // 2) * 3
    assert engine.tick()[pixel:pixel + 3] == bytes.fromhex("3366cc")


def test_native_frame_clips_art_without_fitting_or_changing_authored_coordinates(tmp_path):
    path = tmp_path / "native.sb3"
    image = skia.Surface(64, 64)
    image.getCanvas().clear(skia.Color(220, 65, 80))
    costume = {
        "md5ext": "tile.png", "bitmapResolution": 2,
        "rotationCenterX": 16, "rotationCenterY": 24,
    }
    manifest = {"targets": [
        {"isStage": True, "costumes": [{"md5ext": "backdrop.svg"}]},
        {"name": "Tile", "x": -16, "y": -28, "costumes": [costume]},
        {"name": "Turned", "x": 30, "y": 20, "direction": 0, "costumes": [costume]},
        {"name": "Offstage", "x": 200, "y": 30, "costumes": [costume]},
        {"name": "ZeroSize", "x": 12, "y": -17, "size": 0, "costumes": [costume]},
    ]}
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps(manifest))
        archive.writestr("tile.png", bytes(image.makeImageSnapshot().encodeToData()))
        archive.writestr("backdrop.svg", """<svg xmlns="http://www.w3.org/2000/svg" width="160" height="180">
          <rect width="160" height="180" fill="#14283c"/>
          <rect x="16" y="10" width="1" height="1" fill="#00ff00"/>
          <rect x="143" y="169" width="1" height="1" fill="#ffff00"/>
        </svg>""")
    original = path.read_bytes()
    project = load(path)
    engine = Engine(project)
    engine.green_flag()

    expected = bytearray(bytes.fromhex("14283c") * (128 * 160))
    expected[:3] = bytes.fromhex("00ff00")
    expected[-3:] = bytes.fromhex("ffff00")
    for left, top in ((40, 96), (82, 36)):
        for y in range(top, top + 32):
            start = (y * 128 + left) * 3
            expected[start:start + 32 * 3] = bytes.fromhex("dc4150") * 32

    for _ in range(2):
        actual = engine.tick()
        assert len(actual) == len(expected)
        for offset in range(0, len(actual), 3):
            assert actual[offset:offset + 3] == expected[offset:offset + 3], (
                f"pixel {(offset // 3 % 128, offset // 3 // 128)}"
            )
    offstage = project.sprites[2]
    assert (offstage.x, offstage.y) == (200, 30)
    assert path.read_bytes() == original


def test_backdrop_paint_does_not_inherit_the_last_sprites_effects():
    engine = make_engine()
    sprite = engine.project.sprites[-1]
    sprite.effects.update(ghost=50, brightness=75)
    pixel = engine.tick()[:3]  # Outside the sprite at the top-left of the stage.
    assert any(pixel)
    assert engine.tick()[:3] == pixel
    engine.project.stage.effects["ghost"] = 100
    assert engine.tick()[:3] == bytes(3)


def test_loose_variable_and_list_reporters_load_and_run(tmp_path):
    engine = project_from_blocks(
        tmp_path,
        {"loose-variable": [12, "score", "score", 80, 40],
         "loose-list": [13, "items", "items", 80, 80]},
        stage_lists={"items": ["items", ["red", "blue"]]},
    )
    sprite = engine.project.sprites[0]
    assert opcodes.census(engine.project.targets()) == {"unsupported": [], "unimplemented": []}
    engine.green_flag()
    assert len(engine.tick()) == PANEL_BYTES
    assert engine.evaluate(sprite, "loose-variable") == 0
    assert engine.evaluate(sprite, "loose-list") == "red blue"


def test_fixture_only_uses_implemented_blocks(caplog):
    caplog.set_level(logging.WARNING)
    engine = make_engine()
    engine.green_flag()
    for _ in range(60):
        engine.tick()
    assert [record.getMessage() for record in caplog.records] == []


def test_green_flag_resets_sprite_position():
    engine = make_engine()
    sprite = engine.project.sprites[0]
    engine.green_flag()
    for _ in range(5):
        engine.tick()
    assert sprite.x > 0

    engine.green_flag()
    assert (sprite.x, sprite.y) == (0, 0)
    engine.tick()
    assert sprite.x == 4  # the flag script starts over: one move of 4 steps


def test_stop_freezes_position_but_keeps_painting():
    engine = make_engine()
    sprite = engine.project.sprites[0]
    engine.green_flag()
    for _ in range(10):
        engine.tick()
    frozen = sprite.x
    assert frozen != 0

    engine.stop()
    frames = [engine.tick() for _ in range(10)]
    assert sprite.x == frozen
    assert all(len(frame) == PANEL_BYTES for frame in frames)
    assert len(set(frames)) == 1


def test_edge_touching_turns_the_sprite_around():
    engine = make_engine()
    sprite = engine.project.sprites[0]
    engine.green_flag()
    for _ in range(9):
        engine.tick()
    assert (sprite.x, sprite.direction) == (36, -90)


def test_repeat_runs_its_body_once_per_tick(tmp_path):
    blocks = {
        "hat": HAT | {"next": "loop"},
        "loop": block(
            "control_repeat",
            parent="hat",
            inputs={"TIMES": [1, [4, "3"]], "SUBSTACK": [2, "move"]},
        ),
        "move": block("motion_movesteps", parent="loop", inputs={"STEPS": [1, [4, "10"]]}),
    }
    engine = project_from_blocks(tmp_path, blocks)
    sprite = engine.project.sprites[0]
    engine.green_flag()
    engine.tick()
    assert sprite.x == 10
    engine.tick()
    engine.tick()
    assert sprite.x == 30
    for _ in range(5):
        engine.tick()
    assert sprite.x == 30


def test_wait_pauses_its_thread(tmp_path):
    blocks = {
        "hat": HAT | {"next": "pause"},
        "pause": block("control_wait", next="move", parent="hat", inputs={"DURATION": [1, [4, "0.5"]]}),
        "move": block("motion_movesteps", parent="pause", inputs={"STEPS": [1, [4, "10"]]}),
    }
    engine = project_from_blocks(tmp_path, blocks)
    sprite = engine.project.sprites[0]
    engine.green_flag()
    for _ in range(5):
        engine.tick()
    assert sprite.x == 0
    for _ in range(25):
        engine.tick()
    assert sprite.x == 10


def test_if_else_takes_the_branch_its_condition_picks(tmp_path):
    blocks = {
        "hat": HAT | {"next": "branch"},
        "branch": block(
            "control_if_else",
            parent="hat",
            inputs={"CONDITION": [2, "less"], "SUBSTACK": [2, "up"], "SUBSTACK2": [2, "down"]},
        ),
        "less": block(
            "operator_lt",
            parent="branch",
            inputs={"OPERAND1": [1, [10, "1"]], "OPERAND2": [1, [10, "2"]]},
        ),
        "up": block("motion_movesteps", parent="branch", inputs={"STEPS": [1, [4, "10"]]}),
        "down": block("motion_movesteps", parent="branch", inputs={"STEPS": [1, [4, "-10"]]}),
    }
    engine = project_from_blocks(tmp_path, blocks)
    sprite = engine.project.sprites[0]
    engine.green_flag()
    engine.tick()
    assert sprite.x == 10


def test_a_landed_dart_clicks_the_sprite_and_broadcasts(tmp_path):
    blocks = {
        "click": block("event_whenthisspriteclicked", next="clicked", top=True),
        "clicked": block(
            "data_changevariableby", parent="click",
            fields={"VARIABLE": ["clicks", "clicks"]}, inputs={"VALUE": [1, [4, "1"]]},
        ),
        "receive": block(
            "event_whenbroadcastreceived",
            fields={"BROADCAST_OPTION": ["dart", "bmsg"]},
            next="score",
            top=True,
        ),
        "score": block(
            "data_changevariableby",
            parent="receive",
            fields={"VARIABLE": ["score", "score"]},
            inputs={"VALUE": [1, [4, "1"]]},
        ),
    }
    engine = project_from_blocks(tmp_path, blocks, costume=True, variables={"clicks": ["clicks", 0]})

    sprite = engine.project.sprites[0]

    engine.green_flag()  # inputs are inert until a run begins
    engine.inputs.pointer = (sprite.x, sprite.y)
    engine.inputs.mouse_down = True
    engine.tick()
    engine.inputs.mouse_down = False
    engine.tick()
    assert engine.project.stage.variables["score"][1] == 1

    engine.tick()
    assert engine.project.stage.variables["score"][1] == 1  # one click only
    assert sprite.variables["clicks"][1] == 1

    engine.inputs.pointer = (100.0, 100.0)
    engine.inputs.mouse_down = True
    engine.tick()
    assert engine.project.stage.variables["score"][1] == 2
    assert sprite.variables["clicks"][1] == 1, "an off-sprite dart still broadcasts"


def test_click_broadcast_moves_the_receiver_on_the_same_tick(tmp_path):
    engine = project_from_blocks(tmp_path, {
        "click": block("event_whenthisspriteclicked", next="send", top=True),
        "send": block("event_broadcast", parent="click", inputs={"BROADCAST_INPUT": [1, [11, "start", "start"]]}),
        "receive": block("event_whenbroadcastreceived", next="move", top=True,
                         fields={"BROADCAST_OPTION": ["start", "start"]}),
        "move": block("motion_movesteps", parent="receive", inputs={"STEPS": [1, [4, "10"]]}),
    }, costume=True)
    sprite = engine.project.sprites[0]
    engine.green_flag()
    engine.inputs.pointer = (0, 0)
    engine.inputs.mouse_down = True
    engine.tick()
    assert sprite.x == 10
    engine.tick()
    assert sprite.x == 10


def test_broadcast_to_own_hat_restarts_on_the_next_tick(tmp_path):
    engine = project_from_blocks(tmp_path, {
        "flag": HAT | {"next": "start"},
        "start": block("event_broadcast", inputs={"BROADCAST_INPUT": [1, [11, "ping", "ping"]]}),
        "receive": block("event_whenbroadcastreceived", next="count", top=True,
                         fields={"BROADCAST_OPTION": ["ping", "ping"]}),
        "count": block("data_changevariableby", next="again", fields={"VARIABLE": ["hits", "hits"]},
                       inputs={"VALUE": [1, [4, "1"]]}),
        "again": block("event_broadcast", inputs={"BROADCAST_INPUT": [1, [11, "ping", "ping"]]}),
    }, variables={"hits": ["hits", 0]})
    sprite = engine.project.sprites[0]
    engine.green_flag()
    for expected in (1, 2, 3):
        engine.tick()
        assert sprite.variables["hits"][1] == expected


def test_hardware_darts_broadcast_on_adjacent_ticks(tmp_path):
    from pydartsnut_scratch.inputs import HardwareInputs

    class Device:
        def get_buttons(self):
            return {}

        def get_dart_hits(self):
            return [(0, 64, 48)]

    engine = project_from_blocks(tmp_path, {
        "dart": hat("event_whenbroadcastreceived", "fired", fields={"BROADCAST_OPTION": ["dart", "dart"]}),
        **MARK_ALIVE,
    }, variables={"fired": ["fired", 0]})
    engine.inputs = HardwareInputs(Device())
    engine.green_flag()
    for _ in range(2):
        engine.inputs.poll()
        engine.tick()
    assert engine.project.sprites[0].variables["fired"][1] == 2


@pytest.mark.parametrize(("extensions", "opcode"), [
    ((), "control_deleteallclones"),
    (("music",), "music_playDrumForBeats"),
    (("text2speech",), "text2speech_speakAndWait"),
    (("videoSensing",), "videoSensing_videoToggle"),
])
def test_unsupported_opcode_logs_once_and_keeps_running(tmp_path, caplog, extensions, opcode):
    blocks = {
        "hat": HAT | {"next": "weird"},
        "weird": block(opcode, next="move", parent="hat"),
        "move": block("motion_movesteps", parent="weird", inputs={"STEPS": [1, [4, "5"]]}),
    }
    engine = project_from_blocks(tmp_path, blocks, extensions=extensions)

    caplog.set_level(logging.WARNING)
    engine.green_flag()
    for _ in range(3):
        engine.tick()

    messages = [record.getMessage() for record in caplog.records]
    assert messages == [f"unsupported opcode {opcode} on Tester"]
    assert engine.project.sprites[0].x == 5  # the rest of the script still ran


def test_say_for_secs_clears_its_balloon_when_the_wait_ends(tmp_path):
    blocks = {
        "hat": HAT | {"next": "speak"},
        "speak": block(
            "looks_sayforsecs",
            parent="hat",
            inputs={"MESSAGE": [1, [10, "hello"]], "SECS": [1, [4, "0.5"]]},
        ),
    }
    engine = project_from_blocks(tmp_path, blocks)
    sprite = engine.project.sprites[0]
    engine.green_flag()
    engine.tick()
    assert sprite.bubble == "hello"
    for _ in range(5):
        engine.tick()
    assert sprite.bubble == "hello", "the balloon must stay up while the thread sleeps"
    for _ in range(25):
        engine.tick()
    assert sprite.bubble == "", "the balloon must be cleared when the wait ends"


@pytest.mark.parametrize("size, landing", [((128, 160), (54, 70)), ((64, 32), (22, 6))])
def test_if_on_edge_bounce_turns_back_and_stays_inside(tmp_path, size, landing):
    blocks = {
        "hat": HAT | {"next": "bounce"},
        "bounce": block("motion_ifonedgebounce", parent="hat"),
    }
    engine = project_from_blocks(tmp_path, blocks, costume=True, size=size)
    sprite = engine.project.sprites[0]
    engine.green_flag()  # restores the snapshot, so move the sprite afterwards
    sprite.direction = 90.0
    sprite.x, sprite.y = 63, 79
    engine.tick()
    assert sprite.direction == -90.0
    assert (sprite.x, sprite.y) == pytest.approx(landing)


def test_if_on_edge_bounce_leaves_a_sprite_away_from_the_edge_alone(tmp_path):
    blocks = {
        "hat": HAT | {"next": "bounce"},
        "bounce": block("motion_ifonedgebounce", parent="hat"),
    }
    engine = project_from_blocks(tmp_path, blocks, costume=True)
    sprite = engine.project.sprites[0]
    engine.green_flag()
    sprite.direction = 45.0
    sprite.x = 10.0
    engine.tick()
    assert (sprite.x, sprite.direction) == (10.0, 45.0)


def test_glide_lands_where_it_says_and_resumes_afterwards(tmp_path):
    blocks = {
        "hat": HAT | {"next": "glide"},
        "glide": block(
            "motion_glidesecstoxy",
            next="mark",
            parent="hat",
            inputs={"SECS": [1, [4, "0.5"]], "X": [1, [4, "200"]], "Y": [1, [4, "40"]]},
        ),
        "mark": block("data_setvariableto", parent="glide",
                      inputs={"VALUE": [1, [10, "done"]]},
                      fields={"VARIABLE": ["score", "score"]}),
    }
    engine = project_from_blocks(tmp_path, blocks)
    sprite = engine.project.sprites[0]
    engine.green_flag()
    engine.tick()
    engine.tick()
    assert 0.0 < sprite.x < 200.0, "a glide moves part of the way, not all at once"
    for _ in range(40):
        engine.tick()
    assert (sprite.x, sprite.y) == (200.0, 40.0)
    assert engine.project.stage.variables["score"][1] == "done", "the thread resumed after the glide"


def test_point_towards_measures_clockwise_from_up(tmp_path):
    blocks = {
        "hat": HAT | {"next": "aim"},
        "aim": block("motion_pointtowards", parent="hat", inputs={"TOWARDS": [1, [10, "_mouse_"]]}),
    }
    engine = project_from_blocks(tmp_path, blocks)
    sprite = engine.project.sprites[0]
    engine.inputs.pointer = (100.0, 0.0)  # straight to the sprite's right
    engine.green_flag()
    engine.tick()
    assert sprite.direction == 90.0


def test_position_setters_and_changers_agree(tmp_path):
    blocks = {
        "hat": HAT | {"next": "move_x"},
        "move_x": block("motion_changexby", next="set_y", parent="hat", inputs={"DX": [1, [4, "15"]]}),
        "set_y": block("motion_sety", parent="move_x", inputs={"Y": [1, [4, "-30"]]}),
    }
    engine = project_from_blocks(tmp_path, blocks)
    sprite = engine.project.sprites[0]
    engine.green_flag()
    engine.tick()
    engine.tick()
    assert (sprite.x, sprite.y) == (15.0, -30.0)


def test_effects_compose_and_clear(tmp_path):
    blocks = {
        "hat": HAT | {"next": "colour"},
        "colour": block("looks_seteffectto", next="twice", parent="hat",
                        inputs={"VALUE": [1, [4, "30"]]}, fields={"EFFECT": ["color", None]}),
        "twice": block("looks_changeeffectby", next="ghost", parent="colour",
                       inputs={"VALUE": [1, [4, "90"]]}, fields={"EFFECT": ["color", None]}),
        "ghost": block("looks_seteffectto", next="clear", parent="twice",
                       inputs={"VALUE": [1, [4, "50"]]}, fields={"EFFECT": ["ghost", None]}),
        "clear": block("looks_cleargraphiceffects", parent="ghost"),
    }
    engine = project_from_blocks(tmp_path, blocks)
    sprite = engine.project.sprites[0]
    engine.green_flag()
    engine.tick()
    engine.tick()
    assert sprite.effects == {}, "clearing removes every effect at once"
    assert sprite.effects.get("ghost", 0) == 0


def test_change_effect_accumulates_and_clamps(tmp_path):
    blocks = {
        "hat": HAT | {"next": "more"},
        "more": block("looks_changeeffectby", next="more_again", parent="hat",
                      inputs={"VALUE": [1, [4, "90"]]}, fields={"EFFECT": ["brightness", None]}),
        "more_again": block("looks_changeeffectby", parent="more",
                            inputs={"VALUE": [1, [4, "90"]]}, fields={"EFFECT": ["brightness", None]}),
    }
    engine = project_from_blocks(tmp_path, blocks)
    engine.green_flag()
    engine.tick()
    engine.tick()
    assert engine.project.sprites[0].effects["brightness"] == 100.0


def test_size_and_visibility_reporters_track_their_blocks(tmp_path):
    blocks = {
        "hat": HAT | {"next": "bigger"},
        "bigger": block("looks_changesizeby", next="hide", parent="hat",
                        inputs={"CHANGE": [1, [4, "40"]]}),
        "hide": block("looks_hide", parent="bigger"),
    }
    engine = project_from_blocks(tmp_path, blocks)
    sprite = engine.project.sprites[0]
    engine.green_flag()
    engine.tick()
    engine.tick()
    assert sprite.size == 140.0
    assert sprite.visible is False


def test_layer_blocks_reorder_the_draw_list(tmp_path):
    from pydartsnut_scratch.project import Target

    cases = [
        ("looks_goforwardbackwardlayers", {"NUM": [1, [4, "1"]]}, {}, ["B", "A"]),
        (
            "looks_goforwardbackwardlayers",
            {"NUM": [1, [4, "1"]]},
            {"FORWARD_BACKWARD": ["backward", None]},
            ["A", "B"],
        ),
        (
            "looks_goforwardbackwardlayers",
            {"NUM": [1, [4, "9"]]},
            {"FORWARD_BACKWARD": ["backward", None]},
            ["A", "B"],
        ),
        ("looks_gotofrontback", {}, {"FRONT_BACK": ["back", None]}, ["A", "B"]),
        ("looks_gotofrontback", {}, {"FRONT_BACK": ["front", None]}, ["B", "A"]),
    ]
    for index, (opcode, inputs, fields, expected) in enumerate(cases):
        blocks = {"hat": HAT | {"next": "move"},
                  "move": block(opcode, parent="hat", inputs=inputs, fields=fields)}
        path = tmp_path / str(index)
        path.mkdir()
        engine = project_from_blocks(path, blocks, name="A")
        engine.project.sprites.append(Target("B", layer_order=2))
        engine.green_flag()
        engine.tick()
        engine.tick()
        assert [sprite.name for sprite in engine.project.sprites] == expected, opcode


def _two_backdrops(engine) -> None:
    from pydartsnut_scratch.costume import load_costume

    entry = {"md5ext": "ball.svg", "rotationCenterX": 10, "rotationCenterY": 10}
    engine.project.stage.costumes = [
        load_costume({"name": name, **entry}, {"ball.svg": BALL_SVG})
        for name in ("day", "night")
    ]


def _backdrop_hat(stage, body: dict) -> None:
    stage.blocks = {
        "when": {
            "opcode": "event_whenbackdropswitchesto",
            "next": next(iter(body)),
            "parent": None,
            "inputs": {},
            "fields": {"BACKDROP": ["night", None]},
            "shadow": False,
            "topLevel": True,
            "x": 0,
            "y": 0,
        },
        **body,
    }


MARK = {
    "mark": block("data_setvariableto",
                  inputs={"VALUE": [1, [10, "night"]]},
                  fields={"VARIABLE": ["score", "score"]}),
}


def test_backdrop_switch_moves_the_stage_and_fires_its_hat(tmp_path):
    blocks = {
        "hat": HAT | {"next": "swap"},
        "swap": block("looks_switchbackdropto", parent="hat",
                      inputs={"BACKDROP": [1, [10, "night"]]}),
    }
    engine = project_from_blocks(tmp_path, blocks)
    _two_backdrops(engine)
    stage = engine.project.stage
    _backdrop_hat(stage, MARK)
    engine.green_flag()
    for _ in range(3):
        engine.tick()
    assert stage.costume.name == "night"
    assert engine.backdrop_generation == 1
    assert stage.variables["score"][1] == "night", "the backdrop hat ran"


def test_switch_backdrop_and_wait_holds_until_its_hat_finishes(tmp_path):
    blocks = {
        "hat": HAT | {"next": "swap"},
        "swap": block("looks_switchbackdroptoandwait", next="after", parent="hat",
                      inputs={"BACKDROP": [1, [10, "night"]]}),
        "after": block("data_setvariableto", parent="swap",
                       inputs={"VALUE": [1, [10, "after"]]},
                       fields={"VARIABLE": ["after", "after"]}),
    }
    engine = project_from_blocks(tmp_path, blocks, variables={"after": ["after", 0]})
    sprite = engine.project.sprites[0]
    _two_backdrops(engine)
    stage = engine.project.stage
    _backdrop_hat(stage, {
        "snooze": block("control_wait", next="mark",
                        inputs={"DURATION": [1, [4, "0.5"]]}),
        **MARK,
    })
    engine.green_flag()
    for _ in range(4):
        engine.tick()
    assert stage.costume.name == "night"
    assert stage.variables["score"][1] == 0, "the hat is still asleep"
    assert sprite.variables["after"][1] == 0, "and wait is holding"
    for _ in range(25):
        engine.tick()
    assert stage.variables["score"][1] == "night", "the hat finished"
    assert sprite.variables["after"][1] == "after", "and wait released"


def test_repeat_until_stops_on_its_condition(tmp_path):
    blocks = {
        "hat": HAT | {"next": "loop"},
        "loop": block("control_repeat_until", next="after", parent="hat",
                      inputs={"CONDITION": [2, "enough"]}),
        "bump": block("data_changevariableby", parent="loop",
                      inputs={"VALUE": [1, [4, "1"]]},
                      fields={"VARIABLE": ["count", "count"]}),
    }
    blocks["loop"]["inputs"]["SUBSTACK"] = [2, "bump"]
    blocks["enough"] = block("operator_gt", parent="loop",
                             inputs={"OPERAND1": [3, [12, "count", "count"], [4, "0"]],
                                     "OPERAND2": [1, [4, "3"]]})
    engine = project_from_blocks(
        tmp_path, blocks, variables={"count": ["count", 0], "done": ["done", 0]}
    )
    engine.green_flag()
    for _ in range(10):
        engine.tick()
    sprite = engine.project.sprites[0]
    assert sprite.variables["count"][1] != 0, "the body ran at least once"
    assert sprite.variables["count"][1] == 4, "the body ran until the condition held"


def test_clones_inherit_state_run_their_own_hats_and_die_on_stop(tmp_path):
    blocks = {
        "hat": HAT | {"next": "clone"},
        "clone": block("control_create_clone_of", parent="hat",
                       inputs={"CLONE_OPTION": [1, [11, "_myself_"]]}),
    }
    engine = project_from_blocks(tmp_path, blocks)
    sprite = engine.project.sprites[0]
    sprite.blocks["as_clone"] = block("data_changevariableby", top=True,
                                      inputs={"VALUE": [1, [4, "1"]]},
                                      fields={"VARIABLE": ["hits", "hits"]})
    sprite.blocks["as_clone"]["opcode"] = "data_changevariableby"
    sprite.blocks["cloned"] = {
        **block("control_start_as_clone", top=True),
        "opcode": "control_start_as_clone",
        "next": "as_clone",
    }
    engine.green_flag()
    sprite.variables["hits"] = ["hits", 0]
    sprite.x = 42.0
    for _ in range(4):
        engine.tick()
    assert len(engine.project.sprites) == 2, "the clone exists"
    clone = engine.project.sprites[1]
    assert clone.is_clone and clone.x == 42.0
    assert clone.variables["hits"] is not sprite.variables["hits"], "variables are per clone"
    assert clone.variables["hits"][1] == 1, "the clone's own hat ran"
    engine.stop()
    assert [s.name for s in engine.project.sprites] == ["Tester"], "stop clears the clones"


def test_clones_stop_at_the_limit(tmp_path):
    engine = project_from_blocks(tmp_path, {})
    sprite = engine.project.sprites[0]
    assert all(engine.project.spawn_clone(sprite) is not None for _ in range(300))
    assert engine.project.spawn_clone(sprite) is None, "the 301st clone is refused"


def test_stop_this_script_ends_only_the_running_one(tmp_path):
    blocks = {
        "hat": HAT | {"next": "die"},
        "die": block("control_stop", parent="hat", fields={"STOP_OPTION": ["this script", None]}),
    }
    engine = project_from_blocks(tmp_path, blocks)
    engine.green_flag()
    engine.tick()
    engine.tick()
    assert engine.threads == []
    assert engine.stopped is False, "a script stopping is not the project stopping"


def test_counter_blocks_keep_a_running_total(tmp_path):
    blocks = {
        "hat": HAT | {"next": "incr"},
        "incr": block("control_incr_counter", next="incr_2", parent="hat"),
        "incr_2": block("control_incr_counter", parent="incr"),
    }
    engine = project_from_blocks(tmp_path, blocks)
    engine.green_flag()
    engine.tick()
    engine.tick()
    assert engine.counter == 2


def test_while_repeats_while_the_condition_holds(tmp_path):
    blocks = {
        "hat": HAT | {"next": "loop"},
        "loop": block("control_while", parent="hat",
                      inputs={"CONDITION": [2, "keep"], "SUBSTACK": [2, "bump"]}),
        "bump": block("data_changevariableby", parent="loop",
                      inputs={"VALUE": [1, [4, "1"]]},
                      fields={"VARIABLE": ["count", "count"]}),
        "keep": block("operator_lt", parent="loop",
                      inputs={"OPERAND1": [3, [12, "count", "count"], [4, "0"]],
                              "OPERAND2": [1, [4, "3"]]}),
    }
    engine = project_from_blocks(tmp_path, blocks, variables={"count": ["count", 0]})
    engine.green_flag()
    for _ in range(12):
        engine.tick()
    assert engine.project.sprites[0].variables["count"][1] == 3


def test_for_each_counts_its_variable_up_to_the_limit(tmp_path):
    blocks = {
        "hat": HAT | {"next": "each"},
        "each": block("control_for_each", parent="hat",
                      inputs={"VALUE": [1, [4, "3"]]},
                      fields={"VARIABLE": ["i", "i"]}),
    }
    engine = project_from_blocks(tmp_path, blocks, variables={"i": ["i", 0]})
    engine.green_flag()
    for _ in range(6):
        engine.tick()
    assert engine.project.sprites[0].variables["i"][1] in (3, 4)


def test_all_at_once_runs_its_body_within_one_tick(tmp_path):
    blocks = {
        "hat": HAT | {"next": "quick"},
        "quick": block("control_all_at_once", parent="hat",
                       inputs={"SUBSTACK": [2, "loop"]}),
        "loop": block("control_repeat", next=None, parent="quick",
                      inputs={"TIMES": [1, [4, "50"]], "SUBSTACK": [2, "bump"]}),
        "bump": block("data_changevariableby", parent="loop",
                      inputs={"VALUE": [1, [4, "1"]]},
                      fields={"VARIABLE": ["count", "count"]}),
    }
    engine = project_from_blocks(tmp_path, blocks, variables={"count": ["count", 0]})
    engine.green_flag()
    engine.tick()
    engine.tick()
    assert engine.project.sprites[0].variables["count"][1] == 50, "50 iterations in one tick"


def test_stop_all_ends_every_thread_in_the_project(tmp_path):
    blocks = {
        "hat": HAT | {"next": "die"},
        "die": block("control_stop", parent="hat", fields={"STOP_OPTION": ["all", None]}),
    }
    engine = project_from_blocks(tmp_path, blocks)
    engine.green_flag()
    engine.tick()
    engine.tick()
    assert engine.stopped is True
    assert engine.threads == []


def test_stop_other_scripts_spares_the_running_one(tmp_path):
    blocks = {
        "hat": HAT | {"next": "kill"},
        "kill": block("control_stop", next="alive", parent="hat",
                      fields={"STOP_OPTION": ["other scripts in sprite", None]}),
        "alive": block("data_setvariableto", parent="kill",
                       inputs={"VALUE": [1, [4, "1"]]},
                       fields={"VARIABLE": ["alive", "alive"]}),
        "other": HAT | {"next": "slain"},
        "slain": block("data_setvariableto", parent="other",
                       inputs={"VALUE": [1, [4, "1"]]},
                       fields={"VARIABLE": ["slain", "slain"]}),
    }
    engine = project_from_blocks(
        tmp_path, blocks, variables={"alive": ["alive", 0], "slain": ["slain", 0]}
    )
    engine.green_flag()
    for _ in range(60):
        engine.tick()
    sprite = engine.project.sprites[0]
    assert str(sprite.variables["alive"][1]) == "1", "the caller kept running"
    assert str(sprite.variables["slain"][1]) == "0", "the other script was stopped"


def test_list_blocks_keep_their_1_based_positions(tmp_path):
    fields = {"LIST": ["items", "items"]}

    def item(value, index=None):
        inputs = {"ITEM": [1, [10, value]]}
        if index is not None:
            inputs["INDEX"] = [1, [7, index]]
        return inputs

    blocks = {
        "hat": HAT | {"next": "add_a"},
        "add_a": block("data_addtolist", next="add_c", parent="hat",
                       inputs=item("a"), fields=fields),
        "add_c": block("data_addtolist", next="insert_b", parent="add_a",
                       inputs=item("c"), fields=fields),
        "insert_b": block("data_insertatlist", next="replace_last", parent="add_c",
                          inputs=item("b", "2"), fields=fields),
        "replace_last": block("data_replaceitemoflist", parent="insert_b",
                              inputs=item("B", "last"), fields=fields),
    }
    engine = project_from_blocks(tmp_path, blocks)
    engine.project.sprites[0].lists["items"] = ["items", []]
    engine.green_flag()
    engine.tick()
    engine.tick()
    assert engine.project.sprites[0].lists["items"][1] == ["a", "b", "B"]


def test_list_reporters_read_items_length_and_membership(tmp_path):
    from pydartsnut_scratch.blocks import (
        itemnumoflist,
        itemoflist,
        lengthoflist,
        listcontainsitem,
        listcontents,
    )

    engine = project_from_blocks(tmp_path, {})
    target = engine.project.sprites[0]
    target.lists["items"] = ["items", ["alpha", "beta", "gamma"]]
    fields = {"LIST": ["items", "items"]}

    def read(handler, **inputs):
        return handler(engine, target, {"fields": fields, "inputs": inputs})

    assert read(itemoflist, INDEX=[1, [7, "2"]]) == "beta"
    assert read(itemoflist, INDEX=[1, [7, "last"]]) == "gamma"
    assert read(itemoflist, INDEX=[1, [7, "9"]]) == "gamma", "an out-of-range index clamps"
    assert read(itemnumoflist, ITEM=[1, [10, "gamma"]]) == 3
    assert read(itemnumoflist, ITEM=[1, [10, "nope"]]) == 0
    assert read(lengthoflist) == 3
    assert read(listcontainsitem, ITEM=[1, [10, "beta"]]) is True
    assert read(listcontainsitem, ITEM=[1, [10, "delta"]]) is False
    assert read(listcontents) == "alpha beta gamma"


def test_delete_removes_one_item_or_the_whole_list(tmp_path):
    engine = project_from_blocks(tmp_path, {})
    target = engine.project.sprites[0]
    target.lists["items"] = ["items", ["a", "b", "c"]]
    from pydartsnut_scratch.blocks import deletealloflist, deleteoflist
    from pydartsnut_scratch.runtime import Thread

    thread = Thread(engine, target, None)
    block_def = {"fields": {"LIST": ["items", "items"]},
                 "inputs": {"INDEX": [1, [7, "1"]]}}
    deleteoflist(engine, thread, None, block_def)
    assert target.lists["items"][1] == ["b", "c"]
    deletealloflist(engine, thread, None, block_def)
    assert target.lists["items"][1] == []


def reporters(engine):
    from pydartsnut_scratch import blocks

    return blocks.REPORTERS


def read(engine, opcode, target=None, **inputs):
    from pydartsnut_scratch import blocks

    target = target or engine.project.sprites[0]
    return blocks.REPORTERS[opcode](engine, target, {"inputs": inputs, "fields": {}})


def test_string_operators_match_scratch(tmp_path):
    engine = project_from_blocks(tmp_path, {})
    literal = lambda text: [1, [10, text]]
    assert read(engine, "operator_join", STRING1=literal("ab"), STRING2=literal("cd")) == "abcd"
    assert read(engine, "operator_length", STRING=literal("hello")) == 5
    assert read(engine, "operator_letter_of", STRING=literal("abc"), LETTER=literal("2")) == "b"
    assert read(engine, "operator_letter_of", STRING=literal("abc"), LETTER=literal("9")) == ""
    assert read(engine, "operator_contains", STRING1=literal("Hello"), STRING2=literal("ell")) is True
    assert read(engine, "operator_contains", STRING1=literal("Hello"), STRING2=literal("zz")) is False


def test_math_operators_follow_scratch(tmp_path):
    from pydartsnut_scratch import blocks

    engine = project_from_blocks(tmp_path, {})
    target = engine.project.sprites[0]

    def math(operation, number):
        return blocks.REPORTERS["operator_mathop"](
            engine,
            target,
            {"inputs": {"NUM": [1, [4, number]]}, "fields": {"OPERATOR": [operation, None]}},
        )

    assert math("abs", "-3") == 3
    assert math("floor", "1.9") == 1
    assert math("ceiling", "1.1") == 2
    assert math("sqrt", "16") == 4
    assert math("sin", "90") == 1
    assert math("cos", "0") == 1
    assert math("ln", "1") == 0
    assert math("10 ^", "2") == 100


def test_timer_counts_from_the_flag_and_resets(tmp_path):
    engine = project_from_blocks(tmp_path, {})
    engine.green_flag()
    for _ in range(30):
        engine.tick()
    assert abs(engine.timer() - 1.0) < 0.05
    engine.timer_origin = engine.time
    assert engine.timer() == 0


def test_distance_and_sensing_of_read_the_other_target(tmp_path):
    engine = project_from_blocks(tmp_path, {
        "distance": block("sensing_distanceto", inputs={"DISTANCETOMENU": [1, "menu"]}),
        "menu": block("sensing_distancetomenu", fields={"DISTANCETOMENU": ["Beacon", None]}),
        "pointer-distance": block("sensing_distanceto", inputs={"DISTANCETOMENU": [1, "pointer-menu"]}),
        "pointer-menu": block("sensing_distancetomenu", fields={"DISTANCETOMENU": ["_mouse_", None]}),
    })
    sprite = engine.project.sprites[0]
    sprite.x, sprite.y = 3.0, 4.0
    engine.project.stage.current_costume = 1
    engine.project.sprites.append(Target("Beacon", x=6, y=8))
    assert engine.evaluate(sprite, "distance") == 5.0
    engine.inputs.pointer = (-3, -4)
    assert engine.evaluate(sprite, "pointer-distance") == 10.0
    from pydartsnut_scratch import blocks

    stage = engine.project.stage
    of = lambda prop, obj="_stage_": blocks.REPORTERS["sensing_of"](
        engine,
        sprite,
        {"inputs": {"OBJECT": [1, [11, obj]]}, "fields": {"PROPERTY": [prop, None]}},
    )
    assert of("backdrop #") == 2
    assert of("x position", "Tester") == 3.0
    assert of("y position", "Tester") == 4.0
    assert of("size", "Tester") == 100.0


@pytest.mark.parametrize("size, point", [((128, 160), (48, -68)), ((64, 32), (20, -8))])
def test_colour_sensing_samples_the_rendered_frame(tmp_path, size, point):
    engine = project_from_blocks(tmp_path, {}, costume=True, size=size)
    engine.green_flag()
    sprite = engine.project.sprites[0]
    sprite.x, sprite.y = point
    marker = Target("Marker", x=sprite.x + 5, y=sprite.y - 5, costumes=[
        Costume("red", _solid_image(skia.ColorRED), 1, (5, 5)),
    ])
    engine.project.sprites.insert(0, marker)

    def sample(opcode, **inputs):
        return blocks.REPORTERS[opcode](engine, sprite, {"inputs": inputs, "fields": {}})

    ball = [1, [9, "#3366cc"]]
    red = [1, [9, "#ff0000"]]
    assert sample("sensing_touchingcolor", COLOR=red) is True
    assert sample("sensing_touchingcolor", COLOR=ball) is False
    assert sample("sensing_coloristouchingcolor", COLOR=ball, COLOR2=red) is True
    assert sample("sensing_coloristouchingcolor", COLOR=red, COLOR2=ball) is False
    marker.x += 40
    assert sample("sensing_touchingcolor", COLOR=red) is False


def _solid_image(colour):
    surface = skia.Surface(10, 10)
    surface.getCanvas().clear(colour)
    return surface.makeImageSnapshot()


def test_ask_shows_the_question_without_blocking(tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    blocks = {
        "hat": HAT | {"next": "ask"},
        "ask": block("sensing_askandwait", next="after", parent="hat",
                     inputs={"QUESTION": [1, [10, "name?"]]}),
        "after": block("data_setvariableto", parent="ask",
                       inputs={"VALUE": [1, [10, "ran"]]},
                       fields={"VARIABLE": ["done", "done"]}),
    }
    engine = project_from_blocks(tmp_path, blocks, variables={"done": ["done", 0]})
    engine.green_flag()
    engine.tick()
    engine.tick()
    sprite = engine.project.sprites[0]
    assert engine.question == "name?"
    assert sprite.variables["done"][1] == "ran", "the script ran on"
    assert any("no keyboard" in record.getMessage() for record in caplog.records)


def test_pen_down_leaves_a_mark_the_backdrop_does_not_cover(tmp_path):
    blocks = {
        "hat": HAT | {"next": "down"},
        "down": block("pen_penDown", next="wait", parent="hat"),
        "wait": block("control_wait", next="go", inputs={"DURATION": [1, [4, "0.03"]]}),
        "go": block("motion_setx", parent="wait", inputs={"X": [1, [4, "100"]]}),
    }
    engine = project_from_blocks(tmp_path, blocks)
    engine.green_flag()
    engine.tick()
    engine.tick()
    engine.tick()
    frame = engine.tick()
    assert any(frame[(79 * 128 + 64) * 3:(79 * 128 + 128) * 3]), "the line reached the edge"
    assert frame[(78 * 128 + 89) * 3:(78 * 128 + 90) * 3] == bytes(3)


@pytest.mark.parametrize("opcode", ["motion_goto", "motion_glideto"])
def test_random_motion_lands_inside_the_native_widget(tmp_path, opcode):
    engine = project_from_blocks(tmp_path, {
        "flag": HAT | {"next": "random"},
        "random": block(opcode, inputs={"TO": [1, [10, "_random_"]], "SECS": [1, [4, "0.1"]]}),
    }, size=(64, 32))
    sprite = engine.project.sprites[0]
    sprite.x, sprite.y = 200, -200
    sprite.save_state()
    engine.green_flag()
    for _ in range(10):
        engine.tick()
    assert -32 <= sprite.x <= 31
    assert -15 <= sprite.y <= 16


def test_green_flag_resets_pen_style_and_pixels(tmp_path):
    engine = project_from_blocks(tmp_path, {
        "flag": HAT | {"next": "dot"},
        "dot": block("pen_penDown", next="wait"),
        "wait": block("control_wait", next="up", inputs={"DURATION": [1, [4, "0.05"]]}),
        "up": block("pen_penUp", next="style"),
        "style": block("pen_setPenSizeTo", next="ink", inputs={"SIZE": [1, [4, "10"]]}),
        "ink": block("pen_setPenColorToColor", inputs={"COLOR": [1, [9, "#ff0000"]]}),
    }, size=(64, 32))
    engine.green_flag()
    first = engine.tick()
    assert any(first[2::3]) and not any(first[0::3]), "the first mark is blue"
    for _ in range(5):
        engine.tick()
    engine.green_flag()
    assert engine.tick() == first, "the next run draws the same mark with the default ink and size"


def test_pen_colour_follows_hue_and_shade(tmp_path):
    engine = project_from_blocks(tmp_path, {})
    engine.pen_hue = 0.0  # red
    engine.pen_saturation = 100.0
    engine.pen_brightness = 100.0
    assert engine.pen_colour() == (255, 0, 0)
    engine.pen_shade = 0.0
    assert engine.pen_colour() == (0, 0, 0), "shade 0 is black"


def test_stamp_and_dot_use_native_coordinates(tmp_path):
    blocks = {
        "hat": HAT | {"next": "stamp"},
        "stamp": block("pen_stamp", next="move", parent="hat"),
        "move": block("motion_setx", next="size", inputs={"X": [1, [4, "14"]]}),
        "size": block("pen_setPenSizeTo", next="dot", inputs={"SIZE": [1, [4, "4"]]}),
        "dot": block("pen_penDown"),
    }
    engine = project_from_blocks(tmp_path, blocks, costume=True, size=(64, 32))
    engine.green_flag()
    sprite = engine.project.sprites[0]
    sprite.x, sprite.y = -10, -5
    engine.tick()
    # Hide the moving sprite to reveal only its old stamp and its new pen dot.
    sprite.visible = False
    frame = engine.tick()

    def pixel(x, y):
        offset = (y * 64 + x) * 3
        return frame[offset:offset + 3]

    assert pixel(12, 11) == pixel(31, 30) == bytes.fromhex("3366cc")
    assert pixel(32, 30) == bytes(3)
    assert pixel(46, 21) != bytes(3)
    assert pixel(49, 21) == bytes(3)


def test_sound_volume_and_effects_are_state(tmp_path, caplog):
    blocks = {
        "hat": HAT | {"next": "quiet"},
        "quiet": block("sound_setvolumeto", next="louder", parent="hat",
                       inputs={"VOLUME": [1, [4, "40"]]}),
        "louder": block("sound_changevolumeby", next="pitch", parent="quiet",
                        inputs={"VOLUME": [1, [4, "90"]]}),
        "pitch": block("sound_seteffectto", next="clear", parent="louder",
                       inputs={"VALUE": [1, [4, "50"]]},
                       fields={"EFFECT": ["pitch", None]}),
        "clear": block("sound_cleareffects", parent="pitch"),
        "volume": block("sound_volume"),
    }
    engine = project_from_blocks(tmp_path, blocks)
    engine.green_flag()
    target = engine.project.sprites[0]
    engine.tick()
    assert engine.evaluate(target, "volume") == 40.0
    engine.tick()
    assert engine.evaluate(target, "volume") == 100.0
    assert not any("no audio sink" in record.getMessage() for record in caplog.records)


def test_play_untildone_waits_for_the_sound_length(tmp_path, caplog):
    caplog.set_level(logging.WARNING)
    blocks = {
        "hat": HAT | {"next": "play"},
        "play": block("sound_playuntildone", next="after", parent="hat",
                      inputs={"SOUND_MENU": [1, [10, "beep"]]}),
        "after": block("data_setvariableto", parent="play",
                       inputs={"VALUE": [1, [4, "1"]]},
                       fields={"VARIABLE": ["done", "done"]}),
    }
    engine = project_from_blocks(
        tmp_path, blocks, variables={"done": ["done", 0]},
        sounds=[BEEP | {"sampleCount": 4000}],
    )
    engine.green_flag()
    for _ in range(5):
        engine.tick()
    assert str(engine.project.sprites[0].variables["done"][1]) == "0", "still playing"
    for _ in range(20):
        engine.tick()
    assert str(engine.project.sprites[0].variables["done"][1]) == "1"
    engine.green_flag()
    engine.step()
    assert sum("no audio sink" in record.getMessage() for record in caplog.records) == 1


BEEP = {"name": "beep", "md5ext": "beep.wav", "sampleCount": 2, "rate": 8000}
PCM = b"\x00\x10\x00\xf0"


def wav(pcm=PCM, width=2):
    asset = io.BytesIO()
    with wave.open(asset, "wb") as file:
        file.setparams((1, width, 8000, 0, "NONE", "not compressed"))
        file.writeframes(pcm)
    return asset.getvalue()


class RecordingAudioSink:
    def __init__(self):
        self.voices = []
        self.playing = set()
        self.closed = False

    def play(self, pcm, sample_rate, channels, **effects):
        handle = len(self.voices)
        self.voices.append((pcm, sample_rate, channels, effects))
        self.playing.add(handle)
        return handle

    def is_playing(self, handle):
        return handle in self.playing

    def set_effects(self, handle, **effects):
        self.voices[handle][3].update(effects)

    def stop_all(self):
        self.playing.clear()

    def close(self):
        self.stop_all()
        self.closed = True


def test_sound_wait_uses_its_sink_handle_while_other_sounds_overlap(tmp_path, caplog):
    sink = RecordingAudioSink()
    blocks = {
        "hat": HAT | {"next": "warp"},
        "warp": block("control_all_at_once", inputs={"SUBSTACK": [2, "start"]}),
        "start": block("sound_play", next="wait", inputs={"SOUND_MENU": [1, [10, "beep"]]}),
        "wait": block("sound_playuntildone", next="done", inputs={"SOUND_MENU": [1, [10, "beep"]]}),
        "done": block("data_setvariableto", inputs={"VALUE": [1, [4, "1"]]},
                      fields={"VARIABLE": ["done", "done"]}),
    }
    engine = project_from_blocks(tmp_path, blocks, variables={"done": ["done", 0]},
                                 sounds=[BEEP], sound_assets={"beep.wav": wav()}, audio_sink=lambda: sink)
    engine.green_flag()
    engine.step()
    assert sink.playing == {0, 1}
    assert sink.voices[0] == (PCM, 8000, 1, {"volume": 1.0, "pitch": 1.0, "pan": 0.0})
    engine.step(dt=2)
    variable = engine.project.sprites[0].variables["done"]
    assert variable[1] == 0
    sink.playing.remove(1)
    engine.step()
    assert str(variable[1]) == "1"
    assert sink.playing == {0}
    assert not any("no audio sink" in record.getMessage() for record in caplog.records)


def test_sound_effects_change_active_playback_and_reset(tmp_path):
    sink = RecordingAudioSink()
    blocks = {
        "hat": HAT | {"next": "start"},
        "start": block("sound_play", inputs={"SOUND_MENU": [1, [10, "beep"]]}),
        "mix": hat("event_whenbroadcastreceived", "volume", fields={"BROADCAST_OPTION": ["mix", None]}),
        "volume": block("sound_setvolumeto", next="pitch", inputs={"VOLUME": [1, [4, "40"]]}),
        "pitch": block("sound_seteffectto", next="pan", inputs={"VALUE": [1, [4, "900"]]},
                       fields={"EFFECT": ["PITCH", None]}),
        "pan": block("sound_changeeffectby", inputs={"VALUE": [1, [4, "-150"]]},
                     fields={"EFFECT": ["pan", None]}),
    }
    engine = project_from_blocks(tmp_path, blocks, sounds=[BEEP],
                                 sound_assets={"beep.wav": wav(b"\x00\xff", width=1)},
                                 audio_sink=lambda: sink)
    engine.green_flag()
    engine.step()
    engine.start_broadcast("mix")
    engine.step()
    assert sink.voices[0][3] == {"volume": 0.4, "pitch": 1.0, "pan": 0.0}
    engine.step()
    assert sink.voices[0] == (b"\x00\x80\x00\x7f", 8000, 1,
                               {"volume": 0.4, "pitch": 8.0, "pan": -1.0})
    engine.green_flag()
    assert not sink.playing
    engine.step()
    assert sink.voices[1][3] == {"volume": 0.4, "pitch": 1.0, "pan": 0.0}
    engine.stop()
    assert not sink.playing
    engine.close_audio()
    assert sink.closed


def test_sound_factory_stays_lazy_and_unavailable_audio_warns_once(tmp_path, caplog):
    opened = []

    def unavailable():
        opened.append(True)
        return None

    blocks = {
        "hat": HAT | {"next": "unavailable"},
        "unavailable": block("sound_play", inputs={"SOUND_MENU": [1, [10, "no such sound"]]}),
        "broadcast": hat("event_whenbroadcastreceived", "play", fields={"BROADCAST_OPTION": ["play", None]}),
        "play": block("sound_play", inputs={"SOUND_MENU": [1, [10, "beep"]]}),
    }
    engine = project_from_blocks(tmp_path, blocks, sounds=[BEEP], audio_sink=unavailable)
    engine.green_flag()
    engine.step()
    assert not opened
    assert not caplog.records
    for _ in range(2):
        engine.start_broadcast("play")
        engine.step()
    assert opened == [True]
    assert sum("no audio sink" in record.getMessage() for record in caplog.records) == 1


def test_stop_all_sounds_releases_a_wait_in_another_script(tmp_path):
    sink = RecordingAudioSink()
    blocks = {
        "hat": HAT | {"next": "wait"},
        "wait": block("sound_playuntildone", next="done", inputs={"SOUND_MENU": [1, [10, "beep"]]}),
        "done": block("data_setvariableto", inputs={"VALUE": [1, [4, "1"]]},
                      fields={"VARIABLE": ["done", "done"]}),
        "other": HAT | {"next": "stop"},
        "stop": block("sound_stopallsounds"),
    }
    engine = project_from_blocks(tmp_path, blocks, variables={"done": ["done", 0]},
                                 sounds=[BEEP | {"sampleCount": 800000}],
                                 sound_assets={"beep.wav": wav()}, audio_sink=lambda: sink)
    engine.green_flag()
    engine.step()
    assert not sink.playing
    engine.step()
    assert str(engine.project.sprites[0].variables["done"][1]) == "1"


@pytest.mark.parametrize("asset", [None, b"truncated WAV"])
def test_sound_never_reads_external_paths_and_skips_unusable_assets(tmp_path, caplog, asset):
    external = tmp_path / "external.wav"
    external.write_bytes(wav())
    sink = RecordingAudioSink()
    blocks = {
        "hat": HAT | {"next": "play"},
        "play": block("sound_playuntildone", next="done", inputs={"SOUND_MENU": [1, [10, "beep"]]}),
        "done": block("data_setvariableto", inputs={"VALUE": [1, [4, "1"]]},
                      fields={"VARIABLE": ["done", "done"]}),
    }
    name = str(external) if asset is None else "beep.wav"
    engine = project_from_blocks(tmp_path, blocks, variables={"done": ["done", 0]},
                                 sounds=[BEEP | {"md5ext": name, "sampleCount": 800000}],
                                 sound_assets=None if asset is None else {name: asset},
                                 audio_sink=lambda: sink)
    engine.green_flag()
    engine.step()
    assert not sink.voices
    assert str(engine.project.sprites[0].variables["done"][1]) == "1"
    assert any("unplayable" in record.getMessage() for record in caplog.records)


def hat(opcode, body, fields=None, inputs=None):
    return {
        "opcode": opcode,
        "next": body,
        "parent": None,
        "inputs": inputs or {},
        "fields": fields or {},
        "shadow": False,
        "topLevel": True,
        "x": 0,
        "y": 0,
    }


MARK_ALIVE = {
    "fired": block("data_changevariableby",
                   inputs={"VALUE": [1, [4, "1"]]},
                   fields={"VARIABLE": ["fired", "fired"]}),
}


def test_when_timer_greater_than_fires_once_per_crossing(tmp_path):
    blocks = {
        "hat": HAT | {"next": None},
        "when": hat("event_whengreaterthan", "fired",
                    fields={"WHENGREATERTHANMENU": ["timer", None]},
                    inputs={"VALUE": [1, [4, "0.1"]]}),
        **MARK_ALIVE,
    }
    engine = project_from_blocks(tmp_path, blocks, variables={"fired": ["fired", 0]})
    for _ in range(20):
        engine.tick()
    assert engine.project.sprites[0].variables["fired"][1] == 0, "idle condition hats must not run"
    engine.green_flag()
    for _ in range(20):
        engine.tick()
    assert float(engine.project.sprites[0].variables["fired"][1]) == 1
    for _ in range(20):
        engine.tick()
    assert float(engine.project.sprites[0].variables["fired"][1]) == 1, "no second crossing"
    engine.green_flag()
    engine.tick(0.2)
    assert engine.project.sprites[0].variables["fired"][1] == 1, "the flag resets the hat edge"


def test_when_stage_clicked_fires_on_a_click_inside_the_stage(tmp_path):
    blocks = {"hat": HAT | {"next": None}, "when": hat("event_whenstageclicked", "fired"), **MARK_ALIVE}
    engine = project_from_blocks(tmp_path, blocks, variables={"fired": ["fired", 0]})
    engine.green_flag()
    engine.tick()
    engine.inputs.pointer = (0.0, 0.0)
    engine.inputs.mouse_down = True
    engine.tick()
    engine.tick()
    assert float(engine.project.sprites[0].variables["fired"][1]) == 1


DOT_SVG = b'''<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="64" height="64">
  <rect x="0" y="0" width="8" height="8" fill="#3366cc"/>
</svg>'''


def two_dot_sprites(tmp_path, first, second):
    """Two 64x64 costumes whose only ink is an 8x8 square in one corner.

    Their bounding boxes overlap across a wide gap while the ink stays far
    apart, which is the case an axis-aligned box gets wrong.
    """
    project = {
        "targets": [
            {"isStage": True, "name": "Stage", "variables": {}, "blocks": {},
             "costumes": [], "currentCostume": 0, "layerOrder": 0},
            {"isStage": False, "name": "A", "variables": {}, "blocks": {},
             "costumes": [{"name": "dot", "md5ext": "dot.svg", "rotationCenterX": 32,
                           "rotationCenterY": 32}], "currentCostume": 0, "layerOrder": 1,
             "x": first, "y": 0, "visible": True, "size": 100, "direction": 90},
            {"isStage": False, "name": "B", "variables": {}, "blocks": {},
             "costumes": [{"name": "dot", "md5ext": "dot.svg", "rotationCenterX": 32,
                           "rotationCenterY": 32}], "currentCostume": 0, "layerOrder": 2,
             "x": second, "y": 0, "visible": True, "size": 100, "direction": 90},
        ]
    }
    path = tmp_path / "dots.sb3"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("project.json", json.dumps(project))
        archive.writestr("dot.svg", DOT_SVG)
    return Engine(load(path), InputState())


def test_touching_follows_the_silhouette_not_the_bounding_box(tmp_path):
    from pydartsnut_scratch import blocks as impl

    block = {"inputs": {"TOUCHINGOBJECTMENU": [1, [11, "B", None]]}, "fields": {}}
    # Boxes overlap by 32 units across a 16-unit gap between the dots: an
    # axis-aligned test reports a hit here, and a silhouette does not.
    engine = two_dot_sprites(tmp_path, -20, 20)
    first, second = engine.project.sprites
    assert engine.renderer.masks_overlap(first, second) is False
    assert impl.touching(engine, first, block) is False

    # Same block, four units apart: the ink overlaps, so the same path fires.
    engine = two_dot_sprites(tmp_path, 0, -4)
    first, second = engine.project.sprites
    assert impl.touching(engine, first, block) is True


def test_contact_in_the_hidden_footer_is_still_on_the_game_stage(tmp_path):
    game = two_dot_sprites(tmp_path, 72, 79)
    widget = Engine(load(tmp_path / "dots.sb3"), width=128, height=128)
    query = {"inputs": {"TOUCHINGOBJECTMENU": [1, [11, "B", None]]}}
    for engine in (game, widget):
        for sprite in engine.project.sprites:
            sprite.y = -105  # their corner ink lies on row 153 of the game
    assert blocks.touching(game, game.project.sprites[0], query)
    assert not blocks.touching(widget, widget.project.sprites[0], query)
    game.project.sprites[1].x += 1
    assert not blocks.touching(game, game.project.sprites[0], query)


def test_when_touching_object_hat_needs_a_rising_edge(tmp_path):
    blocks = {"hat": HAT | {"next": None}, "when": hat("event_whentouchingobject", "fired",
                                                       inputs={"TOUCHINGOBJECTMENU": [1, [11, "ghost"]]}),
              **MARK_ALIVE}
    engine = project_from_blocks(
        tmp_path, blocks, costume=True, variables={"fired": ["fired", 0]}
    )
    from pydartsnut_scratch.project import Target

    ghost = Target("ghost", x=500.0, y=500.0, costumes=engine.project.sprites[0].costumes)
    engine.project.sprites.append(ghost)
    engine.green_flag()
    for _ in range(3):
        engine.tick()
    assert float(engine.project.sprites[0].variables["fired"][1]) == 0, "nothing is touching yet"
    ghost.x, ghost.y = 0.0, 0.0
    for _ in range(3):
        engine.tick()
    assert float(engine.project.sprites[0].variables["fired"][1]) == 1, "the touch fired the hat"


def test_custom_blocks_bind_reporters_by_prototype_parameter_name(tmp_path):
    import json

    proccode = "add %s %s"
    call_mutation = {"proccode": proccode, "argumentids": json.dumps(["input0", "input1"])}
    blocks = {
        "hat": HAT | {"next": "call"},
        "definition": {
            "opcode": "procedures_definition", "next": "store", "parent": None,
            "inputs": {"custom_block": [1, "definition_proto"]}, "fields": {},
            "shadow": False, "topLevel": True, "x": 0, "y": 0,
        },
        "definition_proto": {
            "opcode": "procedures_prototype", "next": None, "parent": "definition",
            "inputs": {}, "fields": {}, "shadow": True, "topLevel": False,
            "mutation": call_mutation | {"argumentnames": json.dumps(["a", "b"])},
        },
        "store": block("data_setvariableto", parent="definition",
                       inputs={"VALUE": [3, "sum", [10, ""]]},
                       fields={"VARIABLE": ["total", "total"]}),
        "sum": {"opcode": "operator_add", "next": None, "parent": "store",
                "inputs": {"NUM1": [3, "arg_a", [4, "0"]], "NUM2": [3, "arg_b", [4, "0"]]},
                "fields": {}, "shadow": False, "topLevel": False},
        "arg_a": {"opcode": "argument_reporter_string_number", "next": None, "parent": "sum",
                  "inputs": {}, "fields": {"VALUE": ["a", None]}, "shadow": False,
                  "topLevel": False},
        "arg_b": {"opcode": "argument_reporter_string_number", "next": None, "parent": "sum",
                  "inputs": {}, "fields": {"VALUE": ["b", None]}, "shadow": False,
                  "topLevel": False},
        # Scratch puts the mutation on the call itself; there is no prototype
        # shadow block hanging off a call, and a test that invents one tests
        # the engine's assumption instead of the file format.
        "call": {
            "opcode": "procedures_call", "next": None, "parent": "hat",
            "inputs": {"input0": [1, [4, "2"]], "input1": [1, [4, "3"]]},
            "fields": {}, "shadow": False, "topLevel": False,
            "mutation": call_mutation,
        },
    }
    engine = project_from_blocks(tmp_path, blocks, variables={"total": ["total", 0]})
    engine.green_flag()
    engine.tick()
    engine.tick()
    assert float(engine.project.sprites[0].variables["total"][1]) == 5


BLANK_SVG = b"""<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="0" height="0" viewBox="0,0,0,0"><g fill="none"/></svg>"""


def test_a_blank_costume_loads_and_draws_nothing(tmp_path):
    from pydartsnut_scratch import costume as costume_module
    from pydartsnut_scratch.project import Target

    blank = costume_module.load_costume(
        {"name": "blank", "md5ext": "blank.svg", "rotationCenterX": 0, "rotationCenterY": 0},
        {"blank.svg": BLANK_SVG},
    )
    assert blank.empty
    from pydartsnut_scratch.renderer import sprite_bounds

    sprite = Target("blank", costumes=[blank])
    assert sprite_bounds(sprite) is None, "an empty costume has nothing to collide with"


def test_a_costume_menu_block_resolves_to_its_choice(tmp_path):
    blocks = {
        "hat": HAT | {"next": "switch"},
        "switch": block("looks_switchcostumeto", parent="hat",
                        inputs={"COSTUME": [1, "menu"]}),
        "menu": {
            "opcode": "looks_costume", "next": None, "parent": "switch",
            "inputs": {}, "fields": {"COSTUME": ["third", None]},
            "shadow": True, "topLevel": False,
        },
    }
    engine = project_from_blocks(tmp_path, blocks, costume=True)
    sprite = engine.project.sprites[0]
    from pydartsnut_scratch.project import Costume
    from pydartsnut_scratch.renderer import sprite_bounds

    extra = [
        Costume(name, sprite.costumes[0].image, 1.0, (10.0, 10.0)) for name in ("second", "third")
    ]
    sprite.costumes = [sprite.costumes[0], *extra]
    engine.green_flag()
    engine.tick()
    engine.tick()
    assert sprite.costume.name == "third", "the menu's field is the costume that was chosen"
    assert sprite_bounds(sprite) is not None


def test_space_is_the_a_button_both_as_hat_and_reporter(tmp_path):
    from pydartsnut_scratch import blocks

    blocks_table = {
        "hat": HAT | {"next": None},
        "space_hat": {
            "opcode": "event_whenkeypressed", "next": "fired", "parent": None,
            "inputs": {}, "fields": {"KEY_OPTION": ["space", None]},
            "shadow": False, "topLevel": True, "x": 0, "y": 0,
        },
        **MARK_ALIVE,
    }
    engine = project_from_blocks(tmp_path, blocks_table, variables={"fired": ["fired", 0]})
    sprite = engine.project.sprites[0]
    engine.green_flag()
    engine.tick()
    assert float(sprite.variables["fired"][1]) == 0, "nothing is pressed yet"

    engine.inputs.buttons = {"btn_a": True}
    engine.tick()
    engine.tick()
    assert float(sprite.variables["fired"][1]) == 1, "the A button fires a space hat"

    pressed = blocks.REPORTERS["sensing_keypressed"]
    read = pressed(engine, sprite, {"inputs": {"KEY_OPTION": [1, [10, "space"]]}, "fields": {}})
    assert read is True
    read = pressed(engine, sprite, {"inputs": {"KEY_OPTION": [1, [10, "b"]]}, "fields": {}})
    assert read is False


SCRATCH_KEYS = [
    ("btn_up", "up arrow"), ("btn_down", "down arrow"), ("btn_left", "left arrow"),
    ("btn_right", "right arrow"), ("btn_a", "a"), ("btn_b", "b"),
]  # fmt: skip


def _key_menu_project(tmp_path, key: str):
    """A sprite whose `key pressed?` slot holds a real `sensing_keyoptions` menu block."""
    menu = block("sensing_keyoptions", parent="ask", fields={"KEY_OPTION": [key, None]})
    menu["shadow"] = True
    ask = block("sensing_keypressed", inputs={"KEY_OPTION": [1, "menu"]})
    engine = project_from_blocks(tmp_path, {"ask": ask, "menu": menu})
    return engine, engine.project.sprites[0], ask


@pytest.mark.parametrize(("button", "key"), SCRATCH_KEYS)
def test_each_button_is_read_by_the_key_name_scratch_uses(tmp_path, button, key):
    engine, sprite, ask = _key_menu_project(tmp_path, key)
    pressed = blocks.REPORTERS["sensing_keypressed"]
    assert pressed(engine, sprite, ask) is False, "an unpressed button is not pressed"
    engine.inputs.buttons = {button: True}
    assert pressed(engine, sprite, ask) is True
    others = {b: True for b, _ in SCRATCH_KEYS if b != button}
    engine.inputs.buttons = {**others, button: False}
    assert pressed(engine, sprite, ask) is False, "only its own button answers to the name"


@pytest.mark.parametrize(("button", "key"), SCRATCH_KEYS)
def test_each_button_fires_the_when_key_pressed_hat_for_its_name(tmp_path, button, key):
    hat = {
        "opcode": "event_whenkeypressed", "next": "fired", "parent": None,
        "inputs": {}, "fields": {"KEY_OPTION": [key, None]},
        "shadow": False, "topLevel": True, "x": 0, "y": 0,
    }
    engine = project_from_blocks(tmp_path, {"hat": hat, **MARK_ALIVE}, variables={"fired": ["fired", 0]})
    engine.green_flag()
    engine.tick()
    for other, _ in SCRATCH_KEYS:
        if other != button:
            engine.inputs.buttons = {other: True}
            engine.tick()
    fired = lambda: float(engine.project.sprites[0].variables["fired"][1])  # noqa: E731
    assert fired() == 0, "another button is not this key"
    engine.inputs.buttons = {button: True}
    engine.tick()
    engine.tick()
    assert fired() == 1, f"{button} fires the hat for {key!r}"


def test_the_any_key_hat_fires_on_any_button(tmp_path):
    hat = {
        "opcode": "event_whenkeypressed", "next": "fired", "parent": None,
        "inputs": {}, "fields": {"KEY_OPTION": ["any", None]},
        "shadow": False, "topLevel": True, "x": 0, "y": 0,
    }
    engine = project_from_blocks(tmp_path, {"hat": hat, **MARK_ALIVE}, variables={"fired": ["fired", 0]})
    engine.green_flag()
    engine.tick()
    engine.inputs.buttons = {"btn_left": True}
    engine.tick()
    engine.tick()
    assert float(engine.project.sprites[0].variables["fired"][1]) == 1


def test_any_key_is_any_of_the_six_buttons_and_nothing_else(tmp_path):
    engine, sprite, ask = _key_menu_project(tmp_path, "any")
    pressed = blocks.REPORTERS["sensing_keypressed"]
    assert pressed(engine, sprite, ask) is False
    for button, _ in SCRATCH_KEYS:
        engine.inputs.buttons = {button: True}
        assert pressed(engine, sprite, ask) is True, button
    engine.inputs.buttons = {"btn_home": True, "btn_reserved": True}
    assert pressed(engine, sprite, ask) is False, "home is not a Scratch key"


def test_firing_a_running_hat_restarts_it_instead_of_stacking_a_copy(tmp_path):
    blocks = {
        "hat": HAT | {"next": "forever"},
        "forever": block("control_forever", parent="hat", inputs={"SUBSTACK": [2, "cast"]}),
        "cast": block("event_broadcast", parent="forever",
                      inputs={"BROADCAST_INPUT": [1, [11, "ping"]]}),
        "receiver": {
            "opcode": "event_whenbroadcastreceived", "next": "hold", "parent": None,
            "inputs": {}, "fields": {"BROADCAST_OPTION": ["ping", "ping"]},
            "shadow": False, "topLevel": True, "x": 0, "y": 0,
        },
        "hold": block("control_wait", next="count", parent="receiver",
                      inputs={"DURATION": [1, [4, "5"]]}),
        "count": block("data_changevariableby", parent="hold",
                       inputs={"VALUE": [1, [4, "1"]]},
                       fields={"VARIABLE": ["hits", "hits"]}),
    }
    engine = project_from_blocks(tmp_path, blocks, variables={"hits": ["hits", 0]})
    engine.green_flag()
    for _ in range(30):
        engine.tick()
    assert len(engine.threads) == 2, "one sender and one receiver, not thirty receivers"
    assert str(engine.project.sprites[0].variables["hits"][1]) == "0", "the restarted wait never ends"


def test_a_dart_lands_as_the_pointer(tmp_path):
    from pydartsnut_scratch.inputs import HardwareInputs

    class Device:
        hits = [(0, 64, 64)]

        def get_buttons(self):
            return {}

        def get_dart_hits(self):
            hits, self.hits = self.hits, []
            return hits

    inputs = HardwareInputs(Device())
    inputs.poll()
    x, y = inputs.pointer
    assert inputs.mouse_down is True
    assert (x, y) == (0.0, 16.0), "the board centre is 16 pixels above the stage centre"
    inputs.poll()
    assert inputs.mouse_down is False, "an impact is one tick, not a held button"
    assert inputs.pointer == (x, y), "the pointer stays where the dart landed"


def test_touching_the_mouse_pointer_uses_where_the_dart_landed(tmp_path):
    from pydartsnut_scratch import blocks

    engine = project_from_blocks(tmp_path, {}, costume=True)
    sprite = engine.project.sprites[0]
    read = lambda: blocks.REPORTERS["sensing_touchingobject"](
        engine, sprite, {"inputs": {"TOUCHINGOBJECTMENU": [1, [10, "_mouse_"]]}, "fields": {}}
    )
    assert read() is False, "no pointer, no touch"
    engine.inputs.pointer = (0.0, 0.0)
    assert read() is True
    engine.inputs.pointer = (200.0, 150.0)
    assert read() is False, "a pointer far away touches nothing"


def test_a_dart_on_a_sprite_is_a_click(tmp_path):
    from pydartsnut_scratch.inputs import HardwareInputs

    class Device:
        def __init__(self, hits):
            self.hits = hits

        def get_buttons(self):
            return {}

        def get_dart_hits(self):
            hits, self.hits = self.hits, []
            return hits

    blocks = {
        "click": {
            "opcode": "event_whenthisspriteclicked",
            "next": "bump",
            "parent": None,
            "inputs": {},
            "fields": {},
            "topLevel": True,
        },
        "bump": {
            "opcode": "data_changevariableby",
            "next": None,
            "parent": "click",
            "inputs": {"VALUE": [1, [4, "1"]]},
            "fields": {"VARIABLE": ["hits", "hits"]},
            "topLevel": False,
        },
    }
    engine = project_from_blocks(tmp_path, blocks, costume=True, variables={"hits": ["hits", 0]})
    # The sprite is 20x20 at the origin: panel (64, 80) is on it, (44, 73) is not.
    engine.green_flag()  # inputs are inert until a run begins
    engine.inputs = HardwareInputs(Device([(0, 44, 73)]))
    engine.inputs.poll()
    engine.tick()
    hits = lambda: float(engine.project.sprites[0].variables["hits"][1])
    assert hits() == 0, "a dart off the sprite"

    # A press is an edge: the board is empty for a tick between two darts.
    engine.inputs.poll()
    engine.tick()
    engine.inputs.device.hits = [(0, 64, 80)]
    engine.inputs.poll()
    engine.tick()
    assert hits() == 1, "a dart on the sprite"

    engine.inputs.poll()
    engine.tick()
    engine.project.sprites[0].size = 0
    engine.inputs.device.hits = [(0, 64, 80)]
    engine.inputs.poll()
    engine.tick()
    assert hits() == 1, "an invisible zero-size sprite does not receive a dart click"


def test_a_dart_lands_where_the_pixel_it_hit_is_drawn(tmp_path):
    """The emulator draws the panel's top 128x128 into the square a dart lands in.

    So a dart at (x, y) is panel pixel (x, y), and the pointer must be the stage
    point that pixel is painted at — not one scaled into a 160-row panel, which
    would slide every aim down the screen.
    """
    from pydartsnut_scratch.inputs import HardwareInputs

    class Device:
        hits = []

        def get_buttons(self):
            return {}

        def get_dart_hits(self):
            hits, self.hits = self.hits, []
            return hits

    for (px, py), expected in (((44, 73), (-20, 7)), ((0, 0), (-64, 80)), ((127, 127), (63, -47))):
        device = Device()
        device.hits = [(0, px, py)]
        inputs = HardwareInputs(device)
        inputs.poll()
        assert inputs.pointer == expected, f"dart at {(px, py)}"


def _input_hats_engine(tmp_path):
    """Every input hat bumps `fired`: a key, a click on the sprite, a click on the stage."""
    blocks = {
        "key": hat("event_whenkeypressed", "fired", fields={"KEY_OPTION": ["a", None]}),
        "click": hat("event_whenthisspriteclicked", "fired"),
        "stage": hat("event_whenstageclicked", "fired"),
        **MARK_ALIVE,
    }
    # The sprite is 20x20 at the origin, so a pointer at (0, 0) is on it.
    return project_from_blocks(tmp_path, blocks, costume=True, variables={"fired": ["fired", 0]})


def _press_dart_and_button(engine) -> None:
    engine.inputs.buttons = {"btn_a": True}
    engine.inputs.pointer = (0.0, 0.0)
    engine.inputs.mouse_down = True


def _release(engine) -> None:
    engine.inputs.buttons = {"btn_a": False}
    engine.inputs.mouse_down = False


def test_inputs_before_the_first_flag_are_not_replayed_when_the_run_begins(tmp_path):
    engine = _input_hats_engine(tmp_path)
    fired = lambda: float(engine.project.sprites[0].variables["fired"][1])  # noqa: E731

    _press_dart_and_button(engine)
    for _ in range(3):
        engine.tick()
    assert fired() == 0, "no run yet: an input starts no hat"
    assert not engine.threads

    engine.green_flag()
    for _ in range(3):
        engine.tick()
    assert fired() == 0, "a press made at a dead panel is not one the run sees"
    assert engine.inputs.mouse_down is False, "a stale dart is dropped, so `mouse down?` is not true"

    # Dropped, not disabled: the next real press still starts its hats.
    _release(engine)
    engine.tick()
    _press_dart_and_button(engine)
    engine.tick()
    engine.tick()
    assert fired() == 3, "key, sprite click and stage click, once each"


def test_inputs_while_stopped_are_not_replayed_on_the_next_flag(tmp_path):
    engine = _input_hats_engine(tmp_path)
    fired = lambda: float(engine.project.sprites[0].variables["fired"][1])  # noqa: E731
    engine.green_flag()
    engine.tick()
    engine.stop()

    _press_dart_and_button(engine)
    for _ in range(3):
        engine.tick()
    assert fired() == 0 and not engine.threads, "stopped: an input starts no hat"

    engine.green_flag()
    for _ in range(3):
        engine.tick()
    assert fired() == 0, "a press made while stopped is not replayed into the new run"
    assert engine.inputs.mouse_down is False

    _release(engine)
    engine.tick()
    _press_dart_and_button(engine)
    engine.tick()
    engine.tick()
    assert fired() == 3
