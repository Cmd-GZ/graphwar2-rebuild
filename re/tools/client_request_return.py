#!/usr/bin/env python3
"""Compare Linux client request effects, AL residues and immediate callers.

The old player is a positive control for an enqueue flag. Neither AL nor a
caller ignoring it proves the source declaration. No sockets or Godot runtime.
"""
import argparse
from collections import Counter
from itertools import product
from pathlib import Path
import struct

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86_const import X86_OP_IMM
from unicorn import UC_HOOK_CODE

from add_bot_oracle import SITES
from function_requests import Guest, MASK, ORIG, cases, check_reference, words
from linux_oracle import _require as check
from player_machine import AX, DI, SI, TCP_HANDLER, module_getter
from player_node_misses import calls

HIGH = 1 << 63
RC_NAMES = {"B": "bot Rc", "T": "turn Rc", "H": "handler Rc"}


def after(m, pc, target):
    raw = m.rd(pc, 6)
    check(raw[:2] == b"\xff\x15", hex(pc))
    slot = pc + 6 + struct.unpack_from("<i", raw, 2)[0]
    check(m.rq(slot) == target == m.relative_slots[slot], hex(slot))
    return pc + 6


def first_access(m, cs, pc, budget=20):
    """Follow both successors until RAX is read, replaced, or leaves this caller."""
    while budget:
        budget -= 1
        ins = next(cs.disasm(m.rd(pc, 15), pc, count=1))
        reads, writes = ins.regs_access()
        if {"rax", "eax", "ax", "al", "ah"}.intersection(map(ins.reg_name, reads)):
            return {"read"}
        if {"rax", "eax"}.intersection(map(ins.reg_name, writes)):
            return {"overwrite"}
        if ins.mnemonic in ("ret", "call"):
            return {ins.mnemonic}
        pc += ins.size
        if ins.mnemonic.startswith("j"):
            op = ins.operands[0]
            check(op.type == X86_OP_IMM, ins.op_str)
            if ins.mnemonic == "jmp":
                pc = op.imm
            else:
                return first_access(m, cs, pc, budget) | first_access(m, cs, op.imm, budget)
    raise AssertionError(("unresolved caller", hex(pc)))


def callers(g):
    m = g.m
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    if g.reference:
        check(m.rq(0x9BAC98) == 0x3C2530 and after(m, 0x3C30C1, 0x3C2530) == 0x3C30C7)
        # The format call in on_chat_submitted really does test AL.
        check(first_access(m, cs, 0x4C461E) == {"read"})
    for key, sites, owners in (
        ("update", (0x3A559C, 0x3B6F9B, 0x51652E), (g.pc["edit"], g.pc["once"], g.pc["fire"])),
        ("fire", (0x514ACD,), ("::GraphwarBackend>::button_pressed",)),
        ("bot", SITES, ("::GraphwarRootNode>::process_button_pressed",)),
        ("chat", (0x4C4649,), ("::GraphwarSetupControl>::on_chat_submitted",)),
    ):
        dest = g.pc[key]
        if g.reference:
            returns = [after(m, pc, dest) for pc in sites]
        else:
            returns = []
            for owner in owners:
                entry = m.pick(owner) if isinstance(owner, str) else owner
                hits = [ops[i + 1][0] for ops, i in calls(m, entry, dest)]
                check(hits, (key, owner))
                returns.extend(hits)
        for pc in returns:
            result = first_access(m, cs, pc)
            check("read" not in result, (key, hex(pc), result))
            print(key, "after", hex(pc), sorted(result))


def functions(g, regs):
    rows = []
    for cfg in cases():
        row = g.case(**cfg)
        if g.reference:
            check_reference(cfg, row)
        key = cfg["entry"]
        if key in ("fire", "update") and not row["error"]:
            queued = any(e[0] == key for e in row["events"])
            ax = g.m.uc.reg_read(AX)
            ptr = next((RC_NAMES[k] for k, p in g.rc.items() if p == ax and k in RC_NAMES), None)
            regs[key].append((queued, ax & 255, ptr))
        # Panic sites are build-specific. Keep the error, borrow and ownership trace.
        rows.append((row["trace"], row["cache"], row["events"], row["error"]))
    check(len(rows) == 258)
    print(len(rows), "function requests and input callbacks")
    return rows


def connected(g, regs):
    """Use a synthetic typed lookup and the real handler borrow and queue."""
    m = g.m
    client, modules, handler, queue = [m.alloc(160) for _ in range(4)]
    # A caller-clobbered register can still hold the last handler pointer.
    # Keep the original layout, then vary all 16-byte aligned low bytes.
    base = (m.alloc(17 * 256 + 160) + 255) & ~255
    handlers = [handler] + [base + i * 256 + i * 16 for i in range(16)]
    for rc in (modules, *handlers, queue):
        m.wr(rc, words(3, 1, 0))
    m.wr(client, words(queue))
    m.wr(client + 64, words(modules))
    if g.reference:
        getter, receiver, add = 0x46B180, modules + 24, 0x3D3530
    else:
        getter, receiver = module_getter(m, TCP_HANDLER, modules, client)
        add = m.pick("::GraphwarEventQueue>::add_event")

    def lookup(u):
        check(u.reg_read(DI) == receiver and m.rq(handler) == 3)
        m.wr(handler, words(4))
        return handler

    def enqueue(u, *_):
        check(u.reg_read(DI) == queue + 24)
        check(m.rq(queue + 16) == m.rq(handler + 16) == MASK)
        check(m.rq(modules + 16) == 0 and m.rq(handler) == 4)
        calls_seen.append(m.rq(u.reg_read(SI)) - HIGH)

    check(getter not in m.hooks)
    m.hooks[getter] = lookup
    m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=getter, end=getter)
    m.uc.hook_add(UC_HOOK_CODE, enqueue, begin=add, end=add)
    m.uc.ctl_flush_tb()
    main, stage, msg = m.alloc(144), m.alloc(144), m.alloc(24)
    rows = []
    inputs = (("bot", 3), ("bot", 0xFFFFFFFF), ("chat", b""), ("chat", " π\0x ".encode()))
    for handler, (key, value) in product(handlers, inputs):
        g.watch = {modules + 16: "M", handler + 16: "H", queue + 16: "Q"}
        tag = 9 if key == "bot" else 70
        prefix = words(HIGH + tag, 0, 1, 0, 42).ljust(72, b"\0")
        for buffered, cid in product((0, 1), (None, 0, 18, 0xFFFFFFFF)):
            calls_seen = []
            m.wr(handler + 24, struct.pack("<II", cid is not None, 18 if cid is None else cid))
            # Both queues contain an older event with this tag. The main queue wraps.
            m.wr(queue + 24, words(2, main, 1, 1, 2, stage, 1, buffered))
            m.wr(main, bytes(72) + prefix)
            m.wr(stage, prefix + bytes(72))
            arg = value
            if key == "chat":
                cap = len(value) + 7 if value else 0
                ptr = m.new(cap, 1) if cap else 1
                m.wr(ptr, value)
                m.wr(msg, words(cap, ptr, len(value)))
                arg = msg
            g.tr, g.names, g.fail = [], {}, None
            ax = m.invoke(g.pc[key], client, arg)
            queued = bool(calls_seen)
            check(calls_seen == ([tag] if cid is not None else []), (key, cid, calls_seen))
            borrows = [s for s in g.tr if "=" in s]
            expected = ["M=1", "M=0", "H=-1"] + (["Q=-1", "Q=0"] if queued else []) + ["H=0"]
            check(borrows == expected, (key, cid, borrows))
            check(m.rd(main + 72, 72) == m.rd(stage, 72) == prefix)
            shape = words(
                2, main, 1, 1 + (queued and not buffered), 2, stage, 1 + (queued and buffered), buffered
            )
            check(m.rd(queue + 24, 64) == shape, (key, cid, buffered))
            for rc in (modules, handler, queue):
                check(m.rd(rc, 24) == words(3, 1, 0))
            if key == "chat" and value:
                check((ptr in m.blocks) == queued, "message ownership")
            if queued:
                event = stage + 72 if buffered else main
                if key == "bot":
                    body = struct.pack("<II", cid, value)
                else:
                    body = words(cap, ptr, len(value)) + struct.pack("<I", cid)
                    check(m.rd(ptr, len(value)) == value)
                check(m.rd(event, 8 + len(body)) == words(HIGH + tag) + body)
            regs[key].append((queued, ax & 255, RC_NAMES["H"] if ax == handler else None))
            rows.append((key, value, buffered, cid, calls_seen))
    check(len(rows) == 32 * len(handlers))
    for start in range(32, len(rows), 32):
        check(rows[start:start + 32] == rows[:32], ("handler-dependent queue", start))
    print(len(rows), "bot and chat requests across", len(handlers), "handler layouts")
    return rows


def run(path, previous=False):
    g = Guest(path)
    for k, pc, name in (("bot", 0x516970, "request_add_bot"), ("chat", 0x5172D0, "send_chat_message")):
        g.pc[k] = pc if g.reference else g.m.pick("::GraphwarGameClient>::" + name)
    callers(g)
    regs = {k: [] for k in ("fire", "update", "bot", "chat")}
    rows = functions(g, regs), connected(g, regs)
    for key, seen in regs.items():
        check({q for q, _, _ in seen} == {False, True}, key)
        print(key, "(queued, AL or Rc)", Counter((q, p or al) for q, al, p in seen))
        if previous:
            check(all(q == al for q, al, _ in seen), (key, "missing former AL flag"))
        else:
            yes = {al for q, al, _ in seen if q}
            no = {al for q, al, _ in seen if not q}
            check(yes & no, (key, "expected an AL value with and without an enqueue"))
    return rows


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path)
    ap.add_argument("--previous", type=Path)
    args = ap.parse_args()
    if not __debug__:
        ap.error("assertions required")
    if args.previous and args.player and args.previous.samefile(args.player):
        ap.error("provide two distinct players")
    ref = run(ORIG)
    for path, old in ((args.previous, True), (args.player, False)):
        if path:
            for expected, observed in zip(ref, run(path, old), strict=True):
                for i, (a, b) in enumerate(zip(expected, observed, strict=True)):
                    check(a == b, (path, i, a, b))


if __name__ == "__main__":
    main()
