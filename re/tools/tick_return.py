#!/usr/bin/env python3
"""Compare GraphwarTickHandler::tick in two 2.0.60 originals and unstripped players.

Run real tick and add_event code on preallocated queues. For each identified
caller, also enter at the call itself and perturb the result register on return.
Stop before the next dispatch, Rc drop or caller ret. Register residues and
these bounded continuations cannot establish the original Rust return type.
"""
import argparse
from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import re
from struct import iter_unpack, pack, unpack
import subprocess

import capstone as cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, arm64_const as a, x86_const as x

from crossarch_emu import A64, elf_sections
from linux_oracle import REF_DIR, _require as check
from module_container_oracle import ANDROID
from owner_drop_oracle import player_image
from v2_task_d12_calls import LinuxElf, MiniEmu


@dataclass(frozen=True)
class Sites:
    tick: int
    add: int
    overflow: int
    borrowed: int
    process: int
    drop: int


LINUX = Sites(0x519840, 0x3D3530, 0x9253D0, 0x9252F0, 0x3D3630, 0x525CB0)
ARM = Sites(0x40B6E0, 0x3D7A40, 0x836D44, 0x836C70, 0x486970, 0x41CF70)


def player_sites(symbols):
    def pick(suffix):
        hits = {addr for addr, name in symbols if name.endswith(suffix)}
        check(len(hits) == 1, ("missing or ambiguous player symbol", suffix, hits))
        return hits.pop()

    sites = Sites(
        pick("::GraphwarTickHandler>::tick"),
        pick("::GraphwarEventQueue>::add_event"),
        pick("core::option::expect_failed"),
        pick("core::cell::panic_already_borrowed"),
        pick("::GraphwarEventHandler>::process_events"),
        pick("::GraphwarTickHandler>>>::drop_slow"),
    )
    ranges = {}
    for name, start in (("client", pick("::GraphwarGameClient>::tick")),
                        ("replay", pick("::GraphwarReplayPlayer>::inject_events")),
                        ("server", pick("::graphwar_game_server::game_server_thread"))):
        ranges[name] = range(start, min(pc for pc, _ in symbols if pc > start))
    return sites, ranges, pick("::GameServerData>::new"), pick("::GraphwarTickHandler>::new")


def x86_calls(path, sites, slots):
    # Include direct calls and all references to the discovered RIP-relative slots.
    # Fail on an unhandled use, e.g. loading the function pointer into a register.
    hits = {addr: [] for addr in [sites.tick, *slots]}
    if sites == LINUX:
        hits[0x9BAC98] = []
    needles = tuple(f" {addr:x} <".encode() for addr in hits)
    pattern = re.compile(rb"\s*([\da-f]+):\s+(\w+).*?\s([\da-f]+) <")
    cmd = ["objdump", "-d", "-j", ".text", "-Mintel", "--no-show-raw-insn", path]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, env={**os.environ, "LC_ALL": "C"}) as p:
        for line in p.stdout:
            if any(needle in line for needle in needles):
                m = pattern.match(line)
                check(m and m[2] == b"call", ("unexpected reference", line))
                hits[int(m[3], 16)].append(int(m[1], 16))
        check(p.wait() == 0, "objdump failed")
    if sites == LINUX:
        check(hits.pop(0x9BAC98) == [0x3C30C1, 0x3E2D35], "Linux RIP scan control")
    return sorted(pc for group in hits.values() for pc in group)


def callers(path, data, sites, ranges):
    sections = {s["name"]: s for s in elf_sections(data)}
    check(".relr.dyn" not in sections, "unsupported packed relocations")

    def raw(key):
        s = sections[key]
        return data[s["off"]:s["off"] + s["size"]]

    rel = {off: target for key in (".rela.dyn", ".rela.plt") if key in sections
           for off, info, target in iter_unpack("<QQq", raw(key))
           if info == (1027 if sites == ARM else 8)}
    slots = [a for a, target in rel.items() if target == sites.tick]
    if sites == ARM:
        check(not slots, "unexpected Android tick slot")
        found = []
        for i, (word,) in enumerate(iter_unpack("<I", raw(".text"))):
            if word & 0x7C000000 == 0x14000000:  # B or BL, signed imm26
                pc = sections[".text"]["va"] + 4 * i
                disp = ((word & 0x3FFFFFF) ^ 0x2000000) - 0x2000000
                if pc + 4 * disp == sites.tick:
                    check(word >> 31, ("unexpected B", hex(pc)))
                    found.append(pc)
        expected = {"replay": 0x3D8FB4, "client": 0x40AA1C, "server": 0x484CA0}
    else:
        found = x86_calls(path, sites, slots)
        if sites == LINUX:
            check(not slots and rel[0x9BAC98] == 0x3C2530, "Linux GOT control")
            expected = {"server": 0x451BD3, "client": 0x518297}
        else:
            expected = {name: pc for name, span in ranges.items() for pc in found if pc in span}
            # inject_events can inline the client tick and the following event pump.
            check(expected.keys() - {"replay"} == {"client", "server"}, ("missing player caller", expected))
    check(found == sorted(expected.values()), ("unexpected tick calls", found))
    print(" tick", hex(sites.tick), "slots", list(map(hex, slots)),
          "calls", {name: hex(pc) for name, pc in expected.items()})
    return expected


# Synthetic guest allocation. Both Rc boxes have {strong, weak, borrow} headers.
BOX, RC, FIFO, STAGE, EVENT, STOP, SP = (0x10000000 + n * 4096 for n in (0, 1, 2, 3, 4, 5, 8))
H, Q = BOX + 24, RC + 24
SAVED = ("RBX", "RBP", "R12", "R13", "R14", "R15")
MAX = (1 << 64) - 1
CASES = (
    # count, elapsed seconds and nanos, staging, deque head, panic
    (0, 0, 0, False, 0, None),
    (58, 3, 983_333_333, False, 2, None),
    (59, 3, 983_333_334, False, 0, None),
    (59, 3, 983_333_334, False, 3, None),
    (59, 3, 983_333_334, True, 0, None),
    (0xFFFFFFFF, 8, 999_999_999, False, 3, None),
    (1_000_000, 6, 0, True, 0, None),
    (59, MAX, 983_333_334, False, 0, "overflow"),
    (59, 3, 983_333_334, False, 0, "borrowed"),
)


def replay_frame(ops):
    """Find the saved handler and the Rc slot reused for the dequeued event."""
    handlers = []
    stack = {}
    stores = []
    for op, args in ops:
        if op == "lea":
            if match := re.fullmatch(r"(\w+), \[rax \+ 8\]", args):
                handlers.append(match[1])
            if match := re.fullmatch(r"(\w+), \[rsp \+ (0x[0-9a-f]+)\]", args):
                stack.setdefault(int(match[2], 16), []).append(match[1])
        elif op == "mov":
            if match := re.fullmatch(r"qword ptr \[rsp \+ (0x[0-9a-f]+)\], (\w+)", args):
                stores.append((int(match[1], 16), match[2]))
    saved = {reg.lower() for reg in SAVED}
    frames = [
        (offset, owner.upper(), handler.upper(), arg.upper(), payload.upper())
        for offset, owner in stores
        for handler in handlers
        for arg in stack.get(offset, ())
        for payload in stack.get(offset + 8, ())
        if len({handler, arg, payload, owner} & saved) == 4
        and 0 <= offset <= 64 * 8 - 72 and offset % 8 == 0
    ]
    check(len(frames) == 1, ("replay frame", frames))
    return frames[0]


class Probe:
    def __init__(self, name, path):
        self.name = name
        self.arm = name == "android"
        ranges = {}
        if self.arm:
            image = A64(path)
            check(sha256(image.data).hexdigest() == ANDROID, "unexpected Android reference")
            self.uc, self.sites = image.uc, ARM
            self.dis = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
            self.pc, self.sp = a.UC_ARM64_REG_PC, a.UC_ARM64_REG_SP
            self.arg, self.arg2 = a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1
            self.result, self.aliases = self.arg, {"x0", "w0"}
        else:
            if name == "linux":
                image, self.sites = LinuxElf(path), LINUX  # SHA and relocation control
            else:
                image, symbols = player_image(path)
                self.sites, ranges, make_data, make_tick = player_sites(symbols)
            self.uc = MiniEmu(image, dispatch_all=False).uc
            self.dis = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
            self.pc, self.sp = x.UC_X86_REG_RIP, x.UC_X86_REG_RSP
            self.arg, self.arg2 = x.UC_X86_REG_RDI, x.UC_X86_REG_RSI
            self.result, self.aliases = x.UC_X86_REG_RAX, {"rax", "eax", "ax", "ah", "al"}
        print(name, sha256(image.data).hexdigest())
        self.calls = callers(path, image.data, self.sites, ranges)
        self.dis.detail = True
        self.uc.mem_map(BOX, 0xA000)
        self.initial = self.uc.context_save()
        self.server_event, self.event_regs = EVENT, set()
        self.inline_dispatch = None
        self.stores = {}
        if ranges:
            self.player_receiver(ranges["server"].start, make_data, make_tick)
            tick = self.sites.tick
            self.tick_body = range(tick, min(pc for pc, _ in symbols if pc > tick))
            self.uc.hook_add(UC_HOOK_MEM_WRITE, self.on_store, begin=RC + 16, end=STAGE + 4 * 72 - 1)
            if "replay" in self.calls:
                [self.inline_dispatch] = {
                    pc for pc, n in symbols if n.endswith("::GraphwarEventHandler>::dispatch")
                }
                start = ranges["replay"].start
                code = self.read(start, self.calls["replay"] - start)
                ops = [(op, args) for _, _, op, args in self.dis.disasm_lite(code, start)]
                self.frame = replay_frame(ops)
        self.events = []
        self.uc.hook_add(UC_HOOK_CODE, self.on_add, begin=self.sites.add, end=self.sites.add)

    def player_receiver(self, worker, make_data, make_tick):
        # Observe &mut data.event_handler independently at GraphwarTickHandler::new.
        # Stub only the two Rc fields read after GameServerData::new returns.
        u = self.uc
        u.reg_write(self.sp, SP + 0x808)
        u.reg_write(self.arg, EVENT)
        u.emu_start(worker, make_data, count=32)
        check(u.reg_read(self.pc) == make_data, "server data constructor")
        data, rsp = u.reg_read(self.arg), u.reg_read(self.sp)
        check(rsp + 8 <= data <= SP + 0x808 - 120, "server data stack slot")
        for offset, ptr in ((24, RC), (88, BOX)):
            u.mem_write(data + offset, pack("<Q", ptr))
            u.mem_write(ptr, pack("<QQQ", 1, 1, 0))
        u.reg_write(self.sp, rsp + 8)
        u.reg_write(self.result, data)
        u.emu_start(unpack("<Q", self.read(rsp, 8))[0], make_tick, count=32)
        check(u.reg_read(self.pc) == make_tick and u.reg_read(self.sp) == rsp and
              u.reg_read(self.arg) == data + 32 and u.reg_read(self.arg2) == RC,
              "server tick constructor arguments")
        # Rebase the receiver onto the synthetic pre-call stack used in run().
        self.server_event = SP + (data + 32 - (rsp + 8))
        self.event_regs = {r for r in SAVED if u.reg_read(getattr(x, "UC_X86_REG_" + r)) == data + 32}

    def read(self, addr, size):
        return bytes(self.uc.mem_read(addr, size))

    def instruction(self, pc):
        return next(self.dis.disasm(self.read(pc, 16), pc, count=1))

    def on_add(self, u, *_):
        check(u.reg_read(self.arg) == Q and self.read(RC + 16, 8) == pack("<Q", MAX),
              "add_event outside exclusive borrow")
        ptr = u.reg_read(self.arg2)
        self.events.append(self.read(ptr, 8 if self.events else 12))

    def on_store(self, u, _, addr, size, value, __):
        # An inlined add_event must write a whole slot and increment exactly
        # one queue length under the same exclusive borrow. Check at release.
        if u.reg_read(self.pc) not in self.tick_body:
            return
        if addr == RC + 16 and not self.stores:
            return
        check(size == 8 and self.read(RC + 16, 8) == pack("<Q", MAX), "inline queue borrow")
        if addr != RC + 16:
            check(addr not in self.stores, "repeated inline store")
            self.stores[addr] = value & MAX
            return
        n = len(self.events)
        head, = unpack("<Q", self.read(Q + 16, 8))
        staged = self.read(Q + 56, 1) == b"\1"
        slot = STAGE + n * 72 if staged else FIFO + (head + n) % 4 * 72
        expected = {p: unpack("<Q", self.read(p, 8))[0] for p in range(slot, slot + 72, 8)}
        expected[Q + (48 if staged else 24)] = n + 1
        check(value == 0 and self.stores == expected, ("incomplete inline enqueue", self.stores))
        self.events.append(self.read(slot, 8 if n else 12))
        self.stores.clear()

    def run(self, case, caller=None, owners=2):
        old, sec, ns, buffered, head, error = case
        u = self.uc
        u.context_restore(self.initial)
        # A previous continuation may have translated this case's return
        # address as executable code instead of an emu_start stop.
        u.ctl_flush_tb()
        self.events.clear()
        u.mem_write(BOX, bytes(0xA000))
        u.mem_write(BOX, pack("<QQq", owners, 1, -1))
        u.mem_write(H + 16, pack("<QI", sec, ns))
        u.mem_write(H + 56, pack("<QI", RC, old))
        u.mem_write(RC, pack("<QQQ", 1, 1, int(error == "borrowed")))
        u.mem_write(Q, pack("<7QB", 4, FIFO, head, 0, 4, STAGE, 0, buffered))
        u.reg_write(self.arg, H)
        u.reg_write(self.sp, SP)
        start, end = self.sites.tick, STOP
        if caller:
            start = self.calls[caller]
            end = start + self.instruction(start).size
            # Only the live Rc, saved Rc slots and next receiver are modelled.
            u.mem_write(SP, pack("<Q", BOX) * 64)
            if self.arm:
                u.reg_write(a.UC_ARM64_REG_X29, SP + 0x100)
                u.reg_write(a.UC_ARM64_REG_X26 if caller == "replay" else a.UC_ARM64_REG_X19, BOX)
                u.reg_write(a.UC_ARM64_REG_X21, EVENT - 8)
                u.reg_write(a.UC_ARM64_REG_X28, EVENT - 32)
            else:
                release = self.instruction(end)
                check(release.mnemonic == "inc" and release.operands[0].mem.disp == 16,
                      ("unrecognized caller borrow release", hex(end)))
                base = release.reg_name(release.operands[0].mem.base).upper()
                for reg in SAVED:
                    ptr = self.server_event if caller == "server" and reg in self.event_regs else EVENT
                    u.reg_write(getattr(x, "UC_X86_REG_" + reg), BOX if reg == base else ptr)
                if caller == "replay":
                    offset, owner, handler, arg, payload = self.frame
                    check(base == owner, "replay tick owner")
                    u.mem_write(SP, bytes(64 * 8))
                    u.mem_write(SP + offset, pack("<Q", BOX))
                    u.mem_write(EVENT, pack("<Q", RC))
                    live = {owner: BOX, handler: EVENT, arg: SP + offset, payload: SP + offset + 8}
                    for reg in SAVED:
                        u.reg_write(getattr(x, "UC_X86_REG_" + reg), live.get(reg, 0))
        elif self.arm:
            u.reg_write(a.UC_ARM64_REG_LR, STOP)
        else:
            u.reg_write(self.sp, SP - 8)
            u.mem_write(SP - 8, pack("<Q", STOP))
        if error:
            end = getattr(self.sites, error)
        u.emu_start(start, end, count=500)
        check(u.reg_read(self.pc) == end, ("guest stop", case, hex(u.reg_read(self.pc))))
        if not error:
            check(u.reg_read(self.sp) == SP, "unbalanced stack")
        if error == "overflow":
            message = b"overflow when adding durations"
            check(u.reg_read(self.arg2) == len(message) and
                  self.read(u.reg_read(self.arg), len(message)) == message,
                  "unexpected duration failure")
        else:
            carry, ns = divmod(ns + 16_666_666, 1_000_000_000)
            sec += carry
            old = (old + 1) & 0xFFFFFFFF
        if error == "borrowed":
            ptr, length, line, col = unpack("<QQII", self.read(u.reg_read(self.arg), 24))
            source = b"src/graphwar_tick_handler.rs"
            check(length == len(source) and self.read(ptr, length) == source, "borrow panic file")
            if self.sites in (LINUX, ARM):
                check((line, col) == (76, 26), "reference borrow panic location")
            print(" borrow panic", source.decode(), line, col)
        events = [] if error else [pack("<QI", 1 << 63, old)]
        if not error and old % 60 == 0:
            events.append(pack("<Q", (1 << 63) + 1))
        check(not self.stores and self.events == events, ("add_event order", case, self.events))
        lengths = (0, len(events)) if buffered else (len(events), 0)
        fields = (self.read(H + 16, 12) + self.read(H + 64, 4) + self.read(RC + 16, 8)
                  + self.read(Q + 24, 8) + self.read(Q + 48, 8))
        check(fields == pack("<QIIQQQ", sec, ns, old, int(error == "borrowed"), *lengths),
              ("elapsed, count, borrow or lengths", case, fields.hex()))
        check(self.read(Q + 16, 8) == pack("<Q", head), "FIFO head changed")
        for i, expected in enumerate(events):
            pos = STAGE + i * 72 if buffered else FIFO + (head + i) % 4 * 72
            payload = self.read(pos, len(expected))
            check(payload == expected, ("queued payload", case, payload))
            fields += payload
        return fields, u.reg_read(self.result) if not error else None

    def continuation(self, caller, owners, replacement):
        fields, residue = self.run(CASES[2], caller, owners)
        u = self.uc
        u.ctl_flush_tb()
        if replacement is not None:
            check(replacement != residue, "ineffective perturbation")
            u.reg_write(self.result, replacement)
        live, trace = True, []
        inline = caller == "replay" and self.inline_dispatch is not None
        for _ in range(64 if inline else 24):
            pc = u.reg_read(self.pc)
            trace.append(pc)
            ins = self.instruction(pc)
            if pc in (self.sites.process, self.sites.drop, self.inline_dispatch) or ins.mnemonic == "ret":
                break
            if live:
                reads, writes = ins.regs_access()
                check(self.aliases.isdisjoint(map(ins.reg_name, reads)),
                      ("tick result read", hex(pc), ins.mnemonic, ins.op_str))
                live = {"x0", "w0", "rax", "eax"}.isdisjoint(map(ins.reg_name, writes))
            u.emu_start(pc, STOP, count=1)
        else:
            raise AssertionError(("continuation exceeded bound", caller))
        strong = owners - int(caller != "server")
        check(self.read(BOX, 24) == pack("<QQQ", strong, 1, 0), ("caller release", caller))
        arg = u.reg_read(self.arg)
        if not strong:
            check(pc == self.sites.drop and self.read(arg, 8) == pack("<Q", BOX), "Rc drop")
        elif caller == "client":
            check(ins.mnemonic == "ret", "client return")
            arg = None
        elif inline:
            event = SP + self.frame[0]
            check(pc == self.inline_dispatch and arg == EVENT and u.reg_read(self.arg2) == event,
                  "inline replay dispatch")
            check(self.read(event, 72) == self.read(FIFO, 72) and
                  self.read(Q + 16, 16) == pack("<QQ", 1, 1) and self.read(RC + 16, 8) == bytes(8),
                  "inline replay dequeue")
        else:
            expected = self.server_event if caller == "server" else EVENT
            check(pc == self.sites.process and arg == expected, "event dispatch")
        return trace, fields, arg, self.read(BOX, EVENT - BOX), live

    def verify(self):
        rows, regs = zip(*(self.run(case) for case in CASES))
        counts = tuple(unpack("<I", row[12:16])[0] for row, reg in zip(rows, regs) if reg is not None)
        results = tuple(r & 0xFFFFFFFF for r in regs if r is not None)
        print(" tick counts", counts, "registers", [hex(r) for r in regs if r is not None])
        check(rows[2] == rows[3], "FIFO head changed logical output")
        if self.name == "linux":
            check(regs[2:5] == (9, 0, STAGE), "Linux register control")
        elif self.arm:
            check(regs[2:5] == (Q, Q, Q + 32), "Android register control")
        elif self.name == "previous":
            check(results == counts, "previous player did not expose the former count")
        else:
            # A scratch value may coincide with the count (notably on wrap).
            # Require a counterexample in each normal exit family.
            for request in (False, True):
                check(any(r != n for r, n in zip(results, counts) if (n % 60 == 0) == request),
                      ("player retained the former count on this path", "request", request))
        for caller in self.calls:
            for owners in ([2] if caller == "server" else [2, 1]):
                baseline = self.continuation(caller, owners, None)
                check(baseline[1] == rows[2], "caller tick output")
                for seed in (0xBAD01111FFFFFFFF, 0xCAFE222200000001):
                    check(self.continuation(caller, owners, seed) == baseline,
                          ("result-dependent continuation", caller, owners))
                print(" ", caller, "owners", owners, "stop", hex(baseline[0][-1]),
                      "unread" if baseline[-1] else "overwritten before read")
        return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, required=True, help="unstripped Linux player")
    parser.add_argument("--previous", type=Path, help="former player returning u32")
    args = parser.parse_args()
    if args.previous and args.previous.samefile(args.player):
        parser.error("provide separate player and previous libraries")
    ref = Probe("linux", REF_DIR / "game/libgraphwarrust.so").verify()
    for name, path in (("android", REF_DIR / "steam/android-2.0.60/libgraphwarrust.so"),
                       ("player", args.player), ("previous", args.previous)):
        if path:
            check(Probe(name, path).verify() == ref, (name, "tick fields differ from Linux"))
    print("PASS: 7 normal paths and 2 panic-entry stops per image. No observed result use "
          "before the caller boundaries. Rust return type remains inferred.")


if __name__ == "__main__":
    main()
