#!/usr/bin/env python3
"""Check registered AxisDrawer creation, borrowing, drawing and release on Linux x86-64.

Run the pinned 2.0.60 ELF and an unstripped player-build under Unicorn. Supply
Godot names, identity, type checks, notifications, size and canvas methods.
The first draw has no parent write. Later mode changes inside canvas calls
are interventions and do not establish actual engine scheduling or reentry.
Use --previous for a negative control with the old frame-wide mode snapshot.
"""
import argparse
import hashlib
import json
import struct
from pathlib import Path
from unittest.mock import patch

from unicorn import UC_HOOK_MEM_READ
from unicorn.x86_const import UC_X86_REG_RIP as IP, UC_X86_REG_XMM0 as X0
from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI
from unicorn.x86_const import UC_X86_REG_RDX as DX, UC_X86_REG_RCX as CX, UC_X86_REG_R8 as R8

from gdext_layout import player_layout
from gdext_registration import initialize, player, targets
from gdext_virtuals import FORMAT, lookup
from linux_oracle import _require as check, emu, ROOT, REF_DIR

TRUTH = ROOT / "fixtures/axis_drawer_truth.jsonl"
DRAW, PROCESS = 0xbfdd6d64, 0x1647d661
# (initial mode, zero-based canvas index, new mode) -> expected line count.
# The transform is index 0, the white rectangle is index 1.
PROBES = {(0, 1, 3): 102, (3, 83, 0): 82, (2, 19, 0): 18, (1, 2, 0): 2}
# Number of completed canvas operations at each mode read, keyed by line count.
READS = {0: (2,), 2: (2,), 18: (2, 20), 20: (2, 20), 82: (2, 84), 102: (2, 84, 102)}
LINUX_READ_PC = {2: 0x4e06df, 84: 0x4e0832, 20: 0x4e0a9a, 102: 0x4e0a9a}
SIZES = ((1, 1), (0, 300), (-0., 1), (1, 0), (712.25, 500.25),
         (1920, 1080), (1080, 1920), (1366, 768), (2560, 1440),
         (3440, 1440), (3840, 2160), (1279.625, 768.25), (720, 432))
OPERATIONS = ("size", "transform", "rect", "line")


def pack(*values):
    return struct.pack("<" + "Q" * len(values), *values)


class Axis:
    def __init__(self, path=None, previous=False):
        self.previous = previous
        if path is None:
            with patch.object(emu, "SO", str(REF_DIR / "game/libgraphwarrust.so")):
                t = next(targets(None, []))
        else:
            t = player(path)
        self.label = "previous" if previous else t.system
        v = self.vm = t.vm

        def addresses(*parts):
            return {p for key, values in t.symbols.items() if "::{closure#" not in key and all(s in key for s in parts)
                    for p in values}

        def one(*parts):
            pcs = addresses(*parts)
            check(len(pcs) == 1, (parts, pcs))
            return pcs.pop()

        if path is None:
            fmt = FORMAT["linux"]
            dynamic, cache, weak, rtti = 0x409120, 0x9c10b0, 0x44ac60, {0x4066c0}
            calls = [v.rq(p) for p in (0x9bb000, 0x9bc018, 0x9bc028, 0x9bc228)]
            check(calls == [0x8925f0, 0x8ad940, 0x8ac350, 0x8abff0])
            check(v.rq(0x9bb7d0) == 0x4e05b0)
        else:
            fmt = one("::string_name::StringName as core::fmt::Display>::fmt")
            dynamic = one("::Control>>::is_dynamic_class")
            cache = one("::axis_drawer::AxisDrawer as ", "::class_id::CLASS_ID")
            weak = one("::Control>>::from_obj_sys_weak")
            rtti = addresses("::Control>>::check_rtti")
            calls = [one("::Control>::get_size"), one("::CanvasItem>::draw_set_transform_full"),
                     one("::CanvasItem>::draw_rect_full"), one("::CanvasItem>::draw_line_full")]
            model = addresses("::AxisDrawerCore") | addresses("::AxisDrawerHost")
            check(bool(model) == previous, (self.label, "unexpected player model symbols", model))
        rows, _ = initialize(t, t.initializers())
        self.row = rows["AxisDrawer"]
        self.class_id = v.rq(cache) >> 32
        entry = v.rq(t.names) + self.class_id * 40
        check(v.rd(v.rq(entry + 8), v.rq(entry + 16)) == b"AxisDrawer")
        resolver = self.row["get_virtual"]
        resolve = lookup(t, fmt)
        self.ready = resolve(resolver, "_ready", DRAW)
        self.draw = resolve(resolver, "_draw", DRAW)
        self.process = resolve(resolver, "_process", PROCESS)
        virtuals = self.ready, self.draw, self.process
        check(all(virtuals) and len(set(virtuals)) == 3, virtuals)
        for name, signature in (("_ready", DRAW), ("_draw", DRAW), ("_process", PROCESS)):
            check(not resolve(resolver, name, signature ^ 1), (self.label, name))
        callbacks = {k: self.row[k] for k in ("create", "recreate", "free", "get_virtual")}
        print(self.label, hashlib.sha256(v.data).hexdigest(),
              *(f"{k}={pc:#x}" for k, pc in callbacks.items()),
              f"ready={self.ready:#x} draw={self.draw:#x} process={self.process:#x}")
        if path is None:
            check(virtuals == (0x4e0070, 0x4e0130, 0x4e01f0))
            check(tuple(callbacks.values()) == (0x410f60, 0x4142a0, 0x40e780, 0x40d000))
            binding, live = v.rq(0x9ba6b0), 0x14f0
            obj_weak, obj_rtti, notify = {0x44ae80}, {0x4078f0}, v.rq(0x9bb6b0)
            ensure, naming, construct, validity, dealloc = (
                v.rq(p) for p in (0x9ba6a8, 0x9bb698, 0x9bb6a0, 0x9bad68, 0x9ba5a0))
        else:
            binding = one("::BindingStorage>::storage::BINDING")
            layout = player_layout(v.data, arch="x86_64")
            check(binding == layout.binding == v.rq(layout.got))
            live = layout.live
            ensure = one("::BindingStorage>::ensure_main_thread")
            naming = one("::ClassId>::string_sys")
            construct = one("godot_ffi::classdb_construct_object")
            validity = one("::InstanceId>::lookup_validity")
            dealloc = one("__rustc::__rust_dealloc")
            obj_weak = addresses("::Object>>::from_obj_sys_weak")
            obj_rtti = addresses("::Object>>::check_rtti")
            notify = one("::Object>::notify")
        self.delta = v.alloc(16)
        v.wr(self.delta, pack(self.delta + 8) + struct.pack("<d", 1 / 60))

        def naming_stub(u):
            idx = int.from_bytes(v.rd(u.reg_read(DI), 2), "little")
            slot = v.rq(t.names) + idx * 40
            name = v.rd(v.rq(slot + 8), v.rq(slot + 16)).decode()
            self.names.append(name)
            return slot

        def install(u, step):
            check(u.reg_read(DI) == self.obj)
            self.links.append((step, u.reg_read(DX)))

        def postinit(u):
            check(v.rd(u.reg_read(DI), 16) == self.pair)
            check(u.reg_read(SI) == 0)
            self.notified.append(v.rd(v.rq(self.links[0][1]) + 24, 1)[0])

        v.wr(binding + live, b'\1')
        v.hook(ensure, lambda u: None)
        v.hook(naming, naming_stub)
        v.hook(construct, lambda u: self.obj)
        v.hook(validity, lambda u: int(u.reg_read(DI) == 0x123456))
        for p in obj_weak:
            v.hook(p, self.weak)
        for p in obj_rtti:
            v.hook(p, lambda u: None)
        v.hook(notify, postinit)
        for off, method in [(0x460, lambda u: 0x123456), (0x440, lambda u: install(u, 1)),
                            (0x430, lambda u: install(u, 2))]:
            addr = v.alloc(8)
            v.wq(binding + off, addr)
            v.hook(addr, method)
        self.frees = []
        v.hook(dealloc, lambda u: self.frees.append(tuple(u.reg_read(r) for r in (DI, SI, DX))))
        for pc in rtti:
            v.hook(pc, self.check_rtti)
        # Run the cast even when it was inlined. Its result initially has
        # no cached storage, so base_mut must call object_get_instance_binding.
        v.hook(dynamic, self.cast)
        get_binding = v.alloc(8)
        v.wq(binding + 0x1260, 0x713)
        v.wq(binding + 0x428, get_binding)
        v.hook(get_binding, self.binding)
        v.hook(weak, self.weak)
        for kind, pc in zip(OPERATIONS, calls):
            v.hook(pc, lambda u, kind=kind: self.canvas(u, kind))

    def state(self, guard):
        # Guard stack depth, current self, shared, mutable, inaccessible, poisoned.
        got = struct.unpack("<6Q", self.vm.rd(self.cell + 32, 48))
        check(got == (guard, self.cell, 0, 1, guard, 0), (self.label, self.events[-8:], got))
        return got[0]

    def read_mode(self, u, access, address, length, value, data):
        self.state(0)
        n, pc = len(self.ops), u.reg_read(IP)
        last = self.events[-1] if self.events else None
        check(last == {0: "size", 2: "rect"}.get(n, "line"), (self.label, n, last))
        check(address == self.cell + 24, (self.label, address, length))
        if not self.previous:
            check(length == 1, (self.label, n, hex(pc), length))
        if self.label == "linux":
            check(pc == LINUX_READ_PC.get(n), (n, hex(pc)))
        self.reads.append((n, self.vm.rd(address, 1)[0], pc))

    def check_rtti(self, u):
        name = self.vm.rd(u.reg_read(SI), u.reg_read(DX)).decode()
        check(name in ("clone", "upcast_ref", "cast"))
        check(self.vm.rd(u.reg_read(DI), 16) == self.pair)
        if name == "cast":
            check(self.cast_arg is None)
            self.cast_arg = u.reg_read(DI)
        else:
            self.events.append(name)

    def cast(self, u):
        self.state(0)
        check(u.reg_read(DI) == self.cast_arg)
        check(self.vm.rd(self.cast_arg, 16) == self.pair)
        check((u.reg_read(SI) & 0xffff) == self.class_id)
        self.cast_arg = None
        self.events.append("cast")
        return 1

    def binding(self, u):
        self.state(0)
        check(u.reg_read(DI) == self.obj and u.reg_read(SI) == 0x713)
        check(all(struct.unpack("<3Q", self.vm.rd(u.reg_read(DX), 24))))
        self.events.append("binding")
        return self.storage

    def weak(self, u):
        check(u.reg_read(DI) == self.obj)
        self.events.append("weak")
        u.reg_write(DX, 0x123456)
        return self.obj

    def canvas(self, u, kind):
        def floats(n):
            return [u.reg_read(X0 + i) & 0xffffffff for i in range(n)]

        def vec(reg):
            return list(struct.unpack("<4I", self.vm.rd(u.reg_read(reg), 16)))

        guard = self.state(int(kind != "size" or not self.previous))
        check(self.vm.rd(u.reg_read(DI), 16) == self.pair)
        self.events.append(kind)
        if kind == "size":
            self.size_guard = guard
            for i, value in enumerate(self.size):
                u.reg_write(X0 + i, value)
            return
        if kind == "transform":
            op = [kind, *floats(5)]
        elif kind == "rect":
            op = [kind, *vec(SI), *vec(DX), u.reg_read(CX) & 1, *floats(1), u.reg_read(R8) & 1]
        else:
            op = [kind, *floats(4), *vec(SI), floats(5)[4], u.reg_read(DX) & 1]
        if self.flip and len(self.ops) == self.flip[0]:
            self.vm.wr(self.cell + 24, bytes([self.flip[1]]))
        self.ops.append(op)

    def run(self, mode, size, flip=None):
        v = self.vm
        self.size = struct.unpack("<II", struct.pack("<ff", *size))
        self.events, self.ops, self.reads, self.flip = [], [], [], flip
        self.size_guard = self.cast_arg = None
        if mode is not None:
            v.wr(self.cell + 24, bytes([mode]))
        original = v.rd(self.cell, 80)
        context = (self.label, original[24], size, flip)
        v.invoke(self.process, self.storage, self.delta, 0)
        check(v.rd(self.cell, 80) == original and not self.events and not self.reads, context)
        v.invoke(self.draw, self.storage, 0, 0)
        final = bytearray(original)
        if flip:
            check(flip[0] < len(self.ops), (context, "probe not reached"))
            final[24] = flip[1]
        check(v.rd(self.cell, 80) == final, (context, "cell changed after draw"))

        expected = []
        for name in ["size", *(op[0] for op in self.ops)]:
            if not self.previous or name != "size":
                expected.extend(["clone", "cast", "binding"])
            expected.extend(["weak", "upcast_ref", name])
        check(self.cast_arg is None)
        check(expected == self.events, (context, self.events[:16]))
        positions = (0,) if self.previous else READS.get(len(self.ops) - 2)
        check(positions, (context, "unexpected operation count", len(self.ops)))
        reads = [(n, flip[1] if flip and n > flip[0] else original[24]) for n in positions]
        check([(n, m) for n, m, pc in self.reads] == reads, (context, self.reads, reads))
        return self.ops

    def make(self, method, postinit=False):
        v = self.vm
        self.obj = v.alloc(32)
        self.pair = pack(self.obj, 0x123456)
        self.names, self.links, self.events, self.ops, self.reads = [], [], [], [], []
        self.notified = []
        out = v.invoke(self.row[method], 0, int(postinit) if method == 'create' else self.obj)
        check(self.names == (["Control", "AxisDrawer"] if method == "create" else ["AxisDrawer"]), self.names)
        check(len(self.links) == 2, self.links)
        self.storage = self.links[0][1]
        check(self.links == [(1, self.storage), (2, self.storage)])
        check(out == (self.obj if method == "create" else self.storage))
        self.cell = v.rq(self.storage)
        check(v.rd(self.storage + 16, 16) == v.rd(self.cell + 8, 16) == self.pair)
        self.tracker = v.rq(self.cell)
        check(v.rq(self.storage + 8) == self.tracker and v.rd(self.tracker, 24) == pack(2, 1, 1))
        check(v.rd(self.storage + 32, 1) == b"\0")
        check(v.rd(self.cell + 32, 48) == pack(0, self.cell, 0, 0, 0, 0))
        self.mode_hook = v.uc.hook_add(UC_HOOK_MEM_READ, self.read_mode,
                                       begin=self.cell + 24, end=self.cell + 24)
        initial = v.rd(self.cell, 80)
        check(initial[24] == (0 if self.previous else 3), (self.label, method, initial[24]))
        check(self.notified == ([initial[24]] if postinit else []), self.notified)
        self.events.clear()
        v.invoke(self.ready, self.storage, 0, 0)
        check(v.rd(self.cell, 80) == initial and not self.reads and not self.events)
        return initial[24]

    def drop(self):
        v = self.vm
        v.uc.hook_del(self.mode_hook)
        self.frees.clear()
        v.invoke(self.row["free"], 0, self.storage)
        check(v.rd(self.storage + 32, 1) == b'\1')
        check(self.frees == [(self.cell, 80, 8), (self.tracker, 24, 8), (self.storage, 40, 8)],
              (self.label, self.frees))


def check_stream(got, expected, context):
    check(len(got) == len(expected), (context, len(got), len(expected)))
    for index, (actual, wanted) in enumerate(zip(got, expected)):
        check(actual == wanted, (context, index, actual, wanted))


def verify(axis, cases, reference):
    size = cases[0]["size"]
    for method, postinit in (("create", False), ("create", True), ("recreate", False)):
        init = axis.make(method, postinit)
        context = axis.label, method, f"postinit={int(postinit)}"
        first = axis.run(None, size)
        check_stream(first, cases[init]["ops"], context)
        print(*context, "initial mode", init, "size guard", axis.size_guard,
              "lines", len(first) - 2, "reads", [(n, hex(pc)) for n, m, pc in axis.reads])
        for case in cases:
            mode, dims = case["mode"], case["size"]
            check_stream(axis.run(mode, dims), case["ops"], (context, mode, dims))

        # Enable the fine grid, skip the coarser stages, skip the main axes,
        # then change mode between the two axes that share a single condition.
        counts = []
        for (mode, step, value), lines in PROBES.items():
            ops = axis.run(mode, size, (step, value))
            expected = cases[mode]["ops"]
            if not axis.previous:
                basis = value if step == 1 else mode
                expected = cases[basis]["ops"][:2 + lines]
            check_stream(ops, expected, (context, mode, step, value))
            counts.append(len(ops) - 2)
        axis.drop()
        print(*context, "8 fixtures OK, probe lines", counts, "free OK")

    axis.make("create")
    total = 0
    for dims in SIZES:
        for mode in range(4):
            ops = axis.run(mode, dims)
            if axis.label == "linux":
                reference[dims, mode] = ops
            else:
                check_stream(ops, reference[dims, mode], (axis.label, dims, mode))
            total += len(ops) - 2
    check(total == 1612, (axis.label, total))
    for mode in range(256):
        canonical = cases[mode if mode < 4 else 2]
        check_stream(axis.run(mode, size), canonical["ops"], (axis.label, mode))
    axis.drop()
    print(axis.label, len(SIZES), "sizes x 4 modes,", total, "lines, all 256 mode bytes at", size, "OK")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument("--previous", type=Path)
    args = parser.parse_args()
    cases = [json.loads(s) for s in TRUTH.read_text().splitlines()]
    check([c["mode"] for c in cases] == [0, 1, 2, 3, 4, 255, 0, 1])
    check([c["size"] for c in cases] == [[1702, 914]] * 6 + [[0, 0], [781.25, 612.5]])
    check([len(c["ops"]) - 2 for c in cases] == [0, 2, 20, 102, 20, 20, 0, 2])
    matrix = {}
    verify(Axis(), cases, matrix)
    verify(Axis(args.player), cases, matrix)
    if args.previous:
        verify(Axis(args.previous, previous=True), cases, matrix)
