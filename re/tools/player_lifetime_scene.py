#!/usr/bin/env python3
"""Check player-page construction, revisits and scene disposal on Linux.

Use a loopback-only private namespace. Both children get new synthetic profiles.
Observe Godot identities and signals, never Rust reference counts.
"""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import subprocess

import godot_pair as gp
from player_profile_scene import profile


SCENE = r'''extends SceneTree

class FakeAdHolder extends Control:
    signal ad_loaded
    var ad_size := Vector2i.ZERO
    func create_ad_view(): pass
    func destroy_ad_view(): pass

const PROFILE := "user://player.config"
const GRIDS := ["SkinsVbox", "FacesVbox", "HatsVbox"]
const SHOP := "res://shop_button_entry.tscn"
var scene
var page
var menu
var field
var showcase
var iap
var tracked := {}
var node_refs := {}
var exit_count := {}
var events := []
var permission_before := 0
var skin_block
var pending_block
var boxes := []
var births := []
var shop_refs := {}

# Hold weak references only. The strong result goes out of scope on return.
func shop_state():
    var cached = ResourceLoader.has_cached(SHOP)
    if cached:
        var pack = ResourceLoader.get_cached_ref(SHOP)
        if not (pack is PackedScene):
            push_error("Unexpected shop scene")
            quit(5)
        shop_refs[pack.get_instance_id()] = weakref(pack)
    var alive := 0
    var ids := 0
    for id in shop_refs:
        alive += int(shop_refs[id].get_ref() != null)
        ids += int(is_instance_id_valid(id))
    return [cached, shop_refs.size(), alive, ids]

func _initialize():
    start.call_deferred()

func state(tag, values):
    print("TRACK ", JSON.stringify([tag, values]))

func entry_event(kind, who):
    var sizes := []
    for box in boxes:
        sizes.append(box.get_child_count())
    events.append([who, kind, sizes, skin_block.visible, pending_block.visible,
        flags(field, "text_changed", showcase, "on_text_change"),
        flags(self, "on_request_permissions_result", scene, "request_permissions_result"),
        flags(iap, "purchase_pending", scene, "purchase_pending"),
        page.is_inside_tree(), scene.is_inside_tree(), shop_state()])

# Connect while the first child is attached but has yet to enter the tree.
func row_in(row, index):
    births.append([index, row.get_child_count(), skin_block.visible, pending_block.visible,
        permission_count() - permission_before, events.size(), shop_state()])
    row.child_entered_tree.connect(item_in.bind(row, index))

func item_in(item, row, index):
    var button = item if index == 0 else item.get_node("Button")
    births.append([index, row.get_child_count(), button.input_text, button.icon != null,
        flags(button, "pressed", button, "pressed"), shop_state()])

func bind_events(node, who):
    for ev in ["tree_entered", "ready", "tree_exiting", "tree_exited"]:
        node.connect(ev, entry_event.bind(ev, who))

func mark_exit(id):
    exit_count[id] += 1

# Instance IDs stay local. Compare relationships with the first mounted sample.
func remember(out, node):
    var id = node.get_instance_id()
    var parent = node.get_parent()
    out[id] = [parent.get_instance_id() if parent else 0, node.get_index(),
            node.owner.get_instance_id() if node.owner else 0, node.get_class()]
    if not node_refs.has(id):
        node_refs[id] = weakref(node)
        exit_count[id] = 0
        node.tree_exited.connect(mark_exit.bind(id))

func find_action(container, key):
    for b in container.find_children("*", "GraphwarButton", true, false):
        if b.input_text == key:
            return b
    push_error("Missing action " + key)
    quit(2)

func permission_count():
    return get_signal_connection_list("on_request_permissions_result").size()

func flags(source, sig, obj, method):
    var found := []
    for link in source.get_signal_connection_list(sig):
        if link.callable == Callable(obj, method):
            found.append(link.flags)
    return found

func live_counts():
    var alive := 0
    var ids := 0
    var gone := 0
    for id in node_refs:
        alive += int(node_refs[id].get_ref() != null)
        ids += int(is_instance_id_valid(id))
        gone += int(exit_count[id] == 1)
    return [alive, ids, gone]

func sample(label):
    var data := {}
    for node in [scene, page.get_parent(), page, menu, field, showcase, iap, skin_block, pending_block,
            find_action(menu, "player_settings"), find_action(page, "exit_player_settings")]:
        remember(data, node)
    var listeners := [flags(field, "text_changed", showcase, "on_text_change"),
        flags(self, "on_request_permissions_result", scene, "request_permissions_result")]
    for signal_name in ["purchase_pending", "purchase_confirmed", "purchase_denied"]:
        listeners.append(flags(iap, signal_name, scene, signal_name))
    var layout := []
    var buttons := 0
    var pressed := 0
    var same_icon := 0
    var runtime_roots := 0
    var owned_layers := 0
    var in_tree := 0
    var content := FileAccess.get_file_as_string(PROFILE)
    var skin = content.split("\n")[1].trim_prefix("skin: ")
    var tex = find_action(page, skin).icon
    for key in GRIDS:
        var box = page.find_child(key, true, false)
        remember(data, box)
        var row_sizes := []
        for row in box.get_children():
            remember(data, row)
            runtime_roots += int(row.owner == null)
            row_sizes.append(row.get_child_count())
            for item in row.get_children():
                runtime_roots += int(item.owner == null)
                var b = item
                if key != GRIDS[0]:
                    var card = item.get_node("GraphwarButton")
                    var bg = card.get_node("SkinBackgroundButton")
                    remember(data, item)
                    remember(data, card)
                    remember(data, bg)
                    same_icon += int(tex != null and bg.icon == tex)
                    b = item.get_node("Button")
                    for layer in [card, bg, b]:
                        owned_layers += int(layer.owner == item)
                remember(data, b)
                data[b.get_instance_id()].append(b.input_text)
                buttons += 1
                pressed += int(flags(b, "pressed", b, "pressed") == [0])
        layout.append(row_sizes)
    for id in data:
        var obj = instance_from_id(id)
        in_tree += int(obj.is_inside_tree() and obj.is_node_ready() and not obj.is_queued_for_deletion())
    if tracked.is_empty():
        tracked = data
    state(label, [page.is_visible_in_tree(), menu.is_visible_in_tree(), layout,
        data.size(), data == tracked, live_counts(), in_tree, buttons, pressed, same_icon,
        listeners, permission_count() - permission_before, content, events.size(), shop_state(),
        runtime_roots, owned_layers])

func act(container, key):
    find_action(container, key).emit_signal("pressed")
    await process_frame
    await process_frame

func start():
    var home := OS.get_environment("GW2_PROFILE_HOME")
    var path := ProjectSettings.globalize_path(PROFILE).simplify_path()
    var original := FileAccess.file_exists("res://Graphwar.gdextension")
    if (home.is_empty() or home != OS.get_environment("HOME") or FileAccess.file_exists(PROFILE)
            or not path.begins_with(home + "/DATA/")
            or original != (OS.get_environment("GW2_PROFILE_SIDE") == "original")):
        push_error("Expected configured project and empty private profile")
        quit(3)
        return
    if mini(root.size.x, root.size.y) < 100:
        root.size = Vector2i(1920, 1160)
    var f = FileAccess.open(PROFILE, FileAccess.WRITE)
    f.store_string("name: avatar\nskin: yellow\nface: regular_eyes\nhat: soldier_helmet\nmuted: false\n")
    f.close()
    scene = load("res://main.tscn" if original else "res://scenes/main.tscn").instantiate()
    scene.get_node("Ad_holder").set_script(FakeAdHolder)
    page = scene.find_child("PlayerScreen", true, false)
    menu = scene.find_child("MainMenu", true, false)
    field = page.find_child("PlayerNameLineEdit", true, false)
    showcase = page.find_child("PlayerShowcase", true, false)
    iap = scene.get_node("IAP_holder")
    skin_block = page.find_child("SkinBlock", true, false)
    pending_block = page.find_child("PendingBlock", true, false)
    permission_before = permission_count()
    bind_events(scene, "root")
    bind_events(page, "page")
    var before := []
    for key in GRIDS:
        var box = page.find_child(key, true, false)
        box.child_entered_tree.connect(row_in.bind(boxes.size()))
        boxes.append(box)
        before.append(box.get_child_count())
    state("before", [before, page.is_inside_tree(), scene.is_inside_tree(),
        flags(field, "text_changed", showcase, "on_text_change"), shop_state()])
    root.add_child(scene)
    state("built", births)
    sample("mounted")
    await process_frame
    await process_frame
    sample("settled")
    await act(menu, "player_settings")
    sample("open")
    await act(page, "pink")
    sample("skin")
    await act(page, "exit_player_settings")
    sample("closed")
    await act(menu, "player_settings")
    sample("reopened")
    await act(page, "cat_eyes")
    sample("face")
    await act(page, "crown")
    sample("hat")
    await act(page, "blue")
    sample("skin2")
    await act(page, "exit_player_settings")
    sample("closed2")
    scene.queue_free()
    state("queued", [scene.is_queued_for_deletion(), scene.is_inside_tree(), live_counts(), births.size(),
        permission_count() - permission_before])
    await process_frame
    await process_frame
    state("released", [live_counts(), permission_count() - permission_before, events, shop_state()])
    print("DONE")
    quit()
'''


def run(work, program, side):
    home = work / (side + "-home")
    env = gp.isolated_home(home)
    runtime = home / "runtime"
    runtime.mkdir(mode=0o700)
    env.update(XDG_RUNTIME_DIR=str(runtime), XDG_STATE_HOME=str(home / "STATE"),
               TMPDIR=str(home), GW2_PROFILE_HOME=str(home), GW2_PROFILE_SIDE=side)
    cmd = [*program, "--headless", "--script", work / "lifetime.gd", "--max-fps", "60",
           "--", "--broker-address=127.0.0.1:9", "--logger-port=0",
           "--crash-report-address=127.0.0.1:9"]
    proc = subprocess.run(cmd, cwd=home, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, encoding="utf-8", timeout=30)
    lines = proc.stdout.splitlines()
    errors = any("ERROR:" in x or "panicked at" in x for x in lines)
    if proc.returncode or lines.count("DONE") != 1 or errors:
        raise ValueError(f"{side}: Godot status {proc.returncode}\n{proc.stdout[-1800:]}")
    return [json.loads(x.removeprefix("TRACK ")) for x in lines if x.startswith("TRACK ")]


def expected():
    # Resolve the labels from the 57 live presses in the original grid fixture.
    fixture = gp.ROOT / "fixtures/player_grid_truth.jsonl"
    samples = (json.loads(s) for s in fixture.read_text(encoding="utf-8").splitlines())
    keys = [r["name"] for r in samples
            if r["case"] == "click_all" and r["unlocked"] and not r["dead"]]
    if len(set(keys)) != 57 or len(keys) != 57:
        raise ValueError("Expected 57 distinct recorded avatar entries")
    empty = [False, 0, 0, 0]
    gone = [False, 42, 0, 0]
    built = []
    for i, label in enumerate(keys):
        grid = int(i >= 15) + int(i >= 30)
        pack = [True, i - 14, 1, 1] if grid else empty
        if i % 3 == 0:
            built.append([grid, 1, False, False, 0, 3, pack])
        built.append([grid, i % 3 + 1, label, True, [], pack])
    rows = [["before", [[0, 0, 0], False, False, [], empty]], ["built", built]]
    # Nine fixed nodes, two blocks, three grids, 19 rows, 15 bare buttons and
    # 42 shop entries containing three more buttons each.
    count = 9 + 2 + 3 + 19 + 15 + 42 * 4
    base = profile("avatar")
    pink = profile("avatar", "pink")
    face = profile("avatar", "pink", "cat_eyes")
    hat = profile("avatar", "pink", "cat_eyes", "crown")
    blue = profile("avatar", "blue", "cat_eyes", "crown")
    for tag, visible, config in [
        ("mounted", False, base), ("settled", False, base), ("open", True, base),
        ("skin", True, pink), ("closed", False, pink), ("reopened", True, pink),
        ("face", True, face), ("hat", True, hat), ("skin2", True, blue),
        ("closed2", False, blue),
    ]:
        rows.append([tag, [visible, not visible, [[3] * 5, [3] * 5, [3] * 9],
                           count, True, [count, count, 0], count, 57, 57, 42,
                           [[0], [1], [1], [1], [1]], 1, config, 4, gone, 19 + 57, 42 * 3]])
    rows.append(["queued", [True, True, [count, count, 0], 76, 1]])
    bare = [[0, 0, 0], True, False]
    ready = [[5, 5, 9], False, False, [0], [1], [1]]
    events = [
        ["root", "tree_entered", *bare, [], [], [], False, True, empty],
        ["page", "tree_entered", *bare, [], [], [], True, True, empty],
        ["page", "ready", *bare, [0], [], [], True, True, empty],
        ["root", "ready", *ready, True, True, gone],
        ["page", "tree_exiting", *ready, True, True, gone],
        ["root", "tree_exiting", *ready, False, True, gone],
        ["page", "tree_exited", *ready, False, False, gone],
        ["root", "tree_exited", *ready, False, False, gone],
    ]
    rows.append(["released", [[0, 0, count], 0, events, gone]])
    return rows


def check(rows, side):
    def compare(a, b, pos):
        if isinstance(a, list) and isinstance(b, list):
            if len(a) != len(b):
                raise ValueError(f"{side} {pos}: expected {len(b)} elements, got {len(a)}")
            for i, (x, y) in enumerate(zip(a, b)):
                compare(x, y, f"{pos}/{i}")
        elif type(a) is not type(b) or a != b:
            raise ValueError(f"{side} {pos}: expected {b!r}, got {a!r}")
    compare(rows, expected(), "profile")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--client", type=Path, default=gp.REPO_ROOT / "client")
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--verbose", action="store_true", help="print the checked synthetic records")
    args = parser.parse_args()
    for name in ("project.godot", "libgw2_rebuild.so", ".godot/extension_list.cfg"):
        if not (args.client / name).is_file():
            parser.error(f"Expected an imported project, missing {args.client / name}")
    with gp.pair(args.client, snapshot_client=True) as (work, original, client):
        (work / "lifetime.gd").write_text(SCENE, encoding="utf-8")
        binary = client[-1] / "libgw2_rebuild.so"
        print("Client library SHA-256", sha256(binary.read_bytes()).hexdigest())
        print("Engine SHA-256", sha256(original[0].read_bytes()).hexdigest())
        for side, program in (("original", original), ("client", client)):
            rows = run(work, program, side)
            check(rows, side)
            encoded = json.dumps(rows, separators=(",", ":"))
            if args.verbose:
                print(side, encoded)
            print(side, "14 records, 76 construction events, 216 nodes, 42 shop resources,",
                  "two page visits and scene disposal matched", sha256(encoded.encode()).hexdigest())


if __name__ == "__main__":
    main()
