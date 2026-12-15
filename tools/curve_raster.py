#!/usr/bin/env python3
"""Measure real replay curve pixels, or check a local build against recorded RGB digests.

Use an isolated Xvfb at 1920x1160 (docs/16-client.md). Capture needs frida
and xdotool. Reading PNGs needs Pillow, which can run in a separate Python.
No game files or captured frames are written to the repository fixtures.
"""
import argparse
import csv
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import time

import frame_capture as fc

REFERENCE = Path(fc.REPO) / "fixtures/curve_raster_truth.tsv"
REPLAY = "1793897298"
FIELDS = "tick ftick points x0 y0 x1 y1 colored edge rgb_sha256".split()

# Linux 2.0.60. Read the player's integer tick and the actual arguments from
# GraphwarPlane::draw at 0x4b69ec. The call pushes the return address, making
# draw's [rsp+0x130] fractional tick [rsp+0x138] at update_function entry.
READ_FRAME = """
const m = Process.getModuleByName("libgraphwarrust.so");
let state = {tick: null, count: 0, frame: null};
Interceptor.attach(m.base.add(0x3d7380), {
  onEnter(args) { this.player = args[0]; },
  onLeave() { state.tick = this.player.add(0x58).readU32(); state.count++; }
});
Interceptor.attach(m.base.add(0x498c70), {
  onEnter(args) {
    state.frame = {id: args[1].toInt32(), ftick: this.context.rsp.add(0x138).readDouble(),
      tick: this.context.rsp.add(0x124).readU32(), len: args[3].toInt32(),
      written: args[4].toInt32(), rgb: args[5].toInt32()};
  }
});
Interceptor.attach(m.base.add(0x498b70), {
  onEnter(args) { send({remove: args[1].toInt32(), tick: state.tick}); state.frame = null; }
});
rpc.exports = { read() { return state; } };
"""


@contextmanager
def playback(out, probe, seed=None):
    import frida

    if any(out.iterdir()):
        raise ValueError("use a new, empty capture directory")
    library = Path(fc.GAME_DIR) / "libgraphwarrust.so"
    if hashlib.sha256(library.read_bytes()).hexdigest() != "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187":
        raise ValueError("the trace offsets require the recorded Linux 2.0.60 build")
    # The list order and screen positions are the same as --flow replay --seed-replays.
    display = os.environ["DISPLAY"]
    home = str(out / "home")
    if seed is None:
        fc.seed_replays("original", home)
    else:
        fc.seed_replays("original", home, seed.parent, (seed.name,))
    proc, env, title, log = fc.start_game(
        "original", display, home, str(out / "orig.log"),
        ["--display-driver", "x11", "--audio-driver", "Dummy", "--max-fps", "60"])
    try:
        win = fc.wait_window(display, env, title)
        if not win:
            raise ValueError("no game window, check orig.log")
        geo = fc.window_geometry(win, env)
        if tuple(geo[k] for k in ("X", "Y", "WIDTH", "HEIGHT")) != ("0", "0", "1920", "1160"):
            raise ValueError(f"unexpected window geometry {geo}")
        time.sleep(1.5)
        session = frida.attach(proc.pid)
        script = session.create_script(probe)
        script.on("message", lambda msg, _: print(msg))
        script.load()
        sample = script.exports_sync.read
        try:
            fc.click(env, fc.REPLAYS_BTN, 1.25)
            fc.click(env, fc.REPLAY_ROW1_PLAY["original"], 1.2)
            yield env, win, sample
        finally:
            script.unload()
            session.detach()
    finally:
        fc.kill_proc(proc)
        log.close()


def capture(out):
    with playback(out, READ_FRAME) as (env, win, sample):
        if sample()["tick"] != 558:
            raise ValueError("expected the first checkpoint of 1793897298")
        # UI latency can change the pause time. Record the stable sub-tick,
        # never infer a point count from a requested time or wall clock.
        for target in (776, 1100, 1860, 2060):
            fc.click(env, (148, 629), 0.3)
            deadline = time.monotonic() + 22
            while sample()["tick"] < target:
                if time.monotonic() > deadline:
                    raise ValueError("replay did not advance")
                time.sleep(0.07)
            fc.click(env, (148, 629), 0.35)
            a = sample()
            time.sleep(0.35)
            b = sample()
            tick = a["tick"]
            if (a["count"] >= b["count"] or tick != b["tick"] or not a["frame"]
                    or a["frame"] != b["frame"] or a["frame"]["tick"] != tick):
                raise ValueError("playback or drawing did not settle")
            print(a)
            fc.snap(env, win, str(out / f"{tick}.png"))
            (out / f"{tick}.json").write_text(json.dumps(a) + "\n", encoding="utf-8")


def region(path, rect):
    from PIL import Image

    with Image.open(path) as img:
        if img.size != (1920, 1160):
            raise ValueError(f"wrong dimensions for {path}: {img.size}")
        return img.convert("RGB").crop(rect).tobytes()


def metrics(rgb):
    # Neutral grid + one curve (r=125, g=104, b=0). Partial coverage produces
    # values near 31, 63 and 94 on this background. Hash every RGB pixel,
    # including the neutral grid, so matching counts alone cannot pass.
    chroma = [max(p) - min(p) for p in zip(rgb[::3], rgb[1::3], rgb[2::3])]
    return sum(c > 0 for c in chroma), sum(0 < c < 125 for c in chroma), hashlib.sha256(rgb).hexdigest()


def measure(out):
    rows = []
    for path in sorted(out.glob("[0-9]*.json"), key=lambda p: int(p.stem)):
        tick = int(path.stem)
        frame = json.loads(path.read_text(encoding="utf-8"))["frame"]
        start = 615 if tick < 1440 else 1550
        if (frame["id"] != 230 or frame["rgb"] != 26749 or frame["tick"] != tick
                or int(frame["ftick"]) != tick or frame["len"] != 20001
                or frame["written"] != int((frame["ftick"] - start) * 30)):
            raise ValueError(f"inconsistent original frame {path}")
        rect = (811, 675, 869, 775) if tick < 900 else (871, 410, 1160, 846)
        stats = metrics(region(path.with_suffix(".png"), rect))
        if not stats[1]:
            raise ValueError(f"no intermediate coverage {path}")
        rows.append([tick, frame["ftick"], frame["written"], *rect, *stats])
    if len(rows) != 4:
        raise ValueError("expected four original frames")
    writer = csv.writer(sys.stdout, delimiter="\t", lineterminator="\n")
    writer.writerow(FIELDS)
    writer.writerows(rows)


def render_rebuild(out, replay, expectations, compatibility=False):
    engine = os.path.abspath(fc.GODOT)
    args = [engine, "--path", fc.CLIENT, "--display-driver", "x11", "--resolution", "1920x1160",
            "--position", "0,0", "--audio-driver", "Dummy", "--max-fps", "60"]
    if compatibility:
        args += ["--rendering-method", "gl_compatibility"]
    args += ["--script", str(Path(__file__).with_name("curve_frame.gd").resolve()), "--",
             str(replay), str(out)]
    for tick, item in expectations:
        args += [str(tick), str(item)]
    with TemporaryDirectory(dir=out) as tmp:
        env = dict(os.environ, HOME=tmp, XDG_DATA_HOME=tmp + "/data",
                   XDG_CACHE_HOME=tmp + "/cache", XDG_CONFIG_HOME=tmp + "/config")
        result = subprocess.run(args, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, timeout=100)
    print(result.stdout, end="")
    if result.returncode or "ERROR:" in result.stdout or "CAPTURE_DONE" not in result.stdout:
        raise ValueError("replay render failed")


def check(out, reference, compatibility):
    with reference.open(encoding="utf-8") as src:
        rows = list(csv.DictReader(src, delimiter="\t"))
    if len(rows) != 4 or len({row["tick"] for row in rows}) != 4:
        raise ValueError("expected four distinct ticks")
    render_rebuild(out, Path(fc.SNAPSHOT) / REPLAY,
                   [(r["ftick"], r["points"]) for r in rows], compatibility)
    matched = True
    for row in rows:
        tick = row["tick"]
        rect = tuple(int(row[k]) for k in ("x0", "y0", "x1", "y1"))
        colored, edge, digest = metrics(region(out / (tick + ".png"), rect))
        same = (digest == row["rgb_sha256"] and colored == int(row["colored"]) and edge == int(row["edge"]))
        print(f"{tick} colored={colored} edge={edge} RGB={'equal' if same else 'different'}")
        matched &= same
    if not matched:
        raise ValueError("curve raster differs from the recorded frames")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("capture", "measure", "check"))
    parser.add_argument("directory", type=Path, help="local frame directory (not committed)")
    parser.add_argument("--reference", type=Path, default=REFERENCE, help="TSV to compare in check mode")
    parser.add_argument("--compatibility", action="store_true", help="force OpenGL for a negative control")
    args = parser.parse_args()
    out = args.directory.resolve()
    out.mkdir(parents=True, exist_ok=True)
    if args.mode != "measure":
        replay = Path(fc.SNAPSHOT) / REPLAY
        if hashlib.sha256(replay.read_bytes()).hexdigest() != "f5bc8713c4080dd3e520238111bfd5ba29c11a93c221bddc297ee06112f280f0":
            raise ValueError("expected frozen replay 1793897298")
    if args.mode == "capture":
        capture(out)
    elif args.mode == "measure":
        measure(out)
    else:
        check(out, args.reference, args.compatibility)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        sys.exit(str(error))
