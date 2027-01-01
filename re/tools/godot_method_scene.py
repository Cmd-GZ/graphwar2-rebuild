#!/usr/bin/env python3
"""Read actual Linux ClassDB order and compare two mouse gestures in a blank project.

The root and setup instances stay outside the tree. Only the button enters it.
Method IDs can vary with registration of other classes, so keep them for
diagnostics and check their ordering within each class.
"""

import argparse
from collections import Counter
from hashlib import file_digest
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile

from gdext_method_order import BEFORE, ORIGINAL
from godot_pair import FILES, GAME, GODOT, REPO_ROOT, ROOT
from itch_reference import require
from pending_state_history import check_producer
from player_machine import player_elf_machines

ENGINE = "8d106cbe6144c2dc7e881d61d2429c1a8a76e6b22ef48bd5e48dcf934953f71e"
SCRIPT = r"""extends SceneTree
# Probe these player classes without any client scene, asset pack or live game.
const CLASSES := ["GraphwarButton", "GraphwarRootNode", "GraphwarSetupControl"]
const OBSERVE := ["button_up", "button_down", "pressed"]

class Stubs extends ResourceFormatLoader:
    var paths := {}
    func _get_recognized_extensions() -> PackedStringArray:
        return PackedStringArray(["svg", "tscn"])
    func _handles_type(kind: StringName) -> bool:
        return kind in ["", "Texture2D", "Resource", "PackedScene"]
    func _get_resource_type(path: String) -> String:
        if path.ends_with(".svg"):
            return "Texture2D"
        if path in ["res://team1_entry.tscn", "res://team2_entry.tscn"]:
            return "PackedScene"
        return ""
    func _exists(path: String) -> bool:
        return _get_resource_type(path) != ""
    func _load(path: String, _original: String, _threads: bool, _mode: int) -> Variant:
        var kind := _get_resource_type(path)
        paths[path] = kind
        match kind:
            "Texture2D": return PlaceholderTexture2D.new()
            "PackedScene": return PackedScene.new()
            _: return ERR_FILE_NOT_FOUND

func _initialize():
    run.call_deferred()

func names(items: Array) -> Array:
    return items.map(func(x): return str(x.name))

func inventory(obj: Object) -> Dictionary:
    var cls := obj.get_class()
    var methods := ClassDB.class_get_method_list(cls, true)
    var own := names(methods)
    var fields := names(ClassDB.class_get_signal_list(cls, true))
    var signals := names(obj.get_signal_list())
    var instance := obj.get_method_list().filter(func(x): return x.name in own)
    return {
        "class": cls, "parent": ClassDB.get_parent_class(cls),
        "methods": own, "ids": methods.map(func(x): return x.id),
        "instance_methods": names(instance), "instance_ids": instance.map(func(x): return x.id),
        "signals": fields, "instance_signals": signals,
    }

var phase := ""
var observed := []
func capture(kind: String):
    observed.append([phase, kind])

func gesture(btn: Button, outside: bool) -> Dictionary:
    observed.clear()
    var pt := btn.get_global_rect().get_center()
    var hit := []
    for down in [true, false]:
        phase = "move"
        if not down and outside:
            pt.x = btn.get_global_rect().end.x + 8
        var motion := InputEventMouseMotion.new()
        motion.position = pt
        motion.global_position = pt
        motion.button_mask = 0 if down else MOUSE_BUTTON_MASK_LEFT
        root.push_input(motion, true)
        hit.append(root.gui_get_hovered_control() == btn)
        var ev := InputEventMouseButton.new()
        ev.position = pt
        ev.global_position = pt
        ev.button_index = MOUSE_BUTTON_LEFT
        ev.button_mask = MOUSE_BUTTON_MASK_LEFT if down else 0
        ev.pressed = down
        phase = "press" if down else "release"
        root.push_input(ev, true)
    return {"hit": hit, "events": observed.duplicate(true), "still_down": btn.button_pressed}

func run():
    root.size = Vector2i(400, 256)
    var stubs := Stubs.new()
    ResourceLoader.add_resource_format_loader(stubs, true)
    var table := {}
    var btn: Button
    for cls in CLASSES:
        var obj := ClassDB.instantiate(cls) as Node
        if obj == null or obj.get_class() != cls:
            push_error("Bad instance: " + cls)
            quit(2)
            return
        table[cls] = inventory(obj)
        if cls == "GraphwarButton":
            btn = obj
        else:
            obj.free() # no _ready for root/setup, no broker, no match
    ResourceLoader.remove_resource_format_loader(stubs)
    btn.position = Vector2(40, 40)
    btn.size = Vector2(180, 70)
    root.add_child(btn)
    await process_frame
    var links := {}
    for kind in OBSERVE:
        links[kind] = btn.is_connected(kind, Callable(btn, kind))
        if btn.connect(kind, capture.bind(kind)) != OK:
            push_error("Failed to observe " + kind)
            quit(3)
            return
    var result := {
        "tables": table, "links": links, "action_mode": btn.action_mode,
        "inside": gesture(btn, false), "outside": gesture(btn, true),
        "stubs": stubs.paths.values().count("Texture2D"),
        "scenes": stubs.paths.values().count("PackedScene"),
    }
    btn.free()
    print("CLASSDB_RESULT ", JSON.stringify(result))
    quit(0)
"""
fixture = ROOT / "fixtures/classdb_truth.jsonl"
buttons = list(ORIGINAL["GraphwarButton"])
accessors = [
    "get_input_text",
    "set_input_text",
    "get_long_press_input_text",
    "set_long_press_input_text",
]
api = {
    r["name"]: r
    for r in map(json.loads, fixture.read_text().splitlines())
    if r.get("name") in ORIGINAL
}


def sha(path):
    with path.open("rb") as src:
        return file_digest(src, "sha256").hexdigest()


def run(lib, digest):
    with tempfile.TemporaryDirectory(dir=REPO_ROOT / ".agent-work") as tmpdir:
        temp = Path(tmpdir)
        home, work = temp / "home", temp / "project"
        home.mkdir()
        work.mkdir()
        (work / "project.godot").write_text(
            'config_version=5\n[application]\nconfig/name="ClassDB check"\n'
        )
        (work / "probe.gdextension").write_text(
            '[configuration]\nentry_symbol="gdext_rust_init"\ncompatibility_minimum="4.1"\n[libraries]\nlinux.x86_64="res://probe.so"\n'
        )
        (work / ".godot").mkdir()
        (work / ".godot/extension_list.cfg").write_text("res://probe.gdextension\n")
        (work / "probe.gd").write_text(SCRIPT)
        copy = Path(shutil.copy(lib, work / "probe.so"))
        require(sha(copy) == digest, "library digest")
        env = {
            "HOME": str(home),
            "PATH": "/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "USER": "local",
            "TMPDIR": str(temp),
            "GODOT_SILENCE_ROOT_WARNING": "1",
            "GW2_BROKER_ADDR": "off",
        }
        for field in ["CONFIG", "DATA", "CACHE", "STATE"]:
            env[f"XDG_{field}_HOME"] = str(home / field)
        env["XDG_RUNTIME_DIR"] = str(home)
        cmd = [
            GODOT,
            "--headless",
            "--disable-crash-handler",
            "--path",
            work,
            "--script",
            "res://probe.gd",
            "--",
            "--logger-port",
            "0",
        ]

        proc = subprocess.run(
            cmd,
            cwd=work,
            env=env,
            timeout=30,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        text = proc.stdout
        rows = [
            json.loads(x.removeprefix("CLASSDB_RESULT "))
            for x in text.splitlines()
            if x.startswith("CLASSDB_RESULT ")
        ]
        require(
            proc.returncode == 0
            and len(rows) == 1
            and not any(k in text for k in ["ERROR:", "WARNING:", "panic", "FATAL:"]),
            text[:1300],
        )
        return rows[0]


def validate(row, baseline):
    expected = BEFORE if baseline else ORIGINAL
    tables = row.pop("tables")
    assert tables.keys() == expected.keys() == api.keys()
    for cls, tbl in tables.items():
        # The original fixture is sorted by name. Use it only for inventory.
        assert tbl["class"] == cls and tbl["parent"] == api[cls]["base"]
        assert sorted(tbl["methods"]) == sorted(api[cls]["methods"])
        order = list(expected[cls])
        if cls == "GraphwarButton":
            order += accessors
        assert tbl["methods"] == tbl["instance_methods"] == order, cls
        assert tbl["ids"] == tbl["instance_ids"] == sorted(set(tbl["ids"]))
        assert len(tbl["ids"]) == len(tbl["methods"])
        assert tbl["signals"] == list(api[cls]["signals"]) == []
        observed = [name for name in tbl["instance_signals"] if name in buttons]
        assert observed == (buttons if cls == "GraphwarButton" else [])
    assert row["stubs"] == 118 and row["scenes"] == 2
    assert row["links"] == dict.fromkeys(buttons, True) and row["action_mode"] == 1
    press = ["press", "button_down"]
    click = ["release", "pressed"]
    release = ["release", "button_up"]
    assert row["inside"] == dict(hit=[True, True], events=[press, click, release], still_down=False)
    assert row["outside"] == dict(hit=[True, False], events=[press, release], still_down=False)

    signature = tuple((cls, tuple(tables[cls]["ids"])) for cls in sorted(tables))
    for tbl in tables.values():
        del tbl["ids"], tbl["instance_ids"]
    return signature, tables, row


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--linux96v0", type=Path, required=True)
    ap.add_argument("--linux99", type=Path, required=True)
    ap.add_argument("--runs", type=int, default=3)
    args = ap.parse_args()
    require(
        __debug__ and args.runs >= 1,
        "enable assertions and supply positive repeat count",
    )
    require(
        {n for _, n in socket.if_nameindex()} == {"lo"},
        "private loopback-only namespace required",
    )
    require(sha(GODOT) == ENGINE, "Godot engine digest")
    os.umask(0o077)
    (REPO_ROOT / ".agent-work").mkdir(exist_ok=True)
    images = {
        p + "-" + v: getattr(args, p) / (v + ".so")
        for p in ("linux96v0", "linux99")
        for v in ("baseline", "candidate")
    }
    require(
        set(player_elf_machines(images.values()).values()) == {62},
        "Linux x86_64 builds",
    )
    ref = "libgraphwarrust.so"
    for label, lib in {"original": GAME / ref, **images}.items():
        digest = FILES[ref] if label == "original" else sha(lib)
        if label != "original":
            check_producer(label.split("-")[0], lib.read_bytes())
        ids = Counter()
        for i in range(args.runs):
            key, tables, gestures = validate(run(lib, digest), label.endswith("baseline"))
            ids[key] += 1
            if label == "original" and i == 0:
                original = tables, gestures
                print("Original gestures", gestures)
            require(gestures == original[1], (label, "gesture"))
            if not label.endswith("baseline"):
                require(tables == original[0], (label, "method and signal order"))
        print(
            label,
            digest,
            "ClassDB and button runs",
            args.runs,
            "ID sequences",
            len(ids),
        )
        for key, n in ids.items():
            print(n, *(f"{cls}={numbers[0]}..{numbers[-1]}" for cls, numbers in key))


if __name__ == "__main__":
    main()
