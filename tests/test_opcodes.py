"""The vocabulary the engine claims, and how far it is from running all of it.

These tests exist because "supported" is only meaningful if something fails when
it stops being true. The gap list is a checked-in file: it must shrink, and a
change to it has to be deliberate.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pydartsnut_scratch import blocks, opcodes, runtime
from pydartsnut_scratch.project import load

FIXTURE = Path(__file__).parent / "fixtures" / "tracer.sb3"
EXPECTED_GAPS = Path(__file__).parent / "expected_gaps.txt"


def test_nothing_is_implemented_outside_the_vocabulary():
    stray = opcodes.implemented() - opcodes.SUPPORTED
    assert not stray, f"dispatched opcodes the vocabulary does not claim: {sorted(stray)}"


def test_every_dispatch_table_feeds_the_count():
    implemented = opcodes.implemented()
    for table in (blocks.BLOCKS, blocks.REPORTERS):
        for opcode in table:
            assert opcode in implemented


def test_the_remaining_gap_is_the_checked_in_list():
    expected = tuple(line for line in EXPECTED_GAPS.read_text().splitlines() if line)
    assert opcodes.known_gaps() == expected, (
        "the supported-but-unimplemented set changed; implement the blocks or update "
        "tests/expected_gaps.txt deliberately"
    )


def test_the_fixture_uses_only_blocks_that_run():
    project = load(FIXTURE)
    findings = opcodes.census(project.targets())
    assert findings == {"unsupported": [], "unimplemented": []}


def test_an_unsupported_extension_is_reported_as_unsupported():
    class Target:
        blocks = {
            "a": {"opcode": "event_whenflagclicked"},
            "b": {"opcode": "music_playDrumForBeats"},
            "c": {"opcode": "not-an-opcode"},
        }

    findings = opcodes.census([Target()])
    assert findings["unsupported"] == ["music_playDrumForBeats", "not-an-opcode"]
    assert findings["unimplemented"] == []


def test_the_only_claimed_opcode_that_does_not_run_is_drag_mode():
    """ADR-0007: a dart hit is the pointer, so `set drag mode` is the one mouse noop,
    and it is reported unimplemented so the editor can mark it rather than hide it."""
    assert opcodes.known_gaps() == ("sensing_setdragmode",)


def test_hats_are_dispatched_by_the_runtime_it_declares():
    assert runtime.HATS
    for opcode in runtime.HATS:
        assert opcode in opcodes.SUPPORTED


def test_the_cli_prints_the_vocabulary_the_editor_marks_from(capsys):
    """The editor draws a noop mark from this output, so it must be the dispatch table itself."""
    from pydartsnut_scratch import __version__
    from pydartsnut_scratch.__main__ import main

    assert main(["--vocabulary"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["engine"] == __version__
    assert set(payload["implemented"]) == set(opcodes.implemented())
    assert set(payload["supported"]) == set(opcodes.SUPPORTED)
