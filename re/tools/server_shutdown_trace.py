#!/usr/bin/env python3
"""Check the shutdown borrow counters in a child debug test, Linux x86-64."""
import argparse
from collections import Counter
import json

from rust_test_trace import ROOT, build, functions, trace_test

TARGET = "server_shutdown_truth"
TEST = "shutdown_pumps_each_players_removal_and_its_children"


def symbols(binary):
    names = {
        ("GameStateManager", "remove_all_players", ""): "remove",
        ("ModuleContainer", "get_module_wk",
         "::<gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager>"): "lookup",
        ("PlayerManager", "get_all_players", ""): "collect",
        ("EventQueue", "add_event", ""): "publish",
        ("EventHandler", "process_events", ""): "process",
    }
    sites = {}
    for addr, _, owner, method, suffix in functions(binary):
        name = names.get((owner, method, suffix))
        if name:
            assert name not in sites
            sites[name] = addr
    assert sites.keys() == set(names.values())
    return sites


TRACE = r"""
const base = Process.mainModule.base;
let state, players, queue, trace, pumping = false;
function watch(site, callbacks) {
    Interceptor.attach(base.add(sites[site]), callbacks);
}
function borrow(p) {
    return p.sub(8).readS64().toNumber();
}
function strong(p) {
    return p.sub(24).readU64().toNumber();
}
function record(tag) {
    const row = [tag, strong(state), borrow(state), null, null, borrow(queue),
                 state.add(160).readU64().toNumber()];
    if (players) {
        row[3] = strong(players);
        row[4] = borrow(players);
    }
    trace.push(row);
}
watch("remove", {
    onEnter(args) {
        trace = [];
        state = args[legacy ? 1 : 0];
        queue = state.add(216).readPointer().add(24);
        players = legacy ? args[2] : null;
        record("entry");
    },
    onLeave() { record("removed"); }
});
watch("lookup", {
    onEnter() {
        if (trace && !pumping) record("players");
    }
});
watch("collect", {
    onEnter(args) {
        if (!trace || pumping) return;
        players = args[1];
        record("collect");
    }
});
watch("publish", {
    onEnter(args) {
        if (trace && !pumping && args[0].equals(queue)) record("publish");
    }
});
watch("process", {
    onEnter() {
        if (!trace || pumping) return;
        this.final = true;
        pumping = true;
        record("pump");
    },
    onLeave() {
        if (!this.final) return;
        record("done");
        send(trace);
        trace = null;
        pumping = false;
    }
});
"""


def check(binary, legacy=False):
    code = f"const sites = {json.dumps(symbols(binary))}, legacy = {json.dumps(legacy)};\n" + TRACE
    seen = trace_test(binary, TEST, code)
    rows = [json.loads(line) for line in (ROOT / "fixtures/server_shutdown_truth.jsonl").read_text().splitlines()]
    assert len(rows) == len(seen) == 15
    mismatches = Counter()
    for row, actual in zip(rows, seen):
        expected = row["trace"]
        if legacy:
            # In 289527e2 the caller supplied a borrowed player table and
            # dropped its state Rc before dispatching the shutdown queue.
            assert not any(s[0] == "players" for s in actual)
            expected = [s for s in expected if s[0] != "players"]
        assert len(actual) == len(expected), (row["requests"], actual)
        for a, e in zip(actual, expected):
            # The Rc to the player manager becomes observable at get_all_players.
            if not legacy and a[0] in ("entry", "players"):
                assert a[3:5] == [None, None]
                e[3:5] = [None, None]
            mismatches[a[0]] += int(a != e)
            if legacy and e[0] in ("entry", "removed", "publish"):
                e[3:5] = [2, 1]
            if legacy and e[0] in ("pump", "done"):
                e[1] = 1
            assert a == e, (row["requests"], a, e)
    mismatches = +mismatches
    print("rows", len(rows), "visits", sum(map(len, seen)), "differences", dict(mismatches))
    if legacy:
        assert mismatches == {"publish": 74, "entry": 15, "removed": 15, "pump": 15, "done": 15}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--baseline", help="local debug executable built with 289527e2 src/ and this test")
    a = parser.parse_args()
    check(a.baseline or build(TARGET), bool(a.baseline))
