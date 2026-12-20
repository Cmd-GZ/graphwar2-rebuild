#!/usr/bin/env python3
"""Observe the input's soldier, raw text, manager lookups and borrow lifetimes."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import subprocess

from godot_pair import REPO_ROOT, isolated_home, pair
from replay_openings import corpus, turn_texts
from replay_scene import OPEN, CLOSE, SNAPSHOT
from replay_start_scene import LINUX, debug_symbols, trace_selection

SCENE = OPEN + r'''    var go = OS.get_environment("GW2_GO")
    FileAccess.open(go+".ok", FileAccess.WRITE).close()
    while not FileAccess.file_exists(go):
        await process_frame
    play.find_child("GraphwarFunctionInput", true, false).text = "stay"
    rows.get_child(0).find_child("PlayReplayButton", true, false).emit_signal("pressed")
    for i in 7:
        await process_frame
    var field = play.find_child("GraphwarFunctionInput", true, false)
    print("FIELD ", JSON.stringify([field.text.sha256_text(), field.editable, play.is_visible_in_tree()]))
''' + CLOSE

MODULES = {
    "turns": ("TurnManager", 0x46b740),
    "soldiers": ("SoldierManager", 0x46a770),
    "local": ("LocalPlayerManager", 0x46c430),
    "bots": ("ComputerPlayerManager", 0x46b460),
    "state": ("GameStateManager", 0x46be70),
    "functions": ("FunctionManager", 0x46bb90),
    "mode": ("ModeManager", 0x46abc0),
}
NATIVE = {
    "input": 0x4fd4a0, "vector": 0x463460, "getText": 0x4565f0, "editable": 0x8b8290,
    **{key: address for key, (_, address) in MODULES.items()},
}


def debug(library):
    layout, symbols = debug_symbols(library, {
        "gw2_rebuild::graphwar_function_input::node_class::GraphwarFunctionInput":
            ("active_soldier", "last_turn_number"),
    })
    settings = dict(layout=layout, symbols=symbols, library=library.name)
    keys = {
        "input": ("GraphwarFunctionInput as ", "ILineEdit>::process"),
        "editable": ("GraphwarFunctionInput as ", "FunctionInputHost>::set_editable"),
        "vector": ("GraphwarTurnManager>", "::get_current_turn_soldiers"),
        "getText": ("GraphwarFunctionManager>", "::get_function_text"),
        **{k: ("GraphwarGameClient>::get_module::<", f"::Graphwar{name}>")
           for k, (name, _) in MODULES.items()},
    }
    lines = subprocess.check_output(["nm", "-C", "--defined-only", library], text=True).splitlines()
    for key, (piece, suffix) in keys.items():
        match, = [int(row.split()[0], 16) for row in lines if piece in row and row.endswith(suffix)]
        settings['symbols'][key] = match
    return settings


TRACE = r'''
const lib = Process.getModuleByName(target.library).base;
const sym = target.symbols;
let node, backend, trace, refs, count = 0;
function selection() {
    return ["active_soldier", "last_turn_number"].map(key => {
        const opt = node.add(target.layout[key]);
        if (opt.readU32() > 1) throw new Error("bad Option");
        return opt.readU32() ? opt.add(4).readU32() : null;
    });
}
function snapshot() {
    const held = {};
    for (const [key, rc] of Object.entries(refs)) {
        const n = rc.add(16).readS64().toNumber();
        if (n) held[key] = n;
    }
    return held;
}
Interceptor.attach(lib.add(sym.frame), {
    onEnter(args) {
        backend = args[0].add(target.layout.backend).readPointer();
    }
});
Interceptor.attach(lib.add(sym.input), {
    onEnter(args) {
        node = args[0];
        refs = {backend};
        trace = [];
    },
    onLeave() {
        if (trace.length && count++ < 7) send(trace);
        trace = null;
    }
});
for (const key of modules) {
    Interceptor.attach(lib.add(sym[key]), {
        onEnter() {
            if (trace) {
                this.active = true;
                trace.push([key, snapshot(), selection()]);
            }
        },
        onLeave(rc) {
            if (this.active) refs[key] = ptr(rc.toString());
        }
    });
}
Interceptor.attach(lib.add(sym.vector), {
    onEnter(args) { if (trace) this.out = args[0]; },
    onLeave() {
        if (!this.out) return;
        const n = this.out.add(16).readU64().toNumber();
        if (n > 64) throw new Error("unexpected soldier count");
        const p = this.out.add(8).readPointer();
        const ids = Array.from({length: n}, (_, i) => p.add(i*4).readU32());
        trace.push(["vector", snapshot(), selection(), ids]);
    }
});
for (const key of ["getText", "editable"]) {
    Interceptor.attach(lib.add(sym[key]), {
        onEnter(args) {
            if (trace) {
                const x = key === "getText" ? args[2].toUInt32() : args[1].toUInt32() & 1;
                trace.push([key, snapshot(), selection(), x]);
            }
        }
    });
}
'''


def observe(work, program, side, target, path):
    home = work / f"{side}-{path.name}"
    go = home / 'go'
    env = dict(isolated_home(home), GW2_GO=str(go), REPLAY_SOURCE=str(path))
    cmd = [*program, "--headless", "--disable-crash-handler", "--script", work / "field.gd",
           "--max-fps", "60", "--", "--broker-address=127.0.0.1:9", "--logger-port=0",
           "--crash-report-address=127.0.0.1:9"]
    source = None
    if target:
        source = f"const target = {json.dumps(target)}, modules = {json.dumps(list(MODULES))};\n" + TRACE
    rows, log, status = trace_selection(home, cmd, env, go, source)
    if status or 'DONE' not in log or 'ERROR:' in log or 'panicked at' in log:
        raise RuntimeError(f"{home.name}: {log[-1800:]}")
    errors = [m for m in rows if m['type'] != 'send']
    assert not errors, errors[:1]
    data, = [json.loads(s[6:]) for s in log.splitlines() if s.startswith("FIELD ")]
    return [m["payload"] for m in rows], data


def synthetic(work, case):
    path = work / case
    items = [{"GameNameInfo": {"game_name": "input"}}]
    if case.startswith("local") or case in ("bot", "both"):
        items += [{"NewConnection": {"connection_id": 3}}]
    if case == "both":
        items += [{"TurnModeInfo": {"turn_mode": "SimultaneousTurns"}}]
    for player in ([41, 42] if case == "both" else [41]):
        sid = player + 60
        items += [{"PlayerInfo": {"player_id": player, "connection_id": 3}}]
        if case == "bot" or player == 42:
            items += [{"BotAdded": {"player_id": player, "connection_id": 3, "level": 3}}]
        if case != "orphan":
            items += [{"SoldierInfo": {"soldier_id": sid, "player_id": player}}]
        if case not in ("empty", "local_empty"):
            items += [{"FunctionInfo": {"owner_id": sid, "function": f"x+{player}", "corrected_function": "y"}}]
        if case != "no_turn":
            items += [{"TurnInfo": {"player_id": player, "soldier_id": sid}}]
    state = "SynchronizingResults" if case == "local_sync" else "WaitingForFunctions"
    items += [{"GameStateInfo": {"game_state": state}}, {"GameNameInfo": {"game_name": "end"}}]
    with gzip.open(path, "wt") as out:
        for i, ev in enumerate(items):
            out.write(json.dumps({"event": ev, "tick": 10+i}, separators=(',', ':')) + '\n')
    return path


SYNTHETIC = ("local", "local_sync", "local_empty", "bot", "both",
             "no_turn", "orphan", "empty", "other")
DISCONNECTED = "1783413343"
FROZEN = (DISCONNECTED, "1782640836", "1782642582", "1782642880", "1793883985")


def validate(path, frames, data):
    case = path.name
    texts = turn_texts(path)
    local = case in ("local", "local_empty", "local_sync", "both")
    waiting = local and case != "local_sync"
    stay = hashlib.sha256(b"stay").hexdigest()
    if case == DISCONNECTED:
        # This file has two candidates but drops the client at the first checkpoint.
        assert not frames and data == [stay, True, False], (case, data, frames[:1])
        return 0
    assert data[1:] == [local, True], (case, data)
    if not frames:
        choices = ({stay} if not texts or case == "local_sync"
                   else {texts[101]} if local else set(texts.values()))
        assert data[0] in choices, (case, data, choices)
        return 0

    assert len(frames) == 7, (case, len(frames))
    previous = last = None
    shown = stay
    for index, frame in enumerate(frames):
        vector, = [r[-1] for r in frame if r[0] == "vector"]
        assert sorted(vector) == ([101] if case == "orphan" else sorted(texts)), (case, vector)
        chosen = 101 if local else next((x for x in reversed(vector) if x in texts), None)
        locks = {"backend": 1}
        expected = []

        def record(key, active, *payload):
            expected.append([key, locks.copy(), [active, last], *payload])

        record("turns", previous)
        locks["turns"] = 1
        record("soldiers", previous)
        locks["soldiers"] = 1
        for key in ("local", "bots", "state"):
            record(key, previous)
        record("vector", None, vector)
        record("functions", chosen)
        locks["functions"] = 1
        if waiting and index == 0:
            last = 0
        if chosen is not None and (not local or (waiting and index == 0)):
            record("getText", chosen, chosen)
            shown = texts[chosen]
        if not local or (waiting and index == 0):
            record("editable", chosen, 0)
            if local:
                record("editable", chosen, 1)
        if index > 0 and chosen is not None and case != "local_sync":
            record("mode", chosen)
        assert frame == expected, (case, index, frame, expected)
        previous = chosen
    assert data[0] == shown, (case, data, previous, shown)
    return sum(map(len, frames))


def main():
    if not __debug__:
        raise SystemExit("Assertions must be enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--client", type=Path, default=REPO_ROOT / "client")
    parser.add_argument("--trace-debug", action="store_true",
                        help="Verify lookups and borrows in the unstripped development build too")
    parser.add_argument("--multiple", action="store_true",
                        help="Also trace all openings with at least two eligible input texts")
    args = parser.parse_args()
    names = corpus(SNAPSHOT)
    frozen = list(FROZEN)
    if args.multiple:
        frozen.extend(name for name in names if name not in frozen
                      and len(set(turn_texts(SNAPSHOT / name).values())) > 1)
    assert set(frozen) <= set(names)
    native = dict(LINUX, symbols={**LINUX["symbols"], **NATIVE},
                  layout=dict(LINUX["layout"], active_soldier=0x30, last_turn_number=0x38))
    target = debug(args.client / "libgw2_rebuild.so") if args.trace_debug else None
    totals = {"original": 0, "rebuilt": 0}
    with pair(args.client) as (work, original, rebuilt):
        (work / "field.gd").write_text(SCENE)
        for case in [*SYNTHETIC, *frozen]:
            path = SNAPSHOT / case if case.isdigit() else synthetic(work, case)
            for side, program, config in (("original", original, native), ("rebuilt", rebuilt, target)):
                frames, data = observe(work, program, side, config, path)
                assert bool(frames) == (bool(config) and case != DISCONNECTED), (case, side)
                totals[side] += validate(path, frames, data)
            print(case, "matched", flush=True)
    assert totals["original"] > 0
    if target:
        assert totals["original"] == totals["rebuilt"]
    print(len(SYNTHETIC), "synthetic,", len(frozen), "frozen,", totals, "recorded calls")


if __name__ == "__main__":
    main()
