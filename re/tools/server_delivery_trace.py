#!/usr/bin/env python3
"""Check real Rust broadcast calls against native lookup and borrow traces."""
import argparse
import json
import re

from rust_test_trace import ROOT, build, functions, trace_test
from room_cycle_oracle import digest

TEST = "server_delivery::complete_client_receives_each_explicit_server_broadcast"
TRACE = r"""
const base = Process.mainModule.base;
const [begin, size] = sites.entry;
const [points, length] = sites.trajectory;
let visits = null;
let raw = null;
let clips;
let refs;
function record(name) {
    const locks = [];
    for (const [slot, ptr] of Object.entries(refs)) {
        const count = ptr.add(16).readS64().toNumber();
        if (count !== 0) {
            if (Math.abs(count) !== 1) throw Error("unexpected borrow " + count);
            locks.push(slot * count);
        }
    }
    visits.push([name, locks]);
}
Interceptor.attach(base.add(begin), {
    onEnter() { visits = []; refs = {}; clips = 0; raw = null; },
    onLeave() { send({visits, clips}, raw); visits = null; }
});
Interceptor.attach(base.add(points), {
    onEnter() { if (visits) ++clips; }
});
for (const [name, [offset]] of Object.entries(sites)) {
    if (name === "entry" || name === "trajectory") continue;
    Interceptor.attach(base.add(offset), {
        onEnter(args) {
            if (!visits) return;
            const pos = this.returnAddress.sub(base).toUInt32();
            if (!(begin <= pos && pos < begin + size ||
                  points <= pos && pos < points + length)) return;
            if (name in slots) this.lookup = true;
            else record(name);
            if (name === "calculate") this.samples = ptr(args[0].toString());
        },
        onLeave(value) {
            if (this.lookup) {
                refs[slots[name]] = ptr(value.toString());
                record(name);
            }
            if (this.samples) {
                const v = this.samples;
                const n = v.add(16).readU64().toNumber();
                if (raw || n <= 0 || n > 20000 || v.readU64().toNumber() < n)
                    throw Error("unexpected point count " + n);
                raw = v.add(8).readPointer().readByteArray(n * 16);
            }
        }
    });
}
"""


def symbols(binary, expected):
    sites = {}
    for addr, size, owner, method, suffix in functions(binary):
        if owner == "RemoteEventHandler" and method == "handle_server_remote_event" and not suffix:
            key = "entry"
        elif owner == "RemoteEventHandler" and method == "handle_function_points_event" and not suffix:
            key = "trajectory"
        elif owner == "ShotCalculator" and method == "calculate_function" and not suffix:
            key = "calculate"
        elif owner == "FunctionManager" and method == "set_function_points" and suffix.startswith("::<"):
            key = "store"
        elif owner == "ModuleContainer" and method == "get_module_wk":
            match = re.fullmatch(r"::<gw2_rebuild::\w+::(Graphwar\w+)>", suffix)
            if not match or match[1] not in expected:
                continue
            key = match[1]
        else:
            continue
        assert key not in sites, key
        sites[key] = addr, size
    assert set(sites) == expected, expected - sites.keys()
    return sites


def main():
    if not __debug__:
        raise SystemExit("server_delivery_trace.py needs assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    layout = (ROOT / "fixtures/game_client_truth.jsonl").read_text().splitlines()
    slots = {row["name"]: i for i, row in enumerate(map(json.loads, layout[:22]), 1)}
    assert len(slots) == 22 and slots["GraphwarFunctionManager"] == 8
    cases = list(map(json.loads, (ROOT / "fixtures/server_delivery.jsonl").read_text().splitlines()))
    keys = {name for row in cases for name, _ in row["visits"]}
    assert len(keys & slots.keys()) == 19
    binary = build("remote_dispatch_truth")
    sites = symbols(binary, keys | {"entry", "trajectory"})
    code = f"const sites = {json.dumps(sites)}, slots = {json.dumps(slots)};\n"
    rows = trace_test(binary, TEST, code + TRACE, include_data=True)
    assert len(rows) == len(cases) == 98, len(rows)
    for (row, data), case in zip(rows, cases):
        assert row["visits"] == case["visits"], (case["label"], case["visits"], row)
        assert row["clips"] == int(case["label"].startswith("function_points_")), case["label"]
        raw = [len(data)//16, digest(data)] if data else None
        assert case["raw"] == raw, (case["label"], case["raw"], raw)
    print(len(rows), "deliveries,", sum(row["clips"] for row, _ in rows), "trajectory calls,",
          sum(len(row["visits"]) for row, _ in rows), "visits and borrow sets,",
          sum(len(data or b"")//16 for _, data in rows), "unclipped points OK")


if __name__ == "__main__":
    main()
