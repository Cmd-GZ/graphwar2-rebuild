#!/usr/bin/env python3
"""Check the backend's broker call and the independent connection result.

Exercise the supplied 2.0.60 images and unstripped Linux players in Unicorn.
Run the real poll, frame decoder and room operations with scripted recv, close,
clock and logging. No host socket or worker is created. An older player optionally
serves as a positive control for the discarded BrokerTickSummary.
"""

import argparse
import struct
from pathlib import Path

from capstone.x86_const import X86_REG_RDI, X86_REG_RSI, X86_REG_RSP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ, x86_const

from lan_tick_return import (
    BROKER, LAN, InlineBackend, POISON, ROOT_PROCESS, body, edge, method,
)
from broker_events_oracle import UnexpectedEvent, frame, info, verified_rows
from broker_lifetime_oracle import ABSENT, DIRECT, Lifetime
from lan_lifetime_oracle import EMPTY, address
from linux_oracle import LinuxOracle, REF_DIR, _require as check
from module_container_oracle import AndroidOracle, MAGIC, a64c
from player_client_machine import PlayerRoom
from player_machine import AX, CX, DI, DX, SI, SP, Machine, backend_process_entry, rustc_196


REF = REF_DIR / "game/libgraphwarrust.so"
FD = 37
U64 = (1 << 64) - 1
CONNECTION = "server_broker_request_connection::ServerBrokerRequestConnectionClient"
STATES = {"Connecting", "WaitingForFunctions", "CalculatingResults",
          "SynchronizingResults", "ExecutingResults", "EndingGame", "Disconnected"}


def q(*items):
    return struct.pack(f"<{len(items)}Q", *items)


def owned_cursor(code, ptr, slot, reg):
    """The iterator may save its bounds for unwinding and move the cursor out of rbp."""
    spilled = slot == 0x108
    bound = "rdx" if spilled else "rbp"
    expected = [
        ("mov", f"{reg}, qword ptr [rsp + {slot + 8:#x}]"),
        ("mov", f"rcx, qword ptr [rsp + {slot + 16:#x}]"),
        ("lea", "rdx, [rcx + rcx*8]"), ("lea", f"{bound}, [{reg} + rdx*8]"),
    ]
    check([(i.mnemonic, i.op_str) for i in code[ptr:ptr + 4]] == expected,
          "owned batch pointer and length")
    tag = f"rsi, qword ptr [{reg} - 0x48]"
    hits = [i for i, ins in enumerate(code) if ins.mnemonic == "mov" and ins.op_str == tag]
    check(len(hits) == 1 and hits[0] > ptr + 4, "owned batch tag")
    load = hits[0]
    steps = [i for i in range(ptr + 4, load)
             if code[i].mnemonic == "add" and code[i].op_str == f"{reg}, 0x48"]
    limit = "r14" if reg == "r12" else "rbx"
    if spilled:
        limit, bound = "r15", "qword ptr [rsp + 0x48]"
        check([(op.mnemonic, op.op_str) for op in code[ptr+4:load]].count(("mov", bound + ", rdx")) == 1,
              "batch limit slot")
    check(len(steps) == 2 and steps[1] == load - 4 and
          [ins.op_str for ins in code[steps[0] + 1:steps[1]] if ins.mnemonic == "jmp"] ==
          [hex(code[load].address)] and
          [(ins.mnemonic, ins.op_str) for ins in code[load - 3:load - 1]] ==
          [("add", f"{limit}, 0x48"), ("cmp", f"{limit}, {bound}")] and
          code[load - 1].mnemonic == "je", "owned batch stride")
    return getattr(x86_const, "UC_X86_REG_" + reg.upper()), tag


def merged_events(code, connected_call, *, drain_call=None):
    """Anchor the branch consuming the drained batch and the first word of each event."""
    unlocks = [i for i, ins in enumerate(code) if ins.mnemonic == "xchg"]
    check(len(unlocks) == 2, "broker unlock paths")
    # Both compilers can keep the mutex in r14. The first unlock may
    # instead skip the drain and branch around the entire event loop.
    a, b = unlocks
    r14 = connected_call and code[a].op_str == "dword ptr [r14], eax"
    bypass = r14 and a + 2 < b and code[a + 2].mnemonic == "jne"
    first = r14 and not bypass
    i = unlocks[0] if first else unlocks[1]
    check(i + 6 < len(code), "truncated unlock sequence")
    unlock, wake, slow, start = code[i:i + 4]
    lock = "r14" if r14 else "r15" if connected_call else "rcx"
    check(unlock.op_str == f"dword ptr [{lock}], eax" and
          (wake.mnemonic, wake.op_str, slow.mnemonic) == ("cmp", "eax, 2", "je"),
          "unlock before batch")
    offset = None
    if connected_call:
        cursor, tag = x86_const.UC_X86_REG_RBP, "rsi, qword ptr [rbp - 0x48]"
        head = [(op.mnemonic, op.op_str) for op in code[i + 3:i + 6]]
        if bypass:
            check(a + 8 < b and [(op.mnemonic, op.op_str) for op in code[a + 1:a + 4:2]] == [
                ("cmp", "eax, 2"), ("mov", "rdi, r14"),
            ] and code[a + 4].mnemonic == "call" and code[a + 5].mnemonic == "jmp" and
                  code[a + 2].op_str == code[a + 5].op_str, "disconnected bypass")
            check([(op.mnemonic, op.op_str) for op in code[a + 6:a + 8]] == [
                ("lea", "rsi, [r15 + 0x18]"), ("lea", "rdi, [rsp + 0x90]"),
            ] and code[a + 8].mnemonic == "call" and code[a + 8] is drain_call,
                  "drain result address")
            check(head == [
                ("mov", "rax, qword ptr [rsp + 0x90]"),
                ("movabs", "rcx, 0x8000000000000000"),
                ("cmp", "rax, rcx"),
            ] and code[i + 6].mnemonic == "jne", "bypass result")
            offset = 0x90
        elif first:
            other = unlocks[1]
            check(i + 8 < other and other + 3 < len(code), "truncated first unlock profile")
            check([(op.mnemonic, op.op_str) for op in code[other:other + 2]] == [
                ("xchg", "dword ptr [r14], eax"), ("cmp", "eax, 2"),
            ] and code[other + 2].mnemonic == "je" and code[other + 3].mnemonic == "lea",
                  "disconnected unlock")
            offset = 0xF0 if head[0][1] == "rax, qword ptr [rsp + 0xf0]" else 0xD8
            check(head[:2] == [
                ("mov", f"rax, qword ptr [rsp + {offset:#x}]"), ("cmp", "rax, -1"),
            ] and code[i + 5].mnemonic == "je", "minus-one batch header")
            if (code[i + 6].mnemonic, code[i + 6].op_str) == ("mov", "rsi, r12"):
                cursor, tag = owned_cursor(code, i + 7, offset, "r12")
            else:
                check(offset == 0xD8 and
                      [(op.mnemonic, op.op_str) for op in code[i + 6:i + 8]] == [
                          ("mov", "rbp, qword ptr [rsp + 0xe0]"),
                          ("mov", "rcx, qword ptr [rsp + 0xe8]"),
                      ], "minus-one batch pointer")
        elif head == [
            ("mov", "rax, qword ptr [rsp + 0xf8]"),
            ("movabs", "rcx, 0x8000000000000000"),
            ("cmp", "rax, rcx"),
        ] and code[i + 6].mnemonic == "jne":
            offset = 0xF8
            if any(ins.op_str == "rsi, qword ptr [r14 - 0x48]" for ins in code):
                positions = [n for n, ins in enumerate(code) if hex(ins.address) == code[i + 6].op_str]
                check(len(positions) == 1 and positions[0] > i + 6, "owned batch jump")
                cursor, tag = owned_cursor(code, positions[0], offset, "r14")
        elif head == [
            ("mov", "rax, qword ptr [rsp + 0x108]"),
            ("lea", "rbp, [r13 + 1]"),
            ("cmp", "rax, rbp"),
        ]:
            check(i - 9 > a and [(op.mnemonic, op.op_str) for op in code[a:a + 2]] == [
                ("xchg", "dword ptr [r15], eax"), ("cmp", "eax, 2"),
            ] and code[a + 2].mnemonic == "je", "computed batch unlock")
            check(code[i - 7] is drain_call and code[i - 7].mnemonic == "call"
                  and [(op.mnemonic, op.op_str) for op in code[i - 9:i - 7]] == [
                      ("lea", "rsi, [rbx + 0x18]"), ("lea", "rdi, [rsp + 0x108]"),
                  ], "computed batch drain")
            loads = [j for j, op in enumerate(code[:i]) if op.mnemonic == "movabs"
                     and op.op_str == "r13, 0x7fffffffffffffff"]
            check(len(loads) == 1 and loads[0] < a, "computed batch header")
            offset = 0x108
            start = code[i + 5]
            target = code[i + 6]
            positions = [j for j, op in enumerate(code) if hex(op.address) == target.op_str]
            check(target.mnemonic == "jne" and len(positions) == 1 and positions[0] > i + 6,
                  "computed batch branch")
            cursor, tag = owned_cursor(code, positions[0], offset, "r14")
        elif (head[:2] == [("mov", "rax, qword ptr [rsp + 0xc8]"), ("cmp", "rax, r14")]
              and code[i + 5].mnemonic == "jne"):
            check(sum(op.mnemonic == "movabs" and op.op_str == "r14, 0x8000000000000000"
                      for op in code[:i]) == 1, "missing batch sentinel")
            offset = 0xC8
        else:
            raise AssertionError("connection result load")
        registers = ()
    else:
        check(start.mnemonic == "cmp" and start.op_str == "rbx, -1" and
              code[i + 4].mnemonic == "je", "batch presence")
        registers = x86_const.UC_X86_REG_RBX, x86_const.UC_X86_REG_R13, x86_const.UC_X86_REG_RBP
        cursor, tag = x86_const.UC_X86_REG_R13, "rsi, qword ptr [r13 - 0x48]"
    loads = [ins for ins in code[i + 4:] if ins.mnemonic == "mov" and ins.op_str == tag]
    check(len(loads) == 1, "event tag load")
    if first:
        check(i + 7 < code.index(loads[0]) < unlocks[1], "batch cursor outside the connected arm")
    if bypass:
        targets = [op.address for op in code if hex(op.address) == code[a + 2].op_str]
        check(len(targets) == 1 and targets[0] > loads[0].address, "bypass enters batch")
    return start.address, loads[0].address, registers, cursor, offset


def backend_epilogue(code, call):
    """Standalone x86-64 player profile, with no result use after the broker."""
    i = code.index(call) + 1
    check(i < len(code), "missing backend epilogue")
    op = code[i]
    check(op.mnemonic == "add" and op.op_str in ("rsp, 0x48", "rsp, 0x58"), "backend locals")
    locals_size = op.operands[1].imm
    expected = [("add", f"rsp, {locals_size:#x}")]
    expected.extend(("pop", reg) for reg in ("rbx", "r12", "r13", "r14", "r15", "rbp"))
    expected.append(("ret", ""))
    tail = code[i:i + len(expected)]
    check([(op.mnemonic, op.op_str) for op in tail] == expected, "standalone broker epilogue")
    # Account for the saved registers and the call's return address.
    return tail[-1].address, locals_size + 7 * 8


class Poll(PlayerRoom):
    """Use PlayerRoom's clock and entropy, without starting a game client."""

    def __init__(self, path=None, previous=False, *, backend_call=False, inline_events=False,
                 panic_unexpected=False):
        self.ref = path is None
        self.previous = previous
        check(not (previous and panic_unexpected), "old summary is a continue control")
        self.panic_unexpected = self.ref or panic_unexpected
        self.legacy = self.ref or rustc_196(path)
        check(not backend_call or not (self.ref or previous), "wrong backend call profile")
        self.standalone_call = backend_call
        self.seed = 12345
        Machine.__init__(self, path or REF, reference=self.ref)
        self.err = self.alloc(4)
        self.wr(self.err, struct.pack("<I", 11))  # EAGAIN
        self.inline = None
        self.backend_caller = self.RET_SENTINEL
        self.backend = self.alloc(24 + 0x270) + 24  # Rc<RefCell<_>> header for an inlined backend
        self.lan = self.backend + 0x110
        self.slot = self.backend + 0x228
        self.wr(self.backend, q(2))  # no replay or game client
        self.wr(self.lan, q(EMPTY if self.legacy else U64 - 1))
        self.buf = self.tail = b""
        self.inline_batch = None
        self.inline_events = inline_events
        self.batch_regs = ()
        check(not inline_events or not (self.ref or previous), "wrong event profile")

        if self.ref:
            check(self.rq(0x9BAC98) == 0x3C2530, "GOT control")
            self.entry = self.rq(0x9BA938)
            lan, process = self.rq(0x9BBD40), self.rq(0x9BBD70)
            check((self.entry, lan, process) == (0x515DC0, 0x457790, 0x4588D0), "backend GOT")
            new, self.stop, self.lookup = 0x4585E0, 0x4586D0, 0x458030
            drain, apply = 0x3E5A80, 0x458CE2
            self.install_logging(self.rq(0x9BA768), self.rq(0x9BA770))
            check(self.rq(0x9BA608) == 0x925660, "panic GOT")
            self.trace(0x925660, self.unexpected)
        else:
            lan = method(self, LAN, "process")
            new, self.stop, self.lookup, process = (
                method(self, BROKER, m) for m in ("new", "stop", "get_game_info", "process")
            )
            self.player_frame(lan, process)
            if panic_unexpected or inline_events:
                self.trace(self.one("core::panicking::panic"), self.unexpected)
            events = method(self, BROKER, "process_events", optional=inline_events)
            apply = method(self, BROKER, "apply", optional=inline_events)
            drain = method(self, CONNECTION, "process", legacy_params=("<S>", ""), optional=True)
            if inline_events:
                check(events is None and apply is None, "expected inlined batch and event loop")
                instructions = body(self, process)
                events, apply, self.batch_regs, self.cursor, self.batch_offset = merged_events(
                    instructions, drain is not None,
                    drain_call=edge(self, instructions, drain) if drain is not None else None,
                )
                if self.batch_offset is not None:
                    check((self.batch_offset in (0xD8, 0xF0)) != self.legacy, "connection result sentinel")
                print("inline event loop", hex(events), hex(apply))
            if drain is None:
                drain = self.inline_drain(process, events)
            self.trace(events, self.events)
            clock = {pc for pc, name in self.symbols
                     if name in ("<chrono::offset::utc::Utc>::now", "chrono::offset::utc::Utc::now")}
            check(len(clock) == 1, ("clock", clock))
            self.install_logging(clock.pop(), self.one("std::io::stdio::_print"))

        self.stub(lan, self.lan_call)
        self.trace(self.entry, self.backend_enter)
        self.trace(process, self.broker_call)
        self.trace(drain, self.drain)
        self.trace(apply, self.apply)
        self.invoke(new, self.slot)
        self.arc = self.rq(self.slot)
        check(self.blocks[self.arc] == (80, 8) and self.rq(self.arc) == 1, "connection owner")
        self.absent = self.u32(self.arc + 32)
        check(self.absent == (ABSENT if self.legacy else 0xFFFFFFFF), "Option<connection> niche")
        lock = self.arc + 16
        self.uc.hook_add(UC_HOOK_MEM_WRITE, self.lock_change, begin=lock, end=lock)
        self.uc.hook_add(UC_HOOK_MEM_WRITE, self.table_change, begin=self.slot + 8, end=self.slot + 55)
        if self.previous:
            self.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.summary_access,
                             begin=self.STACK_BASE, end=self.STACK_BASE + self.STACK_SIZE - 1)
        kind = "inline stream" if self.inline_batch is not None else "connection"
        print("root" if self.inline else "backend", hex(self.entry), "broker", hex(process), kind, hex(drain))

    def install_logging(self, clock, printer):
        self.stub(clock, lambda _: None)
        self.stub(printer, lambda _: None)
        if self.ref:
            self.stub(self.rq(0x9BA718), lambda u: self.wr(u.reg_read(DI), q(0, 1, 0)))

    def player_frame(self, lan, process):
        """Keep the standalone tail jump and the two non-tail call sites distinct."""
        entry = backend_process_entry(self)
        standalone = entry is not None
        self.entry = entry if standalone else self.pick(ROOT_PROCESS)
        code = body(self, self.entry)
        lan_call = edge(self, code, lan)
        call = edge(self, code, process, ("call", "jmp"))
        self.lan_after = lan_call.address + lan_call.size
        self.broker_after = call.address + call.size
        check(self.lan_after < call.address, "LAN must precede broker")
        if self.standalone_call:
            check(standalone and call.mnemonic == "call", "expected standalone backend call")
            ret, self.frame_size = backend_epilogue(code, call)
            self.trace(self.broker_after, self.after_call)
            self.trace(ret, self.backend_return)
        elif standalone:
            check(call.mnemonic == ("call" if self.previous else "jmp"), "backend broker transfer")
        else:
            check(not self.previous and call.mnemonic == "call", "unexpected inline broker ABI")
            self.inline = InlineBackend(self, self.backend, code, call)
            check(self.lan_after == self.inline.guard, "LAN return to broker guard")
            self.trace(self.broker_after, self.after_call)
        print("broker", call.mnemonic, hex(call.address), "in", "backend" if standalone else "root")

    def backend_return(self, u):
        check(u.reg_read(SP) == self.entry_sp and self.rq(self.entry_sp) == self.backend_caller,
              "backend epilogue stack restoration")
        check(self.broker_sp is None and not self.returned, "backend return order")
        self.returned = True

    def after_call(self, u):
        # A disabled broker reaches this site without a call.
        if self.broker_sp is not None:
            check(u.reg_read(SP) == self.broker_sp + 8, "broker stack restoration")
            u.reg_write(AX, POISON)
            u.reg_write(DX, POISON ^ 0xFF)
            self.broker_sp = None

    def inline_drain(self, process, events):
        """Locate the stream setup before the loop and the batch passed after unlock."""
        code = body(self, process)
        decoder = method(self, "graphwar_stream_buffer::GraphwarStreamBuffer", "read_event",
                         generic=("::<std::net::tcp::TcpStream>", ""))
        read = edge(self, code, decoder)
        [stream] = [i for i in code[:code.index(read)] if i.mnemonic == "lea"
                    and i.operands[1].mem.disp == 72 and not i.operands[1].mem.index]
        owner = stream.reg_name(stream.operands[1].mem.base)
        self.inline_owner = getattr(x86_const, "UC_X86_REG_" + owner.upper())
        self.trace(read.address, self.read_event)
        if self.inline_events:
            init = code[code.index(stream) - 3:code.index(stream)]
            check(len(init) == 3, "missing event vector")
            self.inline_batch = init[0].operands[0].mem.disp
            for i, (ins, value) in enumerate(zip(init, (0, 8, 0))):
                slot = self.inline_batch + 8 * i
                check(ins.mnemonic == "mov" and ins.op_str == f"qword ptr [rsp + {slot:#x}], {value}",
                      "initial event vector")
            check(read.address < events, "read before batch")
            return stream.address
        call = edge(self, code, events)
        load, receiver = code[code.index(call) - 2:code.index(call)]
        check(read.address < load.address and load.mnemonic == "lea" and
              load.operands[0].reg == X86_REG_RSI and receiver.mnemonic == "mov" and
              receiver.operands[0].reg == X86_REG_RDI, "inline process_events arguments")
        batch = load.operands[1].mem
        check(batch.base == X86_REG_RSP and not batch.index, "inline batch base")
        self.inline_batch = batch.disp
        return stream.address

    def read_event(self, u):
        check(self.locked() == 1 and u.reg_read(SI) == self.arc + 72, "inline stream receiver")
        check(self.batch == u.reg_read(SP) + self.inline_batch, "inline poll frame")
        self.reads += 1

    def trace(self, pc, callback):
        self.uc.hook_add(UC_HOOK_CODE, lambda u, *_: callback(u), begin=pc, end=pc)

    def stub(self, pc, callback):
        check(pc not in self.hooks, ("duplicate stub", hex(pc)))
        self.hooks[pc] = callback
        self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)

    def locked(self):
        return self.u32(self.arc + 16)

    def connected(self):
        return self.u32(self.arc + 32) != self.absent

    def connect(self):
        check(not self.connected() and not self.locked(), "synthetic connection")
        self.wr(self.arc + 24, q(98765, 451) + DIRECT + struct.pack("<I", FD))

    def host(self, u, name):
        if name == "__errno_location":
            return self.err
        if name in ("recv", "close"):
            check(self.locked() == 1 and self.connected(), ("unlocked stream", name))
            check(u.reg_read(DI) == self.u32(self.arc + 72) == FD, "broker fd")
            if name == "close":
                self.closed += 1
                return 0
            buf, n, flags = (u.reg_read(r) for r in (SI, DX, CX))
            check(flags in (0, 2), flags)
            self.peeks += int(flags == 2 and n == 2)
            if not self.buf:
                return 0 if self.eof else -1
            part = self.buf[:n if flags else min(n, 9)]
            self.wr(buf, part)
            if not flags:
                self.buf = self.buf[len(part):]
            return len(part)
        return super().host(u, name)

    def backend_enter(self, u):
        self.entry_sp = u.reg_read(SP)
        check(self.rq(self.entry_sp) == self.backend_caller, "backend return")

    def lan_call(self, u):
        check(u.reg_read(DI) == self.lan, "LAN receiver")
        if not self.ref:
            check(self.rq(u.reg_read(SP)) == self.lan_after, "LAN caller")
        self.calls.append("lan")

    def broker_call(self, u):
        self.calls.append("broker")
        sp, di, si = (u.reg_read(r) for r in (SP, DI, SI))
        if self.previous:
            check(si == self.slot and sp + 8 <= di and di + 40 <= self.entry_sp, "old result area")
            check(self.rq(sp) == self.broker_after, "old broker caller")
            self.summary = di
            self.handler_sp, self.written = sp, set()
        else:
            check(di == self.slot, "broker receiver in rdi")
            if self.inline or self.standalone_call:
                check(sp < self.entry_sp and self.rq(sp) == self.broker_after, "broker caller")
                if self.standalone_call:
                    check(self.entry_sp - sp == self.frame_size, "standalone backend frame")
                self.broker_sp = sp
            else:
                check(sp == self.entry_sp and self.rq(sp) == self.backend_caller, "not a tail transfer")

    def summary_access(self, u, op, p, n, value, _):
        if self.summary and p < self.summary + 33 and p + n > self.summary:
            check(u.reg_read(SP) <= self.handler_sp, "backend accessed the discarded summary")
            if op != UC_MEM_READ:
                self.written.update(range(p - self.summary, p + n - self.summary))

    def drain(self, u):
        check(self.batch is None and self.locked() == 1, "duplicate or unlocked connection poll")
        if self.inline_batch is None:
            check(u.reg_read(SI) == self.arc + 24, "connection receiver")
            self.batch = u.reg_read(DI)
        else:
            check(u.reg_read(self.inline_owner) == self.arc, "inline connection owner")
            self.batch = u.reg_read(SP) + self.inline_batch
        limit = self.broker_sp if self.inline or self.standalone_call else self.entry_sp
        check(u.reg_read(SP) + 8 <= self.batch and self.batch + 24 <= limit, "connection result")
        if self.summary:
            check(self.batch + 24 <= self.summary, "overlapping results")

    def events(self, u):
        check(not self.locked() and self.locks == [1, 0], "processing a locked batch")
        if self.inline_events:
            check(self.batch is not None and not self.batches, "inlined batch after unlock")
            if self.batch_regs:
                check(tuple(map(u.reg_read, self.batch_regs)) == self.header, "batch registers changed")
            else:
                check(u.reg_read(SP) + self.batch_offset == self.batch, "inlined connection result address")
                if self.batch_offset == 0x108:
                    check(u.reg_read(x86_const.UC_X86_REG_RBP) == 1 << 63 and
                          u.reg_read(AX) == self.header[0], "computed batch sentinel changed")
                if self.batch_offset == 0xC8:
                    check(u.reg_read(x86_const.UC_X86_REG_R14) == 1 << 63, "batch sentinel changed")
        else:
            args = [u.reg_read(r) for r in (DI, SI, DX)]
            want = ([self.summary] if self.previous else []) + [self.slot, self.batch]
            check(args[:len(want)] == want, "process_events arguments")
        self.batches += 1

    def lock_change(self, uc, op, p, size, value, _):
        check(size == 4 and self.locked() == 1 - value, "lock transition")
        self.locks.append(value)
        if value == 0 and self.batch and len(self.locks) == 2:
            # Inspect the returned Option<Vec<_>> before any event is consumed.
            self.header = struct.unpack("<3Q", self.rd(self.batch, 24))
            absent = 1 << 63 if self.legacy else U64
            if self.batch_regs:
                # A disconnect drops the accumulator before unlocking. Only
                # the capacity register carries the None sentinel then.
                live = tuple(map(uc.reg_read, self.batch_regs))
                check(live[0] == absent or self.header == live, ("batch snapshot", self.header, live))
                self.header = live
            cap, ptr, n = self.header
            if cap == absent:
                self.drained = None
            else:
                check(n <= cap <= 1024, ("batch header", cap, n))
                if cap:
                    check(self.blocks[ptr] == (72 * cap, 8), "event vector")
                self.drained = n

    def table_change(self, *args):
        check(not self.locked(), "room table modified under the connection lock")

    def apply(self, u):
        check(not self.locked() and self.locks == [1, 0], "event dispatch before unlock")
        if self.inline_events:
            check(self.batches == 1 and self.drained is not None and self.applied < self.drained,
                  "event outside batch")
            check(u.reg_read(self.cursor) == self.header[1] + 72 * (self.applied + 1),
                  "inlined event cursor")
        elif not self.ref:
            check(u.reg_read(DI) == self.slot, "apply receiver")
        self.applied += 1

    def unexpected(self, u):
        location = u.reg_read(DX)
        source = b"src/graphwar_server_broker_handler.rs"
        check(self.rq(location + 8) == len(source) and self.rd(self.rq(location), len(source)) == source,
              "unexpected panic origin")
        check(u.reg_read(SI) == 14 and self.rd(u.reg_read(DI), 14) == b"explicit panic",
              "unexpected panic text")
        check(not self.locked() and self.locks == [1, 0] and self.applied,
              "panic outside unlocked event loop")
        if self.ref:
            check(self.rq(u.reg_read(SP)) == 0x458FDE, "unexpected panic caller")
            check((self.u32(location + 16), self.u32(location + 20)) == (129, 22), "panic source line")
        raise UnexpectedEvent

    def rooms(self):
        result = []
        for key in LinuxOracle.buckets(self, self.slot + 8, 104):
            val = key + 32
            check(self.invoke(self.lookup, self.slot, key) == val, "room lookup")
            name = self.rd(self.rq(val + 8), self.rq(val + 16)).decode()
            addr = address(self.rd(key, 32))
            check(addr == address(self.rd(val + 24, 32)), "room key and advertised address")
            # Compare the populated tail only. SocketAddr and GameInfo have padding.
            result.append((name, addr, self.rd(val + 56, 10)))
        check(len(result) == self.rq(self.slot + 32), "room count")
        return sorted(result)

    def run(self, case, lan=False):
        self.applied = self.closed = self.peeks = self.batches = self.reads = 0
        self.calls, self.locks = [], []
        self.broker_sp = None
        self.returned = False
        self.summary = self.batch = None
        self.drained = "skipped"
        self.eof = case.get("eof", False)
        wire = self.tail + b"".join(map(frame, case.get("frames", ()))) * case.get("repeat", 1)
        end = len(wire) - case.get("cut", 0)
        self.buf += wire[:end]
        self.tail = wire[end:]
        enabled, connected = bool(self.rq(self.slot)), self.connected()
        old_lan = self.rq(self.lan)
        if lan:
            self.wr(self.lan, q(0))
        panic = False
        try:
            if self.inline:
                self.inline.invoke()
                check(self.broker_sp is None, "inline broker did not return to the root")
            else:
                self.invoke(self.entry, self.backend)
                if self.standalone_call:
                    check(self.returned, "backend skipped the expected epilogue")
        except UnexpectedEvent:
            panic = True
        self.wr(self.lan, q(old_lan))
        label = case["case"]
        check(self.calls == ["lan"] * lan + ["broker"] * enabled, (label, self.calls))
        check(self.locks == [1, 0] * (enabled + self.closed), (label, self.locks))
        check(not self.locked() and self.closed <= 1, (label, "lock/close"))
        check((self.batch is not None) == (enabled and connected), (label, "batch"))
        if self.inline_batch is not None:
            check(self.reads == self.peeks, (label, "inline read calls", self.reads, self.peeks))
        check(self.batches == int(not self.ref and enabled and connected), (label, "process_events"))
        count = self.drained if isinstance(self.drained, int) else 0
        check(panic == (self.panic_unexpected and case["unexpected"]), (label, "unexpected event policy"))
        expected = case.get("unexpected_at", count) if panic else count
        check(0 <= expected <= count and self.applied == expected,
              (label, self.applied, expected, self.drained))
        if self.previous and enabled:
            check(set(range(33)) <= self.written, (label, "partial summary write"))
            got = struct.unpack("<4QB", self.rd(self.summary, 33))
            self.summary = None
            removed = int(label in STATES or label == "removed")
            unexpected = int(case.get("unexpected", False))
            inserted = count - removed - unexpected - int(label == "absent")
            expected = (count, inserted, removed, unexpected, int(self.drained is None))
            check(got == expected, (label, "previous summary", got, expected))
            if label in ("replace", "removed", "absent", "burst", "final-data", "other"):
                print("Previous summary", label, got)
        rooms = self.rooms() if enabled else []
        result = dict(remaining=len(self.buf), peeks=self.peeks, drained=self.drained,
                      rooms=[r[0] for r in rooms], closed=bool(self.closed), connected=self.connected())
        for field, value in result.items():
            check(value == case[field], (label, field, value, case[field]))
        return result, rooms, self.locks

    def suite(self, cases):
        idle = dict(remaining=0, peeks=0, drained="skipped", rooms=[], closed=False,
                    connected=False, unexpected=False)
        rows = []
        self.wr(self.slot, q(0))
        for lan in (False, True):
            rows.append(self.run(dict(idle, case="disabled"), lan))
        self.wr(self.slot, q(self.arc))
        for lan in (False, True):
            rows.append(self.run(dict(idle, case="pending"), lan))
        for case in cases:
            if case["case"] in ("idle", "fresh", "other"):
                self.connect()
            rows.append(self.run(case, case["case"] == "replace"))
            if case["case"] == "fresh":
                self.closed, self.locks, self.batch = 0, [], None
                self.invoke(self.stop, self.slot)
                check(self.closed == 1 and self.locks == [1, 0], "explicit stop")
                rows.append(self.run(dict(idle, case="stopped", rooms=["again"])))
                self.connect()
        return rows


class Android(AndroidOracle):
    def _do_import(self, name):
        if name == "clock_gettime":
            self.wr(self.uc.reg_read(a64c.UC_ARM64_REG_X1), q(98765, 451))
            return 0
        return super()._do_import(name)


def android():
    """Check x8 at both boundaries, first pending and then with actual frames."""
    e = Android()
    life = Lifetime(e)
    e.wq(life.backend, 2)
    e.wq(life.backend + 0x110, EMPTY)
    life.run("start", DIRECT)
    calls = []

    def broker(u, *_):
        check(life.arg(0) == life.slot and life.arg(8) == life.arc, "ARM broker arguments")
        check(u.reg_read(a64c.UC_ARM64_REG_X30) == MAGIC, "ARM broker tail transfer")
        calls.append("broker")

    def drain(u, *_):
        check(life.arg(0) == life.arc + 24, "ARM connection receiver")
        check(life.arg(8) == u.reg_read(a64c.UC_ARM64_REG_SP) + 0x48, "ARM batch result")
        check(u.reg_read(a64c.UC_ARM64_REG_X30) == 0x48A154, "ARM batch caller")
        calls.append("drain")

    def read(peek):
        nonlocal buf
        check(life.arg(0) == life.arc + 72 and e.rq(life.arc + 16) & 0xFFFFFFFF == 1, "ARM stream")
        part = buf[:life.arg(2)]
        if not peek:
            buf = buf[len(part):]
        e.wr(life.arg(1), part)
        e.uc.reg_write(a64c.UC_ARM64_REG_X1, len(part))
        return 0

    e.uc.hook_add(UC_HOOK_CODE, broker, begin=0x48A078, end=0x48A078)
    e.uc.hook_add(UC_HOOK_CODE, drain, begin=0x3EA0CC, end=0x3EA0CC)
    life.hook(0, 0x80B6C8, lambda: read(True))
    life.hook(0, 0x80B820, lambda: read(False))
    e.invoke(0x407EF0, life.backend)
    check(calls == ["broker"] and life.nanos() == ABSENT, "ARM pending connection")
    life.run("worker")
    for event, expected in [(info(), ["a"]), (info("b"), ["b"]), (info(state="Connecting"), [])]:
        calls.clear()
        buf = frame(event) + b"\0"  # incomplete next header
        e.invoke(0x407EF0, life.backend)
        check(calls == ["broker", "drain"] and buf == b"\0", "ARM drain")
        check(e.rq(life.arc + 16) & 0xFFFFFFFF == 0, "ARM lock leaked")
        names = []
        for key in e.buckets(life.slot + 8, 104):
            val = e.invoke(0x489B98, life.slot, key)
            check(val == key + 32, "ARM room lookup")
            names.append(e.rd(e.rq(val + 8), e.rq(val + 16)).decode())
        check(names == expected and e.rq(life.slot + 32) == len(expected), "ARM room table")
    print("Android ARM64: x0 broker, x8 owner then connection batch, pending/insert/replace/remove")


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, required=True, help="unstripped Linux player ELF")
    ap.add_argument("--previous", type=Path, help="earlier Linux player with BrokerTickSummary")
    ap.add_argument("--inline-events", action="store_true",
                    help="require the batch and event loop inlined into the broker poll")
    ap.add_argument("--backend-call", action="store_true",
                    help="require a standalone call and checked epilogue instead of the original tail jump")
    ap.add_argument("--panic-unexpected", action="store_true",
                    help="require the player's explicit panic on unexpected events")
    args = ap.parse_args()
    if not __debug__:
        ap.error("use a Python interpreter with assertions enabled")
    if args.previous and args.previous.samefile(args.player):
        ap.error("provide separate player and previous libraries")
    cases = verified_rows()
    reference = Poll().suite(cases)
    android()
    if args.previous:
        check(Poll(args.previous, previous=True).suite(cases) == reference, "previous player differs")
        print("Previous player: stack result checked (frames, inserted, removed, unexpected, disconnected)")
    player = Poll(args.player, backend_call=args.backend_call, inline_events=args.inline_events,
                  panic_unexpected=args.panic_unexpected)
    check(player.suite(cases) == reference, "player differs")
    print(len(reference), "backend frames per Linux image including", len(cases), "broker fixtures")
    transfer = "root call and borrow release" if player.inline else "backend tail call"
    if player.standalone_call:
        transfer = f"standalone call and return, SP delta {player.frame_size:#x}"
    connection = "local event vector" if player.batch_regs else "separate connection result"
    print(f"Linux reference: backend tail call. Player: {transfer}, {connection}. Both: broker in rdi")
    if args.panic_unexpected:
        print("Unexpected GameHeartbeat: reference and player reach explicit panic after unlocking")
    else:
        print("Known difference: GameHeartbeat reaches the reference panic, player returns normally")


if __name__ == "__main__":
    main()
