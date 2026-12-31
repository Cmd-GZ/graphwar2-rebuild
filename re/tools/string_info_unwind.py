#!/usr/bin/env python3
"""Compare input ownership and load timing for a name request and four notifications.

Drive 59 upstream and 51/53/55/60 downstream. Replace the ID plus the
entire String header with a second guest-owned value at a borrow boundary.
The swap is synthetic. Neither the host nor an actual peer changes a value
after it has moved. On x86_64 and ARM64, route the manager borrow panic to
its caller's LSDA pad with a synthetic exception. Stop at the call to
_Unwind_Resume. No OS unwinder, networking, or guest process is involved.
Use --early for the old eager role, --player for the exact target split,
and --deferred or --before-lock for Linux or Android O2, respectively.
Android --capacity-first requires the split but with the first two loads
reversed. It never counts as a match for --player.
Linux --early-tag requires a final discriminant read. --early-tag-call
also requires an out-of-line mutable borrow on the unwind path.
"""

import argparse
import subprocess
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from android_grid import symbols
from appearance_sync import GRAPHICS, bindings
from history_recording_pair import ArmRoom, LinuxRoom, arm_targets
from linux_oracle import LinuxOracle
from manager_callbacks import sync_pair
from player_machine import AX, DI, DX, IP, SP, player_elf_machines
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as a
from unicorn import x86_const as x
from v3_gap_b6_backend_drop import (
    Elf,
    disasm_arm64,
    disasm_x64,
    parse_elf_eh_frame,
    parse_lsda,
    resolve_arm64_call,
    resolve_x64_call,
)

HIGH = 1 << 63
MASK = 2 * HIGH - 1
K = 0x2468ACE
CID = 0x13579BDF
MARK = 0x61BACED
PLAYER = "GraphwarPlayerManager"
LANDINGS = {
    51: (0x3E4A77, 0x3E5281),
    53: (0x3E49DB, 0x3E5343),
    55: (0x3E4897, 0x3E55AD),
    59: (0x3E1CB7, 0x3E2203),
    60: (0x3E48CD, 0x3E5539),
}
# Original ARM64 panic call, landing pad and first strong-reference drop.
ARM_SITES = {
    51: (0x3E8C44, 0x3E93A0, 0x3E93B0),
    53: (0x3E8BB8, 0x3E94B8, 0x3E94C8),
    55: (0x3E8A98, 0x3E9728, 0x3E9738),
    59: (0x3E6248, 0x3E67E0, 0x3E67F0),
    60: (0x3E8AC8, 0x3E96B0, 0x3E96C0),
}
NAME = "GraphwarNameManager"
INDEX = {51: 0, 53: 1, 55: 2, 60: 0, 59: 0}
METHOD = {
    51: "set_skin_graphics",
    53: "set_face_graphics",
    55: "set_hat_graphics",
    60: "set_name",
}
LOCS = {
    51: ((799, 26), (60, 26)),
    53: ((807, 26), (69, 26)),
    55: ((815, 26), (78, 26)),
    60: ((845, 22), (57, 26)),
    59: ((324, 30), (57, 26)),
}


def resume_target(m, path, elf):
    if not path:
        assert m.rq(0x9BAC98) == 0x3C2530
        ip = 0x94B3A7
        assert m.rd(ip, 3) == b"\x48\x8d\x15"
        dest = ip + 7 + int.from_bytes(m.rd(ip + 3, 4), "little", signed=True)
        assert m.rd(dest, 15) == b"_Unwind_Resume\0"
        return 0x94B340
    relocs = subprocess.check_output(["readelf", "-rW", path], text=True)
    [slot] = [
        int(row[0], 16)
        for row in map(str.split, relocs.splitlines())
        if len(row) >= 5
        and row[2] == "R_X86_64_JUMP_SLOT"
        and row[4].split("@")[0] == "_Unwind_Resume"
    ]
    sec = elf.sec(".plt")
    plt = disasm_x64(elf.read(sec["addr"], sec["size"]), sec["addr"])
    [resume] = [
        i.address
        for i in plt
        if i.mnemonic == "jmp" and resolve_x64_call(i, {slot: slot}) == (slot, slot)
    ]
    return resume


def nested_borrow(m, entry, panic):
    """Verify the x86_64 borrow helper and the single pushed word on its busy path."""
    code = disasm_x64(m.rd(entry, 28), entry)
    assert [i.mnemonic for i in code] == [
        "cmp",
        "jne",
        "or",
        "lea",
        "mov",
        "ret",
        "push",
        "mov",
        "call",
    ]
    assert code[0].op_str == "qword ptr [rdi], 0"
    assert code[1].operands[0].imm == code[6].address
    assert [i.op_str for i in code[2:5]] == [
        "qword ptr [rdi], 0xffffffffffffffff",
        "rax, [rdi + 8]",
        "rdx, rdi",
    ]
    assert code[6].op_str == "rax" and code[7].op_str == "rdi, rsi"
    dst = resolve_x64_call(code[8], m.relative_slots)
    assert dst and dst[0] == panic
    return code[8].address + code[8].size


def linux_borrow_calls(m, path, panic, entries):
    candidates = {
        pc
        for pc, name in m.names
        if name.endswith("::GraphwarNameManager>>::borrow_mut")
    }
    sites, stops, targets = ex_table(m, path, candidates, entries)
    returns = {pc: nested_borrow(m, pc, panic) for pc in set(targets.values())}
    return sites, stops, {ret: returns[pc] for ret, pc in targets.items()}


def ex_table(m, path, callees, entries):
    elf = Elf(m.binary_file)
    eh = elf.sec(".eh_frame")
    ex = parse_elf_eh_frame(elf.data, eh["offset"], eh["size"], eh["addr"])
    resume = resume_target(m, path, elf)
    sites = {}
    targets = {}
    stops = set()
    for entry in entries:
        lo, hi, lsda = ex[entry]
        assert lo == entry and hi > lo and lsda
        rows = parse_lsda(elf.read(lsda, 16384), lo, lsda)
        code = disasm_x64(m.rd(lo, hi - lo), lo)
        branches = {i.address: i for i in code}
        for i in code:
            if i.mnemonic != "call":
                continue
            dst = resolve_x64_call(i, m.relative_slots)
            if dst and dst[0] == resume:
                stops.add(i.address)
            if not dst or dst[0] not in callees:
                continue
            [(_, end, pad, action)] = [r for r in rows if r[0] <= i.address < r[1]]
            assert pad in branches and not action and i.address + i.size <= end
            targets[i.address + i.size] = dst[0]
            sites[i.address + i.size] = (i.address, pad)
    assert sites and stops
    return sites, stops, targets


def arm_ex_table(m, panic, entries):
    names = symbols(m)

    def unique(name):
        [pc] = [pc for pc, _, n in names if n == name]
        return pc

    resume = unique("_Unwind_Resume")
    assert panic == unique("core::cell::panic_already_borrowed")
    sec = m.secmap[".eh_frame"]
    frames = parse_elf_eh_frame(m.data, sec["off"], sec["size"], sec["va"])
    sites = {}
    exits = {}
    for start in entries:
        lo, hi, lsda = frames[start]
        assert lo == start and hi > lo and lsda
        rows = parse_lsda(m.rd(lsda, 16384), lo, lsda)
        exits[start] = set()
        for i in disasm_arm64(m.rd(lo, hi - lo), lo):
            if i.mnemonic != "bl":
                continue
            target = resolve_arm64_call(i)
            if target == resume:
                exits[start].add(i.address)
            if target != panic:
                continue
            [(_, end, pad, action)] = [r for r in rows if r[0] <= i.address < r[1]]
            assert not action and lo <= pad < hi and pad % 4 == 0
            assert i.address + i.size <= end
            sites[start, i.address + i.size] = (i.address, pad)
        assert exits[start] and any(k[0] == start for k in sites)
    return sites, exits, unique("__rustc::__rust_dealloc")


class Stop(Exception):
    pass


class Compare:
    def __init__(self, path, arm, role):
        self.role = role
        m = self.m = (ArmRoom if arm else LinuxRoom)(path)
        self.arm, self.path = arm, path
        self.args, self.pc = (
            (
                (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1, a.UC_ARM64_REG_X2),
                a.UC_ARM64_REG_PC,
            )
            if arm
            else (
                (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX),
                x.UC_X86_REG_RIP,
            )
        )
        arch = "android" if arm else "linux"
        self.arch = arch
        self.cases = 0
        if path is None:
            _, syms = bindings(GRAPHICS, arch)
            syms = dict(syms, set_name=0x40B190 if arm else 0x519350)
            panic = 0x836C70 if arm else 0x9252F0
        else:
            syms = {
                meth: m.pick(f"::{NAME if t == 60 else GRAPHICS}>::{meth}")
                for t, meth in METHOD.items()
            }
            panic = m.pick("core::cell::panic_already_borrowed")
        self.setters = {t: syms[meth] for t, meth in METHOD.items()}
        self.cb = {
            tag: arm_targets(
                m.names, f"::{tag}>::subscribe_to_events_event_handler::{{closure#0}}"
            )
            if path
            else {sync_pair(tag, arch)["send"]}
            for tag in (NAME, GRAPHICS, PLAYER)
        }
        self.up = (
            m.pick(
                "::GraphwarRemoteEventHandler>::handle_client_remote_event::<std::net::tcp::TcpStream>"
            )
            if path
            else 0x3E3AD0
            if arm
            else 0x3DEE00
        )
        self.event = m.alloc(72)
        self.stream = m.alloc(16)
        self.unwind = False
        if arm:
            self.sites, self.exits, dealloc = arm_ex_table(
                m, panic, [self.up, m.remote]
            )
            for pc in set.union(*self.exits.values()):
                m.uc.hook_add(UC_HOOK_CODE, self.resume, begin=pc, end=pc)
            m.uc.hook_add(UC_HOOK_CODE, self.arm_dealloc, begin=dealloc, end=dealloc)
            imported = m._do_import

            def arm_import(name):
                if self.active and self.unwind and name == "free":
                    self.frees.append(m.uc.reg_read(self.args[0]))
                return imported(name)

            m._do_import = arm_import
        else:
            entries = [self.up, m.remote]
            self.nested = {}
            if role == "early-tag-call":
                self.sites, stops, self.nested = linux_borrow_calls(
                    m, path, panic, entries
                )
            else:
                self.sites, stops, _ = ex_table(m, path, {panic}, entries)
            for pc in stops:
                m.uc.hook_add(UC_HOOK_CODE, self.resume, begin=pc, end=pc)
            dealloc = m.one("__rustc::__rust_dealloc")
            orig = m.hooks[dealloc]

            def dealloc_hook(u):
                if self.active:
                    ptr, cap, align = (u.reg_read(r) for r in self.args)
                    if ptr in (self.first[2], self.second[2]):
                        self.releases.append(
                            (ptr, cap, align, m.rq(self.rc), m.rq(self.player_rc))
                        )
                        self.record(u, "free.A" if ptr == self.first[2] else "free.B")
                return orig(u)

            m.hooks[dealloc] = dealloc_hook
        self.hooks = []
        self.active = False
        m.uc.hook_add(
            UC_HOOK_MEM_READ, self.load, begin=self.event, end=self.event + 71
        )
        for tag, addr in self.setters.items():
            m.uc.hook_add(UC_HOOK_CODE, self.enter, tag, begin=addr, end=addr)
        m.uc.hook_add(UC_HOOK_CODE, self.stop, begin=panic, end=panic)
        print(
            arch,
            role,
            hex(self.up),
            hex(m.remote),
            "original" if path is None else sha256(path.read_bytes()).hexdigest(),
        )

    def reset(self, tag):
        m = self.m
        for h in self.hooks:
            m.uc.hook_del(h)
        self.hooks.clear()
        self.tag = tag
        m.open_client()
        if tag == 59:
            m.wr(self.event, pack("<QII", HIGH + 13, K, CID) + bytes(56))
            m.invoke(m.remote, self.event, m.client, m.modules)
            assert m.rq(m.queue + 48) == 1
            m.invoke(m.pump, m.handler)

        def manager(which):
            [obj] = [
                m.rq(v + 8)
                for b in LinuxOracle.buckets(m, m.handler + 8, 56)
                if m.rq(b) == 5
                for v in LinuxOracle.buckets(m, b + 8, 24)
                if m.rq(m.rq(v + 16) + 32) in self.cb[which]
            ]
            rc = m.rq(obj)
            assert unpack("<6Q", m.rd(rc, 48)) == (
                1,
                4,
                0,
                rc,
                m.queue,
                m.rq(m.modules),
            )
            return rc

        self.rc = manager(NAME if tag >= 59 else GRAPHICS)
        self.player_rc = manager(PLAYER)
        assert len({self.rc, self.player_rc, m.queue}) == 3
        assert not self.table() and not self.emission()
        for k, addr in [
            ("own", self.rc),
            ("queue", m.queue),
            ("player", self.player_rc),
        ]:
            self.hooks.append(
                m.uc.hook_add(
                    UC_HOOK_MEM_WRITE, self.stage, (k, addr), begin=addr, end=addr + 23
                )
            )
        m.uc.ctl_flush_tb()

    def record(self, u, what):
        self.ops.append((what, u.reg_read(self.pc)))

    def load(self, u, op, p, n, v, data):
        if not self.active:
            return
        if (
            p == self.event
            and self.ops
            and self.role in ("early-tag", "early-tag-call")
        ):
            assert n == 8
        for i in [0, 8, 16, 24, 32]:
            if p <= self.event + i < p + n:
                self.record(u, i)

    def stage(self, u, op, p, n, v, data):
        if not self.active:
            return
        name, addr = data
        assert n == 8
        action = {(0, 2): "take", (0, 1): "drop", (16, MASK): "lock", (16, 0): "give"}[
            p - addr, v & MASK
        ]
        self.record(u, name + "." + action)
        if self.swap == name + "." + action:
            assert not self.injected
            self.injected = True
            self.replace(K ^ 1, self.second)

    def enter(self, u, pc, n, tag):
        assert (
            self.active
            and (self.tag == tag or self.tag == 59 and tag == 60)
            and self.first_call is None
        )
        obj, key, src = (u.reg_read(k) for k in self.args)
        assert obj == self.rc + 24 and self.m.rq(self.rc + 16) == MASK
        self.first_call = (key & 0xFFFFFFFF, self.string(src))
        self.record(u, "set")

    def arm_dealloc(self, u, *_):
        if self.active and self.unwind:
            ptr, cap, align = (u.reg_read(r) for r in self.args)
            self.releases.append(
                (ptr, cap, align, self.m.rq(self.rc), self.m.rq(self.player_rc))
            )
            self.record(u, "free.A" if ptr == self.first[2] else "free.B")

    def stop(self, u, *_):
        ptr, n, line, col = unpack("<2QII", self.m.rd(u.reg_read(self.args[0]), 24))
        assert 0 < n < 256
        self.record(u, "stop")
        self.loc = (self.m.rd(ptr, n).decode(), line, col)
        if not self.unwind:
            raise Stop(*self.loc)
        assert not self.landing
        if self.arm:
            self.entry = self.up if self.tag == 59 else self.m.remote
            ret = u.reg_read(a.UC_ARM64_REG_X30)
            self.landing = self.sites[self.entry, ret]
            if not self.path:
                assert self.landing == ARM_SITES[self.tag][:2]
            u.reg_write(self.args[0], MARK)
            u.reg_write(self.args[1], 0)
            u.reg_write(self.pc, self.landing[1])
            return
        sp = u.reg_read(SP)
        if self.nested:
            # Skip the panic return and saved word before the dispatcher's return.
            assert self.m.rq(sp) == self.nested[self.m.rq(sp + 16)]
            sp += 16
        ret = self.m.rq(sp)
        call, pad = self.sites[ret]
        self.landing = (call, pad)
        if not self.path:
            assert self.landing == LANDINGS[self.tag]
            if self.tag != 59:
                cap, ptr, busy = (
                    u.reg_read(r)
                    for r in (x.UC_X86_REG_R15, x.UC_X86_REG_R12, x.UC_X86_REG_R14)
                )
                assert (cap, ptr, busy) == (*self.first[1:], 1)
        # The intercepted x86 call has already pushed the return address.
        # Re-enter the caller at its cleanup with the pre-call stack pointer.
        u.reg_write(SP, sp + 8)
        u.reg_write(AX, MARK)
        u.reg_write(DX, 0)
        u.reg_write(IP, pad)

    def resume(self, u, pc, *_):
        assert self.active and self.unwind and self.landing
        if self.arm:
            assert pc in self.exits[self.entry] and u.reg_read(self.args[0]) == MARK
            if not self.path:
                if self.tag == 59:
                    assert pc == 0x3E6DD0
                else:
                    assert pc == (0x3E9848 if self.first[1] else 0x3E9958)
        else:
            assert u.reg_read(DI) == MARK
        self.record(u, "resume")
        raise Stop(*self.loc)

    def string(self, p):
        m = self.m
        cap, ptr, n = unpack("<3Q", m.rd(p, 24))
        assert (
            0 <= n <= cap < 64
            and ptr
            and (m.sizes.get(ptr) == cap if self.arm else m.blocks.get(ptr) == (cap, 1))
        )
        return (m.rd(ptr, n) if n else b"", cap, ptr)

    def make(self, raw, cap):
        m = self.m
        if not cap:
            return b"", 0, 1
        ptr = m.alloc(cap) if self.arm else m.new(cap, 1)
        m.wr(ptr, raw.ljust(cap, b"!"))
        return raw, cap, ptr

    def replace(self, key, data):
        raw, cap, ptr = data
        self.m.wr(self.event + 8, pack("<3QI", cap, ptr, len(raw), key))

    def table(self):
        m = self.m
        out = {}
        for i in range(1 if self.tag >= 59 else 3):
            base = self.rc + 48 + i * 48
            hits = list(LinuxOracle.buckets(m, base, 32))
            assert len(hits) == m.rq(base + 24)
            for pos in hits:
                assert i == INDEX[self.tag] and m.u32(pos) not in out
                out[m.u32(pos)] = self.string(pos + 8)
        return out

    def emission(self):
        m = self.m
        cap, p, h, n = unpack("<4Q", m.rd(m.queue + 24, 32))
        assert not m.rq(m.queue + 72)
        if not n:
            return None
        assert n == 1 and h < cap
        ptr = p + 72 * h
        assert m.rq(ptr) == HIGH + (60 if self.tag == 59 else self.tag)
        return m.u32(ptr + 32), self.string(ptr + 8)

    def step(
        self, tag, swap=None, conflict=None, unwind=False, initial=(b"ABCDEF", 13)
    ):
        m = self.m
        self.reset(tag)
        self.ops = []
        self.unwind = unwind
        self.landing = None
        self.releases = []
        self.frees = []
        self.freed_at_start = None if self.arm else len(m.frees)
        self.first = self.make(*initial)
        self.second = self.make(b"xyz", 19)
        self.first_call = None
        self.swap = swap
        self.injected = False
        self.conflict = conflict
        m.wr(self.event, pack("<Q", HIGH + tag) + bytes(64))
        self.replace(K, self.first)
        if conflict:
            m.wr((self.rc if conflict == "own" else m.queue) + 16, pack("<Q", 1))
        self.active = True
        self.loc = None
        try:
            if tag == 59:
                m.invoke(self.up, CID, self.event, self.stream, m.client, m.modules)
            else:
                m.invoke(m.remote, self.event, m.client, m.modules)
        except Stop as err:
            self.loc = err.args
        finally:
            self.active = False
        assert bool(swap) == self.injected
        if swap:
            assert m.u32(self.event + 32) == K ^ 1
            assert m.rd(self.event + 8, 24) == pack(
                "<3Q", self.second[1], self.second[2], len(self.second[0])
            )
        assert bool(conflict) == bool(self.loc) and bool(self.landing) == unwind
        if conflict:
            source = (
                "remote_event_handler"
                if conflict == "own"
                else "name_manager"
                if tag >= 59
                else "graphics_manager"
            )
            assert self.loc[0] == f"src/graphwar_{source}.rs"
            assert self.path or self.loc[1:] == LOCS[tag][int(conflict == "queue")]
        if not conflict or unwind:
            assert m.rq(self.rc) == m.rq(self.player_rc) == 1
            assert m.rq(self.rc + 16) == int(conflict == "own")
            assert m.rq(self.player_rc + 16) == m.rq(m.queue + 16) == 0
        if not self.arm:
            assert [
                p
                for p in m.frees[self.freed_at_start :]
                if p in (self.first[2], self.second[2])
            ] == [p for p, *_ in self.releases]
        elif unwind:
            assert self.frees == [p for p, *_ in self.releases]
            if not self.path:
                drops = [pc for op, pc in self.ops if op in ("own.drop", "player.drop")]
                assert drops == [ARM_SITES[tag][2]] + ([0x3E6BB8] if tag == 59 else [])
        self.verified = (
            self.role,
            [k for k, _ in self.ops],
            self.first_call,
            self.table(),
            self.emission(),
            self.releases,
        )
        self.check(*self.verified)
        self.cases += 1
        if swap == "own.take" and initial == (b"ABCDEF", 13):
            desc = "busy" if self.unwind else "success"
            print(tag, desc, *[f"{k}@{p:x}" for k, p in self.ops])
            if self.landing:
                print("call/pad", *map(hex, self.landing), "source", *self.loc)
            if not conflict:
                return "A" if self.first_call[1] == self.first else "B"
            return "A" if self.releases[0][0] == self.first[2] else "B"

    def check(self, role, ops, entry, table, queued, releases):
        up = self.tag == 59
        graphics = self.tag < 59
        swap = self.swap
        c = self.conflict
        before = ops.index("player.take" if up else "own.take")
        fields = ops[1:before]
        assert ops[0] == 0
        reread = role in ("early-tag", "early-tag-call")
        if up or role == "early" or reread:
            assert sorted(fields) == [8, 16, 24, 32], ("early", self.tag, ops)
        else:
            prefix = {
                "split": [32, 8, 16],
                "capacity-first": [8, 32, 16],
                "before-lock": [32],
                "deferred": [32],
            }[role]
            assert fields == prefix, (
                "first fields",
                self.tag,
                role,
                ops,
            )
        player = ["player.take", "player.lock", "player.give"] if up else []
        tail = ["player.drop"] if up else []
        expected = [*player, "own.take"]
        before_lock = up and role == "before-lock"
        late = role == "deferred" or not up and role in ("split", "capacity-first", "before-lock")
        changed = swap and (late or before_lock and swap == "own.take")
        wants = self.second if changed else self.first
        if c == "own":
            assert entry is None and queued is None and not table
            expected.append("stop")
        else:
            if before_lock:
                expected.extend([8, 16, 24])
            expected.append("own.lock")
            if late:
                expected.extend([8, 16, 24] if self.arm else [24, 8, 16])
            expected.append("set")
            assert entry == (K, wants), ("setter", self.tag, entry, wants)
            if c == "queue":
                expected.append("stop")
                assert queued is None
                if graphics:
                    assert not table
                else:
                    assert set(table) == {K}
                    check_clone(table[K], wants)
            else:
                expected.extend(
                    ["queue.lock", "queue.give", "own.give", "own.drop", *tail]
                )
                assert set(table) == {K} and queued and queued[0] == K
                moved, copy = (
                    (table[K], queued[1]) if graphics else (queued[1], table[K])
                )
                assert moved == wants
                check_clone(copy, wants)
        released = []
        if self.unwind:
            expected.extend(["own.drop", *tail])
            deferred = role in ("deferred", "before-lock") and not up
            changed = deferred and swap
            _, cap, ptr = self.second if changed else self.first
            if deferred:
                expected.extend([8, 16] if cap else [8])
            if cap:
                released.append((ptr, cap, 1, 1, 1))
                expected.append("free.B" if changed else "free.A")
        if reread and (not c or self.unwind):
            expected.append(0)
        if self.unwind:
            expected.append("resume")
        assert releases == released, ("deallocation", self.tag, releases, released)
        assert ops[before:] == expected, ("order", self.tag, ops[before:], expected)

    def reject(self, **changes):
        values = dict(
            zip(
                ("role", "ops", "entry", "table", "queued", "releases"),
                self.verified,
                strict=True,
            )
        )
        try:
            self.check(**(values | changes))
        except AssertionError:
            self.rejections += 1
        else:
            raise AssertionError(("accepted", self.tag, changes))

    def negative(self):
        _, ops, entry, table, queued, releases = self.verified

        def omit(item):
            bad = ops.copy()
            bad.remove(item)
            self.reject(ops=bad)

        omit(32)
        if self.role in ("early-tag", "early-tag-call"):
            bad = ops.copy()
            idx = -2 if self.unwind else -1
            assert bad.pop(idx) == 0
            self.reject(ops=bad)
        if self.tag != 59:
            for role in ("early", "split", "before-lock" if self.arm else "deferred"):
                if role != self.role:
                    self.reject(role=role)
        elif self.arm and not self.unwind:
            self.reject(role="early" if self.role == "before-lock" else "before-lock")
        if self.unwind:
            omit("own.drop")
            if self.tag == 59:
                omit("player.drop")
            assert releases
            self.reject(releases=[])
            old = releases[0]
            self.reject(
                releases=[
                    (
                        self.first[2] if old[0] == self.second[2] else self.second[2],
                        *old[1:],
                    )
                ]
            )
            self.reject(releases=[(old[0], old[1] + 1, *old[2:])])
            self.reject(releases=[(*old[:3], 2, 1)])
        else:
            omit("own.lock")
            omit("set")
            omit(24)
            self.reject(entry=(K ^ 1, entry[1]))
            self.reject(
                entry=(K, self.second if entry[1] == self.first else self.first)
            )
            self.reject(queued=(K, table[K]), table={K: queued[1]})
            self.reject(queued=(K, entry[1]), table={K: entry[1]})

    def run(self, negative):
        self.rejections = 0
        results = {}
        for t in INDEX:
            self.step(t)
            self.step(t, "own.lock")
            success = self.step(t, "own.take")
            if negative:
                self.negative()
            self.step(t, conflict="own")
            self.step(t, conflict="queue")
            failure = None
            for initial in ((b"ABCDEF", 13), (b"", 13), (b"", 0)):
                self.step(t, None, "own", True, initial)
                result = self.step(t, "own.take", "own", True, initial)
                if result:
                    failure = result
                    if negative:
                        self.negative()
            assert success in ("A", "B") and failure in ("A", "B")
            results[t] = success + failure
        assert self.cases == len(INDEX) * 11
        if negative:
            expected = 88 if self.arm else 87
            if self.role in ("early-tag", "early-tag-call"):
                expected += 18
            if self.role == "capacity-first":
                # All three old classifications must fail on each downstream check.
                expected += 8
            assert self.rejections == expected, (self.rejections, expected)
        print(
            "checked",
            self.arch,
            self.role,
            self.cases,
            "cases",
            " ".join(f"{tag}:{results[tag]}" for tag in (59, 60, 51, 53, 55)),
            "rejected",
            self.rejections,
        )


def check_clone(other, src):
    assert other[0] == src[0] and other[1] == len(src[0]) and other[2] != src[2]


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--negative", action="store_true")
    for flag in (
        "player",
        "capacity-first",
        "early",
        "early-tag",
        "early-tag-call",
        "deferred",
        "before-lock",
    ):
        ap.add_argument("--" + flag, action="append", default=[], type=Path)
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    roles = {
        "split": args.player,
        "capacity-first": args.capacity_first,
        "early": args.early,
        "early-tag": args.early_tag,
        "early-tag-call": args.early_tag_call,
        "deferred": args.deferred,
        "before-lock": args.before_lock,
    }
    machines = player_elf_machines(*roles.values())
    for role in ("early-tag", "early-tag-call"):
        if any(machines[p] != 62 for p in roles[role]):
            ap.error(f"--{role} requires a Linux x86_64 library")
    if any(machines[p] != 62 for p in args.deferred):
        ap.error("--deferred requires a Linux x86_64 library")
    for role in ("before-lock", "capacity-first"):
        if any(machines[p] != 183 for p in roles[role]):
            ap.error(f"--{role} requires an Android ARM64 library")
    for arm in (False, True):
        Compare(None, arm, "split").run(args.negative)
    for role, paths in roles.items():
        for path in paths:
            Compare(path, machines[path] == 183, role).run(args.negative)


if __name__ == "__main__":
    main()
