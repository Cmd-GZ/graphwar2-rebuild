#!/usr/bin/env python3
"""Compare setup address labels and local IP flags in private loopback rooms."""
import argparse
import json
from pathlib import Path
import re
import subprocess

from godot_pair import AUDIO_CLEANUP, REPO_ROOT, pair
from play_endgame_scene import run
from player_transport_names import debug_container_getter
from remote_output_scene import COMMON, ROOM_SETUP
from replay_start_scene import debug_layout


INIT = r'''
    var label = main.find_child("GameIpLabel", true, false)
    var before = label.text
    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go + ".ok", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go):
        OS.delay_msec(5)
    root.add_child(main)'''

SCENE = COMMON + r'''
const CONFIG = "user://local_ip.config"

func seed_config(value):
    var file = FileAccess.open(CONFIG, FileAccess.WRITE)
    file.store_string(value)
    file.close()

func flag():
    if not FileAccess.file_exists(CONFIG):
        return null
    return FileAccess.get_file_as_bytes(CONFIG).hex_encode()

func run():
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()''' + INIT + r'''
    current_scene = main
    for i in 8: await process_frame
    var observations = [[label.text == before, flag()]]
    press("multiplayer")
    await create_timer(0.1).timeout
    var setup = main.find_child("GameSetup", true, false)
    for initial in [null, "0", "0\n", ""]:
        if initial != null: seed_config(initial)
        label.text = "waiting"
        press("create_game")
        while not setup.is_visible_in_tree(): await process_frame
        for i in 5: await process_frame
        observations.append([label.text, flag()])
        press("exit_game_setup")
        while setup.is_visible_in_tree(): await process_frame
        for i in 4: await process_frame
    print("RESULT ", JSON.stringify(observations))
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP

REMOTE = COMMON + ROOM_SETUP.replace("    root.add_child(main)", INIT) + r'''
    var observed = []
    for i in 5: await process_frame
    observed.append([label.text, server.get_local_port()])
    label.text = "wait"
    for i in 4: await process_frame
    observed.append(label.text)
    send(peer, [{"GameStateInfo":{"game_state":"Setup"}}, {"GameNameInfo":{"game_name":"again"}}])
    while main.find_child("RoomNameLineEdit", true, false).text != "again": await process_frame
    for i in 4: await process_frame
    observed.append(label.text)
    observed.append(FileAccess.file_exists("user://local_ip.config"))
    print("RESULT ", JSON.stringify(observed))
    peer.disconnect_from_host()
    server.stop()
    await finish_audio(main, active_generators(main))
''' + AUDIO_CLEANUP

TRACE = r'''
const base = Process.getModuleByName(library).base;
const watch = (p, cb) => Interceptor.attach(base.add(p), cb);
const readers = p => p ? p.add(16).readS64().toNumber() : 0;
let active;
function inside(ctx) { return active && active.id === ctx.threadId; }
watch(processSite, {
    onEnter(args) {
        const dirty = args[0].add(layout.ip_dirty);
        active = {id:this.threadId, dirty, before:dirty.readU8(), events:[]};
    },
    onLeave() {
        if (active.before || active.target)
            send([active.before, active.dirty.readU8(), active.events,
                  readers(active.backend), readers(active.handler)]);
        active = null;
    }
});
watch(backendSite, {
    onEnter() { this.record = inside(this); },
    onLeave(ret) {
        if (this.record)
            active.backend = original ? this.context.rdx.add(0x1668).readPointer() : ptr(ret.toString());
    }
});
for (const [key, site] of Object.entries(sites)) {
    watch(site, {
        onEnter(args) {
            if (!inside(this)) return;
            if (key === "find") {
                const i = original ? 3 : 2;
                if (args[i].readUtf8String(args[i + 1].toUInt32()) === "GameIpLabel")
                    active.target = true;
            }
            if (!active.target) return;
            const op = [key, readers(active.backend), readers(active.handler)];
            if (key === "handler") this.record = true;
            if (key === "label") {
                const p = args[1];
                const addr = active.handler.add(24 + layout.addr);
                const port = addr.add(addr.readU16() === 1 ? 28 : 6).readU16();
                op.push(p.add(8).readPointer().readUtf8String(p.add(16).readU64().toNumber()), port);
            }
            if (key === "open")
                op.push(args[1].readUtf8String(args[2].toUInt32()), args[3].toUInt32());
            if (key === "store")
                op.push(args[1].readUtf8String(args[2].toUInt32()));
            active.events.push(op);
        },
        onLeave(ret) {
            if (this.record) active.handler = ptr(ret.toString());
        }
    });
}
'''


def source(client=None):
    library = "libgraphwarrust.so"
    layout = dict(ip_dirty=0x1f4, addr=8)
    process, backend = 0x4d3180, 0x4095a0
    sites = dict(find=0x3ab290, handler=0x46b180, label=0x3ec130, open=0x3eacf0,
                 store=0x3ea720, read=0x8b46b0, close=0x8b4f10, probe=0x818ee0)
    if client:
        library = "libgw2_rebuild.so"
        path = client / library
        # DWARF retains the default type argument even when v0 omits it.
        connection = "GraphwarClientConnectionHandler<std::net::tcp::TcpStream>"
        layout = debug_layout(path, {
            "gw2_rebuild::graphwar_setup_control::GraphwarSetupControl": ("ip_dirty",),
            "gw2_rebuild::graphwar_client_connection_handler::" + connection: ("addr",),
        })
        rows = subprocess.check_output(["nm", "-C", "--defined-only", path], text=True).splitlines()

        handler = debug_container_getter(
            (int(parts[0], 16), parts[2]) for row in rows if len(parts := row.split(None, 2)) == 3
        )

        def site(suffix, owner=""):
            hits = {int(r.split()[0], 16) for r in rows if owner in r and r.endswith(suffix)}
            assert len(hits) == 1, (suffix, hits)
            return hits.pop()

        pat = r"(?:GraphwarSetupControl as .*IControl|IControl for .*GraphwarSetupControl)>::process$"
        process, = [int(row.split()[0], 16) for row in rows if re.search(pat, row)]
        backend = site("GraphwarRootNode>::get_graphwar_backend")
        sites = dict(find=site("::Label>", "GraphwarNodes>::get_node_by_name::<"),
                     handler=handler,
                     label=site("::Label>::set_text::<&alloc::string::String>"),
                     open=site("::FileAccess>::open::<&str>"), store=site("::FileAccess>::store_string::<&str>"),
                     read=site("::FileAccess>::get_as_text"), close=site("::FileAccess>::close"),
                     probe=site("local_ip_address::local_ip"))
    data = dict(library=library, processSite=process, backendSite=backend, sites=sites,
                layout=layout, original=client is None)
    return "const {library, processSite, backendSite, sites, layout, original} = " + json.dumps(data) + ";\n" + TRACE


def check_ui(mode, ui, routed):
    if mode == "remote":
        port = ui[0][1]
        value = f'127.0.0.1:{port}'
        assert 0 < port <= 65535 and ui == [[value, port], "wait", value, False], ui
        return [value, value]
    assert ui[0] == [True, None] and len(ui) == 5, ui
    expected = "198.51.100.37" if routed else "[::1]"
    for i, (s, marker) in enumerate(ui[1:]):
        ip, sep, port = s.rpartition(":")
        assert ip == ("[::1]" if i == 1 else expected) and sep and 0 < int(port) <= 65535, ui
        assert marker == ("30" if i == 1 else "31"), ui
    return [s for s, _ in ui[1:]]


def check_trace(mode, values, trace):
    # A label's port must be the pre-existing connection port in this run.
    # Different local servers use different ephemeral ports.
    find = ['find', 1, 0]
    assert trace[0] == [1, 0, [find], 0, 0], trace[0]
    count = 1
    for i, (value, frame) in enumerate(zip(values, trace[1:], strict=True)):
        expected = [find, ['handler', 1, 0]]
        if mode == "host":
            expected.append(['open', 1, 1, 'user://local_ip.config', 1])
            if i:
                expected.append(['read', 1, 1])
            if i != 1:
                for digit in ('0', '1'):
                    expected.extend([['open', 1, 1, 'user://local_ip.config', 2],
                                     ['store', 1, 1, digit], ['close', 1, 1]])
                    if digit == '0':
                        expected.append(['probe', 1, 1])
        expected.append(['label', 1, 1, value, int(value.rsplit(':', 1)[1])])
        assert frame == [1, 0, expected, 0, 0], (i, frame, expected)
        count += len(expected)
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    parser.add_argument("--ui-only", action="store_true", help="compare labels and file bytes without hooks")
    parser.add_argument("--routed", action="store_true", help="expect a private route with source 198.51.100.37")
    args = parser.parse_args()
    with pair(args.client, snapshot_client=True) as (work, orig, ours):
        sides = [('original', orig, None), ('rebuild', ours, None)]
        if not args.ui_only:
            sides = [('original', orig, source()), ('rebuild', ours, source(ours[-1]))]
        for mode, code in [('host', SCENE), ('remote', REMOTE)]:
            script = work / (mode + '.gd')
            script.write_text(code, encoding='utf-8')
            for name, program, js in sides:
                ui, trace = run(work / (mode + name), program, script, [], js=js)
                values = check_ui(mode, ui, args.routed)
                calls = check_trace(mode, values, trace) if js else 0
                print(mode, name, len(values), "addresses checked,", calls, "guarded calls")


if __name__ == "__main__":
    main()
