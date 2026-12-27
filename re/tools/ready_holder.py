#!/usr/bin/env python3
"""Linux root.ready immediately before Ad_holder until the audio constructor.

Use the supplied unmodified image. Simulate Godot tree/RTTI and engine calls.
Exercise only a synthetic tree and borrowed state, not scripts or real services.
"""

import argparse
from pathlib import Path

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_MEM, X86_OP_IMM, X86_REG_RIP

from linux_oracle import REPO_ROOT
from node_query_pair import Tree, Panic
from player_machine import SP, IP, DI, SI, DX, CX, R8
from screen_lifetime import BX, R12, R13, R14, R15
from ready_copies import cast_location, ready_root_spill
from replay_owner import words, eq


class Exit(Exception):
    pass


S = "GraphwarAdSwitch"
H = "Ad_holder"
KIDS = {1: (2, 4, 6), 2: (3,), 6: (7, 8), 8: (10,)}
NAMES = {2: S, 3: S, 4: H, 6: "Root", 7: H, 8: H, 10: S}
CASES = (
    "normal",
    "fallback",
    "no-holder",
    "no-switch",
    "no-either",
    "wrong-names",
    "window",
    "detached",
    "cast-holder",
    "cast-switch",
    "busy",
)
MASK = 2**64 - 1


class Proof(Tree):
    def lookup_sites(self, path):
        return {}, {}, {}

    def __init__(self, path=None, *, previous=False, source=None):
        super().__init__(path, source=source.with_name("graphwar_nodes.rs") if source else None)
        self.previous = previous
        self.gd_file, self.gd_line = cast_location(path)
        if self.original:
            self.switch_position = 1375, 111
            self.clones = (0x3A4182, 0x3A4215, 0x3A4386)
        elif previous:
            self.switch_position = 2530, 18
        else:
            text = source.read_text().splitlines()
            (start,) = [
                j
                for j, line in enumerate(text)
                if "GraphwarNodes::get_node_by_name::<GraphwarAdSwitch>(" in line
            ]
            (self.switch_position,) = [
                (j + 1, text[j].index("unwrap()") + 1)
                for j in range(start, start + 7)
                if text[j].strip() == ".unwrap(),"
            ]
        self.r = self.alloc(0x1800)
        self.b, self.t = self.alloc(0x200), self.alloc(0x80)
        if self.original:
            eq(self.rq(0x9BAC98), 0x3C2530)
            eq(self.rq(0x9BA678), 0x925430)
            eq(self.rq(0x9BA688), 0x8AA900)
            self.start = 0x3A4160
            self.backend, self.loader = 0x1668, 0x16A0
            self.control, self.switch = 0x3ACB00, 0x3AE320
            self.audio, self.busy = 0x4BF550, 0x3A4BCD
            self.hook(self.rq(0x9BA870), self.unwrap)
            self.hook(self.rq(0x9BA678), self.expect)
            self.hook(0x4066C0, self.rtti_check)
        else:
            self.control = self.pick(
                "::get_node_by_name_rec::<godot_core::gen::classes::control::re_export::Control>"
            )
            self.switch = self.pick(
                "::get_node_by_name_rec::<gw2_rebuild::graphwar_ad_switch::GraphwarAdSwitch>"
            )
            self.audio = self.pick("::GraphwarAudioControl>::new")
            self.hook("core::option::unwrap_failed", self.unwrap)
            self.hook("core::result::unwrap_failed", self.expect)
            for pc, name in self.symbols:
                if name.endswith("::Control>>::check_rtti"):
                    self.hook(pc, self.rtti_check)
            self.locate()
        self.watch(self.control, self.control_query)
        self.watch(self.switch, self.switch_query)
        self.watch(self.audio, self.audio_entry)
        self.watch(self.busy, self.busy_branch)

    def locate(self):
        ready = self.pick(
            "::GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::ready"
        )
        end = min(pc for pc, _ in self.symbols if pc > ready)
        cs = Cs(CS_ARCH_X86, CS_MODE_64)
        cs.detail = True
        ops = list(cs.disasm(self.rd(ready, end - ready), ready))

        def rip(i):
            x = i.operands[-1]
            if x.type == X86_OP_MEM and x.mem.base == X86_REG_RIP:
                return i.address + i.size + x.mem.disp

        def hits(i, dest):
            if i.mnemonic != "call":
                return False
            x = i.operands[0]
            if x.type == X86_OP_IMM:
                return x.imm == dest
            return rip(i) is not None and self.rq(rip(i)) == dest

        if not self.previous:
            self.current(ops, hits)
            return
        # The old player retains a standalone switch lookup in every observed build.
        lookup = self.pick("::get_node_by_name::<gw2_rebuild::graphwar_ad_switch::GraphwarAdSwitch>")
        (sw,) = [k for k, i in enumerate(ops) if hits(i, lookup)]
        (ab,) = [k for k, i in enumerate(ops) if sw < k < sw + 50 and hits(i, self.audio)]
        (self.backend,) = (
            i.operands[-1].mem.disp
            for i in ops[sw:ab]
            if i.mnemonic == "mov" and i.op_str.startswith("r14, qword ptr [rax + ")
        )
        (self.loader,) = (
            i.operands[-1].mem.disp
            for i in ops[sw:ab]
            if i.mnemonic == "mov" and i.op_str.startswith("rcx, qword ptr [rax + ")
        )
        if (self.backend, self.loader) not in ((0x168, 0x1A0), (0x1668, 0x16A0)):
            raise ValueError("unrecognized layout")
        (self.busy,) = (i.operands[0].imm for i in ops[sw + 6 : ab] if i.mnemonic == "jne")
        holder = max(k for k, i in enumerate(ops[:sw]) if hits(i, self.control))
        eq(ops[holder - 2].op_str in ("rsi, r12", "rsi, r13"), True)
        self.other = ops[holder - 2].op_str == "rsi, r13"
        eq(ops[holder - 1].op_str, "rdx, rbx" if self.other else "rdx, r15")
        (self.start,) = (
            i.address + i.size
            for i in ops[holder - 18 : holder]
            if i.mnemonic == "movups"
            and i.op_str in ("xmmword ptr [r12 + 0x40], xmm0", "xmmword ptr [r13 + 0x40], xmm0")
        )
        (self.clone,) = {
            rip(i)
            for i in ops[holder - 34 : holder]
            if i.mnemonic == "lea" and rip(i) and self.rd(rip(i), 5) == b"clone"
        }

    def current(self, ops, hits):
        """Select the two lookups and audio handoff by their resolved callees."""
        (audio,) = [k for k, ins in enumerate(ops) if hits(ins, self.audio)]
        root_cast = self.pick("::Node>>::owned_cast::<godot_core::gen::classes::node::re_export::Node>")
        holder = max(k for k in range(audio) if hits(ops[k], self.control))
        # An inlined get_node_by_name still enters the recursive method.
        anchors = {
            pc
            for pc, name in self.symbols
            if name.endswith("::get_node_by_name::<gw2_rebuild::graphwar_ad_switch::GraphwarAdSwitch>")
        } | {self.switch}
        (switch,) = [k for k in range(holder + 1, audio) if any(hits(ops[k], pc) for pc in anchors)]
        # The IAP holder, Ad_holder and AdSwitch occupy successive fields
        # of the same root. Recover its register from the preceding store.
        saved = {"rbx": BX, "r12": R12, "r13": R13, "r14": R14, "r15": R15}
        prior = max(k for k in range(holder) if hits(ops[k], self.control))

        def write(a, b, offset):
            ((k, base),) = [
                (k, base)
                for k in range(a + 1, b)
                for base in saved
                if ops[k].mnemonic == "movups"
                and ops[k].op_str == f"xmmword ptr [{base} + {offset:#x}], xmm0"
            ]
            return k, base

        self.root_slot = None
        if ops[prior + 2].op_str.startswith("rcx, qword ptr [rsp + "):
            boundary = self.stack_receiver(ops, prior, holder, switch)
            root = "rax"
            self.live_regs = {}
        else:
            boundary, root = write(prior, holder, 0x40)
            eq(write(holder, switch, 0x58)[1], root)
            eq(write(switch, audio, 0x70)[1], root)
            self.live_regs = {saved[root]: self.r}
        self.start = ops[boundary + 1].address
        rtti = {p for p, name in self.symbols if name.endswith("::Node>>::check_rtti")}

        def is_clone(k):
            return ops[k - 1].op_str == "edx, 5" and any(hits(ops[k], pc) for pc in rtti)

        first = next(k for k in range(prior) if hits(ops[k], root_cast))
        eq(is_clone(first - 4), True)
        initial = max(k for k in range(first - 4) if is_clone(k))
        self.cached_handle(ops, initial, first)
        if self.root_slot is not None:
            eq(self.root_slot not in (self.local, self.local + 8, self.obj, self.inst), True)
            eq(self.root_slot <= self.flag < self.root_slot + 8, False)

        def argument(k, dest, slot, value):
            # A register use must trace back to the matching spill before
            # our entry. The final clone can instead reload it directly.
            ins = ops[k]
            eq(ins.mnemonic, "mov")
            target, src = ins.op_str.split(", ")
            eq(target, dest)
            addr = f"qword ptr [rsp + {slot:#x}]"
            if src == addr:
                return
            if src not in saved:
                raise ValueError(("wrong handle source", hex(ins.address), src, addr))
            reg = saved[src]
            j = next(
                j for j in range(k - 1, initial, -1) if ins.operands[1].reg in ops[j].regs_access()[1]
            )
            eq(j < boundary, True)
            eq((ops[j].mnemonic, ops[j].op_str), ("mov", f"{src}, {addr}"))
            eq(self.live_regs.setdefault(reg, value), value)

        casts = []
        clones = []
        for a, b in [(boundary, holder), (holder, switch), (switch, audio)]:
            (clone,) = [k for k in range(a + 1, b) if is_clone(k)]
            guard, branch, label, ptr, size = ops[clone - 5 : clone]
            eq((guard.mnemonic, guard.op_str), ("cmp", f"byte ptr [rsp + {self.flag:#x}], 0"))
            eq((branch.mnemonic, branch.operands[0].imm), ("jne", ops[clone + 3].address))
            eq((label.mnemonic, label.reg_name(label.operands[0].reg)), ("lea", "rsi"))
            eq(label.operands[1].mem.base, X86_REG_RIP)
            eq(self.rd(label.address + label.size + label.operands[1].mem.disp, 5), b"clone")
            eq((ptr.mnemonic, ptr.op_str), ("lea", f"rdi, [rsp + {self.local:#x}]"))
            eq(size.mnemonic, "mov")
            argument(clone + 1, "rsi" if b == audio else "rdx", self.inst, 1006)
            argument(clone + 2, "rdi" if b == audio else "rsi", self.obj, 6)
            clones.append(ops[clone].address)
            group = [k for k in range(a + 1, b) if hits(ops[k], root_cast)]
            if b == audio:
                eq(group, [])
                eq(audio, clone + 5)
            else:
                (site,) = group
                eq(site, clone + 4)
                casts.append(ops[site].address)
        self.clones = clones
        self.handoff(ops, root, switch, audio)
        self.calls = (
            clones[0],
            casts[0],
            ops[holder].address,
            clones[1],
            casts[1],
            ops[switch].address,
            clones[2],
            ops[audio].address,
        )

    def stack_receiver(self, ops, prior, holder, switch):
        # With the item loop inlined there may be no free saved register for self.
        # All three stores must use the same untouched slot, including the two
        # halves of the switch and the root passed on to handoff().
        self.root_slot = ready_root_spill(self, ops[0].address, ops[switch + 5].address, "rax")
        for call, offset in ((prior, 0x40), (holder, 0x58)):
            dest = ops[call - 2]
            buf = dest.operands[1].mem.disp
            eq((dest.mnemonic, dest.op_str), ("lea", f"rdi, [rsp + {buf:#x}]"))
            eq(
                [(i.mnemonic, i.op_str) for i in ops[call + 1 : call + 6]],
                [
                    ("mov", f"rax, qword ptr [rsp + {buf + 16:#x}]"),
                    ("mov", f"rcx, qword ptr [rsp + {self.root_slot:#x}]"),
                    ("mov", f"qword ptr [rcx + {offset + 16:#x}], rax"),
                    ("movups", f"xmm0, xmmword ptr [rsp + {buf:#x}]"),
                    ("movups", f"xmmword ptr [rcx + {offset:#x}], xmm0"),
                ],
            )
        eq(
            [(i.mnemonic, i.op_str) for i in ops[switch + 6 : switch + 8]],
            [
                ("movdqu", "xmmword ptr [rax + 0x80], xmm1"),
                ("movdqu", "xmmword ptr [rax + 0x70], xmm0"),
            ],
        )
        return prior + 5

    def cached_handle(self, ops, initial, first):
        # The non-null base clone rejoins the null path at the two stores
        # of Gd<Node>. Its two later spills need not be adjacent.
        jump = ops[initial + 1]
        eq(jump.mnemonic, "jmp")
        pair = next(k for k in range(initial + 2, first) if ops[k].address == jump.operands[0].imm)

        def spill(k):
            store = ops[k]
            slot = store.operands[0].mem.disp
            reg = store.operands[1].reg
            name = store.reg_name(reg)
            eq((store.mnemonic, store.op_str), ("mov", f"qword ptr [rsp + {slot:#x}], {name}"))
            for ins in ops[pair + 2 :]:
                if reg in ins.regs_access()[1]:
                    break
                if ins.mnemonic == "mov" and ins.op_str.endswith(f"], {name}"):
                    dest = ins.operands[0].mem.disp
                    eq(ins.op_str, f"qword ptr [rsp + {dest:#x}], {name}")
                    return slot, dest
            raise ValueError("no spill of cached handle")

        self.local, self.obj = spill(pair)
        other, self.inst = spill(pair + 1)
        eq(other, self.local + 8)
        (flag_store,) = [
            ops[k + 1]
            for k in range(pair, first)
            if ops[k].mnemonic == "or" and ops[k].op_str == "cl, al"
        ]
        self.flag = flag_store.operands[0].mem.disp
        eq(
            (flag_store.mnemonic, flag_store.op_str),
            ("mov", f"byte ptr [rsp + {self.flag:#x}], cl"),
        )
        offsets = (self.local, other, self.obj, self.inst)
        eq(len(set(offsets)), 4)
        eq(any(off <= self.flag < off + 8 for off in offsets), False)
        eq(all(0 < off < 0x800 and off % 8 == 0 for off in offsets), True)
        eq(0 < self.flag < 0x800, True)

    def handoff(self, ops, root, switch, audio):
        # Trace the actual borrow and Rc arguments back to the root. If
        # the backend replaces the root register, check the saved alias.
        ref, rc = ops[audio - 2 : audio]
        backend = ref.reg_name(ref.operands[1].mem.base)
        loader = rc.reg_name(rc.operands[1].reg)
        eq((ref.mnemonic, ref.op_str), ("lea", f"rdx, [{backend} + 0x18]"))
        eq((rc.mnemonic, rc.op_str), ("mov", f"rcx, {loader}"))
        borrow = f"qword ptr [{backend} + 0x10]"
        (busy,) = [
            k
            for k in range(switch, audio)
            if ops[k].mnemonic == "jne"
            and (ops[k - 1].mnemonic, ops[k - 1].op_str) == ("cmp", f"{borrow}, 0")
        ]
        self.busy = ops[busy].operands[0].imm
        load, take = ops[busy - 2], ops[busy + 2]
        video = any(
            name.endswith("::graphwar_video_writer::GraphwarVideoWriter>::new")
            for _, name in self.symbols
        )
        self.backend, self.loader = (0x1668, 0x16A0) if video else (0x168, 0x1A0)
        eq((ops[busy + 1].mnemonic, ops[busy + 1].op_str), ("mov", f"{borrow}, {MASK:#x}"))
        eq(
            (load.mnemonic, load.op_str),
            ("mov", f"{backend}, qword ptr [{root} + {self.backend:#x}]"),
        )
        alias = take.reg_name(take.operands[1].mem.base)
        if backend == root:
            eq((ops[busy - 3].mnemonic, ops[busy - 3].op_str), ("mov", f"{alias}, {root}"))
        else:
            eq(alias, root)
        eq(
            (take.mnemonic, take.op_str),
            ("mov", f"{loader}, qword ptr [{alias} + {self.loader:#x}]"),
        )
        eq((ops[busy + 3].mnemonic, ops[busy + 3].op_str), ("inc", f"qword ptr [{loader}]"))

    def count(self, u):
        return len(KIDS.get(self.rq(u.reg_read(DI) + 16), ()))

    def element(self, u):
        obj = KIDS[self.rq(u.reg_read(DI))][u.reg_read(SI)]
        self.log.append(("visit", obj))
        return obj

    def rtti_check(self, u):
        super().rtti_check(u)
        if self.original and u.reg_read(IP) in (0x889F50, 0x889E80):
            return
        op = self.rd(u.reg_read(SI), u.reg_read(DX)).decode()
        if self.rq(u.reg_read(DI)) == 6 and op in ("clone", "cast"):
            eq(self.rd(u.reg_read(DI), 16), words(6, 1006))
            self.log.append((op, self.rq(self.b + 16), self.rq(self.t)))

    def cast(self, u):
        obj = self.rq(u.reg_read(DI))
        (ty,) = (n for n, j in self.classes.items() if j == u.reg_read(SI))
        if ty == "Node":
            eq((obj, self.rq(u.reg_read(DI) + 8)), (6, 1006))
            self.ncast += 1
            self.log.append(("check-node", self.ncast))
            return int((self.ncast, self.case) not in ((1, "cast-holder"), (2, "cast-switch")))
        return super().cast(u)

    def control_query(self, u, *_):
        if u.reg_read(SI) == 6:
            eq(self.rd(u.reg_read(CX), u.reg_read(R8)), H.encode())
            eq(u.reg_read(DX), 1006)
            self.log.append(("holder",))
            eq(self.rd(self.r + 0x58, 0x38), b"\xa5" * 0x38)

    def switch_query(self, u, *_):
        if u.reg_read(SI) == 1:
            eq(u.reg_read(DX), 1001)
            self.log.append(("switch",))
            eq(self.rd(self.r + 0x70, 0x20), b"\xa5" * 0x20)

    def audio_entry(self, u, *_):
        eq(tuple(u.reg_read(x) for x in (DI, SI, DX, CX)), (6, 1006, self.b + 24, self.t))
        eq((self.rq(self.b + 16), self.rq(self.t)), (MASK, 3))
        raise Exit("audio")

    def busy_branch(self, u, *_):
        eq((self.rq(self.b + 16), self.rq(self.t)), (1, 2))
        raise Exit("busy")

    def loc(self, p):
        fname = self.rd(self.rq(p), self.rq(p + 8)).decode()
        if fname.endswith("/gd.rs"):
            eq(fname.endswith(self.gd_file), True)
        else:
            eq(fname in ("src/graphwar_nodes.rs", "src/graphwar_root_node.rs"), True)
        return fname.split("/")[-1], self.u32(p + 16), self.u32(p + 20)

    def unwrap(self, u):
        raise Exit("unwrap", *self.loc(u.reg_read(DI)))

    def expect(self, u):
        eq(
            self.rd(u.reg_read(DI), u.reg_read(SI)),
            b"Upcast failed. This is a bug; please report it.",
        )
        raise Exit("upcast", *self.loc(u.reg_read(R8)))

    def run(self, case):
        self.case, self.log, self.ncast = case, [], 0
        self.cache_calls.clear()
        self.names = dict(NAMES)
        if case == "wrong-names":
            self.names = {k: v + "!" for k, v in NAMES.items()}
        self.compatible = {4, 8, 3, 10}
        if case in ("fallback", "no-switch", "no-either"):
            self.compatible.remove(3)
        if case in ("no-switch", "no-either"):
            self.compatible.remove(10)
        if case in ("no-holder", "no-either"):
            self.compatible.remove(8)
        sp = self.STACK_BASE + self.STACK_SIZE - 0x2000
        self.wr(sp - 0x4000, b"\xa5" * 0x4800)
        self.wr(self.r, b"\xa5" * 0x1800)
        self.wr(self.b, words(1, 2, int(case == "busy")))
        self.wr(self.t, words(2, 2, 0))
        self.wq(self.r + self.backend, self.b)
        self.wq(self.r + self.loader, self.t)
        self.uc.reg_write(SP, sp)
        if self.original:
            self.wr(sp + 0x1F, b"\0")
            self.wr(sp + 0x48, words(6, 1006, self.r))
            self.wr(sp + 0xA8, words(6, 1006))
        elif not self.previous:
            self.wr(sp + self.flag, b"\0")
            self.wr(sp + self.local, words(6, 1006))
            self.wq(sp + self.obj, 6)
            self.wq(sp + self.inst, 1006)
            if self.root_slot is not None:
                self.wq(sp + self.root_slot, self.r)
            for reg, value in self.live_regs.items():
                self.uc.reg_write(reg, value)
        else:
            node = sp + (0x88 if self.other else 0xA0)
            self.wr(node, words(6, 1006))
            self.wq(sp + (8 if self.other else 0x28), self.r)
            if self.other:
                self.wr(sp + 0x30, words(6, 1006))
                regs = {R14: node, R12: self.r, R15: self.r, R13: 6, BX: 1006}
            else:
                regs = {R14: node, R13: self.r, R12: 6, R15: 1006, BX: self.clone}
            for reg, value in regs.items():
                self.uc.reg_write(reg, value)
        try:
            self.uc.emu_start(self.start, self.RET_SENTINEL, count=100000)
            raise ValueError("did not reach a boundary")
        except Exit as e:
            status = e.args
        except Panic:
            status = ("detached",)
        except Exception:
            print("pc", hex(self.uc.reg_read(IP)), self.log)
            raise
        eq(self.blocks, {})
        return status

    def inspect(self, case):
        status = self.run(case)
        expected = case if not self.previous or not case.startswith("cast-") else "normal"
        no_holder = expected in ("no-holder", "no-either", "wrong-names")
        no_switch = expected in ("no-switch", "no-either", "wrong-names")
        if expected.startswith("cast-"):
            eq(status, ("upcast", "gd.rs", self.gd_line, 14))
        elif no_switch:
            eq(status, ("unwrap", "graphwar_root_node.rs", *self.switch_position))
        elif expected == "window":
            eq(status, ("unwrap", "graphwar_nodes.rs", *self.window_location))
        elif expected in ("busy", "detached"):
            eq(status, (expected,))
        else:
            eq(status, ("audio",))
        if self.scene_cache is not None:
            calls = [] if expected.startswith("cast-") else [b"get_tree"]
            if calls and expected != "detached":
                calls.append(b"get_root")
            eq(self.cache_calls, calls)
        h, s = self.r + 0x58, self.r + 0x70
        if expected == "cast-holder":
            eq(self.rd(h, 24), b"\xa5" * 24)
        elif no_holder:
            eq(self.rq(h), 0)
        else:
            eq(self.rd(h, 24), words(1, 8, 1008))
        if status[0] not in ("audio", "busy"):
            eq(self.rd(s, 32), b"\xa5" * 32)
        else:
            found = 10 if expected == "fallback" else 3
            eq(self.rd(s, 32), words(1, found, found + 1000, 0))
        if status[0] != "audio":
            eq((self.rq(self.b + 16), self.rq(self.t)), (int(expected == "busy"), 2))
        # The 24B Control may leave the two payload words unspecified on a miss.
        roots = [
            r
            for r in self.log
            if r[0] in ("clone", "holder", "switch", "ptrcall", "check-node")
            or r[0] == "cast"
            and isinstance(r[2], int)
        ]
        steps = []
        for i in [1, 2]:
            steps.append(("clone", int(expected == "busy"), 2))
            if not self.previous:
                steps += [("cast", int(expected == "busy"), 2), ("check-node", i)]
            if (i, expected) in ((1, "cast-holder"), (2, "cast-switch")):
                break
            if i == 1:
                steps.append(("holder",))
            else:
                steps.append(("ptrcall", 6))
                if expected != "detached":
                    steps.append(("ptrcall", 9))
                    if expected != "window":
                        steps.append(("switch",))
        if not self.previous and status[0] == "audio":
            steps.append(("clone", MASK, 3))
        eq(roots, steps)
        if expected == "normal":
            eq(
                [r for r in self.log if r[0] == "cast" and isinstance(r[2], str)],
                [("cast", 7, "Control"), ("cast", 8, "Control"), ("cast", 2, S), ("cast", 3, S)],
            )
        return self.log, status


def projected(events):
    return [
        x
        for x in events
        if x[0] != "check-node" and x not in (("cast", 0, 2), ("cast", 1, 2), ("clone", MASK, 3))
    ]


def negative(clones, path=None, source=None):
    # Guest memory only. Remove a single clone at each of the three sites.
    eq(len(set(clones)), 3)
    for nth, pc in enumerate(clones):
        vm = Proof(path, source=source)
        eq(vm.clones, clones)
        eq(vm.rd(pc, 1), b"\xe8")
        vm.wr(pc, b"\x90" * 5)
        try:
            vm.inspect("normal")
        except ValueError as e:
            actual, expected = e.args[0]
            at = [i for i, row in enumerate(expected) if row[0] == "clone"][nth]
            eq(actual, expected[:at] + expected[at + 1 :])
            eq([x[0] for x in actual].count("clone"), 2)
            print(f"rejected missing clone {pc:#x}")
        else:
            raise ValueError(("false pass", hex(pc)))


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument(
        "--previous",
        action="append",
        type=Path,
        default=[],
        help="7d5eee14 optimized negative control",
    )
    p.add_argument("--negative", action="store_true")
    p.add_argument(
        "--player",
        type=Path,
        action="append",
        default=[],
        help="current optimized Linux player, repeatable",
    )
    p.add_argument(
        "--source",
        type=Path,
        default=REPO_ROOT / "src/graphwar_root_node.rs",
        help="matching graphwar_root_node.rs beside graphwar_nodes.rs",
    )
    a = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    ref = Proof()
    observed = {case: ref.inspect(case) for case in CASES}
    for k, (log, status) in observed.items():
        print(
            "reference",
            k,
            status,
            "clone",
            sum(x[0] == "clone" for x in log),
            "Node checks",
            sum(x[0] == "check-node" for x in log),
        )
    if a.negative:
        negative(ref.clones)
    for path in a.player:
        player = Proof(path, source=a.source)
        print("ready calls", *map(hex, player.calls))
        for case in CASES:
            actual, status = player.inspect(case)
            before, why = observed[case]
            eq(status[:2], why[:2])
            eq(actual, before)
            print("player", case, status)
        if a.negative:
            negative(player.clones, path, a.source)
    for path in a.previous:
        player = Proof(path, previous=True)
        for case in CASES:
            actual, status = player.inspect(case)
            key = "normal" if case.startswith("cast-") else case
            before, why = observed[key]
            eq(status[0], why[0])
            eq(actual, projected(before))
            if key == case and actual == before:
                raise ValueError(("missing previous difference", case))
        print(
            f"previous {player.start:#x} to audio {player.audio:#x} | 9 projections, 2 failed-upcast differences"
        )


if __name__ == "__main__":
    main()
