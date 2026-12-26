#!/usr/bin/env python3
"""Observe manager lookups in the local, unoptimized Linux x86-64 Rust test.

Require the original result_scope_oracle.py rows. Only the third test run
sets ticks on #1 lookup, locally to this process. Never attach to a game.
"""
import argparse
import json
import re

from rust_test_trace import ROOT, build, functions, trace_test

SLOTS = {
    "TickHandler": 1, "PlanePosManager": 6, "FunctionManager": 8, "TeamManager": 10,
    "LifeManager": 11, "ObstacleManager": 12, "TurnManager": 13,
    "EffectManager": 14, "ModeManager": 15, "EntityEffectManager": 17,
}
SITES = {
    "GameStateManager": {"fire_functions": "fire", "execute_results": "execute",
                         "queue_end_turn_trigger": "trigger"},
    "ShotCalculator": {"calculate_corrected_function": "correct", "calculate_shot_results": "solve"},
    "TurnManager": {"get_current_turn_soldiers": "turn"},
    "PlanePosManager": {"get_position": "position"},
    "TeamManager": {"get_team": "team"},
    "FunctionManager": {"get_function_text": "read", "set_function": "write",
                        "set_function_points": "points", "set_function_active_tick": "activate"},
    "LifeManager": {"set_queued_death": "death"},
    "EffectManager": {"add_new_effect": "effect"},
    "ObstacleManager": {"queue_destroy_obstacle": "crater"},
}
NORMALIZE = {"ode": "write", "normal": "write", "locate": "position",
             "explosion": "effect", "death_effect": "effect"}


def symbols(binary):
    # nm and Frida must agree on the offsets of this PIC test binary.
    table = {}
    for addr, size, owner, method, suffix in functions(binary):
        if owner == "ModuleContainer" and method == "get_module_wk":
            arg = re.fullmatch(r"::<gw2_rebuild::\w+::Graphwar(\w+)>", suffix)
            key = SLOTS.get(arg[1]) if arg else None
        elif not suffix:
            key = SITES.get(owner, {}).get(method)
        else:
            continue
        if key is not None:
            assert key not in table, (key, owner, method, suffix)
            table[key] = addr, size
    required = set(SLOTS.values()).union(*(d.values() for d in SITES.values()))
    assert set(table) == required, required - table.keys()
    return table


TRACE = r"""
const base = Process.mainModule.base;
const inside = (pc, name) => {
    const [at, n] = sites[name];
    return at <= pc && pc < at + n;
};
let depth = 0, visits, refs, reads, clock;
function record(step) {
    const locks = [];
    for (const [slot, addr] of Object.entries(refs)) {
        const n = addr.add(16).readS64().toNumber();
        if (n !== 0) {
            if (Math.abs(n) !== 1) throw Error("unexpected RefCell count " + n);
            locks.push(slot * n);
        }
    }
    visits.push([step, locks]);
}
for (const [key, [offset]] of Object.entries(sites)) {
    const step = Number(key) || key;
    Interceptor.attach(base.add(offset), {
        onEnter() {
            if (step === "fire" || step === "execute") {
                if (depth++ === 0) { visits = []; refs = {}; reads = 0; clock = null; }
                record(step);
                return;
            }
            if (!depth) return;
            const pc = this.returnAddress.sub(base).toUInt32();
            if (!["fire", "execute"].some(name => inside(pc, name))) return;
            this.direct = true;
            if (typeof step !== "number") record(step);
        },
        onLeave(result) {
            if (step === "fire" || step === "execute") {
                if (--depth === 0) {
                    if (vary && clock) clock.writeU32(120);
                    send({visits, reads});
                }
            } else if (this.direct && typeof step === "number") {
                refs[step] = ptr(result.toString());
                if (step === 1) {
                    // RcBox header, RefCell flag, then TickHandler.current_tick.
                    const tick = refs[step].add(24 + 64);
                    const expected = vary && reads ? 199 + reads : 120;
                    if ((clock && !clock.equals(tick)) || tick.readU32() !== expected)
                        throw Error("unexpected clock address or tick at lookup " + reads);
                    clock = tick;
                    if (vary) tick.writeU32(200 + reads);
                    ++reads;
                }
                record(step);
            }
        }
    });
}
"""


def run(binary, sites, test, vary):
    code = f"const sites = {json.dumps(sites)}, vary = {json.dumps(vary)};\n"
    return trace_test(binary, test, code + TRACE,
                      extra_env={"GW2_RESULT_SCOPE_CLOCK": "1"} if vary else None)


def expected(case):
    visits = []
    # The Rust trace can read a RefCell only once its Rc has been returned.
    known = set()
    for name, locks in case["visits"]:
        if name in ("calculating", "submit", "clear"):
            continue
        if isinstance(name, int):
            known.add(name)
        assert all(abs(n) in known or abs(n) in case["held"] for n in locks)
        step = NORMALIZE.get(name, name)
        visits.append([step, [n for n in locks if abs(n) in known]])
    return dict(visits=visits, reads=sum(step == 1 for step, _ in visits))


def main():
    if not __debug__:
        raise SystemExit("result_scope_trace.py needs assertions enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    rows = list(map(json.loads, (ROOT / "fixtures/result_scope.jsonl").read_text().splitlines()))
    binary = build("room_cycle_truth")
    table = symbols(binary)
    for name, fire, varying in [("fire", True, False), ("execution", False, False),
                                 ("execution", False, True)]:
        cases = [r for r in rows if (r["visits"][0][0] == "fire") == fire
                 and (r["name"] == "varying") == varying]
        actual = run(binary, table, name + "_uses_only_the_required_managers", varying)
        assert len(actual) == len(cases) > 0, (len(actual), len(cases))
        for case, trace in zip(cases, actual):
            assert trace == expected(case), (case["name"], expected(case), trace)
        print(name, "variable" if varying else "fixed", len(cases), "rows,",
              sum(len(r["visits"]) for r in actual), "visits,",
              sum(r["reads"] for r in actual), "clock lookups OK")


if __name__ == "__main__":
    main()
