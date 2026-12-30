#!/usr/bin/env python3
"""Compare save_screenshot, permission callbacks and message expiry in Linux ELFs.

Execute the button entry and the media prefix of INode::process in Unicorn. The
game's screen map, paths, log formatting, time comparisons and control writes
are real. All clocks, object handles, permissions and Godot calls are synthetic.
No display, filesystem writes, album dispatch, video encoding or game ticks.
Feed both sets of flags to the same original play panel to isolate their effect.
"""

import argparse
import struct
import subprocess
from collections import Counter
from pathlib import Path
from typing import NamedTuple

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_OP_REG, X86_REG_RIP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

from gdext_layout import linux_player_layout
from linux_oracle import REF_DIR, emu
from play_screen_process_oracle import Panel, events
from player_machine import CX, DI, DX, IP, R8, R9, SI, SP, Machine, player_elf_machines, rustc_196


REFERENCE = REF_DIR / "game/libgraphwarrust.so"
PERMISSION = "android.permission.WRITE_EXTERNAL_STORAGE"
MASK = (1 << 64) - 1
COMMAND = b"save_screenshot"
HASH = "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&str>"


def words(*args):
    return struct.pack(f"<{len(args)}Q", *args)


def equal(actual, wanted, where):
    if actual != wanted:
        raise AssertionError((where, "observed", actual, "expected", wanted))


class Control(NamedTuple):
    countdown: int | None
    waiting: int
    deadline: tuple | None


class Step(NamedTuple):
    calls: list
    after: Control
    flags: tuple
    logs: tuple


def player_shift(machine, callback):
    """Validate the root layout from the callback's waiting = false store."""
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    limit = min(pc for pc, _ in machine.symbols if pc > callback)
    stores = []
    for ins in cs.disasm(machine.rd(callback, limit - callback), callback):
        if ins.mnemonic == "ret":
            break
        if ins.mnemonic != "mov":
            continue
        dst, src = ins.operands
        if (
            dst.type == X86_OP_MEM
            and dst.size == 1
            and src.type == X86_OP_IMM
            and src.imm == 0
            and dst.mem.disp in (0x203, 0x1703)
        ):
            stores.append(dst.mem.disp)
    codecs = any(name.endswith("::GraphwarVideoWriter>::new") for _, name in machine.symbols)
    equal(stores, [0x1703 if codecs else 0x203], "unknown player root layout")
    return stores[0] - 0x203


def legacy_hash(machine, path):
    """Locate the string hash by its input in the 1.96 viewport getter."""
    comment = subprocess.check_output(["readelf", "-p", ".comment", path], text=True)
    assert "rustc version 1.96.0 (ac68faa20 2026-05-25)" in comment, comment
    pc = machine.pick("::MediaCaptureHost>::viewport_image")
    end = min(p for p, _ in machine.symbols if p > pc)
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    code = list(cs.disasm(machine.rd(pc, end - pc), pc))
    hashes = machine.sites("core::hash::BuildHasher::hash_one")
    [i] = [
        n for n, ins in enumerate(code)
        if ins.mnemonic == "call"
        and ins.operands[0].type == X86_OP_IMM
        and ins.operands[0].imm in hashes
    ]
    assert i >= 3
    # Without a display query the getter still holds the root in rsi.
    # LLVM stages the key in rax until it has preserved the receiver.
    if code[i - 1].mnemonic == "mov" and code[i - 1].op_str == "rsi, rax":
        assert i >= 5
        seed, key, size, save, _ = code[i - 5 : i]
        equal((save.mnemonic, save.op_str), ("mov", "r14, rsi"), "saved root")
        base, key_reg = "rsi", "rax"
    else:
        seed, key, size = code[i - 3 : i]
        base, key_reg = "r14", "rsi"
    equal((seed.mnemonic, seed.op_str.split(",")[0]), ("lea", "rdi"), "hash receiver")
    equal(seed.operands[1].type, X86_OP_MEM, "hash seed operand")
    equal(seed.reg_name(seed.operands[1].mem.base), base, "screen map receiver")
    equal((seed.operands[1].mem.disp, seed.operands[1].mem.index), (0x158, 0), "screen seed")
    equal((key.mnemonic, key.op_str.split(",")[0]), ("lea", key_reg), "hash input")
    equal(key.operands[1].type, X86_OP_MEM, "hash key operand")
    equal(key.operands[1].mem.base, X86_REG_RIP, "RIP-relative string")
    equal(machine.rd(key.address + key.size + key.operands[1].mem.disp, 10), b"PlayScreen", "key")
    equal((size.mnemonic, size.op_str), ("mov", "edx, 0xa"), "key length")
    return code[i].operands[0].imm


def button_edges(machine, pc, width, none=-1):
    """Validate the receiver tag test and return its Some/None successors.

    LLVM can duplicate this test before and after clearing a stale deadline.
    Accept inverted branches only when both paths still lead to the same code.
    """
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    code = cs.disasm(machine.rd(pc, 32), pc)
    test = next(code)
    tag = None
    if test.mnemonic == "mov":
        reg, mem = test.operands
        equal((reg.type, reg.size, width), (X86_OP_REG, 8, 8), "button_rx load")
        tag = reg.reg
        test = next(code)
        lhs = test.operands[0]
        equal((lhs.type, lhs.size, lhs.reg), (X86_OP_REG, 8, tag), "button_rx register")
    else:
        mem = test.operands[0]
        equal(width, 4, "button_rx direct compare")
    equal((mem.type, mem.size), (X86_OP_MEM, width), "button_rx operand")
    equal((mem.mem.disp, mem.mem.index), (0x90, 0), "button_rx field")
    rhs = test.operands[1]
    equal((test.mnemonic, rhs.type, rhs.imm), ("cmp", X86_OP_IMM, none), "button_rx None")
    branch = next(code)
    # Some inlined receivers copy the root to a callee-saved register here.
    if branch.mnemonic == "mov":
        dst, src = branch.operands
        equal((dst.type, dst.size), (X86_OP_REG, 8), "button_rx root destination")
        equal((src.type, src.size, src.reg), (X86_OP_REG, 8, mem.mem.base), "button_rx root copy")
        assert dst.reg != tag, "button_rx register overwritten"
        branch = next(code)
    assert branch.mnemonic in ("je", "jne") and branch.operands[0].type == X86_OP_IMM
    taken = branch.operands[0].imm
    fall = next(code)
    other = fall.address
    if fall.mnemonic == "jmp":
        equal(fall.operands[0].type, X86_OP_IMM, "button_rx fallthrough")
        other = fall.operands[0].imm
    assert taken != other
    return (other, taken) if branch.mnemonic == "je" else (taken, other)


def standalone_png(machine, frame, end):
    """Recognize the 1.96 cdylib with a direct generic call and specialized holder."""
    ty = "gw2_rebuild::graphwar_root_node"
    button = machine.one(f"{ty}::process_button_pressed::<{ty}::GraphwarRootNode>")
    holder = machine.pick("::MediaCaptureHost>::call_album_holder")
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True

    def calls(code, target):
        return [
            i for i, ins in enumerate(code)
            if ins.mnemonic == "call" and ins.operands[0].type == X86_OP_IMM
            and ins.operands[0].imm == target
        ]

    def moves(seq, *args):
        equal([(ins.mnemonic, ins.op_str) for ins in seq], [("mov", op) for op in args], "PNG ABI")

    # The frame reuses the receiver's string slot for the generic result.
    code = list(cs.disasm(machine.rd(frame, end - frame), frame))
    [i] = calls(code, button)
    [recv] = calls(code, machine.pick("::mpmc::Receiver<alloc::string::String>>::try_recv"))
    equal(recv, i - 9, "try_recv before dispatch")
    moves(code[recv - 2 : recv], "rdi, r15", "rsi, r14")
    moves(
        code[i - 5 : i],
        "r13, qword ptr [rsp + 8]",
        "rcx, qword ptr [rsp + 0x10]",
        "rdi, r15",
        "rsi, qword ptr [rsp + 0x28]",
        "rdx, r13",
    )
    moves(code[7:8], "qword ptr [rsp + 0x28], rdi")
    moves(code[recv - 12 : recv - 11], "rax, qword ptr [rsp + 0x28]")
    rx = code[recv - 11]
    equal((rx.mnemonic, rx.op_str), ("lea", "r14, [rax + 0x90]"), "PNG receiver")
    moves(code[recv - 10 : recv - 9], "r15, rsp")
    jump = code[recv - 6]
    equal((jump.mnemonic, jump.op_str), ("jmp", hex(code[recv - 2].address)), "PNG dispatch")
    moves(code[recv + 1 : recv + 2], "r12, qword ptr [rsp]")

    # Both platform branches pass the path directly after the holder name.
    sites = calls(code, holder)
    equal(len(sites), 2, "platform holder calls")
    for index in sites:
        moves(code[index - 3 : index], "rdi, rbx", "rcx, r15", "r8, r12")
    returns = {code[k].address + code[k].size for k in sites}
    end = min(pc for pc, _ in machine.symbols if pc > holder)
    code = list(cs.disasm(machine.rd(holder, end - holder), holder))
    moves(code[8:10], "qword ptr [rsp + 0x58], rcx", "qword ptr [rsp + 0x60], r8")
    [i] = calls(code, machine.pick("::Object>::call_deferred::<&str>"))
    load = code[i - 6]
    equal((load.mnemonic, load.op_str.split(",")[0]), ("lea", "rdx"), "album method")
    arg = load.operands[1]
    assert arg.type == X86_OP_MEM and arg.mem.base == X86_REG_RIP and not arg.mem.index
    equal(
        [(ins.mnemonic, ins.op_str) for ins in code[i - 5 : i - 3]],
        [("lea", "rdi, [rsp + 0x18]"), ("lea", "rsi, [rsp + 0x68]")],
        "deferred holder",
    )
    moves(code[i - 3 : i], "r8, rsp", "ecx, 0x16", "r9d, 1")
    method = machine.rd(load.address + load.size + arg.mem.disp, 22).decode()
    equal(method, "publish_image_to_album", "specialized method")
    return button, method, returns


class Probe:
    # Clip reuses hooks on an already initialized v0 player.
    legacy = False
    generic = None  # Its extra result argument makes Probe.button callers incompatible.

    def __init__(self, path=None):
        self.original = path is None
        m = self.m = Machine(path or REFERENCE, reference=self.original)
        self.root = m.alloc(0x1800)
        self.panel = m.alloc(0xC0)
        self.logger = m.alloc(0x60)
        self.strings = []
        self.command = m.alloc(len(COMMAND))
        m.wr(self.command, COMMAND)
        self.stop_pcs = set()
        self.stop_pc = None
        self.boundary = None
        if self.original:
            equal(m.rq(0x9BAC98), 0x3C2530, "relocation control")
            # Inspect the original None locations statically. No null image handle is executed.
            equal(m.rq(0x9BA870), 0x925410, "Option::unwrap failure")
            equal(m.rd(0x2A8EAD, 43), b"called `Option::unwrap()` on a `None` value", "panic text")
            for location, column in ((0x951948, 68), (0x951960, 91), (0x951978, 112)):
                p, n, line, col = struct.unpack("<QQII", m.rd(location, 24))
                equal((m.rd(p, n), line, col), (b"src/graphwar_root_node.rs", 929, column), "location")
            self.button, self.frame, self.callback = 0x3B0830, 0x3A5760, 0x3B4EC0
            self.hi = self.root + 0x1500
            self.ns_none = 1_000_000_000
            binding, initialized = m.rq(0x9BA6B0), 0x14F0
            hash_one = 0x47DAA0
            rtti = (
                0x4072A0,
                0x407B20,
                0x406250,
                0x4074D0,
                0x4069A0,
                0x407BD0,
                0x405D20,
                0x406F60,
                0x4079B0,
                0x4066C0,
            )
            # The original reaches the summary/video gate after the expiry test.
            m.uc.hook_add(UC_HOOK_CODE, self.stop, begin=0x3A619C, end=0x3A619C)
        else:
            self.legacy = any(
                n.endswith("::GraphwarRootNode::process_button_pressed") for _, n in m.symbols
            )
            root = "::GraphwarRootNode::" if self.legacy else "::GraphwarRootNode>::"
            self.frame = m.pick(
                "::GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::process"
            )
            self.frame_end = min(pc for pc, _ in m.symbols if pc > self.frame)
            self.callback = m.pick(root + "request_permissions_result")
            self.hi = self.root + player_shift(m, self.callback)
            # The producer determines niches independently of Rust symbol mangling.
            old = rustc_196(path)
            self.rx_none = 3 if old else -1
            self.ns_none = 1_000_000_000 if old else 0xFFFFFFFF
            suffix = root + "process_button_pressed"
            if old and not self.legacy and not any(name.endswith(suffix) for _, name in m.symbols):
                equal(self.hi, self.root, "standalone PNG requires a non-video player")
                self.generic, self.album_method, self.album_returns = standalone_png(
                    m, self.frame, self.frame_end
                )
                self.command_out = m.alloc(24)
            else:
                self.button = m.pick(suffix)
            if self.legacy:
                equal(self.hi, self.root, "legacy probe only covers non-video players")
                hash_one = legacy_hash(m, path)
                static = m.pick("::BindingStorage::storage::BINDING")
                self.layout = linux_player_layout(m, path, static)
            else:
                hash_one = m.sites(HASH)[0]
                self.layout = linux_player_layout(m, path)
            binding, initialized = self.layout.binding, self.layout.live
            suffix = "::RawGd<T>::check_rtti" if self.legacy else ">>::check_rtti"
            rtti = {pc for pc, name in m.symbols if name.endswith(suffix)}
            assert rtti, "no RTTI checks"
            # Stop on the first actual button_rx read, regardless of register allocation.
            rx = self.root + 0x90
            m.uc.hook_add(UC_HOOK_MEM_READ, self.stop, begin=rx, end=rx + 15)
        for pc in rtti:
            self.hook(pc, lambda u: 0)
        drop = m.alloc(8)
        m.wr(binding + initialized, b"\1")
        m.wr(binding + 0x11E0, words(drop))
        self.hook(drop, lambda u: 0)
        self.screen_map(hash_one)
        self.endpoints()
        flag = self.panel + 0xA2
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.refresh, begin=flag, end=flag)
        m.uc.ctl_flush_tb()

    def stop(self, u, *args):
        pc = u.reg_read(IP)
        boundary = pc
        if not self.original:
            kind, addr, width, *_ = args
            equal((kind, addr), (UC_MEM_READ, self.root + 0x90), "button_rx read")
            present, absent = button_edges(self.m, pc, width, self.rx_none)
            assert all(self.frame <= p < self.frame_end for p in (pc, present, absent))
            boundary = (width, present, absent)
        if self.boundary is None:
            self.boundary = boundary
        equal(boundary, self.boundary, "media boundary")
        self.stop_pc = pc
        if pc not in self.stop_pcs:
            self.stop_pcs.add(pc)
            print(
                "button",
                hex(self.generic or self.button),
                "callback",
                hex(self.callback),
                "process",
                hex(self.frame),
                "stop",
                hex(pc),
            )
        self.hit = True
        u.reg_write(IP, self.m.RET_SENTINEL)
        u.emu_stop()

    def refresh(self, u, access, addr, size, value, data):
        # The reference releases clear()'s RefMut, then sets toggle_dirty before
        # invalidating the deadline. Compare the root state at the actual store.
        equal((addr, size, value), (self.panel + 0xA2, 1, 1), "panel refresh write")
        self.record("refresh", self.m.rq(self.panel + 16))

    def hook(self, pc, action):
        m = self.m
        assert pc and pc not in m.hooks, hex(pc)
        m.hooks[pc] = action
        m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)

    def screen_map(self, hash_one):
        m = self.m
        key = m.alloc(16)
        m.wr(key, b"PlayScreen")
        h = m.invoke(hash_one, self.hi + 0x158, key, 10)
        self.ctrl = ctrl = m.alloc(8 * 40 + 24) + 8 * 40
        i = h & 7
        m.wr(ctrl, b"\xff" * 24)
        for offset in (0, 16):
            m.wr(ctrl + i + offset, bytes([h >> 57]))
        m.wr(ctrl - 40 * (i + 1), words(10, key, 10, 41, 42))
        self.full = m.rd(ctrl, 24)

    def endpoints(self):
        m = self.m

        def method(name):
            if self.legacy and name.startswith("::") and " as " not in name:
                return name.removesuffix("::<&str>").replace(">::", "::", 1)
            return name

        def choose(ref, name, fn):
            self.hook(ref if self.original else m.pick(method(name)), fn)

        def slot(addr, name, fn):
            choose(m.rq(addr) if self.original else None, name, fn)

        def singleton(u):
            u.reg_write(DX, 8)
            return 7

        def permission(u):
            self.record("permission", self.permit)
            return self.permit

        def object_call(kind, src, dst):
            def result(u):
                equal(m.rq(u.reg_read(SI)), src, kind)
                self.record(kind)
                m.wr(u.reg_read(DI), words(1, dst, dst))

            return result

        def panel_call(action):
            def observe(u):
                offset = 0x50 if action == "clear" else 24
                equal(u.reg_read(DI), self.panel + offset, action)
                equal(m.rq(self.panel + 16), MASK, action + " requires RefMut")
                if action == "debug":
                    self.record(action, self.rust(u.reg_read(SI)))
                else:
                    self.record(action)

            return observe

        def save(u):
            equal(m.rq(u.reg_read(DI)), 3, "synthetic image")
            self.record("png", self.arg(u, SI, DX))
            return self.error

        def clock(u):
            self.record("system")
            u.reg_write(DX, 456_000_000)
            return self.second

        def instant(u):
            now = next(self.times)
            self.record("instant", now)
            u.reg_write(DX, now[1])
            return now[0]

        def system_dir(u):
            self.record("dir", u.reg_read(SI), u.reg_read(DX) & 255)
            return self.token(self.pictures)

        def os_name(u):
            self.record("os", self.platform)
            return self.token(self.platform)

        def globalize(u):
            self.record("globalize", self.arg(u, SI, DX))
            return self.token("/synthetic/library/")

        def display(u):
            dst = m.rq(u.reg_read(SI))
            data = (self.rust(dst) + self.strings[m.rq(u.reg_read(DI)) - 1]).encode()
            cap = m.rq(dst)
            buf = m.new(len(data), 1) if data else 1
            if cap:
                m.discard(m.rq(dst + 8), cap, 1)
            m.wr(buf, data)
            m.wr(dst, words(len(data), buf, len(data)))
            return 0

        slot(0x9BA748, "::Os as godot_core::obj::traits::Singleton>::singleton", singleton)
        slot(0x9BAA40, "::ProjectSettings as godot_core::obj::traits::Singleton>::singleton", singleton)
        slot(0x9BAA70, "::Os>::request_permissions", permission)
        slot(
            0x9BAA60,
            "::CanvasItem>::queue_redraw",
            lambda u: self.record("redraw", m.rq(u.reg_read(DI))),
        )
        slot(0x9BA8A0, "::Node>::get_viewport", object_call("viewport", 41, 1))
        slot(0x9BA8A8, "::Viewport>::get_texture", object_call("texture", 1, 2))
        slot(0x9BA8B0, "::Texture2D>::get_image", object_call("image", 2, 3))
        slot(
            0x9BA8B8,
            "::RefCounted>::unreference",
            lambda u: self.record("release", m.rq(u.reg_read(DI))) or 0,
        )
        slot(0x9BAA38, "::Os>::get_system_dir_full", system_dir)
        slot(0x9BA8E0, "::Os>::get_name", os_name)
        slot(0x9BA8C0, "<std::time::SystemTime>::now", clock)
        slot(0x9BA8F8, "<std::time::Instant>::now", instant)
        slot(
            0x9BA8E8,
            "<godot_core::builtin::strings::gstring::GString as core::fmt::Display>::fmt",
            display,
        )
        slot(0x9BA908, "::RichTextLabel>::clear", panel_call("clear"))
        choose(0x3D93C0, "::GraphwarPlayScreenControl>::append_debug_text", panel_call("debug"))
        choose(0x3D9B50, "::GraphwarPlayScreenControl>::enable_replay_buttons", panel_call("enable"))
        choose(0x3D9E40, "::GraphwarPlayScreenControl>::disable_replay_buttons", panel_call("disable"))
        choose(0x39F290, "::ProjectSettings>::globalize_path::<&str>", globalize)
        choose(
            0x3EA170,
            "::DirAccess>::make_dir_recursive_absolute::<&str>",
            lambda u: self.record("mkdir", self.arg(u, DI, SI)) or 0,
        )
        png = method("::Image>::save_png::<&str>")
        if self.original or any(name.endswith(png) for _, name in m.symbols):
            choose(0x3EBE50, png, save)
        else:
            self.inline_png(method)
        if self.original:
            for pc in (0x3A0810, 0x41D110, 0x447D10, 0x3BB810, 0x47FB90, m.rq(0x9BA720)):
                self.hook(pc, lambda u: 1)

            def lookup(u):
                self.holder = self.arg(u, CX, R8)
                m.wr(u.reg_read(DI), words(1, 77, 78))

            def publish(u):
                assert u.reg_read(R9) == 1 and m.rq(u.reg_read(SI)) == 77
                path = self.strings[m.rq(u.reg_read(R8) + 8) - 1]
                self.record("publish", self.holder, self.arg(u, DX, CX), path)
                m.wr(u.reg_read(DI), words(0, 0, 0))

            self.hook(0x3ACB00, lookup)
            self.hook(m.rq(0x9BA9B0), lambda u: self.token(self.arg(u, DI, SI)))
            self.hook(0x3EDEB0, lambda u: m.wr(u.reg_read(DI), words(4, u.reg_read(SI), 0)))
            self.hook(0x39FE10, publish)
        else:

            def headless(u):
                equal(self.strings[m.rq(u.reg_read(DI)) - 1], "X11", "synthetic display")
                a = u.reg_read(SI)
                equal(m.rd(m.rq(a), m.rq(a + 8)), b"headless", "display guard")
                return 0

            def holder(u):
                if self.generic is not None:
                    assert m.rq(u.reg_read(SP)) in self.album_returns
                    self.record("publish", self.arg(u, SI, DX), self.album_method, self.arg(u, CX, R8))
                    return
                path = m.rd(u.reg_read(R9), m.rq(u.reg_read(SP) + 8)).decode()
                self.record("publish", self.arg(u, SI, DX), self.arg(u, CX, R8), path)

            self.hook(
                m.pick("::DisplayServer as godot_core::obj::traits::Singleton>::singleton"), singleton
            )
            self.hook(m.pick(method("::DisplayServer>::get_name")), lambda u: self.token("X11"))
            self.hook(m.pick("::GString as core::cmp::PartialEq<&str>>::eq"), headless)
            self.hook(m.pick("::MediaCaptureHost>::call_album_holder"), holder)

    def inline_png(self, method):
        """Supply the Godot ptrcall when Image::save_png is inlined.

        Leave the actual path, Error conversion, as_str and log formatting in
        the guest. Only the save_png method slot gets a synthetic binding.
        """
        m = self.m
        start = m.pick("::MediaCaptureHost>::save_png")
        end = min(pc for pc, _ in m.symbols if pc > start)
        scene = self.layout.table("scene")
        lazy = self.layout.mode == "lazy"
        if lazy:
            m.wr(scene, words(1, 0))
            value = m.alloc(8)
            m.wr(value, words(71))

            def hit(u):
                equal(m.rq(u.reg_read(SP)), after, "PNG cache caller")
                equal(u.reg_read(SI), scene + 0x50, "Scene cache")
                equal(m.rq(scene + 8), MASK, "exclusive cache borrow")
                key = u.reg_read(DX)
                equal((m.rq(key + 8), m.rq(key + 24)), (5, 8), "PNG key lengths")
                equal(m.rd(m.rq(key), 5), b"Image", "PNG class")
                equal(m.rd(m.rq(key + 16), 8), b"save_png", "PNG method")
                equal(m.rq(key + 32), 0x7DF6C027, "PNG method hash")
                out = u.reg_read(DI)
                m.wr(out, words(0, value + 8))
                return out

            # Legacy names erase the key type. Resolve only the call inside
            # save_png, then verify its receiver and complete key at runtime.
            if self.legacy:
                entries = m.sites(
                    "hashbrown::rustc_entry::<impl hashbrown::map::HashMap<K,V,S,A>>::rustc_entry"
                )
            else:
                entries = {
                    pc
                    for pc, name in m.symbols
                    if "::lazy_keys::ClassMethodKey," in name and name.endswith(">::rustc_entry")
                }
            md = Cs(CS_ARCH_X86, CS_MODE_64)
            md.detail = True
            calls = []
            for ins in md.disasm(m.rd(start, end - start), start):
                if ins.mnemonic != "call":
                    continue
                arg = ins.operands[0]
                ret = ins.address + ins.size
                if arg.type == X86_OP_IMM:
                    target = arg.imm
                elif arg.type == X86_OP_MEM and arg.mem.base == X86_REG_RIP:
                    target = m.relative_slots.get(ret + arg.mem.disp)
                else:
                    continue
                if target in entries:
                    calls.append((ret, target))
            equal(len(calls), 1, "lazy method cache lookup")
            [(after, entry)] = calls
            self.hook(entry, hit)
        else:
            table = m.alloc(0x16968)
            m.wr(self.layout.eager_ptr_slot("scene"), words(table))
            m.wr(table + 0x16960, words(71))

        def argument(u):
            assert start <= m.rq(u.reg_read(SP)) < end
            m.wr(u.reg_read(DI), words(0, self.token(self.arg(u, SI, DX))))

        def image(u):
            if lazy:
                equal(m.rq(scene + 8), 0, "released Scene cache borrow")
            equal(m.rq(u.reg_read(DI)), 3, "synthetic image")
            return 3

        def ptrcall(u):
            equal((u.reg_read(DI), u.reg_read(SI)), (71, 3), "Image.save_png")
            token = m.rq(m.rq(u.reg_read(DX)))
            equal(token, len(self.strings), "PNG path argument")
            self.record("png", self.strings[token - 1])
            m.wr(u.reg_read(CX), words(self.error))

        self.hook(m.pick(method("::BindingStorage>::ensure_main_thread")), lambda u: 0)
        self.hook(m.pick(method("::Image>::__validated_obj")), image)
        into_arg = (
            "<&str as godot_core::meta::args::as_arg::AsArg<"
            "godot_core::builtin::strings::gstring::GString>>::into_arg"
        )
        self.hook(m.one(into_arg), argument)
        self.hook(m.pick("::signature::dispatch_class_ptrcall"), ptrcall)

    def reset(
        self,
        *,
        platform="Linux",
        error=0,
        panel=True,
        screen=True,
        plane=True,
        mode=1,
        pictures="/synthetic/图",
        second=1_735_689_600,
    ):
        m, h = self.m, self.hi
        self.platform, self.error = platform, error
        self.pictures, self.second = pictures, second
        self.strings.clear()
        m.wr(self.root, bytes(0x1800))
        if h != self.root:
            # No active writer. The original and the player use different niches.
            m.wr(self.root + 0xC8, words(1 << 63 if self.original else MASK))
        m.wr(self.panel, bytes(0xC0))
        m.wr(self.panel, words(3, 1, 0))
        m.wr(self.panel + 0xA0, bytes([mode, 1, 0, 0, 4]))
        m.wr(self.logger, words(3, 1, 0, 0, 8, 0))
        m.wr(h + 0x1B0, words(self.logger))
        m.wr(h + 0x1C8, words(self.panel if panel else 0))
        m.wr(self.ctrl, self.full if screen else bytes([255]) * 24)
        m.wr(h + 0x138, words(self.ctrl, 7, 7 - int(screen), int(screen)))
        m.wr(h + 0xD8, struct.pack("<I", self.ns_none))
        m.wr(h + 0x204, b"\4\4")
        if plane:
            m.wr(self.root + 0x20, words(1, 51, 52))

    def record(self, *call):
        self.calls.append((call, self.control()))

    def arg(self, u, ptr, size):
        return self.m.rd(u.reg_read(ptr), u.reg_read(size)).decode()

    def token(self, value):
        self.strings.append(value)
        return len(self.strings)

    def rust(self, p):
        cap, buf, n = struct.unpack("<QQQ", self.m.rd(p, 24))
        assert n <= cap < 8192, (cap, n)
        return self.m.rd(buf, n).decode() if n else ""

    def logs(self):
        base, count = struct.unpack("<QQ", self.m.rd(self.logger + 32, 16))
        assert count < 32, count
        return tuple(self.rust(base + i * 24) for i in range(count))

    def control(self):
        m, h = self.m, self.hi
        present, count, sec, ns = struct.unpack("<IIQI", m.rd(h + 0xC8, 20))
        waiting = m.rd(h + 0x203, 1)[0]
        assert present <= 1 and waiting <= 1 and (ns == self.ns_none or ns < 10**9)
        return Control(count if present else None, waiting, (sec, ns) if ns != self.ns_none else None)

    def step(self, op):
        m = self.m
        self.calls = []
        self.hit = False
        if isinstance(op, tuple):
            self.times = iter(op if isinstance(op[0], tuple) else (op, op))
            m.invoke(self.frame, self.root)
        elif op in ("ask", "yes"):
            self.permit = int(op == "yes")
            args = (self.root, self.command, len(COMMAND))
            if self.generic is None:
                m.invoke(self.button, *args)
            else:
                m.wr(self.command_out, b"\xa5" * 24)
                m.invoke(self.generic, self.command_out, *args)
                equal(m.rd(self.command_out, 1), b"\x1d", "SaveScreenshot tag")
        elif op in ("deny", "grant"):
            m.invoke(self.callback, self.root, self.token(PERMISSION), int(op == "grant"))
        else:
            raise ValueError(op)
        equal(self.hit, isinstance(op, tuple), "frame boundary")
        equal((m.rq(self.panel + 16), m.rq(self.logger + 16)), (0, 0), "outstanding borrows")
        return Step(self.calls, self.control(), tuple(m.rd(self.panel + 0xA0, 5)), self.logs())


def cases():
    regular = ["yes", (100, 0), (100, 1), (103, 1), (103, 2)]
    yield "ok", {}, regular
    yield "recent", dict(mode=0), regular
    yield "error", dict(error=13), regular
    yield "without screen", dict(screen=False), regular
    yield "without plane", dict(plane=False), regular
    yield "without panel", dict(panel=False), regular
    yield "Android", dict(platform="Android", second=7, error=13), regular
    yield "iOS", dict(platform="iOS"), regular
    yield "Windows", dict(platform="Windows", pictures="C:/Pictures"), regular
    yield "trailing slash", dict(platform="macOS", pictures="/synthetic/图/", error=20), regular
    yield "twice in one frame", {}, ["yes"] + regular
    yield "rearm at zero", {}, ["yes", (99, 0)] + regular
    yield "pending", {}, ["ask", (100, 0), (100, 1), (200, 0)]
    yield "denied", {}, ["ask", (100, 0), (100, 1), "deny", (100, 2), (103, 2), (103, 3)]
    yield "granted early", {}, ["ask", "grant"] + regular[1:]
    yield "rearm permit", {}, ["ask", (99, 0), "yes", (100, 0), (100, 1), "grant", (100, 2), (103, 3)]
    yield "two callbacks", {}, ["ask", "ask", "grant", (100, 0), (100, 1), "deny", (103, 2)]
    yield "old deadline replaced", {}, regular[:3] + ["yes", (103, 0), (103, 2), (106, 2), (106, 3)]
    yield "old expiry pending", {}, regular[:3] + ["ask", (103, 1), (103, 2), "grant", (103, 3)]
    yield "same Unix second", {}, regular[:3] + ["yes", (100, 2), (100, 3), (103, 4)]
    # The two Instant reads within a single process() call need not agree.
    yield "slow enable", {}, regular[:2] + [((100, 1), (103, 2)), (104, 0)]


def panel_output(flags):
    """Replay one set of flags without a tick, state change or function event."""
    previous = emu.SO
    try:
        emu.SO = str(REFERENCE)
        panel = Panel()
    finally:
        emu.SO = previous
    panel.feed(list(events()))
    view, _, refresh, event, last = flags
    panel.wr(panel.cells["GameState"] + 0x138, bytes([last]))
    operations = panel.run(view=view, dirty=event, toggle=refresh, last=last)
    equal(panel.rd(panel.ctrl + 0x88, 5), bytes([view, 1, 0, 0, last]), "consumed panel flags")
    return [(name, *args[:2]) for name, args, _ in operations if name in ("clear", "entry")]


def validate_reference(label, options, rows):
    """Guard the control observations independently of the player comparison."""
    calls = [(op, state) for row in rows for op, state in row.calls]
    paths = [op[1] for op, _ in calls if op[0] == "png"]
    expected = (
        0 if label in ("without screen", "pending") else 2 if label.startswith(("old ", "same ")) else 1
    )
    equal(len(paths), expected, label)
    dirty = 0
    for row in rows:
        for i, (op, state) in enumerate(row.calls):
            if op[0] == "refresh":
                equal(op, ("refresh", 0), label)
                equal(row.calls[i - 1], (("clear",), state), label)
                assert i > 0 and state.deadline is not None and row.after.deadline is None
                dirty = 1
            if op[0] == "enable":
                first, second = row.calls[i - 1], row.calls[i + 1]
                equal((first[0][0], second[0][0]), ("instant", "instant"), label)
                start, nanos = first[0][1]
                equal(state, Control(0, 0, (start + 3, nanos)), label)
                equal(second[1], state._replace(countdown=None), label)
        equal(row.flags, (options.get("mode", 1), 1, dirty, 0, 4), label)
    equal(bool(dirty), label not in ("pending", "without panel"), label)
    if label == "ok":
        equal(rows[-2].after, Control(None, 0, (103, 1)), "exact deadline")
        equal(rows[-2].flags[2], 0, "strict expiry")
        equal(rows[-1].after, Control(None, 0, None), "one nanosecond later")
    elif label == "slow enable":
        equal(rows[2].flags[2], 1, "same frame expiry")
        equal(rows[3].calls, [], "one-shot expiry")
    elif label == "pending":
        equal(rows[-1].after, Control(0, 1, None), label)
    elif label == "denied":
        actions = [("disable",), ("redraw", 41), ("redraw", 51)]
        equal(rows[0].calls[2:], [(op, Control(1, 1, None)) for op in actions], label)
        equal(rows[3].after, Control(0, 0, None), label)
    elif label == "rearm permit":
        equal(rows[4].after, Control(0, 1, None), label)
    elif label == "same Unix second":
        equal(paths[0], paths[1], label)
    elif label == "old expiry pending":
        equal(rows[5].after, Control(0, 1, None), label)
    elif label == "old deadline replaced":
        equal(rows[5].after.deadline, (106, 2), label)


def previous_step(row, before, action, deltas):
    """The old proxy published copied state on return and missed the refresh."""
    calls = []
    for call, state in row.calls:
        kind = call[0]
        if kind == "refresh":
            deltas[kind] += 1
            continue
        old = before._replace(countdown=1) if action in ("yes", "ask") else before
        if old != state:
            assert kind in ("disable", "redraw", "enable", "instant", "clear"), (
                action,
                call,
                state,
                old,
            )
            deltas[kind] += 1
        calls.append((call, old))
    mode, names, _, event, last = row.flags
    return Step(calls, row.after, (mode, names, 0, event, last), row.logs)


def compare(observed, expected, where):
    for field in Step._fields:
        a, b = getattr(observed, field), getattr(expected, field)
        if field == "calls":
            equal(len(a), len(b), (where, [v[0] for v in a], [v[0] for v in b]))
            for index, pair in enumerate(zip(a, b)):
                equal(*pair, (where, field, index))
        else:
            equal(a, b, (where, field))


def run(probe, reference=None, previous=False, trace=False):
    samples = {}
    counts = Counter()
    deltas = Counter()
    for label, options, actions in cases():
        probe.reset(**options)
        rows = []
        for index, action in enumerate(actions):
            before = probe.control()
            try:
                row = probe.step(action)
            except Exception:
                print(label, index, action, hex(probe.m.uc.reg_read(IP)), probe.calls)
                raise
            if trace:
                print(label, index, action, row)
            if reference is not None:
                expected = reference[label][index]
                if previous:
                    expected = previous_step(expected, before, action, deltas)
                compare(row, expected, (label, index, action))
            rows.append(row)
        if reference is None:
            validate_reference(label, options, rows)
        if label in ("ok", "recent"):
            output = panel_output(rows[-1].flags)
            wanted = [("clear",)]
            if label == "ok":
                wanted.extend([("entry", "P11", "x+11"), ("entry", "P7", "x+7")])
            equal(output, [] if previous else wanted, label)
            print("reference panel with", label, "flags", rows[-1].flags, output)
        samples[label] = rows
        counts["steps"] += len(rows)
        counts.update(call[0] for row in rows for call, _ in row.calls)
    print(
        "cases",
        len(samples),
        "steps",
        counts["steps"],
        "PNG calls",
        counts["png"],
        "expiry refreshes",
        counts["refresh"],
    )
    if previous:
        equal(len(probe.stop_pcs), 1, "previous media boundary")
        assert {"disable", "redraw", "enable", "instant", "refresh"} <= deltas.keys(), deltas
        print("previous differences by observation", dict(deltas))
    elif reference is not None:
        print("player matches reference")
    return samples


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path, action="append", default=[], help="old release player")
    parser.add_argument("--player", type=Path, action="append", default=[], help="strict release player")
    parser.add_argument(
        "--trace", action="store_true", help="print calls, root state and panel flags per step"
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("asserts required")
    if any(arch != 62 for arch in player_elf_machines(args.previous, args.player).values()):
        parser.error("requires Linux x86-64 players")
    reference = run(Probe(), trace=args.trace)
    for path in args.previous:
        run(Probe(path), reference, previous=True, trace=args.trace)
    for path in args.player:
        run(Probe(path), reference, trace=args.trace)


if __name__ == "__main__":
    main()
