"""The Scratch vocabulary this engine claims, and what of it actually runs.

The lists are the block set of the pinned scratch-vm (4.2.0, core plus the pen
extension), extracted from its primitive maps rather than written by hand, so a
block cannot enter or leave the claim by typo. Extensions the device does not
carry — music, video, text2speech, translate, micro:bit — are outside the claim
by decision (ADR-0006): a project using them keeps those blocks, marked as
noops, and does not run them.

`census` answers the only question that makes "supported" mean something: given
a project, which blocks does it use that this engine will not run?
"""

from __future__ import annotations

CORE_OPCODES = frozenset({
    "argument_reporter_boolean", "argument_reporter_string_number", "control_all_at_once", "control_clear_counter",
    "control_create_clone_of", "control_delete_this_clone", "control_for_each", "control_forever",
    "control_get_counter", "control_if", "control_if_else", "control_incr_counter",
    "control_repeat", "control_repeat_until", "control_stop", "control_wait",
    "control_wait_until", "control_while", "data_addtolist", "data_changevariableby",
    "data_deletealloflist", "data_deleteoflist", "data_hidelist", "data_hidevariable",
    "data_insertatlist", "data_itemnumoflist", "data_itemoflist", "data_lengthoflist",
    "data_listcontainsitem", "data_listcontents", "data_replaceitemoflist", "data_setvariableto",
    "data_showlist", "data_showvariable", "data_variable", "event_broadcast",
    "event_broadcastandwait", "event_whengreaterthan", "event_whentouchingobject", "looks_backdropnumbername",
    "looks_changeeffectby", "looks_changesizeby", "looks_cleargraphiceffects", "looks_costumenumbername",
    "looks_goforwardbackwardlayers", "looks_gotofrontback", "looks_hide", "looks_nextbackdrop",
    "looks_nextcostume", "looks_say", "looks_sayforsecs", "looks_seteffectto",
    "looks_setsizeto", "looks_show", "looks_size", "looks_switchbackdropto",
    "looks_switchbackdroptoandwait", "looks_switchcostumeto", "looks_think", "looks_thinkforsecs",
    "motion_changexby", "motion_changeyby", "motion_direction", "motion_glidesecstoxy",
    "motion_glideto", "motion_goto", "motion_gotoxy", "motion_ifonedgebounce",
    "motion_movesteps", "motion_pointindirection", "motion_pointtowards", "motion_setrotationstyle",
    "motion_setx", "motion_sety", "motion_turnleft", "motion_turnright",
    "motion_xposition", "motion_yposition", "operator_add", "operator_and",
    "operator_contains", "operator_divide", "operator_equals", "operator_gt",
    "operator_join", "operator_length", "operator_letter_of", "operator_lt",
    "operator_mathop", "operator_mod", "operator_multiply", "operator_not",
    "operator_or", "operator_random", "operator_round", "operator_subtract",
    "procedures_call", "procedures_definition", "sensing_answer", "sensing_askandwait",
    "sensing_coloristouchingcolor", "sensing_current", "sensing_distanceto", "sensing_keypressed",
    "sensing_loud", "sensing_loudness", "sensing_mousedown", "sensing_mousex",
    "sensing_mousey", "sensing_of", "sensing_resettimer", "sensing_setdragmode",
    "sensing_timer", "sensing_touchingcolor", "sensing_touchingobject", "sensing_username",
    "sound_beats_menu", "sound_changeeffectby", "sound_changevolumeby", "sound_cleareffects",
    "sound_effects_menu", "sound_play", "sound_playuntildone", "sound_seteffectto",
    "sound_setvolumeto", "sound_sounds_menu", "sound_stopallsounds", "sound_volume",
})

PEN_OPCODES = frozenset({
    "pen_changePenColorParamBy", "pen_changePenHueBy", "pen_changePenShadeBy", "pen_changePenSizeBy",
    "pen_clear", "pen_penDown", "pen_penUp", "pen_setPenColorParamTo",
    "pen_setPenColorToColor", "pen_setPenHueToNumber", "pen_setPenShadeToNumber", "pen_setPenSizeTo",
    "pen_stamp",
})

# Hats and the custom-block definition are dispatched by the runtime rather than
# by a primitive map, so they are absent from the scratch-vm extraction above
# and have to be named here or the census would call them unsupported.
HAT_OPCODES = frozenset(
    {
        "event_whenflagclicked",
        "event_whenkeypressed",
        "event_whenthisspriteclicked",
        "event_whenstageclicked",
        "event_whenbackdropswitchesto",
        "event_whengreaterthan",
        "event_whenbroadcastreceived",
        "control_start_as_clone",
    }
)

DEFINITION_OPCODES = frozenset({"procedures_definition"})

# The picker blocks. In a saved project they are shadow blocks with a single
# field, referenced by id from the block that uses them, so a project that
# switches to a named costume never carries the name inline. They are part of
# the vocabulary because a parent that cannot resolve one silently falls back to
# its default — the wrong costume, the wrong key.
MENU_OPCODES = frozenset(
    {
        "control_create_clone_of_menu",
        "event_broadcast_menu",
        "looks_backdrops",
        "looks_costume",
        "motion_glideto_menu",
        "motion_goto_menu",
        "motion_pointtowards_menu",
        "pen_menu_colorParam",
        "sensing_distancetomenu",
        "sensing_keyoptions",
        "sensing_of_object_menu",
        "sensing_touchingobjectmenu",
    }
)

SUPPORTED = CORE_OPCODES | PEN_OPCODES | HAT_OPCODES | DEFINITION_OPCODES | MENU_OPCODES


def implemented() -> frozenset[str]:
    """Every opcode the interpreter dispatches, from the tables themselves."""
    from . import blocks, runtime

    return frozenset(blocks.BLOCKS) | frozenset(blocks.REPORTERS) | frozenset(runtime.HATS)


def known_gaps() -> tuple[str, ...]:
    """Supported opcodes with no implementation yet, sorted.

    This tuple is the checklist for feature completeness: it must shrink to
    nothing, and a test fails when it changes without the change being made
    deliberately.
    """
    return tuple(sorted(SUPPORTED - implemented()))


def census(targets) -> dict[str, list[str]]:
    """Opcode usage across a project's targets, split by why it will not run.

    `unsupported` means the vocabulary does not claim it at all; `unimplemented`
    means the vocabulary claims it but this engine does not run it yet.
    """
    implemented_now = implemented()
    used: dict[str, set[str]] = {"unsupported": set(), "unimplemented": set()}
    for target in targets:
        for block in (target.blocks or {}).values():
            opcode = block.get("opcode")
            if not isinstance(opcode, str) or not opcode:
                continue
            if opcode not in SUPPORTED:
                used["unsupported"].add(opcode)
            elif opcode not in implemented_now:
                used["unimplemented"].add(opcode)
    return {key: sorted(value) for key, value in used.items()}
