# Movie → DMX

Stream any **video file out as Art-Net / DMX pixel data** — one universe per LED
strip — optionally in **sync with an audio track**. Decode a movie frame by
frame, map each frame onto your pixels, and push it to an Art-Net node, an LED
controller, or the included 3D simulator.

This repo is meant as a **template**: it ships with a generic, fully
configurable player (`movie_to_dmx.py`) plus a concrete worked example (a 16×150
LED cylinder). Fork it, change a few flags, and you have a movie-to-DMX player
for your own rig.

```
video file ──> movie_to_dmx.py ──Art-Net/UDP──> LED controller ──> fixture
                     │
                     └────────────────────────> cylinder_sim.py (3D preview)
```

## What's here

| File | Purpose |
|------|---------|
| `movie_to_dmx.py`   | **Generic template.** CLI-driven; works with any video and any strips × pixels layout. Start here. |
| `cylinder_player.py` | Worked example: a fixed 16×150 LED cylinder, config hard-coded at the top of the file. |
| `cylinder_sim.py`    | 3D simulator. Listens for Art-Net and renders the LEDs as a rotatable cylinder — test with no hardware. |
| `DMX_to_RGB_tox.tox` | TouchDesigner component (alternative receiver). |
| `requirements.txt`   | Python dependencies. |

> **Note:** the sample `show.mov` / `track.wav` are not committed (see
> `.gitignore`). Supply your own media.

## Install

Python 3.9+ recommended.

```bash
python -m venv .venv
# macOS/Linux:
source .venv/bin/activate
# Windows:
.venv\Scripts\activate

pip install -r requirements.txt
```

`sounddevice`/`soundfile` are only needed for `--audio`; `pyqtgraph`/`PyQt5`/
`PyOpenGL` only for the simulator.

## Quick start

**1. Preview with no hardware** — run the simulator in one terminal:

```bash
python cylinder_sim.py
```

**2. Play a video into it** in another terminal:

```bash
python movie_to_dmx.py show.mov --target-ip 127.0.0.1 --strips 16 --pixels 150
```

Drag to orbit, scroll to zoom in the simulator window.

**3. Send to real hardware** — point `--target-ip` at your Art-Net node:

```bash
python movie_to_dmx.py show.mov --target-ip 192.168.1.195 --strips 16 --pixels 150
```

**4. With synced audio** (audio becomes the master clock, so video can't drift):

```bash
python movie_to_dmx.py show.mov --audio track.wav --target-ip 192.168.1.195
```

**5. Send to hardware *and* watch the simulator at the same time:**

```bash
python movie_to_dmx.py show.mov --target-ip 192.168.1.195 --mirror-ip 127.0.0.1
```

## How the mapping works

Each **strip = one Art-Net universe**, carrying `pixels × 3` channels (RGB).
Strip *n* is sent to universe `universe-base + n`. A video frame is mapped to a
`strips × pixels` grid (one row per strip):

- `--fit auto` (default): use the frame as-is if it already matches, transpose
  it if the strips are stored as columns, otherwise scale it to fit.
- `--fit resize`: always scale the frame to `strips × pixels`. **This lets you
  play *any* ordinary video** — it gets downscaled to your pixel grid.
- `--fit exact`: error out unless the video is already `strips × pixels`.

For best results on dense fixtures, pre-render your video at exactly
`pixels` wide × `strips` tall (or the transpose) so no rescaling is needed.

## All options

```
python movie_to_dmx.py VIDEO [options]

Fixture
  --strips N            number of strips = number of universes   (default 16)
  --pixels N            LEDs per strip                            (default 150)

Network
  --target-ip IP        Art-Net destination (127.0.0.1 = simulator)
  --source-ip IP        local NIC to send from (default: auto)
  --mirror-ip IP        also send a copy here (e.g. the simulator)
  --port N              Art-Net UDP port                          (default 6454)
  --universe-base N     universe of the first strip (use 1 if 1-indexed)

Pixel / color
  --fit {auto,resize,exact}   how to map the frame onto the grid (default auto)
  --color-order ORDER   RGB | GRB | BGR | ...  (WS2812 is often GRB)
  --brightness F        master brightness 0.0-1.0                 (default 1.0)
  --gamma F             gamma correction (2.2 typical; 1.0 = off) (default 1.0)
  --serpentine          reverse pixel order on every other strip (zig-zag wiring)

Playback
  --audio FILE          audio track to play in sync (becomes master clock)
  --fps F               override the video frame rate
  --no-loop             play once and exit instead of looping
```

Run `python movie_to_dmx.py --help` for the authoritative list.

## Troubleshooting

- **Nothing lights up:** confirm the controller's IP and that it listens on the
  Art-Net port (6454). Try `--mirror-ip 127.0.0.1` with the simulator open to
  prove the video pipeline works.
- **Wrong colors (e.g. red/green swapped):** set `--color-order` to match your
  LEDs (WS2812 strips commonly need `GRB`).
- **Off-by-one universes:** some controllers are 1-indexed — try
  `--universe-base 1`.
- **`source_address` / send errors:** set `--source-ip` to the IP of the NIC on
  the same subnet as the controller.
- **Pixels run the wrong way on alternate strips:** add `--serpentine`.

## License

MIT — see [LICENSE](LICENSE).
