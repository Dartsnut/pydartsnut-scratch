# pydartsnut-scratch

A tracer Scratch 3 interpreter that paints a `.sb3` project onto the Dartsnut
panel: 128x96 stage at the top, black below, 30 frames per second.

It exists to exercise the panel pipe end to end — project loads, something
moves, buttons and darts are visible as inputs. It is not a full Scratch VM:
unsupported opcodes are logged once and skipped rather than executed.

## Install

```sh
/tmp/eng312/bin/python -m uv pip install -e .        # or: uv pip install -e ".[dev]"
```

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

Hats: `event_whenflagclicked`, `event_whenkeypressed` (up/down/left/right arrow,
`a`, `b`), `event_whenbroadcastreceived`, `event_whenthisspriteclicked`.

Blocks: `motion_movesteps`, `motion_gotoxy`, `motion_turnright`,
`motion_turnleft`, `motion_pointindirection`, `looks_switchcostumeto`,
`looks_nextcostume`, `looks_say`, `looks_think`, `looks_seteffectto`,
`event_broadcast`, `control_forever`, `control_repeat`, `control_wait`,
`control_wait_until`, `control_if`, `control_if_else`, `sensing_keypressed`,
`sensing_touchingobject`, `data_setvariableto`, `data_changevariableby`,
`data_showvariable`, and the `operators_*` arithmetic and comparison reporters.

A newly landed dart becomes the pointer at its stage position for that tick, and
`mouse down` is true on the landing frame.

## Not in scope

Ghosting (the `GHOST` effect) is ignored, sprite monitors are not drawn, clones
are not implemented, and sprite/edge touching is tested on axis-aligned boxes at
stage resolution rather than per pixel.

## Develop

```sh
/tmp/eng312/bin/python scripts/make_fixture.py    # regenerate tests/fixtures/tracer.sb3
/tmp/eng312/bin/python -m pytest
/tmp/eng312/bin/python scripts/probe_e2e.py       # end-to-end shared-memory probe
```
