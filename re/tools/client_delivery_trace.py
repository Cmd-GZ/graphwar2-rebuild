#!/usr/bin/env python3
"""Compare real upstream Rust requests to the original Linux server's call trace."""
import argparse
import json
import re
import subprocess
from collections import Counter

from client_delivery_oracle import CALLS, WITH_ID, X86_WK, OUT
from rust_test_trace import ROOT, build, functions, trace_test

TARGET = "client_remote_dispatch_truth"
TEST = "client_delivery::complete_server_receives_each_explicit_client_request"
REPLY = f"&mut {TARGET}::client_delivery::Reply"
WRITE = "StreamBuffer::write_event"
# These small guards are inlined in Linux. Compare their conditional callees.
WRAPPERS = {
    "GameStateManager::request_add_soldier": "GameStateManager::add_soldier_to_player",
    "GameStateManager::request_remove_soldier": "GameStateManager::remove_soldier_from_player",
    "GameStateManager::request_start_game": "GameStateManager::setup_and_start_game",
    "GameStateManager::set_function_calculated": "GameStateManager::execute_results",
}


def symbols(binary):
    sites = {}
    for addr, size, owner, method, suffix in functions(binary):
        key = f"{owner}::{method}"
        if key == "RemoteEventHandler::handle_client_remote_event" and suffix == f"::<{REPLY}>":
            key = "entry"
        elif key == "ModuleContainer::get_module_wk":
            m = re.fullmatch(r"::<gw2_rebuild::\w+::(Graphwar\w+)>", suffix)
            if not m or m[1] not in X86_WK.values():
                continue
            key = m[1]
        elif suffix or (key not in CALLS.values() and key not in WRAPPERS):
            continue
        assert key not in sites, key
        sites[key] = addr, size
    address, = re.findall(
        r"^(\w+) \w+ [tT] <gw2_rebuild::graphwar_stream_buffer::GraphwarStreamBuffer<"
        + re.escape(REPLY) + r">>::write_event$",
        subprocess.check_output(["nm", "-C", "-S", binary], text=True), re.MULTILINE)
    sites[WRITE] = (int(address, 16), 0)
    expected = set(CALLS.values()) | WRAPPERS.keys() | {"entry"}
    assert sites.keys() == expected, expected ^ sites.keys()
    return sites


TRACE = r"""
const base = Process.mainModule.base;
let visits = null, refs, order, ticks;
function inside(pc, key) {
    const [addr, size] = sites[key];
    return pc >= addr && pc < addr + size;
}
function record(name, params) {
    const locks = [];
    for (const [slot, ptr] of Object.entries(refs)) {
        const n = ptr.add(16).readS64().toNumber();
        if (n !== 0) {
            if (Math.abs(n) !== 1) throw Error("unexpected borrow " + n);
            locks.push(slot * n);
        }
    }
    visits.push([name, locks, ...params]);
}
Interceptor.attach(base.add(sites.entry[0]), {
    onEnter() {
        if (visits) throw Error("nested upstream dispatch");
        visits = []; refs = {}; order = []; ticks = [];
    },
    onLeave() { send({visits, order, ticks}); visits = null; }
});
const leader = "RemoteEventHandler::is_leader";
const soldiers = "SoldierManager::get_soldiers_from_owner";
for (const [name, [offset]] of Object.entries(sites)) {
    if (name === "entry" || name in wrappers) continue;
    Interceptor.attach(base.add(offset), {
        onEnter(args) {
            if (!visits) return;
            const pc = this.returnAddress.sub(base).toUInt32();
            if (!inside(pc, "entry") && !inside(pc, leader) &&
                !Object.keys(wrappers).some(w => wrappers[w] === name && inside(pc, w))) return;
            if (name in slots) { this.lookup = true; return; }
            const params = [];
            if (ids.includes(name)) params.push(args[name === soldiers ? 2 : 1].toUInt32());
            if (name === soldiers) this.output = ptr(args[0].toString());
            if (name === "GameStateManager::request_update_function") {
                const len = args[3].toUInt32();
                if (len > 4096) throw Error("unexpected text length");
                params.push(len ? args[2].readUtf8String(len) : "");
            }
            if (name === "StreamBuffer::write_event") ticks.push(args[1].add(8).readU32());
            record(name, params);
        },
        onLeave(ret) {
            if (this.lookup) {
                refs[slots[name]] = ptr(ret.toString());
                record(name, []);
            }
            if (this.output) {
                const ptr = this.output.add(8).readPointer();
                const n = this.output.add(16).readU64().toNumber();
                if (n > 64) throw Error("unexpected soldier count");
                for (let i = 0; i < n; ++i) order.push(ptr.add(4*i).readU32());
            }
        }
    });
}
"""


def align(visits, native_order, rust_order):
    """A successful graphics update visits the player, then their own soldiers."""
    calls = [item for item in visits if item[0].startswith("GraphicsManager::")]
    if not calls:
        assert not rust_order
        return visits
    assert [item[2] for item in calls[1:]] == native_order
    assert sorted(native_order) == sorted(rust_order)
    assert all(item[:2] == calls[1][:2] for item in calls[1:])
    for item, sid in zip(calls[1:], rust_order):
        item[2] = sid
    return visits


def main():
    if not __debug__:
        raise SystemExit("client_delivery_trace.py needs assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.parse_args()
    cases = list(map(json.loads, OUT.read_text().splitlines()))
    records = (ROOT / "fixtures/server_connection_truth.jsonl").read_text().splitlines()
    slots = {json.loads(line)["name"]: n for n, line in enumerate(records[:20], 1)
             if json.loads(line)["name"] in X86_WK.values()}
    assert len(slots) == 8
    binary = build(TARGET)
    params = dict(sites=symbols(binary), slots=slots, wrappers=WRAPPERS,
                  ids=sorted(CALLS[pc] for pc in WITH_ID))
    config = "const {sites, slots, wrappers, ids} = " + json.dumps(params) + ";\n"
    rows = trace_test(binary, TEST, config + TRACE)
    assert len(rows) == len(cases) == 113, len(rows)
    seen = Counter()
    for row, case in zip(rows, cases):
        visits = align(case["visits"], case["order"], row["order"])
        assert row["visits"] == visits, (case["label"], row, visits)
        assert row["ticks"] == [e["TickReply"]["current_tick"] for e in case["replies"]], (
            case["label"], row["ticks"], case["replies"])
        seen.update(item[0] for item in visits)
    assert seen.keys() == set(CALLS.values()), seen.keys() ^ set(CALLS.values())
    print(f"{len(cases)} requests, {sum(seen.values())} visits, "
          f"{sum(seen[name] for name in slots)} module lookups, {seen[WRITE]} reply attempts "
          "(including a write failure), argument and borrow traces match Linux")


if __name__ == "__main__":
    main()
