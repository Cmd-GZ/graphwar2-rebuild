#!/usr/bin/env python3
"""Replay captured draw calls for two endpoints in an isolated Godot project.

The comparison covers one trajectory, axes and border. No explosion, actors,
full window or physics simulation. The host must provide Xvfb and a software
renderer. Set VK_DRIVER_FILES to the Mesa CPU driver for the Vulkan checks.
"""

import argparse
import gc
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from axis_drawer_live import Axis
from function_draw_reveal import ops_named
import function_replay_edges as e


def capture(player):
    assert set(e.replay.player_elf_machines([player]).values()) == {62}
    events, _, live, loaded = e.replay.observed_vectors()
    modes = [v["axis_mode"] for tag, v in events if tag == "AxisModeInfo"]
    assert modes and modes[-1] == "EveryUnit"
    mode = 3
    a = e.draw(player, 94, loaded[94], events, False, axis=mode)
    gc.collect()
    b = e.draw(player, 94, live[94], events, False, axis=mode)
    gc.collect()
    e.compare(a, b, 535)
    t, q = e.last(535)
    assert (t, q) == (88, 13888889)
    pre, post = (t, q - 1), (t, q)
    traces = {}
    for size, history in [(534, a), (535, b)]:
        snap = [
            (x, ns, ops) for (x, ns), ops in sorted(history.items()) if (x, ns) <= post
        ]
        assert snap[-2][:2] == pre and snap[-1][:2] == post
        assert len(snap) == 21
        assert sum(len(ops_named(v, "add")) for _, _, v in snap) == size
        traces[str(size)] = snap
    assert traces["534"][:-1] == traces["535"][:-1]
    axis_ops = []
    for source in (None, player):
        axis = Axis(source)
        axis.make("create")
        axis_ops.append(axis.run(mode, (750, 450)))
        axis.drop()
        del axis
        gc.collect()
    assert len(axis_ops[0]) == 104 and axis_ops[0] == axis_ops[1]
    traces["axis"] = axis_ops[0]
    print("axis operations", len(axis_ops[0]), axis_ops[0][:2])
    raw = json.dumps(traces, separators=(",", ":")).encode("ascii")
    print("streams", sha256(raw).hexdigest())
    assert (
        sha256(raw).hexdigest()
        == "075f429228d904a777df975ac462c073efaac87bce953fce8fe2acae5d5810cb"
    )
    return raw


def compare(one, two, width):
    aa, bb = (memoryview(s).cast("I") for s in (one, two))
    changes = []
    for i, (a, b) in enumerate(zip(aa, bb, strict=True)):
        if a != b:
            changes.append(
                (
                    i % width,
                    i // width,
                    one[4 * i : 4 * i + 4].hex(),
                    two[4 * i : 4 * i + 4].hex(),
                )
            )
    return changes


def measure(folder, prefix):
    width, height = 750, 450
    images = [(folder / f"{prefix}-{i}.rgba").read_bytes() for i in range(6)]
    assert all(len(im) == width * height * 4 for im in images)
    # Two runs, each sampled at tick 82 and on either side of the tick 88 discontinuity.
    early, before, saved, early2, before2, live = images
    assert early == early2
    assert before == before2 == saved
    assert early != before

    early_changes = compare(early, before, width)
    assert len(early_changes) >= 25 and all(
        355 <= x <= 399 and 21 <= y <= 31 for x, y, _, _ in early_changes
    ), early_changes[:4]
    # Trajectory starts near x=436 and moves left. The line and heads have the same color.
    assert (
        sum(
            1
            for x in range(372, 421)
            if before[(26 * width + x) * 4 + 2] - before[(26 * width + x) * 4 + 1] > 50
        )
        >= 20
    )
    changes = compare(saved, live, width)
    assert all(357 <= x <= 367 and 22 <= y <= 30 for x, y, _, _ in changes), changes[:8]
    print(
        "Renderer",
        prefix,
        "control pixels",
        len(early_changes),
        "boundary pixels",
        len(changes),
    )
    for name, im in zip(("early", "loaded", "live"), (early, saved, live), strict=True):
        print(name, sha256(im).hexdigest())
    for row in changes:
        print(*row)


PROJECT = """config_version=5

[application]
config/name="Curve endpoints"
boot_splash/show_image=false
boot_splash/bg_color=Color(0.054902, 0.145098, 0.109804, 1)

[display]
window/size/viewport_width=750
window/size/viewport_height=450
window/size/resizable=false
window/vsync/vsync_mode=0

[rendering]
environment/defaults/default_clear_color=Color(0.054902, 0.145098, 0.109804, 1)
textures/canvas_textures/default_texture_filter=2
anti_aliasing/quality/msaa_2d={msaa}
"""


def render(godot, raw, driver, msaa):
    with tempfile.TemporaryDirectory(prefix="curve-") as tmp:
        folder = Path(tmp)
        (folder / "project.godot").write_text(PROJECT.format(msaa=msaa))
        (folder / "streams.json").write_bytes(raw)
        shutil.copyfile(Path(__file__).with_suffix(".gd"), folder / "replay.gd")
        env = os.environ.copy()
        for key in (
            "DISPLAY",
            "WAYLAND_DISPLAY",
            "XAUTHORITY",
            "DBUS_SESSION_BUS_ADDRESS",
        ):
            env.pop(key, None)
        for name in (
            "HOME",
            "TMPDIR",
            "XDG_RUNTIME_DIR",
            "XDG_CACHE_HOME",
            "XDG_CONFIG_HOME",
            "XDG_DATA_HOME",
        ):
            path = folder / name
            path.mkdir(mode=0o700)
            env[name] = str(path)
        env.update(
            LIBGL_ALWAYS_SOFTWARE="1",
            GALLIUM_DRIVER="llvmpipe",
            __GLX_VENDOR_LIBRARY_NAME="mesa",
        )
        method = "forward_plus" if driver == "vulkan" else "gl_compatibility"
        proc = subprocess.run(
            [
                "xvfb-run",
                "-d",
                "-s",
                "-screen 0 900x600x24 -nolisten tcp",
                "timeout",
                "45s",
                str(godot),
                "--display-driver",
                "x11",
                "--rendering-driver",
                driver,
                "--rendering-method",
                method,
                "--audio-driver",
                "Dummy",
                "--accessibility",
                "disabled",
                "--path",
                ".",
                "--script",
                "res://replay.gd",
                "--",
                driver,
                str(msaa),
            ],
            cwd=folder,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        print(proc.stdout, end="")
        proc.check_returncode()
        log = proc.stdout.splitlines()
        assert "ERROR" not in proc.stdout and "CHECK six buffers" in log
        (line,) = (r for r in log if r.startswith("display="))
        assert "device=llvmpipe" in line and f"driver={driver} " in line
        measure(folder, driver)


def main():
    p = argparse.ArgumentParser(allow_abbrev=False, description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, required=True)
    p.add_argument("--godot", type=Path, required=True)
    p.add_argument("--driver", choices=("vulkan", "opengl3"), required=True)
    a = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    if a.driver == "vulkan" and not os.environ.get("VK_DRIVER_FILES"):
        p.error("set VK_DRIVER_FILES to the Mesa CPU ICD manifest")
    godot = a.godot.resolve(strict=True)
    raw = capture(a.player)
    for msaa in (0, 2) if a.driver == "vulkan" else (2,):
        render(godot, raw, a.driver, msaa)


if __name__ == "__main__":
    main()
