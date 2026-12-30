#!/usr/bin/env python3
"""Compare live GraphwarPlane::draw reveal, fade and retirement in two Linux ELFs.

Use the native client constructors, remote decoders, managers, samplers, clocks
and drawing routines. No actual engine, sockets, user settings or GUI needed.
Run from the repository root with PYTHONPATH=re/tools and Python -B.
"""

import argparse
import gzip
import json
from itertools import zip_longest
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import (
    UC_X86_REG_R13 as R13,
    UC_X86_REG_R14 as R14,
    UC_X86_REG_R15 as R15,
    UC_X86_REG_RBP as BP,
)

from campaign_dispatch import calls
from client_function_oracle import frame
from game_client_oracle import HIGH
from input_signal_lifetime import Player
from linux_oracle import LinuxOracle, REF_DIR, _require as check, emu
from plane_draw_oracle import Shot
from plane_oracle import f32
from history_recording_pair import RoomSymbols, arm_owner
from legacy_room import called
from player_client_machine import PlayerRoom, PLAYER_CLIENT_CTOR
from player_machine import AX, DI, SI, DX, CX, R8, R9, XMM0, SP, IP, rustc_196
from ring_draw_lifetime import MASK, Q, S, TICK, fl, observe_clock, x32


class Original(Shot):
    def __init__(self):
        super().__init__()
        self.hook_funcs.pop(self.rq(0x9BA7E8))  # Execute the native axis guard release.
        self.binds = 0
        self.draw_frame(100, 3, 0, remove=True)  # consume the dummy line in Init
        self.hook_funcs.pop(0x519530)  # run the actual interpolation routine
        self.entry = 0x4B5DF0
        self.niche = S
        self.mode = self.managers[-1] + 24
        self.tracking = False

    def axis_borrow(self, u):
        super().axis_borrow(u)
        self.wr(u.reg_read(DI) + 16, Q(1))  # One outstanding mutable borrow.
        self.wr(self.guard + 24, Q(1))
        self.binds += 1

    def now(self, u):
        if getattr(self, "tracking", False):
            self.time_reads += 1
        return super().now(u)

    def record(self, label):
        if getattr(self, "tracking", True):
            super().record(label)

    def feed(self, events):
        # The connection probe advances one tick. Restore its base and remove
        # the frozen instant, which was set only for the previous draw.
        self.wr(self.tick, pack("<QI4xQI4xQI4x", *divmod(self.timer, S), 0, 0, 0, self.niche))
        self.run("draw", [frame(key, **data) for key, data in events], [])


class Rebuilt(PlayerRoom):
    _hook = Player._hook
    legacy = None

    def pick(self, suffix):
        if self.legacy is None:
            legacy = any(n == arm_owner("GraphwarGameClient") + "::new" for _, n in self.symbols)
            self.legacy = legacy
            if legacy:
                check(rustc_196(self.binary_file), "unverified legacy compiler")
                check(not any(n.endswith(PLAYER_CLIENT_CTOR) for _, n in self.symbols),
                      "mixed client constructors")
        if not self.legacy:
            return super().pick(suffix)
        if suffix == PLAYER_CLIENT_CTOR:
            return self.one(arm_owner("GraphwarGameClient") + "::new")
        if isinstance(suffix, tuple):
            check(all(n.startswith("::GraphwarRemoteEventHandler>::handle_client_remote_event::")
                      for n in suffix), suffix)
            return self.one(arm_owner("GraphwarRemoteEventHandler") + "::handle_client_remote_event")
        if suffix.startswith("::Graphwar") and ">::" in suffix and " as " not in suffix:
            owner, name = suffix[2:].split(">::", 1)
            ty = ("gw2_rebuild::graphwar_function_manager::GraphwarFunctionData"
                  if owner == "GraphwarFunctionData" else arm_owner(owner))
            return self.one(ty + "::" + name)
        if suffix.startswith("::FunctionDrawer>::"):
            return self.one(arm_owner("FunctionDrawer") + "::" + suffix.split(">::")[1])
        # Only non-generic Godot methods have this simple legacy spelling.
        if suffix.startswith(("::InitTracker>::", "::Control>::", "::CanvasItem>::",
                              "::Node2D>::", "::Line2D>::", "::Node>::")):
            suffix = suffix.replace(">::", "::")
        return super().pick(suffix)

    def manager(self, slug):
        if not self.legacy:
            return super().manager(slug)
        if not hasattr(self, "by_type"):
            # Lookup names no longer say which Rc they return. Recover the
            # owners independently from registry vtables and subscriptions.
            self.names = self.symbols
            types = RoomSymbols.legacy_module_types(self)
            self.by_type = {}
            for pc in self.sites(arm_owner("GraphwarModuleContainer") + "::get_module_wk"):
                rc = self.invoke(pc, self.modules)
                check(self.rq(self.rq(self.modules) + 16) == 0, "leaked registry borrow")
                if rc:
                    check(rc in types and types[rc] not in self.by_type and self.rq(rc) == 2,
                          ("module getter", pc, rc))
                    self.by_type[types[rc]] = rc + 24
                    self.wr(rc, Q(1))  # Release the temporary lookup clone.
            absent = {"FunctionHistoryRecorder", "GraphwarClientConnectionHandler",
                      "GraphwarLocalPlayerManager"}
            check(set(self.by_type) == set(types.values()) - absent, "legacy weak lookups")
        return self.by_type["Graphwar" + "".join(w.title() for w in slug.split("_"))]

    def hook_legacy_control(self):
        # Generic Rust names have lost their type parameters. Resolve the
        # concrete callees from the owning methods, checking call multiplicities.
        raw = "godot_core::obj::raw_gd::RawGd<T>::"
        entry = self.entry
        self._hook(called(self, entry, "godot_core::obj::traits::WithBaseField::base_mut", 3),
                   lambda u: self.wr(u.reg_read(DI), Q(0, 0, 0, 1, 2)))
        guard = "<godot_cell::guards::InaccessibleGuard<T> as core::ops::drop::Drop>::drop"
        self._hook(called(self, entry, guard, 6), lambda u: 0)
        self._hook(called(self, entry, "godot_core::obj::gd::Gd<T>::from_obj_sys_weak", 1),
                   lambda u: u.reg_write(DX, 2) or 1)
        self._hook(called(self, entry, raw + "bind_mut", 1), self.axis_borrow)
        rtti = raw + "check_rtti"
        # remove_function has only a Line2D receiver. draw also checks Control.
        line = called(self, self.pick("::FunctionDrawer>::remove_function"), rtti, 1)
        targets = set(self.sites(rtti))
        hits = [t for _, _, t in calls(self, entry) if t in targets]
        control, = set(hits) - {line}
        check(hits.count(line) == 1 and hits.count(control) == 7, "unexpected draw checks")
        for pc in (line, control):
            self._hook(pc, lambda u: 0)

    def line_calls(self):
        update = self.pick("::FunctionDrawer>::update_function")
        ctor = called(self, update, "godot_core::classes::class_runtime::construct_engine_object", 1)
        arg = ("<&godot_core::obj::gd::Gd<T> as godot_core::meta::args::as_arg::"
               "AsArg<godot_core::obj::gd::Gd<Base>>>::into_arg")
        wrapper = called(self, update, arg, 1)
        cast = called(self, wrapper, "godot_core::obj::raw_gd::RawGd<T>::owned_cast", 1)
        return ctor, wrapper, cast

    def __init__(self, path):
        super().__init__(path, 77)
        self.decode = self.pick("::GraphwarEvent>::deserialize")
        self.entry = self.pick(
            "::graphwar_plane::GraphwarPlane as godot_core::gen::classes::control::re_export::IControl>::draw"
        )
        self.niche = S if rustc_196(path) else 2**32 - 1
        check(self.u32(self.tick + 40) == self.niche, "initial Option<Instant>")
        self.functions = self.rq(self.managers[8] + 24)
        self.mode = self.managers[15]
        self.owner = self.alloc(0x300)
        self.wr(self.owner, Q(2, 1, 0))
        self.wr(self.owner + 0x1F8, self.rd(self.client, 72))
        self.client = self.owner + 0x1F8
        self.modules = self.client + 64
        self.handler = self.client + 8
        self.scene = self.alloc(0x110)
        self.wr(self.scene + 0x68, Q(1, 10, 11))
        empty = self.alloc(16)
        self.wr(empty, b"\xff" * 16)
        self.wr(self.scene + 0x80, Q(empty, 0, 0, 0, 808, 17, 10, 11, 1))
        self.guard, self.axis = self.alloc(64), self.alloc(64)
        if self.legacy or any(n.endswith("::GraphwarPlane>::live_backend") for _, n in self.symbols):
            self._hook("::GraphwarPlane>::live_backend", self.backend)
        else:
            from plane_root import install_plane_root
            install_plane_root(self, self.symbols, self._hook)
        self._hook("::InitTracker>::assert_constructed", lambda u: 0)
        if self.legacy:
            self.hook_legacy_control()
            return
        self._hook(
            "::GraphwarPlane as godot_core::obj::traits::WithBaseField>::base_mut",
            lambda u: self.wr(u.reg_read(DI), Q(0, 0, 0, 1, 2)),
        )
        self._hook(self.base_guard_drop(self.entry), lambda u: 0)
        self._hook("::Control>>::from_obj_sys_weak", lambda u: u.reg_write(DX, 2) or 1)
        for pc, name in set(self.symbols):
            if name.endswith(("::Control>>::check_rtti", "::Line2D>>::check_rtti")):
                self._hook(pc, lambda u: 0)
        self._hook("::AxisDrawer>>::bind_mut", self.axis_borrow)

    def axis_borrow(self, u):
        check(u.reg_read(SI) == self.scene + 0xC8, "axis receiver")
        self.wr(u.reg_read(DI), Q(self.guard, self.axis, 1))
        self.wr(self.guard + 24, Q(1))
        self.binds += 1

    def backend(self, u):
        self.wr(self.owner, Q(self.rq(self.owner) + 1))
        return self.owner

    def host(self, u, name):
        if name == "clock_gettime" and getattr(self, "tracking", False):
            self.time_reads += 1
            self.wr(u.reg_read(SI), Q(*divmod(self.timer, S)))
            return 0
        return super().host(u, name)

    def feed(self, events):
        for name, data in events:
            raw = frame(name, **data)[2:]
            p, event = self.alloc(len(raw)), self.alloc(72)
            self.wr(p, raw)
            self.invoke(self.decode, event, p, len(raw))
            check(0 <= self.rq(event) - HIGH < 74, name)
            self.invoke(self.remote, event, self.client, self.modules)
        self.invoke(self.pump, self.handler)
        check(not self.rq(self.queue + 48) and not self.rq(self.queue + 72), "pending event")


class Renderer:
    def __init__(self, machine, previous=False):
        self.m = m = machine
        self.include_border = False
        self.lines = {}
        self.next_id = 0
        self.original = isinstance(m, Original)
        self.previous = previous
        self.releases = []
        self.construct_step = None
        self.pending_child = None
        # Observe the exact instruction that decrements RawTableInner::items.
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.items, begin=m.scene + 152, end=m.scene + 152)
        # Resolve original Godot boundaries from relocations, player from symbols.
        for slot, suffix, hook in [
            (0x9BB000, "::Control>::get_size", self.get_size),
            (0x9BC018, "::CanvasItem>::draw_set_transform_full", self.data("canvas", 5)),
            (0x9BC028, "::CanvasItem>::draw_rect_full", self.data("border", 1)),
            (0x9BB230, "::Node2D>::set_position", self.data("position", 2)),
            (0x9BBFA0, "::Line2D>::set_width", self.data("width", 1)),
            (0x9BB238, "::Node2D>::set_scale", self.data("scale", 2)),
            (0x9BBFA8, "::Line2D>::set_joint_mode", self.data("joint", 0)),
            (0x9BBF90, "::Line2D>::set_default_color", self.color),
            (0x9BB028, "::CanvasItem>::set_z_index", self.data("z", 0)),
            (0x9BB260, "::Node>::add_child_full", self.attach),
            (0x9BBF98, "::Line2D>::add_point_full", self.append),
            (0x9BBFB0, "::Line2D>::get_point_count", self.length),
            (0x9BBFB8, "::Line2D>::get_point_position", self.point),
            (0x9BBFC0, "::CanvasItem>::draw_circle_full", self.circle),
            (0x9BAD70, "::Node>::queue_free", self.free),
        ]:
            if self.original:
                m.hook(m.rq(slot), hook)
            else:
                m._hook(suffix, hook)
        if self.original:
            m.hook(0x420740, self.allocate)
            m.hook_funcs.pop(0x45C1A0)  # run into_arg after the dummy draw
            self.cast_return = 0x45C1ED
            m.hook(0x408D40, self.upcast)
            m.trace(0x4B631F, lambda u, pc: self.read_clock(u))
            m.trace(0x498C70, lambda u, pc: self.update(u))
            m.trace(0x4992B0, lambda u, pc: self.fade(u))
        else:
            line = "godot_core::gen::classes::line_2d::re_export::Line2D"
            ctor = f"::construct_engine_object::<{line}>"
            if m.legacy:
                alloc, start, cast = m.line_calls()
                m._hook(alloc, self.allocate)
                m._hook("::class_runtime::ensure_object_alive", self.line_alive)
            elif any(name.endswith(ctor) for _, name in m.symbols):
                m._hook(ctor, self.allocate)
                # Line2D's upcast check can be inlined independently of the
                # constructor and FunctionDrawer::draw.
                m._hook("::class_runtime::ensure_object_alive", self.line_alive)
            else:
                self.inline_line(line)
            # into_arg can be folded into ExAddChild::new. Run both down to the
            # Line2D to Node cast and check the owned argument at add_child_full.
            node = "godot_core::gen::classes::node::re_export::Node"
            gd = "godot_core::obj::gd::Gd"
            wrappers = {
                f"<&{gd}<{line}> as godot_core::meta::args::as_arg::AsArg<{gd}<{node}>>>::into_arg",
                f"<godot_core::gen::classes::node::ExAddChild>::new::<&{gd}<{line}>>",
            }
            if not m.legacy:
                cast = m.one(f"<godot_core::obj::raw_gd::RawGd<{line}>>::owned_cast::<{node}>")
                sites = {pc for pc, name in m.symbols if name in wrappers}
                if sites:
                    [start] = sites
                else:
                    # Both wrappers can be folded into the caller. Require a
                    # single Line2D cast followed immediately by the attach call.
                    start = m.pick("::FunctionDrawer>::update_function")
                    targets = [dst for _, _, dst in calls(m, start)]
                    attach = m.pick("::Node>::add_child_full")
                    check(targets.count(cast) == targets.count(attach) == 1
                          and targets.index(attach) == targets.index(cast) + 1,
                          "inlined Line2D child argument")
            end = min(pc for pc, _ in m.symbols if pc > start)
            (self.cast_return,) = (
                pc + size
                for pc, size, op, arg in Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(
                    m.rd(start, end - start), start
                )
                if (op, arg) == ("call", hex(cast))
            )
            m._hook(cast, self.upcast)
            m.clock_entry = m.pick("::GraphwarTickHandler>::get_fractional_tick")
            observe_clock(m)
            if not m.legacy and not any(n.endswith("::FunctionDrawer>::update_function") for _, n in m.symbols):
                self.inline_drawer()
                return
            for suffix, hook in [("update_function", self.update), ("update_function_fade", self.fade)]:
                pc = m.pick("::FunctionDrawer>::" + suffix)
                m.uc.hook_add(UC_HOOK_CODE, lambda u, *_, hook=hook: hook(u), begin=pc, end=pc)
            print(
                "player functions",
                *(
                    f"{key}={m.pick('::' + key):#x}"
                    for key in [
                        "GraphwarFunctionManager>::get_active_functions_on_tick",
                        "GraphwarFunctionData>::get_function_fade_on_tick",
                        "FunctionDrawer>::update_function",
                        "FunctionDrawer>::draw",
                        "FunctionDrawer>::update_function_fade",
                    ]
                ),
            )

    def line_alive(self, u):
        m = self.m
        iid, obj, ctx = (u.reg_read(r) for r in (DI, SI, DX))
        check(obj in self.lines and iid == obj + 100, ("line handle", obj, iid))
        check(m.rq(ctx + 16) == 6 and m.rd(m.rq(ctx + 8), 6) == b"Line2D", "line class")
        check(m.rq(ctx + 32) == 10 and m.rd(m.rq(ctx + 24), 10) == b"upcast_ref", "line operation")

    def inline_line(self, line):
        # Run the inlined constructor including from_obj_sys_or_none and notification.
        m = self.m
        name, stub = m.alloc(8), m.alloc(16)
        table = m.pick("::BindingStorage>::storage::BINDING")
        m.wr(table + 0x14F0, b"\1")
        m.wr(table + 0x460, Q(stub))
        m._hook("::BindingStorage>::ensure_main_thread", lambda _: 0)

        def step(current, following, valid=True, result=None):
            check(self.construct_step == current and valid, ("line constructor", current))
            self.construct_step = following
            return result

        def construct(u):
            step("new", "id", u.reg_read(DI) == name)
            return self.allocate(u)

        def instance_id(u):
            ret = m.rq(u.reg_read(SP))
            caller = max(pc for pc, _ in m.symbols if pc < ret)
            check(caller in constructors, "instance ID caller")
            return step("id", "notify", u.reg_read(DI) == self.next_id, self.next_id + 100)

        def notify(u):
            obj = m.rd(u.reg_read(DI), 16)
            step("notify", None, obj == Q(self.next_id, self.next_id + 100) and u.reg_read(SI) == 0)

        # FunctionDrawer::draw also uses the class ID for an inlined RTTI check.
        def to_cow(u):
            step("class", "alive", m.rd(u.reg_read(SI), 2) == b"\3\0")
            m.wr(u.reg_read(DI), Q(MASK, name, 6))

        def alive(u):
            step("alive", None)
            self.line_alive(u)

        m.wr(name, b"Line2D")
        m._hook("::ClassId>::to_cow_str", to_cow)
        m._hook("::class_runtime::ensure_object_alive", alive)
        cls = f"<{line} as godot_core::obj::traits::GodotClass>::class_id"
        constructors = m.sites(f"<godot_core::obj::gd::Gd<{line}>>::from_obj_sys_or_none")
        m._hook(cls, lambda _: step(None, "class", result=3))
        m._hook(
            "::ClassId>::string_sys",
            lambda u: step("class", "new", m.rd(u.reg_read(DI), 2) == b"\3\0", name),
        )
        m._hook("godot_ffi::classdb_construct_object", construct)
        m._hook(stub, instance_id)
        m._hook("::Object>::notify", notify)

    def inline_drawer(self):
        """Observe the optimized drawer directly in GraphwarPlane::draw."""
        m = self.m
        names = ("::FunctionDrawer>::draw", "::FunctionDrawer>::update_function_fade")
        check(not any(n.endswith(names) for _, n in m.symbols), "partially inlined drawer")
        end = min(pc for pc, _ in m.symbols if pc > m.entry)
        cs = Cs(CS_ARCH_X86, CS_MODE_64)
        cs.detail = True
        code = list(cs.disasm(m.rd(m.entry, end - m.entry), m.entry))
        ops = [f"{i.mnemonic} {i.op_str}" for i in code]

        def locate(*seq):
            hits = [k for k, op in enumerate(ops) if op == seq[0] and ops[k : k + len(seq)] == list(seq)]
            check(len(hits) == 1, ("inline drawer", seq, hits))
            return hits[0]

        if "mov r14, qword ptr [rsi - 0x20]" in ops:
            check(ops.count("mov r14, qword ptr [rsi - 0x20]") == 1
                  and "mov rax, qword ptr [rsi - 0x20]" not in ops, "ambiguous drawer layout")
            return self.inline_r14_drawer(code, ops, locate)

        def slot(offset):
            return f"[rsp + {offset:#x}]" if offset else "[rsp]"

        # The length can survive in a register or spill to the same slot
        # later reused for the count. Match its reload before installing hooks.
        ptr = locate("mov rax, qword ptr [rsi - 0x20]")
        path_slot = code[ptr + 1].disp
        layouts = {
            (0, "r13"): (R13, 0x18, 0x148),
            (0x160, "r13"): (R13, 0x10, 0xE0),
            (0x158, "r15"): (R15, 0, 0x138),
            (0x158, "rax"): (AX, 0, 0x90),
        }
        reg = code[ptr + 2].op_str.split(",")[0]
        check((path_slot, reg) in layouts, ("unknown length layout", hex(path_slot), reg))
        length, sid_slot, count_slot = layouts[path_slot, reg]
        # Another 1.96 layout saves the prefix in rbp and the owner in r13d.
        saved = "cmovb rbp, r15" in ops
        if saved:
            check((length, sid_slot) == (R15, 0), "saved prefix layout")
            count_slot = 0x120
        owner, count = slot(sid_slot), slot(count_slot)
        spill = length == AX
        path_ops = [
            f"mov qword ptr {slot(path_slot)}, rax",
            f"mov {reg}, qword ptr [rsi - 0x18]",
        ]
        if spill:
            path_ops.append(f"mov qword ptr {count}, rax")
        path_ops.append(f"mov eax, dword ptr {owner}")
        check(ops[ptr + 1 : ptr + 1 + len(path_ops)] == path_ops, "path, length and owner")
        if saved:
            prefix = locate(
                "cmp r15, rbp", "cmovb rbp, r15", "mov r13d, dword ptr [rsp]",
                "mov dword ptr [rsp + 0x30], r13d",
            ) + 2
            check(ops[prefix + 4] == f"mov qword ptr {count}, rbp", "saved line count")
        else:
            prefix = locate(
                f"cmp {reg}, rcx", f"cmovb rcx, {reg}", f"mov qword ptr {count}, rcx",
                "mov dword ptr [rsp + 0x30], ebp" if spill else f"mov r14d, dword ptr {owner}",
            ) + 2
        if spill:
            check(ops[prefix - 3] == f"mov rax, qword ptr {count}", "length reload")
        high = "ecx" if spill else "r15d"
        combine = "or r15d, eax" if saved else "or r15, rax"
        rgb = locate(
            "movzx eax, word ptr [rcx + r8*8 - 4]", f"movzx {high}, byte ptr [rcx + r8*8 - 2]",
            f"shl {high}, 0x10", "or ecx, eax" if spill else combine,
        )
        if saved or length == R13:
            line_fields = ("r13d", 0x30, 0x118) if saved else ("r14d", 0x50, 0x120)
            sid, offset, key_slot = line_fields
            update = locate(
                "mov r15d, 0xff", f"mov dword ptr {slot(offset)}, {sid}",
                f"mov rdi, qword ptr {slot(key_slot)}", f"lea rsi, {slot(offset)}",
            ) + 1
            check(ops[rgb + 4] == f"jmp {code[update].address:#x}", "packed RGB")
            if not saved:
                fade = locate("mov dword ptr [rsp + 0x20], ebp", "cmp qword ptr [r13 + 0x98], 0")
            tick_slot = 0x12C
        else:
            sid = "ebp" if spill else "r14d"
            key = slot(0x110 if spill else 0x118)
            update = locate(
                f"mov {sid}, dword ptr {owner}", f"mov dword ptr [rsp + 0x30], {sid}",
                f"mov rdi, qword ptr {key}", "lea rsi, [rsp + 0x30]",
            ) + 1
            if spill:
                check(ops[rgb + 4] == "mov dword ptr [rsp + 0x100], ecx", "saved RGB")
            check(rgb + 5 + int(spill) == update, "packed RGB")
            default = "dword ptr [rsp + 0x100]" if spill else "r15d"
            for target in (update - 1, update):
                locate(f"mov {default}, 0xff", f"jmp {code[target].address:#x}")
            tick_slot = 0x11C if spill else 0x124
        if length != R13:
            fade = locate(
                "mov dword ptr [rsp + 0x70], ebp", "mov rax, qword ptr [rsp + 0x10]",
                "cmp qword ptr [rax + 0x98], 0",
            )
        check(ops[update + 3] == f"call {m.pick('::hash_one::<&u32>'):#x}", "line key hash")
        call = code[fade - 1]
        check(
            ptr < prefix < update < fade and ops[fade - 1].startswith("call qword ptr [rip "),
            "draw order",
        )
        check(
            m.rq(call.address + call.size + call.disp)
            == m.pick("::GraphwarFunctionData>::get_function_fade_on_tick"),
            "alpha source",
        )
        args = [f"mov ebp, dword ptr {owner}"]
        if spill:
            args.append("lea rdi, [r12 + 0x18]")
        args.extend(["mov esi, ebp", f"mov edx, dword ptr {slot(tick_slot)}"])
        check(ops[fade - 1 - len(args) : fade - 1] == args, "fade arguments")

        pending = []

        def snapshot(u, *_):
            sp = u.reg_read(SP)
            check(not pending, "unfinished line update")
            n = u.reg_read(length)
            if spill:
                check(n == m.rq(sp + count_slot), "length before count")
            pending.append((m.u32(sp + sid_slot), m.rq(sp + path_slot), n, u.reg_read(BP if saved else CX)))

        def line(u, *_):
            sp = u.reg_read(SP)
            sid, path, n, count = pending.pop()
            key_reg = R13 if saved else (BP if spill else R14)
            check(
                (sid, path, count) == (u.reg_read(key_reg), m.rq(sp + path_slot), m.rq(sp + count_slot)),
                "line arguments",
            )
            color = m.u32(sp + 0x100) if spill else u.reg_read(R15)
            self.record_update(sid, path, n, count, color)

        for index, hook in [(prefix, snapshot), (update, line), (fade, lambda u, *_: self.fade(u, BP))]:
            pc = code[index].address
            m.uc.hook_add(UC_HOOK_CODE, hook, begin=pc, end=pc)
        print("inline drawer prefix, update, fade", *(hex(code[i].address) for i in (prefix, update, fade)))

    def inline_r14_drawer(self, code, ops, locate):
        """1.96 saves the path after a second lookup and reuses r13 for RGB."""
        m = self.m
        check(rustc_196(m.binary_file), "unverified r14 drawer compiler")
        key_hash = f"call {m.pick('::hash_one::<&u32>'):#x}"
        tick = locate("mov dword ptr [rsp + 0x124], ebx", "mov qword ptr [rsp + 0x18], r13")
        owner = locate("mov dword ptr [rsp + 8], ebp", "mov dword ptr [rsp + 0x30], ebp")
        ptr = locate(
            "mov r14, qword ptr [rsi - 0x20]", "mov rax, qword ptr [rsi - 0x18]",
            "mov qword ptr [rsp + 0xd0], rax", "mov eax, dword ptr [rsp + 8]",
            "mov dword ptr [rsp + 0x30], eax", "mov rdi, r15", "lea rsi, [rsp + 0x30]", key_hash,
        )
        saved = locate("mov qword ptr [rsp + 0x158], r14", "add rbp, rsi", "cmp byte ptr [rbp - 8], 0")
        prefix = locate(
            "mov rax, qword ptr [rsp + 0xd0]", "cmp rax, r13", "cmovb r13, rax",
            "mov ebp, dword ptr [rsp + 8]", "mov dword ptr [rsp + 0x30], ebp",
            "mov r14, qword ptr [rsp + 0x18]", "cmp qword ptr [r14 + 0x48], 0",
            "mov qword ptr [rsp + 0xd0], r13",
        ) + 3
        sentinel = "movabs r14, 0x7fffffffffffffff"
        update = locate(
            sentinel, "mov ebp, dword ptr [rsp + 8]", "mov dword ptr [rsp + 0x30], ebp",
            "mov rdi, qword ptr [rsp + 0x118]", "lea rsi, [rsp + 0x30]", key_hash,
        ) + 2
        # Missing owner mapping keeps ebp; missing color must reload it.
        no_owner = locate("mov r13d, 0xff", sentinel, f"jmp {code[update].address:#x}")
        no_color = locate("mov r13d, 0xff", f"jmp {code[update - 2].address:#x}")
        check(ops[prefix + 5 : prefix + 9] == [
            f"je {code[no_owner].address:#x}", "mov rdi, qword ptr [rsp + 0x150]",
            "lea rsi, [rsp + 0x30]", key_hash,
        ], "owner lookup")
        check(ops[no_owner + 3 : no_owner + 11] == [
            "neg r8", "mov ebp, dword ptr [rcx + r8*8 - 4]", "mov dword ptr [rsp + 0x30], ebp",
            "cmp qword ptr [r14 + 0x48], 0", f"je {code[no_color].address:#x}",
            "mov rdi, qword ptr [rsp + 0x140]", "lea rsi, [rsp + 0x30]", key_hash,
        ], "color lookup")
        rgb = locate(
            "neg r8", "movzx eax, word ptr [rcx + r8*8 - 4]", "movzx r13d, byte ptr [rcx + r8*8 - 2]",
            "shl r13d, 0x10", "or r13d, eax",
        )
        check(no_color + 2 == rgb and rgb + 5 == update - 2, "packed RGB")
        path = locate(
            "shl r14, 4", "mov rax, qword ptr [rsp + 0x158]", "add r14, rax", "shl r13, 4", "add r13, rax",
        )
        args = locate(
            "mov rax, qword ptr [rsp + 0xd0]", "mov qword ptr [rbp - 8], rax", sentinel,
            "lea rdi, [rbx + 0x18]", "mov esi, dword ptr [rsp + 8]",
            "mov edx, dword ptr [rsp + 0x124]", "mov ebp, dword ptr [rsp + 0x28]",
        ) + 3
        fade = locate(
            "mov eax, dword ptr [rsp + 8]", "mov dword ptr [rsp + 0x70], eax",
            "mov rax, qword ptr [rsp]", "cmp qword ptr [rax + 0x98], 0",
        ) + 1
        check(tick < owner < ptr < saved < prefix < no_owner < no_color < update < path < args,
              "r14 draw order")
        call = code[fade - 2]
        check(args + 4 == fade - 2 and ops[fade - 2].startswith("call qword ptr [rip ")
              and m.rq(call.address + call.size + call.disp)
              == m.pick("::GraphwarFunctionData>::get_function_fade_on_tick"), "alpha source")

        pending = []

        def snapshot(u, *_):
            sp = u.reg_read(SP)
            check(not pending, "unfinished line update")
            n = u.reg_read(AX)
            check((u.reg_read(R14), n) == (m.rq(sp + 0x158), m.rq(sp + 0xD0)), "path and length")
            pending.append((m.u32(sp + 8), u.reg_read(R14), n, u.reg_read(R13)))

        def line(u, *_):
            sp = u.reg_read(SP)
            sid, ptr, n, count = pending.pop()
            check((sid, ptr, count) == (u.reg_read(BP), m.rq(sp + 0x158), m.rq(sp + 0xD0)), "line arguments")
            self.record_update(sid, ptr, n, count, u.reg_read(R13))

        for index, hook in [(prefix, snapshot), (update, line), (fade, lambda u, *_: self.fade(u, AX))]:
            pc = code[index].address
            m.uc.hook_add(UC_HOOK_CODE, hook, begin=pc, end=pc)
        print("inline drawer prefix, update, fade", *(hex(code[i].address) for i in (prefix, update, fade)))

    def read_clock(self, u):
        self.m.fractional.append(u.reg_read(XMM0) & MASK)

    def get_size(self, u):
        u.reg_write(XMM0, f32(750))
        u.reg_write(XMM0 + 1, f32(450))

    def key(self, u):
        return self.m.rq(u.reg_read(DI))

    def data(self, label, n):
        def capture(u):
            value = x32(u, n) if n else [u.reg_read(SI) & 0xFFFFFFFF]
            if label == "border" and self.include_border:
                rect = tuple(unpack("<4I", self.m.rd(u.reg_read(reg), 16)) for reg in (SI, DX))
                self.ops.append(("rect", *rect[0], *rect[1], u.reg_read(CX) & 255, *value, u.reg_read(R8) & 255))
                return
            if label not in ["canvas", "border"]:
                value.insert(0, self.key(u))
            self.ops.append((label, *value))

        return capture

    def allocate(self, u):
        self.next_id += 1
        line = self.next_id
        self.lines[line] = []
        self.ops.append(("new", line))
        u.reg_write(DX, line + 100)
        return line

    def upcast(self, u):
        check(self.m.rq(u.reg_read(SP)) == self.cast_return, "Line2D cast caller")
        ptr, line, iid = (u.reg_read(r) for r in (DI, SI, DX))
        check(self.pending_child is None and line in self.lines, "unexpected Line2D cast")
        check(line == self.next_id and iid == line + 100, ("line handle", line, iid))
        self.pending_child = Q(0, line, iid)
        self.m.wr(ptr, self.pending_child)
        return ptr

    def attach(self, u):
        child = self.m.rd(u.reg_read(SI), 24)
        check(child == self.pending_child, "Line2D node argument")
        check(self.m.rd(u.reg_read(DI), 16) == Q(10, 11), "line parent")
        check((u.reg_read(DX) & 255, u.reg_read(CX) & 0xFFFFFFFF) == (0, 0), "line flags")
        self.pending_child = None
        self.ops.append(("child", self.m.rq(u.reg_read(SI) + 8)))

    def color(self, u):
        self.ops.append(("rgba", self.key(u), *unpack("<4I", self.m.rd(u.reg_read(SI), 16))))

    def update(self, u):
        self.record_update(*(u.reg_read(r) for r in (SI, DX, CX, R8, R9)))

    def record_update(self, sid, ptr, n, count, rgb):
        check(n <= 5000 and count <= n, (sid, n, count))
        check(self.m.u32(self.m.functions + 16) == 1, "function data mutex not held")
        self.ops.append(("update", sid & 0xFFFFFFFF, n, count, rgb & 0xFFFFFFFF))
        self.vectors.append(self.m.rd(ptr, 16 * n))

    def fade(self, u, sid_reg=SI):
        check(self.m.u32(self.m.functions + 16) == 1, "function data mutex not held")
        self.ops.append(("fade", u.reg_read(sid_reg) & 0xFFFFFFFF, u.reg_read(XMM0) & MASK))

    def append(self, u):
        check(u.reg_read(SI) & 0xFFFFFFFF == 0xFFFFFFFF, "non-append index")
        line = self.key(u)
        xy = tuple(x32(u, 2))
        self.lines[line].append(xy)
        self.ops.append(("add", line, *xy))

    def length(self, u):
        check(self.m.u32(self.m.functions + 16) == 0, "leaked function data lock")
        line = self.key(u)
        n = len(self.lines[line])
        self.ops.append(("count", line, n))
        return n

    def point(self, u):
        idx = u.reg_read(SI)
        line = self.key(u)
        self.ops.append(("read", line, idx))
        x, y = self.lines[line][idx]
        u.reg_write(XMM0, x)
        u.reg_write(XMM0 + 1, y)

    def circle(self, u):
        check((u.reg_read(DX) & 255, u.reg_read(CX) & 255) == (1, 0), "circle flags")
        self.ops.append(("head", *x32(u, 4), *unpack("<4I", self.m.rd(u.reg_read(SI), 16))))

    def items(self, u, access, addr, size, value, _):
        if addr == self.m.scene + 152 and size == 8 and value == 0 and self.m.rq(addr) == 1:
            self.release_ops.append(("remove", hex(u.reg_read(IP))))

    def free(self, u):
        m = self.m
        line = self.key(u)
        # A snapshot only after draw returns misses removal before queue_free.
        buckets = list(LinuxOracle.buckets(m, m.scene + 128, 48))
        check(m.rq(m.scene + 152) == len(buckets), "line presence")
        cached = [(m.u32(p), m.rq(p + 8), m.rq(p + 40), p + 8 == u.reg_read(DI)) for p in buckets]
        self.release_ops.append(("queue_free", hex(m.rq(u.reg_read(SP))), cached))
        self.ops.append(("free", line, len(self.lines.pop(line))))

    def verify_release(self, tick, before):
        if not self.release_ops:
            return
        [row] = before
        events = self.release_ops
        check(len(events) == 2, ("missing release stage", tick, events))
        free, remove = events[::-1] if self.previous else events
        check(free[0] == "queue_free" and remove[0] == "remove", ("release order", tick, events))
        check(
            free[2] == ([] if self.previous else [(*row[:3], True)]),
            ("cache during queue_free", tick, events),
        )
        if self.original:
            check((free[1], remove[1]) == ("0x498c3d", "0x48685e"), "reference sites")
        check(not self.table(), "line still cached after release")
        self.releases.append(dict(tick=tick, sid=row[0], handle=row[1], written=row[2], ops=events))

    def table(self):
        m = self.m
        rows = sorted(
            (m.u32(p), m.rq(p + 8), m.rq(p + 40), *unpack("<4I", m.rd(p + 24, 16)))
            for p in LinuxOracle.buckets(m, m.scene + 128, 48)
        )
        check(len(rows) == len(self.lines) == m.rq(m.scene + 152), "table count")
        for _, line, written, *_ in rows:
            check(len(self.lines[line]) == written, "written count")
        return rows

    def draw(self, tick, ns, frozen):
        m = self.m
        check(0 <= ns < TICK, ns)
        base = 13 * S - 1
        elapsed = tick * TICK
        m.timer = base + elapsed + ns
        slot = divmod(m.timer, S) if frozen else (0, m.niche)
        m.wr(m.tick, pack("<QI4xQI4xQI4x", *divmod(base, S), *divmod(elapsed, S), *slot))
        m.wr(m.tick + 64, pack("<I", tick))
        self.ops, self.vectors, self.release_ops = [], [], []
        before = self.table()
        m.actions, m.fractional, m.time_reads = [], [], 0
        m.tracking = True
        m.binds = 0
        m.invoke(m.entry, m.scene)
        check(m.binds == 1 and m.rd(m.guard + 16, 32) == Q(0, 0, 0, 0), "axis guard release")
        m.tracking = False
        check(self.construct_step is None, "unfinished line construction")
        check(self.pending_child is None, "missing line attachment")
        check(m.rq(m.owner + 16) == 0 and m.u32(m.functions + 16) == 0, "leaked borrow")
        check(
            len(m.fractional) == 1 and m.time_reads == int(not frozen),
            ("clock reads", m.fractional, m.time_reads),
        )
        self.verify_release(tick, before)
        return m.fractional[0], self.ops, self.vectors, self.table()


def start_events(mode, expr, x, y, end, start=100):
    sid = 210
    return [
        ("GameStateInfo", {"game_state": "Setup"}),
        ("SoldierInfo", {"soldier_id": sid, "player_id": 20}),
        ("TeamInfo", {"entity_id": sid, "team": "Team1"}),
        ("ColorInfo", {"entity_id": 20, "color": {"r": 7, "g": 121, "b": 238}}),
        ("FunctionModeInfo", {"function_mode": mode}),
        ("FunctionInfo", {"owner_id": sid, "function": expr, "corrected_function": expr}),
        ("FunctionPoints", {"owner_id": sid, "start_x": x, "start_y": y, "end_x": end}),
        ("FunctionActive", {"owner_id": sid, "active_tick": start}),
    ]


def ops_named(ops, name):
    return [op[1:] for op in ops if op[0] == name]


def compact(rows):
    return json.dumps(rows, separators=(",", ":"), sort_keys=True).encode()


class Pair:
    def __init__(self, player, frozen, previous):
        self.runners = [Renderer(Original()), Renderer(Rebuilt(player), previous=previous)]
        self.frozen = frozen
        self.trace = sha256()
        self.frames = 0
        self.points = 0
        self.heads = 0
        self.freed = 0

    def feed(self, tick, events):
        for runner in self.runners:
            m = runner.m
            # The scripted Linux connection ticks immediately before dispatch.
            m.wr(m.tick + 64, pack("<I", tick - int(runner.original)))
            m.feed(events)
            check(m.u32(m.tick + 64) == tick, "event tick")

    def draw(self, tick, ns=0):
        a, b = [runner.draw(tick, ns, self.frozen) for runner in self.runners]
        clock, ops, vectors, table = a
        check(clock == b[0], ("fractional tick", tick, ns, fl(clock), fl(b[0])))
        if ops != b[1]:
            delta = next(
                (i, left, right)
                for i, (left, right) in enumerate(zip_longest(ops, b[1]))
                if left != right
            )
            raise AssertionError(("engine call or lookup", tick, ns, delta))
        check(vectors == b[2], ("full f64 trajectories", tick, ns))
        check(table == b[3], ("line table", tick, ns, table, b[3]))
        self.trace.update(compact((tick, ns, clock, ops, table)))
        for raw in vectors:
            self.trace.update(raw)
        self.frames += 1
        self.points += len(ops_named(ops, "add"))
        self.heads += len(ops_named(ops, "head"))
        self.freed += len(ops_named(ops, "free"))
        return a

    def shot(self, name, start, total, ode):
        """Cover every integer tick, and adjacent ns across the last point."""
        q, r = divmod(total, 30)
        end = start + q + 60 + int(r != 0)
        edge = (start + q, (r * TICK + 29) // 30)
        prev = (edge[0], edge[1] - 1) if r else (edge[0] - 1, TICK - 1)
        samples = {(t, 0) for t in range(start - 1, end + 2)}
        samples.update([(start, TICK - 1), (start + 1, 1), (start + 1, TICK - 1), (end - 1, TICK - 1)])
        first_more = (start + 1, (TICK + 29) // 30)
        preceding = (first_more[0], first_more[1] - 1)
        if total > 30:
            samples.update([prev, edge, preceding, first_more])
        for runner in self.runners:
            m = runner.m
            check(m.rd(m.mode + 0x1A, 1) == bytes([ode]), "mode")
        first, final, last, zero, freed = None, None, None, None, None
        raw = line = None
        written = 0
        marks = []
        for t, ns in sorted(samples):
            bits, ops, vectors, table = self.draw(t, ns)
            updates, fade = ops_named(ops, "update"), ops_named(ops, "fade")
            added, heads = ops_named(ops, "add"), ops_named(ops, "head")
            removed, created = ops_named(ops, "free"), ops_named(ops, "new")
            changed = ops_named(ops, "position")
            check(bool(changed) == (start + 1 < t <= end or (t == start + 1 and ns > 0)), "transform")
            check(bool(removed) == (t == end), ("removal", t, ns, removed))
            if removed:
                check(line is not None and removed == [(line, total)], "queue_free handle and count")
                freed = t
            t0 = (t, ns)
            if not start < t < end:
                check(not (updates or fade or added or table or heads or created), "invisible")
                continue
            [update], [(sid, alpha)], [cached], [path] = updates, fade, table, vectors
            owner, n, count, _rgb = update
            check(n == total and owner == sid == cached[0], "owner and length")
            check(count == min(total, int((fl(bits) - start) * 30)), ("prefix", t0, update))
            if total > 30 and t0 in (preceding, first_more):
                check(count == (31 if t0 == first_more else 30), ("first increment", t0, count))
            if raw is None:
                raw, line, first = path, cached[1], t0
                check(created == [(line,)] and count == min(total, 30), "first append")
            else:
                check(not created and cached[1] == line and raw == path, "line identity")
            check(cached[2] == count and len(added) == count - written, "append window")
            for i, point in enumerate(added, written):
                check(point == (line, *map(f32, unpack("<2d", raw[16 * i : 16 * i + 16]))), "point bits")
            written = count
            alpha32 = f32(fl(alpha))
            check(alpha32 == cached[-1] == ops_named(ops, "rgba")[-1][-1], "line alpha")
            expected = max(0.0, 1.0 - max(0, t - start - q) / 60.0)
            check(fl(alpha) == expected, ("alpha", t0, fl(alpha), expected))
            if alpha32:
                last = t
            elif zero is None:
                zero = t
            indices = [i for handle, i in ops_named(ops, "read") if handle == line]
            check(indices == list(range(count - 1, max(-1, count - 26), -5)), ("head indices", indices))
            for i, head in zip(indices, heads, strict=True):
                check(
                    head[:2] == tuple(map(f32, unpack("<2d", raw[16 * i : 16 * i + 16]))),
                    "head position",
                )
                check(head[-4:] == cached[-4:], "head rgba")
            if final is None and count == total:
                final = t0
            if t0 in (
                first,
                preceding,
                first_more,
                prev,
                edge,
                (start + q + 1, 0),
                (start + q + 59, 0),
                (start + q + 60, 0),
            ):
                marks.append([t, ns, count, len(added), f"{alpha32:08x}", indices])
        check(final == (edge if total > 30 else first), ("last point", final, edge))
        check((last, zero, freed) == (start + q + 59, end - 1 if r else None, end), "lifetime")
        return dict(
            case=name,
            active=start,
            total=total,
            sampled_frames=len(samples),
            first=first,
            final=final,
            last_nonzero=last,
            zero=zero,
            queue_free=freed,
            path_sha256=sha256(raw).hexdigest(),
            first_xy=unpack("<2d", raw[:16]),
            last_xy=unpack("<2d", raw[-16:]),
            marks=marks,
        )

    def interruption(self):
        # Same soldier, valid replacement between consecutive draws, then one
        # draw while the next FunctionInfo has no points or activation yet.
        self.feed(395, start_events("DiffEqFunction", "x", 0.0, 0.0, 2.0, 400))
        self.draw(400)
        self.draw(401)
        _, ops, [old], [entry] = self.draw(402)
        check(entry[2] == 60, "initial count")
        short = start_events("DiffEqFunction", "0", 0.0, 0.0, 0.25, 402)
        self.feed(403, short[-3:])
        _, ops, [new], [kept] = self.draw(403)
        check(len(new) == 27 * 16 and kept[1:3] == entry[1:3], "shorter path")
        check(not ops_named(ops, "add") and not ops_named(ops, "free"), "no append or free")
        indices = [i for _, i in ops_named(ops, "read")]
        check(indices == [59, 54, 49, 44, 39], "old comet")
        head = ops_named(ops, "head")[0]
        check(head[:2] == tuple(map(f32, unpack("<2d", old[59 * 16 : 60 * 16]))), "cached position")
        check(head[:2] != tuple(map(f32, unpack("<2d", new[-16:]))), "control")
        nxt = start_events("DiffEqFunction", "x", 0.0, 0.0, 2.0, 407)
        self.feed(405, nxt[-3:-2])
        _, ops, vectors, table = self.draw(405)
        check(ops_named(ops, "free") == [(entry[1], 60)] and not (vectors or table), "reset line")
        self.feed(406, nxt[-2:])
        self.draw(407, TICK - 1)
        _, ops, _, [active] = self.draw(408)
        check(
            active[1] != entry[1] and active[2] == 30 and len(ops_named(ops, "add")) == 30,
            "replacement line",
        )
        _, ops, _, table = self.draw(477)
        check(ops_named(ops, "free") == [(active[1], 30)] and not table, "skip to expired")
        return dict(
            case="interruption",
            old=60,
            new=27,
            kept=kept[2],
            head_indices=indices,
            queued_at=405,
            new_line_at=408,
            new_count=30,
            skipped_tail_free=477,
        )


REPLAY_SHA = "d01bb2fee997fda2fb36734e5fe502d010f38d5f874d6b131f971e7268fedb4d"


def run(player, replay, frozen, previous):
    p = Pair(player, frozen, previous)
    rows = []
    for mode, expr, end, start, n in [
        ("DiffEqFunction", "x", 2.0, 100, 299),
        ("NormalFunction", "0", 1.96, 200, 210),
        ("NormalFunction", "0", 0.0, 280, 1),
    ]:
        p.feed(start - 4, start_events(mode, expr, 0.0, 0.0, end, start))
        rows.append(p.shot(f"{mode}-{expr}-{n}", start, n, mode == "DiffEqFunction"))
    rows.append(p.interruption())
    blob = replay.read_bytes()
    check(sha256(blob).hexdigest() == REPLAY_SHA, "unexpected replay bytes")
    events = gzip.decompress(blob).splitlines()

    def group(*lines):
        data = []
        times = set()
        for line in lines:
            row = json.loads(events[line - 1])
            [(key, value)] = row["event"].items()
            check(frame(key, **value)[2:] in events[line - 1], ("changed wire payload", line))
            data.append((key, value))
            times.add(row["tick"])
        [t] = times
        p.feed(t, data)
        return data[-1][1]

    group(141, 147, 175, 178)
    for info, active, effect, n in [(265, 269, 270, 1918), (301, 304, 305, 1689)]:
        group(info, info + 1)
        start = group(active)["active_tick"]
        row = p.shot(f"{replay.name}:{info}", start, n, True)
        explosion = json.loads(events[effect - 1])["event"]["EffectInfo"]
        row.update(
            explosion_tick=explosion["start_tick"], explosion_xy=(explosion["pos_x"], explosion["pos_y"])
        )
        rows.append(row)
    check(all(len(m.releases) == p.freed == 7 for m in p.runners), "missing queue_free")
    return dict(
        cases=rows,
        frames=p.frames,
        appends=p.points,
        heads=p.heads,
        original_release=p.runners[0].releases,
        player_release=p.runners[1].releases,
        queue_free=p.freed,
        trace_sha256=p.trace.hexdigest(),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    image = parser.add_mutually_exclusive_group(required=True)
    image.add_argument("--player", type=Path, help="strict candidate, queue_free before eviction")
    image.add_argument("--previous", type=Path, help="negative control, must evict before queue_free")
    parser.add_argument(
        "--replay", type=Path, default=REF_DIR / "replays/gw2-replays-snapshot/replays/1782764906"
    )
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--output", type=Path, help="write paired summary")
    output.add_argument(
        "--check",
        nargs="?",
        const=True,
        type=Path,
        help="verify behavior, optionally compare against a saved summary",
    )
    args = parser.parse_args()
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    path = args.previous or args.player
    previous = bool(args.previous)
    running = run(path, args.replay, False, previous)
    frozen = run(path, args.replay, True, previous)
    check(running == frozen, "clock sources disagree")
    out = dict(
        original_sha256=sha256(Path(emu.SO).read_bytes()).hexdigest(),
        player_sha256=sha256(path.read_bytes()).hexdigest(),
        previous=previous,
        replay_sha256=REPLAY_SHA,
        clocks=["running", "frozen"],
        per_clock=running,
    )
    if isinstance(args.check, Path):
        check(compact(json.loads(args.check.read_bytes())) == compact(out), "summary changed")
    if args.output:
        args.output.write_text(json.dumps(out, indent=2) + "\n")
    print("per clock", {k: v for k, v in running.items() if not isinstance(v, list)})
    for who in ("original_release", "player_release"):
        print(who, "first", running[who][0])
    for row in running["cases"]:
        if "final" in row:
            print(
                row["case"],
                "last point",
                row["final"],
                "alpha=0",
                row["zero"],
                "queue_free",
                row["queue_free"],
            )
        else:
            print(row)


if __name__ == "__main__":
    main()
