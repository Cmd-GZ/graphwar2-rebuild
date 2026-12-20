#!/usr/bin/env python3
"""Compare logical texture paths, Godot cache reuse and decoded buffers on both clients."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess

import frame_capture as capture
from build_client import check_engine_output
from godot_pair import GODOT, REPO_ROOT, isolated_home, pair
from self_audit_live import find_free_display_num


SCENE = r'''extends SceneTree

func _initialize():
    call_deferred("run")

func cached(paths):
    var names = []
    for p in paths:
        if ResourceLoader.has_cached(p):
            names.append(p)
    return names

func run():
    var paths = OS.get_environment("GW2_TEXTURE_PATHS").split(",", false)
    print("BEFORE ", JSON.stringify(cached(paths)))
    var scene = load(ProjectSettings.get_setting("application/run/main_scene"))
    print("LOADED ", JSON.stringify(cached(paths)))
    var main = scene.instantiate()
    scene = null
    print("SCENE ", JSON.stringify(cached(paths)))
    root.add_child(main)
    current_scene = main
    print("MOUNTED ", JSON.stringify(cached(paths)))
    for i in 3:
        await process_frame
    print("READY ", JSON.stringify(cached(paths)))
    var retained = {}
    for p in paths:
        if not ResourceLoader.exists(p):
            push_error("Missing texture: " + p)
            quit(2)
            return
        var tex = ResourceLoader.load(p, "Texture2D")
        if not tex:
            quit(3)
            return
        var pic = tex.get_image()
        if not pic or pic.is_empty():
            quit(4)
            return
        var ctx = HashingContext.new()
        ctx.start(HashingContext.HASH_SHA256)
        ctx.update(pic.get_data())
        var same = tex == ResourceLoader.load(p)
        var alias = p.replace("//no_hat", "/no_hat")
        print("TEX ", JSON.stringify([p, tex.resource_path, same, pic.get_width(), pic.get_height(),
            pic.get_format(), pic.get_mipmap_count(), ctx.finish().hex_encode(), p == alias or retained.get(alias) == tex]))
        retained[p] = tex
    print("DONE")
    quit()
'''


def texture_names():
    path = REPO_ROOT / "rsc/MANIFEST.tsv"
    names = [line.split("\t", 1)[0] for line in path.read_text(encoding="utf-8").splitlines()[1:]]
    paths = ["res://" + n.removesuffix(".import") for n in names
             if n.endswith(".svg.import") and not n.startswith("addons/")]
    assert len(paths) == len(set(paths)) == 142
    return sorted(paths) + ["res://hats//no_hat.svg"]


def observe(home, program, script, display):
    paths = texture_names()
    env = dict(isolated_home(home), GW2_TEXTURE_PATHS=",".join(paths), DISPLAY=display,
               LP_NUM_THREADS="3", **capture.MESA_ENV)
    env.pop("WAYLAND_DISPLAY", None)
    env.pop("DBUS_SESSION_BUS_ADDRESS", None)
    cmd = [*program, "--display-driver", "x11", "--rendering-method", "gl_compatibility",
           "--audio-driver", "Dummy", "--windowed", "--resolution", "768x464", "--max-fps", "40",
           "--disable-crash-handler", "--script", script, "--", "--broker-address=127.0.0.1:9",
           "--logger-port=0", "--crash-report-address=127.0.0.1:9"]
    proc = subprocess.run(cmd, cwd=home, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, timeout=45, text=True)
    output = proc.stdout
    if proc.returncode or "ERROR:" in output or "panicked at" in output or "DONE" not in output:
        raise RuntimeError(f"{home.name} rc={proc.returncode} {output[-1359:]}")

    def items(prefix):
        return [json.loads(line[len(prefix):]) for line in output.splitlines() if line.startswith(prefix)]

    checkpoints = {}
    for name in ("BEFORE", "LOADED", "SCENE", "MOUNTED", "READY"):
        checkpoints[name], = items(name + " ")
    return checkpoints, items("TEX ")


def check(result):
    caches, images = result
    paths = texture_names()
    assert [row[0] for row in images] == paths
    assert all(caches[name] == caches["SCENE"] for name in ("MOUNTED", "READY"))
    assert caches["BEFORE"] == [] and len(caches["LOADED"]) == 30
    assert set(caches["LOADED"]) < set(caches["SCENE"])
    unloaded = {"basic_soldier", "view_single_function", "hide_extra_buttons",
                "skins/cyan", "skins/reference", "faces/reference"}
    missing = {f"res://{stem}.svg" for stem in unloaded}
    assert caches["SCENE"] == [p for p in paths if p not in missing], caches
    for path, logical, same, width, height, fmt, mipmaps, digest, alias in images:
        assert logical == path.replace("hats//", "hats/") and same and alias, (path, logical)
        assert width > 0 and height > 0 and mipmaps >= 0 and fmt >= 0 and len(digest) == 64, path


def check_reimport(work, client):
    # The first scan registers the extension. The second starts with it already loaded.
    stage = work / "import-client"
    if not (client / "project.godot").is_file() or client.resolve() in work.parents:
        raise ValueError(f"Expected a Godot client directory, got {client}")
    shutil.copytree(client, stage, ignore=shutil.ignore_patterns(".godot"))
    env = isolated_home(work / "import-home")
    for phase in ("first", "again"):
        log = work / f"{phase}.log"
        proc = subprocess.run([GODOT, "--headless", "--path", stage, "--import"], env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=120)
        log.write_text(proc.stdout, encoding="utf-8")
        check_engine_output(phase, log, proc.returncode, proc.stdout)
    print("Clean and repeated imports passed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    parser.add_argument("--reimport", action="store_true", help="import a clean copy twice before comparing")
    args = parser.parse_args()
    with pair(args.client) as (work, original, rebuilt):
        if args.reimport:
            check_reimport(work, args.client)
        script = work / "textures.gd"
        script.write_text(SCENE, encoding="utf-8")
        # Image readback needs a renderer. The headless dummy renderer has no pixels.
        xvfb, display, env, log = capture.start_xvfb(find_free_display_num(192, 240), work / "display.log")
        try:
            assert capture.wait_display(display, env)
            expected = observe(work / "original", original, script, display)
            actual = observe(work / "rebuild", rebuilt, script, display)
        finally:
            capture.kill_proc(xvfb)
            log.close()
        check(expected)
        for name, paths in expected[0].items():
            assert paths == actual[0][name], (name, "cache difference", sorted(set(paths) ^ set(actual[0][name])))
        print("Cache hits", {k: len(v) for k, v in expected[0].items()})
        for a, b in zip(expected[1], actual[1], strict=True):
            assert a == b, (a, b)
        print("142 SVG paths and one alias matched, including cache identity and decoded image hashes")


if __name__ == "__main__":
    main()
