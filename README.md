# pydartsnut-scratch

A Scratch 3 interpreter shared by the Dartsnut desktop app and firmware. It
runs `.sb3` projects at 30 ticks per second and renders a 128×96 stage at the
top of the 128×160 panel. Unsupported opcodes are logged once and skipped.

## Install

Use Python 3.12 or later. From the repository root on macOS or Linux:

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -e '.[dev]'
```

On Windows, use `py -3.12 -m venv .venv` and run the Python commands with
`.venv\Scripts\python.exe`. For desktop development, point
`DARTSNUT_SCRATCH_ENGINE_DEV` at the absolute path to `.venv` before launching
the app. The engine uses the `pydartsnut` 1.4.0 shared-memory ABI.

## Run

```sh
<engine-venv>/bin/python -m pydartsnut_scratch --sb3 project.sb3 --shm <PDI name> --data-store <dir> [--seed N]
```

The app launches exactly that command line. Errors that the user must read are
one line on stderr, and the process exits non-zero.

## Contract

```
argv:  <engine-venv>/bin/python -m pydartsnut_scratch --sb3 <abs path> --shm <PDI shared-memory name> --data-store <dir> [--seed N]
env:   DARTSNUT_DATA_STORE=<dir>   (same value as --data-store)
       DARTSNUT_SCRATCH_SEED=<N>   (optional; same value as --seed)
control file: <data-store>/control.json, written atomically by the app, polled every tick:
       {"seq": 12, "action": "greenflag"} | {"seq": 13, "action": "stop"}
       apply only when seq is greater than the last seq applied; ignore unreadable/absent file
frames: full panel 128x160 RGB888 = 61440 bytes, pushed through pydartsnut's update_frame_buffer
stage area: 128x96 at the top of the panel (y 0..95); rows 96..159 black
tick: 30 frames per second
```

## What runs

The engine dispatches blocks for motion, looks, events, control, sensing,
operators, variables and lists, custom blocks, pen, and sound timing. Use
`--vocabulary` to print the implemented opcode list or `--census --sb3 project.sb3`
to see which opcodes a project uses that the engine cannot run.

A dart impact updates the pointer, sets `mouse down?` for one poll, and
starts the `dart` broadcast and click hats during a run. The pointer keeps
the most recent landing position. The six panel buttons map to the arrows,
`a`, and `b`, with Scratch `space` mapped to A.

## Limits

- The stage and silhouette collisions use the panel’s 128×96 pixel lattice.
  Thin artwork and grazing collisions can differ from Scratch's 480×360 stage.
- Some graphic effects are approximations. SVG text uses installed fonts, and
  SVG styles and grouped image/text compositing have limited support.
- Sound blocks track timing and effects. Audible playback requires an audio sink.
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
