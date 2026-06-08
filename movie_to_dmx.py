#!/usr/bin/env python3
"""
movie_to_dmx.py — stream any video file out as Art-Net / DMX pixel data.

This is a generic template: point it at a video and describe your fixture
(how many strips/universes, how many pixels per strip) and it will decode the
video frame by frame, map each frame onto your pixels, and send one Art-Net
universe per strip — optionally in sync with an audio track.

It is a generalization of cylinder_player.py (a fixed 16x150 LED cylinder).
Fork it, tweak the defaults, and you have a movie-to-DMX player for your own rig.

Quick start
-----------
    pip install -r requirements.txt
    python movie_to_dmx.py show.mov --target-ip 192.168.1.195 \
        --strips 16 --pixels 150

    # with a synced audio track:
    python movie_to_dmx.py show.mov --audio track.wav --target-ip 192.168.1.195

    # test locally against the included 3D simulator (cylinder_sim.py):
    python cylinder_sim.py            # in one terminal
    python movie_to_dmx.py show.mov --target-ip 127.0.0.1 --strips 16 --pixels 150

Run `python movie_to_dmx.py --help` for the full list of options.
"""

import argparse
import sys
import time

import cv2
import numpy as np
from stupidArtnet import StupidArtnet

# Audio libraries are optional — only imported when --audio is used.


# --- Argument parsing -------------------------------------------------------
def parse_args(argv=None):
    p = argparse.ArgumentParser(
        description="Stream a video file as Art-Net/DMX pixel data "
                    "(one universe per strip).",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )

    # Source media
    p.add_argument("video", help="path to the video file (e.g. show.mov)")
    p.add_argument("--audio", default=None,
                   help="optional audio file to play in sync (e.g. track.wav). "
                        "When set, audio becomes the master clock.")

    # Fixture geometry
    p.add_argument("--strips", type=int, default=16,
                   help="number of strips = number of Art-Net universes")
    p.add_argument("--pixels", type=int, default=150,
                   help="pixels (LEDs) per strip")

    # Network / Art-Net
    p.add_argument("--target-ip", default="127.0.0.1",
                   help="destination IP of the Art-Net node/controller. "
                        "127.0.0.1 = local simulator")
    p.add_argument("--source-ip", default=None,
                   help="local NIC IP to send from. Default: OS chooses")
    p.add_argument("--mirror-ip", default=None,
                   help="also send a copy here (e.g. 127.0.0.1 for the "
                        "simulator while sending to real hardware)")
    p.add_argument("--port", type=int, default=6454,
                   help="Art-Net UDP port")
    p.add_argument("--universe-base", type=int, default=0,
                   help="universe of the first strip. Use 1 if your "
                        "controller is 1-indexed")

    # Pixel mapping / color
    p.add_argument("--fit", choices=["auto", "resize", "exact"], default="auto",
                   help="how to map the video onto the strips x pixels grid. "
                        "auto: use as-is / transpose / else resize. "
                        "resize: always scale to fit. "
                        "exact: error out unless dimensions already match")
    p.add_argument("--color-order", default="RGB",
                   choices=["RGB", "RBG", "GRB", "GBR", "BRG", "BGR"],
                   help="channel order your LEDs expect (WS2812 is often GRB)")
    p.add_argument("--brightness", type=float, default=1.0,
                   help="master brightness multiplier (0.0-1.0)")
    p.add_argument("--gamma", type=float, default=1.0,
                   help="gamma correction (2.2 is typical for LEDs; "
                        "1.0 = off)")
    p.add_argument("--serpentine", action="store_true",
                   help="reverse pixel order on every other strip "
                        "(zig-zag / boustrophedon wiring)")

    # Playback
    p.add_argument("--fps", type=float, default=None,
                   help="override the video's frame rate")
    p.add_argument("--no-loop", action="store_true",
                   help="play once and exit instead of looping")

    return p.parse_args(argv)


# --- Video loading & mapping ------------------------------------------------
def fit_frame(frame, strips, pixels, mode):
    """Map a single RGB frame to (strips, pixels, 3)."""
    h, w = frame.shape[:2]
    if (h, w) == (strips, pixels):
        return frame
    if mode == "exact":
        sys.exit(f"ERROR: video is {h}x{w}, expected {strips}x{pixels} "
                 f"(use --fit resize or --fit auto to map automatically)")
    if mode == "auto":
        if (h, w) == (pixels, strips):          # strips stored as columns
            return frame.transpose(1, 0, 2)
    # resize (auto-fallback or explicit). cv2 size is (width, height).
    return cv2.resize(frame, (pixels, strips), interpolation=cv2.INTER_AREA)


def load_video(path, strips, pixels, fit):
    """Decode the whole video into (n_frames, strips, pixels, 3) uint8 RGB."""
    cap = cv2.VideoCapture(path)
    if not cap.isOpened():
        sys.exit(f"ERROR: could not open video '{path}'")
    fps = cap.get(cv2.CAP_PROP_FPS)
    frames = []
    while True:
        ok, frame = cap.read()
        if not ok:
            break
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)   # OpenCV decodes BGR
        frames.append(fit_frame(rgb, strips, pixels, fit))
    cap.release()
    if not frames:
        sys.exit(f"ERROR: no frames decoded from '{path}'")
    return np.ascontiguousarray(np.asarray(frames, dtype=np.uint8)), fps


def build_lut(brightness, gamma):
    """Precompute a 0-255 -> 0-255 lookup table for gamma + brightness."""
    x = np.arange(256, dtype=np.float32) / 255.0
    if gamma and gamma != 1.0:
        x = np.power(x, gamma)
    x = np.clip(x * brightness, 0.0, 1.0)
    return np.round(x * 255).astype(np.uint8)


def apply_mapping(video, args):
    """Apply color order, serpentine, gamma and brightness once, up front."""
    order = [{"R": 0, "G": 1, "B": 2}[c] for c in args.color_order]
    if order != [0, 1, 2]:
        video = video[..., order]
    if args.serpentine:
        video = video.copy()
        video[:, 1::2] = video[:, 1::2, ::-1]      # reverse pixels on odd strips
    lut = build_lut(args.brightness, args.gamma)
    if not np.array_equal(lut, np.arange(256, dtype=np.uint8)):
        video = lut[video]
    return np.ascontiguousarray(video)


# --- Art-Net senders --------------------------------------------------------
def make_senders(args):
    packet_size = args.pixels * 3
    bind = (args.source_ip, 0) if args.source_ip else None
    senders = [
        StupidArtnet(args.target_ip, args.universe_base + r, packet_size,
                     source_address=bind, port=args.port)
        for r in range(args.strips)
    ]
    mirror = [
        StupidArtnet(args.mirror_ip, args.universe_base + r, packet_size,
                     port=args.port)
        for r in range(args.strips)
    ] if args.mirror_ip else []
    return senders, mirror


def make_send_frame(video, senders, mirror, strips):
    def send_frame(idx):
        frame = video[idx]
        for r in range(strips):
            packet = frame[r].tobytes()        # one strip -> pixels*3 bytes RGB
            senders[r].send(packet)
            if mirror:
                mirror[r].send(packet)
    return send_frame


# --- Playback loops ---------------------------------------------------------
def play_wall_clock(send_frame, n_frames, fps, loop):
    """No audio: pace the video off the wall clock."""
    frame_interval = 1.0 / fps
    start = time.perf_counter()
    idx = 0
    while True:
        send_frame(idx)
        idx += 1
        if idx >= n_frames:
            if not loop:
                return
            idx = 0
            start = time.perf_counter()
        sleep = (start + idx * frame_interval) - time.perf_counter()
        if sleep > 0:
            time.sleep(sleep)


def play_audio_synced(send_frame, n_frames, duration, audio_path, loop):
    """Audio is the master clock; the video frame is chosen from the audio's
    real playback position, so the two can never drift apart."""
    import sounddevice as sd
    import soundfile as sf

    audio, sr = sf.read(audio_path, dtype="float32", always_2d=True)
    n_audio = len(audio)
    print(f"audio: {n_audio / sr:.2f}s @ {sr}Hz  ({audio.shape[1]} ch)")
    if abs(n_audio / sr - duration) > 0.05:
        print(f"WARNING: audio/video lengths differ by "
              f"{abs(n_audio / sr - duration) * 1000:.0f} ms -> they will be "
              f"time-stretched to match. Re-export them to equal length.")

    pos = 0                          # current audio frame written, wraps on loop
    done = False

    def callback(outdata, frames, time_info, status):
        nonlocal pos, done
        i = 0
        while i < frames:
            n = min(frames - i, n_audio - pos)
            outdata[i:i + n] = audio[pos:pos + n]
            pos += n
            if pos >= n_audio:
                if not loop:
                    outdata[i + n:] = 0
                    done = True
                    raise sd.CallbackStop
                pos = 0
            i += n

    stream = sd.OutputStream(samplerate=sr, channels=audio.shape[1],
                             callback=callback)
    stream.start()
    lat = int(stream.latency * sr)   # frames the buffer runs ahead of speakers
    last = -1
    while not done:
        audible = (pos - lat) % n_audio
        idx = min(int(audible / n_audio * n_frames), n_frames - 1)
        if idx != last:
            last = idx
            send_frame(idx)
        time.sleep(0.001)            # poll the audio clock ~1 kHz; cheap
    stream.stop()
    stream.close()


# --- Main -------------------------------------------------------------------
def main(argv=None):
    args = parse_args(argv)

    video, src_fps = load_video(args.video, args.strips, args.pixels, args.fit)
    video = apply_mapping(video, args)
    n_frames = len(video)

    fps = args.fps or src_fps
    if not fps or fps <= 0:
        sys.exit("ERROR: could not determine fps; pass --fps explicitly")
    duration = n_frames / fps
    print(f"video: {n_frames} frames @ {fps:.3f} fps  ({duration:.2f}s)  "
          f"-> {args.strips} strips x {args.pixels} px  to {args.target_ip}")

    senders, mirror = make_senders(args)
    send_frame = make_send_frame(video, senders, mirror, args.strips)
    loop = not args.no_loop

    try:
        if args.audio:
            play_audio_synced(send_frame, n_frames, duration, args.audio, loop)
        else:
            play_wall_clock(send_frame, n_frames, fps, loop)
    except KeyboardInterrupt:
        pass
    finally:
        # Blackout so the fixture doesn't freeze on the last frame.
        black = bytes(args.pixels * 3)
        for s in senders + mirror:
            try:
                s.send(black)
            except Exception:
                pass
    print("\nstopped.")


if __name__ == "__main__":
    main()
