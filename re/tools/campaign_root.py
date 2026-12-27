#!/usr/bin/env python3
"""Campaign root slot and borrowing probe. No FileAccess calls, networking or game processes."""

import argparse
import hashlib
from collections import Counter
from itertools import product
from pathlib import Path

from campaign_dispatch import callsite, empty_level, function_insns, words
from capstone.x86_const import (
    X86_OP_IMM,
    X86_OP_MEM,
    X86_OP_REG,
    X86_REG_RAX,
    X86_REG_RDI,
    X86_REG_RSP,
)
from check_save_level_oracle import ADDR_SAVE_CURRENT_LEVEL, CHECK, HIGH, Gate
from linux_oracle import SHA256
from linux_oracle import _require as check
from master_bus import bind_master_index
from module_registration import start_recorder
from player_client_machine import PlayerRoom
from player_machine import AX, CX, DI, DX, IP, SI, SP, module_getter
from setup_pair import WRITER
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import x86_const as regs
from unicorn.x86_const import UC_X86_REG_R15 as R15
from unicorn.x86_const import UC_X86_REG_RBP as BP
from unicorn.x86_const import UC_X86_REG_RBX as BX

MAX = 2 * HIGH - 1
MASTER_INDEX = 17  # A nonzero stub result must reach set_bus_mute.
STATE = "gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager"
RECORDER = "gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder"


def single(items, name):
    hits = list(items)
    check(len(hits) == 1, (name, len(hits)))
    return hits[0]


def field(ins, disp, base=None):
    return any(
        op.type == X86_OP_MEM and op.mem.disp == disp and (base is None or op.mem.base == base)
        for op in ins.operands
    )


class Trial:
    def __init__(self, path):
        orig = path is None
        self.orig = orig
        self.log = []
        self.where = []
        self.mod_borrows = []
        self.pending = None
        if orig:
            m = self.m = Gate()
            check(hashlib.sha256(m.data).hexdigest() == SHA256)
            check(m.rq(m.be + 0x238) == m.modules)
            self.root, self.be, self.mods, self.gsm, self.campaign = (
                m.root,
                m.be,
                m.modules,
                m.gsm,
                m.rc_cell,
            )
            bias = 0x1500
            self.none = HIGH
        else:
            m = self.m = PlayerRoom(path, 12345)
            start_recorder(m)

            def allocate(n):
                p = m.alloc(n)
                m.wr(p, bytes(n))
                return p

            bias = 0x1500 if any(name == WRITER for _, name in m.symbols) else 0
            self.root = allocate(0x240 + bias)
            self.be = allocate(0x400)
            self.mods = m.rq(m.modules)
            self.gsm = m.gsm - 24
            self.rec = m.registered_module(RECORDER, m.client) - 24
            self.campaign = allocate(0x80)
            for p in (self.be, self.campaign):
                m.wr(p, words(8, 1))
            m.wr(self.root + bias + 0x168, words(self.be))
            m.wr(self.be + 0x18, words(2))
            m.wr(self.be + 0x78, words(MAX - 1))
            m.wr(self.be + 0x1F8, m.rd(m.client, 72))
            self.none = empty_level(m)
        self.video = bool(bias)
        m.wr(self.root + bias + 0x1D0, words(self.campaign))
        self.mode = bias + 0x204
        self.prev = self.root + self.mode + 1
        self.slot = self.root + 0xB0
        self.frame = (m.alloc(0x20000) + 0x18000) & -16
        self.audio = m.alloc(512)
        m.wr(self.audio, words(8, 1) + bytes(496))
        if orig:
            self.rec = m.rc(56)
            check(m.types[0x469C70] == ("GraphwarGameRecorder", 56, 0x46AEA0))
            m.wq(m.modules + 16, MAX)
            m.add_module(m.modules, 0x469C70, self.rec)
            m.wq(m.modules + 16, 0)
        self.rec_count = m.rq(self.rec)
        self.audio_ptr = self.root + bias + 0x1F0
        m.wr(self.audio_ptr, words(self.audio))
        m.wr(self.root + self.mode, b"\x01")
        if self.video:
            writer = self.root + 0xC8
            m.wr(writer, words(HIGH if orig else MAX))
            if not orig:
                m.uc.hook_add(UC_HOOK_MEM_WRITE, self.clear_writer, begin=writer, end=writer)
        self.cmd = m.alloc(16)
        m.wr(self.cmd, b"exit_play")
        self.old_count = m.rq(self.gsm)
        # Use the guest constructor's None representation for the undecided case.
        self.undecided = m.rd(self.gsm + 0x137, 1)[0]
        check(self.undecided == 3 if orig else self.undecided in (3, 255))
        if orig:
            self.after_gate = {"exit": 0x3B3864, "setup": 0x3A7CD8}
            self.after_save = 0x3AFDE3
            self.trace(CHECK, "gate", self.gate)
            self.trace(0x46BE70, "lookup")
            self.trace(0x3AFD95, "winner")
            self.hook(ADDR_SAVE_CURRENT_LEVEL, "progress", self.progress)
            self.hook(0x3AF850, "show", self.show)
            self.hook(0x5147F0, "client")
            self.hook(0x514860, "server")
            self.trace(0x46AEA0, "recorder")
            self.hook(0x3D5740, "replay")
            self.hook(0x4BF000, "unmute")
            self.trace(0x3B4014, "free")
            self.trace(0x3B403D, "video")
            self.trace(0x3A8A10, "end", lambda u: u.reg_write(IP, 0xDEADBEEF))
            self.trace(0x3B425C, "end")
        else:
            self.bind_player(path)
        for a in (self.slot, self.prev):
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.writes, begin=a - 15, end=a)
            m.uc.hook_add(UC_HOOK_MEM_READ, self.reads, begin=a - 15, end=a)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.bewrite, begin=self.be + 16, end=self.be + 16)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.modwrite, begin=self.mods + 16, end=self.mods + 16)
        if not orig:
            # Both getters may have run while discovering the registry entries.
            m.uc.ctl_flush_tb()

    def bind_player(self, path):
        m = self.m
        self.entry = m.pick("::GraphwarRootNode>::process_button_pressed")
        process = single(
            (a for a, n in m.symbols if "GraphwarRootNode as " in n and n.endswith("::INode>::process")),
            "process",
        )

        def has(suffix):
            return any(n.endswith(suffix) for _, n in m.symbols)

        # The two hosts can share a wrapper around the extracted predicate.
        if has("::GraphwarRootNode>::check_save_level"):
            complete = gate = m.pick("::GraphwarRootNode>::check_save_level")
        else:
            gate = m.pick("::CommandBusHost>::on_check_save_level")
            check(gate == m.pick("::GameStateTransitionHost>::on_check_save_level"))
            complete = m.pick("::GraphwarRootNode>::completed_level")
            self.after_complete = callsite(m, gate, complete)[1]
            m.uc.hook_add(UC_HOOK_CODE, self.completed, begin=complete, end=complete)
        save = m.pick("::GraphwarCampaignControl>::save_current_level")
        self.after_save = callsite(m, gate, save)[1]
        self.after_gate = {
            route: callsite(m, entry, gate)[1]
            for route, entry in (("exit", self.entry), ("setup", process))
        }
        self.trace(gate, "gate", self.gate)
        self.watch_lookup(STATE, self.gsm, "lookup")
        winner = single(
            (i.address for i in function_insns(m, complete) if field(i, 0x137, X86_REG_RAX)), "winner"
        )
        self.trace(winner, "winner", self.winner)
        self.hook(save, "progress", self.progress)
        self.hook(m.pick("::GraphwarRootNode>::switch_to"), "show", self.show)
        self.inline_stop = not has("::GraphwarRootNode>::stop_live_client")
        if self.inline_stop:
            # The inlined path must disconnect before dropping the synthetic client.
            self.hook(m.pick("::GraphwarGameClient>::disconnect"), "client", self.client)
            self.replace(
                m.pick("::drop_glue::<gw2_rebuild::graphwar_game_client::GraphwarGameClient>"),
                self.drop_client,
            )
        else:
            self.hook(m.pick("::GraphwarRootNode>::stop_live_client"), "client", self.client)
        # stop_server is inlined. Watch its empty slot while holding the actual mutable borrow.
        m.uc.hook_add(
            UC_HOOK_MEM_READ, lambda *_: self.snap("server"), begin=self.be + 0x78, end=self.be + 0x78
        )
        self.watch_lookup(RECORDER, self.rec, "recorder")
        save_game = "::GraphwarGameRecorder>::save_game"
        self.hook(
            m.pick((
                save_game,
                save_game + "::<gw2_rebuild::graphwar_game_recorder::GameFiles>",
                save_game + "::<gw2_rebuild::_scaffold::replay_store::GameFiles>",
            )),
            "replay",
            self.replay,
        )
        self.bind_master_bus(path)
        self.hook(m.one("__rustc::__rust_dealloc"), "free", self.deallocate)
        # Locate the old-state load by the same-state branch over the write.
        # LLVM can hold the previous byte in a caller-saved register and
        # materialize the field pointer separately with lea or add.
        proc = list(function_insns(m, process))
        self.process = process
        disp = self.mode + 1
        setup = single((
            j for j, ins in enumerate(proc[:-2])
            if ins.mnemonic == "movzx" and field(ins, disp)
            and ins.operands[1].size == 1 and not ins.operands[1].mem.index
            and proc[j + 1].mnemonic == "cmp"
            and proc[j + 2].mnemonic == "je"
            and proc[j + 2].operands[0].type == X86_OP_IMM
            and ins.address < min(self.after_gate["setup"], proc[j + 2].operands[0].imm)
        ), "old state")
        load, cmp, branch = proc[setup:setup + 3]
        base = load.operands[1].mem.base
        callee = {"rbx": "bl", "rbp": "bpl", **{f"r{n}": f"r{n}b" for n in range(12, 16)}}
        low = {"eax": "al", "ecx": "cl", "edx": "dl", "esi": "sil", "edi": "dil",
               "ebx": "bl", "ebp": "bpl", **{f"r{n}d": f"r{n}b" for n in range(8, 16)}}
        root = load.reg_name(base)
        old = low[load.reg_name(load.operands[0].reg)]
        state = cmp.reg_name(cmp.operands[0].reg)
        check(root in callee and state in callee.values() and len({old, state, callee[root]}) == 3)
        check(cmp.op_str == f"{state}, {old}", "previous state comparison")
        self.root_register = getattr(regs, "UC_X86_REG_" + root.upper())
        self.state_register = getattr(regs, "UC_X86_REG_" + state.upper())
        self.setup, self.setup_end = load.address, branch.operands[0].imm
        start = pointer_limit = self.after_gate["setup"]
        # The common store and logger can precede the Setup block. Follow
        # its back edge, and exclude the absent client's second field lea.
        if self.setup_end < start:
            j = single((k for k, op in enumerate(proc) if op.address == self.setup_end), "logger")
            logger = proc[j]
            check(logger.mnemonic == "mov" and logger.operands[0].type == X86_OP_REG
                  and logger.operands[1].size == 8 and field(logger, self.mode - 0x54, base),
                  "logger load")
            pointer_limit = single((
                i.address for i in proc[setup + 3:j] if i.mnemonic == "jmp"
                and i.operands[0].type == X86_OP_REG
            ), "phase dispatch")
            self.setup_tail = single((
                i.address for i in proc if i.address >= start and i.mnemonic == "jmp"
                and i.operands[0].type == X86_OP_IMM and i.operands[0].imm == proc[j - 1].address
            ), "setup return")
            start = proc[j - 1].address
        else:
            self.setup_tail = self.setup_end
        store = single((
            ins for ins in proc if start <= ins.address < self.setup_end
            and ins.mnemonic == "mov" and ins.operands[0].type == X86_OP_MEM
            and ins.operands[0].size == 1 and ins.operands[1].type == X86_OP_REG
            and ins.reg_name(ins.operands[1].reg) == state
        ), "new state")
        dst = store.operands[0].mem
        check(not dst.index)
        if dst.disp == 0:
            addr = store.reg_name(dst.base)
            single((
                i for i in proc[setup:] if i.address < pointer_limit
                and ((i.mnemonic == "lea" and i.operands[0].reg == dst.base and field(i, disp, base))
                     or (i.mnemonic == "add" and dst.base == base and i.op_str == f"{addr}, {disp:#x}"))
            ), "previous state pointer")
        else:
            check(dst.base == base and dst.disp == disp)
        self.setup_store = store.address
        # Follow the prologue's first save of self. A register save can
        # itself spill before dispatch, e.g. to restore self after add.
        saved = next(ins for ins in proc if ins.mnemonic == "mov" and
                     ins.operands[1].type == X86_OP_REG and ins.operands[1].reg == X86_REG_RDI)
        check(saved.address < next(ins.address for ins in proc if ins.mnemonic == "call"))
        dest = saved.operands[0]
        self.root_spill = None
        if dest.type == X86_OP_REG:
            check(dest.reg == base)
            if store.address + store.size != self.setup_end:
                reload = proc[proc.index(store) + 1]
                check(reload.mnemonic == "mov" and reload.operands[0].reg == base and
                      reload.address + reload.size == self.setup_end)
                dest = reload.operands[1]
                check(dest.type == X86_OP_MEM)
                single((
                    i for i in proc[proc.index(saved) + 1:setup] if i.mnemonic == "mov"
                    and i.operands[1].type == X86_OP_REG and i.operands[1].reg == base
                    and field(i, dest.mem.disp, X86_REG_RSP)
                ), "saved root")
        if dest.type == X86_OP_MEM:
            check(dest.mem.base == X86_REG_RSP and not dest.mem.index and dest.size == 8)
            self.root_spill = dest.mem.disp
        self.trace(self.setup_end, "end", lambda u: u.reg_write(IP, m.RET_SENTINEL))

    def bind_master_bus(self, path):
        # LLVM may inline get_bus_index into update_muted. Run both forms
        # down to Godot's StringName and object_method_bind_ptrcall interface.
        m = self.m
        layout, method = bind_master_index(m, path, self.replace)
        binding = layout.binding
        master = m.alloc(8)
        self.audio_server = m.alloc(8)
        self.replace(m.pick("::BindingStorage>::ensure_main_thread"), lambda _: 0)
        singleton = m.pick("::AudioServer as godot_core::obj::traits::Singleton>::singleton")
        self.replace(singleton, lambda _: self.audio_server)
        self.hook(m.pick("::AudioServer>::set_bus_mute"), "unmute", self.unmute)
        for address, name in m.symbols:
            if name.endswith("::AudioServer>>::check_rtti"):
                self.replace(address, lambda _: 0)

        def create_name(u):
            check(u.reg_read(DX) == 6 and m.rd(u.reg_read(SI), 6) == b"Master")
            self.bus_calls.append("create")
            m.wr(u.reg_read(DI), words(master))

        def get_index(u):
            if layout.mode == "lazy":
                check(m.rq(layout.table("server") + 8) == 0, "Server borrow still active")
            check(u.reg_read(DI) == method and u.reg_read(SI) == self.audio_server, "Master receiver")
            check(m.rq(m.rq(u.reg_read(DX))) == master)
            self.bus_calls.append("index")
            m.wr(u.reg_read(CX), words(MASTER_INDEX))

        def drop_name(u):
            check(m.rq(u.reg_read(DI)) == master)
            self.bus_calls.append("drop")

        for offset, fn in ((0x2F0, create_name), (0x410, get_index), (0x1228, drop_name)):
            stub = m.alloc(16)
            m.wr(stub, b"\xc3")
            m.wr(binding + offset, words(stub))
            self.replace(stub, fn)

    def replace(self, pc, fn):
        m = self.m
        if pc not in m.hooks:
            m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)
        m.hooks[pc] = fn

    def trace(self, pc, event, fn=lambda u: None):
        def inner(u, *args):
            self.snap(event)
            return fn(u)

        if self.orig:
            self.m.trace(pc, inner)
        else:
            self.m.uc.hook_add(UC_HOOK_CODE, inner, begin=pc, end=pc)

    def hook(self, pc, event, fn=lambda u: None):
        def inner(u):
            self.snap(event)
            return fn(u)

        if self.orig:
            self.m.hook_funcs[pc] = inner
        else:
            self.replace(pc, inner)

    def writes(self, u, kind, addr, n, value, *_):
        if addr <= self.prev < addr + n:
            if not self.orig:
                check(u.reg_read(IP) == self.setup_store and addr == self.prev and n == 1)
            self.snap("prev." + str((value >> ((self.prev - addr) * 8)) & 255))
        if addr <= self.slot < addr + n:
            self.snap("key." + str((value >> ((self.slot - addr) * 8)) & MAX))

    def reads(self, u, kind, addr, n, value, *_):
        for a, k in [(self.prev, "prev"), (self.slot, "key")]:
            if addr <= a < addr + n:
                self.access.append((hex(u.reg_read(IP)), k))

    def bewrite(self, u, kind, addr, n, value, *_):
        self.borrows.append((hex(u.reg_read(IP)), value if value != -1 else -1))

    def clear_writer(self, u, kind, addr, n, value, *_):
        check(n == 8 and (value & MAX) == self.m.rq(addr) == MAX)
        self.snap("video")

    def modwrite(self, u, kind, addr, n, value, *_):
        check(n == 8 and self.m.rq(addr) == 1 - value, ("module borrow", n, value))
        self.mod_borrows.append((hex(u.reg_read(IP)), value))

    def snap(self, event):
        m = self.m
        selected = int(m.rq(self.slot) != self.none)
        counts = tuple(
            -1 if x == MAX else x
            for x in [
                m.rq(a + 16) for a in (self.be, self.mods, self.gsm, self.campaign, self.audio, self.rec)
            ]
        )
        self.log.append((event, selected, m.rd(self.prev, 1)[0], counts))
        self.where.append(hex(m.uc.reg_read(IP)))

    def gate(self, u):
        check(u.reg_read(DI) == self.root)
        check(self.m.rq(u.reg_read(SP)) == self.after_gate[self.route])
        check(self.m.rd(self.slot, 24) == self.initial)

    def completed(self, u, *_):
        check(self.m.rq(u.reg_read(SP)) == self.after_complete)
        check(u.reg_read(DI) == self.slot)
        check(u.reg_read(SI) & 255 == self.previous)
        check(u.reg_read(DX) == self.be + 16)

    def client(self, u):
        if not self.inline_stop:
            check(u.reg_read(DI) == self.be + 24)
            return
        check(u.reg_read(DI) == self.be + 0x1F8)
        check(not self.disconnected and not self.dropped)
        self.disconnected = True

    def drop_client(self, u):
        check(u.reg_read(DI) == self.be + 0x1F8)
        check(self.m.rq(self.be + 16) == MAX)
        check(self.disconnected and not self.dropped)
        self.dropped = True

    def replay(self, u):
        check(u.reg_read(DI) == self.rec + 24)
        check(self.m.rq(self.rec) == self.rec_count + 1)

    def winner(self, u):
        check(u.reg_read(AX) == self.gsm and self.m.rq(self.gsm) == self.old_count + 1)

    def unmute(self, u):
        check(self.m.rq(u.reg_read(DI)) == self.audio_server and u.reg_read(SI) == MASTER_INDEX)
        self.bus_calls.append("mute")
        check(self.m.rd(self.audio + 0xE9, 1) == b"\0")
        check(not (u.reg_read(DX) & 255))

    def deallocate(self, u):
        check((u.reg_read(DI), u.reg_read(SI), u.reg_read(DX)) == (self.buf, len(self.key), 1))

    def watch_lookup(self, module, rc, event):
        """Observe the real table lookup where both getter variants clone the Rc."""
        m = self.m
        site, receiver = module_getter(m, module, self.mods, self.be + 0x1F8)
        count = m.rq(rc)

        def enter(u, *_):
            check(u.reg_read(DI) == receiver and self.pending is None, module)
            # The client getter takes the borrow itself. The container getter
            # receives a reference under a borrow already held by its caller.
            check(m.rq(self.mods + 16) == int(receiver == self.mods + 24), module)
            self.pending = rc

        def refcount(u, kind, addr, n, value, *_):
            check(n == 8 and addr == rc, module)
            if value == count + 1:
                check(self.pending == rc and m.rq(rc) == count, module)
                self.snap(event)
                self.pending = None
            else:
                check(value == count and m.rq(rc) == count + 1 and m.rq(self.mods + 16) == 0, module)

        m.uc.hook_add(UC_HOOK_CODE, enter, begin=site, end=site)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, refcount, begin=rc, end=rc)

    def progress(self, u):
        m = self.m
        check(u.reg_read(DI) == self.campaign + 24)
        p = u.reg_read(SI)
        check(m.rq(u.reg_read(SP)) == self.after_save)
        check(m.rd(self.buf, len(self.key)) == self.key)
        check(p == self.slot and m.rd(p, 24) == self.initial)
        check(m.rq(self.gsm) == self.old_count)

    def show(self, u):
        check(self.m.rd(u.reg_read(SI), u.reg_read(DX)) == b"Campaign")

    def run(self, route, previous=6, winner=0, key=b"level_4"):
        self.previous = previous
        self.route = route
        self.log = []
        self.where = []
        self.access = []
        self.borrows = []
        self.mod_borrows = []
        self.pending = None
        m = self.m
        self.key = key
        if key is not None:
            self.buf = m.alloc(len(key))
            m.wr(self.buf, key)
            self.initial = words(len(key), self.buf, len(key))
        else:
            self.initial = words(self.none, 0, 0)
        m.wr(self.slot, self.initial)
        m.wr(self.prev, bytes([previous]))
        if not self.orig:
            self.bus_calls = []
            self.disconnected = self.dropped = False
            m.wr(self.be + 0x1F8, words(m.queue))
            check(m.rq(self.be + 0x238) == self.mods)
            m.wr(self.audio + 0xE9, b"\1")
        m.wr(self.gsm + 0x137, bytes([self.undecided if winner == 3 else winner]))
        if route == "exit":
            args = (self.root, self.cmd, 9)
            if self.orig:
                m.invoke_sparse(0x3B0830, *args)
            else:
                m.invoke(self.entry, *args)
                self.snap("end")
        elif self.orig:
            m.wr(self.frame + 0xA8, words(self.root))
            m.uc.reg_write(BX, self.root)
            m.uc.reg_write(R15, 1)
            m.uc.reg_write(BP, self.frame + 0x1000)
            m.invoke_sparse(0x3A6C0D, stack=self.frame)
        else:
            if self.root_spill is not None:
                m.wr(self.frame + self.root_spill, words(self.root))
            m.uc.reg_write(SP, self.frame)
            m.uc.reg_write(self.state_register, 1)
            m.uc.reg_write(self.root_register, self.root)
            m.uc.emu_start(self.setup, m.RET_SENTINEL, timeout=5_000_000)
            check(m.uc.reg_read(IP) == m.RET_SENTINEL)
        if not self.orig:
            expected = ["create", "index", "drop", "mute"] if route == "exit" else []
            check(self.bus_calls == expected, self.bus_calls)
        if not self.orig and self.inline_stop:
            stopped = route == "exit" or previous == 6
            check(self.disconnected == self.dropped == stopped)
            check(m.rq(self.be + 0x1F8) == (0 if stopped else m.queue))
        check(self.pending is None and m.rq(self.mods + 16) == 0)
        return self.log


def validate(vm, route, previous, winner, key):
    rows = vm.run(route, previous, winner, key)
    active = route == "exit" or previous != 1
    valid = previous == 6 and key is not None
    won = valid and winner == 0
    take = f"key.{vm.none}"
    expected = []
    if active:
        expected.append("gate")
        if valid:
            expected.extend(["lookup", "winner"])
        if won:
            expected.append("progress")
        if route == "exit":
            expected.extend(["show", "recorder", "replay", "unmute"])
            if key:
                expected.append("free")
            expected.append(take)
            expected.extend(["client", "server"])
            if vm.video:
                expected.append("video")
        else:
            if previous == 6:
                expected.extend(["client", "server", "show"])
            expected.append("prev.1")
    expected.append("end")
    check([e[0] for e in rows] == expected, (expected, rows))
    check([v for _, v in vm.mod_borrows] == [1, 0] * (valid + (route == "exit")), vm.mod_borrows)
    for name, present, past, counts in rows:
        be = 0
        if name in ("lookup", "winner"):
            be = 1
        if name in ("client", "server", "video"):
            be = -1
        if name == "recorder":
            be = -1
        if route == "exit" and name in ("replay", "unmute", "free", take):
            be = -1
        check(
            counts
            == (
                be,
                int(name in ("lookup", "recorder")),
                0,
                -int(name == "progress"),
                -int(name == "unmute"),
                -int(name == "replay"),
            ),
            (name, counts),
        )
        if name in (
            "gate",
            "lookup",
            "winner",
            "progress",
            "show",
            "recorder",
            "replay",
            "unmute",
            "free",
        ):
            check(present == int(key is not None), (name, present))
        if name in ("client", "server", "video", "end"):
            check(
                present == int(route == "setup" and key is not None),
                (name, present),
            )
        if not name.startswith("key."):
            check(past == (1 if route == "setup" and name == "end" else previous))
    check(vm.m.rq(vm.gsm) == vm.old_count and vm.m.rq(vm.rec) == vm.rec_count)
    if route == "setup" and key is not None:
        check(vm.m.rd(vm.slot, 24) == vm.initial)
    if active:
        expected_borrows = [1, 0] if valid else []
        if route == "exit":
            expected_borrows += [-1, 0]
        elif previous == 6:
            expected_borrows += [-1, 0, -1, 0]
        check([x[1] for x in vm.borrows] == expected_borrows, vm.borrows)
    else:
        check(not vm.borrows)
    return [
        (name if not name.startswith("key.") else "clear", held, prev, counts)
        for name, held, prev, counts in rows
        if name != "video"
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    check(__debug__, "assertions required by imported oracles")
    reference = {}
    for path in [None, args.player] if args.player else [None]:
        vm = Trial(path)
        print(
            "Linux original" if path is None else "player",
            SHA256 if path is None else hashlib.sha256(path.read_bytes()).hexdigest(),
        )
        for route in ["exit", "setup"]:
            totals = Counter()
            for prev, winner, key in product(
                range(8), range(4), [None, b"level_4", "键level_5".encode()]
            ):
                result = validate(vm, route, prev, winner, key)
                case = (route, prev, winner, key)
                if path is None:
                    reference[case] = result
                else:
                    check(reference[case] == result, (case, result, reference[case]))
                totals.update(row[0] for row in result)
                if args.trace and prev == 6 and winner == 0 and key == b"level_4":
                    print(route)
                    for p, event in zip(vm.where, vm.log):
                        print(p, event)
                    print("root slot reads", vm.access)
                    print("backend flag writes", vm.borrows)
                    print("module flag writes", vm.mod_borrows)
            check(totals["end"] == 96 and totals["gate"] == (96 if route == "exit" else 84))
            print(route, dict(totals))


if __name__ == "__main__":
    main()
