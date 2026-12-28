#!/usr/bin/env python3
"""Trace root copies and controller handoffs inside the Linux ready routine.

Stub Godot, the controller constructors, Rc destructors and unrelated
lookups. Run the old list receiver's non-final release in the guest.
This does not exercise accounts, Godot, networking or actual sound output.
"""

import argparse
from pathlib import Path
import re
import struct

from capstone import Cs, CS_AC_WRITE, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_MEM, X86_REG_RSP
from unicorn import UC_HOOK_CODE, x86_const as reg
from gdext_layout import cast_location as cast_location
from player_machine import Machine, DI, SI, DX, CX, IP, SP, AX, rustc_196

REF = Path(".reference/game/libgraphwarrust.so")
NODE = (107, 1107)
MAX = 2**64 - 1
CASTS = [0x3A30EF, 0x3A3489, 0x3A396F, 0x3A3AE4, 0x3A4106, 0x3A4199, 0x3A422C, 0x3A46BA]
QUERY = "::GraphwarNodes>::get_node_by_name"
NODE_NODE = "::Node>>::owned_cast::<godot_core::gen::classes::node::re_export::Node>"
ORIG = {
    "base": 0x3A0810,
    "rtti": 0x4068F0,
    "guard": 0x47FB90,
    "play": 0x3DC7F0,
    "shim": 0x5280A0,
    "alloc": 0x528060,
    "level": 0x418170,
    "campaign": 0x418820,
    "lobby": 0x3EF990,
    "player": 0x4F8770,
    "items": 0x4F57D0,
    "replay": 0x4C6B40,
    "drop_replay": 0x524CA0,
    "drop_receiver": 0x404750,
    "cast": 0x447D10,
    "control": 0x3ACB00,
    "switch_rec": 0x3AE320,
    "audio": 0x4BF550,
    "drop_audio": 0x5268D0,
    "mute": 0x4C11D0,
    "panic": 0x9252F0,
}


def eq(a, b):
    if a != b:
        raise ValueError((a, b))


def pack(*args):
    return struct.pack(f"<{len(args)}Q", *args)


def target(m, ins):
    pc, size, mn, args = ins
    if mn == "call":
        if args.startswith("0x"):
            return int(args, 0)
        mo = re.fullmatch(r"qword ptr \[rip ([+-]) (0x[0-9a-f]+)\]", args)
        if mo:
            return m.rq(pc + size + int(mo[1] + mo[2], 0))


def receiver_call(m, code, field, saved):
    """Find the typed drop or its list arm, excluding unwind-only calls."""
    button = field == 0x90
    payload = {
        0x90: "alloc::string::String",
        0xA0: "alloc::vec::Vec<gw2_rebuild::graphwar_game_recorder::EventInfo>",
    }[field]
    drop = f"<std::sync::mpmc::Receiver<{payload}> as core::ops::drop::Drop>::drop"
    release = (
        f"<std::sync::mpmc::counter::Receiver<std::sync::mpmc::list::Channel<{payload}>>>"
        f"::release::<{drop}::{{closure#1}}>"
    )
    sites = {pc: name == release for pc, name in m.symbols if name in (drop, release)}
    hits = [(j, sites[pc]) for j, ins in enumerate(code) if (pc := target(m, ins)) in sites]
    eq(len(hits), 1)
    [(i, inline)] = hits
    if inline:
        # Both inlined paths branch around release to the same replacement.
        eq(i >= 9, True)
        load, cmp, skip = code[i - 9 : i - 6]
        base = "r15" if button else "rax"
        eq(load[2:], ("mov", f"rax, qword ptr [{base} + {field:#x}]"))
        eq(cmp[2:], ("cmp", "rax, 3"))
        eq(skip[2], "je")
        arg = code[i - 6 if button else i - 5]
        eq(arg[2:], ("lea", "rdi, [r15 + 0x98]" if button else "rdi, [rcx + 0xa8]"))
        eq(code[i + 1][2:], ("jmp", skip[3]))
        (j,) = [n for n, ins in enumerate(code) if ins[0] == int(skip[3], 0)]
        eq(i < j, True)
        reload = ("mov", f"{base}, qword ptr [rsp + {saved:#x}]")
        eq(code[i - 1 if button else j][2:], reload)
        store = code[j if button else j + 1]
        empty = 3
    else:
        cmp, skip, arg, _, store = code[i - 3 : i + 2]
        regs = r"r1[2-5]" if button else r"(?:rax|rbx|r13)"
        rx = re.fullmatch(rf"dword ptr \[({regs}) \+ {field:#x}\], (3|-1|0xffffffff)", cmp[3])
        eq(cmp[2] == "cmp" and rx is not None, True)
        base, empty = rx[1], int(rx[2], 0) & 0xFFFFFFFF
        if base == "rax":
            # Older eager tables preserve self in a new register just before cmp.
            base = code[i - 4][3].split(", ")[0]
            eq(base in ("r12", "r13"), True)
            eq(code[i - 4][2:], ("mov", f"{base}, rax"))
        eq(skip[2:], ("je", hex(store[0])))
        eq(arg[2:], ("lea", f"rdi, [{base} + {field:#x}]"))
    eq(empty, 3 if rustc_196(m.binary_file) else 0xFFFFFFFF)
    dst, src = store[3].split(", ")
    eq((store[2], dst), ("mov", f"qword ptr [{base} + {field:#x}]"))
    eq(src == "1" if button else src in ("r12", "r15"), True)
    return code[i][0], inline, empty


def seed_receiver(m, slot, empty, present):
    """Keep a second list receiver so the guest decrements without disconnecting."""
    channel = m.alloc(0x200, 0x80)
    m.wr(channel + 0x188, pack(2))
    m.wr(slot, pack(1 if present else empty, channel))
    return channel


def ready_root_spill(m, ready, reload_pc, dest):
    """Trace a ready receiver reload to the unique save of the incoming root."""
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    # Read at most one full x86 instruction beyond the reload address.
    raw = m.rd(ready, reload_pc - ready + 15)
    code = [i for i in cs.disasm(raw, ready) if i.address <= reload_pc]
    load = code[-1]
    eq(load.address, reload_pc)
    eq(load.mnemonic, "mov")
    eq(load.operands[1].type, X86_OP_MEM)
    slot = load.operands[1].mem.disp
    eq((load.mnemonic, load.op_str), ("mov", f"{dest}, qword ptr [rsp + {slot:#x}]"))
    saved = code[9].op_str.split(", ")[0]
    eq(saved in {"rbx", "r14"}, True)
    eq((code[9].mnemonic, code[9].op_str), ("mov", f"{saved}, rdi"))
    aliases = {"rbx", "ebx", "bx", "bl", "bh"} if saved == "rbx" else {"r14", "r14d", "r14w", "r14b"}
    eq(code[8].mnemonic, "sub")
    eq(code[8].op_str.startswith("rsp, "), True)
    eq(0 < slot <= code[8].operands[1].imm - 8 and slot % 8 == 0, True)

    def writes(ins):
        return {ins.reg_name(reg) for reg in ins.regs_access()[1]}

    for ins in code[:9]:
        eq(ins.mnemonic != "call", True)
        eq(writes(ins).isdisjoint({"rdi", "edi", "di", "dil"}), True)
    stored = False
    for i, ins in enumerate(code[10:-1], 10):
        if ins.mnemonic != "call":
            eq(writes(ins).isdisjoint({"rsp", "esp", "sp", "spl"}), True)
        if not stored:
            eq(writes(ins).isdisjoint(aliases), True)
            if ins.mnemonic.startswith("j"):
                # A failed logger borrow can leave ready before the root is saved.
                eq(ins.mnemonic, "jne")
                eq((code[i - 1].mnemonic, code[i - 1].op_str), ("cmp", "qword ptr [r13 + 0x10], 0"))
                at = int(ins.op_str, 0)
                setup, panic = cs.disasm_lite(m.rd(at, 24), at, 2)
                eq((setup[2], setup[3].startswith("rdi, [rip ")), ("lea", True))
                eq(target(m, panic), m.one("core::cell::panic_already_borrowed"))
        for op in ins.operands:
            if op.type != X86_OP_MEM or op.mem.base != X86_REG_RSP:
                continue
            if not (op.access & CS_AC_WRITE) and ins.mnemonic != "lea":
                continue
            eq(op.mem.index, 0)
            if op.mem.disp < slot + 8 and op.mem.disp + op.size > slot:
                eq(stored, False)
                eq((ins.mnemonic, ins.op_str), ("mov", f"qword ptr [rsp + {slot:#x}], {saved}"))
                stored = True
    eq(stored, True)
    return slot


def base_return_slot(code, index, original):
    """Recover the caller's on-stack BaseMut, including its two-word Node."""
    op, args = code[index][2:]
    arg = re.fullmatch(r"rdi, \[rsp \+ (0x[0-9a-f]+)\]", args)
    if op != "lea" or not arg:
        raise ValueError(("missing base_mut return slot", code[index]))
    slot = int(arg[1], 16)
    if original:
        eq(slot, 0x100)
    (frame,) = [
        int(args[5:], 0)
        for _, _, op, args in code[:16]
        if op == "sub" and args.startswith("rsp, ")
    ]
    eq(slot % 8 == 0 and slot + 40 <= frame, True)
    return slot


def symbols(m):
    def one(fragment, end):
        (pc,) = {pc for pc, n in m.symbols if fragment in n and n.endswith(end)}
        return pc

    ready = one("::GraphwarRootNode as ", "::INode>::ready")
    end = min(pc for pc, _ in m.symbols if pc > ready)
    called = {
        target(m, i) for i in Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(m.rd(ready, end - ready), ready)
    }

    def used(suffix):
        (pc,) = {p for p, n in m.symbols if n.endswith(suffix) and p in called}
        return pc

    switch_rec = one(QUERY + "_rec::<", "::GraphwarAdSwitch>")
    lookup = (
        {"switch_rec": switch_rec}
        if switch_rec in called
        else {"switch": one(QUERY + "::<", "::GraphwarAdSwitch>")}
    )
    load = {
        pc for pc, n in m.symbols
        if pc in called and "::GraphwarPlayerScreenControl>::load_items::<" in n
        and n.endswith("::GodotPlayerScreenHost>")
    }
    if load:
        (load_pc,) = load
        lookup["items"] = load_pc
    return (
        ready,
        end,
        {
            "base": one("::GraphwarRootNode as ", "::WithBaseField>::base_mut"),
            "rtti": used("::Node>>::check_rtti"),
            "guard": m.base_guard_drop(ready),
            "play": m.pick("::GraphwarPlayScreenControl>::new"),
            "shim": m.pick("__rustc::__rust_no_alloc_shim_is_unstable_v2"),
            "alloc": m.pick("__rustc::__rust_alloc"),
            "level": m.pick("::GraphwarCampaignControl>::get_current_level"),
            "campaign": m.pick("::GraphwarCampaignControl>::show_hide_campaign_levels"),
            "lobby": m.pick("::GraphwarLobbyControl>::new"),
            "player": m.pick("::GraphwarPlayerScreenControl>::new"),
            "replay": m.pick("::GraphwarReplayScreenControl>::new"),
            "drop_replay": m.pick("::GraphwarReplayScreenControl>>>::drop_slow"),
            "control": one(QUERY + "_rec::<", "::Control>"),
            **lookup,
            "cast": m.pick(NODE_NODE),
            "audio": m.pick("::GraphwarAudioControl>::new"),
            "drop_audio": m.pick("::GraphwarAudioControl>>>::drop_slow"),
            "mute": m.pick("::GraphwarAudioControl>::set_muted"),
            "panic": m.pick("core::cell::panic_already_borrowed"),
        },
    )


class Ready(Machine):
    def __init__(self, path=None, *, mutation=None):
        self.orig = path is None
        super().__init__(path or REF, reference=self.orig)
        if mutation is not None:
            pc, before, after = mutation
            eq(self.rd(pc, len(before)), before)
            eq(len(before), len(after))
            self.wr(pc, after)
        start, end, labels = (0x3A2E10, 0x3A54E0, ORIG) if self.orig else symbols(self)
        code = list(Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(self.rd(start, end - start), start))
        names = {v: k for k, v in labels.items()}
        self.calls = {p: names.get(target(self, i), "?") for i in code for p in [i[0]] if i[2] == "call"}
        seq = [self.calls.get(p) for p, *_ in code]

        def idx(label):
            (i,) = [i for i, t in enumerate(seq) if t == label]
            return i

        base = seq.index("base", seq.index("base") + 1)
        self.start = code[base + 1][0]
        self.guard_slot = base_return_slot(code, base - 2, self.orig)
        self.grid = None
        if "items" not in labels:
            from grid_item_lookups import inline_items

            self.grid = inline_items(self, code)
            eq(code[idx("player")][0] < self.grid.entry < self.grid.after < code[idx("replay")][0], True)
        first = seq.index("rtti", base)
        next_clone = seq.index("rtti", first + 1)
        self.copy = code[next_clone][0]
        eq(seq[first:next_clone].count("guard"), 1)
        self.cast_sites = [p for p, t in self.calls.items() if t == "cast"]
        if self.orig:
            eq(self.cast_sites, CASTS)
            eq(self.rq(0x9BAC98), 0x3C2530)
            for i, op in enumerate(seq):
                if op == "cast":
                    pc = code[i][0]
                    branch = "jne" if pc == 0x3A3489 else "je"
                    dest = "0x3a4bf9" if pc == 0x3A46BA else "0x3a4a11"
                    eq(code[i + 1][2], "cmp")
                    eq(code[i + 2][2:], (branch, dest))
            for msg, pos, unw in [(0x3A4A1E, 0x3A4A2C, 0x3A4A3D), (0x3A4C03, 0x3A4C11, 0x3A4C22)]:

                def rip(a, opcode):
                    eq(self.rd(a, 3), opcode)
                    return a + 7 + int.from_bytes(self.rd(a + 3, 4), "little", signed=True)

                eq(rip(msg, b"\x48\x8d\x3d"), 0x1BD8FC)
                eq(rip(pos, b"\x4c\x8d\x05"), 0x9512C8)
                eq(target(self, next(i for i in code if i[0] == unw)), 0x925430)
            eq(self.rd(0x1BD8FC, 13), b"Upcast failed")
            p = 0x9512C8
            eq(self.rd(self.rq(p), self.rq(p + 8)).endswith(b"/477501f/godot-core/src/obj/gd.rs"), True)
            eq(struct.unpack("<II", self.rd(p + 16, 8)), (449, 14))
            eq(self.rd(0x3A423F, 2), b"\x0f\x10")
            eq(self.calls[0x3A42F8], "switch_rec")
            eq(target(self, next(i for i in code if i[0] == 0x3A42F8)), 0x3AE320)

        self.inline = None
        if "switch_rec" in seq:
            # Stub the same logical operation as the non-inlined lookup.
            # Check the typed target and both slots before taking that shortcut.
            inner = idx("switch_rec")
            cast = max(i for i in range(inner) if seq[i] == "cast")
            eq(code[cast + 1][2:], ("cmp", "dword ptr [rsp + 0x100], 1"))
            eq(code[cast + 2][2], "je")
            eq(code[cast + 3][2:], ("movups", "xmm0, xmmword ptr [rsp + 0x108]"))
            self.inline = code[cast + 3][0]
            self.resume = code[inner + 1][0]
            out = code[inner - 1]
            eq(out[2], "lea")
            self.result = int(re.fullmatch(r"rdi, \[rsp \+ (0x\w+)\]", out[3])[1], 0)
            eq(code[inner + 1][2:], ("cmp", f"dword ptr [rsp + {self.result:#x}], 1"))
            eq(sum(op == "rtti" for op in seq[cast:inner]), 1)
            if self.orig:
                eq((self.inline, self.result, self.resume), (0x3A423F, 0x3A8, 0x3A42FD))
        else:
            idx("switch")

        # Recover the two source registers and their independent spills.
        # They need not be adjacent when the window lookup is inlined.
        regs = []
        for offset in (24, 32):
            src = hex(self.guard_slot + offset)
            (r,) = [
                a.split(", ")[0]
                for _, _, op, a in code[base + 1 : first]
                if op == "mov" and a.endswith(f", qword ptr [rsp + {src}]")
            ]
            if r == "rax":
                r = "r14" if offset == 24 else "rbx"
                eq(sum(ins[2:] == ("mov", f"{r}, rax") for ins in code[base:first]), 1)
            regs.append(r)
        eq(tuple(regs) in (("r14", "rbx"), ("rbx", "r13")), True)
        self.regs = [getattr(reg, "UC_X86_REG_" + r.upper()) for r in regs]

        def spill(r):
            return [
                int(match[1], 0)
                for _, _, op, a in code[first : idx("play")]
                if op == "mov" and (match := re.fullmatch(r"qword ptr \[rsp \+ (\w+)\], " + r, a))
            ]

        self.local, obj = spill(regs[0])[:2]
        id_local, inst = spill(regs[1])[:2]
        eq(id_local, self.local + 8)
        eq(len({obj, inst, self.local, id_local}), 4)
        self.backup = (obj, inst)
        self.self_reg = code[9][3].split(", ")[0]
        eq(code[9][2:], ("mov", self.self_reg + ", rdi"))
        replay = idx("replay")
        (saved,) = [
            int(match[1], 0)
            for _, _, op, args in code[replay + 1 : replay + 10]
            if op == "mov" and (match := re.fullmatch(r"rax, qword ptr \[rsp \+ (\w+)\]", args))
        ]
        self.saved = saved
        self.inline_rx, self.empty_rx = False, 3
        if not self.orig:
            site, self.inline_rx, self.empty_rx = receiver_call(
                self, code[replay : idx("mute")], 0xA0, saved
            )
            self.calls[site] = "drop_receiver"
        eq(
            any(
                op == "mov"
                and args
                == f"qword ptr [rsp + {format(saved, '#x') if saved >= 10 else saved}], {self.self_reg}"
                for _, _, op, args in code[: idx("play")]
            ),
            True,
        )
        pop = max(i for i in range(idx("play")) if code[i][2:] == ("call", "qword ptr [rcx + 0xc10]"))
        self.enter = code[pop + 1][0]
        self.end = code[idx("mute") + 3][0]

        self.uc.hook_add(UC_HOOK_CODE, self.step, begin=start, end=end - 1)
        self.sp = self.STACK_BASE + self.STACK_SIZE - 0x2000
        self.sroot = self.alloc(0x2000)
        (self.offset,) = {
            int(hit[1], 0) - 0xE8
            for _, _, op, a in code[replay : replay + 15]
            if op == "mov" and (hit := re.fullmatch(r"rax, qword ptr \[rax \+ (0x1(?:6)?e8)\]", a))
        }
        if self.orig:
            eq(self.offset, 0x1600)
        self.fields = self.sroot + self.offset

        # The omitted screen walk may restore self to a different register.
        # Resolve the backend and loader loads, then check the source of that register.
        self.at_play = None
        if not self.orig:

            def receiver(dst, off):
                pattern = rf"{dst}, qword ptr \[(r\w+) \+ {self.offset + off:#x}\]"
                (base,) = [
                    match[1]
                    for _, _, op, a in code[pop + 1 : idx("play")]
                    if op == "mov" and (match := re.fullmatch(pattern, a))
                ]
                return base

            base = receiver("rdx", 0x68)
            eq(base, receiver("rcx", 0xA0))
            displacement = hex(saved) if saved >= 10 else str(saved)
            stack_load = ("mov", f"{base}, qword ptr [rsp + {displacement}]")
            if base != self.self_reg and not any(i[2:] == stack_load for i in code[pop : idx("play")]):
                op = next(
                    i[2:]
                    for i in reversed(code[:pop])
                    if i[3].startswith(base + ", ") and i[2] not in ("cmp", "test")
                )
                eq(op, stack_load)
                self.at_play = getattr(reg, "UC_X86_REG_" + base.upper())
        self.heap_start = self.heap_ptr

    def rc(self, count=1):
        r = self.alloc(256)
        self.wr(r, pack(count, 1, 0))
        return r

    def run(self, count, blocked=False, muted=1):
        self.blocked, self.muted = blocked, muted
        self.heap_ptr = self.heap_start
        self.wr(self.sroot, bytes(0x2000))
        self.wr(self.sp, bytes(0x1000))
        self.uc.reg_write(SP, self.sp)
        self.wr(self.sp + self.guard_slot + 24, pack(*NODE))
        self.trace = []
        self.panic = None
        self.uc.emu_start(self.start, self.copy, count=100)
        eq(self.uc.reg_read(IP), self.copy)
        eq(self.trace, ["initial", "guard"])
        eq(self.rd(self.sp + self.local, 16), pack(*NODE))
        for dest, src, val in zip(self.backup, self.regs, NODE, strict=True):
            if self.rq(self.sp + dest) == 0:
                # The first lookup can precede the spill. Carry the live
                # register into the second emulated region in this case.
                eq(self.uc.reg_read(src), val)
                self.wr(self.sp + dest, pack(val))
            eq(self.rq(self.sp + dest), val)
        self.wr(self.sp + self.saved, pack(self.sroot))
        self.uc.reg_write(getattr(reg, "UC_X86_REG_" + self.self_reg.upper()), self.sroot)
        if self.at_play is not None:
            self.uc.reg_write(self.at_play, self.rq(self.sp + self.saved))
        self.backend, self.loader, self.config = (self.rc() for _ in range(3))
        self.wr(self.fields + 0x68, pack(self.backend))
        self.wr(self.fields + 0xA0, pack(self.loader, self.config))
        self.wr(self.config + 0xC5, bytes([muted]))
        self.prev = {f: self.rc(count) if count else 0 for f in ("replay", "audio")}
        self.wr(self.fields + 0xE8, pack(self.prev["replay"], self.prev["audio"]))
        self.receiver = self.sroot + 0xA0
        self.old_channel = seed_receiver(self, self.receiver, self.empty_rx, count)
        self.uc.emu_start(self.enter, self.end, count=1200)
        eq(self.panic is not None, blocked)
        if not blocked:
            eq(self.uc.reg_read(IP), self.end)
            eq(
                (self.rq(self.backend + 16), self.rq(self.config + 16), self.rq(self.audio + 16)),
                (0, 0, 0),
            )
            eq(self.rq(self.fields + 0xF0), self.audio)
        else:
            eq(self.rq(self.fields + 0xF0), self.prev["audio"])
            eq(self.rq(self.loader), 2)
        eq(self.rq(self.fields + 0xE8), self.replay)
        eq(self.rd(self.sp + self.local, 16), pack(*NODE))
        eq(self.rd(self.receiver, 16), pack(1, 424242))
        eq(self.rq(self.old_channel + 0x188), 2 - bool(count))
        if count:
            eq(self.rq(self.prev["replay"]), count - 1)
            eq(self.rq(self.prev["audio"]), count - int(not blocked))
        return self.trace

    def items(self, controller, loader):
        eq((controller, self.rq(controller - 8)), (self.player + 24, MAX))
        eq((loader, self.rq(self.loader + 16)), (self.loader + 24, 1))

    def switch(self):
        self.trace.append("switch")
        if self.blocked:
            self.wr(self.backend + 16, pack(1))

    def step(self, u, pc, size, _):
        if pc == self.inline:
            # Internal switch lookup is checked separately.
            eq(self.rd(self.sp + 0x108, 16), pack(*NODE))
            self.wr(self.sp + self.result, pack(1, 707, 1707, 2707))
            self.switch()
            u.reg_write(IP, self.resume)
            return
        if self.grid and pc == self.grid.entry:
            # Treat the inlined body like the out-of-line call. Both borrow
            # and release sequences still run in the guest.
            eq(u.reg_read(SP), self.sp)
            eq(u.reg_read(self.grid.loader), self.loader)
            self.items(u.reg_read(self.grid.ctrl) + 24, self.rq(self.sp + self.grid.host))
            self.trace.append("items")
            u.reg_write(IP, self.grid.resume(u))
            return
        if pc not in self.calls:
            return
        op = self.calls[pc]
        a, b, c, d = map(u.reg_read, (DI, SI, DX, CX))

        def pair(ptr):
            return self.rd(ptr, 16)

        def root_pair(x, y):
            eq((x, y), NODE)

        def result(x):
            u.reg_write(AX, x)

        if op == "rtti":
            eq((c, self.rd(b, 5)), (5, b"clone"))
            eq(pair(a), pack(*NODE))
            if pc < self.enter:
                eq(a, self.sp + self.guard_slot + 24)
                op = "initial"
            else:
                eq(a, self.sp + self.local)
                if self.rq(self.backend + 16) == MAX:
                    eq(self.rq(self.loader), 3)
                    op = "clone_audio"
                else:
                    eq(self.rq(self.backend + 16), 0)
                    op = "clone"
        elif op == "guard":
            eq(a, self.sp + self.guard_slot)
            eq(pair(a + 24), pack(*NODE))
        elif op == "play":
            root_pair(a, b)
            eq((c, d), (self.backend, self.loader))
            eq((self.rq(c), self.rq(d)), (2, 2))
            result(self.rc())
        elif op == "alloc":
            eq((a, b), (40, 8))
            result(self.alloc(a))
        elif op == "level":
            result(0)
        elif op == "campaign":
            eq(self.rq(self.fields + 0xD0) + 24, a)
            eq(pair(a), pack(*NODE))
            eq(self.rq(a - 8), MAX)
        elif op == "lobby":
            root_pair(a, b)
            result(self.rc())
        elif op == "player":
            root_pair(a, b)
            eq((c, self.rq(c)), (self.config, 2))
            self.player = self.rc()
            result(self.player)
        elif op == "items":
            self.items(a, b if self.orig else self.rq(b))
        elif op == "replay":
            root_pair(b, c)
            eq((self.rq(self.player + 16), self.rq(self.loader + 16)), (0, 0))
            self.replay = self.rc()
            self.wr(a, pack(self.replay, 1, 424242))
        elif op in ("drop_replay", "drop_audio"):
            key = op[5:]
            eq(
                (a, self.rq(a), self.rq(self.rq(a))),
                (self.fields + (0xE8 if key == "replay" else 0xF0), self.prev[key], 0),
            )
            eq(self.rq(self.backend + 16), 0)
        elif op == "drop_receiver":
            eq(a, self.receiver + 8 * self.inline_rx)
            eq(pair(self.receiver), pack(1, self.old_channel))
            eq(self.rq(self.fields + 0xE8), self.replay)
            eq(self.rq(self.old_channel + 0x188), 2)
            self.trace.append(op)
            return
        elif op == "cast":
            root_pair(b, c)
            self.wr(a, pack(0, b, c))
        elif op == "control":
            root_pair(b, c)
            self.wr(a, pack(0, 0, 0))
        elif op == "switch":
            root_pair(b, c)
            self.wr(a, pack(1, 707, 1707, 2707))
        elif op == "audio":
            root_pair(a, b)
            eq((c, d), (self.backend + 24, self.loader))
            eq((self.rq(c - 8), self.rq(d), self.rq(d + 16)), (MAX, 3, 0))
            eq(self.rq(self.fields + 0xF0), self.prev["audio"])
            self.audio = self.rc()
            result(self.audio)
        elif op == "mute":
            eq((a, b), (self.audio + 24, self.muted))
            eq((self.rq(self.backend + 16), self.rq(a - 8), self.rq(self.config + 16)), (0, MAX, 1))
            eq(self.rq(self.fields + 0xF0), self.audio)
        elif op == "panic":
            eq((self.rq(self.backend + 16), self.rq(self.loader)), (1, 2))
            eq(self.rd(self.rq(a), self.rq(a + 8)), b"src/graphwar_root_node.rs")
            self.panic = struct.unpack("<II", self.rd(a + 16, 8))
            if self.orig:
                eq(self.panic, (1378, 44))
            u.emu_stop()
            self.trace.append(op)
            return
        elif op != "shim":
            raise ValueError(("unexpected call", hex(pc), op))
        if op == "switch":
            self.switch()
        else:
            self.trace.append(op)
        u.reg_write(IP, pc + size)


def expected(old, blocked):
    events = "initial guard clone play clone shim alloc level campaign clone lobby clone player items clone replay".split()
    if old == 1:
        events.append("drop_replay")
    if old:
        events.append("drop_receiver")
    for label in ("control", "control", "switch"):
        events.extend(("clone", "cast", label))
    if blocked:
        return events + ["panic"]
    events.extend(("clone_audio", "audio"))
    if old == 1:
        events.append("drop_audio")
    return events + ["mute"]


def check(m, previous=False):
    eq(len(m.cast_sites), 0 if previous else 8)
    cases = {}
    for old in (0, 1, 2):
        for muted in (0, 1):
            for blocked in (False, True):
                key = (old, muted, blocked)
                got = m.run(old, blocked, muted)
                want = expected(old, blocked)
                if previous:
                    want = [e for e in want if e not in ("clone_audio", "cast")]
                eq((key, got), (key, want))
                if blocked:
                    cases[key] = m.panic
    (panic,) = set(cases.values())
    print(
        f"12 traces; replay slot +{m.offset + 0xE8:#x}, panic {panic}; "
        f"ready has {len(m.cast_sites)} direct/slot Node-to-Node calls; "
        f"audio clone={not previous}"
    )
    print(
        "sites",
        [
            (hex(pc), op)
            for pc, op in m.calls.items()
            if m.enter <= pc < m.end and op not in ("?", "control")
        ],
    )


def negative():
    """Change one call, counter or operand in a fresh in-memory copy."""
    for pc, before, after in (
        (0x3A402F, "e8 bc 28 06 00", "90 " * 5),
        (0x3A40BA, "e8 91 06 06 00", "90 " * 5),
        (0x3A434C, "48 ff 00", "48 ff 08"),
        (0x3A4386, "e8 65 25 06 00", "90 " * 5),
        (0x3A4394, "48", "50"),
        (0x3A43A4, "49 ff 47 10", "90 " * 4),
    ):
        vm = Ready(mutation=(pc, bytes.fromhex(before), bytes.fromhex(after)))
        try:
            check(vm)
        except ValueError as e:
            print(f"rejected {pc:#x} {str(e)[:75]}")
        else:
            raise AssertionError(f"altered handoff accepted at {pc:#x}")


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument(
        "--player", action="append", type=Path, default=[], help="require the 2.0.60 copy and cast order"
    )
    ap.add_argument(
        "--previous",
        action="append",
        type=Path,
        default=[],
        help="7d5eee14 missing the audio clone and same-type casts",
    )
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--negative", action="store_true")
    args = ap.parse_args()
    check(Ready())
    for path in args.player:
        check(Ready(path))
    for path in args.previous:
        check(Ready(path), True)
    if args.negative:
        negative()


if __name__ == "__main__":
    main()
