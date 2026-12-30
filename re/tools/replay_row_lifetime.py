"""Observe row ownership, callback lifetime and texture borrows for fixed, synthetic inputs."""

import argparse
import re
from pathlib import Path

from capstone import CS_AC_WRITE, CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86_const import X86_OP_MEM, X86_REG_RSP
from player_machine import CX, DI, DX, IP, R8, R9, SI, SP, rustc_196
from replay_control_oracle import Screen, event, named, packed
from replay_owner import Player, eq, words
from setup_pair import WRITER
from unicorn import x86_const as regs

NAMES = (
    "PlayReplayButton",
    "ReplayName",
    "GameName",
    "AxisModeButton",
    "FunctionModeButton",
    "TurnModeButton",
    "TimeModeButton",
    "TimeModeButton",
)
LOCS = ((100, 76), (170, 124), (173, 127), (176, 133), (182, 141), (188, 133), (194, 133), (202, 133))
MUT = 2**64 - 1


class Stopped(Exception):
    pass


class TextArguments:
    """Track the caller's real Rust buffers separately from mocked Godot methods."""

    RAW = {2: b"1970-01-01 00:02:03", 3: b"game", 8: b"5"}

    def __init__(self, m, previous=False):
        self.m = m
        self.previous = previous
        self.events = []
        self.buffers = {}

    def check_rtti(self, u, *_):
        if self.m.idx in self.RAW:
            self.receiver = u.reg_read(DI)
            self.events.append(("rtti", self.m.idx))
        return 0

    def remember(self, p):
        m = self.m
        if not self.buffers:
            eq(m.idx, 2)
            self.buffers[m.entry_name] = (1, b"123")
        ptr = m.rq(p + 8)
        raw = self.RAW[m.idx]
        eq(m.rq(p), len(raw))
        eq(m.rq(p + 16), len(raw))
        eq(m.rd(ptr, len(raw)), raw)
        eq(ptr in self.buffers, False)
        self.buffers[ptr] = (m.idx, raw)

    def convert(self, u):
        if not self.previous:
            raise ValueError("unexpected GString::from(&String) in replay row")
        self.remember(u.reg_read(DI))
        self.events.append(("convert", self.m.idx))
        return 9090

    def setter(self, u, *_):
        eq(u.reg_read(DI), self.receiver)
        if self.previous:
            self.temp = u.reg_read(SI)
            eq(self.m.rq(self.temp), 9090)
        else:
            self.remember(u.reg_read(SI))
        self.events.append(("set", self.m.idx))

    def destroy(self, u):
        if self.m.rq(u.reg_read(DI)) == 9090:
            eq(self.previous, True)
            eq(u.reg_read(DI), self.temp)
            self.events.append(("destroy", self.m.idx))
        return 0

    def free(self, u, *_):
        p = u.reg_read(DI)
        if p in self.buffers:
            i, raw = self.buffers.pop(p)
            eq((u.reg_read(SI), u.reg_read(DX)), (len(raw), 1))
            eq(self.m.rd(p, len(raw)), raw)
            self.events.append(("free", i))

    def verify(self, fail, limited):
        expected = []
        for i in (2, 3, 8):
            if (fail is not None and fail < i) or (i == 8 and not limited):
                continue
            if i == 8:
                expected += [("rtti", 8), "clear-icon"]
            expected.append(("rtti", i))
            if self.previous:
                expected.append(("convert", i))
            expected.append(("set", i))
            if self.previous:
                expected.append(("destroy", i))
        if fail is None:
            if limited:
                expected.append(("free", 8))
            strings = [("free", 1), ("free", 2), ("free", 3)]
            scene = ["unref-scene"]
            expected += scene + strings if self.previous else strings + scene
            eq(self.buffers, {})
        eq(self.events, expected)


class Row(Screen):
    def __init__(self):
        super().__init__()
        self.transfers = []
        self.storage = {"123": packed([named("game")])}
        self.ordered = []
        self.fail = None
        self.args = TextArguments(self)
        self.trace(0x4061A0, self.args.check_rtti)
        self.trace(0x407630, self.args.check_rtti)
        self.trace(0x3EC130, self.args.setter)
        self.trace(0x3ECCA0, self.args.setter)
        self.trace(self.rq(0x9BA5A0), self.args.free)
        self.trace(0x4C6F40, self.observe)
        for a in (
            0x3D7950,
            0x4B1B60,
            0x40CA50,
            0x447E20,
            0x8AEFF0,
            0x4098F0,
            0x8CA920,
            0x441980,
            0x41CE80,
            0x3EC6F0,
            0x88D750,
            0x3EC130,
            0x3ECCA0,
            0x3A01A0,
        ):
            self.trace(a, self.observe)
        for pc in (0x4C701D, 0x4C70C1, 0x4C7BAE, 0x4C7D26):
            self.trace(pc, self.copy)
        self.hook(0x925410, self.missing)
        eq(self.rq(0x9BA8B8), 0x88D750)
        eq(self.rq(0x9BAD70), 0x8AEA80)
        self.trace(0x8AEA80, self.refresh)
        self.trace(0x3D76F0, self.rescan)

    def copy(self, u, pc):
        src = u.reg_read(SI)
        if pc in (0x4C701D, 0x4C70C1):
            dest = u.reg_read(DI)
            eq((self.rd(src, 3), u.reg_read(DX)), (b"123", 3))
            if pc == 0x4C701D:
                self.pending_name, self.entry_name = src, dest
                self.record("copy-entry")
            else:
                eq(src, self.pending_name)
                self.reader_name = dest
                eq(len({self.pending_name, self.entry_name, self.reader_name}), 3)
                self.record("copy-reader")
        else:
            eq(self.rq(src + 8), self.entry_name)
            self.record("copy-file-key" if pc == 0x4C7BAE else "copy-map-key")

    def refresh(self, u, pc):
        eq(self.rq(self.ctrl + 104), 1)
        eq(self.rq(u.reg_read(DI)), self.row)
        self.ordered.append("queue-free")

    def rescan(self, u, pc):
        eq(self.rq(self.ctrl + 104), 0)
        self.ordered.append("rescan")

    def record(self, event):
        eq(self.rq(self.ctrl - 8), MUT)
        eq(self.rq(self.textures - 8), 1)
        self.ordered.append(event)
        if event in ("unref-scene", "clear-icon"):
            self.args.events.append(event)

    def observe(self, u, pc):
        if pc == 0x3D7950:
            eq(self.rq(u.reg_read(DX) + 8), self.reader_name)
        action = {
            0x4C6F40: "enter",
            0x3D7950: "load",
            0x4B1B60: "scene",
            0x40CA50: "instantiate",
            0x447E20: "upcast",
            0x8AEFF0: "add",
            0x4098F0: "bind",
            0x8CA920: "release",
            0x441980: "insert",
            0x41CE80: "tex",
            0x3EC6F0: "icon",
            0x3EC130: "label",
            0x3ECCA0: "set-limit",
            0x3A01A0: "clear-icon",
        }
        if pc == 0x88D750:
            target = self.rq(u.reg_read(DI))
            if target == 105:
                eq(self.rq(u.reg_read(SP)), 0x4C89FB)
            elif target not in range(1, 5):
                raise ValueError(target)
            self.record("unref-scene" if target == 105 else "unref-tex")
        else:
            if pc == 0x4C6F40:
                eq(u.reg_read(DI), self.ctrl)
                eq(u.reg_read(SI), self.textures)
            if pc == 0x441980:
                eq(u.reg_read(SI), self.ctrl + 80)
                eq((u.reg_read(CX), u.reg_read(R8)), (self.row, 108))
            if pc == 0x40CA50:
                eq(self.rd(u.reg_read(DI), 16), words(105, 106))
            self.record(action[pc])

    def find(self, u):
        name = self.rd(u.reg_read(CX), u.reg_read(R8)).decode()
        if name != "ReplaysContainer":
            eq(name, NAMES[self.idx])
            eq((u.reg_read(SI), u.reg_read(DX)), (self.row, 108))
            eq(self.rq(self.ctrl + 104), int(self.idx > 0))
            eq(self.rq(self.rq(self.ctrl + 8) + 0x180), 1 + int(self.idx > 0))
            self.record(name)
            self.idx += 1
            if self.fail == self.idx - 1:
                self.wr(u.reg_read(DI), words(0, 0, 0))
                return u.reg_read(DI)
        return super().find(u)

    def missing(self, u):
        a = u.reg_read(DI)
        eq(self.rd(self.rq(a), self.rq(a + 8)), b"src/graphwar_replay_control.rs")
        eq((self.u32(a + 16), self.u32(a + 20)), LOCS[self.fail])
        self.record("unwrap")
        raise Stopped

    def case(self, fail=None, preset=False, limited=False):
        self.fail = fail
        self.idx = 0
        self.text = "T" if preset else ""
        self.storage = {
            "123": packed([named("game")] + ([event("TurnLimit", "turn_limit", 5)] if limited else []))
        }
        self.update(["123"])
        self.log.clear()
        self.ordered.clear()
        try:
            self.pump()
        except Stopped:
            eq(self.idx, fail + 1)
        else:
            eq(fail, None)
            eq(self.rq(self.ctrl - 8), 0)
            eq(self.rq(self.textures - 8), 0)
            eq(self.idx, 8)
            eq(self.info["game"], "game")
            eq(self.info["turn_limit"], 5 if limited else None)
            self.pump()
            eq(self.update([]), 1)
        expected = [
            "enter",
            "copy-entry",
            "copy-reader",
            "load",
            "scene",
            "instantiate",
            "upcast",
            "add",
        ]
        for i, name in enumerate(NAMES):
            expected += ["upcast", name]
            if i == fail:
                expected.append("unwrap")
                break
            if i == 0:
                expected += ["copy-file-key", "bind", "release", "copy-map-key", "insert"]
            elif i < 3:
                expected += ["label"]
            elif i < 6 or (i == 6 and not preset):
                expected += ["tex", "icon", "unref-tex"]
            elif i == 7 and limited:
                expected += ["clear-icon", "set-limit"]
        if fail is None:
            expected += ["unref-scene", "enter", "queue-free", "rescan"]
        eq(self.ordered, expected)
        self.args.verify(fail, limited)
        print(
            "original",
            fail,
            preset,
            limited,
            len(self.ordered),
            " ".join(expected) if fail is None else (NAMES[fail], LOCS[fail]),
        )

        return self.ordered


def reg(name):
    return getattr(regs, "UC_X86_REG_" + name.upper())


def receiver_save(proc, restore, root_reg):
    """Match the entry spill of self to the reload after the replay call."""
    i = next(i for i, ins in enumerate(proc) if ins.mnemonic != "push")
    alloc, save = proc[i : i + 2]
    sp, frame = alloc.op_str.split(", ")
    eq((alloc.mnemonic, sp), ("sub", "rsp"))
    moves = [save]
    source = "rdi"
    j = i + 1
    if (save.mnemonic, save.op_str) == ("mov", "r13, rdi"):
        # Across the interrupt check the receiver lives in a callee-saved register.
        source = "r13"
        for j in range(i + 2, restore):
            ins = proc[j]
            if ins.mnemonic == "mov" and re.fullmatch(r"qword ptr \[rsp[^\]]*\], r13", ins.op_str):
                break
            writes = {ins.reg_name(r) for r in ins.regs_access()[1]}
            if ins.mnemonic != "call" and writes & {"r13", "r13d", "r13w", "r13b", "rsp", "esp", "sp", "spl"}:
                raise ValueError(("receiver clobbered before spill", hex(ins.address)))
        else:
            raise ValueError("receiver spill missing")
        save = proc[j]
        moves.append(save)
    slot, value = save.op_str.split(", ")
    eq((save.mnemonic, value), ("mov", source))
    dest = save.operands[0]
    eq((dest.type, dest.size, dest.mem.base, dest.mem.index), (X86_OP_MEM, 8, X86_REG_RSP, 0))
    offset = dest.mem.disp
    if not 0 <= offset <= int(frame, 0) - 8 or offset % 8:
        raise ValueError(("root spill outside aligned frame slots", slot))
    load = proc[restore]
    eq((load.mnemonic, load.op_str), ("mov", f"{root_reg}, {slot}"))

    # Reject reuse of this slot, accounting for temporary stack arguments.
    depth = 0
    for ins in proc[j + 1 : restore]:
        if ins.mnemonic == "push":
            depth += 8
        elif ins.op_str.startswith("rsp, "):
            depth += {"sub": 1, "add": -1}[ins.mnemonic] * ins.operands[1].imm
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RSP and op.access & CS_AC_WRITE:
                start = op.mem.disp - depth
                if op.mem.index or (start < offset + 8 and offset < start + op.size):
                    raise ValueError(("root spill may be overwritten", hex(ins.address)))
    eq(depth, 0)
    return [(move.address, move.address + move.size) for move in moves]


def restored_limit(proc, index, root_reg, limit_reg, texture_slot):
    """Recognize reuse of the borrow limit register for the texture Rc."""
    # The guest moves the limit to RCX before loading the Rc into RBX.
    # After both guards are released it restores the limit, not the root.
    eq((root_reg, limit_reg), ("rbp", reg("rcx")))
    eq(
        [(ins.mnemonic, ins.op_str) for ins in proc[index - 9 : index - 5]],
        [
            ("mov", "rcx, rbx"),
            ("mov", f"rbx, qword ptr [rbp + {texture_slot:#x}]"),
            ("mov", "rax, qword ptr [rbx + 0x10]"),
            ("cmp", "rax, rcx"),
        ],
    )
    eq(proc[index - 5].mnemonic, "jae")
    eq(
        [(ins.mnemonic, ins.op_str) for ins in proc[index + 1 : index + 4]],
        [
            ("dec", "qword ptr [rbx + 0x10]"),
            ("inc", "qword ptr [r15 + 0x10]"),
            ("movabs", "rbx, 0x7fffffffffffffff"),
        ],
    )
    return reg("rbx")


class Browser(Player):
    """Read the optimized root's replay branch; execute both RefCell guards."""

    def locate(self):
        (root,) = {
            a
            for a, n in self.symbols
            if "::GraphwarRootNode as " in n and n.endswith("::INode>::process")
        }
        end = min(a for a, n in self.symbols if a > root)
        cs = Cs(CS_ARCH_X86, CS_MODE_64)
        cs.detail = True
        proc = list(cs.disasm(self.rd(root, end - root), root))
        code = [(i.address, i.size, i.mnemonic, i.op_str) for i in proc]
        site = self.pick("::GraphwarReplayScreenControl>::process")

        def at(i):
            address, size, op, arg = code[i]
            if op != "call":
                return False
            if arg == hex(site):
                return True
            m = re.fullmatch(r"qword ptr \[rip ([+-]) (0x\w+)\]", arg)
            return m and self.rq(address + size + int(m[1] + m[2], 0)) == site

        (index,) = [i for i in range(len(code)) if at(i)]
        ins = code[index - 20 : index]
        ((self.start, root_reg),) = [
            (addr, m[1])
            for addr, _, op, arg in ins
            if op == "mov"
            and (m := re.fullmatch(rf"\w+, qword ptr \[(\w+) \+ {self.replay_slot:#x}\]", arg))
        ]
        self.root_reg = reg(root_reg)
        (self.stop,) = [int(arg, 16) for addr, _, op, arg in ins if self.start < addr and op == "je"]
        (self.limit_reg,) = [
            reg(m[1])
            for addr, _, op, arg in ins
            if self.start < addr and op == "cmp" and (m := re.fullmatch(r"\w+, (r\w+)", arg))
        ]
        eq([row[2] for row in code[index + 1 : index + 3]], ["dec", "inc"])
        self.save = None
        self.reload_root = False
        self.reload_limit = False
        if self.stop == code[index + 4][0]:
            if proc[index + 3].mnemonic == "movabs":
                self.limit_reg = restored_limit(
                    proc, index, root_reg, self.limit_reg, self.texture_slot
                )
                self.reload_limit = True
            else:
                self.save = receiver_save(proc, index + 3, root_reg)
        else:
            eq(self.stop, code[index + 3][0])
            load = proc[index + 3]
            if load.mnemonic == "mov" and load.op_str.startswith(f"{root_reg}, qword ptr [rsp"):
                # The two reloads for the controller and loader must use this same slot.
                first = next(i for i, op in enumerate(proc) if op.address == self.start)
                eq((proc[first - 1].mnemonic, proc[first - 1].op_str), ("mov", load.op_str))
                (second,) = [
                    i for i in range(first + 1, index)
                    if proc[i].mnemonic == "mov" and proc[i].op_str == load.op_str
                ]
                after = proc[second + 1]
                eq(after.mnemonic, "mov")
                eq(after.op_str.split(", ")[1], f"qword ptr [{root_reg} + {self.texture_slot:#x}]")
                self.save = receiver_save(proc, index + 3, root_reg)
                self.reload_root = True
                self.start, self.stop = proc[first - 1].address, proc[index + 4].address
        self.row_range = site, min(a for a, _ in self.symbols if a > site)
        self.slice_copies = []
        self.front = None
        self.watch(site, self.enter)
        self.update = self.pick("::GraphwarReplayScreenControl>::update")

    def __init__(self, path, *, previous=False, previous_gstrings=False):
        super().__init__(path, observe_row=True)
        if self.legacy:
            eq(previous or previous_gstrings, False)
        self.previous = previous
        # Both load_impl and decrement_mut return a success niche in the low word.
        self.rustc_196 = rustc_196(path)
        self.success = 3 if self.rustc_196 else 2**32 - 1
        owner = "Directory" if previous else "GraphwarReplayReader"
        self.read_entry = self.pick(f"::{owner}>::load_game")
        self.probe_case("valid", verbose=False)
        self.ctrl = self.rq(self.out) + 24
        extra = 0x1500 if any(name == WRITER for _, name in self.symbols) else 0
        self.replay_slot = extra + 0x1E8
        self.owner = self.alloc(extra + 0x210)
        self.texture_slot = extra + 0x1A0
        self.texture = self.alloc(0x320)
        self.wr(self.texture, words(1, 1, 0))
        self.wr(self.owner + self.texture_slot, words(self.texture))
        self.wr(self.owner + self.replay_slot, words(self.ctrl - 24))
        self.wr(self.ctrl + 40, words(1, self.block(self.text(b"123"), 8), 0, 1))
        self.button = self.alloc(80)
        self.wr(self.button, bytes(56) + words(0, 8, 0))
        self.guard = self.alloc(32)
        self.wr(self.guard, bytes(32))
        self.locate()
        table = self.pick("::BindingStorage>::storage::BINDING")
        drop = self.alloc(16)
        self.wq(table + 0x11E0, drop)
        self.args = TextArguments(self, previous or previous_gstrings)
        self.hook(drop, self.args.destroy)
        free = self.one("__rustc::__rust_dealloc")
        dealloc = self.hooks[free]

        def release(u):
            self.args.free(u)
            return dealloc(u)

        self.hook(free, release)

        def choose(*parts):
            (addr,) = set(
                a for a, n in self.symbols if all(part in n for part in parts) and n.endswith(parts[-1])
            )
            return addr

        if self.legacy:
            for pc, ty in self.legacy.rtti.items():
                self.hook(pc, self.args.check_rtti if ty in ("Label", "Button") else lambda _: 0)
        else:
            for pc, name in self.symbols:
                if name.endswith(("::Label>>::check_rtti", "::Button>>::check_rtti")):
                    self.hook(pc, self.args.check_rtti)
                elif name.endswith(">>::check_rtti"):
                    self.hook(pc, lambda _: 0)
        for name in ("GraphwarButton", "Label", "Button"):
            addr = self.legacy.children[name] if self.legacy else choose(
                "::GraphwarNodes>::get_node_by_name_rec::<", "::" + name + ">"
            )
            self.hook(addr, self.child)
        self.fill_modes()
        self.hook("::RefCounted>::init_ref", self.texture_ref)
        self.watch(
            self.legacy.insert if self.legacy else choose(
                "<hashbrown::map::HashMap<alloc::string::String, ",
                "::Control>, std::hash::random::RandomState>>::insert",
            ),
            self.insert,
        )
        self.watch(self.pick("<alloc::string::String as core::clone::Clone>::clone"), self.copy)
        text = "alloc::string::String"
        convert = "::GString as core::convert::From<&alloc::string::String>>::from"
        if self.args.previous or any(name.endswith(convert) for _, name in self.symbols):
            self.hook(convert, self.args.convert)
        if self.args.previous:
            text = "godot_core::builtin::strings::gstring::GString"
        for method, fn in [
            (self.read_entry, self.load_game),
            (choose("<&str as ", "::GString>>::into_arg"), self.as_arg),
            (
                "::save_load::load_impl::<godot_core::gen::classes::packed_scene::re_export::PackedScene>",
                self.scene,
            ),
            (
                "::PackedScene>::instantiate_as::<godot_core::gen::classes::control::re_export::Control>",
                self.instantiate,
            ),
            ("::Control>>::owned_cast::<godot_core::gen::classes::node::re_export::Node>", self.upcast),
            ("::Node>::add_child_full", lambda u: self.record("add")),
            ("::GraphwarButton>>::bind_mut", self.bind),
            ("::BorrowState>::decrement_mut", self.release),
            (f"::Label>::set_text::<&{text}>", lambda u: self.set_text(u, "label")),
            (
                "::Button>::set_button_icon::<&godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>>",
                self.set_icon,
            ),
            ("::Button>::get_text", lambda _: 9091),
            ("::GString>::is_empty", lambda _: int(not self.preset)),
            ("::RefCounted>::unreference", self.unref),
            ("::Variant>::nil", lambda u: self.result(u, bytes(24))),
            ("::Object>::call::<&str>", self.clear_icon),
            ("::Variant as core::ops::drop::Drop>::drop", lambda _: 0),
            (f"::Button>::set_text::<&{text}>", lambda u: self.set_text(u, "set-limit")),
            ("::Node>::queue_free", self.free),
            ("::GraphwarReplayReader>::load_games", self.list),
            ("core::option::unwrap_failed", self.missing),
        ]:
            self.hook(method, fn)

    def block(self, data, align):
        p = self.new(len(data), align)
        self.wr(p, data)
        return p

    def text(self, data):
        return words(len(data), self.block(data, 1), len(data))

    def result(self, u, data):
        self.wr(u.reg_read(DI), data)
        return u.reg_read(DI)

    def record(self, event):
        eq(self.rq(self.ctrl - 8), MUT)
        eq(self.rq(self.texture + 16), 1)
        self.ordered.append(event)
        if event in ("unref-scene", "clear-icon"):
            self.args.events.append(event)
        return 0

    def enter(self, u, *_):
        eq((u.reg_read(DI), u.reg_read(SI)), (self.ctrl, self.texture + 24))
        self.front = None
        if self.rq(self.ctrl + 64):
            p = self.rq(self.ctrl + 48) + 24 * self.rq(self.ctrl + 56)
            self.front = (self.rq(p + 8), self.rq(p + 16))
        self.record("enter")

    def host(self, u, name):
        # Only direct memcpy calls from the row body count here. A nested
        # String::clone is observed separately, at its own entry.
        if name == "memcpy" and getattr(self, "front", None):
            caller = self.rq(u.reg_read(SP))
            if self.row_range[0] < caller < self.row_range[1] and u.reg_read(SI) == self.front[0]:
                src, n = self.front
                dest = u.reg_read(DI)
                eq(u.reg_read(DX), n)
                eq(self.blocks.get(dest), (n, 1))
                eq(self.blocks.get(src), (n, 1))
                self.slice_copies.append((caller, src, dest))
                self.copy_slice(src, dest, n)
        return super().host(u, name)

    def copy_slice(self, src, dest, n):
        eq(self.rd(src, n), b"123")
        if self.ordered[-1] == "enter":
            self.pending_name, self.entry_name = src, dest
            self.record("copy-entry")
        else:
            eq(self.ordered[-1], "copy-entry")
            eq(src, self.pending_name)
            self.reader_name = dest
            self.record("copy-reader")

    def senders(self, n):
        eq(self.rq(self.rq(self.ctrl + 8) + 0x180), n)

    def load_game(self, u):
        if not self.previous:
            p = u.reg_read(DX)
            other = self.rq(p + 8)
            eq(self.rd(other, self.rq(p + 16)), b"123")
            eq(len({self.pending_name, self.entry_name, other}), 3)
            if self.slice_copies:
                eq(other, self.reader_name)
        self.record("load")
        # The initial read supplies EventInfo(GameNameInfo, 1) and optionally
        # EventInfo(TurnLimitInfo(Some(5)), 1). Clicks use the actual gzip reader.
        events = words(2**63 + 29) + self.text(b"game") + words(0, 0, 0, 0, 0, 1)
        if self.limited:
            events += words(2**63 + 57, 1 + (5 << 32), 0, 0, 0, 0, 0, 0, 0, 1)
        n = 1 + int(self.limited)
        eq(len(events), 80 * n)
        return self.result(u, words(n, self.block(events, 8), n))

    def as_arg(self, u):
        eq(self.rd(u.reg_read(SI), u.reg_read(DX)), b"res://replay_entry.tscn")
        return self.result(u, words(0, 1234))

    def scene(self, u):
        self.record("scene")
        self.senders(1)
        return self.result(u, words(self.success, 105, 106))

    def instantiate(self, u):
        eq(self.rd(u.reg_read(DI), 16), words(105, 106))
        self.record("instantiate")
        self.senders(1)
        u.reg_write(DX, 108)
        return 107

    def upcast(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), (107, 108))
        self.record("upcast")
        return self.result(u, words(0, 107, 108))

    def child(self, u):
        name = self.rd(u.reg_read(CX), u.reg_read(R8)).decode()
        eq(name, NAMES[self.idx])
        eq((u.reg_read(SI), u.reg_read(DX)), (107, 108))
        eq(self.rq(self.ctrl + 104), int(self.idx > 0))
        self.senders(1 + int(self.idx > 0))
        self.record(name)
        self.idx += 1
        present = int(self.idx - 1 != self.fail)
        return self.result(u, words(present, 109, 110, 0))

    def missing(self, u):
        a = u.reg_read(DI)
        eq(self.rd(self.rq(a), self.rq(a + 8)), b"src/graphwar_replay_control.rs")
        self.record("unwrap")
        raise Stopped

    def copy(self, u, *_):
        arg = u.reg_read(SI)
        eq(self.rd(self.rq(arg + 8), self.rq(arg + 16)), b"123")
        last = self.ordered[-1]
        if last == "enter":
            self.pending_name = self.rq(arg + 8)
            self.entry_dest = u.reg_read(DI)
            self.record("copy-entry")
        elif last == "copy-entry":
            self.entry_name = self.rq(self.entry_dest + 8)
            eq(self.rq(arg + 8), self.pending_name)
            self.record("copy-reader")
        else:
            if not self.previous:
                eq(self.rq(arg + 8), self.entry_name)
            self.record("copy-map-key" if last == "release" else "copy-file-key")

    def bind(self, u):
        self.record("bind")
        self.senders(2)
        return self.result(u, words(self.guard, self.button, 0))

    def release(self, u):
        eq(self.rq(self.button + 72), 1)
        box = self.rq(self.rq(self.button + 64))
        eq(self.blocks[box], (40, 8))
        eq(self.rd(box, 16), self.rd(self.ctrl, 16))
        eq(self.rd(self.rq(box + 24), self.rq(box + 32)), b"123")
        self.record("release")
        return self.result(u, words(self.success, 0, 0))

    def insert(self, u, *_):
        eq(u.reg_read(SI), self.ctrl + 80)
        eq((u.reg_read(CX), u.reg_read(R8)), (107, 108))
        self.record("insert")

    def set_text(self, u, kind):
        self.args.setter(u)
        return self.record(kind)

    def fill_modes(self):
        # Execute the guest lookup even when get_*_mode_texture is inlined.
        # Each synthetic 16-bucket map holds the row's single default key.
        keys = (("Axis", 3), ("Function", 0), ("Turn", 0), ("Time", 1))
        for i, (mode, key) in enumerate(keys):
            entry = self.texture + 24 + i * 48
            if self.legacy:
                pc = self.legacy.modes[i]
            else:
                (pc,) = {
                    pc for pc, n in self.symbols if "::hash_one::<&" in n and n.endswith(f"::{mode}Mode>")
                }
            control = self.alloc(16 * 24 + 32, 16) + 16 * 24
            self.wr(entry, words(control, 15, 13, 1, 0x1234, 0x5678))
            h = self.invoke(pc, entry + 32, self.block(bytes([key]), 1))
            slot = h & 15
            tags = bytearray([255]) * 16
            tags[slot] = h >> 57
            self.wr(control, bytes(tags) * 2)
            self.wr(control - 24 * (1 + slot), words(key, i + 1, 1))

    def texture_ref(self, u):
        eq(self.rd(u.reg_read(DI), 16), words(self.idx - 3, 1))
        self.record("tex")
        return 1

    def set_icon(self, u):
        eq(self.rd(u.reg_read(DI), 16), words(109, 110))
        eq(self.rd(u.reg_read(SI), 16), words(self.idx - 3, 1))
        return self.record("icon")

    def clear_icon(self, u):
        eq(self.rd(u.reg_read(DX), u.reg_read(CX)), b"set_button_icon")
        eq((u.reg_read(R9), self.rd(u.reg_read(R8), 24)), (1, bytes(24)))
        self.record("clear-icon")
        return self.result(u, bytes(24))

    def unref(self, u):
        target = self.rq(u.reg_read(DI))
        if target not in (1, 2, 3, 4, 105):
            raise ValueError(target)
        if target != 105:
            eq(target, self.idx - 3)
        return self.record("unref-scene" if target == 105 else "unref-tex")

    def free(self, u):
        eq(self.rq(u.reg_read(DI)), 107)
        eq(self.rq(self.ctrl + 104), 1)
        self.ordered.append("queue-free")

    def list(self, u):
        eq(self.rq(self.ctrl + 104), 0)
        self.ordered.append("rescan")

    def pump(self):
        sp = self.STACK_BASE + self.STACK_SIZE - 0x2000
        self.uc.reg_write(SP, sp)
        if self.save:
            # Execute the guest's receiver moves with the frame already allocated.
            self.uc.reg_write(DI, self.owner)
            for start, end in self.save:
                self.uc.emu_start(start, end, count=1)
                eq(self.uc.reg_read(IP), end)
        self.uc.reg_write(self.root_reg, 0 if self.reload_root else self.owner)
        self.uc.reg_write(self.limit_reg, 2**63 - 1)
        self.uc.emu_start(self.start, self.stop, timeout=10000000)
        eq(self.uc.reg_read(IP), self.stop)
        if self.save or self.reload_limit:
            eq(self.uc.reg_read(SP), sp)
            eq(self.uc.reg_read(self.root_reg), self.owner)
        if self.reload_limit:
            eq(self.uc.reg_read(self.limit_reg), 2**63 - 1)
        eq(self.rq(self.texture + 16), 0)
        eq(self.rq(self.ctrl - 8), 0)
        eq(self.rq(self.ctrl + 104), 1)

    def observe_case(self, fail=None, preset=False, limited=False):
        self.fail, self.preset, self.limited = fail, preset, limited
        self.ordered = []
        self.idx = 0
        try:
            self.pump()
        except Stopped:
            eq(self.idx, fail + 1)
        else:
            eq(fail, None)
            eq(self.idx, 8)
            self.pump()
            self.invoke(self.update, self.ctrl)
        self.args.verify(fail, limited)
        return self.ordered


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--require-slice", action="store_true", help="require both filename copies inside the player row body")
    builds = ap.add_mutually_exclusive_group()
    builds.add_argument("--player", type=Path)
    builds.add_argument("--previous-gstrings", type=Path, help="require earlier conversions and release order")
    args = ap.parse_args()
    if args.require_slice and not args.player:
        ap.error("--require-slice requires --player")
    if not __debug__:
        raise SystemExit("Run without -O to retain the imported oracle checks")
    cases = [(None, preset, limited) for preset in [False, True] for limited in [False, True]] + [
        (i, False, False) for i in range(8)
    ]
    count = 0
    for flags in cases:
        expected = Row().case(*flags)
        count += len(expected)
        if args.player or args.previous_gstrings:
            m = Browser(args.player or args.previous_gstrings, previous_gstrings=bool(args.previous_gstrings))
            try:
                eq(m.observe_case(*flags), expected)
                if args.require_slice:
                    eq(len(m.slice_copies), 2)
                    eq(len({pc for pc, _, _ in m.slice_copies}), 2)
            except Exception:
                print(hex(m.uc.reg_read(IP)), m.ordered)
                raise
    eq((len(cases), count), (12, 406))
    print(len(cases), "cases", count, "observations")
    if args.player or args.previous_gstrings:
        print("row text and buffer lifetimes", "previous &GString" if args.previous_gstrings else "&String")


if __name__ == "__main__":
    main()
