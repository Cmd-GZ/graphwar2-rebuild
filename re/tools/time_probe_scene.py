#!/usr/bin/env python3
"""Observe TimeProbe scopes on the menu and in the LAN lobby of isolated Linux children."""

import argparse
from collections import Counter
import json
from pathlib import Path
import re
import subprocess

from godot_pair import REPO_ROOT, isolated_home, pair
from remote_output_scene import COMMON
from replay_start_scene import debug_layout, trace_selection
import time_probe_sites as sites


SCENE = COMMON + r'''
func run():
    main = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
    root.add_child(main)
    current_scene = main
    for i in 8:
        await process_frame
    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go + ".ok", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go):
        await process_frame
    for i in 8:
        await process_frame
    print("OPEN_LOBBY")
    press("multiplayer")
    for i in 16:
        await process_frame
    if not main.find_child("LanLobby", true, false).is_visible_in_tree():
        quit(5)
        return
    print("LOBBY_READY")
    quit()
'''

TRACE = r'''
const cfg = __CONFIG__;
const base = Process.getModuleByName(cfg.module).base;
const active = new Map();
const delayed = new Set();
let listening = false;
for (const [label, address] of Object.entries(cfg.methods)) {
    Interceptor.attach(base.add(address), {
        onEnter() {
            if (!listening) return;
            this.frame = {label, seen: []};
            if (!active.has(this.threadId)) active.set(this.threadId, []);
            active.get(this.threadId).push(this.frame);
        },
        onLeave() {
            if (!this.frame) return;
            const f = active.get(this.threadId).pop();
            if (f !== this.frame) throw new Error("unexpected process nesting");
            send(f);
        }
    });
}
const elapsed = cfg.drop ? base.add(cfg.drop) : base.add(cfg.slot).readPointer();
Interceptor.attach(elapsed, {onEnter(args) {
    const stack = active.get(this.threadId);
    if (!stack || !stack.length) return;
    const frame = stack[stack.length-1];
    if (!cfg.drop && this.returnAddress.sub(base).toInt32() !== cfg.returns[frame.label]) return;
    const probe = cfg.drop ? args[0] : args[0].sub(cfg.start);
    const s = probe.add(cfg.name);
    const length = s.add(16).readU64().toNumber();
    if (length !== frame.label.length || s.readU64().toNumber() !== length)
        throw new Error("unexpected name size " + length);
    const name = s.add(8).readPointer().readUtf8String(length);
    const force = !delayed.has(name);
    frame.seen.push([name, probe.add(cfg.always).readU8(), force]);
    // One real elapsed call per label must cross the threshold. Do not
    // fabricate an Instant, patch any return value or change game data.
    if (force) {
        delayed.add(name);
        Thread.sleep(0.012);
    }
}});
Interceptor.flush();
listening = true;
'''


def target(library):
    if library is None:
        methods = {label: addr for addr, (_, _, label) in sites.PROCESSES.items()}
        # The six-byte calls through the elapsed GOT slot are inline in
        # four processes and shared in the LAN and broker drop glue.
        returns = {label: sites.INLINE.get(addr, 0x45f53e) + 6 for label, addr in methods.items()}
        return dict(module='libgraphwarrust.so', methods=methods, slot=sites.ELAPSED_SLOT,
                    returns=returns, name=0, start=24, always=40)
    fields = debug_layout(library, {'gw2_rebuild::time_probe::TimeProbe': ('name', 'start_time', 'always_print')})
    symbols = subprocess.check_output(['nm', '-C', '--defined-only', library], text=True).splitlines()

    def address(part, end):
        line, = [x for x in symbols if part in x and x.endswith(end)]
        return int(line.split()[0], 16)

    methods = {}
    for _, _, label in sites.PROCESSES.values():
        module = Path(label.split(':')[0]).stem
        methods[label] = address(f'gw2_rebuild::{module}::', '>::process')
    drop = address('gw2_rebuild::time_probe::TimeProbe as core::ops::drop::Drop', '>::drop')
    return dict(module=library.name, methods=methods, drop=drop,
                name=fields['name'], start=fields['start_time'], always=fields['always_print'])


def observe(home, program, script, target):
    go = home / 'go'
    env = dict(isolated_home(home), GW2_GO=str(go))
    cmd = [*program, '--headless', '--disable-crash-handler', '--script', script, '--max-fps', '60',
           '--', '--broker-address=127.0.0.1:9', '--logger-port=0', '--crash-report-address=127.0.0.1:9']
    rows, log, status = trace_selection(home, cmd, env, go, TRACE.replace('__CONFIG__', json.dumps(target)))
    if status or 'LOBBY_READY' not in log or 'ERROR:' in log or 'panicked at' in log:
        raise ValueError(f'{home.name}: {log[-1800:]}')
    errors = [m for m in rows if m['type'] != 'send']
    assert not errors, errors[:2]
    counts = Counter()
    for msg in rows:
        frame = msg['payload']
        label = frame['label']
        assert frame['seen'] == [[label, 0, counts[label] == 0]], frame
        counts[label] += 1
    print(home.name, dict(counts))
    assert set(counts) == set(target['methods']) and min(counts.values()) >= 8, counts
    menu, lobby = log.split('OPEN_LOBBY\n')
    for label in counts:
        network = 'broadcaster' in label or 'broker' in label
        if network:
            assert label + ': dt:' not in menu
        pattern = r'^' + re.escape(label) + r': dt:([0-9.]+)$'
        durations = [float(s) for s in re.findall(pattern, lobby if network else menu, re.MULTILINE)]
        assert durations and min(durations) > .005 and max(durations) >= .010, (label, log[-1200:])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.add_argument('--client', type=Path, default=REPO_ROOT / 'client', help='unstripped debug client')
    args = parser.parse_args()
    with pair(args.client, snapshot_client=True) as (work, orig, rebuilt):
        script = work / 'time_probe.gd'
        script.write_text(SCENE)
        observe(work / 'original', orig, script, target(None))
        observe(work / 'rebuilt', rebuilt, script, target(work / 'client/libgw2_rebuild.so'))


if __name__ == '__main__':
    main()
