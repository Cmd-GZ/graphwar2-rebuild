#!/usr/bin/env python3
"""Run independent fragments of Android GraphwarRootNode::ready.

Only the successful field stores and handoffs are connected within a fragment.
Godot RTTI/binding endpoints, allocations and the audio constructor are synthetic.
Use unstripped ARM64 ELFs. No device, network or project data files are used.
"""

import argparse
from hashlib import sha256
from pathlib import Path
import re
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_GRP_JUMP, CS_MODE_ARM
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, arm64_const as arm

from android_grid import REF, ROOT, ORIGINAL, check_preserved, eq, pack, symbols
from crossarch_emu import A64, STACK, STACK_SZ, elf_dynsyms


CASTS = [0x39A924, 0x39ABC8, 0x39AF0C, 0x39B038, 0x39B5B4, 0x39B624, 0x39B694, 0x39BA30]
PREVIOUS = "caa44560a5d22f9829196edf9d96804dced982bfd16a0584058452b4972efa2f"
SP = STACK + STACK_SZ - 0x1000
NODE = (0x1234, 0x5678)
INPUT = (0x1111, 0x2222, 0x3333)


def reg(n):
    return arm.UC_ARM64_REG_X0 + n


class Image(A64):
    def __init__(self, path=None, previous=False):
        super().__init__(path or REF)
        self.original = path is None
        self.previous = previous
        self.digest = sha256(self.data).hexdigest()
        if self.original or previous:
            eq(self.digest, ORIGINAL if self.original else PREVIOUS)
        if path:
            eq(struct.unpack_from("<HH", self.data, 16), (3, 183))
            eq(".note.android.ident" in self.secmap, True)
            exports = [s for s, _, sh, _, _ in elf_dynsyms(self.data, self.secmap) if sh]
            eq("gdext_rust_init" in exports, True)
        text = symbols(self)
        self.names = {p: name for p, _, name in text}
        ((self.ready, size),) = [
            (pc, n)
            for pc, n, name in text
            if "::GraphwarRootNode as " in name and name.endswith("::INode>::ready")
        ]
        ops = Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(self.rd(self.ready, size), self.ready)
        self.code = {pc: (op, arg) for pc, _, op, arg in ops}
        eq(len(self.code) * 4, size)
        self.bl = {pc: int(arg[1:], 16) for pc, (op, arg) in self.code.items() if op == "bl"}
        self.uc.hook_add(UC_HOOK_CODE, self.step)
        self.root, self.backend, self.loader = self.alloc(0x1800), self.alloc(96), self.alloc(32)
        self.node_reloads = {}
        self.reversed_sites = ()
        self.paired_audio = None
        self.handlers = {}
        self.source = ROOT / "src/graphwar_root_node.rs"
        print(self.digest, f"ready={self.ready:#x}")

    def calls(self, suffix):
        return [pc for pc, dst in self.bl.items() if self.names.get(dst, "").endswith(suffix)]

    def reset(self):
        self.wr(SP, bytes(0x1000))
        self.wr(self.root, bytes(0x1800))
        self.uc.reg_write(arm.UC_ARM64_REG_SP, SP)
        for n in range(29):
            self.put(n, 0)
        self.handlers.clear()
        self.log = []

    def get(self, n):
        return self.uc.reg_read(reg(n))

    def put(self, n, value):
        self.uc.reg_write(reg(n), value)

    def arg(self):
        n = self.get(2)
        eq(n in (4, 5), True)
        return self.rd(self.get(1), n)

    def step(self, uc, pc, *_):
        if pc in self.handlers:
            self.handlers[pc]()
            uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(arm.UC_ARM64_REG_X30))

    def execute(self, begin, end):
        self.uc.emu_start(begin, end, count=400)
        eq(self.uc.reg_read(arm.UC_ARM64_REG_PC), end)
        eq(self.uc.reg_read(arm.UC_ARM64_REG_SP), SP)

    def location(self, p):
        n = self.rq(p + 8)
        eq(0 < n < 512, True)
        return self.rd(self.rq(p), n).decode(), *struct.unpack("<II", self.rd(p + 16, 8))

    def stack_spills(self, start, end, stores, slots, *, vector=False):
        """Exclude other direct stores to saved words in a clipped fragment."""
        cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        cs.detail = True
        words = list(cs.disasm(self.rd(start, end - start), start))
        eq(len(words) * 4, end - start)
        widths = {"stp x": 16, "str x": 8, "str w": 4, "strb w": 1}
        if vector:
            widths["str q"] = 16
        for ins in words:
            eq(any(ins.reg_name(r) in ("sp", "wsp") for r in ins.regs_access()[1]), False)
            if ins.address in stores or not ins.mnemonic.startswith("st") or "[sp" not in ins.op_str:
                continue
            key = f"{ins.mnemonic} {ins.op_str[0]}"
            eq(key in widths, True)
            addr = ins.operands[-1].mem
            eq(addr.index, 0)
            for off, size in slots:
                eq(addr.disp + widths[key] <= off or addr.disp >= off + size, True)

    def node_spill(self, sites):
        """Trace the saved Node words used by the later holder casts."""
        first, fifth = sites[0], sites[4]
        setup = [self.code[p] for p in range(fifth - 24, fifth, 4)]
        if ("ldp", "x1, x0, [sp, #0x78]") in setup or self.code.get(first - 72) == (
            "stp", "x23, x28, [sp, #0xe0]"
        ):
            # The first word is already saved alongside self at the input
            # store. The second survives four casts before the adjacent spill.
            pair, high, low = first - 72, first + 56, sites[3] + 72
            eq(self.code[pair], ("stp", "x23, x28, [sp, #0xe0]"))
            eq(self.code[high], ("str", "x23, [sp, #0x80]"))
            eq(self.code[low], ("str", "x28, [sp, #0x78]"))
            check_preserved(self, pair + 4, high, 23)
            eq(self.code[pair + 8], ("cmp", "x28, #0"))
            check_preserved(self, pair + 4, pair + 8, 28)
            check_preserved(self, pair + 12, low, 28)
            reload = sites[1] - 60
            eq(self.code[reload], ("ldr", "x23, [sp, #0x80]"))
            check_preserved(self, reload + 4, sites[3], 23)
            for site in sites[:4]:
                eq(self.code[site - 12], ("mov", "x1, x28"))
                eq(self.code[site - 8], ("mov", "x0, x23"))
            (audio,) = self.calls("::GraphwarAudioControl>::new")
            eq(sites[6] < audio < sites[7], True)
            for pc in [s - 8 for s in sites[4:7]] + [audio - 12]:
                eq(self.code[pc], ("ldp", "x1, x0, [sp, #0x78]"))
            self.node_stores = pair, high, low
            self.stack_spills(pair, audio, self.node_stores, [(0x78, 16), (0xe0, 16)])
            self.reversed_sites = sites[4:7]
            self.paired_audio = audio
            return
        if ("ldp", "x1, x0, [sp, #0x98]") in setup or self.code.get(first - 76) == (
            "stp", "x19, x20, [sp, #0xe0]"
        ):
            # Node itself keeps the usual word order. Two independent saves
            # put its second word below its first for later paired reloads.
            seventh = sites[6]
            pair, low, high = first - 76, first + 56, first - 64
            eq(self.code[pair], ("stp", "x19, x20, [sp, #0xe0]"))
            eq(self.code[high], ("str", "x19, [sp, #0xa0]"))
            eq(self.code[low], ("str", "x20, [sp, #0x98]"))
            eq(self.code[first - 12], ("mov", "x1, x20"))
            eq(self.code[first - 8], ("mov", "x0, x19"))
            check_preserved(self, pair + 4, first - 8, 19)
            # Capstone also reports x20 as written by this CMP alias.
            check_preserved(self, pair + 4, pair + 8, 20)
            eq(self.code[pair + 8], ("cmp", "x20, #0"))
            check_preserved(self, pair + 12, low, 20)
            second = sites[1]
            eq(self.code[second - 56], ("ldr", "x20, [sp, #0x98]"))
            eq(self.code[second - 12], ("ldr", "x0, [sp, #0xa0]"))
            eq(self.code[second - 8], ("mov", "x1, x20"))
            for site in sites[2:4]:
                eq(self.code[site - 56], ("ldp", "x19, x20, [sp, #0x98]"))
                eq(self.code[site - 12], ("mov", "x1, x19"))
                eq(self.code[site - 8], ("mov", "x0, x20"))
            for site in sites[4:6]:
                eq(self.code[site - 8], ("ldp", "x1, x0, [sp, #0x98]"))
            eq(self.code[seventh - 12], ("ldp", "x20, x0, [sp, #0x98]"))
            eq(self.code[seventh - 8], ("mov", "x1, x20"))
            self.stack_spills(pair, seventh, (pair, high, low), [(0x98, 16), (0xe0, 16)])
            self.reversed_sites = sites[4:7]
            self.node_stores = pair, high, low
            return
        if ("ldr", "x19, [sp, #0x88]") in setup or ("ldr", "x1, [sp, #0x98]") in setup:
            # Split spills after the input lookup. The first word is reloaded
            # for IAP_holder and the second for GraphwarAdSwitch.
            sixth, seventh = sites[5:7]
            eq(self.code[first - 12], ("mov", "x1, x20"))
            eq(self.code[first - 8], ("mov", "x0, x21"))
            for slot, source in ((0x88, 21), (0x98, 20)):
                stores = [
                    p for p, (op, arg) in self.code.items()
                    if first < p < seventh and op == "str" and arg.endswith(f", [sp, #{slot:#x}]")
                ]
                eq(len(stores), 1)
                store = stores[0]
                eq(store < fifth - 16, True)
                eq(self.code[store], ("str", f"x{source}, [sp, #{slot:#x}]"))
                check_preserved(self, first + 4, store, source)
            for site in (fifth, sixth):
                eq(self.code[site - 12], ("ldr", "x1, [sp, #0x98]"))
                eq(self.code[site - 8], ("mov", "x0, x19"))
            eq(self.code[seventh - 12], ("mov", "x0, x19"))
            eq(self.code[seventh - 8], ("mov", "x1, x20"))
            check_preserved(self, fifth - 12, seventh - 8, 19)
            self.node_reloads = {fifth: (19, 0x88, 0), seventh: (20, 0x98, 1)}
            for site, (reg, slot, _) in self.node_reloads.items():
                eq(self.code[site - 16], ("ldr", f"x{reg}, [sp, #{slot:#x}]"))
            return
        reload = ("ldr", "x20, [sp, #0x30]")
        move = ("mov", "x0, x20")
        if reload not in setup and move not in setup:
            return
        eq(setup.count(reload), 1)
        eq(setup.count(move), 1)
        eq(setup.index(reload) < setup.index(move), True)
        # x20 is the reload destination, not necessarily the source.
        (pair,) = [
            m.groups()
            for q, (op, arg) in self.code.items()
            if q < first and op == "stp"
            and (m := re.fullmatch(r"(x20|x21), (x26|x28), \[sp, #0x60\]", arg))
        ]
        for site in sites[:4]:
            eq(self.code[site - 12], ("mov", f"x1, {pair[1]}"))
            eq(self.code[site - 8], ("mov", f"x0, {pair[0]}"))
        stores = [
            arg for q, (op, arg) in self.code.items()
            if first < q < fifth and op == "str" and arg.endswith(", [sp, #0x30]")
        ]
        eq(stores, [f"{pair[0]}, [sp, #0x30]"])

    def handles(self, begin, end, clone=True):
        # Supply one synthetic live pair to the clone check and to the
        # register or spill sources from which ready passes an owned value.
        parts = []
        paired = end in self.reversed_sites or end == self.paired_audio
        if paired:
            # The audio slice can use x23 for self. Preserve the live
            # inputs around the isolated execution of the earlier stores.
            a, b, offset = (23, 28, 0x78) if self.paired_audio else (19, 20, 0x98)
            saved = (self.get(a), self.get(b)) if end == self.paired_audio else (0, 0)
            self.put(a, NODE[0])
            self.put(b, NODE[1])
            for pc in self.node_stores:
                self.execute(pc, pc + 4)
            self.put(a, saved[0])
            self.put(b, saved[1])
            eq(self.rd(SP + offset, 16), pack(NODE[1], NODE[0]))
        for p in range(begin, end, 4):
            op, arg = self.code[p]
            if op == "mov" and (m := re.fullmatch(r"x([01]), x(\d+)", arg)):
                index = int(m[1])
                source = int(m[2])
                reload = self.node_reloads.get(end)
                if paired:
                    eq(self.paired_audio, None)
                    eq((end, index, source), (self.reversed_sites[2], 1, 20))
                elif reload and index == reload[2]:
                    eq(source, reload[0])
                    self.wq(SP + reload[1], NODE[index])
                elif source == 20 and ("ldr", "x20, [sp, #0x30]") in (
                    self.code[q] for q in range(begin, p, 4)
                ):
                    eq(index, 0)
                    self.wq(SP + 0x30, NODE[index])
                else:
                    self.put(source, NODE[index])
                parts.append(index)
            if op == "ldr" and (m := re.fullmatch(r"x([01]), \[sp, #(0x[0-9a-f]+)\]", arg)):
                index = int(m[1])
                self.wq(SP + int(m[2], 16), NODE[index])
                parts.append(index)
            if op == "ldp" and paired:
                split = self.paired_audio is None and end == self.reversed_sites[2]
                parts.extend((0,) if split else (0, 1))
            if op == "ldp" and (m := re.fullmatch(r"x0, x1, \[sp, #(0x[0-9a-f]+)\]", arg)):
                # The paired reload must use the spill of the first cast's two registers.
                source = f"x20, x19, [sp, #{m[1]}]"
                eq(("stp", source) in (self.code[q] for q in range(self.ready, begin, 4)), True)
                self.wr(SP + int(m[1], 16), pack(*NODE))
                parts.extend((0, 1))
            if op == "add" and arg.startswith("x0, ") and clone:
                if arg == "x0, x21, #0x18":
                    self.put(21, SP + 0x180)
                    ptr = SP + 0x198
                else:
                    eq(arg.startswith("x0, sp, #"), True)
                    ptr = SP + int(arg.split("#")[1], 16)
                if paired:
                    eq(ptr, SP + 0xe0)
                    eq(self.rd(ptr, 16), pack(*NODE))
                else:
                    self.wr(ptr, pack(*NODE))
        eq(sorted(parts), [0, 1])

    def root_lookup(self, resume, query):
        """Follow Node -> SceneTree -> Window -> Node before the recursive query."""
        tree, window, root = (0x20, 0x21), (0x30, 0x31), (0x40, 0x41)
        sequence = []

        def rtti(pair):
            eq(self.rd(self.get(0), 16), pack(*pair))
            eq(self.get(2), 10)
            eq(self.rd(self.get(1), 10), b"upcast_ref")
            sequence.append("rtti")

        def get_tree():
            eq(self.rd(self.get(0), 16), pack(*NODE))
            self.put(0, tree[0])
            self.put(1, tree[1])
            sequence.append("tree")

        def get_root():
            eq(self.rd(self.get(0), 16), pack(*tree))
            self.wr(self.get(8), pack(1, *window))
            sequence.append("window")

        def upcast():
            eq((self.get(0), self.get(1)), window)
            self.wr(self.get(8), pack(0, *root))
            sequence.append("root")

        calls = [dst for pc, dst in self.bl.items() if resume <= pc < query]
        node_check, tree_get, tree_check, root_get, cast = calls
        eq(node_check, self.node_rtti)
        eq(self.names[tree_get].endswith("::Node>::get_tree"), True)
        eq(self.names[tree_check].endswith("::SceneTree>>::check_rtti"), True)
        eq(self.names[root_get].endswith("::SceneTree>::get_root"), True)
        eq(self.names[cast].endswith(
            "::Window>>::owned_cast::<godot_core::gen::classes::node::re_export::Node>"
        ), True)
        self.handlers.update({
            node_check: lambda: rtti(NODE),
            tree_get: get_tree,
            tree_check: lambda: rtti(tree),
            root_get: get_root,
            cast: upcast,
        })
        self.execute(resume, query)
        eq(sequence, ["rtti", "tree", "rtti", "window", "root"])
        eq((self.get(1), self.get(2)), root)

    def check_name_slot(self, code, start, name):
        # Execute the frame setup and the local stores between get_name and
        # Display::fmt. The second argument of fmt points at the output String.
        calls = [
            (pc, self.names.get(int(arg[1:], 0), ""))
            for pc, (op, arg) in code.items() if pc < start and op == "bl"
        ]
        (getter, first), (fmt, second) = calls[-2:]
        eq(first.endswith("::Node>::get_name"), True)
        eq(second.endswith("::StringName as core::fmt::Display>::fmt"), True)
        eq((start - fmt, code[fmt + 4][0]), (16, "cbnz"))
        eq((code[start - 8][0], code[start - 4][0]), ("ldp", "ldur"))
        saved, stack = self.uc.context_save(), self.rd(SP, 0x1000)
        try:
            self.wr(SP, b"\xcc" * 0x1000)
            for n in range(29):
                self.put(n, 0)
            self.uc.reg_write(arm.UC_ARM64_REG_SP, SP)
            # Only materialize the frame pointer and the preserved local
            # address / empty string sentinel. Do not enter Godot's iterator.
            for pc, (op, arg) in code.items():
                if pc >= getter:
                    break
                if ((op == "add" and arg.startswith("x29, sp, "))
                    or (op == "sub" and ", x29, " in arg)
                    or (op == "mov" and arg.endswith(", #1"))):
                    self.execute(pc, pc + 4)
            fp = self.uc.reg_read(arm.UC_ARM64_REG_FP)
            eq(SP < fp < SP + 0x1000, True)
            self.put(0, 0x55112233)
            self.execute(getter + 4, fmt)
            eq(self.rq(self.get(0)), 0x55112233)
            slot = self.rq(self.get(1))
            eq(SP + 8 <= slot <= fp - 24 and slot % 8 == 0, True)
            eq(self.rd(slot, 24), pack(0, 1, 0))

            text = self.alloc(len(name) + 9)
            self.wr(text, name)
            data = len(name) + 9, text, len(name)

            def readback(offset):
                self.wr(slot - 8, b"\xcc" * 40)
                self.wr(slot + offset, pack(*data))
                self.put(0, 0)
                self.execute(fmt + 4, start)
                return self.get(1), self.get(0), self.get(8)

            eq(readback(0), data)
            for shift in (-8, 8):
                eq(readback(shift) == data, False)
            print(f"  {name.decode()} fmt string fp-{fp - slot:#x}, rejected both slot shifts")
        finally:
            self.wr(SP, stack)
            self.uc.context_restore(saved)

    def folded_name(self, target, name):
        # The formatted name is loaded as (data, len). The length mismatch
        # and byte mismatch must both fall through to the recursive search.
        ops = Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(self.rd(target, 404), target)
        code = {pc: (op, arg) for pc, _, op, arg in ops}
        (start,) = [pc for pc, ins in code.items() if ins == ("cmp", f"x8, #{len(name):#x}")]
        self.check_name_slot(code, start, name)
        eq(code[start + 4][0], "b.ne")
        miss = int(code[start + 4][1][1:], 0)
        eq(code[miss - 4][0], "b.eq")
        match = int(code[miss - 4][1][1:], 0)
        eq(start + 4 < miss < match, True)
        eq(code[miss + 48], ("bl", f"#{target:#x}"))
        return start, match, miss

    def query(self, site, resume, name):
        # In the reference four recursive instances fold the name into their
        # comparison. Verify the inlined predicate separately from the caller.
        query = next(
            p
            for p, dst in self.bl.items()
            if p > site
            and "GraphwarNodes" in self.names.get(dst, "")
            and "::get_node_by_name" in self.names[dst]
        )
        if not self.original and query == site + 0x84:
            # Large frames use two LDRs for the node pair beyond LDP's reach.
            eq(name in (b"GraphwarFunctionInput", b"GraphwarPlane", b"GraphwarAdSwitch"), True)
            reg, args = self.code[query - 12]
            eq(reg, "ldr")
            match = re.fullmatch(r"x1, \[sp, #(0x[0-9a-f]+)\]", args)
            eq(match is not None, True)
            offset = int(match[1], 16)
            eq(offset > 0x1F8 and offset % 8 == 0, True)
            eq(self.code[query - 8], ("ldr", f"x2, [sp, #{offset + 8:#x}]"))
            eq(self.code[query - 4][1].startswith("x0, sp, #"), True)
        else:
            eq(site < query <= site + 0x80, True)
        literals = {
            0x3A2C6C: (0x3A2D74, 0x3A2E08, 0x3A2DC4),
            0x3A35E0: (0x3A36E8, 0x3A3768, 0x3A3724),
            0x3A38FC: (0x3A3A04, 0x3A3A78, 0x3A3A34),
            0x3A4E90: (0x3A4F98, 0x3A5014, 0x3A4FD0),
        }
        target = self.bl[query]
        predicate = literals.get(target) if self.original else None
        if not self.original and self.code[query - 4][1].startswith("x0, sp, #"):
            eq("::get_node_by_name_rec::<" in self.names[target], True)
            if name == b"PlayScreen":
                self.execute(resume, query)
                eq((self.get(1), self.get(2)), NODE)
            else:
                eq(name in (b"GraphwarFunctionInput", b"GraphwarPlane", b"GraphwarAdSwitch"), True)
                self.root_lookup(resume, query)
            predicate = self.folded_name(target, name)
        if predicate:
            begin, match, miss = predicate
            text = self.alloc(len(name))
            for i in range(-2, len(name)):
                b = bytearray(name)
                if i >= 0:
                    b[i] ^= 1
                self.wr(text, b)
                self.put(0, text)
                self.put(8, len(b) + int(i == -2))
                self.execute(begin, match if i == -1 else miss)
        else:
            self.execute(resume, query)
            eq((self.get(0), self.get(1)), NODE)
            eq(self.get(3), len(name))
            eq(self.rd(self.get(2), len(name)), name)
        return query

    def casts(self):
        # The original Rust symbol does not encode the generic parameters.
        if self.original:
            cast = 0x47D970
            eq(self.names[cast].endswith("::Gd<T>::owned_cast"), True)
        else:
            (cast,) = [
                pc
                for pc, n in self.names.items()
                if n.endswith("::Node>>::owned_cast::<godot_core::gen::classes::node::re_export::Node>")
            ]
        pc = cast + 0x3C

        def branch(at, suffix):
            (op,) = struct.unpack("<I", self.rd(at, 4))
            eq(op >> 26, 0b100101)
            dst = at + ((op & 0x3FFFFFF) - ((op & 0x2000000) << 1)) * 4
            eq(self.names[dst].endswith(suffix), True)
            return dst

        rtti = branch(pc, "::check_rtti")
        class_id = branch(pc + 4, "::Node as godot_core::obj::traits::GodotClass>::class_id")
        dynamic = branch(pc + 16, "::is_dynamic_class")
        eq(
            branch(rtti + 0x20, "::Node as godot_core::obj::traits::GodotClass>::class_id"),
            class_id,
        )
        self.node_rtti = rtti
        print(
            f"Node -> Node {cast:#x}, RTTI {rtti:#x}, class id {class_id:#x}, is_dynamic_class {dynamic:#x}"
        )
        sites = [at for at, dst in self.bl.items() if dst == cast]
        if self.original:
            eq(sites, CASTS)
        eq(len(sites), 0 if self.previous else 8)
        if sites:
            self.node_spill(sites)
        (panic,) = [p for p, n in self.names.items() if n == "core::result::unwrap_failed"]

        def check():
            eq(self.rd(self.get(0), 16), pack(*NODE))
            self.log.append(self.arg().decode())

        def isa():
            eq(self.rd(self.get(0), 16), pack(*NODE))
            eq(self.get(1), 107)
            self.log.append("class")
            self.put(0, ok)

        labels = b"GraphwarFunctionInput GraphwarPlane PlayScreen ScreensControl IAP_holder Ad_holder GraphwarAdSwitch VersionLabel".split()
        for site, label in zip(sites, [] if self.previous else labels, strict=True):
            (check_at,) = [p for p, dst in self.bl.items() if site - 36 <= p < site and dst == rtti]
            clone = max(
                a
                for a, (op, arg) in self.code.items()
                if check_at - 24 <= a < check_at and op == "adrp" and arg.startswith("x1, ")
            )

            ret = next(
                arg
                for p, (op, arg) in reversed(self.code.items())
                if site - 20 <= p < site and op == "add" and arg.startswith("x8, sp, #")
            )
            dest = SP + int(ret.split("#")[1], 0)
            branch_pc = next(
                p for p in range(site + 4, site + 16, 4) if self.code[p][0] in ("b.eq", "tbnz", "cbnz")
            )
            for ok in (0, 1):
                self.reset()
                self.handles(clone, site)
                self.handlers.update({rtti: check, class_id: lambda: self.put(0, 107), dynamic: isa})
                self.execute(clone, site)
                eq((self.get(0), self.get(1)), NODE)
                self.execute(site, branch_pc + 4 if ok else panic)
                eq(self.log, ["clone", "cast", "class"])
                if ok:
                    eq(self.rd(dest, 24), pack(0, *NODE))
                    query = self.query(site, branch_pc + 4, label)
                else:
                    eq(self.get(1), 47)
                    eq(self.rd(self.get(0), 47), b"Upcast failed. This is a bug; please report it.")
                    eq(self.rd(self.get(2), 16), pack(*NODE))
                    name, line, col = self.location(self.get(4))
                    if self.original or name.endswith("godot-core/src/obj/gd.rs"):
                        eq(name.endswith("godot-core/src/obj/gd.rs"), True)
                        eq((line, col), (449, 14))
                    else:
                        eq(name.endswith("godot-core-0.5.5/src/obj/gd.rs"), True)
                        eq((line, col), (431, 14))
            print(
                f"{label.decode()} check={check_at:#x} cast={site:#x}->{cast:#x} query={query:#x} failed={line}:{col}"
            )

    def root_spill(self, reload_at, offset):
        """Track ready's self argument from entry to a later reload."""
        eq(0 < offset < 0x1000 and offset % 8 == 0, True)
        # ready may save self through a different register than the later reload.
        (capture, source), = [
            (pc, reg)
            for pc in range(self.ready, min(self.bl), 4)
            for reg in range(19, 29)
            if self.code[pc] == ("mov", f"x{reg}, x0")
        ]
        (save,) = [
            pc for pc in range(capture + 4, reload_at, 4)
            if self.code[pc] == ("str", f"x{source}, [sp, #{offset:#x}]")
        ]
        check_preserved(self, capture + 4, save, source)
        cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        cs.detail = True
        for ins in cs.disasm(self.rd(self.ready, reload_at - self.ready), self.ready):
            writes = {ins.reg_name(r) for r in ins.regs_access()[1]}
            if ins.address < save:
                eq(ins.group(CS_GRP_JUMP) and ins.mnemonic != "bl", False)
            if ins.address < capture:
                eq(writes.isdisjoint({"w0", "x0"}), True)
                continue
            eq("sp" in writes, False)
            # Exclude direct overlapping stack stores up to the first reload.
            if ins.address <= save or not ins.mnemonic.startswith("st") or "[sp" not in ins.op_str:
                continue
            form = f"{ins.mnemonic} {ins.op_str[0]}"
            width = {"stp x": 16, "str x": 8, "str w": 4, "strb w": 1}[form]
            loc = ins.operands[-1].mem
            eq(loc.index, 0)
            eq(loc.disp + width <= offset or loc.disp >= offset + 8, True)
        print(f"saved root x{source} from {capture:#x} at {save:#x}, sp+{offset:#x} reload={reload_at:#x}")
        return capture, save

    def input(self):
        first, second = self.calls("::bind_mut")[:2]
        eq(self.bl[first], self.bl[second])
        start, owner = next(
            (p, int(hit[1]))
            for p, (op, arg) in self.code.items()
            if first - 160 <= p < first
            and op == "stp"
            and (hit := re.fullmatch(r"q0, q1, \[x(\d+)\]", arg))
        )
        # The destination of the input store and the two backend users
        # can reload the root into three registers from one stack slot.
        reload_at = start - 4
        if self.paired_audio:
            eq((owner, self.code[start - 8]), (24, ("str", "x24, [sp, #0xa8]")))
            eq(self.code[start - 4], ("str", "x23, [sp, #0x80]"))
            capture = self.ready + 0x28
            eq(self.code[capture], ("mov", "x24, x0"))
            check_preserved(self, capture + 4, start, 24)
        elif self.node_reloads:
            # ready saves both Node words between the root reload and the input store.
            eq(self.code[start - 8], ("str", "x20, [sp, #0x98]"))
            eq(self.code[start - 4], ("str", "x21, [sp, #0x88]"))
            reload_at -= 8
        elif self.reversed_sites:
            eq(self.code[start - 4], ("str", "x20, [sp, #0x98]"))
            reload_at -= 4
        op, arg = self.code[reload_at]
        spill = op == "ldr" and re.fullmatch(rf"x{owner}, \[sp, #(0x[0-9a-f]+)\]", arg)
        if self.paired_audio:
            eq(bool(spill), False)
        elif self.node_reloads or self.reversed_sites:
            eq(bool(spill), True)
        if spill:
            slot = f"[sp, #{spill[1]}]"
            capture, save = self.root_spill(reload_at, int(spill[1], 16))
            eq(self.code[start + 12], ("ldr", f"x19, {slot}"))
            owner = 19
        (offset,) = {
            int(hit[1], 16)
            for p, (op, arg) in self.code.items()
            if start <= p < first
            and op == "ldr"
            and (hit := re.fullmatch(rf"x\d+, \[x{owner}, #(0x1668|0x168)\]", arg))
        }
        (rtti,) = (
            {self.bl[p] for p in self.calls("::check_rtti") if first - 128 <= p < first}
            if not self.previous
            else (None,)
        )
        bind = self.bl[first]
        if self.original:
            eq((first, second, bind, rtti), (0x39AA38, 0x39AAF8, 0x3865E8, 0x383F20))
            eq(
                self.rd(bind + 0x28, 4),
                struct.pack("<I", 0x94000000 | (((rtti - bind - 0x28) // 4) & 0x3FFFFFF)),
            )
            eq(
                self.names[0x8B40C8].endswith(
                    "::GraphwarFunctionInput as godot_core::obj::traits::GodotClass>::class_id::CLASS_ID"
                ),
                True,
            )
            self.reset()
            self.execute(rtti + 20, rtti + 28)
            eq(self.get(8), 0x8B40C8)
        else:
            eq(self.names[bind].endswith("::GraphwarFunctionInput>>::bind_mut"), True)
            if rtti:
                eq(self.names[rtti].endswith("::GraphwarFunctionInput>>::check_rtti"), True)
        self.reset()
        state, obj = self.alloc(64), self.alloc(192)
        if self.paired_audio:
            self.put(0, self.root)
            self.execute(capture, capture + 4)
            self.put(23, NODE[0])
        elif spill:
            self.put(0, self.root)
            self.execute(capture, capture + 4)
            self.execute(save, save + 4)
            eq(self.rq(SP + int(spill[1], 16)), self.root)
        else:
            self.put(owner, self.root)
        self.wq(self.root + offset, self.backend)
        self.wq(self.backend, 3)
        start, slot = next(
            (p, int(hit[1], 16))
            for p, (op, arg) in self.code.items()
            if start - 24 <= p < start
            and op in ("ldp", "ldur", "ldr")
            and (hit := re.fullmatch(r"q0, (?:q1, )?\[sp, #(0x[0-9a-f]+)\]", arg))
        )
        self.wr(SP + slot, pack(1, *INPUT))

        def clone():
            eq(self.get(0), self.root + 8)
            eq(self.arg(), b"clone")
            self.log.append("clone")

        slots = []

        def borrow():
            address = self.get(0)
            eq(self.rd(address, 24), pack(*INPUT))
            eq(self.rq(self.backend), 4 + len(slots))
            slots.append(address)
            self.wr(self.get(8), pack(state, obj, 0))
            self.log.append("bind")

        def allocate():
            eq((self.get(0), self.get(1)), (8, 8))
            self.put(0, self.alloc(8))

        def release():
            eq(self.get(0), state + 16)
            self.wq(self.get(8), 3 if self.original else -1)
            self.log.append("release")

        def one(suffix):
            (target,) = {self.bl[p] for p in self.calls(suffix) if start < p < second}
            return target

        if rtti:
            self.handlers[rtti] = clone
        self.handlers.update(
            {
                bind: borrow,
                one("::decrement_mut"): release,
                one("::__rust_alloc"): allocate,
                one("::__rust_no_alloc_shim_is_unstable_v2"): lambda: None,
            }
        )
        self.execute(start, second + 4)
        if self.paired_audio:
            eq((self.rq(SP + 0xa8), self.rq(SP + 0x80)), (self.root, NODE[0]))
        eq(self.log, ([] if self.previous else ["clone"]) + ["bind", "release", "bind"])
        eq(self.rd(self.root, 32), pack(1, *INPUT))
        eq(self.rq(self.rq(obj + 0x58)), self.backend)
        eq(slots[0], slots[1])
        if self.previous:
            eq(slots[0], self.root + 8)
        else:
            eq(SP <= slots[0] < SP + 4096 - 24, True)
        print(
            f"bind={first:#x}/{second:#x}->{bind:#x}",
            self.log,
            f"offset={slots[0] - (self.root if self.previous else SP):#x}",
        )

    def audio(self):
        (site,) = [
            pc
            for pc, dst in self.bl.items()
            if self.names.get(dst, "").endswith(
                ("::GraphwarAudioControl::new", "::GraphwarAudioControl>::new")
            )
        ]
        ((begin, owner, off),) = [
            (p, int(match[1]), int(match[2], 16))
            for p, (op, arg) in self.code.items()
            if site - 160 <= p < site
            and op == "ldr"
            and (match := re.fullmatch(r"x\d+, \[x(\d+), #(0x1668|0x168)\]", arg))
        ]
        (panic,) = [p for p, n in self.names.items() if n == "core::cell::panic_already_borrowed"]
        (last,) = [
            p
            for p, (op, arg) in self.code.items()
            if site < p <= site + 24 and op == "str" and arg.endswith(", #0x10]")
        ]
        if self.original:
            eq((begin, site, self.bl[site], last), (0x39B728, 0x39B798, 0x4C4964, 0x39B7A8))

        if self.paired_audio:
            eq(site, self.paired_audio)
            eq(self.code[site - 48], ("tbz", f"w8, #0, #{site - 32:#x}"))
        elif self.reversed_sites:
            # x20 carries the second word from the switch cast along the live branch.
            eq(self.code[site - 52], ("tbz", f"w8, #0, #{site - 36:#x}"))
            check_preserved(self, self.reversed_sites[-1] - 8, site - 52, 20)
            check_preserved(self, site - 36, site - 8, 20)
            eq(self.code[site - 16], ("ldr", "x0, [sp, #0xa0]"))
            eq(self.code[site - 8], ("mov", "x1, x20"))

        def observe(uc, _access, addr, n, value, _):
            if addr in (self.backend + 16, self.loader):
                eq(n, 8)
                writes.append(uc.reg_read(arm.UC_ARM64_REG_PC))
                self.log.append(
                    ("borrow" if addr == self.backend + 16 else "loader", value & (2**64 - 1))
                )

        def clone():
            eq(self.arg(), b"clone")
            eq(self.rd(self.get(0), 16), pack(*NODE))
            self.log.append("clone")

        def ctor():
            eq(tuple(map(self.get, range(4))), (*NODE, self.backend + 24, self.loader))
            self.log.append("audio")
            self.put(0, self.alloc(128))

        hook = self.uc.hook_add(UC_HOOK_MEM_WRITE, observe)
        try:
            for busy in (1, 0):
                self.reset()
                self.put(8, SP + 0x120)
                self.put(owner, self.root)
                self.handles(begin, site, not self.previous)
                self.wq(self.root + off, self.backend)
                self.wq(self.root + off + 56, self.loader)
                self.wq(self.backend + 16, busy)
                self.wq(self.loader, 4)
                self.handlers.update({self.node_rtti: clone, self.bl[site]: ctor})
                writes = []
                self.execute(begin, panic if busy else last + 4)
                if busy:
                    eq(self.log, [])
                    file, line, col = self.location(self.get(0))
                    eq(file, "src/graphwar_root_node.rs")
                    if self.original:
                        eq((line, col), (1378, 44))
                    elif self.previous:
                        eq((line, col), (1997, 31))
                    else:
                        src = self.source.read_text().splitlines()[line - 1]
                        eq(src.strip(), "let mut backend = self.backend.borrow_mut();")
                        eq(col, src.index("borrow_mut") + 1)
                else:
                    eq(
                        self.log,
                        [("borrow", 2**64 - 1), ("loader", 5)]
                        + ([] if self.previous else ["clone"])
                        + ["audio", ("borrow", 0)],
                    )
                    print(
                        f"audio={site:#x}->{self.bl[site]:#x} busy={line}:{col}",
                        "writes",
                        *(hex(p) for p in writes),
                        self.log,
                    )
        finally:
            self.uc.hook_del(hook)


def missing_node_word(path, image):
    """Require actual stores and loads, even if the decoded listing still contains them."""
    pair, high, low = image.node_stores
    fifth, sixth, seventh = image.reversed_sites
    last = image.paired_audio - 12 if image.paired_audio else seventh - 12
    for pc in (pair, high, low, fifth - 8, sixth - 8, seventh - 8, last):
        vm = Image(path)
        vm.source = image.source
        vm.wr(pc, struct.pack("<I", 0xD503201F))
        try:
            vm.casts()
            if image.paired_audio and pc == last:
                vm.audio()
        except AssertionError as error:
            actual, expected = error.args[0]
            wanted = pack(*NODE) if pc == pair else pack(NODE[1], NODE[0]) if pc in (high, low) else NODE
            if image.paired_audio and pc == last:
                wanted = (*NODE, vm.backend + 24, vm.loader)
            eq(expected, wanted)
            eq(actual == expected, False)
            print(f"rejected missing Node transfer at {pc:#x}")
        else:
            raise AssertionError(("accepted missing Node transfer", hex(pc)))


def negative():
    # Patch guest memory only, in a fresh emulator per case.
    for pc, action in [
        (0x39A914, Image.casts),
        (0x39A9F0, Image.input),
        (0x39B784, Image.audio),
    ]:
        image = Image()
        image.node_rtti = 0x382E58
        eq(image.bl[pc], 0x383F20 if action == Image.input else image.node_rtti)
        image.wr(pc, struct.pack("<I", 0xD503201F))
        try:
            action(image)
        except AssertionError as e:
            actual, expected = e.args[0]
            eq(
                ["clone"] + actual if action != Image.audio else actual[:2] + ["clone"] + actual[2:],
                expected,
            )
            print(f"rejected missing clone at {pc:#x}")
        else:
            raise AssertionError(("accepted missing clone", hex(pc)))


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument("--source", type=Path, default=ROOT / "src/graphwar_root_node.rs")
    p.add_argument("--previous", type=Path, help="optional 7d5eee14 caa44560 counterexample")
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    items = [(None, False)] + [(f, False) for f in args.player]
    if args.previous:
        items.append((args.previous, True))
    for path, previous in items:
        image = Image(path, previous)
        image.source = args.source
        image.casts()
        image.input()
        image.audio()
        if args.negative and image.reversed_sites:
            missing_node_word(path, image)
    if args.negative:
        negative()


if __name__ == "__main__":
    main()
