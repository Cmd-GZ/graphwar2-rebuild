#!/usr/bin/env python3
"""Pair the Linux 2.0.60 event pump with unstripped optimized Linux players.

Run both guests in Unicorn with deterministic RandomState keys, an empty queue
and an empty subscription map. Use the guest name manager and its two real
callbacks. NameInfo observers are inert probe callbacks. Borrow conflicts are
injected at pump entry or the first observer, stopping at the panic entry.
A fresh handler exercises empty-map delivery and destruction separately.
Two additional checks flush a staged batch into a nonempty, wrapped deque.
Use --previous-handler with the matching earlier source when checking an
out-of-line dispatch build. No sockets, engine, real threads or fixture writes.
"""

import argparse
import contextlib
import gc
import io
import itertools
import json
import struct
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from typing import NamedTuple

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import (
    X86_OP_IMM, X86_OP_MEM, X86_OP_REG, X86_REG_RAX, X86_REG_RDI, X86_REG_RIP,
    X86_REG_RSI, X86_REG_RSP,
)
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, x86_const

from linux_oracle import REF_DIR, REPO_ROOT, LinuxOracle, _require as check
from player_machine import AX, DI, DX, IP, SI, SP, Machine, rustc_196

REFERENCE = REF_DIR / "game/libgraphwarrust.so"
HANDLER = "src/graphwar_event_handler.rs"
HIGH = 1 << 63
MASK = (1 << 64) - 1
NAMES = {6: "甲", 7: "乙★", 8: "ABC", 9: "a\0b", 10: "0123456789"}


def words(*xs):
    return struct.pack(f"<{len(xs)}Q", *xs)


def linux_sites(vm):
    # Machine verifies the whole reference image before these RVAs are used.
    check(vm.rq(0x9BAC98) == 0x3C2530, "Linux relocation control")
    check(vm.rq(0x9BAC80) == 0x3D3530 and vm.rq(0x9BA6D0) == 0x9252F0)
    return SimpleNamespace(
        ctor=0x519100,
        setter=0x519350,
        emit=0x518F10,
        subscribe=0x3D38F0,
        pump=0x3D3630,
        add=0x3D3530,
        append=(0x3D3530, None, None),
        flush=0x3D3410,
        panic=0x9252F0,
        panic_return=0x3D38B7,
        location=(467, 42),
        keys=vm.rq(0x9BA778 + 8),
        ident=0x9C10C0,
        dispatch=(0x3D3841,),
        pop_store={},
        event_slot=0x50,
        drop=(0x3D3893,),
        callback=0x3D372D,
        drop_staged=0x3D34F3,
        clone_staged=(0x3D34AE,),
        clone_offset=0,
        clone_name=0x518FAB,
    )


class Build(NamedTuple):
    library: Path
    previous_handler: Path | None

    def __str__(self):
        return str(self.library)


def inline_delivery(body, callback, drops, trap):
    """Derive the event stack slot from the callback and every normal drop.

    On the supported builds, the event has been moved into its final slot at
    the instruction following the queue release. The last release, after the
    panic call, only runs when the queue had no event. A loop specialized for
    an empty subscriber map has a second populated-queue release/drop pair.
    """
    prior = {i.address: prev for prev, i in zip(body, body[1:])}
    slots = set()
    for call, arg in [(callback, X86_REG_RSI)] + [(i, X86_REG_RDI) for i in drops]:
        mov = prior[call.address]
        check(mov.mnemonic == "mov", ("missing event address", hex(call.address)))
        dst, src = mov.operands
        check(dst.type == X86_OP_REG and dst.reg == arg and src.type == X86_OP_REG)
        [disp] = {
            i.operands[1].mem.disp for i in body
            if i.address < call.address and i.mnemonic == "lea"
            and i.operands[0].reg == src.reg and i.operands[1].mem.base == X86_REG_RSP
            and not i.operands[1].mem.index
        }
        slots.add(disp)
    [offset] = slots
    check(offset > 0 and offset % 8 == 0, ("invalid event slot", offset))
    releases = queue_releases(body, trap.address)
    check(len(releases) == len(drops) in (1, 2), ("delivery paths", releases))
    return releases, offset


def queue_releases(body, trap):
    """Find release sites for a populated queue. Verify the stored address at runtime."""
    borrow = {
        i.operands[0].mem.base
        for i in body if i.mnemonic == "mov"
        and i.operands[0].type == X86_OP_MEM and i.operands[0].size == 8
        and i.operands[0].mem.disp == 16 and not i.operands[0].mem.index
        and i.operands[1].type == X86_OP_IMM and i.operands[1].imm & MASK == MASK
    }
    check(len(borrow) == 1, ("queue register", borrow))
    releases = {}
    aliases = set()
    for ins in body:
        if ins.address >= trap:
            break
        if ins.mnemonic == "lea":
            dst, src = ins.operands
            if (dst.size == 8 and src.mem.base in borrow and src.mem.disp == 16
                    and not src.mem.index):
                aliases.add(dst.reg)
        if ins.mnemonic not in ("mov", "inc"):
            continue
        dst = ins.operands[0]
        if dst.type != X86_OP_MEM or dst.size != 8 or dst.mem.index:
            continue
        if ins.mnemonic == "mov":
            src = ins.operands[1]
            if dst.mem.disp != 16 or src.type != X86_OP_IMM or src.imm != 0:
                continue
            check(dst.mem.base in borrow, "queue register")
        elif dst.mem.disp or dst.mem.base not in aliases:
            continue
        releases[ins.address + ins.size] = ins.address
    check(releases, "missing queue release")
    return releases


def inline_append(body):
    """Find the completed NameInfo before the queue chooses FIFO or staging."""
    matches = []
    for tag, store, flag in zip(body, body[1:], body[2:]):
        if tag.mnemonic != "movabs" or store.mnemonic != "mov" or flag.mnemonic != "cmp":
            continue
        reg, imm = tag.operands
        if imm.type != X86_OP_IMM or imm.imm & MASK != HIGH + 60:
            continue
        dst, src = store.operands
        check(dst.type == X86_OP_MEM and dst.size == 8 and dst.mem.base == X86_REG_RSP
              and not dst.mem.index and src.type == X86_OP_REG and src.reg == reg.reg)
        guard, off = flag.operands
        check(guard.type == X86_OP_MEM and guard.size == 1 and not guard.mem.index
              and guard.mem.disp == 80 and off.type == X86_OP_IMM and off.imm == 0)
        base = flag.reg_name(guard.mem.base).upper()
        matches.append((flag.address, dst.mem.disp, getattr(x86_const, "UC_X86_REG_" + base)))
    [append] = matches
    return append


def player_sites(vm, previous_handler):
    """Resolve call sites per build. Event drop glue has multiple copies."""
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True

    def calls(pc, *, before_return=False, body=None):
        end = min(p for p, _ in vm.symbols if p > pc)
        result = []
        for ins in md.disasm(vm.rd(pc, end - pc), pc):
            # The pump and flush also drop on unwind after their normal epilogues.
            if before_return and ins.mnemonic == "ret":
                return result
            if body is not None:
                body.append(ins)
            if ins.mnemonic != "call":
                continue
            arg = ins.operands[0]
            if arg.type == X86_OP_IMM:
                result.append((ins, arg.imm))
            elif arg.type == X86_OP_MEM and arg.mem.base == X86_REG_RIP:
                slot = ins.address + ins.size + arg.mem.disp
                target = vm.relative_slots.get(slot)
                check(target is not None and vm.rq(slot) == target, ("missing GOT slot", hex(slot)))
                result.append((ins, target))
            elif (
                arg.type == X86_OP_MEM
                and arg.mem.base == X86_REG_RAX
                and not arg.mem.index
                and arg.mem.disp == 32
            ):
                result.append((ins, "callback"))
        check(not before_return, ("missing epilogue", hex(pc)))
        return result

    def site(rows, *targets):
        hits = [ins for ins, dest in rows if dest in targets]
        check(len(hits) == 1, ("expected one call", targets, [hex(i.address) for i in hits]))
        return hits[0]

    # rustc 1.96 can also emit legacy symbols for the application crate.
    legacy = any(n.endswith("::GraphwarEventHandler::process_events") for _, n in vm.symbols)

    def method(suffix):
        return suffix.replace(">::", "::") if legacy else suffix

    pump = vm.pick(method("::GraphwarEventHandler>::process_events"))
    emit = vm.pick(method("::GraphwarNameManager>::send_all_info_events"))
    flush = vm.pick(method("::GraphwarEventQueue>::send_buffer"))
    add = vm.pick(method("::GraphwarEventQueue>::add_event"))
    panic = vm.one("core::cell::panic_already_borrowed")
    event = "gw2_rebuild::graphwar_event::GraphwarEvent"
    drop_glue = "drop_in_place" if rustc_196(vm.binary_file) else "drop_glue"
    drops = vm.sites(f"core::ptr::{drop_glue}{'' if legacy else '::'}<{event}>")
    body = []
    pump_calls = calls(pump, before_return=True, body=body)
    flush_calls = calls(flush, before_return=True)
    emit_body = []
    emit_calls = calls(emit, before_return=True, body=emit_body)
    clone_event = vm.one(f"<{event} as core::clone::Clone>::clone")
    clone_string = vm.one("<alloc::string::String as core::clone::Clone>::clone")
    if any(dest == clone_event for _, dest in flush_calls):
        staged = (site(flush_calls, clone_event).address,)
        offset = 0
    else:
        # The inlined enum clone calls String::clone on NameInfo's field.
        # Watch every string arm and require a single executed site below.
        staged = tuple(i.address for i, dest in flush_calls if dest == clone_string)
        check(staged, "missing staged clone")
        offset = 8
    if any(dest == add for _, dest in emit_calls):
        site(emit_calls, add)
        append = (add, None, None)
    else:
        append = inline_append(emit_body)
    if not any(dest in drops for _, dest in flush_calls):
        clear = vm.pick(method("::GraphwarEventQueue>::clear_buffer"))
        site(flush_calls, clear)
        drop_staged = site(calls(clear, before_return=True), *drops)
    else:
        drop_staged = site(flush_calls, *drops)
    trap = site(pump_calls, panic)
    dispatch_name = method("::GraphwarEventHandler>::dispatch")
    if previous_handler is not None:
        # A separate helper existed in earlier player builds.
        entry = vm.pick(dispatch_name)
        site(pump_calls, entry)
        dispatch, event_slot = (entry,), None
        callback = site(calls(entry), "callback")
        drop_calls = [site(pump_calls, *drops)]
    else:
        check(not any(n.endswith((dispatch_name, method("::GraphwarEventHandler>::process_events_with")))
                      for _, n in vm.symbols), "unexpected out-of-line dispatch")
        callback = site(pump_calls, "callback")
        drop_calls = [i for i, dest in pump_calls if dest in drops]
        releases, event_slot = inline_delivery(body, callback, drop_calls, trap)
        dispatch = tuple(releases)
    [keys] = [
        pc
        for pc, name in vm.symbols
        if name.startswith("<std::hash::random::RandomState>::new::KEYS::")
        and name.endswith("::__RUST_STD_INTERNAL_VAL")
    ]
    # Keep the panic Location check tied to the source of this player.
    [location] = [
        (i, line.index("borrow_mut") + 1)
        for i, line in enumerate((previous_handler or REPO_ROOT / HANDLER).read_text().splitlines(), 1)
        if "let Some(event) = self.queue.borrow_mut().get_event()" in line
    ]
    return SimpleNamespace(
        ctor=vm.pick(method("::GraphwarNameManager>::new")),
        setter=vm.pick(method("::GraphwarNameManager>::set_name")),
        emit=emit,
        subscribe=vm.pick(method("::GraphwarEventHandler>::subscribe_to_event")),
        pump=pump,
        add=add,
        append=append,
        flush=flush,
        panic=panic,
        panic_return=trap.address + trap.size,
        location=location,
        keys=keys,
        ident=vm.pick(method("::GraphwarIdMaker>::get_unique_id::CURRENT_ID")),
        dispatch=dispatch,
        pop_store=releases if previous_handler is None else {},
        drop=tuple(i.address for i in drop_calls),
        event_slot=event_slot,
        callback=callback.address,
        drop_staged=drop_staged.address,
        clone_staged=staged,
        clone_offset=offset,
        clone_name=site(emit_calls, clone_string).address,
    )


class BorrowConflict(Exception):
    """Stop before any panic formatting or unwinding."""


class Bus(Machine):
    def host(self, u, name):
        if name in ("pthread_atfork", "__cxa_thread_atexit_impl", "__register_atfork"):
            return 0
        if name == "syscall" and u.reg_read(DI) == 318:
            n = u.reg_read(DX)
            check(n <= 256)
            self.wr(u.reg_read(SI), bytes(range(n)))
            return n
        return super().host(u, name)

    def __init__(self, player, seed=12345):
        self.orig = player is None
        # Machine prints the image hash. Report it only once per image below.
        with contextlib.redirect_stdout(io.StringIO()) as output:
            super().__init__(REFERENCE if self.orig else player.library, reference=self.orig)
        self.image = output.getvalue().strip()
        self.s = linux_sites(self) if self.orig else player_sites(self, player.previous_handler)
        check(0 <= self.s.keys <= 65536 - 24, "RandomState TLS offset")
        self.wr(self.tls + self.s.keys, words(seed, 45678, 1))
        # Rc<RefCell<GraphwarEventQueue>> held by the handler and name manager.
        self.queue = self.alloc(88)
        self.wr(self.queue, words(2, 1, 0, 0, 8, 0, 0, 0, 8, 0, 0))
        self.handler = self.new_handler()
        self.manager = self.invoke(self.s.ctor, self.handler, self.queue, MASK)
        check(
            (
                self.rq(self.manager),
                self.rq(self.manager + 8),
                self.rq(self.manager + 16),
                self.rq(self.manager + 32),
            )
            == (1, 4, 0, self.queue)
        )
        check(self.rq(self.manager + 80) == seed)
        check(self.u32(self.s.ident) == 3)

    def new_handler(self):
        handler = self.alloc(56)
        ctrl = self.alloc(32)
        self.wr(ctrl, b"\xff" * 32)
        self.wr(handler, words(self.queue, ctrl, 0, 0, 0, 123456, 123457))
        return handler

    def init_names(self):
        for pid, s in NAMES.items():
            raw = s.encode()
            arg = self.alloc(24)
            ptr = self.new(len(raw) + 17, 1)
            self.wr(ptr, raw)
            self.wr(arg, words(len(raw) + 17, ptr, len(raw)))
            self.invoke(self.s.setter, self.manager + 24, pid, arg)
        self.invoke(self.s.pump, self.handler)
        check(self.rq(self.queue + 48) == 0 and self.rq(self.manager + 72) == 5)

    def put(self, tag, x):
        p = self.alloc(72)
        self.wr(p, words(HIGH + tag, x))
        self.invoke(self.s.add, self.queue + 24, p)

    def string_event(self, tag, x, s):
        check(tag in (22, 60))
        raw = s.encode()
        data = self.new(len(raw) + 10, 1)
        self.wr(data, raw)
        event = self.alloc(72)
        self.wr(event, words(HIGH + tag, len(raw) + 10, data, len(raw), x))
        self.invoke(self.s.add, self.queue + 24, event)
        return data

    def register(self, n):
        name = b"name_info_event"
        text = self.alloc(len(name))
        self.wr(text, name)
        fn = self.alloc(16)
        self.fn = fn
        self.wr(fn, b"\xc3")
        vt = self.alloc(40)
        # The guest dispatches through FnMut::call_mut at vtable +32.
        self.wr(vt, words(0, 8, 8, 0, fn))
        for _ in range(n):
            data = self.new(8, 8)
            self.wr(data, words(self.u32(self.s.ident)))
            self.invoke(self.s.subscribe, self.handler, text, len(name), data, vt)
        check(self.u32(self.s.ident) == 3 + n)
        self.order = {}
        self.cb = {}
        for bucket in LinuxOracle.buckets(self, self.handler + 8, 56):
            tag = self.rq(bucket)
            self.order[tag] = []
            for row in LinuxOracle.buckets(self, bucket + 8, 24):
                seq = self.u32(row)
                self.order[tag].append(seq)
                self.cb[self.rq(row + 8)] = (seq, self.rq(self.rq(row + 16) + 32))
        check(sorted(self.order[60]) == list(range(3, n + 3)))
        check(self.order[5] == [1] and self.order[14] == [2])

    def describe(self, p):
        tag = self.rq(p) - HIGH
        if tag in (22, 60):
            size, ptr, n = struct.unpack("<3Q", self.rd(p + 8, 24))
            check(size >= n and self.blocks[ptr] == (size, 1))
            return (tag, 0 if tag == 22 else self.u32(p + 32), self.rd(ptr, n).decode())
        check(tag in (2, 5, 14))
        return (tag, self.u32(p + 8))

    def at(self, pc, fn):
        self.uc.hook_add(UC_HOOK_CODE, lambda u, *_: fn(u), begin=pc, end=pc)

    def watch(self, leak=0):
        self.leak = leak
        self.active = 0
        self.current = None
        self.pop_store = None
        self.must_free = None
        self.emits = []
        self.ownership = []
        self.seen = []
        self.turn = 0
        self.log = []
        self.cbids = []
        self.trap = None
        self.deliveries = set()
        self.releases = set()
        for pc in self.s.dispatch:
            self.at(pc, self.dispatch)
        for pc in self.s.drop:
            self.at(pc, self.drop)
        self.at(self.s.callback, self.callback)
        self.at(self.s.append[0], self.append)
        self.at(self.s.panic, self.conflict)
        self.at(self.s.drop_staged, self.discard_staged)
        self.clone_pc = None
        for pc in self.s.clone_staged:
            self.at(pc, self.clone_staged)
        self.at(self.s.clone_name, self.clone_name)
        self.at(self.s.emit, self.emit_scope)
        self.copied = 0
        self.dropped = 0
        self.staged_free = None
        free = self.one("__rustc::__rust_dealloc")
        dispose = self.hooks[free]

        def release(u):
            ptr = u.reg_read(DI)
            if ptr == self.must_free:
                self.log.append(("release", self.describe(self.active), self.rq(self.queue + 16)))
                self.must_free = None
            elif ptr == self.staged_free:
                self.log.append(("release-staged", self.dropped))
                self.staged_free = None
            elif self.rq(self.manager + 16) == MASK and u.reg_read(DX) == 1:
                self.log.append(("remove-name", self.rd(ptr, u.reg_read(SI)).decode()))
            return dispose(u)

        self.hooks[free] = release
        self.fields = {
            self.queue + 16: "queue",
            self.queue + 40: "head",
            self.queue + 48: "length",
            self.queue + 72: "staged",
            self.manager: "strong",
            self.manager + 8: "weak",
            self.manager + 16: "manager",
        }
        for a in self.fields:
            self.uc.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=a, end=a + 7)
        self.uc.ctl_flush_tb()

    def store(self, u, op, a, n, v, _):
        v &= MASK
        check(n == 8)
        label = self.fields[a]
        if label == "queue" and v == MASK:
            check(self.rq(a) == 0 and self.must_free is None)
        # pop_front advances the head before decrementing length.
        if label == "length" and self.rq(a) == v + 1:
            cap, base, head = struct.unpack("<3Q", self.rd(self.queue + 24, 24))
            check(0 < v + 1 <= cap and head < cap, ("queue bounds", cap, head, v))
            check(self.current is None and self.rq(self.queue + 16) == MASK)
            p = base + 72 * ((head - 1) % cap)
            self.current = self.rd(p, 72)
            self.pop_store = None
        if label == "queue" and self.current is not None and self.pop_store is None:
            check(v == 0 and self.rq(a) == MASK, "release after pop")
            self.pop_store = u.reg_read(IP)
        self.log.append((label, -1 if v == MASK else v))

    def dispatch(self, u):
        pc = u.reg_read(IP)
        if self.s.pop_store:
            check(self.pop_store == self.s.pop_store[pc], "wrong release before delivery")
        self.deliveries.add(pc)
        slot = self.s.event_slot
        p = u.reg_read(SP) + slot if slot is not None else u.reg_read(SI)
        check(self.current is not None and self.rd(p, 72) == self.current)
        check(self.STACK_BASE <= p and p + 72 <= self.STACK_BASE + self.STACK_SIZE)
        check(self.rq(self.queue + 16) == 0 and self.must_free is None)
        self.active = p
        event = self.describe(p)
        self.seen.append(event)
        self.cbids = []
        self.log.append(("dispatch", event))
        if event[0] == 60:
            self.ownership.append(self.rq(p + 16))

    def callback(self, u):
        p = u.reg_read(SI)
        seq, code = self.cb[u.reg_read(DI)]
        check(self.rq(u.reg_read(AX) + 32) == code)
        check(p == self.active and self.rd(p, 72) == self.current)
        check(self.rq(self.queue + 16) == (self.leak if self.cbids else 0))
        self.cbids.append(seq)
        self.log.append(("callback", seq, self.rq(self.queue + 16)))
        if self.leak and len(self.cbids) == 1:
            # Inject the postcondition of a retained borrow in the first probe callback.
            # Only the probe's RET stub follows. No game code takes this artificial borrow.
            check(self.describe(p)[0] == 60 and code == self.fn)
            self.wr(self.queue + 16, words(self.leak))
            self.log.append(("retain", self.leak))

    def emit_scope(self, u):
        check(u.reg_read(DI) == self.manager + 24)
        check(
            (
                self.rq(self.manager),
                self.rq(self.manager + 8),
                self.rq(self.manager + 16),
                self.rq(self.queue + 16),
            )
            == (2, 5, MASK, 0)
        )
        self.log.append(("send-all", self.rq(self.manager + 72)))

    def clone_name(self, u):
        check(
            self.rq(self.queue + 16) == self.rq(self.manager + 16) == MASK,
            "clone outside queue or manager borrow",
        )
        self.log.append(("clone-name", self.u32(u.reg_read(SI) - 8)))

    def clone_staged(self, u):
        check(self.rq(self.queue + 72) == len(self.emits) and self.dropped == 0)
        pc = u.reg_read(IP)
        check(self.clone_pc in (None, pc) and self.copied < len(self.emits))
        self.clone_pc = pc
        slot = u.reg_read(SI) - self.s.clone_offset
        check(slot == self.rq(self.queue + 64) + self.copied * 72)
        check(self.rq(slot) == HIGH + 60, "expected staged NameInfo")
        event, ptr = self.emits[self.copied]
        check(self.describe(slot) == event and self.rq(slot + 16) == ptr)
        self.copied += 1
        self.log.append(("clone-staged", event))

    def discard_staged(self, u):
        check(self.rq(self.queue + 72) == 0 and self.staged_free is None)
        check(self.copied == len(self.emits) == self.rq(self.queue + 48))
        slot = u.reg_read(DI)
        check(slot == self.rq(self.queue + 64) + self.dropped * 72)
        event, ptr = self.emits[self.dropped]
        check(self.describe(slot) == event and self.rq(slot + 16) == ptr)
        self.staged_free = ptr
        self.dropped += 1
        self.log.append(("drop-staged", event))

    def append(self, u):
        _, slot, reg = self.s.append
        if slot is None:
            check(u.reg_read(DI) == self.queue + 24)
            data = u.reg_read(SI)
        else:
            check(u.reg_read(reg) == self.queue)
            data = u.reg_read(SP) + slot
        check(
            self.rq(self.queue + 16) == self.rq(self.manager + 16) == MASK
            and self.describe(self.active)[0] == 5
        )
        event = self.describe(data)
        check(event[0] == 60)
        self.emits.append((event, self.rq(data + 16)))
        self.log.append(("append", event, self.rq(self.queue + 48), self.rq(self.queue + 72)))

    def drop(self, u):
        self.releases.add(u.reg_read(IP))
        p = u.reg_read(DI)
        check(p == self.active and self.rd(p, 72) == self.current)
        check(self.rq(self.queue + 16) == self.leak)
        event = self.describe(p)
        check(self.cbids == self.order.get(event[0], []))
        check(
            (self.rq(self.manager), self.rq(self.manager + 8), self.rq(self.manager + 16))
            == (1, 4, 0)
        )
        self.current = None
        if event[0] in (22, 60):
            self.must_free = self.rq(p + 16)
        self.log.append(("drop", event, self.rq(self.queue + 16)))

    def conflict(self, u):
        check(self.rq(u.reg_read(SP)) == self.s.panic_return, "panic outside process_events")
        addr, length, line, col = struct.unpack("<QQII", self.rd(u.reg_read(DI), 24))
        check(self.rd(addr, length) == HANDLER.encode())
        check(self.must_free is None and self.current is None)
        self.trap = (line, col)
        self.log.append(("conflict", self.rq(self.queue + 16), self.rq(self.queue + 48)))
        raise BorrowConflict

    def run(self, panic=False):
        self.turn += 1
        self.log.append(("pump", self.turn))
        try:
            self.invoke(self.s.pump, self.handler)
        except BorrowConflict:
            check(panic, ("unexpected borrow panic", self.trap))
        check((self.trap is not None) == panic)
        if panic:
            check(self.trap == self.s.location, ("panic Location", self.trap, self.s.location))
        else:
            check(self.rq(self.queue + 48) == self.rq(self.queue + 16) == 0)
            check(self.current is None and self.must_free is None)
            check(self.log[-2:] == [("queue", -1), ("queue", 0)])
        self.log.append(("stop", self.rq(self.queue + 48), self.rq(self.queue + 72)))


def empty_subscribers(player):
    """Use a second handler on the same FIFO without registering any callbacks."""
    b = Bus(player)
    b.handler = b.new_handler()
    b.wr(b.queue, words(b.rq(b.queue) + 1))
    b.cb, b.order = {}, {}
    b.put(5, 790)  # the original handler on this queue would broadcast
    ptr = b.string_event(22, 0, "empty subscriptions")
    b.put(14, 34)
    b.watch()
    b.run()
    check(b.seen == [(5, 790), (22, 0, "empty subscriptions"), (14, 34)])
    check(ptr not in b.blocks and not b.emits and not b.cbids)
    check(sum(e[0] == "release" for e in b.log) == 1)
    check(sum(e[0] == "drop" for e in b.log) == len(b.seen))
    return b


def cycle(player, seed, staged):
    """Fill a wrapped FIFO, then interleave two broadcasts with removals."""
    b = Bus(player, seed)
    b.init_names()
    b.register(21)
    # The five setup events have left the head at index 5.
    b.put(5, 121)
    b.put(14, 6)
    b.put(5, 122)
    unobserved = b.string_event(22, 0, "no subscriber")
    b.put(14, 9)
    for tick in (900, 901, 902):
        b.put(2, tick)
    check(b.rq(b.queue + 24) == b.rq(b.queue + 48) == 8 and b.rq(b.queue + 40) == 5)
    b.wr(b.queue + 80, words(int(staged)))
    b.watch()
    b.run()
    check(b.rq(b.manager + 72) == 3 and unobserved not in b.blocks)
    check([x[1] for x in b.log if x[0] == "remove-name"] == [NAMES[6], NAMES[9]])
    expected = [
        (5, 121),
        (14, 6),
        (5, 122),
        (22, 0, "no subscriber"),
        (14, 9),
        (2, 900),
        (2, 901),
        (2, 902),
    ]
    generated = [event for event, _ in b.emits]
    pointers = [ptr for _, ptr in b.emits]
    check(len(set(pointers)) == len(generated) == 9)
    check(sorted(generated[:5]) == [(60, pid, name) for pid, name in NAMES.items()], generated)
    check(generated[5:] == [x for x in generated[:5] if x[1] != 6])
    if staged:
        check(b.seen == expected and b.rq(b.queue + 72) == 9)
        b.run()
        check(b.seen == expected and b.rq(b.queue + 72) == 9)
        check(all(ptr in b.blocks for ptr in pointers))
        staged_ptr = b.rq(b.queue + 64)
        b.log.append(("flush",))
        b.invoke(b.s.flush, b.queue + 24)
        check(b.rq(b.queue + 72) == 0 and b.rq(b.queue + 48) == 9)
        check(b.rq(b.queue + 64) == staged_ptr and all(ptr not in b.blocks for ptr in pointers))
        check(b.copied == b.dropped == 9 and b.staged_free is None)
        b.run()
        check(set(pointers).isdisjoint(b.ownership))
    else:
        check(pointers == b.ownership)
    check(b.rq(b.queue + 80) == int(staged) and b.rq(b.queue + 24) >= 16)
    check(b.seen == expected + generated)
    check(sum(row[0] == "callback" for row in b.log) == 4 + 9 * 21)
    check([r[1] for r in b.log if r[0] == "send-all"] == [5, 4])
    check([r[1] for r in b.log if r[0] == "drop"] == b.seen)
    check([r[1] for r in b.log if r[0] == "release"] == [e for e in b.seen if e[0] in (22, 60)])
    for i, row in enumerate(b.log):
        if row[0] == "append":
            check(b.log[i - 2 : i] == [("queue", -1), ("clone-name", row[1][1])])
            resize = [("head", 14)] if not staged and row[2] == 8 else []
            grow = ("staged", row[3] + 1) if staged else ("length", row[2] + 1)
            check(b.log[i + 1 : i + 3 + len(resize)] == resize + [grow, ("queue", 0)])
    check(len(set(b.ownership)) == 9 and all(ptr not in b.blocks for ptr in b.ownership))
    check(b.rq(b.queue) == 2 and b.rq(b.manager) == 1 and b.rq(b.manager + 8) == 4)
    return b


def wrapped_flush(player, image, buffering):
    """Flush named events behind pending entries, with the primary ring wrapped."""
    b = Bus(player)
    check(b.image == image, "image changed during flush")
    b.init_names()
    queue = b.queue + 24

    def state():
        return struct.unpack("<7QB", b.rd(queue, 57))

    def primary():
        cap, data, head, size, *_ = state()
        return [data + 72 * ((head + i) % cap) for i in range(size)]

    def fields():
        return [b.describe(p) for p in primary()]

    prefix = [(2, tick) for tick in range(800, 806)]
    for tag, tick in prefix:
        b.put(tag, tick)
    cap, _, head, size, *_ = state()
    check((cap, head, size) == (8, 5, 6) and fields() == prefix, "wrapped primary")

    b.wr(queue + 56, bytes([1]))
    staged = [(60, 990 + i, name) for i, name in enumerate(("one", "二", "three"))]
    src = [b.string_event(*event) for event in staged]
    b.wr(queue + 56, bytes([buffering]))
    *_, capacity, base, count, flag = state()
    check(count == 3 and flag == buffering and fields() == prefix, "staged")
    check([b.describe(base + 72 * i) for i in range(count)] == staged, "stage values")
    check([b.rq(base + 72 * i + 16) for i in range(count)] == src, "stage ownership")
    log = []

    def on_clone(_):
        check(state()[6] == 3 and state()[3] == 6 + len(log), "clone sequence")
        log.append("clone")

    def on_drop(_):
        check(state()[6] == 0 and state()[3] == 9, "discard sequence")
        log.append("drop")

    for pc in b.s.clone_staged:
        b.at(pc, on_clone)
    b.at(b.s.drop_staged, on_drop)
    b.uc.ctl_flush_tb()
    b.invoke(b.s.flush, queue)
    saved = state()
    check(saved[0] == 16 and saved[4:] == (capacity, base, 0, flag), "flush state")
    check(fields() == prefix + staged, "FIFO after flush")
    dst = [b.rq(p + 16) for p in primary()[6:]]
    check(len(set(dst)) == 3 and set(src).isdisjoint(dst), "deep copy")
    check(all(p in b.blocks for p in dst) and all(p not in b.blocks for p in src), "free staged")
    b.invoke(b.s.flush, queue)
    check(state() == saved and fields() == prefix + staged, "empty stage")
    check(log == ["clone"] * 3 + ["drop"] * 3, "clone/drop order")
    b.invoke(b.s.pump, b.handler)
    check(state()[3] == 0 and state()[4:] == saved[4:], "drain and retain storage")
    check(all(p not in b.blocks for p in dst), "free clones")
    print("wrapped flush", flag, "6 -> 9 -> 0, 3 independent copies, staged storage retained")


def collision(player, when, held, pending):
    b = Bus(player)
    b.register(3)
    ptr = b.string_event(60, 42, "retained") if when == "callback" else None
    if pending:
        b.put(2, 928)
    b.watch(held if when == "callback" else 0)
    if when == "entry":
        b.wr(b.queue + 16, words(held))
    b.run(True)
    check(b.rq(b.queue + 16) == held and b.rq(b.queue + 48) == int(pending))
    if when == "entry":
        check(not b.seen and [e[0] for e in b.log] == ["pump", "conflict", "stop"])
    else:
        check(ptr not in b.blocks and b.seen == [(60, 42, "retained")])
        check(
            [e[0] for e in b.log]
            == [
                "pump",
                "queue",
                "head",
                "length",
                "queue",
                "dispatch",
                "callback",
                "retain",
                "callback",
                "callback",
                "drop",
                "release",
                "conflict",
                "stop",
            ]
        )
    return b


def cases():
    for seed, staged in itertools.product((12345, 1, MASK), (False, True)):
        yield f"seed={seed} staged={int(staged)}", cycle, (seed, staged)
    for when, held, pending in itertools.product(("entry", "callback"), (1, MASK), (False, True)):
        yield (
            f"conflict={when} held={held} pending={int(pending)}",
            collision,
            (when, held, pending),
        )


def exercise(player, reference=None):
    results = {}
    image = None
    orders = set()
    visited = set()
    for label, fn, args in cases():
        try:
            bus = fn(player, *args)
            if image is None:
                image = bus.image
                print(image, "borrow panic", bus.s.location)
            check(bus.image == image, ("image changed during probe", player))
            if fn is cycle:
                check(len(bus.deliveries) == len(bus.releases) == 1, "nonempty path")
                visited.update(bus.deliveries | bus.releases)
                orders.add(tuple(bus.order[60]))
            if reference is not None:
                trace, order, seen = reference[label]
                for i, (want, got) in enumerate(itertools.zip_longest(trace, bus.log)):
                    check(want == got, ("step", i, "reference", want, "player", got))
                check(order == bus.order and seen == bus.seen, "subscriber or event order")
            else:
                digest = sha256(json.dumps(bus.log, separators=(",", ":")).encode()).hexdigest()
                print(label, len(bus.log), "steps", digest)
            results[label] = bus.log, bus.order, bus.seen
        except AssertionError as error:
            error.add_note(f"{player or REFERENCE} {label}")
            raise
        del bus
        gc.collect()
    check(len(orders) == 3, "expected three different subscriber orders")
    steps = sum(len(log) for log, _, _ in results.values())
    check((len(results), steps) == (14, 2504), ("incomplete trace", len(results), steps))
    # Preserve the original 14-case denominator. Check the empty-map loop separately.
    empty = empty_subscribers(player)
    check(empty.image == image, "image changed for empty handler")
    check(len(empty.deliveries) == len(empty.releases) == 1, "empty path")
    sites = empty.s
    check(visited | empty.deliveries | empty.releases == set(sites.dispatch + sites.drop),
          "missed a release or drop site")
    check(len(visited) == 2, "expected one nonempty path")
    check(len(empty.log) == 23, ("empty handler steps", len(empty.log)))
    results["empty"] = empty.log
    print("empty handler", len(empty.log), "steps, callback site", hex(sites.callback),
          "drop sites", *map(hex, sites.drop), "empty used", *map(hex, empty.releases))
    if reference is not None:
        check(empty.log == reference["empty"], ("empty subscriber table", empty.log))
        print(
            f"PASS {player}: 6 FIFO and staging cases, 8 injected conflicts, {steps} matched steps; empty handler matched"
        )
    for buffering in (False, True):
        wrapped_flush(player, image, buffering)
        gc.collect()
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument(
        "--player",
        required=True,
        type=Path,
        action="append",
        help="unstripped optimized Linux player ELF (repeatable)",
    )
    parser.add_argument(
        "--previous-handler", type=Path,
        help="source of an older build with a separate dispatch method",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("machine-code checks require assertions; run without -O")
    truth = exercise(None)
    for path in args.player:
        exercise(Build(path, args.previous_handler), truth)


if __name__ == "__main__":
    main()
