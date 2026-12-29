#!/usr/bin/env python3
"""Trace ordinary room creation and disposal of both borrowed Box callbacks.

Run the outer call and the full retry loop. Keep its real vtables and allocation
paths. Supply callback results, place_entity and start_game as in level_retry_order.
Stop at panic entry. The companion script checks source coordinates separately.
"""

import argparse
import gc
from collections import Counter
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

import level_retry_order as retry
from campaign_dispatch import calls, function_insns
from crossarch_emu import STACK, STACK_SZ
from level_shims import ROOT, read
from linux_oracle import _require as check
from linux_oracle import emu
from macos_machine import STACK as MAC_STACK
from ordinary_layout_sites import load, original_dispatch, resolve
from player_machine import AX, CX, DI, DX, IP, R8, SI, SP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm
from unicorn import x86_const as x86

# Each row tracks generator holds (where visible), terrain alloc/store, clone,
# acceptance alloc/store, handoff, frees and reference drops. Calls use return
# PCs except on Android, where we record BL. Count and pointer writes use PCs.
# fmt: off
SITES = {
    "linux": (
        0x4747AE, 0x4747C4, 0x4747ED, 0x4747FE, 0x474807, 0x47482C, 0x47483A, 0x47485B,
        0x46722F, 0x467257, 0x474866, 0x474887, 0x474892, 0x4748AD,
    ),
    "windows": (
        0x1800D6BAD, 0x1800D6BB9, 0x1800D6BC5, 0x1800D6BE8, 0x1800D6BF2, 0x1800D6C16,
        0x1800D7CD7, 0x1800D7CFE, 0x1800D6C21,
    ),
    "android": (
        0x3DB7A0, 0x3DB7B0, 0x3DB7C4, 0x3DB7DC, 0x3DB7EC, 0x3DB808,
        0x3DC704, 0x3DC728, 0x3DB820,
    ),
    "mac_x86": (
        0x185045, 0x185057, 0x185084, 0x185094, 0x18509D, 0x1850BF, 0x1850CC, 0x1850EC,
        0x17F289, 0x17F2AE, 0x1850F6, 0x185113, 0x18511D, 0x185136,
    ),
    "mac_arm": (
        0x8B614, 0x8B628, 0x8B648, 0x8B654, 0x8B668, 0x8B684, 0x8B690, 0x8B6B0,
        0x85E68, 0x85E8C, 0x8B6C4, 0x8B6E0, 0x8B6F4, 0x8B714,
    ),
}
# fmt: on
KINDS = ("terrain", "accept")
LAYOUT = (8, 8)


def player_range(m, outer):
    # Require the stack/register recipe shared by both tested compilers.
    setup = m.pick("::setup_and_start_game")
    start = m.pick("::start_game")
    ins = list(function_insns(m, setup))
    [call] = [a for a, _, dst in calls(m, setup) if dst == outer]
    [after] = [a for a, _, dst in calls(m, setup) if dst == start]
    [before] = [
        i.address
        for i in ins
        if i.mnemonic == "mov"
        and i.op_str == "rax, qword ptr [rsp + 0x30]"
        and call - 64 < i.address < call
    ]
    [end] = [
        i.address
        for i in ins
        if i.mnemonic == "add"
        and i.op_str == "rsp, 0x58"
        and after < i.address < after + 96
    ]
    check(
        any(
            i.mnemonic == "lea"
            and i.op_str == "rdi, [rsp + 0x18]"
            and i.address + i.size == call
            for i in ins
        ),
        "generator slot",
    )
    check(before < call < after < end, "player invocation")
    return before, end, start


class Boxes:
    def __init__(self, tag, f, dispatch, stamp):
        self.tag, self.f, self.dispatch, self.stamp = tag, f, dispatch, stamp
        self.original = dispatch is not None
        self.mac = tag.startswith("mac_")
        self.pe = tag == "windows"
        self.android = tag == "android"
        self.setup = self.mac or tag == "linux"
        self.arm = self.android or tag == "mac_arm"
        self.pc = arm.UC_ARM64_REG_PC if self.arm else IP
        self.sp = arm.UC_ARM64_REG_SP if self.arm else SP
        self.trace, self.sites, self.boxes = [], [], []
        self.live, self.captures = {}, {}
        self.counts = Counter()
        self.pending = None
        self.layouts = []

    def bind(self, m, gen, entry, begin, cb, observe, blocks):
        self.m, self.reg = m, m.rq(gen)
        self.args = m.ARGS if self.pe else (DI, SI, DX, CX, R8)
        if self.arm:
            self.args = tuple(arm.UC_ARM64_REG_X0 + i for i in range(5))
        self.cb, self.observe = cb, observe
        check(entry == self.f.custom and self.f.terrain != self.f.layout, "entries")
        if self.mac:
            self.stack = MAC_STACK
            self.gen = self.stack + (0 if self.arm else 0x18)
            self.first, self.stop = self.f.outer, (0x8B724 if self.arm else 0x185144)
            self.manager = m.alloc(256)
            m.wr(self.manager + 0xD8, retry.q(m.queue, self.reg))
            m.blocks = blocks
            begin(self.f.start, self.start_game, None)
        elif self.setup:
            self.manager = m.gsm
            if self.original:
                self.first, self.stop, start = 0x4747A5, 0x4748BD, 0x46F690
                self.stack = emu.STACK + emu.STACK_SZ - 0x1000
                self.gen = self.stack + 0x20
                check(m.rq(0x9BBEE0) == start and entry == 0x466D20, "Linux calls")
                check(
                    (m.rq(0x9BA630), m.rq(0x9BA5A0)) == (self.f.alloc, self.f.dealloc),
                    "Linux allocators",
                )
                m.blocks = {}
            else:
                self.first, self.stop, start = player_range(m, self.f.outer)
                self.stack = m.STACK_BASE + m.STACK_SIZE - 0x2000
                self.gen = self.stack + 0x18
            begin(start, self.start_game, None)
        else:
            self.gen = gen
            # These tests begin with the generator already holding the Weak.
            m.wq(self.reg + 8, 2)
            if self.android:
                check(sha256(m.data).hexdigest() == self.stamp, "changed Android ELF")
                m.blocks = {}
            else:
                check(
                    m.pe.sha256 == self.stamp and m.pe.data == m.pe.path.read_bytes(),
                    "changed DLL",
                )
        if self.setup:
            check(
                m.rd(self.manager + 0xD8, 16) == retry.q(m.queue, self.reg),
                "manager fields",
            )
        # Reference counts are relative to the state before creating the generator.
        self.weak = m.rq(self.reg + 8) - int(not self.setup)
        self.strong = m.rq(m.queue)
        self.prior = dict(m.blocks)
        for p, k in ((self.reg + 8, "weak"), (m.queue, "queue")):
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.counter, k, begin=p, end=p + 7)
        heap = m.free if self.pe or self.mac else m.heap_ptr
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=heap, end=heap + 255)
        if self.pe:
            self.windows_allocators()
        elif self.mac:
            self.darwin_allocators(begin)
        elif self.android or self.original:
            self.elf_allocators(begin)
        else:
            self.player_allocators()
        begin(entry, self.transfer, None)
        for pc, kind in zip((self.f.terrain, self.f.layout), KINDS, strict=True):
            begin(pc, self.callback, kind)
        return self.gen

    def invoke(self):
        m = self.m
        if not self.setup:
            m.invoke(self.f.outer, self.gen)
            return
        u, sp = m.uc, self.stack
        if self.mac:
            if self.arm:
                u.reg_write(arm.UC_ARM64_REG_X19, self.manager)
            else:
                u.reg_write(x86.UC_X86_REG_R12, self.manager)
                u.reg_write(x86.UC_X86_REG_R14, self.manager + 0xE0)
                u.reg_write(x86.UC_X86_REG_RBP, sp + 0x70)
        elif self.original:
            u.reg_write(x86.UC_X86_REG_RBX, m.gsm + 0xE0)
            m.wq(sp + 0x38, m.gsm)
            m.hook(self.stop, lambda _: 0)
            m.invoke_sparse(self.first, stack=sp, timeout_us=20_000_000)
            check(u.reg_read(SP) == sp + 8, "Linux stop stack")
            return
        else:
            u.reg_write(x86.UC_X86_REG_R15, m.gsm)
            m.wr(sp + 0x30, retry.q(m.gsm + 0xE0, m.gsm))
        u.reg_write(self.sp, sp)
        u.emu_start(self.first, self.stop, timeout=20_000_000)
        check(
            u.reg_read(self.pc) == self.stop and u.reg_read(self.sp) == sp, "setup exit"
        )

    def record(self, label, site):
        self.trace.append(label)
        self.sites.append(site)

    def pc_after(self, u):
        if self.arm:
            return u.reg_read(arm.UC_ARM64_REG_LR)
        return self.m.rq(u.reg_read(SP))

    def ret(self, u):
        target = self.pc_after(u)
        if not self.arm:
            u.reg_write(SP, u.reg_read(SP) + 8)
        u.reg_write(self.pc, target)

    def counter(self, u, access, addr, n, v, label):
        weak = label == "weak"
        check(
            n == 8 and addr == (self.reg + 8 if weak else self.m.queue),
            "reference write",
        )
        if weak:
            if not self.setup:
                check((self.m.rq(addr), v) in ((2, 3), (3, 2)), "Weak update")
            if v == self.weak + 2 and self.boxes:
                check(
                    len(self.boxes) == 1 and self.m.rq(self.boxes[0]) == self.gen,
                    "terrain capture before clone",
                )
        self.record(
            (label, v - (self.weak if weak else self.strong)), u.reg_read(self.pc)
        )

    def store(self, u, _, addr, width, value, _data):
        if addr not in self.boxes:
            return
        check(width == 8 and addr in self.m.blocks, "capture width")
        kind = self.live[addr]
        check(
            value == self.gen
            if kind == "terrain"
            else value != self.gen and self.m.rq(value) == self.reg,
            "capture pointer",
        )
        self.record("store_" + kind, u.reg_read(self.pc))

    def alloc(self, ptr, site):
        check(
            ptr
            and ptr % 8 == 0
            and ptr not in self.boxes
            and ptr not in self.prior
            and len(self.boxes) < 2,
            "Box allocation",
        )
        kind = KINDS[len(self.boxes)]
        check(self.m.rq(self.reg + 8) in (self.weak + 1, self.weak + 2), "active Weak")
        self.live[ptr] = kind
        self.boxes.append(ptr)
        self.record("alloc_" + kind, site)

    def release(self, ptr, site):
        check(self.m.rq(self.reg + 8) == self.weak + 2, "Weak at release")
        check(self.captures[ptr] == self.m.rq(ptr), "changed Box capture")
        label = "free_" + self.live.pop(ptr)
        self.record(label, site)
        self.observe(label)

    def allocated(self):
        if self.mac:
            return {p for p in self.boxes if p in self.m.blocks}
        return self.m.blocks.keys() - self.prior.keys()

    def transfer(self, u, pc, n, key):
        m = self.m
        args = [u.reg_read(i) for i in self.args]
        if self.pe:
            args.append(m.rq(u.reg_read(SP) + 40))
        owner, a, va, b, vb = args
        check(
            owner == self.gen and m.rd(owner, 16) == retry.q(self.reg, m.queue),
            "generator",
        )
        check(self.boxes == [a, b] and m.rq(a) == owner, "Box order")
        slot = m.rq(b)
        check(slot != owner and m.rq(slot) == self.reg, "borrowed Weak")
        if self.mac:
            check(slot == self.stack + (24 if self.arm else 64), "Darwin slot")
        elif self.android:
            check(
                STACK <= u.reg_read(self.sp) <= slot < STACK + STACK_SZ, "Android slot"
            )
            if self.original:
                check(slot == u.reg_read(self.sp) + 8, "original slot")
        else:
            check(u.reg_read(SP) < slot < (m.SP if self.pe else owner), "Weak stack")
            if self.pe:
                check(m.SP - 256 <= slot, "Windows capture slot")
            elif self.original:
                check(slot == self.stack + 8, "Linux capture slot")
        self.ownership(2, self.setup)
        self.slot = slot
        self.captures = {p: m.rq(p) for p in self.boxes}
        self.tables = va, vb
        for table, body in ((va, self.f.terrain), (vb, self.f.layout)):
            check(
                m.rd(table, 24) == retry.q(0, 8, 8) and m.rq(table + 32) == body,
                "FnMut table",
            )
        ret = self.pc_after(u)
        if self.original:
            check(
                (ret - (4 if self.arm else 5), va, vb) == self.dispatch,
                "original handoff",
            )
        check(
            self.live == {a: "terrain", b: "accept"} and self.allocated() == {a, b},
            "live boxes",
        )
        if not self.mac:
            check(
                m.blocks == self.prior | dict.fromkeys((a, b), LAYOUT),
                "heap at handoff",
            )
        for p in self.boxes:
            check(m.blocks[p] == (8 if self.mac else LAYOUT), "Box layout")
        self.record("custom", ret - 4 if self.android else ret)

    def callback(self, u, pc, n, kind):
        m = self.m
        ptr = u.reg_read(self.args[0])
        check(
            len(self.live) == 2 and self.allocated() == set(self.live),
            "callback lifetime",
        )
        check(
            self.live[ptr] == kind
            and m.rq(ptr) == self.captures[ptr]
            and m.blocks[ptr] == (8 if self.mac else LAYOUT),
            "callback receiver",
        )
        check(m.rq(self.slot) == self.reg, "Weak capture")
        self.ownership(2, self.setup)
        if self.android and self.original:
            check(
                self.pc_after(u) - 4 == (0x3DC34C if kind == "terrain" else 0x3DC65C),
                "Android FnMut site",
            )
        self.counts[kind] += 1
        self.cb(u, pc, n, kind)
        self.ret(u)

    def ownership(self, weak, queue):
        check(self.m.rq(self.reg + 8) == self.weak + weak, "Weak count")
        check(self.m.rq(self.m.queue) == self.strong + int(queue), "queue count")

    def start_game(self, u, *_):
        self.ownership(1, True)
        check(
            u.reg_read(self.args[0]) == self.manager and not self.allocated(),
            "start_game receiver",
        )
        if not self.mac:
            check(self.m.blocks == self.prior, "heap at start")
        self.record("start", self.pc_after(u))
        self.ret(u)

    def elf_allocators(self, begin):
        # Keep Rust wrappers, then match each C import to the calling layout.
        m = self.m
        previous = m._do_import

        def allocator(u, pc, n, alloc):
            check(self.pending is None, "nested allocator")
            ptr, size, align = (u.reg_read(i) for i in self.args[:3])
            check(((ptr, size) if alloc else (size, align)) == LAYOUT, "Rust layout")
            self.pending = (
                "malloc" if alloc else "free",
                8 if alloc else ptr,
                self.pc_after(u),
            )

        def imported(name):
            fn = name if self.android else m.imports[name].split("@")[0]
            if fn not in ("malloc", "free"):
                check(not self.android or fn == "memset", ("unexpected import", fn))
                return previous(name)
            want, arg, ret = self.pending
            check(
                want == fn and m.uc.reg_read(self.args[0]) == arg, "allocator argument"
            )
            check(self.pc_after(m.uc) == ret, "allocator tail call")
            site = ret - 4 if self.android else ret
            if fn == "free":
                self.release(arg, site)
            result = previous(name)
            if fn == "malloc":
                ptr = result if self.android else m.uc.reg_read(AX)
                check(m.sizes[ptr] == 8 and ptr not in m.blocks, "malloc result")
                m.blocks[ptr] = LAYOUT
                self.alloc(ptr, site)
            else:
                check(m.blocks.pop(arg) == LAYOUT, "free layout")
            self.pending = None
            return result

        begin(self.f.alloc, allocator, True)
        begin(self.f.dealloc, allocator, False)
        m._do_import = imported

    def player_allocators(self):
        # Linux player_machine already checks deallocation against its recorded layout.
        m = self.m

        def wrap(pc, alloc):
            prev = m.hooks[pc]

            def dispatch(u):
                ptr, ret = u.reg_read(DI), self.pc_after(u)
                value = prev(u)
                if alloc:
                    check(m.blocks[value] == LAYOUT, "Box layout")
                    self.alloc(value, ret)
                else:
                    self.release(ptr, ret)
                return value

            m.hooks[pc] = dispatch

        wrap(self.f.alloc, True)
        wrap(self.f.dealloc, False)

    def windows_allocators(self):
        # WindowsMachine registers shims before this observer. Sample the
        # allocation set at the caller's first instruction after each return.
        m = self.m

        def watch(u, pc, *_):
            now = self.allocated()
            if now == self.live.keys():
                return
            [ptr] = now ^ self.live.keys()
            if ptr in now:
                check(m.blocks[ptr] == LAYOUT, "PE layout")
                self.alloc(ptr, pc)
            else:
                self.release(ptr, pc)

        for pc in (self.f.outer, self.f.custom):
            stop = min(i for i in m.text if i > pc)
            m.uc.hook_add(UC_HOOK_CODE, watch, begin=pc, end=stop - 1)

    def darwin_allocators(self, begin):
        m = self.m

        def allocated(u, pc, *_):
            ptr = u.reg_read(m.result)
            check(m.blocks[ptr] == 8, "Darwin allocation")
            self.alloc(ptr, pc)

        def allocating(u, pc, *_):
            if len(self.boxes) < 2:
                check(
                    tuple(u.reg_read(k) for k in m.args[:2]) == LAYOUT, "Darwin layout"
                )
                begin(self.pc_after(u), allocated, None)

        def free(u, pc, *_):
            ptr, size, align = (u.reg_read(k) for k in m.args[:3])
            check(self.allocated() == set(self.live), "prior libc free")
            self.layouts.append((size, align))
            check(m.blocks[ptr] == size, "Darwin allocation identity")
            self.release(ptr, self.pc_after(u))

        begin(self.f.alloc, allocating, None)
        begin(self.f.dealloc, free, None)

    def verify(self, stopped, early):
        first = ["alloc_terrain", "store_terrain"]
        first.insert(0 if early else 2, ("weak", 2))
        want = [*first, "alloc_accept", "store_accept", "custom"]
        if self.setup:
            want = [("weak", 1), ("queue", 1), *want]
        if not stopped:
            want.extend(["free_accept", "free_terrain", ("weak", 1)])
            if self.setup:
                want.extend(["start", ("weak", 0), ("queue", 0)])
        check(self.trace == want, ("order", self.trace, want))
        if self.original:
            check(
                tuple(self.sites) == SITES[self.tag][: len(want)],
                ("instruction sites", list(map(hex, self.sites))),
            )
        check(self.pending is None and len(self.boxes) == 2, "allocation count")
        self.ownership(2 if stopped else int(not self.setup), self.setup and stopped)
        expected = dict(zip(self.boxes, KINDS, strict=True)) if stopped else {}
        check(
            self.live == expected and self.allocated() == set(expected),
            "live allocations",
        )
        if self.mac:
            check(
                self.layouts == ([] if stopped else [LAYOUT, LAYOUT]),
                "Darwin free layout",
            )
        else:
            check(
                self.m.blocks == self.prior | dict.fromkeys(expected, LAYOUT),
                "heap layout",
            )


def compare(mode, actual, base, original):
    # Real vtables have no destructor. Observe the queue at the Rust free path
    # and compare it with the synthetic drop hook in the zero-sized control.
    sample = deepcopy(actual)
    for item in sample["observations"]:
        if item[0].startswith("free_"):
            item[0] = "drop_" + item[0][5:]
    if original:
        retry.verify(mode, sample, base, "original")
        check(sample == base, (mode, "trace differs"))
        return
    stopped = mode in retry.SITES
    check(bool(sample.get("panic")) == stopped, ("stop", mode))
    if stopped:
        check(sample["panic"][0] == base["panic"][0], ("panic", mode))
    for field in ("observations", "changes"):
        check(sample[field] == base[field], ("retry trace", mode, field))


def exercise(rows, tag, path=None, mach=None, *, early=False, negative=False):
    def digest():
        if path:
            return sha256(path.read_bytes()).hexdigest()
        if mach:
            return sha256(mach.data).hexdigest()
        return dict(
            linux=retry.SHA256, android=retry.ANDROID, windows=retry.ORIGINAL_SHA256
        )[tag]

    stamp = digest()
    print(
        "original" if not path else "early" if early else "player",
        tag,
        stamp,
        flush=True,
    )
    m = load(tag, path)
    f = resolve(tag, m, path)
    dispatch = original_dispatch(tag, f) if not path else None
    if tag == "windows":
        suffixes = (
            "::generate_level::{{closure}}",
            "::generate_level::{closure#0}",
            "::generate_level::{closure#1}",
        )
        slots = {
            a
            for a, name in m.symbols
            if "GraphwarLevelGenerator" in name and name.endswith(suffixes)
        }
        check(
            {a for a, n in m.symbols if n.endswith("::generate_level")} == {f.outer},
            "Windows outer",
        )
        check(slots == {f.terrain, f.layout}, "Windows closure count")
        if not path:
            check(dispatch[1:] == (0x1814D6990, 0x1814D69B8), "Windows tables")
    if tag == "android" and not path:
        check(
            (f.outer, f.alloc, f.dealloc) == (0x3DB780, 0x4D93F0, 0x4D93F4),
            "Android allocators",
        )
        check(
            (f.terrain, f.layout, *dispatch[1:])
            == (0x3DC138, 0x3DB8A8, 0x84CB58, 0x84CB80),
            "Android tables",
        )
    if mach:
        roles = [
            r["role"] for r in read(ROOT / "level_shims.tsv") if r["level"] == "default"
        ]
        check(roles == ["terrain", "layout"], "VTable order")
    del m
    gc.collect()
    stats = Counter()
    anchors = {}
    for mode in retry.CASES:
        b = Boxes(tag, f, dispatch, stamp)
        sample = retry.run(path, mode, tag, mach=mach, boxes=b)
        stopped = mode in retry.SITES
        b.verify(stopped, early)
        check(
            tuple(b.sites) == anchors.setdefault(stopped, tuple(b.sites)),
            "varying sites",
        )
        compare(mode, sample, rows[mode], b.original)
        stats.update(
            cases=1,
            observations=len(sample["observations"]),
            changes=len(sample["changes"]),
            panic=int(stopped),
            allocations=len(b.boxes),
            frees=len(b.boxes) - len(b.live),
            starts=b.trace.count("start"),
            mutex=sum(k == "M" for k, _ in sample["changes"]),
        )
        stats.update(b.counts)
        if mode in ("ok", "poison", "q_final"):
            print(
                mode,
                "tables",
                *[hex(v) for v in b.tables],
                " ".join(f"{a:x}:{k}" for k, a in zip(b.trace, b.sites, strict=True)),
                sample.get("panic"),
                flush=True,
            )
        if negative and mode in ("ok", "q_final"):
            negatives(b, early, stopped, sample, rows[mode])
        del b
        gc.collect()
    check(
        stats
        == dict(
            cases=19,
            observations=291,
            changes=1074,
            panic=11,
            allocations=38,
            frees=16,
            starts=8 if mach or tag == "linux" else 0,
            mutex=141,
            terrain=27,
            accept=18,
        ),
        stats,
    )
    check(digest() == stamp, "changed image")
    print(dict(stats), flush=True)


def negatives(b, early, stopped, sample, base):
    bad = []

    def reject(label, why, fn, *args):
        try:
            fn(*args)
        except AssertionError as e:
            reason = e.args[0]
            check(
                (reason[0] if isinstance(reason, tuple) else reason) == why,
                ("unrelated rejection", label, e),
            )
            bad.append(label)
            return
        raise AssertionError(("accepted", label))

    reject("clone", "order", b.verify, stopped, not early)
    i = b.trace.index("alloc_terrain")
    b.trace[i : i + 2] = b.trace[i : i + 2][::-1]
    reject("capture before allocation", "order", b.verify, stopped, early)
    b.trace[i : i + 2] = b.trace[i : i + 2][::-1]
    if b.original:
        b.sites[i + 1] += 1
        reject("store PC", "instruction sites", b.verify, stopped, early)
        b.sites[i + 1] -= 1
    p = b.boxes[0]
    if stopped:
        b.trace.append("free_accept")
        reject("early drop", "order", b.verify, True, early)
        b.trace.pop()
        for label, table in (("capture", b.live), ("allocation", b.m.blocks)):
            value = table.pop(p)
            reject("lost " + label, "live allocations", b.verify, True, early)
            table[p] = value
    else:
        swaps = [b.trace.index("free_accept")]
        if b.setup:
            start = b.trace.index("start")
            swaps.extend((start - 1, start))
        for i in swaps:
            b.trace[i : i + 2] = b.trace[i : i + 2][::-1]
            reject(f"order@{i}", "order", b.verify, False, early)
            b.trace[i : i + 2] = b.trace[i : i + 2][::-1]
        for label, table, val in (
            ("capture", b.live, "terrain"),
            ("allocation", b.m.blocks, 8 if b.mac else LAYOUT),
        ):
            table[p] = val
            reject("leaked " + label, "live allocations", b.verify, False, early)
            del table[p]
        if b.mac:
            b.layouts[1] = (8, 4)
            reject("alignment", "Darwin free layout", b.verify, False, early)
            b.layouts[1] = LAYOUT
            for field in ("observations", "changes"):
                wrong = deepcopy(sample)
                if field == "changes":
                    i = wrong[field].index(["M", 1])
                    wrong[field][i][1] = 0
                else:
                    wrong[field][-2][0] = "free_accept"
                reject(field, ("original", "ok"), compare, "ok", wrong, base, True)
    b.verify(stopped, early)
    print("rejected", "panic" if stopped else "return", bad)


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument(
        "--negative",
        action="store_true",
        help="reject changes to clone order, release and ownership",
    )
    ap.add_argument("--originals-only", action="store_true")
    ap.add_argument(
        "--player",
        action="append",
        type=Path,
        default=[],
        help="Linux x86-64 / Android ARM64 ELF or Windows x64 DLL",
    )
    ap.add_argument(
        "--early-clone",
        "--previous",
        action="append",
        type=Path,
        default=[],
        help="historical player cloning Weak before the terrain allocation",
    )
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    paths = args.player + args.early_clone
    if args.originals_only == bool(paths):
        ap.error("supply --player or --early-clone, or explicitly use --originals-only")
    tags = retry.player_images(paths)
    check(len(tags) == len(paths), "incomplete player set")
    rows = {}
    retry.exercise(rows, "original", "linux")
    retry.queue_markers(rows)
    for tag in ("linux", "android", "windows"):
        exercise(rows, tag, negative=args.negative)
    mac = retry.slices()
    check(set(mac) == {"arm64", "x86_64"}, "Darwin slices")
    for arch, tag in (("x86_64", "mac_x86"), ("arm64", "mac_arm")):
        image = retry.Mach(arch, mac[arch], extra_crates=(b"core", b"rustc"))
        exercise(rows, tag, mach=image, negative=args.negative)
    for path in paths:
        exercise(
            rows,
            tags[path],
            path,
            early=path in args.early_clone,
            negative=args.negative,
        )
    print(
        f"PASS originals=5 players={len(args.player)} early_clone_controls={len(args.early_clone)}"
    )


if __name__ == "__main__":
    main()
