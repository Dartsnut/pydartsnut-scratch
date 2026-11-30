"""The engine's half of ADR-0005: one command per sequence number."""

import json

from pydartsnut_scratch.control import ControlFile


def write(path, seq, action):
    path.write_text(json.dumps({"seq": seq, "action": action}))


def test_a_sequence_number_runs_once_even_if_polled_again(tmp_path):
    path = tmp_path / "control.json"
    write(path, 1, "greenflag")
    control = ControlFile(path)
    assert control.poll() == ["greenflag"]
    assert control.poll() == [], "the same seq is never applied twice"
    write(path, 2, "stop")
    assert control.poll() == ["stop"]
    assert control.poll() == []


def test_a_sequence_older_than_what_was_seen_is_ignored(tmp_path):
    path = tmp_path / "control.json"
    control = ControlFile(path)
    write(path, 5, "greenflag")
    assert control.poll() == ["greenflag"]
    write(path, 4, "stop")
    assert control.poll() == []


def test_an_unreadable_or_unknown_command_is_not_an_error(tmp_path):
    path = tmp_path / "control.json"
    control = ControlFile(path)
    assert control.poll() == [], "no file yet"
    path.write_text("not json")
    assert control.poll() == []
    write(path, 1, "explode")
    assert control.poll() == []
    write(path, 2, "stop")
    assert control.poll() == ["stop"], "a bad action does not wedge the poller"
