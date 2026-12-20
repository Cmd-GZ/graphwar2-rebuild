#!/usr/bin/env python3
"""Observe manager lookups in the local, unoptimized Linux x86-64 Rust test.

Require the original result_scope_oracle.py rows. Only the third test run
substitutes ticks on return, locally to this process. Never attach to a game.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import threading

import frida

ROOT = Path(__file__).resolve().parents[1]
SLOTS = {
    "TickHandler": 1, "PlanePosManager": 6, "FunctionManager": 8, "TeamManager": 10,
    "LifeManager": 11, "ObstacleManager": 12, "TurnManager": 13,
    "EffectManager": 14, "ModeManager": 15, "EntityEffectManager": 17,
}
SITES = {
    "GameStateManager": {"fire_functions": "fire", "execute_results": "execute",
                         "current_tick": "tick", "queue_end_turn_trigger": "trigger"},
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


def build():
    cmd = ["cargo", "test", "--offline", "--no-run", "--message-format=json",
           "--test", "room_cycle_truth"]
    data = subprocess.check_output(cmd, text=True, cwd=ROOT.parent)
    binary, = [item["executable"] for item in map(json.loads, data.splitlines())
               if item.get("executable") and item["target"]["name"] == "room_cycle_truth"]
    return binary


def symbols(binary):
    # nm and Frida must agree on the offsets of this PIC test binary.
    table = {}
    for line in subprocess.check_output(["nm", "-C", "-S", binary], text=True).splitlines():
        m = re.fullmatch(r"(\w+) (\w+) [tT] <gw2_rebuild::\w+::Graphwar(\w+)>::(\w+)(.*)", line)
        if not m:
            continue
        addr, size, owner, method, suffix = m.groups()
        if owner == "GameStateManager" and method == "get_module":
            arg = re.fullmatch(r"::<gw2_rebuild::\w+::Graphwar(\w+)>", suffix)
            key = SLOTS.get(arg[1]) if arg else None
        elif not suffix or (method == "set_function_points" and suffix.startswith("::<")):
            key = SITES.get(owner, {}).get(method)
        else:
            continue
        if key is not None:
            assert key not in table, (key, line)
            table[key] = int(addr, 16), int(size, 16)
    required = set(SLOTS.values()).union(*(d.values() for d in SITES.values()))
    assert set(table) == required, required - table.keys()
    return table


TRACE = r"""
const base = Process.mainModule.base;
const inside = (pc, name) => {
    const [at, n] = sites[name];
    return at <= pc && pc < at + n;
};
let depth = 0, visits, refs, reads;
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
                if (depth++ === 0) { visits = []; refs = {}; reads = 0; }
                record(step);
                return;
            }
            if (!depth) return;
            const pc = this.returnAddress.sub(base).toUInt32();
            if (!["fire", "execute", "tick"].some(name => inside(pc, name))) return;
            this.direct = true;
            if (step !== "tick" && typeof step !== "number") record(step);
        },
        onLeave(result) {
            if (step === "fire" || step === "execute") {
                if (--depth === 0) send({visits, reads});
            } else if (this.direct && step === "tick") {
                if (vary) result.replace(200 + reads);
                ++reads;
            } else if (this.direct && typeof step === "number") {
                refs[step] = ptr(result.toString());
                record(step);
            }
        }
    });
}
"""


def run(binary, sites, test, vary):
    env = os.environ.copy()
    env.pop("GW2_RESULT_SCOPE_CLOCK", None)
    if vary:
        env["GW2_RESULT_SCOPE_CLOCK"] = "1"
    device = frida.get_local_device()
    stop = threading.Event()
    exited = threading.Event()
    messages, output = [], bytearray()

    def receive(child, fd, data):
        if child == pid:
            output.extend(data)
            if b"test result: ok. 1 passed" in output or b"test result: FAILED" in output:
                stop.set()

    pid = device.spawn([binary, "--exact", test, "--test-threads=1"], envp=env, stdio="pipe")
    device.on("output", receive)
    try:
        session = device.attach(pid)
        session.on("detached", lambda *args: exited.set())
        code = f"const sites = {json.dumps(sites)}, vary = {json.dumps(vary)};\n"
        script = session.create_script(code + TRACE)
        script.on("message", lambda msg, data: messages.append(msg))
        script.load()
        device.resume(pid)
        if not stop.wait(30) or b"test result: ok. 1 passed" not in output:
            raise RuntimeError(output[-1800:])
    finally:
        device.off("output", receive)
        if not exited.wait(2):
            try:
                device.kill(pid)
            except frida.ProcessNotFoundError:
                pass
    assert all(m["type"] == "send" for m in messages), messages
    return [m["payload"] for m in messages]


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
    binary = build()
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
              sum(r["reads"] for r in actual), "clock reads OK")


if __name__ == "__main__":
    main()
