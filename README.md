# pydartsnut-scratch

A Scratch 3 interpreter shared by the Dartsnut desktop app and firmware. It
runs `.sb3` projects at 30 ticks per second on a native-size stage.
Unsupported opcodes are logged once and skipped.

## Install

Use Python 3.12 or later. From the repository root on macOS or Linux:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
```

On Windows, use `py -3.12 -m venv .venv` and run the Python commands with
`.venv\Scripts\python.exe`. For desktop development, point
`DARTSNUT_SCRATCH_ENGINE_DEV` at the absolute path to `.venv` before launching
the app. Installing the engine also installs its `miniaudio` playback dependency
and the `pydartsnut` hardware SDK.

## Run

The installed console script and the module entry point are equivalent:

```sh
pydartsnut-scratch --sb3 project.sb3 --shm <PDI name> --data-store <dir> [--seed N]
python -m pydartsnut_scratch --sb3 project.sb3 --shm <PDI name> --data-store <dir> [--seed N]
```

The app launches the same arguments through the module entry point. Errors that
the user must read are one line on stderr, and the process exits non-zero.

## Contract

The firmware pins an engine version and invokes the module entry point. The
console script is equivalent and is useful for local checks.

### Common arguments

```text
--sb3 PATH                 Scratch project to load (required for a run)
--shm NAME                 PDI shared-memory segment (default: pdishm)
--data-store DIR           app data directory (or DARTSNUT_DATA_STORE)
--seed N                   deterministic random seed (or DARTSNUT_SCRATCH_SEED)
```

`--vocabulary` and `--census --sb3 PATH` are inspection commands and exit
without attaching to the display. Unsupported or invalid input is reported as
one line on stderr and exits with status 2.

### Desktop mode (default)

Without `--game` or `--widget-size`, the engine attaches to the PDI display and
waits for atomically written `<data-store>/control.json` commands:

```json
{"seq": 12, "action": "greenflag"}
{"seq": 13, "action": "stop"}
```

Only a sequence greater than the last applied sequence is used; an absent or
unreadable file is ignored. The full 128×160 panel is published as RGB888
(61,440 bytes) through `update_frame_buffer`. The stage occupies the whole
128×160 frame; desktop flag and stop controls are outside the stage.

### Native game mode

Firmware starts a game with:

```sh
python -m pydartsnut_scratch --sb3 <absolute project path> --shm <PDI name> --game
```

`--game` starts the project immediately and does not read `control.json`. The
stage is 128×160, including the physically hidden lower-right 64×32 region.
All 128 rows of the physical main board accept gameplay hits. Panel `(64, 64)`
lands at stage `(0, 16)`; there is no control band. The hardware SDK still
reserves `(0, 0)` as a no-hit sentinel. The six physical buttons map to Scratch `up arrow`,
`down arrow`, `left arrow`, `right arrow`, `a`, and `b`; Scratch `space` is an
alias for `a`. The frame remains the full 128×160 RGB888 panel.

### Widget mode

The host can run Scratch in its RGB widget segment with:

```sh
python -m pydartsnut_scratch --sb3 <absolute project path> --shm <widget name> \
  --widget-size <width> <height> [--params <host parameters>]
```

The host must create the shared-memory segment first. Its layout is one control
byte followed by `width × height × 3` RGB888 bytes. The engine starts the
project immediately, waits for the host to set the control byte to `1`, writes
one frame, then clears it to `0`; it does not read hardware input. The stage
has the requested dimensions, without scaling or letterboxing. `--params`
is accepted for host compatibility and ignored.

## What runs

The engine dispatches blocks for motion, looks, events, control, sensing,
operators, variables and lists, custom blocks, pen, and sound. Use
`--vocabulary` to print the implemented opcode list or `--census --sb3 project.sb3`
to see which opcodes a project uses that the engine cannot run.

A dart impact updates the pointer, sets `mouse down?` for one poll, and
starts the `dart` broadcast and click hats during a run. The pointer keeps
the most recent landing position. The six panel buttons map to the arrows,
`a`, and `b`, with Scratch `space` mapped to A.

## Limits

- The origin is at the stage centre, y increases up, and one stage unit equals
  one pixel. Artwork outside the selected stage is clipped, not scaled to fit.
- Some graphic effects are approximations. SVG text uses installed fonts, and
  SVG styles and grouped image/text compositing have limited support.
- Game and desktop preview play embedded PCM WAV sounds through the engine's
  native mixer. The desktop mute setting uses `SDL_AUDIODRIVER=dummy` to route
  playback to a silent output. If audio output is unavailable, `play until done`
  uses the asset duration. Widget mode remains silent.
- Stage monitors and `sensing_setdragmode` are unsupported.

## Develop

```sh
.venv/bin/python scripts/make_fixture.py  # regenerate tests/fixtures/tracer.sb3
.venv/bin/python -m pytest
.venv/bin/python scripts/probe_e2e.py     # shared-memory probe, with the emulator stopped
```

The control probe generates a separate project and checks that a flag starts
animation, stop freezes the frame, and a subsequent flag restarts the project.
Run it with the emulator stopped:

```sh
.venv/bin/python scripts/make_flag_test.py /tmp/dartsnut-flag
.venv/bin/python scripts/probe_controls.py /tmp/dartsnut-flag/flag-stop-test.sb3
```
