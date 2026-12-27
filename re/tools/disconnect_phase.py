#!/usr/bin/env python3
"""Compare the Linux root's Disconnected branch with a symbolized player.

Start at the phase query after the other frame controls. Keep the real client
registry, state lookup, recorder access, String clone, inline stop sequence and
popup lookup. Hook storage, transport, destructors, service endpoints and Godot.
A missing label stops at the first instruction of Option::unwrap_failed. No
network, files, unwinding, game processes or audio/video devices are involved.
"""

import argparse
import struct
from collections import Counter
from itertools import product
from pathlib import Path
from typing import NamedTuple

from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_OP_REG, X86_REG_RSP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
from unicorn import x86_const as regs

from campaign_dispatch import function_insns, words
from check_save_level_oracle import Gate, HIGH
from linux_oracle import SHA256
from module_registration import start_recorder
from player_client_machine import PlayerRoom
from player_machine import CX, DI, DX, IP, SI, SP, R8, rustc_196
from setup_pair import WRITER

MASK = 2 * HIGH - 1
SCREEN = b"DisconnectedPopUp"
LABEL = b"DisconnectedLabel"
DEFAULT = "You have been disconnected."
CUSTOM = "断线 🚀 / bridge"
ROOT_HANDLE, POPUP_HANDLE, LABEL_HANDLE = (61, 1061), (62, 1062), (63, 1063)
RECORDER = "gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder"


def eq(actual, expected, name=""):
    if actual != expected:
        raise AssertionError((name, actual, expected))


def one(items):
    (value,) = set(items)
    return value


class Case(NamedTuple):
    mode: int = 2
    old: int = 5
    reason: str | None = CUSTOM
    replay: bool = True
    services: bool = True
    popup: str = "full"
    label: bool = True
    late: int | None = None
    vanish: bool = False
    socket: bool = False


class Reference(Gate):
    def lookup(self, u, pc):
        # Gate's own initial lookup assertion belongs to check_save_level.
        eq((u.reg_read(DI), self.rq(self.modules + 16)), (self.modules + 24, 1))


class Probe:
    def __init__(self, path=None, *, previous=False):
        self.previous = previous
        self.orig = path is None
        self.rust196 = self.orig or rustc_196(path)
        self.none_phase = 8 if self.rust196 else 255
        self.active = False
        if self.orig:
            m = self.m = Reference()
            self.root, self.be, self.gsm, self.mods = m.root, m.be, m.gsm, m.modules
            self.rec = m.rc(56)
            eq(m.types[0x469C70], ("GraphwarGameRecorder", 56, 0x46AEA0))
            m.wq(m.modules + 16, MASK)
            m.add_module(m.modules, 0x469C70, self.rec)
            m.wq(m.modules + 16, 0)
            self.start, self.end = 0x3A6B74, 0x3A8A10
            self.regs = {regs.UC_X86_REG_RBX: self.root}
            self.spill = 0xA8
            self.stop_pc = 0xDEADBEEF
            self.none_server, self.none_lan, self.none_reason = 4, HIGH + 1, HIGH
            bias = 0x1500
            self.hash_pc = 0x47DAA0
        else:
            m = self.m = PlayerRoom(path, 12345)
            start_recorder(m)
            self.mods, self.gsm = m.rq(m.modules), m.gsm - 24
            self.rec = m.registered_module(RECORDER, m.client) - 24
            self.root, self.be = m.alloc(0x1900), m.alloc(0x400)
            m.wr(self.root, bytes(0x1900))
            m.wr(self.be, words(8, 1) + bytes(0x400 - 16))
            m.invoke(m.pick("::GraphwarBackend>::new"), self.be + 24, 0)
            self.none_server, self.none_lan = (m.rq(self.be + d) for d in (0x78, 0x128))
            self.none_reason = m.rq(self.gsm + 0xC0)
            eq(
                (m.rq(self.be + 24), m.rq(self.be + 0x1F8), self.none_reason),
                (2, 0, HIGH if self.rust196 else MASK),
            )
            self.stop_pc = m.RET_SENTINEL
            bias = 0x1500 if any(n == WRITER for _, n in m.symbols) else 0
            self.locate_player(bias)
        self.mode = self.root + bias + 0x204
        self.table = self.root + bias + 0x138
        self.slot = self.be + 0x1F8
        self.client = m.rd(m.client, 72)
        eq(m.rq(m.client + 64), self.mods)
        m.wr(self.root + bias + 0x168, words(self.be))
        self.arc = m.alloc(32)
        self.saved_counts = tuple(m.rq(k) for k in (self.gsm, self.rec, self.mods))
        self.frame = (m.alloc(0x20000) + 0x18000) & -16
        self.tables = {
            "empty": bytes(48),
            "full": self.screen(SCREEN),
            "decoy": self.screen(SCREEN[:-1] + b"X"),
        }
        self.locations = set()
        self.bind()
        self.services = {
            self.be + 0x78: ("server-slot", self.none_server),
            self.be + 0x128: ("lan-slot", self.none_lan),
            self.be + 0x240: ("broker-slot", 0),
        }
        for addr in self.services:
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.observe, begin=addr, end=addr + 7)
        for a, n, flags in (
            (self.be + 16, 8, UC_HOOK_MEM_WRITE),
            (self.mode, 2, UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE),
            (self.gsm + 0x138, 1, UC_HOOK_MEM_READ),
            (self.gsm + 0xC0, 8, UC_HOOK_MEM_READ),
            (self.slot, 8, UC_HOOK_MEM_WRITE),
            (self.be + 24, 8, UC_HOOK_MEM_WRITE),
            (self.be + 0x240, 8, UC_HOOK_MEM_READ),
        ):
            m.uc.hook_add(flags, self.observe, begin=a, end=a + n - 1)
        m.uc.ctl_flush_tb()
        print(
            "process slice",
            hex(self.start),
            hex(self.end),
            "mode",
            hex(self.mode - self.root),
            "empty server/LAN",
            hex(self.none_server),
            hex(self.none_lan),
        )

    def locate_player(self, bias):
        m = self.m
        self.process = one(
            a
            for a, n in m.symbols
            if "GraphwarRootNode as " in n and n.endswith("::INode>::process")
        )
        ops = list(function_insns(m, self.process))

        def memory(op, disp):
            return (
                op.type == X86_OP_MEM
                and op.mem.disp == disp
                and op.mem.base != X86_REG_RSP
            )

        def reg(ins, r):
            return getattr(regs, "UC_X86_REG_" + ins.reg_name(r).upper())

        def mov(ins):
            return ins.mnemonic == "mov" and len(ins.operands) == 2

        i = one(
            j
            for j, op in enumerate(ops)
            if op.mnemonic == "movzx"
            and memory(op.operands[1], 0x138)
            and op.operands[1].size == 1
            and any(
                any(memory(x, bias + 0x205) for x in y.operands)
                for y in ops[j + 1 : j + 14]
            )
        )
        phase_use, root = next(
            (j, x.mem.base)
            for j, op in enumerate(ops[i + 1 :], i + 1)
            for x in op.operands
            if memory(x, bias + 0x205)
        )
        self.spill = None
        saved = None
        for ins in ops:
            if ins.mnemonic == "call":
                break
            if (
                mov(ins)
                and ins.operands[1].type == X86_OP_REG
                and ins.reg_name(ins.operands[1].reg) == "rdi"
            ):
                d = ins.operands[0]
                if d.type == X86_OP_MEM and d.mem.base == X86_REG_RSP:
                    self.spill = d.mem.disp
                if d.type == X86_OP_REG and ins.reg_name(d.reg) in (
                    "rbx", "rbp", "r12", "r13", "r14", "r15"
                ):
                    saved = d.reg
        # The root can survive an early call in a callee-saved register before
        # the first flag check and stack spill.
        if self.rust196 and self.spill is None and saved is not None:
            for check, op in zip(ops, ops[1:i]):
                if check.mnemonic != "cmp" or not memory(check.operands[0], bias + 0x202):
                    continue
                if check.operands[0].mem.base != saved or not mov(op):
                    continue
                dst, val = op.operands
                assert val.type == X86_OP_REG and val.reg == saved and val.size == 8
                assert dst.type == X86_OP_MEM and dst.mem.base == X86_REG_RSP
                assert not dst.mem.index
                self.spill = dst.mem.disp
                break
        # The next service is the debug logger. The state store just before it can
        # be indirect through a pointer computed in the phase dispatch.
        end = next(
            j
            for j in range(i + 1, len(ops))
            if mov(ops[j])
            and memory(ops[j].operands[1], bias + 0x1B0)
            and ops[j].operands[1].mem.base == root
        )
        self.logger_base = reg(ops[end], root)
        store = ops[end - 1]
        # The root can be reloaded from its prologue spill after writing phase.
        # Verify both ends of that transfer, including the live pointer at entry.
        if mov(store) and store.operands[0].type == X86_OP_REG:
            dst, src = store.operands
            assert dst.reg == root and dst.size == 8
            assert src.type == X86_OP_MEM and src.mem.base == X86_REG_RSP
            assert not src.mem.index and self.spill is not None and src.mem.disp == self.spill
            store = ops[end - 2]
        assert (
            mov(store)
            and store.operands[0].type == X86_OP_MEM
            and store.operands[0].size == 1
        )
        self.end = ops[end].address
        c = max(
            j
            for j in range(i)
            if ops[j].mnemonic == "cmp" and memory(ops[j].operands[0], 0x1F8)
        )
        be = ops[c].operands[0].mem.base
        a = max(
            j
            for j in range(c)
            if mov(ops[j])
            and memory(ops[j].operands[1], 16)
            and ops[j].operands[1].mem.base == be
        )
        cmp = next(op for op in ops[a:c] if op.mnemonic == "cmp")
        assert cmp.operands[1].type == X86_OP_REG
        # In 1.96 the post-query root register may still hold the borrow
        # limit at entry. The empty-client edge identifies the live root.
        live = root
        if self.rust196:
            (j,) = (
                j for j in range(i, end)
                if ops[j].mnemonic == "cmp" and memory(ops[j].operands[0], bias + 0x205)
            )
            cell, empty = ops[j].operands
            assert empty.type == X86_OP_IMM and empty.imm == self.none_phase
            live = cell.mem.base
            if live != root:
                assert mov(ops[j + 1])
                dst, src = ops[j + 1].operands
                assert dst.type == src.type == X86_OP_REG and dst.reg == root and src.reg == live
                reload = ops[phase_use - 1]
                assert mov(reload) and reload.operands[0].reg == root
                mem = reload.operands[1]
                assert mem.type == X86_OP_MEM and mem.mem.base == X86_REG_RSP
                assert not mem.mem.index and mem.mem.disp == self.spill
        self.start = ops[a].address
        self.regs = {
            reg(ops[a], live): self.root,
            reg(ops[a], be): self.be,
            reg(cmp, cmp.operands[1].reg): HIGH - 1,
        }
        eq(len(self.regs), 3)
        self.hash_pc = m.sites(
            "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&str>"
        )[0]

    def screen(self, key):
        m = self.m
        p = m.alloc(len(key))
        m.wr(p, key)
        m.wr(self.table + 32, words(12345, 45678))
        code = m.invoke(self.hash_pc, self.table + 32, p, len(key))
        ctrl = m.alloc(40 * 8 + 24) + 40 * 8
        m.wr(ctrl, bytes([255]) * 24)
        i = code & 7
        for offset in (0, 16):
            m.wr(ctrl + i + offset, bytes([code >> 57]))
        m.wr(ctrl - 40 * (i + 1), words(len(key), p, len(key), *POPUP_HANDLE))
        return words(ctrl, 7, 6, 1, 12345, 45678)

    def watch(self, pc, fn):
        m = self.m
        if self.orig:
            m.trace(pc, lambda u, _: fn(u))
        else:
            m.uc.hook_add(UC_HOOK_CODE, lambda u, *_: fn(u), begin=pc, end=pc)

    def hook(self, pc, fn):
        m = self.m
        if self.orig:
            m.hook(pc, fn)
        else:
            if pc not in m.hooks:
                m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)
            m.hooks[pc] = fn

    def bind(self):
        m = self.m

        def pc(orig, suffix):
            return orig if self.orig else m.pick(suffix)

        def before_logger(u):
            if not self.orig:
                eq(u.reg_read(self.logger_base), self.root, "logger root")
            u.reg_write(IP, self.stop_pc)

        self.watch(self.end, before_logger)
        if self.orig:
            close = m.rq(0x9BA980)
            eq(m.imports.pop(close).split("@")[0], "close")
        else:
            close = one(
                a
                for a, fn in m.hooks.items()
                if getattr(fn, "__defaults__", None) == ("close",)
            )
        self.hook(close, self.close)
        if self.orig:
            m.hook_funcs.pop(m.rq(0x9BA870), None)
        self.watch(
            pc(m.rq(0x9BA870) if self.orig else None, "core::option::unwrap_failed"),
            self.missing,
        )
        self.hook(
            pc(
                0x3D5740,
                (
                    "::GraphwarGameRecorder>::save_game",
                    "::GraphwarGameRecorder>::save_game::<gw2_rebuild::graphwar_game_recorder::GameFiles>",
                ),
            ),
            self.save,
        )
        for a, suffix, event, offset in (
            (0x516370, "::GraphwarGameClient>::disconnect", "disconnect", 0x1F8),
            (
                0x5215A0,
                "::drop_glue::<gw2_rebuild::graphwar_game_client::GraphwarGameClient>",
                "drop-client",
                0x1F8,
            ),
            (
                0x521930,
                "::drop_glue::<gw2_rebuild::graphwar_replay_player::GraphwarReplayPlayer>",
                "drop-replay",
                24,
            ),
            (0x44F750, "::GraphwarGameServer>::stop", "stop-server", 0x78),
            (
                0x521700,
                "::drop_glue::<gw2_rebuild::graphwar_game_server::GraphwarGameServer>",
                "drop-server",
                0x78,
            ),
            (
                0x521B50,
                "::drop_glue::<gw2_rebuild::graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6>",
                "drop-lan",
                0x128,
            ),
            (
                m.rq(0x9BBD60) if self.orig else None,
                "::GraphwarServerBrokerHandler>::stop",
                "stop-broker",
                0x240,
            ),
        ):

            def operation(u, event=event, offset=offset):
                eq(u.reg_read(DI), self.be + offset, event)
                if event == "drop-lan":
                    eq(m.rd(self.be + 0x1E0, 4), b"\xff" * 4)
                if event == "disconnect" and self.case.reason:
                    # Overwrite the source after the caller was required to copy it.
                    m.wr(m.rq(self.gsm + 0xC8), b"!" * m.rq(self.gsm + 0xD0))
                self.add(event)
                return 0

            if self.rust196:
                suffix = suffix.replace("::drop_glue::", "::drop_in_place::")
            self.hook(pc(a, suffix), operation)
        self.hook(
            pc(
                0x3A0810,
                "::GraphwarRootNode as godot_core::obj::traits::WithBaseField>::base_mut",
            ),
            self.base,
        )
        self.hook(
            pc(
                0x47FB90,
                "InaccessibleGuard<gw2_rebuild::graphwar_root_node::GraphwarRootNode> as core::ops::drop::Drop>::drop",
            ),
            self.release,
        )
        if self.orig:
            self.hook(0x447D10, self.cast)
            self.hook(0x448170, self.cast)
            for a in (0x4068F0, 0x4061A0, 0x406250, 0x405A60):
                self.hook(a, lambda _: None)
            self.watch(self.hash_pc, self.hash)
        else:
            for a, n in m.symbols:
                if n.endswith(
                    (
                        "::SceneTree>>::check_rtti",
                        "::Node>>::check_rtti",
                        "::CanvasItem>>::check_rtti",
                        "::Label>>::check_rtti",
                    )
                ):
                    self.hook(a, lambda _: None)
                if (
                    "::owned_cast::<" in n
                    and n.endswith("::Node>")
                    and (
                        "::Window>>" in n
                        or "::CanvasItem>>" in n
                        or "::Node>>::owned_cast" in n
                    )
                ):
                    self.hook(a, self.cast)
            for a in m.sites(
                "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&str>"
            ):
                self.watch(a, self.hash)
            if self.previous:
                self.hook(
                    m.pick("::GString as core::convert::From<&str>>::from"), self.gstring
                )
                self.hook(
                    m.pick(
                        "::Label>::set_text::<&godot_core::builtin::strings::gstring::GString>"
                    ),
                    self.glabel,
                )
            table = m.pick("::BindingStorage>::storage::BINDING")
            m.wr(table + 0x12E8, b"\1")
            stub = m.alloc(16)
            m.wr(stub, b"\xc3")
            m.wr(table + 0x11E0, words(stub))
            self.hook(stub, lambda _: None)
        self.hook(
            pc(m.rq(0x9BA7D0) if self.orig else None, "::Node>::get_tree"), self.tree
        )
        self.hook(
            pc(m.rq(0x9BA7D8) if self.orig else None, "::SceneTree>::get_root"),
            self.window,
        )
        self.hook(
            pc(
                0x3AC770,
                "::GraphwarNodes>::get_node_by_name_rec::<godot_core::gen::classes::label::re_export::Label>",
            ),
            self.lookup,
        )
        self.hook(pc(0x3EC410, "::Label>::set_text::<&str>"), self.str_label)
        self.hook(
            pc(0x3EC130, "::Label>::set_text::<&alloc::string::String>"),
            self.owned_label,
        )
        self.hook(pc(0x8AB200, "::CanvasItem>::set_visible"), self.popup)

    def add(self, event, *detail):
        m = self.m
        assert self.active
        guard = m.rq(self.be + 16)
        self.events.append(
            (event, -1 if guard == MASK else guard, self.slots(), *detail)
        )
        self.pcs.append(hex(m.uc.reg_read(IP)))

    def slots(self):
        m = self.m
        return (
            bool(m.rq(self.slot)),
            m.rq(self.be + 24) != 2,
            m.rq(self.be + 0x78) != self.none_server,
            m.rq(self.be + 0x128) != self.none_lan,
            bool(m.rq(self.be + 0x240)),
        )

    def observe(self, u, kind, addr, n, value, _):
        if not self.active:
            return
        m = self.m
        w = kind == UC_MEM_WRITE
        if addr == self.be + 16:
            assert w and n == 8
            self.add("borrow", -1 if value & MASK == MASK else value)
        elif addr in (self.slot, self.be + 24):
            assert w and n == 8
            self.add("client-slot" if addr == self.slot else "replay-slot", value)
        elif w and addr in self.services:
            name, empty = self.services[addr]
            eq((n, value & MASK), (8, empty), name)
            self.add(name)
        elif addr == self.be + 0x240:
            if not self.broker_read:
                self.broker_read = True
                self.add("broker-check")
        elif addr == self.gsm + 0x138:
            eq(m.rq(self.gsm), self.saved_counts[0] + 1)
            self.add("phase")
        elif addr == self.gsm + 0xC0:
            eq((m.rq(self.gsm), m.rq(self.gsm + 16)), (self.saved_counts[0] + 1, 1))
            self.add("reason")
        elif addr == self.mode:
            assert not w and n == 1
            self.add("mode", m.rd(self.mode, 1)[0])
        elif addr == self.mode + 1:
            if not w and self.case.vanish and len(self.events) == 3:
                # Simulate removal only after the current-state query returned 7.
                eq(m.rq(self.be + 16), 0)
                m.wr(self.slot, words(0))
                self.add("inject-client-none")
            if w:
                eq(n, 1)
                self.add("write", value)
        else:
            raise AssertionError((addr, n, w))

    def close(self, u):
        eq(u.reg_read(DI), 17123)
        self.add("close-lan")
        return 0

    def save(self, u):
        eq(
            (u.reg_read(DI), self.m.rq(self.rec + 16), self.m.rq(self.rec)),
            (self.rec + 24, MASK, self.saved_counts[1] + 1),
        )
        self.add("save")

    def base(self, u):
        eq(u.reg_read(SI), self.root)
        result = self.base_ptr = u.reg_read(DI)
        self.m.wr(result, words(0, 0, 0, *ROOT_HANDLE))
        self.add("base")
        return result

    def release(self, u):
        eq(u.reg_read(DI), self.base_ptr)
        self.add("release")

    def tree(self, u):
        eq(self.m.rd(u.reg_read(DI), 16), words(*ROOT_HANDLE))
        self.add("tree")
        u.reg_write(DX, 1064)
        return 64

    def window(self, u):
        eq(self.m.rd(u.reg_read(SI), 16), words(64, 1064))
        self.add("window")
        self.m.wr(u.reg_read(DI), words(1, 65, 1065))
        return u.reg_read(DI)

    def cast(self, u):
        pair = u.reg_read(SI), u.reg_read(DX)
        assert pair in (ROOT_HANDLE, POPUP_HANDLE, (65, 1065))
        self.m.wr(u.reg_read(DI), words(0, *pair))
        return u.reg_read(DI)

    def lookup(self, u):
        eq(self.m.rd(u.reg_read(CX), u.reg_read(R8)), LABEL)
        source = {(65, 1065): "window", POPUP_HANDLE: "popup"}[
            u.reg_read(SI), u.reg_read(DX)
        ]
        self.m.wr(u.reg_read(DI), words(int(self.case.label), *LABEL_HANDLE))
        self.add("label", source)
        return u.reg_read(DI)

    def hash(self, u):
        if self.active and u.reg_read(DI) == self.table + 32:
            eq(self.m.rd(u.reg_read(SI), u.reg_read(DX)), SCREEN)
            self.add("screen")

    def text(self, u, raw, form):
        eq(self.m.rd(u.reg_read(DI), 16), words(*LABEL_HANDLE))
        self.add("text", raw.decode())
        self.forms.append(form)
        if self.case.late is not None:
            self.m.wr(self.mode, bytes([self.case.late]))
            self.add("inject-mode", self.case.late)

    def gstring(self, u):
        self.gtext = self.m.rd(u.reg_read(DI), u.reg_read(SI))
        return 701

    def glabel(self, u):
        eq(self.m.rq(u.reg_read(SI)), 701)
        self.text(u, self.gtext, "GString")

    def str_label(self, u):
        self.text(u, self.m.rd(u.reg_read(SI), u.reg_read(DX)), "&str")

    def owned_label(self, u):
        ptr = u.reg_read(SI)
        self.text(u, self.m.rd(self.m.rq(ptr + 8), self.m.rq(ptr + 16)), "&String")

    def popup(self, u):
        eq((self.m.rd(u.reg_read(DI), 16), u.reg_read(SI)), (words(*POPUP_HANDLE), 1))
        self.add("visible")

    def missing(self, u):
        p, n, line, col = struct.unpack("<QQII", self.m.rd(u.reg_read(DI), 24))
        eq(self.m.rd(p, n), b"src/graphwar_root_node.rs")
        self.locations.add((line, col))
        self.add("missing")
        u.reg_write(IP, self.stop_pc)
        u.emu_stop()

    def run(self, case):
        self.case, self.events, self.pcs, self.forms = case, [], [], []
        m = self.m
        m.wr(
            self.mode,
            bytes([case.mode, case.old if case.old != 8 else self.none_phase]),
        )
        m.wr(self.table, self.tables[case.popup])
        m.wr(self.slot, self.client)
        m.wr(self.be + 24, words(1 if case.replay else 2))
        m.wr(self.be + 0x78, words(1 if case.services else self.none_server))
        m.wr(self.be + 0x128, words(1 if case.services else self.none_lan))
        m.wr(self.be + 0x1E0, struct.pack("<i", 17123 if case.socket else -1))
        self.broker_read = False
        m.wr(self.arc, words(8, 1, 0, 0))
        m.wr(
            self.be + 0x240, words(self.arc if case.services else 0, 16, 0, 0, 0, 0, 0)
        )
        m.wr(self.gsm + 0x138, b"\x07")
        if case.reason is None:
            m.wr(self.gsm + 0xC0, words(self.none_reason, 1, 0))
        else:
            raw = case.reason.encode()
            p = m.alloc(len(raw)) if raw else 1
            if raw:
                m.wr(p, raw)
            m.wr(self.gsm + 0xC0, words(len(raw), p, len(raw)))
        m.wr(self.frame, bytes(0x1000))
        if self.spill is not None:
            m.wr(self.frame + self.spill, words(self.root))
        for reg, value in self.regs.items():
            m.uc.reg_write(reg, value)
        self.active = True
        try:
            if self.orig:
                m.invoke_sparse(self.start, stack=self.frame)
            else:
                m.uc.reg_write(SP, self.frame)
                m.uc.emu_start(self.start, self.stop_pc, timeout=2_000_000)
                eq(m.uc.reg_read(IP), self.stop_pc)
        except Exception:
            print("at", hex(m.uc.reg_read(IP)), case, list(zip(self.pcs, self.events)))
            raise
        finally:
            self.active = False
        eq(
            tuple(m.rq(p + 16) for p in (self.be, self.mods, self.rec, self.gsm)),
            (0,) * 4,
        )
        eq(tuple(m.rq(k) for k in (self.gsm, self.rec, self.mods)), self.saved_counts)
        eq(m.rq(self.arc), 8 - int(case.services and case.old != 7), "broker Arc")
        old = m.rd(self.mode + 1, 1)[0]
        assert old <= 7 or old == self.none_phase
        return (
            tuple(self.events),
            self.slots(),
            m.rd(self.mode, 1)[0],
            8 if old == self.none_phase else old,
        )


def cases():
    for mode, reason, replay, popup, label in product(
        range(5),
        (None, "", CUSTOM),
        (False, True),
        ("full", "empty", "decoy"),
        (True, False),
    ):
        yield Case(mode, reason=reason, replay=replay, popup=popup, label=label)
    # All previous phases, including no prior client and an unchanged Disconnected.
    for mode, old in product(range(5), range(9)):
        if old != 5:
            yield Case(mode, old, services=False)
    for mode, replay in product(range(5), (False, True)):
        yield Case(mode, replay=replay, vanish=True)
    for before, after in ((1, 0), (2, 4), (4, 2), (3, 1)):
        yield Case(before, late=after)
    for mode, replay in product((2, 4), (False, True)):
        yield Case(mode, replay=replay, socket=True)


def constraints(c, result, forms, previous):
    events, slots, mode, old = result

    def details(name):
        return [ev[3] for ev in events if ev[0] == name]

    def guards(name):
        return [ev[1] for ev in events if ev[0] == name]

    eq(events[0][2], (True, c.replay, c.services, c.services, c.services))
    eq([ev[0] for ev in events[:3]], ["borrow", "phase", "borrow"])
    eq(details("borrow")[:2], [1, 0])
    if c.old == 7:
        eq((len(events), slots, old, mode), (3, events[0][2], 7, c.mode))
        return
    eq(slots, (False,) * 5)
    playable = c.mode in (1, 2)
    active = not c.vanish
    save = active and playable and not (previous and c.replay)
    eq(guards("save"), [0 if previous else -1] * int(save))
    eq(guards("reason"), [1 if previous else -1] * int(active))
    eq(details("client-slot"), [0])
    eq(details("replay-slot"), [2])
    for name, needed in (
        ("disconnect", active),
        ("drop-client", active),
        ("drop-replay", c.replay),
        ("stop-server", c.services),
        ("drop-server", c.services),
        ("close-lan", c.socket),
        ("drop-lan", c.services),
        ("broker-check", True),
        ("stop-broker", c.services),
    ):
        eq(guards(name), [-1] * int(needed), name)
    eq(
        details("label"),
        (["popup"] if c.popup == "full" else []) if previous else ["window"],
    )
    text = c.label and (not previous or c.popup == "full")
    eq(
        details("text"),
        [DEFAULT if c.reason is None or not active else c.reason] * int(text),
    )
    form = "&str" if c.reason is None or not active else "&String"
    eq(forms, ["GString" if previous else form] * int(text))
    eq(guards("missing"), [0] * int(not c.label and not previous))
    finish = previous or c.label
    target = c.late if c.late is not None else c.mode
    visible = (
        playable if previous else (finish and target in (1, 2))
    ) and c.popup == "full"
    eq(guards("visible"), [0] * int(visible))
    eq((old, mode), (7 if finish else c.old, target))
    eq(details("write"), [7] * int(finish))
    if previous:
        eq(details("borrow"), [1, 0] + [1, 0] * (1 + int(playable)) + [-1, 0] * 4)
        eq(details("mode"), [c.mode])
        return
    eq(details("borrow"), [1, 0, -1, 0])
    eq(guards("mode"), [-1] * int(active) + [0] * int(finish))
    eq(details("mode"), [c.mode] * int(active) + [target] * int(finish))
    eq(guards("screen"), [0] * int(finish and c.popup != "empty" and target in (1, 2)))
    eq(guards("release"), [0] * int(finish))
    eq(events[-1][0], "write" if finish else "missing")


def verify(role, probe, reference, trace):
    previous = role == "previous"
    out = {}
    totals, differences = Counter(), Counter()
    for case in cases():
        assert case not in out
        result = probe.run(case)
        events = result[0]
        if trace and case in (
            Case(),
            Case(old=6, services=False),
            Case(label=False),
            Case(vanish=True),
            Case(mode=4, late=2),
            Case(popup="empty"),
            Case(socket=True, replay=False),
        ):
            print(role, case, "text ABI", probe.forms)
            for pc, event in zip(probe.pcs, events):
                print(" ", pc, event)
        try:
            constraints(case, result, probe.forms, previous)
            if previous:
                other = reference[case][0]
                eq(result != reference[case], case.old != 7)
                for name in ("save", "reason", "label", "text", "visible", "write"):
                    if [e for e in events if e[0] == name] != [
                        e for e in other if e[0] == name
                    ]:
                        differences[name] += 1
            else:
                # A final None snapshot cannot distinguish a skipped store.
                names = ("server-slot", "lan-slot", "broker-slot")
                clear = names if case.old != 7 else ()
                early = role == "before_scope" and not case.services
                eq(
                    [(e[0], e[1]) for e in events if e[0] in names],
                    [(name, -1) for name in (clear[:1] if early else clear)],
                    "service clears",
                )
                if reference is not None:
                    expected = reference[case]
                    if early:
                        # This revision omits only the two already empty slots.
                        rows = tuple(ev for ev in expected[0] if ev[0] not in clear[1:])
                        expected = (rows, *expected[1:])
                    eq(result, expected, "player vs Linux")
        except AssertionError:
            print(role, case, result)
            raise
        out[case] = result
        totals.update(ev[0] for ev in events)
    eq(len(out), 238)
    if role == "reference":
        eq(probe.locations, {(739, 152)})
    else:
        eq(len(probe.locations), 0 if previous else 1)
    print(role, len(out), "cases, unwrap locations", sorted(probe.locations))
    print("events", dict(totals))
    if previous:
        print(
            "negative control, cases differing by event (including guard)",
            dict(differences),
        )
    elif role == "before_scope":
        eq(sum(out[c] != reference[c] for c in out), 35)
        print("negative control, 35 transitions omit both empty LAN and broker stores")
    elif reference is not None:
        eq(out, reference)
        print(
            "all events, backend borrow and slot snapshots, mode, previous state and text match"
        )
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--previous",
        action="append",
        default=[],
        type=Path,
        help="old Linux player with separate borrows and popup-only label search",
    )
    parser.add_argument(
        "--before-scope",
        type=Path,
        action="append",
        default=[],
        help="negative control: no LAN or broker store for empty slots",
    )
    parser.add_argument(
        "--player",
        action="append",
        default=[],
        type=Path,
        help="compare a symbolized Linux player or video build with the original",
    )
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run with assertions enabled")
    print("Linux reference", SHA256)
    ref = verify("reference", Probe(), None, args.trace)
    for role in ("previous", "before_scope", "player"):
        for path in getattr(args, role):
            print(path)
            verify(role, Probe(path, previous=role == "previous"), ref, args.trace)


if __name__ == "__main__":
    main()
