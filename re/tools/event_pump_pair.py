#!/usr/bin/env python3
"""Pair the Linux 2.0.60 event pump with unstripped optimized Linux players.

Run both guests in Unicorn with deterministic RandomState keys, an empty queue
and an empty subscription map. Use the guest name manager and its two real
callbacks. NameInfo observers are inert probe callbacks. Borrow conflicts are
injected at pump entry or the first observer, stopping at the panic entry.
No sockets, engine, real threads or fixture writes.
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

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RAX, X86_REG_RIP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from linux_oracle import REF_DIR, REPO_ROOT, LinuxOracle, _require as check
from player_machine import AX, DI, DX, IP, SI, SP, Machine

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
        flush=0x3D3410,
        panic=0x9252F0,
        panic_return=0x3D38B7,
        location=(467, 42),
        keys=vm.rq(0x9BA778 + 8),
        ident=0x9C10C0,
        dispatch=0x3D3841,
        drop=0x3D3893,
        callback=0x3D372D,
        drop_staged=0x3D34F3,
        clone_staged=(0x3D34AE,),
        clone_offset=0,
        clone_name=0x518FAB,
    )


def player_sites(vm):
    """Resolve call sites per build. Event drop glue has multiple copies."""
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True

    def calls(pc, *, before_return=False):
        end = min(p for p, _ in vm.symbols if p > pc)
        result = []
        for ins in md.disasm(vm.rd(pc, end - pc), pc):
            # The pump and flush also drop on unwind after their normal epilogues.
            if before_return and ins.mnemonic == "ret":
                return result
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

    pump = vm.pick("::GraphwarEventHandler>::process_events")
    dispatch = vm.pick("::GraphwarEventHandler>::dispatch")
    emit = vm.pick("::GraphwarNameManager>::send_all_info_events")
    flush = vm.pick("::GraphwarEventQueue>::send_buffer")
    add = vm.pick("::GraphwarEventQueue>::add_event")
    panic = vm.one("core::cell::panic_already_borrowed")
    event = "gw2_rebuild::graphwar_event::GraphwarEvent"
    drops = vm.sites(f"core::ptr::drop_glue::<{event}>")
    pump_calls = calls(pump, before_return=True)
    flush_calls = calls(flush, before_return=True)
    emit_calls = calls(emit, before_return=True)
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
    site(pump_calls, dispatch)
    site(emit_calls, add)
    trap = site(pump_calls, panic)
    [keys] = [
        pc
        for pc, name in vm.symbols
        if name.startswith("<std::hash::random::RandomState>::new::KEYS::")
        and name.endswith("::__RUST_STD_INTERNAL_VAL")
    ]
    # Keep the panic Location check tied to the source of this player.
    [location] = [
        (i, line.index("borrow_mut") + 1)
        for i, line in enumerate((REPO_ROOT / HANDLER).read_text().splitlines(), 1)
        if "let Some(event) = self.queue.borrow_mut().get_event()" in line
    ]
    return SimpleNamespace(
        ctor=vm.pick("::GraphwarNameManager>::new"),
        setter=vm.pick("::GraphwarNameManager>::set_name"),
        emit=emit,
        subscribe=vm.pick("::GraphwarEventHandler>::subscribe_to_event"),
        pump=pump,
        add=add,
        flush=flush,
        panic=panic,
        panic_return=trap.address + trap.size,
        location=location,
        keys=keys,
        ident=vm.pick("::GraphwarIdMaker>::get_unique_id::CURRENT_ID"),
        dispatch=dispatch,
        drop=site(pump_calls, *drops).address,
        callback=site(calls(dispatch), "callback").address,
        drop_staged=site(flush_calls, *drops).address,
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
            super().__init__(REFERENCE if self.orig else player, reference=self.orig)
        self.image = output.getvalue().strip()
        self.s = linux_sites(self) if self.orig else player_sites(self)
        check(0 <= self.s.keys <= 65536 - 24, "RandomState TLS offset")
        self.wr(self.tls + self.s.keys, words(seed, 45678, 1))
        # Rc<RefCell<GraphwarEventQueue>> held by the handler and name manager.
        self.queue = self.alloc(88)
        self.wr(self.queue, words(2, 1, 0, 0, 8, 0, 0, 0, 8, 0, 0))
        self.handler = self.alloc(56)
        ctrl = self.alloc(32)
        self.wr(ctrl, b"\xff" * 32)
        self.wr(self.handler, words(self.queue, ctrl, 0, 0, 0, 123456, 123457))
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
        self.must_free = None
        self.emits = []
        self.ownership = []
        self.seen = []
        self.turn = 0
        self.log = []
        self.cbids = []
        self.trap = None
        self.at(self.s.dispatch, self.dispatch)
        self.at(self.s.drop, self.drop)
        self.at(self.s.callback, self.callback)
        self.at(self.s.add, self.append)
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
        self.log.append((label, -1 if v == MASK else v))

    def dispatch(self, u):
        p = u.reg_read(SP) + 0x50 if self.orig else u.reg_read(SI)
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
        check(u.reg_read(DI) == self.queue + 24)
        check(
            self.rq(self.queue + 16) == self.rq(self.manager + 16) == MASK
            and self.describe(self.active)[0] == 5
        )
        data = u.reg_read(SI)
        event = self.describe(data)
        check(event[0] == 60)
        self.emits.append((event, self.rq(data + 16)))
        self.log.append(("append", event, self.rq(self.queue + 48), self.rq(self.queue + 72)))

    def drop(self, u):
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
    for label, fn, args in cases():
        try:
            bus = fn(player, *args)
            if image is None:
                image = bus.image
                print(image, "borrow panic", bus.s.location)
            check(bus.image == image, ("image changed during probe", player))
            if fn is cycle:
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
    if reference is not None:
        print(
            f"PASS {player}: 6 FIFO and staging cases, 8 injected conflicts, {steps} matched steps"
        )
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
    args = parser.parse_args()
    truth = exercise(None)
    for path in args.player:
        exercise(path, truth)


if __name__ == "__main__":
    main()
