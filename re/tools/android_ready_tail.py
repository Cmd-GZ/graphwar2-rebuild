#!/usr/bin/env python3
"""Run the last part of Android root.ready on synthetic handles.

The first construction check receives its synthetic receiver at entry. The
Node weak-copy helper, Callable constructor, Rust version assembly and local teardown
run in Unicorn. Replace engine calls and allocators, and replace the setter at entry.
Failure cases stop at the unwrap boundary. No signal, callback, GString or plugin runs.
"""

import argparse
from pathlib import Path
import re
import struct

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from unicorn import arm64_const as arm

from android_ready import Image, SP, ROOT, eq, pack
from android_grid import check_preserved, symbols
from crossarch_emu import TRAP
from gdext_layout import player_layout

NODE = (211, 1211)
TREE = (222, 1222)
HOLDER = (333, 1333)
LABEL = (444, 1444)
METHODS = (b"request_permissions_result", b"purchase_confirmed", b"purchase_pending", b"purchase_denied")
ARG = "<&alloc::string::String as godot_core::meta::args::as_arg::AsArg<godot_core::builtin::strings::gstring::GString>>::into_arg"
SW = "c2b299bdf7b0f392da5de6b436c3f85c0db5ba7f0c6e0923a4f4128a787bda0c"
IMMEDIATE = "92c1af5a1f191ec3428562429420fd9010ac575a3ed42f41c00b5088db674069"
LAZY = "9bbd82dca013f36ac281e83ceec8d15bb821f688e1a8ae972400196e9bd00617"


class Tail(Image):
    def __init__(self, path=None, previous=False, source=None, immediate=False):
        super().__init__(path)
        if immediate:
            eq(self.digest, IMMEDIATE)
        self.old = previous
        self.deferred = not (previous or immediate)
        self.spill = self.digest == LAZY
        if previous:
            eq(self.digest in (SW, LAZY), True)
        self.has_cast = not self.spill
        self.tracker = 0x1620 if self.original else 0x120
        if self.original:
            self.binding = self.rq(0x8AED10)
            eq(self.binding, 0x8B4D20)
            self.live = 0x14F0
        else:
            layout = player_layout(self.data, arch="aarch64")
            self.live, self.binding = layout.live, layout.binding
            eq(self.rq(layout.got), self.binding)
        eq(self.names[self.binding].endswith("::storage::BINDING"), True)
        self.wr(self.binding + self.live, b"\x01")
        if source:
            self.source = source

        sites = self.calls("::assert_constructed")
        self.first = sites[-4]
        self.end = next(
            p for p, code in self.code.items() if p > self.first and code == ("mov", "sp, x29")
        )
        self.direct = {p: a for p, a in self.bl.items() if self.first <= p < self.end}
        self.named = {p: self.names.get(a, "") for p, a in self.direct.items()}
        self.stubs = {}
        self.owner = 19
        # Generic instances can share an entry. Match the Node aliases even
        # when nm also reports e.g. a LineEdit specialization at this address.
        if not self.original and not self.old:
            for pc, _, name in symbols(self):
                if name.endswith(("::Node, &str>", "::Node>>::from_obj_sys_weak")):
                    self.names[pc] = name
            self.named = {p: self.names.get(a, "") for p, a in self.direct.items()}

        def entry(suffix, handler=None, count=1):
            pcs = [p for p, n in self.named.items() if n.endswith(suffix)]
            eq((suffix, len(pcs)), (suffix, count))
            (addr,) = {self.bl[p] for p in pcs}
            if handler:
                self.stubs[addr] = handler
            return addr

        def one(suffix):
            (addr,) = [p for p, name in self.names.items() if name.endswith(suffix)]
            return addr

        def slot(offset, fn):
            addr = TRAP + 0xC000 + offset
            eq(addr in self.imports, False)
            self.wq(self.binding + offset, addr)
            self.stubs[addr] = fn

        entry("::assert_constructed", self.init, 4)
        entry("::ensure_main_thread", self.thread, 4)
        self.stubs[one("::__rust_no_alloc_shim_is_unstable_v2")] = lambda: None
        self.stubs[one("::__rust_alloc")] = self.new
        self.stubs[one("::__rust_realloc")] = self.grow
        self.stubs[one("::__rust_dealloc")] = self.delete
        for pc, n in self.imports.items():
            if n in ("memcpy", "memmove"):
                self.stubs[pc] = self.copy
        slot(0xB08, self.create)
        slot(0xB10, self.drop)
        if self.old:
            self.weak = None
            self.call = entry("::GraphwarRootNode, &str>", count=4)
            entry("::GraphwarRootNode>", self.root_cast, 4)
            entry("::graphwar_version_get_full_version")
            entry("::GString as core::convert::From<&alloc::string::String>>::from", self.convert)
            self.setter = entry("::gstring::GString>", self.set_text)
            slot(0x11E0, self.gdrop)
        else:
            self.weak = entry(
                "::from_obj_sys_weak" if self.original else "::Node>>::from_obj_sys_weak", count=4
            )
            slot(0x460, self.instance_id)
            if not self.original:
                op, operands = self.code[self.first + 4]
                eq(op, "ldr")
                match = re.fullmatch(r"x0, \[x(\d+), #0x128\]", operands)
                if not match:
                    raise ValueError(operands)
                self.owner = int(match[1])
            self.call = entry(
                "::from_object_method" if self.original else "::Node, &str>", count=4
            )
            self.setter = entry(
                "::Label::set_text" if self.original else "::Label>::set_text::<&alloc::string::String>",
                self.set_text,
            )
            call = next(
                (p, int(arg[1:], 16))
                for p, _, op, arg in Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(
                    self.rd(self.setter, 96), self.setter
                )
                if op == "bl"
            )
            eq(self.names[call[1]], ARG)
            print(f"setter argument {call[0]:#x} -> {call[1]:#x}")
        eq("::from_object_method" in self.names[self.call], True)
        eq("::Label" in self.names[self.setter], True)
        if self.has_cast:
            entry("::owned_cast" if self.original else "::Node>", self.cast)
        entry("::get_node_by_name_rec" if self.original else "::Label>", self.query)
        entry("::base_mut", self.base, 2)
        entry("::get_tree", self.tree)
        (self.signal,) = {a for p, a in self.direct.items() if "::connect" in self.named[p]}
        eq(sum(a == self.signal for a in self.direct.values()), 4)
        eq("::connect_flags" in self.names[self.signal], self.deferred)
        if not self.deferred:
            eq(self.names[self.signal].endswith("::connect::<&str>"), True)
        self.stubs[
            one(
                "<&str as godot_core::meta::args::as_arg::AsArg<godot_core::builtin::strings::string_name::StringName>>::into_arg"
            )
        ] = self.name_arg
        self.stubs[one("::raw_connect_full")] = self.raw
        self.stubs[one("::track_callable_connection")] = self.track
        slot(0x1228, self.name_drop)
        if self.original:
            eq(self.signal, 0x36DC34)
        guard = entry("::drop", self.guard, 2)
        eq("InaccessibleGuard" in self.names[guard], True)
        checks = [self.bl[p] for p, n in self.named.items() if n.endswith("::check_rtti")]
        eq(len(checks), 11 if self.old else 7)
        self.ncheck, self.tcheck, self.hcheck, self.lcheck = (
            checks[0],
            checks[2 if self.old else 1],
            checks[-5],
            checks[-1],
        )
        eq(len({self.ncheck, self.tcheck, self.hcheck, self.lcheck}), 4)
        for pc in checks:
            self.stubs[pc] = self.rtti
        if self.original:
            eq(
                (self.first, self.end, self.weak, self.call, self.setter),
                (0x39B82C, 0x39BBE0, 0x47F67C, 0x36DB18, 0x42008C),
            )
            eq(
                (self.ncheck, self.tcheck, self.hcheck, self.lcheck),
                (0x382E58, 0x383D30, 0x383138, 0x382388),
            )
        else:
            for pc, name in zip(
                (self.ncheck, self.tcheck, self.hcheck, self.lcheck),
                ("Node", "SceneTree", "Control", "Label"),
                strict=True,
            ):
                eq(self.names[pc].endswith(f"::{name}>>::check_rtti"), True)
        self.root_save = None if self.original or self.old else self.saved_root()
        self.grid_root = None
        self.binding_load = None if self.original else self.hoisted_binding(layout.got)
        self.stop_cast = one("core::result::unwrap_failed")
        self.stop_miss = one("core::option::unwrap_failed")
        print(
            "construct at",
            *(hex(pc) for pc, a in self.direct.items() if a == self.call),
            f"-> {self.call:#x} setter={self.setter:#x}",
        )

    def saved_root(self):
        # The compiler can reuse the receiver register for BaseMut, with
        # later construction checks reloading ready's initial stack spill.
        op, args = self.code[self.first - 8]
        if op != "ldr" or not args.startswith(f"x{self.owner}, [sp, "):
            return None
        eq(self.code[self.first - 4], ("add", f"x0, x{self.owner}, #0x120"))
        offset = int(args.split("#")[1][:-1], 0)
        return self.root_spill(self.first - 8, offset)

    def hoisted_binding(self, got):
        # Some builds keep BINDING in a callee-saved register from before
        # this fragment, instead of reloading it for each Callable drop.
        bases = [
            int(m[1])
            for pc, (op, args) in self.code.items()
            if self.first <= pc < self.end and op == "ldr"
            if (m := re.fullmatch(r"x8, \[x(\d+), #0xb10\]", args))
        ]
        if len(set(bases)) != 1:
            return None
        reg = bases[0]
        eq((len(bases), 19 <= reg <= 28, reg != self.owner), (4, True, True))
        prefix = [
            ("adrp", f"x{reg}, #{got & ~0xFFF:#x}"),
            ("mov", f"w8, #{self.live:#x}"),
            ("ldr", f"x{reg}, [x{reg}, #{got & 0xFFF:#x}]"),
        ]
        (start, load), = [
            (p, p + gap)
            for gap in (8, 12)
            for p in range(self.ready, self.first - gap, 4)
            if self.code[p] == prefix[0] and self.code[p + gap] == prefix[2]
        ]
        self.loads_live = self.code[start + 4] == prefix[1]
        if load == start + 12:
            # x24 can hold self until the input store and be repurposed
            # for BINDING once x23 reloads self from the saved stack word.
            eq((self.owner, self.root_save), (23, None))
            if reg == 24:
                source, offset = 24, 0xA8
                eq(self.code[start + 8], ("add", "x20, sp, #0x1a0"))
            else:
                eq(reg, 26)
                source, offset = 28, 0x48
                eq(self.code[start + 8], ("ldr", "w25, [sp, #0x64]"))
            eq(self.code[start + 4], ("ldr", f"x23, [sp, #{offset:#x}]"))
            capture = self.ready + 0x28
            eq(self.code[capture], ("mov", f"x{source}, x0"))
            (save,) = [
                pc for pc in range(capture + 4, start, 4)
                if self.code[pc] == ("str", f"x{source}, [sp, #{offset:#x}]")
            ]
            check_preserved(self, capture + 4, save, source)
            self.stack_spills(save + 4, start + 4, (), [(offset, 8)], vector=reg == 26)
            check_preserved(self, start + 8, self.first, self.owner)
            eq(self.code[self.first - 24], ("add", "x0, x23, #0x120"))
            self.grid_root = capture, save
        elif not self.loads_live:
            op, args = self.code[start + 4]
            eq(op, "add")
            eq(re.fullmatch(r"x20, sp, #0x[0-9a-f]+", args) is not None, True)
            eq(reg != 20, True)
        if not self.loads_live:
            # The live byte address is formed at each Callable drop.
            for pc in range(self.first, self.end, 4):
                if self.code[pc] == ("ldr", f"x8, [x{reg}, #0xb10]"):
                    eq(self.code[pc - 16], prefix[1])
                    eq(self.code[pc - 12], ("add", f"x8, x{reg}, x8"))
        check_preserved(self, load + 4, self.end, reg)
        print(f"hoisted BINDING at {start:#x} via {got:#x} in x{reg}")
        return start, load + 4, reg

    def step(self, uc, pc, *_):
        if pc == self.weak:
            eq(self.get(0), NODE[0])
            self.log.append("weak")
        if pc == self.call:
            eq(self.token, None)
            self.constructing = True
        if pc == self.signal:
            eq(self.token, None)
            self.connect()
        if pc in self.handlers:
            self.called = pc
            self.caller = self.uc.reg_read(arm.UC_ARM64_REG_X30) - 4
        super().step(uc, pc)

    def thread(self):
        self.log.append("thread")

    def init(self):
        eq(self.get(0), self.root + self.tracker)
        self.log.append("init")

    def instance_id(self):
        eq(self.get(0), NODE[0])
        self.put(0, NODE[1])
        self.log.append("id")

    def root_cast(self):
        if self.spill:
            pair, dst = (self.get(0), self.get(1)), self.get(8)
        else:
            pair, dst = (self.get(1), self.get(2)), self.get(0)
        eq(pair, NODE)
        self.wr(dst, pack(0, *NODE, 0xBAC))
        self.log.append("root_cast")

    def create(self):
        i = len(self.slots)
        # Execute from_object_method for either Rust return convention.
        # The engine always sees a destination and two argument pointers.
        eq(self.constructing, True)
        eq(self.token, 700 + i)
        slot, args = self.get(0), self.get(1)
        expected = pack(*NODE, 0xBAC) if self.old else pack(*NODE)
        eq(self.rd(self.rq(args), len(expected)), expected)
        eq(self.rq(self.rq(args + 8)), self.token)
        eq(SP <= slot < SP + 0xFF0, True)
        eq(slot in self.slots, False)
        self.slots.append(slot)
        self.wr(slot, pack(1000 + i, 2000 + i))
        self.log.append(f"create{i}")

    def base(self):
        eq(self.get(1), self.root)
        eq(self.guard_at, None)
        self.guard_at = self.get(0)
        self.wr(self.guard_at + 24, pack(*NODE))
        self.log.append("base")

    def guard(self):
        eq(self.get(0), self.guard_at)
        self.guard_at = None
        self.log.append("release")

    def rtti(self):
        pair = {self.ncheck: NODE, self.tcheck: TREE, self.hcheck: HOLDER, self.lcheck: LABEL}[
            self.called
        ]
        eq(self.rd(self.get(0), 16), pack(*pair))
        n = self.get(2)
        eq(n in (5, 10), True)
        op = self.rd(self.get(1), n)
        eq(op, b"clone" if n == 5 else b"upcast_ref")
        self.log.append(
            op.decode()
            if pair == NODE
            else {TREE: "tree_check", HOLDER: "holder_check", LABEL: "label_check"}[pair]
        )

    def tree(self):
        eq(self.rd(self.get(0), 16), pack(*NODE))
        self.put(0, TREE[0])
        self.put(1, TREE[1])
        self.log.append("get_tree")

    def connect(self):
        i = len(self.links)
        eq(self.rd(self.get(0), 16), pack(*(HOLDER if i else TREE)))
        eq(self.get(3), self.slots[i])
        eq(self.rd(self.get(3), 16), pack(1000 + i, 2000 + i))
        method = METHODS[i] if i else b"on_" + METHODS[i]
        eq(self.get(2), len(method))
        eq(self.rd(self.get(1), len(method)), method)
        self.receiver = self.get(0)
        self.name = self.get(1), self.get(2)
        self.link = i
        self.token = 888 + i

    def name_arg(self):
        if self.constructing:
            i = len(self.slots)
            eq(self.token, None)
            eq(self.get(1), len(METHODS[i]))
            eq(self.rd(self.get(0), self.get(1)), METHODS[i])
            self.token = 700 + i
        else:
            eq((self.get(0), self.get(1)), self.name)
        self.wr(self.get(8), pack(0, self.token))

    def raw(self):
        eq(self.get(0), self.receiver)
        eq(self.rq(self.get(1)), 1)
        eq(self.rq(self.rq(self.get(1) + 8)), self.token)
        eq(self.get(2), self.slots[self.link])
        eq(self.get(3), int(self.deferred))
        if self.original:
            eq(self.caller, 0x36DCF8)
        self.links.append(self.get(3))
        self.log.append(f"link{self.link}")
        self.put(0, 0)

    def track(self):
        eq(self.get(0), self.receiver)
        eq(self.rq(self.get(1)), self.token)
        eq(self.get(2), self.slots[self.link])
        self.log.append("track")

    def name_drop(self):
        eq(self.rq(self.get(0)), self.token)
        self.token = None
        self.constructing = False
        self.log.append("release_name")

    def cast(self):
        eq((self.get(0), self.get(1)), NODE)
        self.wr(self.get(8), pack(int(self.failure == "cast"), *NODE))
        self.log.append("cast")

    def query(self):
        eq((self.get(0), self.get(1)), NODE)
        eq(self.get(3), 12)
        eq(self.rd(self.get(2), 12), b"VersionLabel")
        self.wr(self.get(8), pack(int(self.failure != "miss"), *LABEL))
        self.log.append("lookup")

    def new(self):
        eq((self.get(0), self.get(1)), (3, 1))
        self.buf = self.alloc(3)
        self.put(0, self.buf)
        self.log.append("alloc")

    def grow(self):
        eq(tuple(self.get(i) for i in range(4)), (self.buf, 3, 1, 8))
        eq(self.rd(self.buf, 3), b"2.0")
        prev = self.buf
        self.buf = self.alloc(8)
        self.wr(self.buf, self.rd(prev, 3))
        self.put(0, self.buf)
        self.log.append("grow")

    def copy(self):
        eq(self.get(2) in (3, 2), True)
        self.wr(self.get(0), self.rd(self.get(1), self.get(2)))

    def delete(self):
        eq(tuple(self.get(i) for i in range(3)), (self.buf, 8, 1))
        self.log.append("free")

    def text(self, p):
        eq(self.rd(p, 24), pack(8, self.buf, 6))
        eq(self.rd(self.buf, 6), b"2.0.60")

    def convert(self):
        self.text(self.get(0))
        self.put(0, 777)
        self.log.append("convert")

    def gdrop(self):
        eq(self.rq(self.get(0)), 777)
        self.log.append("gdrop")

    def set_text(self):
        eq(self.rd(self.get(0), 16), pack(*LABEL))
        if self.old:
            eq(self.rq(self.get(1)), 777)
        else:
            self.text(self.get(1))
        self.log.append("set")

    def drop(self):
        slot = self.get(0)
        i = self.slots.index(slot)
        eq(self.rd(slot, 16), pack(1000 + i, 2000 + i))
        self.log.append(f"drop{i}")

    def run_case(self, holder=True, failure=None):
        self.reset()
        self.handlers.update(self.stubs)
        self.slots = []
        self.links = []
        self.guard_at = self.token = None
        self.constructing = False
        self.failure = failure
        if self.grid_root:
            capture, save = self.grid_root
            self.put(0, self.root)
            self.execute(capture, capture + 4)
            self.execute(save, save + 4)
            self.put(self.owner, 0)
        if self.binding_load:
            start, end, reg = self.binding_load
            self.execute(start, end)
            eq(self.get(reg), self.binding)
            if self.loads_live:
                eq(self.get(8), self.live)
        if self.grid_root:
            self.put(0, 0)
            self.execute(self.first - 24, self.first - 20)
        else:
            self.put(0, self.root + self.tracker)
        if self.original:
            self.put(24, self.root)
            self.put(19, self.tracker)
        elif self.spill:
            self.put(22, self.root)
            self.put(21, self.root + 0x40)
            self.wq(SP + 0x60, self.root)
            self.put(23, SP + 0x140)
        elif self.grid_root:
            eq(self.get(self.owner), self.root)
        elif self.root_save:
            capture, save = self.root_save
            self.put(0, self.root)
            self.execute(capture, capture + 4)
            self.execute(save, save + 4)
            self.put(self.owner, 0)
            self.execute(self.first - 8, self.first)
            eq(self.get(self.owner), self.root)
        else:
            self.put(self.owner, self.root)
        self.wr(self.root + self.tracker + 8, pack(*NODE))
        self.wr(self.root + 0x40, pack(int(holder), *HOLDER))
        stop = self.stop_cast if failure == "cast" else self.stop_miss if failure == "miss" else self.end
        self.caller = self.first
        try:
            self.uc.emu_start(self.first, stop, count=3000)
        except Exception:
            print("pc", hex(self.uc.reg_read(arm.UC_ARM64_REG_PC)), "caller", hex(self.caller), self.log)
            raise
        eq(self.uc.reg_read(arm.UC_ARM64_REG_PC), stop)
        eq(self.uc.reg_read(arm.UC_ARM64_REG_SP), SP)
        expected = []
        for i in range(4):
            expected.extend(
                "init clone root_cast".split() if self.old else "init weak thread id".split()
            )
            expected.extend(["thread", f"create{i}", "release_name"])
            if i == 0:
                expected.extend(
                    "base upcast_ref get_tree tree_check link0 track release_name release".split()
                )
        if holder:
            for i in range(1, 4):
                expected.extend(["holder_check", f"link{i}", "track", "release_name"])
        expected.extend(["base", "clone"])
        if self.has_cast:
            expected.append("cast")
        if failure == "cast":
            fname, line, col = self.location(self.get(4))
            eq(self.get(1), 47)
            eq(self.rd(self.get(0), 47), b"Upcast failed. This is a bug; please report it.")
            eq(self.rd(self.get(2), 16), pack(*NODE))
            if fname.endswith("/godot-core/src/obj/gd.rs"):
                eq((line, col), (449, 14))
            else:
                eq(fname.endswith("/godot-core-0.5.5/src/obj/gd.rs"), True)
                eq((line, col), (431, 14))
        elif failure == "miss":
            expected.append("lookup")
            fname, line, col = self.location(self.get(0))
            eq(fname, "src/graphwar_root_node.rs")
            if self.original:
                eq((line, col), (1402, 132))
            elif self.spill:
                eq((line, col), (2549, 18))
            elif self.digest in (SW, IMMEDIATE):
                eq((line, col), (2565, 10))
            else:
                src = self.source.read_text().splitlines()
                eq("VersionLabel" in " ".join(src[line - 5 : line]), True)
                eq(col, src[line - 1].index("unwrap") + 1)
        else:
            expected.extend(["lookup", "release"])
            if self.old:
                expected.extend("alloc grow label_check convert set gdrop".split())
            else:
                expected.extend("label_check alloc grow set".split())
            expected.append("free")
            for i in reversed(range(4)):
                expected.extend(["thread", f"drop{i}"])
        eq(self.log, expected)
        eq(self.links, [int(self.deferred)] * (4 if holder else 1))
        if failure:
            print(f"blocked {failure} {line}:{col}")
        else:
            print(
                " ".join(self.log), "flags", self.links, "sp slots", *[hex(s - SP) for s in self.slots]
            )

    def check(self):
        self.run_case()
        self.run_case(holder=False)
        self.run_case(failure="miss")
        if self.has_cast:
            self.run_case(failure="cast")


def missing_grid_word(path, image):
    """Delete one spill, reload or tracker computation after decoding."""
    start, end, _ = image.binding_load
    for pc in (*image.grid_root, start + 4, end - 4, image.first - 24):
        vm = Tail(path, source=image.source)
        vm.wr(pc, struct.pack("<I", 0xD503201F))
        try:
            vm.run_case()
        except AssertionError as error:
            if pc == end - 4:
                page = int(vm.code[start][1].split("#")[1], 16)
                eq(error.args[0], (page, vm.binding))
            else:
                eq(error.args[0], (0, vm.root + (vm.tracker if pc == image.first - 24 else 0)))
            print(f"rejected missing saved-root or binding transfer at {pc:#x}")
        else:
            raise AssertionError(("accepted missing transfer", hex(pc)))


def negative():
    # Change one instruction in each new emulator only after verifying the
    # unmodified location. Require a failure at the intended boundary.
    for pc, old, replacement, why in (
        (0x47F6C0, 0xAA0003E1, 0xAA1303E1, "wrong ID"),
        (0x36DB40, 0xAA0203E1, 0x52800321, "short method"),
        (0x36DB88, 0xA9015FF5, 0xA90157F5, "wrong method pointer"),
        (0x39B8B0, 0x52800024, 0x52800004, "no deferred flag"),
        (0x36DCF4, 0x2A1503E3, 0x2A1F03E3, "flag dropped by wrapper"),
        (0x39B974, 0x52800242, 0x52800222, "short signal"),
        (0x39BA8C, 0x97FF9A3F, 0xD503201F, "missing RTTI"),
        (0x39BB0C, 0x528606C9, 0x528606E9, "wrong version"),
        (0x39BBD8, 0x910503E0, 0x910543E0, "wrong slot"),
    ):
        vm = Tail()
        eq(vm.rd(pc, 4), struct.pack("<I", old))
        vm.wr(pc, struct.pack("<I", replacement))
        try:
            vm.run_case()
        except AssertionError as e:
            actual, expected = e.args[0]
            if why == "wrong ID":
                eq((actual, expected), (pack(NODE[0], NODE[0]), pack(*NODE)))
            elif why == "short method":
                eq((actual, expected), (25, 26))
            elif why == "wrong method pointer":
                eq((actual, expected), (NODE[0], 700))
            elif why == "short signal":
                eq((actual, expected), (17, 18))
            elif why == "missing RTTI":
                eq(actual, [v for v in expected if v != "label_check"])
            elif why == "wrong version":
                eq((actual, expected), (b"2.0.70", b"2.0.60"))
            elif why == "wrong slot":
                eq(actual, expected[:-1] + ["drop1"])
            else:
                eq((actual, expected), (0, 1))
            print(f"rejected {pc:#x} {why}")
        else:
            raise AssertionError(f"accepted {why}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--immediate", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--source", type=Path, default=ROOT / "src/graphwar_root_node.rs")
    args = parser.parse_args()
    Tail().check()
    for p in args.player:
        vm = Tail(p, source=args.source)
        vm.check()
        if args.negative and vm.grid_root:
            missing_grid_word(p, vm)
    for p in args.immediate:
        Tail(p, source=args.source, immediate=True).check()
    for p in args.previous:
        Tail(p, previous=True).check()
    if args.negative:
        negative()


if __name__ == "__main__":
    main()
