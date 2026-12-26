#!/usr/bin/env python3
"""Compare end-turn scans in the pinned Linux server and an unstripped x86-64 player.

Use campaign_late_input's deterministic guests, scripted x/ shot and real
end-of-turn trigger. Inject deaths through each guest's set_alive. In the last
case only, clear one Team2 life bit at entry to the second scan to test which
scan feeds the winner. This intervention is not an ordinary gameplay trace.

Run with the reference venv and --check --player path/to/libgw2_rebuild.so.
Requires the room, manager and event layouts used by campaign_late_input.
"""

import argparse
import gc
import json
import struct
from pathlib import Path

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from campaign_late_input import Pair, SITES, phase, values
from game_client_oracle import HIGH
from linux_oracle import REF_DIR, SHA256, LinuxOracle, _require as check, emu
from player_machine import AX, DI, DX, IP, SI, SP


# Reference FDEs and callees. The player can duplicate/reorder call sites.
REFERENCE = {
    "end": (0x4759F0, 0x475F50),
    "scan": (0x473520, 0x47379D),
    "setter": (0x4780C0, 0x4782ED),
}
CALLEES = {
    "queue": (0x3D3530, "::GraphwarEventQueue>::add_event"),
    "ids": (0x453C60, "::GraphwarLifeManager>::get_all_entities"),
    "life": (0x454950, "::GraphwarLifeManager>::get_alive"),
    "team": (0x3C2120, "::GraphwarTeamManager>::get_team"),
    "advance": (0x463DA0, "::GraphwarTurnManager>::next_turn"),
    "pending": (0x463460, "::GraphwarTurnManager>::get_current_turn_soldiers"),
    "clock": (
        0x46D040,
        "::get_module_wk::<gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler>",
    ),
}
MUT = (1 << 64) - 1
BORROWS = {  # Life, Team, Turn
    "ids": (1, 0, 0),
    "life": (1, 0, 0),
    "team": (1, 1, 0),
    "advance": (0, 0, MUT),
    "pending": (0, 0, 1),
}
# Level, initial life by team, expected winner (None means continue), intervention.
CASES = (
    (7, (1, 1), 1, False),
    (0, (1, 0), 0, False),
    (0, (0, 1), 1, False),
    (0, (0, 0), 2, False),
    (0, (1, 1), None, False),
    (1, (1, 1), None, False),
    (7, (1, 0), 0, False),
    (7, (1, 1), 0, True),
)


class Branch(Pair):
    def ref_trace(self, u, pc):
        # Pair assumes both teams survive and that a capped turn awards Team2.
        # The new probes below check both results and the actual winner store.
        if SITES[pc] in ("test", "winner"):
            self.ref.append((SITES[pc], phase(self.r)))
        else:
            super().ref_trace(u, pc)


def player_bounds(pair):
    m = pair.b
    entries = {
        "end": pair.sites["end"],
        "scan": m.pick("::GraphwarGameStateManager>::get_alive_teams"),
        "setter": m.pick("::GraphwarGameStateManager>::set_state"),
    }
    return {k: (pc, min(p for p, _ in m.symbols if p > pc)) for k, pc in entries.items()}


def rip(ins):
    for arg in ins.operands:
        if arg.type == X86_OP_MEM and arg.mem.base == X86_REG_RIP:
            return ins.address + ins.size + arg.mem.disp


def sites(m, bounds, ref):
    """Identify executed callees by entry and their callers by return PC.

    The player can load a GOT entry before a loop, then call through a
    register inside it. Inspecting only direct and RIP-relative calls misses
    the life lookup in the video build.
    """
    hooks = {(pc if ref else m.pick(suffix)): name for name, (pc, suffix) in CALLEES.items()}
    hooks.update({bounds[k][0]: k for k in ("scan", "setter")})
    panic = m.rq(0x9BA6D0) if ref else m.one("core::cell::panic_already_borrowed")
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    callers = {}
    locations = {"end": set(), "setter": set()}
    for owner, (start, end) in bounds.items():
        code = list(cs.disasm(m.rd(start, end - start), start))
        for i, ins in enumerate(code):
            if owner == "scan" and ins.mnemonic == "ret":
                hooks[ins.address] = "result"
            if ins.mnemonic != "call":
                continue
            callers[ins.address + ins.size] = owner
            if owner not in locations or i == 0:
                continue
            arg = ins.operands[0]
            target = arg.imm if arg.type == X86_OP_IMM else None
            if (slot := rip(ins)) is not None:
                target = m.rq(slot)
            prev = code[i - 1]
            if target == panic and prev.mnemonic == "lea" and prev.op_str.startswith("rdi, [rip"):
                locations[owner].add(rip(prev))
    check(set(hooks.values()) == set(CALLEES) | {"scan", "setter", "result"}, hooks)
    # The two state publications share a borrow_mut Location even when one
    # is inlined. Match the metadata in each image without pinning source lines.
    shared = locations["end"] & locations["setter"]
    check(len(shared) == 1, ("state queue borrow", locations))
    loc = shared.pop()
    ptr, n, line, col = struct.unpack("<QQII", m.rd(loc, 24))
    path = b"src/graphwar_game_state_manager.rs"
    check(n == len(path) and m.rd(ptr, n) == path and line and col, hex(loc))
    if ref:
        check(loc == 0x9592D8, hex(loc))
    return hooks, callers


def entities(m):
    """Life table order, with the actual team and address of each alive bit."""

    def entries(index, off):
        return LinuxOracle.buckets(m, m.rq(m.managers[index] + off) + 24, 8)

    teams = {m.u32(k): m.rd(k + 4, 1)[0] for k in entries(10, 24)}
    rows = {m.u32(k): (teams[m.u32(k)], k + 4) for k in entries(11, 16)}
    check(sorted(t for t, _ in rows.values()) == [0, 1], rows)
    return rows


def observe(m, bounds, ref, live, prior, flip):
    hooks, callers = sites(m, bounds, ref)
    rows = entities(m)
    check(all(m.rd(ptr, 1)[0] == live[t] for t, ptr in rows.values()), rows)
    check(m.rq(m.gsm + 216) == m.queue)
    trace, scans = [], []

    def record(name, *data):
        borrows = tuple(m.rq(m.managers[i] - 8) for i in (11, 10, 13))
        check(borrows == BORROWS.get(name, (0, 0, 0)), (name, borrows))
        queue = m.rq(m.queue + 16)
        check(queue == (MUT if name in ("count", "publish", "waiting") else 0), (name, queue))
        check(name == "clock" or m.rd(m.gsm + 287, 1)[0] == prior, ("early winner", name))
        trace.append([name, phase(m), *data])

    def write(u, access, addr, size, value, _):
        pc = u.reg_read(IP)
        owner = "setter" if value == 2 and addr == m.gsm + 288 else "end"
        lo, hi = bounds[owner]
        check(size == 1 and lo <= pc < hi, ("unexpected state write", hex(pc), size, value))
        if addr == m.gsm + 287:
            record("winner", value)
        else:
            check(addr == m.gsm + 288 and phase(m) == 5 and value in (2, 6))
            if value == 6:
                record("ending")

    def mark(u, pc, *_):
        name = hooks[pc]
        owner = callers.get(m.rq(u.reg_read(SP)))
        if name in ("life", "team", "ids"):
            if owner != "scan":
                return
        elif name == "queue":
            if owner not in ("end", "setter"):
                return
        elif name in ("advance", "clock", "pending"):
            if owner != ("setter" if name == "pending" else "end"):
                return
        else:
            check(owner == "end", ("unexpected caller", name, owner))
        if name == "queue":
            check(u.reg_read(DI) == m.queue + 24)
            event = u.reg_read(SI)
            tag = m.rq(event) - HIGH
            if tag == 58:
                check(owner == "end")
                record("count", m.u32(event + 8))
            else:
                check(tag == 30, tag)
                state = m.rd(event + 8, 1)[0]
                record("publish" if owner == "end" else "waiting", state)
        elif name == "scan":
            check(u.reg_read(DI) == m.gsm)
            scans.append(phase(m))
            if flip and len(scans) == 2:
                check(scans == [5, 6] and trace[-1] == ["publish", 6, 6])
                [ptr] = [p for t, p in rows.values() if t == 1]
                check(m.rd(ptr, 1) == b"\x01")
                m.wr(ptr, b"\x00")
            record("scan")
        elif name in ("life", "team"):
            check(u.reg_read(DI) == m.managers[11 if name == "life" else 10])
            record(name, u.reg_read(SI) & 0xFFFFFFFF)
        elif name == "result":
            record(name, u.reg_read(AX) & 1, u.reg_read(DX) & 1)
        elif name == "setter":
            check(u.reg_read(DI) == m.gsm)
            record(name, u.reg_read(SI) & 255)
        elif name == "clock":
            check(u.reg_read(DI) == m.gsm + 224)
            record(name, m.rd(m.gsm + 287, 1)[0])
        else:
            reg, index = {"ids": (SI, 11), "advance": (DI, 13), "pending": (SI, 13)}[name]
            check(u.reg_read(reg) == m.managers[index])
            record(name)

    for pc in hooks:
        if ref:
            m.trace(pc, mark)
        else:
            m.uc.hook_add(UC_HOOK_CODE, mark, begin=pc, end=pc)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, write, begin=m.gsm + 287, end=m.gsm + 288)
    m.uc.ctl_flush_tb()
    return trace


def expected(rows, live, winner, flip):
    def scan(state, alive):
        yield ["scan", state]
        yield ["ids", state]
        for entity, (team, _) in rows.items():
            yield ["life", state, entity]
            if alive[team]:
                yield ["team", state, entity]
        yield ["result", state, *alive]

    result = [["count", 5, 1], *scan(5, live)]
    if winner is None:
        result.extend([["advance", 5], ["setter", 5, 2], ["waiting", 2, 2], ["pending", 2]])
    else:
        result.extend([["ending", 5], ["publish", 6, 6]])
        result.extend(scan(6, (1, 0) if flip else live))
        result.extend([["winner", 6, winner], ["clock", 6, winner]])
    return result


def branch(player, level, live, winner, flip):
    pair = Branch(player, level)
    current = pair.open()
    points, _ = pair.submit(3, current, {pid: "x/" for pid in current}, False)
    end = pair.execute(4, points, True)
    r, b = pair.r, pair.b
    for index, slug in ((10, "team"), (11, "life"), (13, "turn")):
        b.managers[index] = b.manager(slug + "_manager")
    dead = [e for e, (t, _) in entities(r).items() if not live[t]]
    for m, setter in ((r, 0x454B40), (b, b.pick("::GraphwarLifeManager>::set_alive"))):
        check(dead == [e for e, (t, _) in entities(m).items() if not live[t]])
        for entity in dead:
            m.invoke(setter, m.managers[11], entity, 0, 0, 0)
    if dead:
        before = pair.step(None)
        check(
            values(before, "LifeInfo") == [{"entity_id": e, "alive": False} for e in dead], before
        )
        check(not values(before, "TurnCountInfo"))
    trace = observe(r, REFERENCE, True, live, 3, flip)
    built = observe(b, player_bounds(pair), False, live, pair.undecided, flip)
    events = pair.step(end)
    check(trace == built, (level, live, flip, trace, built))
    final = winner is not None
    state = "EndingGame" if final else "WaitingForFunctions"
    check(values(events, "TurnCountInfo") == [{"turn_count": 1}])
    check(values(events, "GameStateInfo") == [{"game_state": state}])
    for m in (r, b):
        want = expected(entities(m), live, winner, flip)
        check(trace == want, (level, live, flip, trace, want))
        check(m.u32(m.gsm + 280) == 1 and phase(m) == (6 if final else 2))
        check(m.u32(m.gsm + 192) == int(final))
        if final:
            check(m.u32(m.gsm + 196) == end + 300 and m.rd(m.gsm + 287, 1)[0] == winner)
        check(not m.rq(m.queue + 16) and all(not m.rq(m.managers[i] - 8) for i in (10, 11, 13)))
    return dict(level=level, end=end, alive=live, flip=flip, winner=winner, trace=trace)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Do not disable upstream assertions")
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    print("Linux reference", SHA256, flush=True)
    rows = []
    for case in CASES:
        row = branch(args.player, *case)
        print("PASS", json.dumps(row, separators=(",", ":")), flush=True)
        rows.append(row)
        gc.collect()
    print(
        "SUMMARY",
        json.dumps(
            dict(
                cases=len(rows),
                scans=sum(step[0] == "scan" for r in rows for step in r["trace"]),
                endings=sum(r["winner"] is not None for r in rows),
                interventions=sum(r["flip"] for r in rows),
            )
        ),
    )


if __name__ == "__main__":
    main()
