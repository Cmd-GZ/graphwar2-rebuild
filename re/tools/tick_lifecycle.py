#!/usr/bin/env python3
"""Run the real simulation clock, its stored subscription, and both queue paths.

The original Linux, Windows, Android and both macOS slices use synthetic private
event tables. Supply unstripped x86-64 Linux or AArch64 Android release ELF
players. When WeakCaller and the handler are fused into the stored closure,
require a known pair of entry sizes and a direct queue call from the guest.
--previous expects the earlier fused callback. Conflicts, dead references,
and unrelated tags sent directly to the closure are artificial controls.
--inline-player checks actual 1.96 slot stores in both inlined queue paths.
--shape compares Linux tick FDEs and handler FDEs where independently present.
Fused handlers have no separate function or observable forwarded event argument.
"""

import argparse
import gc
from dataclasses import dataclass
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn.arm64_const import UC_ARM64_REG_X0 as X0, UC_ARM64_REG_LR as LR

from game_client_oracle import HIGH, START
from history_recording_pair import ArmRoom
from linux_oracle import LinuxOracle, REF_DIR, _require as check
from macos_closures import direct_calls
from macos_machine import MachMachine, mac_imports
from macos_symbols import images
from manager_callbacks import handler_inputs
from player_machine import Machine, DI, SI, DX, CX, R8, SP, IP, player_elf_machines, rustc_196
from replay_clock_disasm import Elf
from replay_clock_operators import normalized
from windows_machine import WindowsMachine

TYPE = "graphwar_tick_handler::GraphwarTickHandler"
SECOND, MOD = 10**9, 1 << 32
MUT = (1 << 64) - 1


@dataclass(frozen=True)
class Sites:
    new: int
    subscribe: int
    body: int
    weak: int | None
    handle: int | None
    tick: int
    add: int
    panic: int


class Stopped(Exception):
    pass


def location(m, loc):
    path, n, row, col = unpack("<QQII", m.rd(loc, 24))
    check(n == 28 and m.rd(path, n) == b"src/graphwar_tick_handler.rs", "borrow source")
    return row, col


def elf_sites(symbols, previous):
    def pick(end, inline=False):
        hits = {p for p, n in symbols if n.endswith(end)}
        if inline and previous:
            check(not hits, ("previous should lack", end))
        if inline and not hits:
            return None
        check(len(hits) == 1, ("missing or ambiguous", end, hits))
        return hits.pop()

    cls = TYPE + ">::"
    sites = Sites(
        pick(cls + "new"),
        pick("::GraphwarEventHandler>::subscribe_to_event"),
        pick(cls + "new::{closure#1}"),
        pick(
            "::WeakCaller>::call::<gw2_rebuild::" + TYPE + ", &gw2_rebuild::graphwar_event::GraphwarEvent>",
            True,
        ),
        pick(cls + "handle_connected_to_server_event", True),
        pick(cls + "tick"),
        pick("::GraphwarEventQueue>::add_event"),
        pick("core::cell::panic_already_borrowed"),
    )
    check((sites.weak is None) == (sites.handle is None), "partial WeakCaller/handler pair")
    return sites


def fused_return(m, previous):
    """Recognize both generations of fused callback, independently of library names."""
    s = m.points
    if s.weak:
        return None
    if m.arm:
        # Distances to the next text symbols, not DWARF extents.
        spans = tuple(min(p for p, _ in m.names if p > a) - a for a in (s.new, s.body))
        check(spans == ((280, 392) if previous else (388, 396)), ("ARM fused callback", spans))
        call = s.body + 0x74
        word = m.u32(call)
        delta = ((word & 0x3FFFFFF) ^ 0x2000000) - 0x2000000
        check(word >> 26 == 0x25 and call + 4 * delta == s.add, "fused BL add_event")
        return call + 4
    image = Elf(m.binary_file)
    spans = tuple(image.func_of(a)[1] - a for a in (s.new, s.body))
    check(spans in (((241, 310), (245, 310)) if previous else ((385, 303),)), ("Linux fused callback", spans))
    call = s.body + 0x80
    slot = call + 6 + unpack("<i", m.rd(call + 2, 4))[0]
    check(m.rd(call, 2) == b"\xff\x15" and m.relative_slots[slot] == m.rq(slot) == s.add, "fused GOT add_event")
    return call + 6


class Linux(Machine):
    arm = False
    args = (DI, SI, DX, CX, R8)

    def __init__(self, path=None, previous=False):
        super().__init__(path or REF_DIR / "game/libgraphwarrust.so", reference=not path)
        self.none = SECOND if not path or rustc_196(path) else MOD - 1
        if path:
            self.points = elf_sites(self.symbols, previous)
            self.fused = fused_return(self, previous)
        else:
            check(self.rq(0x9BAC98) == 0x3C2530, "Linux GOT")
            self.points = Sites(
                0x519690,
                self.rq(0x9BAC88),
                0x519820,
                0x3D13B0,
                0x519630,
                0x519840,
                self.rq(0x9BAC80),
                self.rq(0x9BA6D0),
            )

    def host(self, u, name):
        if name == "clock_gettime":
            self.reads += 1
            check(u.reg_read(DI) == 1, "CLOCK_MONOTONIC")
            self.wr(u.reg_read(SI), pack("<QQ", *divmod(START, SECOND)))
            return 0
        return super().host(u, name)


class InlineLinux(Linux):
    """rustc 1.96 v0 copies slots in the method body instead of calling add_event."""

    def __init__(self, path):
        check(rustc_196(path), "--inline-player requires rustc 1.96.0")
        super().__init__(path)
        check(self.points.weak and self.points.handle, "1.96 requires separate methods")
        self.elf = Elf(path)
        # Both observed pairs use identical slot sites and different trailing code.
        self.extents = tuple(self.elf.func_of(a)[1] - a for a in (self.points.handle, self.points.tick))
        check(self.extents in ((314, 714), (297, 676)), ("1.96 inline FDE pair", self.extents))
        self.completed = [0, 0, 0]

    def observe(self, q, *, handle=False, emit, after=None):
        # For this compiler, the queued stack value is ready when the staging flag
        # is read. Check all nine destination words before releasing the guard.
        entry = self.points.handle if handle else self.points.tick
        begin, end = self.elf.func_of(entry)
        # Pairs of offsets from the owning method to flag read and guard release.
        markers = [(0x2C, 0xF7)] if handle else [(0x70, 0x13C), (0x175, 0x241)]
        check(begin == entry and end - begin == self.extents[0 if handle else 1], "1.96 inline FDE")
        sites = {entry + start: (entry + stop, i) for i, (start, stop) in enumerate(markers)}
        guard = q - 8
        pending = None
        stores = {}

        def read(u, op, p, n, value, _):
            nonlocal pending
            pc = u.reg_read(IP)
            if p == q + 56:
                check(n == 1 and pending is None and pc in sites, "inline queue flag")
                check(self.rq(guard) == MUT, "guard at add")
                staged = self.rd(p, 1)[0]
                check(staged in (0, 1), "queue flag")
                length = q + (48 if staged else 24)
                stop, index = sites[pc]
                src = u.reg_read(SP) + (0 if handle else 8)
                pending = (
                    stop,
                    index,
                    staged,
                    length,
                    self.rq(length),
                    self.rd(src, 8 if handle or index else 12),
                )
                stores.clear()
                emit(q, src, stop)
            elif p == guard and pending:
                stop, index, staged, length, old, record = pending
                check(pc == stop and n == 8 and self.rq(guard) == MUT, "guard at release")
                cap, ptr = unpack("<QQ", self.rd(q + (32 if staged else 0), 16))
                head = 0 if staged else self.rq(q + 16)
                check(old < cap and head < cap and self.rq(length) == old + 1, "queue bounds or length")
                slot = ptr + ((head + old) % cap) * 72
                expected = {a: self.rq(a) for a in range(slot, slot + 72, 8)}
                expected[length] = old + 1
                # Compare all physical writes locally. Only the initialized event fields
                # enter the cross-machine trace.
                check(stores == expected, "incomplete inline enqueue")
                check(list(stores)[-1 if staged else 0] == length, "length update order")
                check(self.rd(slot, len(record)) == record, "inline payload at release")
                self.completed[0 if handle else index + 1] += 1
                pending = None
                if after and index == 0:
                    after()

        def write(u, op, p, n, value, _):
            # Exclude the allocator's own stores when the queue grows.
            if pending and entry <= u.reg_read(IP) < end:
                check(self.rq(guard) == MUT and n == 8 and p not in stores, "inline store ownership")
                stores[p] = value & MUT

        return [
            self.uc.hook_add(UC_HOOK_MEM_READ, read, begin=guard, end=q + 56),
            self.uc.hook_add(
                UC_HOOK_MEM_WRITE, write, begin=self.HEAP_BASE, end=self.HEAP_BASE + self.HEAP_SIZE - 1
            ),
        ]


class Android(ArmRoom):
    arm = True
    args = range(X0, X0 + 5)

    def __init__(self, path=None, previous=False):
        super().__init__(path)
        self.none = SECOND if not path or rustc_196(path) else MOD - 1
        self.points = (
            elf_sites(self.names, previous)
            if path
            else Sites(0x40B528, 0x486BC8, 0x40B6B0, 0x3D6290, 0x40B4B8, 0x40B6E0, 0x3D7A40, 0x836C70)
        )
        if path:
            self.fused = fused_return(self, previous)

    def now(self):
        self.reads += 1
        return super().now()


class Windows(WindowsMachine):
    arm = False
    args = WindowsMachine.ARGS
    none = SECOND
    u32 = LinuxOracle.u32

    def __init__(self):
        super().__init__()
        base = self.pe.image_base
        self.blocks = self.memory_imports()
        keys = self.alloc(16)
        self.hook(base + 0xE2700, lambda *_: keys)
        self.hook(base + 0x12F2D10, self.now)
        for rva, label in (
            (0xE2700, "thread_local2os20Storage"),
            (0x12F2D10, "Instant3now"),
            (0x134550, "TickHandler3new28_"),
            (0x18A9E0, "WeakCaller4call"),
            (0x135F430, "panic_already_borrowed"),
        ):
            check(any(label in s for s in self.text[base + rva]), label)
        tick = tuple(TYPE.split("::"))
        self.points = Sites(
            self.method(tick, "new", 0x1343C0),
            self.method(("graphwar_event_handler", "GraphwarEventHandler"), "subscribe_to_event", 0x134960),
            base + 0x134550,
            base + 0x18A9E0,
            self.method(tick, "handle_connected_to_server_event", 0x134360),
            self.method(tick, "tick", 0x134570),
            self.method(("graphwar_event_queue", "GraphwarEventQueue"), "add_event", 0x18C9C0),
            base + 0x135F430,
        )

    def now(self, *_):
        self.reads += 1
        return divmod(START, SECOND)

    def invoke(self, *args):
        return super().invoke(*args)[0]


class Mac(MachMachine):
    none = MOD - 1
    u32 = LinuxOracle.u32

    def __init__(self, image):
        super().__init__(image, lse=True)
        self.sizes = mac_imports(self, random_bytes=pack("<QQ", 11, 22))
        one = image.one
        s = "<graphwarrust::" + TYPE + ">::"
        ctor = one(s + "new")
        sub = one("<graphwarrust::graphwar_event_handler::GraphwarEventHandler>::subscribe_to_event")
        weak = one(
            "<graphwarrust::weak_caller::WeakCaller>::call::<graphwarrust::"
            + TYPE
            + ", &graphwarrust::graphwar_event::GraphwarEvent>"
        )
        method = one(s + "handle_connected_to_server_event")
        add = one("<graphwarrust::graphwar_event_queue::GraphwarEventQueue>::add_event")
        calls = list(direct_calls(image, ctor))
        site, cyclic = calls[0]
        check(
            cyclic
            == one(
                "<alloc::rc::Rc<core::cell::RefCell<graphwarrust::"
                + TYPE
                + ">>>::new_cyclic_in::<"
                + s
                + "new::{closure#0}>"
            )
            and calls[3][1] == sub
        )
        now = list(direct_calls(image, cyclic))[2][1]
        check(now == next(direct_calls(image, one(s + "get_time_to_tick")))[1])
        self.points = Sites(
            ctor,
            sub,
            one(s + "new::{closure#1}"),
            weak,
            method,
            one(s + "tick"),
            add,
            list(direct_calls(image, method))[1][1],
        )
        self.borrow, self.bad, self.errors = [], False, []

        def time(u, *_):
            self.reads += 1
            a, b = divmod(START, SECOND)
            u.reg_write(self.result, a)
            u.reg_write(X0 + 1 if self.arm else DX, b)
            if self.arm:
                u.reg_write(self.pc, u.reg_read(LR))
            else:
                sp = u.reg_read(SP)
                u.reg_write(self.pc, self.rq(sp))
                u.reg_write(SP, sp + 8)

        def returned(u, *_):
            rc = u.reg_read(self.result)
            check(self.rd(rc, 24) == pack("<3Q", 1, 2, 0), "cyclic return")

            def write(uc, op, p, n, value, *_):
                self.borrow.append((p - rc, value))

            def read(uc, op, p, n, value, *_):
                check(n == 8 and p == rc + 72 and self.rq(p) == rc, "borrowed weak self")
                self.borrow.append((p - rc, "read"))

            if self.bad:
                self.wq(rc + 16, MUT)
            else:
                u.hook_add(UC_HOOK_MEM_WRITE, write, begin=rc + 8, end=rc + 23)
                u.hook_add(UC_HOOK_MEM_READ, read, begin=rc + 72, end=rc + 79)

        def panic(u, *_):
            self.errors.append(location(self, u.reg_read(self.args[0])))
            raise Stopped

        for pc, fn in [(now, time), (site + (4 if self.arm else 5), returned), (calls[5][1], panic)]:
            self.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)

    def conflict(self):
        self.bad = True
        h, q, _ = handler_inputs(self)
        try:
            self.invoke(self.points.new, h, q)
        except Stopped:
            pass
        check(self.errors == [(42, 36)] and self.rq(h + 32) == 0, "borrow conflict before registration")
        print(self.image.arch, "synthetic cyclic return borrow=-1, location", self.errors[0])


def callback(m, original):
    points = m.points
    hooks = []

    def at(pc, fn):
        if not pc:
            return

        def on_call(u, *_):
            args = list(map(u.reg_read, m.args[:5]))
            if pc == points.subscribe and isinstance(m, Windows):
                # The fifth argument follows the Win64 shadow space.
                args.append(m.rq(u.reg_read(SP) + 40))
            fn(*args)

        hooks.append(m.uc.hook_add(UC_HOOK_CODE, on_call, begin=pc, end=pc))

    def refs(rc):
        return unpack("<QQq", m.rd(rc, 24))

    handler, q, _ = handler_inputs(m)
    before = m.rd(q, 88)
    installed = []

    def subscribe(h, label, n, env, table):
        check(
            h == handler and m.rd(label, n) == b"connected_to_server_event" and m.reads == 1, "single time read"
        )
        check(
            refs(m.rq(env)) == (1, 3, 0) and m.rd(table + 8, 16) == pack("<QQ", 8, 8), "closure at registration"
        )
        installed.append((env, table))

    at(points.subscribe, subscribe)
    rc = m.invoke(points.new, handler, q)
    [entry] = LinuxOracle.buckets(m, handler + 8, 56)
    [row] = LinuxOracle.buckets(m, entry + 8, 24)
    env, table = m.rq(row + 8), m.rq(row + 16)
    body = m.rq(table + 32)
    check(
        installed == [(env, table)]
        and m.rq(entry) == 7
        and m.u32(row) == 1
        and m.rq(env) == rc
        and body == points.body,
        "stored closure",
    )
    clock = m.rd(rc, 96)
    check(refs(rc) == (1, 3, 0) and m.rd(q, 88) == before, "post-constructor")
    check(clock[24:36] == pack("<QI", *divmod(START, SECOND)), "base")
    check(clock[40:52] == bytes(12) and m.u32(rc + 64) == m.none, "elapsed and None")
    check(clock[72:92] == pack("<QQI", rc, q, 0), "weak self, queue, tick")
    if isinstance(m, Mac):
        check(m.borrow == [(16, 1), (72, "read"), (8, 3), (16, 0)], ("borrow for subscription", m.borrow))

    event = m.alloc(72)
    calls, reads, conflicts = [], [], []
    changes = []

    def write(u, op, p, n, value, _):
        check(n == 8 and p in (rc, rc + 8, rc + 16, q + 16), "callback reference write")
        changes.append(("queue" if p == q + 16 else p - rc, value & MUT))

    for start, end in ((rc, rc + 23), (q + 16, q + 23)):
        hooks.append(m.uc.hook_add(UC_HOOK_MEM_WRITE, write, begin=start, end=end))

    def upgrade(p, method, arg, *_):
        check((p, method, arg) == (rc, points.handle, event) and refs(rc) == counts, "WeakCaller")
        calls.append("weak")

    def handle(obj, arg, *_):
        check(obj == rc + 24 and arg == event and refs(rc) == (2, 4, -1), "handler")
        calls.append("handle")

    def emit(ptr, value, *_):
        check(ptr == q + 24 and m.rq(value) == HIGH + 1, "TickRequest")
        check(m.rq(q + 16) == MUT and refs(rc) == (2, 4, -1), "queue guard")
        if not points.weak:
            ret = m.uc.reg_read(LR) if m.arm else m.rq(m.uc.reg_read(SP))
            check(ret == m.fused, "queue caller is the stored closure")
        changes.append(("add", 1))
        calls.append("add")

    def panic(loc, *_):
        conflicts.append(location(m, loc))
        raise Stopped

    for pc, fn in ((points.weak, upgrade), (points.handle, handle), (points.add, emit), (points.panic, panic)):
        at(pc, fn)
    if isinstance(m, InlineLinux):
        hooks.extend(m.observe(q + 24, handle=True, emit=emit))
    for start, n in ((env, 8), (event, 72)):
        hooks.append(
            m.uc.hook_add(
                UC_HOOK_MEM_READ, lambda u, op, p, *_: reads.append(p), begin=start, end=start + n - 1
            )
        )
    m.uc.ctl_flush_tb()
    path = ["weak", "handle"] if points.weak else []
    # Clone the weak target, upgrade, borrow the clock and queue, then release in reverse.
    acquired = [(8, 4), (0, 2), (16, MUT)]
    live = acquired + [("queue", MUT), ("add", 1), ("queue", 0), (16, 0), (0, 1), (8, 3)]
    counts = (1, 4, 0)
    # The last three cases intentionally bypass tag filtering by the event pump.
    for i, (tag, arg) in enumerate([(7, 0), (7, MOD - 1), (0, 301), (5, 71), (14, 88)]):
        calls.clear()
        reads.clear()
        m.wr(event, pack("<QI", HIGH + tag, arg).ljust(72, b"\0"))
        changes.clear()
        m.invoke(body, env, event)
        check(calls == path + ["add"] and reads == [env], ("dispatch, read control", calls, reads))
        check(changes == live, ("callback write order", changes))
        check(clock == m.rd(rc, 96) and m.reads == 1 and m.rq(q + 16) == 0, "preserve clock")
        check(m.rq(q + 48) == i + 1 and m.rq(m.rq(q + 32) + ((15 + i) % 16) * 72) == HIGH + 1, "queue result")

    # Simulate a dropped target with just the subscription's weak reference.
    m.wr(event, pack("<QI", HIGH + 7, 91))
    m.wr(rc, pack("<QQ", 0, 1))
    counts = (0, 2, 0)
    calls.clear()
    reads.clear()
    dead = m.rd(rc, 96)
    queue = m.rd(q, 88)
    changes.clear()
    m.invoke(body, env, event)
    check(changes == [(8, 2), (8, 1)], ("expired write order", changes))
    check(calls == path[:1] and reads == [env], "expired target")
    check(m.rd(rc, 96) == dead and m.rd(q, 88) == queue, "expired target changed clock or queue")
    m.wr(rc, clock)
    counts = (1, 4, 0)
    calls.clear()
    m.wr(q + 16, pack("<Q", 1))
    changes.clear()
    try:
        m.invoke(body, env, event)
    except Stopped:
        pass
    check(changes == acquired, ("conflict write order", changes))
    check(calls == path and len(conflicts) == 1 and m.rq(q + 48) == 5, "queue borrow conflict")
    if original:
        check(conflicts == [(125, 26)], "connection line")
    for hook in hooks:
        m.uc.hook_del(hook)
    if not points.weak:
        print("fused closure to add_event, return", hex(m.fused), "no separate handler or argument observed")
    print("callback writes verified: weak, strong, clock, queue, add, then release in reverse")
    print(
        "new/body/weak/handle",
        *(hex(p) if p else "-" for p in (points.new, body, points.weak, points.handle)),
        f"None={m.none:#x} clock reads=1 event reads=0 requests=5 expired=0 conflict={conflicts[0]}",
    )


def event(tag, n=None):
    return pack("<Q", HIGH + tag) + (pack("<I", n) if n is not None else b"")


def periodic(m, original):
    """Start with seven queued replies. Tick fills the queue and its request forces growth."""
    h, rc = m.alloc(72), m.alloc(88)
    q, guard = rc + 24, rc + 16
    returns, locations = {}, {}
    tick = m.points.tick

    def enter(u, pc, *_):
        arg = u.reg_read(m.args[0])
        if pc == m.points.panic:
            hit = location(m, arg)
            check(locations.setdefault(mode, hit) == hit, "inconsistent borrow site")
            raise Stopped
        if pc == m.points.add:
            check(not isinstance(m, InlineLinux), "unexpected out-of-line call")
            ret = u.reg_read(LR) if m.arm else m.rq(u.reg_read(SP))
            check(tick < ret < tick + 512, "add call site")
            capture(arg, u.reg_read(m.args[1]), ret)
        else:
            after()

    def capture(ptr, src, ret):
        check(ptr == q and m.rq(guard) == MUT, "exclusive guard")
        check(returns.setdefault(len(values), ret) == ret, "add boundary")
        values.append(m.rd(src, 8 if values else 12))
        writes.append(("add", values[-1]))

    def after():
        if mode == "after":
            check(m.rq(guard) == MUT and len(values) == 1, "first add")
            m.wr(guard, pack("<q", -2))

    def stores(u, op, p, size, v, _):
        if h <= p < h + 72 or rc <= p < q:
            field = p - h if p < rc else "borrow"
            check(p < rc or (p == guard and size == 8), "queue Rc header")
            writes.append((field, size, v & ((1 << (8 * size)) - 1)))
        elif q <= p < q + 64:
            check(m.rq(guard) == MUT, "mutating queue outside guard")
            if p in (q + 24, q + 48):
                check(size == 8 and p == q + (48 if staged else 24), "length field")
                writes.append(("length", v))

    for site in m.points.add, m.points.panic:
        m.uc.hook_add(UC_HOOK_CODE, enter, begin=site, end=site)
    if isinstance(m, InlineLinux):
        m.observe(q, emit=capture, after=after)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, stores, begin=h, end=q + 63)
    m.uc.ctl_flush_tb()

    def buffer():
        size = 8 * 72
        if isinstance(m, Linux):
            return m.new(size, 8)
        ptr = m.alloc(size)
        if isinstance(m, Windows):
            m.blocks[ptr] = (size, 8)
        else:
            m.sizes[ptr] = size
        return ptr

    def queue(expected):
        cap, ptr, head, total, sc, sp, sl, flag = unpack("<7QB", m.rd(q, 57))
        check(flag == staged and total <= cap and sl <= sc and head < cap)
        for index, (base, size, pos, count) in enumerate(((ptr, cap, head, total), (sp, sc, 0, sl))):
            check(count == len(expected[index]), "entry count")
            if isinstance(m, (Linux, Windows)):
                check(m.blocks[base] == (size * 72, 8), "live allocation")
            else:
                check(m.sizes[base] == size * 72, "live allocation")
            for i, data in enumerate(expected[index]):
                check(m.rd(base + ((pos + i) % size) * 72, len(data)) == data, (step, index, i))
        return cap, head, total, sc, sl, flag

    traces = []
    for staged in (0, 1):
        for start, mode in (
            (MOD - 17, "normal"),
            (59, "after"),
            (MOD - 1, "after"),
            (60, "after"),
            (59, "before"),
        ):
            # Interrupt the first add on return, before the guest releases its queue guard.
            if not isinstance(m, InlineLinux) and staged == 0 and mode == "after" and start == 59:
                site = returns[0]
                m.uc.hook_add(UC_HOOK_CODE, enter, begin=site, end=site)
                m.uc.ctl_flush_tb()
            fifo, stage = buffer(), buffer()
            m.wr(rc, pack("<10QB", 2, 1, int(mode == "before"), 8, fifo, 5, 7, 8, stage, 7, staged))
            ns = 3_983_333_334
            m.wr(h, pack("<QI4xQI4xQI4xQQI4x", 100, 123, *divmod(ns, SECOND), 110, 333, MUT, rc, start))
            expected = [[], []]
            for j, (base, head) in enumerate(((fifo, 5), (stage, 0))):
                for k in range(7):
                    initial = event(2, 100 * (j + 1) + k)
                    m.wr(base + ((head + k) % 8) * 72, initial)
                    expected[j].append(initial)
            requests = []
            for step in range(1, 79 if mode == "normal" else 2):
                writes, values = [], []
                stopped = False
                try:
                    m.invoke(tick, h)
                except Stopped:
                    stopped = True
                n = (start + step) % MOD
                ns += 16_666_666
                sec, nano = divmod(ns, SECOND)
                due = n % 60 == 0
                check(stopped == (mode == "before" or (mode == "after" and due)), (staged, n, stopped))
                additions = [] if mode == "before" else [event(0, n)]
                if due and mode == "normal":
                    additions.append(event(1))
                    requests.append((step, n))
                check(values == additions, (n, values))
                changes = [(16, 8, sec), (24, 4, nano), (64, 4, n)]
                for record in additions:
                    expected[staged].append(record)
                    changes.extend(
                        [
                            ("borrow", 8, MUT),
                            ("add", record),
                            ("length", len(expected[staged])),
                            ("borrow", 8, MUT if mode == "after" else 0),
                        ]
                    )
                check(writes == changes, (n, writes, changes))
                check(m.rq(guard) == {"after": MUT, "normal": 0, "before": 1}[mode])
                check(m.rd(h + 16, 12) + m.rd(h + 64, 4) == pack("<QII", sec, nano, n))
                state = queue(expected)
                if mode == "normal" and step == 1:
                    check(state[3 if staged else 0] == 16, "first request triggers growth")
                traces.append((n, writes, state, stopped))
            if mode == "normal":
                schedule = [(1, MOD - 16), (17, 0), (77, 60)]
                check(requests == schedule)
                check(len(expected[staged]) == 88 and len(expected[1 - staged]) == 7)
    check(returns.keys() == {0, 1} and len(set(returns.values())) == 2, "two queue operations")
    check(m.reads == 1 and len(traces) == 164)
    check(locations.keys() == {"after", "before"} and locations["after"] != locations["before"])
    if original:
        check(locations == {"after": (80, 30), "before": (76, 26)}, locations)
    print(
        "tick",
        hex(tick),
        "guard reads" if isinstance(m, InlineLinux) else "returns",
        *(hex(p) for p in returns.values()),
        locations,
        "2 x 78 ticks, 8 controls, requests (step,tick)",
        schedule,
    )
    return traces


def linux_shape(m, original):
    """Compare full FDEs modulo external 32-bit displacements only."""
    image = Elf(m.binary_file)
    s = m.points
    overflow = 0x9253D0 if original else m.one("core::option::expect_failed")
    result = {}
    for label, address, extent, targets, count in [
        ("tick", s.tick, 267, [s.add, s.add, s.panic, overflow, s.panic], 11),
        ("handle", s.handle, 89, [s.add, s.panic], 4),
    ]:
        if not address:
            continue
        blob, offsets = normalized(image, address)
        check(len(blob) == extent and len(offsets) == count, (label, len(blob), offsets))
        ins = list(image.dis(address, extent))
        indirect = [op.address + op.size + op.disp for op in ins if op.mnemonic == "call" and op.disp]
        check([image.deref(slot) for slot in indirect] == targets, "GOT call destinations")
        check(all(m.relative_slots[p] == m.rq(p) for p in indirect), "loaded GOT")
        if label == "tick":
            # Accept the two compiled forms only for legal boolean flag values.
            branch = list(image.dis(s.add + 11, 6))
            check(branch[0].operands[0].size == 1 and branch[0].disp == 56, "queue flag")
            check(
                [(i.mnemonic, i.operands[-1].imm) for i in branch]
                == [("cmp", int(original)), ("jne" if original else "je", s.add + 101)],
                "add_event branch",
            )
        direct = [op.operands[0].imm for op in ins if op.mnemonic == "call" and not op.disp]
        check(len(direct) == (2 if label == "tick" else 1) and len(set(direct)) == 1, "unwind calls")
        result[label] = blob, offsets
        print(label, len(blob), "bytes", len(ins), "instructions", count, "relative fields")
    if s.weak:
        # The closure can load the same function directly or through a relocated slot.
        ins = list(image.dis(s.body, image.func_of(s.body)[1] - s.body))
        get, jump = ins[-3:-1]
        target = get.address + get.size + get.disp
        check(
            get.mnemonic in ("lea", "mov")
            and (target if get.mnemonic == "lea" else image.deref(target)) == s.handle
        )
        check(jump.mnemonic == "jmp" and jump.operands[0].imm == s.weak)
        print("closure target", get.mnemonic, "WeakCaller FDE", image.func_of(s.weak)[1] - s.weak)
    return result


def run(m, original):
    print(m.image.arch if isinstance(m, Mac) else type(m).__name__, flush=True)
    m.reads = 0
    callback(m, original)
    trace = periodic(m, original)
    if isinstance(m, Mac):
        m.conflict()
    if isinstance(m, InlineLinux):
        check(m.completed == [5, 162, 6], ("incomplete inline path", m.completed))
        print("1.96 FDE pair", m.extents)
        print("1.96 inline slots (connection, tick, request)", m.completed)
    return trace


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument(
        "--inline-player",
        type=Path,
        action="append",
        default=[],
        help="Linux x86-64 rustc 1.96 v0 with both methods inlining add_event.",
    )
    parser.add_argument(
        "--shape", action="store_true", help="Require Linux release FDE shape, including both add_event calls."
    )
    parser.add_argument("--previous", type=Path, action="append", default=[])
    a = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    if not a.player and not a.inline_player:
        parser.error("supply --player or --inline-player")
    players = player_elf_machines(a.player, a.previous, a.inline_player)
    if any(players[p] != 62 for p in a.inline_player):
        parser.error("--inline-player requires Linux x86-64")
    if a.shape and not any(players[p] == 62 for p in a.player):
        parser.error("--shape requires a Linux x86-64 --player")
    linux = Linux()
    baseline = linux_shape(linux, True) if a.shape else None
    trace = run(linux, True)
    for cls in Android, Windows:
        check(run(cls(), True) == trace, cls)
        gc.collect()
    slices = images()
    check(set(slices) == {"x86_64", "arm64"})
    for image in slices.values():
        check(run(Mac(image), True) == trace, image.arch)
        gc.collect()
    for path, arch in players.items():
        cls = Linux if arch == 62 else Android
        inline = path in a.inline_player
        m = InlineLinux(path) if inline else cls(path, path in a.previous)
        if a.shape and arch == 62 and not inline:
            for name, sig in linux_shape(m, False).items():
                check(sig == baseline[name], ("normalized Linux FDE", name))
        check(run(m, False) == trace, path)
        del m
        gc.collect()
    extra = f", inline builds: {len(a.inline_player)}" if a.inline_player else ""
    print("PASS", 5, "originals,", len(a.player), "players,", len(a.previous), "previous builds" + extra)


if __name__ == "__main__":
    main()
