#!/usr/bin/env python3
"""Run the real worker from the instructions passing a result to the sender through ret.

The stack, unbounded channel, shared Arc counts, mask and tokens are synthetic.
The real send decides ownership, and the actual caller releases any returned
values, the evolutionator and the sender. This is not a test of the OS thread.
"""

import argparse
from pathlib import Path
import struct

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86_const import X86_OP_MEM, X86_REG_RSP, X86_OP_IMM
from unicorn import UC_HOOK_MEM_WRITE
from linux_oracle import _require as check, emu
from player_machine import AX, DI, DX, IP, SI, SP, Machine, BotResultSend, rustc_196

HIGH = 1 << 63
U64 = 2**64 - 1
LEGACY = "gw2_rebuild::graphwar_computer_player_manager::GraphwarComputerPlayerManager::computer_function_thread"


def words(*xs):
    return struct.pack(f"<{len(xs)}Q", *xs)


def site(m, ref):
    classic = [p for p, n in m.symbols if n == LEGACY]
    if not ref and not classic:
        return BotResultSend(m)
    if ref:
        call, entry = 0x47A436, 0x3F27D0
    else:
        [worker] = classic
        end = min(p for p, _ in m.symbols if p > worker)
        targets = {p for p, n in m.symbols if n == "std::sync::mpmc::Sender<T>::send"}
        [pair] = [
            (i.address, i.operands[0].imm)
            for i in decode(m, worker, end - worker)
            if i.mnemonic == "call"
            and i.operands[0].type == X86_OP_IMM
            and i.operands[0].imm in targets
        ]
        call, entry = pair
    op, disp = struct.unpack("<Bi", m.rd(call, 5))
    check(
        op == 0xE8 and call + 5 + disp == entry and rustc_196(m.binary_file),
        "1.96 sender",
    )
    # The reference has no worker symbol. Legacy names erase the payload type.
    # Use only the ABI checks and the verified direct call in the worker body.
    send = BotResultSend.__new__(BotResultSend)
    send.call, send.after, send.entry, send.direct, send.vec_niche = (
        call,
        call + 5,
        entry,
        False,
        HIGH,
    )
    return send


def decode(m, pc, n):
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    return list(cs.disasm(m.rd(pc, n), pc))


def stack(ins, reg, op="lea"):
    a, b = ins.operands
    check(ins.mnemonic == op and ins.reg_name(a.reg) == reg, hex(ins.address))
    check(
        b.type == X86_OP_MEM and b.mem.base == X86_REG_RSP and not b.mem.index,
        hex(ins.address),
    )
    return b.mem.disp


def locate(m, s):
    tail = decode(m, s.after, 512)
    ret = next(i for i, x in enumerate(tail) if x.mnemonic == "ret")
    end = tail[ret].address
    drops = [i for i, x in enumerate(tail[:ret]) if x.mnemonic == "call"]
    ev, tx = drops[-2:]
    saved_tag = None
    if s.direct:
        dest = tail[0].operands[0].imm
        test = next(i for i, x in enumerate(tail) if x.address == dest)
        check(
            tail[0].mnemonic == "jmp"
            and tail[test].mnemonic == "cmp"
            and tail[test].operands[1].imm == 2
            and tail[test + 1].mnemonic == "je",
            "list caller",
        )
    else:
        test = 3 if s.vec_niche == HIGH else 2
        expected = (
            ["mov", "mov", "neg", "jo"] if s.vec_niche == HIGH else ["mov", "cmp", "je"]
        )
        check([x.mnemonic for x in tail[: test + 1]] == expected, "sender caller")
        if s.vec_niche != HIGH:
            check(tail[test - 1].operands[1].imm & U64 == U64, "wrong cmp")
    if s.vec_niche == HIGH and tail[tx - 1].mnemonic != "lea":
        # With sender drop inlined, the success edge still goes straight
        # to evolutionator cleanup, followed by a dispatch on Sender.
        dest = tail[test].operands[0].imm
        i = next(i for i, x in enumerate(tail[:ret]) if x.address == dest)
        expected = ["lea", "call", "mov", "test", "je", "lea", "cmp", "jne", "call"]
        check([x.mnemonic for x in tail[i:i+len(expected)]] == expected, "sender cleanup")
        ev_off = stack(tail[i], "rdi")
        tag = stack(tail[i + 2], "rax", "mov")
        payload = stack(tail[i + 5], "rdi")
        tx_off = payload - 8
        if tag == tx_off:
            width = "eax, 1"
        else:
            # 1.96 can spill a copy of the full discriminant after the
            # Sender. Require all three stores and execute them below.
            check(tx_off >= 0 and tx_off % 8 == 0 and tag == tx_off + 16, "sender payload")
            worker = max(p for p, _ in m.symbols if p <= s.call)
            heads = decode(m, worker, s.call - worker)
            ops = [(x.mnemonic, x.op_str) for x in heads]
            def saved(offset, source):
                base = "rsp" if offset == 0 else f"rsp + {offset:#x}" if offset > 9 else f"rsp + {offset}"
                return "mov", f"qword ptr [{base}], {source}"

            spills = [saved(tag, "rdi"), saved(tx_off, "rdi"), saved(payload, "rbx")]
            sites = [j for j in range(len(ops)) if ops[j:j+3] == spills]
            check(len(sites) == 1, "sender spill stores")
            j = sites[0]
            check(("mov", "rbx, rsi") in ops[:j], "sender pointer")
            check(not any(x.mnemonic == "call" for x in heads[:j]), "sender prologue")
            saved_tag = tag
            s.prologue = (worker, heads[j + 3].address)
            width = "rax, 1"
        check(tail[i + 6].op_str == width and tail[i + 7].operands[0].imm == tail[tx].address,
              "unexpected sender tag or target")
    else:
        ev_off = stack(tail[ev - 1], "rdi")
        tx_off = stack(tail[tx - 1], "rdi")
    setups = []
    for n in range(12, 36):
        pre = decode(m, s.call - n, n)
        if not pre or pre[-1].address + pre[-1].size != s.call:
            continue
        try:
            if s.direct:
                a, b, c, d = pre
                check(d.mnemonic == "mov" and d.op_str == f"r8d, {s.deadline:#x}", "deadline")
                out, arg, ptr = stack(a, "rdi"), stack(b, "rdx"), stack(c, "rsi", "mov")
            else:
                a, b, c = pre
                out, arg = stack(a, "rdi"), stack(c, "rdx")
                if saved_tag is not None and not tx_off:
                    check(b.mnemonic == "mov" and b.op_str == "rsi, rsp", "sender at rsp")
                    ptr = 0
                else:
                    ptr = stack(b, "rsi")
                check(ptr == tx_off, "wrong sender")
            setups.append((s.call - n, out, arg, ptr))
        except (AssertionError, ValueError):
            pass
    check(len(setups) == 1, ("worker send argument setup", len(setups), s.direct))
    [(start, out, arg, ptr)] = setups
    restore = tail[tx + 1]
    check(
        restore.mnemonic == "add" and restore.op_str.startswith("rsp, "),
        "worker stack release",
    )
    pops = tail[tx + 2 : ret]
    check(all(i.mnemonic == "pop" for i in pops), "worker epilogue")
    frame = restore.operands[1].imm + 8 * len(pops)
    check(0 < frame < 0x200 and frame % 16 == 8, "worker stack layout")
    return start, end, out, arg, ptr, ev_off, tx_off, frame, saved_tag


def reject(send, m, out, closed, vec):
    """Corrupt one return field, require the intended failure, then restore it."""
    u = m.uc
    original = m.rd(out, 32 if send.direct else 24)
    frame = vec if closed else None
    mutations = [(None, 0, "bot send result buffer")]
    if closed:
        if send.direct:
            mutations.append((0, 2, "bot list send result"))
        for off in range(0, 24, 8):
            at = off + 8 * send.direct
            mutations.append(
                (at, m.rq(out + at) ^ 1, "SendError did not return the original Vec")
            )
    else:
        if send.direct:
            mutations.append((0, 1, "bot list send result"))
        else:
            mutations.append(
                (0, U64 if send.vec_niche == HIGH else HIGH, "bot sender result")
            )
    for off, value, why in mutations:
        if off is None:
            u.reg_write(AX, value)
        else:
            m.wr(out + off, words(value))
        try:
            send.check_result(m, out, frame)
        except AssertionError as exc:
            check(str(exc) == why, ("wrong failure", str(exc), why))
        else:
            raise AssertionError(("missed mutation", why, off))
        finally:
            m.wr(out, original)
            u.reg_write(AX, out)
    return len(mutations)


def run(path, ref):
    m = Machine(path, reference=ref)
    u = m.uc
    s = site(m, ref)
    start, end, out, arg, ptr, ev, tx, frame, saved_tag = locate(m, s)
    sp = m.STACK_BASE + m.STACK_SIZE - 0x2000

    def run_to(pc, stop):
        u.ctl_flush_tb()
        u.emu_start(pc, stop, timeout=10000000)
        check(
            u.reg_read(IP) == stop,
            ("worker stop", hex(pc), hex(u.reg_read(IP)), hex(stop)),
        )

    rejected = 0
    for closed in (False, True):
        for cap, n in [(0, 0), (4, 0), (5, 3)]:
            first = len(m.frees)
            u.reg_write(SP, sp)
            m.wr(sp, bytes(0x200))
            m.wr(sp + frame, words(m.RET_SENTINEL))
            channel = m.new(512, 128)
            # Empty unbounded mailbox with a single sender and either one
            # receiver or a receiver that has already dropped its endpoint.
            m.wr(channel, bytes(512))
            m.wr(channel + 0x80, words(int(closed)))
            m.wr(channel + 0x108, words(0, 8, 0, 0, 8, 0))
            m.wr(channel + 0x180, words(1, int(not closed), int(closed)))
            if saved_tag is not None:
                # The three words can follow the return buffer or precede it.
                check(
                    saved_tag + 8 <= min(arg, ev)
                    and (out + 24 <= tx or saved_tag + 8 <= out),
                    "overlapping sender spill",
                )
                u.reg_write(SP, sp + frame)
                u.reg_write(DI, 1)
                u.reg_write(SI, channel)
                run_to(*s.prologue)
                check(u.reg_read(SP) == sp, "worker frame")
                check(m.rd(sp + tx, 24) == words(1, channel, 1), "sender spill")
            else:
                m.wr(sp + tx, words(1, channel))
            if s.direct:
                m.wr(sp + ptr, words(channel))
            # Preserve one extra reference to each of the five shared tables.
            # Let the guest release the last mask reference and its full buffer.
            arcs = [m.alloc(48) for _ in range(5)]
            functions, teams, pos, life, turn = arcs
            for a in arcs:
                m.wr(a, words(2 + (a in (functions, teams, pos)), 1))
            mask = m.new(600000, 1)
            block = m.new(48, 8)
            m.wr(block, words(1, 1, 0, 600000, mask, 600000))
            m.wr(
                sp + ev,
                words(
                    functions,
                    teams,
                    pos,
                    0x3F847AE147AE147B,
                    block,
                    pos,
                    life,
                    turn,
                    functions,
                    teams,
                ),
            )
            outer = m.new(cap * 48, 8) if cap else 8
            tokens = []
            for i, sz in enumerate((2, 0, 5)[:n]):
                buf = m.new(sz * 16, 8) if sz else 8
                if sz:
                    tokens.append(buf)
                    m.wr(buf, words(17, 0))
                m.wr(outer + 48 * i, words(sz, buf, int(bool(sz)), 0, 0, 0))
            vec = words(cap, outer, n)
            m.wr(sp + arg, vec)
            observe = []

            def take(u, op, addr, size, value, _):
                check(
                    addr == channel + 0x180 and size == 8 and value == 0, "sender count"
                )
                observe.append(len(m.frees) - first)

            hook = u.hook_add(
                UC_HOOK_MEM_WRITE, take, begin=channel + 0x180, end=channel + 0x187
            )
            run_to(start, s.entry)
            s.check_args(m, u, channel)
            check(
                u.reg_read(DI) == sp + out and u.reg_read(DX) == sp + arg,
                "argument registers",
            )
            run_to(s.entry, s.after)
            check(
                not observe and len(m.frees) == first and u.reg_read(AX) == sp + out,
                "premature drop",
            )
            s.check_result(m, sp + out, vec if closed else None)
            if n:
                rejected += reject(s, m, sp + out, closed, vec)
            run_to(s.after, end)
            check(u.reg_read(SP) == sp + frame, "frame balance")
            run_to(end, m.RET_SENTINEL)
            check(u.reg_read(SP) == sp + frame + 8, "worker return")
            u.hook_del(hook)
            expected = (tokens + ([outer] if cap else []) if closed else []) + [
                mask,
                block,
            ]
            check(observe == [len(expected)], ("sender timing", observe, expected))
            if closed:
                expected.append(channel)
            else:
                check(
                    m.rq(channel + 0x180) == 0 and m.rq(channel + 0x188) == 1,
                    "receiver",
                )
                chunk = m.rq(channel + 8)
                check(m.rd(chunk, 32) == vec + words(1), "first channel message")
            check(
                m.frees[first:] == expected,
                ("release sequence", m.frees[first:], expected),
            )
            check(all(m.rq(a) == 1 for a in arcs), "Arc balance")
    check(rejected == 6 + int(s.direct), "negative controls")
    print(
        f"PASS {s.call:#x} -> {s.entry:#x} after={s.after:#x} through={end:#x} ok={2 if s.direct else s.vec_niche:#x} 6 cases + {rejected} rejected"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", action="append", type=Path, default=[])
    args = parser.parse_args()
    run(Path(emu.SO), True)
    for path in args.player:
        run(path, False)


if __name__ == "__main__":
    main()
