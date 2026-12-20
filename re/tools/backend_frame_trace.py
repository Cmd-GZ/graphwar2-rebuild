#!/usr/bin/env python3
"""Sample the actual borrow counters in the backend LAN test on Linux x86-64."""
import argparse
import json
import re
import subprocess

from rust_test_trace import ROOT, build, functions, trace_test

TARGET = "backend_lan_truth"
TEST = "backend_publishes_post_process_modules_before_lan_send"
KEYS = ["gamestate", "mode", "turn", "player"]


def symbols(binary, matrix):
    sites = {}
    mapping = {("GameServer", "get_server_port"): "port", ("TurnManager", "get_turn_mode"): "readTurn",
               ("LanBroadcasterV6", "set_room_info"): "set", ("Backend", "process_lan"): "lan"}
    if matrix:
        mapping.update({("ServerBrokerHandler", "process"): "broker", ("Backend", "process"): "frame",
                        ("GameStateManager", "game_state"): "state", ("PlayerManager", "len"): "count",
                        ("LanBroadcasterV6", "process"): "lan"})
        del mapping["Backend", "process_lan"]
    for addr, _, owner, method, suffix in functions(binary):
        if owner == "ModuleContainer" and method == "get_module":
            m = re.fullmatch(r"::<gw2_rebuild::\w+::Graphwar(\w+)Manager>", suffix)
            if m and m[1].lower() in KEYS:
                sites[m[1].lower()] = addr
        if (owner, method) in mapping and (not suffix or (owner == "Backend" and method == "process")):
            assert mapping[owner, method] not in sites, (owner, method, suffix)
            sites[mapping[owner, method]] = addr
    for line in subprocess.check_output(["nm", "-C", binary], text=True).splitlines():
        if line.endswith("<alloc::string::String as core::clone::Clone>::clone"):
            sites["name"] = int(line.split()[0], 16)
        if matrix and "graphwar_backend::FrameCase>::run_" in line:
            sites[line.split("::run_")[-1]] = int(line.split()[0], 16)
        if not matrix and "backend_lan_truth::Frame" in line and line.endswith(("::process_game_client", "::apply")):
            sites["frame"] = int(line.split()[0], 16)
    expected = set(KEYS + list(mapping.values()) + ["name", "frame"])
    if matrix:
        expected.update(["client", "replay"])
    assert sites.keys() == expected, (sites.keys() ^ expected)
    return sites


TRACE = r"""
const base = Process.mainModule.base;
let row = [], active = false, owners = {};
function attach(name, hooks) {
    Interceptor.attach(base.add(sites[name]), hooks);
}
function record(name) {
    const guards = {};
    for (const [key, ptr] of Object.entries(owners)) {
        const count = ptr.sub(8).readS64().toNumber();
        if (count !== 0) guards[key] = count;
    }
    row.push([name, guards]);
}
function finish() {
    send(row);
    row = [];
    active = false;
    owners = {};
}
if (matrix) {
    attach("frame", {onEnter() { active = true; }, onLeave: finish});
    for (const key of ["client", "replay", "lan", "broker", "state", "count"]) {
        attach(key, {onEnter() { if (active) record(key); }});
    }
} else {
    // Observe publication only after the simulated game client has populated its managers.
    attach("frame", {onLeave() { active = true; }});
    attach("lan", {onEnter: finish});
}
for (const key of keys) {
    attach(key, {
        onEnter(args) {
            if (!active) return;
            owners.modules = args[0];
            record("get:" + key);
        },
        onLeave(rv) {
            if (active) owners[key] = ptr(rv.toString()).add(24);
        }
    });
}
attach("name", {
    onEnter(args) {
        if (active && owners.gamestate && args[1].equals(owners.gamestate)) record("name");
    }
});
for (const name of ["port", "readTurn", "set"]) {
    attach(name, {onEnter() { if (active) record(name); }});
}
"""


def run(binary, matrix):
    params = dict(sites=symbols(binary, matrix), keys=KEYS, matrix=matrix)
    source = "const {sites,keys,matrix} = " + json.dumps(params) + ";\n" + TRACE
    test = "backend_frame_matches_all_native_slot_combinations" if matrix else TEST
    return trace_test(binary, test, source)


def compare(rows, matrix):
    name = "backend_frames" if matrix else "backend_lan_truth"
    original = [json.loads(line) for line in (ROOT / "fixtures" / (name + ".jsonl")).read_text().splitlines()]
    assert len(original) == len(rows) == (128 if matrix else 12)
    guards = {"name": {"gamestate": -1}, "readTurn": {"turn": 1},
              "state": {"gamestate": 1}, "count": {"player": 1}}
    mismatches = []
    for i, (case, row) in enumerate(zip(original, rows)):
        if matrix:
            # Plain field reads have no individual function entry in the Rust build.
            steps = ["readTurn" if k == "turn" else k for k in case["events"]
                     if k not in ("axis", "function", "length", "lock", "time")]
        else:
            steps = []
            if case["client"] and case["server"]:
                steps.append("get:gamestate")
                if case["update"][0] == 1:
                    steps.extend(["get:mode", "get:turn", "get:player", "name", "port"])
                    if "set" in case["steps"]:
                        steps.extend(["readTurn", "set"])
        assert [s[0] for s in row] == steps, (i, row, steps)
        for step, observed in row:
            # Debug Rust retains shared guards on these accessors. The optimized
            # ELFs can check and read a plain field without committing the +1.
            expected = {"modules": 1} if step.startswith("get:") else guards.get(step, {})
            if observed != expected:
                mismatches.append((i, step, observed, expected))
    points = sum(map(len, rows))
    print(f"{name}: {len(rows)} frames, {points} visits, {len(mismatches)} guard differences")
    return mismatches


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    for matrix, binary in [(False, build(TARGET)), (True, build("graphwar_backend"))]:
        diff = compare(run(binary, matrix), matrix)
        assert not diff, diff[:5]


if __name__ == "__main__":
    main()
