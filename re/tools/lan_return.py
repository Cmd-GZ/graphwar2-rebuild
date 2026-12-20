#!/usr/bin/env python3
"""Compare LAN advertisements across room exits on a loopback-only Linux host.

The engine and game extension see a temporary profile. Observe send attempts,
not successful delivery. No packets are injected or rewritten.
"""
import argparse
import json
from pathlib import Path
import subprocess
import time

import frida

from godot_pair import REPO_ROOT, isolated_home, pair

SCENE = r'''extends SceneTree

var scene
var marker: String

func _initialize():
    run.call_deferred()

func phase(name):
    var f = FileAccess.open(marker + ".phase", FileAccess.WRITE)
    f.store_string(name)
    f.close()

func frames(count):
    for i in count:
        await process_frame

func press(cmd):
    for b in scene.find_children("*", "GraphwarButton", true, false):
        if b.get("input_text") == cmd:
            b.emit_signal("pressed")
            await frames(12)
            return
    push_error("missing command " + cmd)
    quit(1)

func observe(name, screen):
    var page = scene.find_child(screen, true, false)
    for i in 360:
        if page.is_visible_in_tree():
            break
        await process_frame
    assert(page.is_visible_in_tree(), screen)
    phase(name)
    # Give the original one-second advertisement timer at least one window.
    await frames(100)
    assert(page.is_visible_in_tree(), screen)
    print("OBSERVED ", name)

func run():
    root.size = Vector2i(1920, 1160)
    var path := "res://main.tscn" if FileAccess.file_exists("res://Graphwar.gdextension") else "res://scenes/main.tscn"
    scene = load(path).instantiate()
    root.add_child(scene)
    marker = OS.get_environment("GW2_PROBE_ACK")
    await frames(4)
    phase("initial")
    for i in 1200:
        if FileAccess.file_exists(marker):
            break
        await process_frame
    assert(FileAccess.file_exists(marker))
    for cmd in ["exit_game_setup", "exit_play"]:
        phase("opening")
        await press("multiplayer")
        await press("create_game")
        await observe(cmd + "/hosting", "GameSetup")
        if cmd == "exit_play":
            await press("add_bot")
            await press("add_bot_0")
            await frames(100)
            await press("start_game")
            await observe("playing", "PlayScreen")
            await press("ask_exit_play")
        await press(cmd)
        await observe(cmd + "/lobby", "LanLobby")
        await press("exit_lan_lobby")
        await observe(cmd + "/menu", "MainMenu")
    scene.queue_free()
    await frames(4)
    print("DONE")
    quit()
'''

DATAGRAM = r'''// Only inspect the multicast payload of our own isolated test process.
let last = null;
Interceptor.attach(Module.getGlobalExportByName('sendto'), {
    onEnter(args) {
        const a = args[4];
        if (a.isNull() || args[5].toUInt32() !== 28 || a.readU16() !== 10) return;
        const ip = new Uint8Array(a.add(8).readByteArray(16));
        if (ip[0] !== 255 || ip[1] !== 2 || ip[15] !== 1 || ip.slice(2, 15).some(Boolean)) return;
        const n = args[2].toUInt32();
        if (n > 2048) throw Error('unexpected advertisement size');
        const body = args[1].readUtf8String(n);
        const packet = JSON.parse(body);
        const phase = File.readAllText(PHASE);
        this.row = ['send', phase, packet.game_state, packet.current_player_count, last === body];
        if (phase.endsWith('/hosting')) last = body;
    },
    onLeave(ret) {
        if (this.row) send([...this.row, ret.toInt32()]);
    }
});
'''

SLOTS = r'''const base = Process.getModuleByName('libgraphwarrust.so').base;
function state(p) {
    const tag = p.add(0x110).readPointer();
    const lan = tag.equals(ptr('0x8000000000000001')) ? 'off' :
                tag.equals(ptr('0x8000000000000000')) ? 'empty' : 'room';
    return [!p.add(0x1e0).readPointer().isNull(), p.add(0x60).readU32() !== 4, lan];
}
const stops = {request: 0x514ea0, client: 0x5147f0, server: 0x514860, close: 0x514d20};
for (const [op, rva] of Object.entries(stops)) {
    Interceptor.attach(base.add(rva), {
        onEnter(a) { this.backend = a[0]; this.before = state(this.backend); },
        onLeave() { send([op, this.before, state(this.backend)]); }
    });
}
'''


def check_slots(rows):
    off = [False, False, 'off']
    empty = [False, False, 'empty']
    hosting = [True, True, 'room']
    server = [False, True, 'room']
    lobby = [False, False, 'room']
    open_lan = ['request', off, empty]
    stop_client = ['client', hosting, server]
    stop_server = ['server', server, lobby]
    close = ['close', lobby, off]
    assert rows == [
        open_lan, stop_client, stop_server, ['request', lobby, lobby], close,
        open_lan, ['request', hosting, hosting], stop_client, stop_server, close,
    ], rows


def run(work, program, name):
    home = work / name
    ack = home / 'go'
    phase = home / 'go.phase'
    cmd = [*program, '--headless', '--disable-crash-handler', '--script', work / 'room.gd',
           '--max-fps', '60', '--', '--broker-address=127.0.0.1:9',
           '--crash-report-address=127.0.0.1:9', '--logger-port=0']
    messages = []
    env = dict(isolated_home(home), GW2_PROBE_ACK=str(ack))
    with subprocess.Popen(cmd, cwd=home, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True) as proc:
        try:
            deadline = time.monotonic() + 15
            while not phase.exists() and proc.poll() is None and time.monotonic() < deadline:
                time.sleep(0.03)
            if not phase.exists():
                raise RuntimeError(f'{name} failed to load the scene')
            session = frida.attach(proc.pid)
            source = f'const PHASE = {json.dumps(str(phase))};\n' + DATAGRAM
            if name == 'original':
                source += SLOTS
            trace = session.create_script(source)
            trace.on('message', lambda msg, data: messages.append(msg))
            trace.load()
            ack.touch()
            log = proc.communicate(timeout=52)[0]
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    if (proc.returncode or 'DONE' not in log.splitlines() or log.count('OBSERVED ') != 7
            or 'SCRIPT ERROR' in log):
        raise RuntimeError(f'{name}: {log[-1400:]}')
    for msg in messages:
        assert msg['type'] == 'send', msg
    rows = [m['payload'] for m in messages]
    if name == 'original':
        check_slots([r for r in rows if r[0] != 'send'])
    sends = [r for r in rows if r[0] == 'send']
    for cmd, size in (('exit_game_setup', 1), ('exit_play', 2)):
        live = [r for r in sends if r[1] == cmd + '/hosting']
        back = [r for r in sends if r[1] == cmd + '/lobby']
        assert live and live[-1][2:4] == ['Setup', size], sends
        assert back and all(r[2:5] == ['Setup', size, True] for r in back), sends
        assert not any(r[1] == cmd + '/menu' for r in sends), sends
        print(f'{name} {cmd}: {len(back)} identical send attempts in lobby, '
              f'returns {[r[-1] for r in back]}, none in menu', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client')
    args = parser.parse_args()
    with pair(args.client) as (work, original, player):
        (work / 'room.gd').write_text(SCENE)
        run(work, original, 'original')
        run(work, player, 'player')


if __name__ == '__main__':
    main()
