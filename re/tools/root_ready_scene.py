#!/usr/bin/env python3
"""Compare Linux root startup order, text routing, layout and GUI hit testing on loopback."""
import argparse
import json
from pathlib import Path
import subprocess

from gdext_symbols import nm_functions
from godot_pair import AUDIO_CLEANUP, REPO_ROOT, pair
from play_endgame_scene import run
from player_grid_methods import matches


SCENE = r'''
extends SceneTree

var actions = []

func connected_flags(emitter, signal_name, target):
    var result = []
    for entry in emitter.get_signal_connection_list(signal_name):
        if entry.callable == target:
            result.append(entry.flags)
    return [emitter.is_connected(signal_name, target), result]

func click(control, fraction = Vector2(0.5, 0.5)):
    if not control or not control.is_visible_in_tree():
        actions.append("not visible")
        return
    var point = control.get_global_rect().position + control.size * fraction
    var motion = InputEventMouseMotion.new()
    motion.position = point
    motion.global_position = point
    root.push_input(motion, true)
    var hover = root.gui_get_hovered_control()
    actions.append(hover.get_class() if hover else null)
    for pressed in [true, false]:
        var event = InputEventMouseButton.new()
        event.position = point
        event.global_position = point
        event.button_index = MOUSE_BUTTON_LEFT
        event.pressed = pressed
        event.button_mask = MOUSE_BUTTON_MASK_LEFT if pressed else 0
        root.push_input(event, true)
    for i in 8: await process_frame

func note_click(event, node):
    if event is InputEventMouseButton:
        actions.append([node.get_class(), event.pressed])

func watch(control):
    control.gui_input.connect(note_click.bind(control))

func _initialize():
    call_deferred("run")

func run():
    var parts = OS.get_environment("GW2_EXTRA").split(",")
    TranslationServer.set_locale(parts[0])
    root.size = Vector2i(1920, 1160)
    root.content_scale_size = root.size
    var main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    var extra = null
    var second = null
    var menu = main.find_child("MainMenu", true, false)
    var play = main.find_child("PlayScreen", true, false)
    var holder = main.get_node("IAP_holder")
    var input = play.find_child("GraphwarFunctionInput", true, false)
    var key = play.find_child("FireButton", true, false)
    if parts.size() > 2:
        if parts[2] in ["outside", "nested"]:
            extra = ClassDB.instantiate("GraphwarFunctionInput")
            extra.name = "GraphwarFunctionInput"
            # Only probe selection here. An unattached second input must never tick.
            extra.process_mode = Node.PROCESS_MODE_DISABLED
            if parts[2] == "outside":
                root.add_child(extra)
            else:
                var wrong = Control.new()
                wrong.name = "GraphwarFunctionInput"
                main.add_child(wrong)
                main.move_child(wrong, 0)
                wrong.add_child(extra)
        elif parts[2] in ["buttons", "external_buttons"]:
            var first = Node.new()
            first.name = "PlayScreen"
            if parts[2] == "buttons":
                main.add_child(first)
                main.move_child(first, 0)
            else:
                root.add_child(first)
            second = ClassDB.instantiate("GraphwarButton")
            second.input_text = "a"
            first.add_child(second)
        elif parts[2] == "screens":
            var wrong = Node.new()
            wrong.name = "ScreensControl"
            main.add_child(wrong)
            main.move_child(wrong, 0)
        elif parts[2] == "no_iap":
            holder.name = "UnusedHolder"
    if parts[1] != "-": root.set_layout_direction(int(parts[1]))
    var before = [root.get_layout_direction(), root.is_layout_rtl()]
    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go + ".ok", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go): await create_timer(0.03).timeout
    root.add_child(main)
    var started = root.get_layout_direction()
    for i in 8: await process_frame
    var rows = []
    for name in ["PlayButton", "LocalButton", "CharacterButton"]:
        var node = menu.find_child(name, true, false)
        rows.append([node.is_layout_rtl(), node.global_position.x, node.size.x])
    main.set_process(false)
    input.editable = true
    input.text = ""
    if extra:
        extra.editable = true
        extra.text = ""
    # Neutralize the normal Fire action. Trace the destination by inserting one character.
    var old_text = key.input_text
    key.input_text = "x"
    if second: second.emit_signal("pressed")
    key.emit_signal("pressed")
    for i in 2: await process_frame
    var bound = []
    for name in ["purchase_confirmed", "purchase_pending", "purchase_denied"]:
        bound.append(connected_flags(holder, name, Callable(main, name)))
    bound.append(connected_flags(self, "on_request_permissions_result", Callable(main, "request_permissions_result")))
    var fields = [input.text, extra.text if extra else null]
    var drawers = []
    for child in play.find_child("GraphwarPlane", true, false).get_children():
        if child.get_class() in ["AxisDrawer", "EntityDrawer", "EffectDrawer"]:
            drawers.append([child.get_class(), child.mouse_filter, child.size.x, child.size.y])
    key.input_text = old_text
    if parts.size() == 2 or parts[2] == "screens":
        main.set_process(true)
        var campaign = main.find_child("Campaign", true, false)
        var start = menu.find_child("PlayButton", true, false)
        watch(start)
        await click(start)
        actions.append([menu.is_visible_in_tree(), campaign.is_visible_in_tree()])
        var lvl = campaign.find_child("level_0", true, false)
        watch(lvl)
        await click(lvl)
        var popup = main.find_child("JoinLevelPopUp", true, false)
        actions.append(popup.is_visible_in_tree())
        var begin = null
        for b in popup.find_children("*", "GraphwarButton", true, false):
            if b.input_text == "start_level": begin = b
        if begin:
            watch(begin)
            await click(begin)
        for i in 120:
            if play.is_visible_in_tree(): break
            await process_frame
        actions.append(play.is_visible_in_tree())
        if play.is_visible_in_tree():
            for i in 10: await process_frame
            var board = play.find_child("GraphwarPlane", true, false)
            watch(board)
            for child in board.get_children():
                if child is Control: watch(child)
            await click(board)
            await click(board, Vector2(0.08, 0.09))
            # Hide only the test instance's overlay to exercise the underlying hit target.
            board.get_node("../VBoxContainer").hide()
            await process_frame
            await click(board, Vector2(0.9, 0.75))
            for child in board.get_children():
                if child.get_class() in ["AxisDrawer", "EntityDrawer", "EffectDrawer"]:
                    actions.append([child.get_class(), child.mouse_filter, child.size == board.size])
            actions.append(board.size.x)
    # Bracket signal emission and the next process frame without asking the OS for a permission.
    main.call("log", "probe-a")
    on_request_permissions_result.emit("GW2_TEST", false)
    main.call("log", "probe-b")
    await process_frame
    main.call("log", "probe-c")
    var result = [before, started, root.get_layout_direction(), root.is_layout_rtl(),
                  rows, fields, bound, drawers, menu.find_child("VersionLabel", true, false).text, actions]
    print("RESULT ", JSON.stringify(result))
    if extra and extra.get_parent() == root: extra.queue_free()
    if second and second.get_parent().get_parent() == root: second.get_parent().queue_free()
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP


TRACE = r'''
const base = Process.getModuleByName(lib).base;
const watch = (site, cb) => Interceptor.attach(base.add(site), cb);
let current, started;
watch(marker, { onEnter() { if (this.threadId === started) send("log"); } });
watch(permission, { onEnter() { if (this.threadId === started) send("permission"); } });
watch(ready, {
    onEnter() { current = {tid:this.threadId, stack:0, calls:[]}; },
    onLeave() {
        if (current.stack !== 0) throw Error('unbalanced startup calls');
        send(current.calls);
        started = current.tid;
        current = null;
    }
});
for (const [key, site] of Object.entries(sites)) {
    watch(site, {
        onEnter(args) {
            if (!current || this.threadId !== current.tid) return;
            this.active = true;
            if (current.stack++ > 0) return;
            let k = key;
            const text = i => {
                const len = args[i+1].toUInt32();
                if (len < 1 || len > 72) throw Error('invalid length: ' + key + '/' + len);
                return args[i].readUtf8String(len);
            };
            if (key === 'connect') k += ':' + text(1);
            if (key === 'callable') k += ':' + text(2);
            if (key === 'direction') k += ':' + args[1].toUInt32();
            if (key === 'control' || key === 'label')
                k += ':' + text(lib === 'libgraphwarrust.so' ? 3 : 2);
            // Linux 2.0.60 specializes this search for PlayScreen (the string is inlined).
            if (key === 'play_node' && lib === 'libgw2_rebuild.so' && text(2) !== 'PlayScreen')
                throw Error('unexpected keypad search');
            current.calls.push(k);
        },
        onLeave() { if (this.active) --current.stack; }
    });
}
'''


def hooks(client):
    lib = "libgraphwarrust.so"
    ready = 0x3a2e10
    marker, permission = 0x3b6340, 0x3b4ec0
    sites = dict(base_mut=0x3a0810, tree=0x8b0890, window=0x8aa9b0, direction=0x8b3960,
                 field=0x3ad900, plane=0x3adfe0, buttons=0x3aaca0, keypad=0x3f0270,
                 play_node=0x3abd20, control=0x3acb00, play=0x3dc7f0, progress=0x418170,
                 levels=0x418820, lobby=0x3ef990, player=0x4f8770, items=0x4f57d0,
                 replay=0x4c6b40, switch=0x3ae320, audio=0x4bf550, mute=0x4c11d0,
                 callable=0x4362f0, connect=0x3a0e20, label=0x3ac770)
    if client:
        lib = "libgw2_rebuild.so"
        rows = subprocess.check_output(["nm", "-C", "--defined-only", client / lib], text=True).splitlines()

        def one(key, suffix):
            hits = {int(row.split()[0], 16) for row in rows if key in row and row.endswith(suffix)
                    and (" <gw2_rebuild::" in row or " <godot_core::" in row)
                    and "{" not in row and "Noop" not in row}
            assert len(hits) == 1, (key, suffix, hits)
            return hits.pop()

        def rec(target):
            return one("::GraphwarNodes>::get_node_by_name_rec::<", "::" + target + ">")

        ready = one("GraphwarRootNode as ", "::INode>::ready")
        items = {pc for pc, name in nm_functions(rows) if matches(name, "load_items")}
        assert len(items) == 1, ("load_items", items)
        sites = dict(
            base_mut=one("GraphwarRootNode as ", "::WithBaseField>::base_mut"),
            tree=one("::Node>", "::get_tree"), window=one("::SceneTree>", "::get_root"),
            direction=one("::Window>", "::set_layout_direction"),
            field=rec("GraphwarFunctionInput"), plane=rec("GraphwarPlane"),
            buttons=one(" <gw2_rebuild::button_manager::ButtonManager>", "::find_buttons"),
            keypad=one(" <gw2_rebuild::function_button_manager::FunctionButtonManager>", "::new"),
            play_node=rec("Node"), control=rec("Control"),
            play=one(" <gw2_rebuild::graphwar_play_screen_control::GraphwarPlayScreenControl>", "::new"),
            progress=one("::GraphwarCampaignControl>", "::get_current_level"),
            levels=one("::GraphwarCampaignControl>", "::show_hide_campaign_levels"),
            lobby=one("<gw2_rebuild::graphwar_lobby_control::GraphwarLobbyControl", ">::new"),
            player=one(" <gw2_rebuild::graphwar_player_screen_control::GraphwarPlayerScreenControl>", "::new"),
            items=items.pop(),
            replay=one(" <gw2_rebuild::graphwar_replay_control::GraphwarReplayScreenControl>", "::new"),
            switch=rec("GraphwarAdSwitch"),
            audio=one(" <gw2_rebuild::graphwar_audio_control::GraphwarAudioControl>", "::new"),
            mute=one(" <gw2_rebuild::graphwar_audio_control::GraphwarAudioControl>", "::set_muted"),
            callable=one("::Node>>", "::callable::<&str>"),
            connect=one("::Object>", "::connect_flags::<&str>"), label=rec("Label"))
        marker = one(" <gw2_rebuild::graphwar_root_node::GraphwarRootNode>", "::log")
        permission = one(" <gw2_rebuild::graphwar_root_node::GraphwarRootNode>", "::request_permissions_result")
    config = dict(lib=lib, ready=ready, sites=sites, marker=marker, permission=permission)
    return "const {lib, ready, sites, marker, permission} = " + json.dumps(config) + ";\n" + TRACE


# The monitored outer calls in Linux 2.0.60. Recursive searches and all the work
# inside each controller constructor are intentionally outside this observation.
EXPECTED = """
base_mut tree window direction:2 base_mut tree window field tree window plane
buttons play_node keypad control:ScreensControl play progress levels lobby player items replay
control:IAP_holder control:Ad_holder tree window switch audio mute
callable:request_permissions_result base_mut tree connect:on_request_permissions_result
callable:purchase_confirmed callable:purchase_pending callable:purchase_denied
connect:purchase_confirmed connect:purchase_pending connect:purchase_denied base_mut label:VersionLabel
""".split()

# Locale, initial Window.layout_direction, optional scene mutation.
CASES = {
    "en,-": [0, False], "ar,-": [0, True], "en,3": [3, True],
    "ar,1": [1, True], "ar,2": [2, False],
    "ar,-,outside": [0, True], "en,3,nested": [3, True],
    "ar,1,buttons": [1, True], "ar,2,screens": [2, False], "en,-,external_buttons": [0, False],
    "ar,3,no_iap": [3, True],
}


def check_ui(case, ui):
    before, started, after, rtl, rows, fields, bound, drawers, version, actions = ui
    assert before == CASES[case], (case, before)
    assert [started, after, rtl] == [2, 2, False], (case, started, after, rtl)
    assert all(not rtl and width > 0 for rtl, x, width in rows), (case, rows)
    assert rows[0] == rows[2] and rows[0][1] < rows[1][1], (case, rows)
    variant = (case.split(",") + [""])[2]
    expected = {"outside": ["", "x"], "nested": ["", "x"], "buttons": ["a", None]}
    assert fields == expected.get(variant, ["x", None]), (case, fields)
    present = [variant != "no_iap"] * 3 + [True]
    assert bound == [[True, [1]] if enabled else [False, []] for enabled in present], (case, bound)
    assert version == "2.0.60", (case, version)
    layers = ("AxisDrawer", "EntityDrawer", "EffectDrawer")
    assert drawers == [[name, 0, 0, 0] for name in layers], (case, drawers)
    if variant in ("", "screens"):
        def press(name):
            return [name, [name, True], [name, False]]
        button = press("GraphwarButton")
        assert actions[:-1] == [
            *button, [False, True], *button, True, *button, True,
            "RichTextLabel", "RichTextLabel", *press("EffectDrawer"),
            *[[name, 0, True] for name in layers],
        ] and actions[-1] > 0, (case, actions)
    else:
        assert not actions, (case, actions)


def main():
    if not __debug__:
        raise SystemExit("Enable assertion checks")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    parser.add_argument("--ui-only", action="store_true", help="test a stripped build without hooks")
    args = parser.parse_args()
    with pair(args.client, snapshot_client=True) as (work, original, rebuild):
        script = work / "ready.gd"
        script.write_text(SCENE, encoding="utf-8")
        sources = (None, None) if args.ui_only else (hooks(None), hooks(rebuild[-1]))
        total = clicks = 0
        for case in CASES:
            results = []
            expected = EXPECTED
            if case.endswith(",no_iap"):
                expected = [step for step in EXPECTED if not step.startswith("connect:purchase_")]
            for label, program, js in (("original", original, sources[0]), ("client", rebuild, sources[1])):
                ui, trace = run(work / f"{label}-{case}", program, script, [], case, js)
                check_ui(case, ui)
                if js:
                    assert trace[:1] == [expected], (label, case, trace)
                    # View scripts may log while the scene starts. Only the last three calls
                    # bracket the probe. The callback must run exactly once, after emit returns.
                    assert trace[1:].count("permission") == 1, (label, case, trace)
                    assert trace[-4:] == ["log", "log", "permission", "log"], (label, case, trace)
                results.append(ui)
            assert results[0] == results[1], (case, *results)
            if not args.ui_only:
                total += len(expected)
            clicks += bool(ui[-1])
            print(f"{case} matched, text={ui[5]}, mouse={bool(ui[-1])}", flush=True)
        counts = "tracing disabled" if args.ui_only else (
            f"{total} traced startup calls, {len(CASES)} permission callbacks per build"
        )
        print(f"{len(CASES)} startup pairs, {clicks} mouse sequences, {counts}")


if __name__ == "__main__":
    main()
