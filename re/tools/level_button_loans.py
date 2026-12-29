#!/usr/bin/env python3
"""C-33. Compare the two actual start branches, five borrow sites and receivers.

Run pinned guest dispatchers. Stub backend operations, plus the 2024 Linux
bcmp and Windows memcmp imports. Rotation and busy cells are synthetic.
There is no engine callback, live UI, connection or unwinding here.
"""

import argparse
import re
from struct import pack, unpack

import capstone as cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm

from level_key_sites import ACTIONS, MASK, callee, eq
from level_loan_history import ROOT, BACK, PROC, SOURCE, machines
from level_root_slots import arm_methods
from linux_history_contracts import DI, SI, DX, IP, SP, PTR, Guest, relative, word
from linux_history_names import LINUX, MIDDLE, OLD, command as execute, elf
from module_container_oracle import AndroidOracle

BINDINGS = {
    OLD: (0x1B7050, 0x1C2080, 0x206F80, 0x207200, 0x207100),
    MIDDLE: (0x4A0EC0, 0x4960A0, 0x433710, 0x434400, 0x433620),
    LINUX: (0x3B0830, 0x3A5760, 0x5148A0, 0x515590, 0x5147B0),
}
LEVEL, ROOM = b"start_level", b"create_game"
KEY = b"level_2"
SLOT = {
    "2.0.50": (0x15E8, 0x90, 159),
    "2.0.53": (0x1638, 0xA8, 190),
    "2.0.54": (0x1638, 0xA8, 190),
    "2.0.57": (0x1668, 0xB8, 214),
    "2.0.60": (0x1668, 0xB8, 225),
}


class Linux(Guest):
    free = PTR

    @property
    def uc(self):
        return self.u

    def alloc(self, size):
        address = self.free
        self.free += (size + 15) & -16
        eq(self.free < PTR + 0xA000, True)
        return address

    def wr(self, ptr, buf):
        self.u.mem_write(ptr, buf)

    def rd(self, ptr, size):
        return bytes(self.u.mem_read(ptr, size))

    rq = Guest.readq
    invoke = Guest.run

    def wq(self, ptr, n):
        self.wr(ptr, word(n))


def samples():
    for version, path in zip(("2.0.50", "2.0.54", "2.0.60"), BINDINGS, strict=True):
        mod = Linux(path)
        button, process, *methods = BINDINGS[path]
        if path == OLD:
            found = re.findall(
                r"^(\w+)\s+\S+\s+R_X86_64_GLOB_DAT\s+0+\s+bcmp@GLIBC_2\.2\.5 ",
                execute("readelf", "-rW", path),
                re.M,
            )
            eq([int(r, 16) for r in found], [0x868390])
            thunk = PTR - 128
            mod.wq(0x868390, thunk)

            def bcmp(a, b, n):
                eq(0 < n <= 32, True)
                return int(mod.rd(a, n) != mod.rd(b, n))

            mod.hooks[thunk] = bcmp
            rows = elf(OLD)
            names = [
                f"{ROOT}::process_button_pressed",
                PROC,
                *(f"{BACK}::{m}" for m in ACTIONS),
            ]
            for p, name in zip(BINDINGS[path], names, strict=True):
                eq([r.addr for r in rows if r.name == name], [p])
        if path == LINUX:
            eq(mod.rq(0x9BAC98), 0x3C2530)
        fdes = {
            int(a, 16): int(b, 16) - int(a, 16)
            for a, b in re.findall(
                r"pc=([0-9a-f]+)\.\.([0-9a-f]+)", execute("readelf", "-wf", path)
            )
        }
        eq(all(p in fdes for p in BINDINGS[path]), True)
        yield (
            version,
            "linux",
            mod,
            button,
            fdes[button],
            process,
            fdes[process],
            methods,
        )
    m = AndroidOracle()
    _, _, (process, n), (button, k), *entries = arm_methods(m)
    yield "2.0.60", "android", m, button, k, process, n, [addr for addr, _ in entries]
    for version, *other in machines():
        if version == "early":
            m = other[1]
            eq(
                [(n, p) for _, n, p in m.pe.imports() if n == "memcmp"],
                [("memcmp", 0x19BC068)],
            )
            dest = m.alloc(16)
            m.wq(m.pe.image_base + 0x19BC068, dest)

            def memcmp(x, y, n, _):
                eq(0 < n <= 32, True)
                a, b = m.rd(x, n), m.rd(y, n)
                return int(a > b) - int(a < b)

            m.hook(dest, memcmp)
        yield "2.0.50" if version == "early" else version, *other


def decode(cs_, m, pc, n):
    return list(cs_.disasm(m.rd(pc, n), pc))


def describe(version, arch, m, button, size, process, n, targets):
    a = arch in ("android", "arm64")
    cs_ = cs.Cs(cs.CS_ARCH_ARM64, 0) if a else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    cs_.detail = True
    ins = decode(cs_, m, button, size)
    callers = decode(cs_, m, process, n)
    edges = [i.address for i in callers if callee(m, i) == button]
    eq(len(edges), 1)
    indices = [j for j, i in enumerate(ins) if callee(m, i) in targets]
    eq([callee(m, ins[j]) for j in indices], targets + targets[:2])
    slot, _, line = SLOT[version]
    out = []
    for j in indices:
        pcs = [
            k
            for k in range(j - 10, j)
            if ins[k].mnemonic in ("ldr", "mov")
            and ins[k].operands[-1].type == cs.CS_OP_MEM
            and ins[k].operands[-1].mem.disp == slot
        ]
        eq(bool(pcs), True)
        base = pcs[-1]
        branch = ins[base + 2]
        eq(branch.mnemonic, "cbnz" if a else "jne")
        failed = branch.operands[-1].imm
        dst = decode(cs_, m, failed, 16)
        if a:
            eq([i.mnemonic for i in dst[:3]], ["adrp", "add", "bl"])
            ref = dst[0].operands[1].imm + dst[1].operands[2].imm
            panic = callee(m, dst[2])
        else:
            eq([i.mnemonic for i in dst[:2]], ["lea", "call"])
            ref = relative(dst[0])
            panic = callee(m, dst[1])
        ptr, length, row, col = unpack("<QQII", m.rd(ref, 24))
        eq(length, len(SOURCE))
        eq(m.rd(ptr, length), SOURCE)
        out.append(
            (
                ins[base].address,
                ins[j].address + ins[j].size,
                failed,
                ref,
                panic,
                (row, col),
            )
        )
    eq(len({i[4] for i in out}), 1)
    eq(len({i[3] for i in out}), 5)
    eq(
        [i[5] for i in out],
        [
            (line, 34),
            (line + 1, 34),
            (line + 3, 34),
            (line + 177, 30),
            (line + 178, 30),
        ],
    )
    return out


class Denied(Exception):
    """Stop at the guest RefCell borrow failure without unwinding the engine."""


class Driver:
    def __init__(self, arch, m, button, targets, sites, *, slot, key, port):
        self.arch, self.m, self.button, self.targets = arch, m, button, targets
        self.sites, self.slot, self.port = sites, slot, port
        self.arm = self.arch in ("arm64", "android")
        self.pc = arm.UC_ARM64_REG_PC if self.arm else IP
        self.args = (
            [arm.UC_ARM64_REG_X0 + i for i in range(3)]
            if self.arm
            else m.ARGS[:3]
            if self.arch == "windows"
            else (DI, SI, DX)
        )
        self.root = m.alloc(0x1800)
        self.refs = [m.alloc(0x500) for _ in range(3)]
        self.command = m.alloc(32)
        self.level = m.alloc(32)
        m.wr(self.level, KEY)
        m.wr(self.root + key - 8, pack("<QQQ", len(KEY), self.level, len(KEY)))
        if self.port:
            m.wr(self.root + self.port, pack("<HH", 1, 35245))
        m.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.root_write, begin=self.root, end=self.root + 0x17FF
        )
        m.uc.hook_add(
            UC_HOOK_MEM_READ,
            self.read,
            begin=self.root + self.slot,
            end=self.root + self.slot + 7,
        )
        for cell in self.refs:
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=cell + 16, end=cell + 23)
        for pc in self.targets:
            m.uc.hook_add(UC_HOOK_CODE, self.call, begin=pc, end=pc)
        self.panic = sites[0][4]
        m.uc.hook_add(UC_HOOK_CODE, self.denied, begin=self.panic, end=self.panic)

    def root_write(self, u, kind, address, size, value, user):
        # Explicit host injections do not run guest write hooks.
        raise AssertionError(("guest root write", hex(address - self.root), size))

    def read(self, u, kind, address, size, value, user):
        eq((address, size), (self.root + self.slot, 8))
        self.log.append(
            ("read", u.reg_read(self.pc), self.refs.index(self.m.rq(address)))
        )

    def write(self, u, kind, address, size, value, user):
        eq(size, 8)
        self.log.append(("write", self.refs.index(address - 16), value & MASK))

    def call(self, u, pc, *_):
        m = self.m
        phase = self.targets.index(pc)
        obj, a, b = (u.reg_read(r) for r in self.args)
        cell = self.refs[phase if self.rotate else 0]
        eq((obj, m.rq(cell + 16)), (cell + 24, MASK))
        if self.port and phase == 0:
            eq((a & 65535, b & 65535), (1, 35245))
        if phase == 2:
            eq((a, b, m.rd(a, b)), (self.level, len(KEY), KEY))
        if self.arm:
            ret = u.reg_read(arm.UC_ARM64_REG_LR)
        else:
            sp = u.reg_read(SP)
            ret = m.rq(sp)
            u.reg_write(SP, sp + 8)
        self.log.append(("call", ret, phase))
        if self.rotate and phase + 1 < len(self.active):
            m.wq(self.root + self.slot, self.refs[phase + 1])
        u.reg_write(self.pc, ret)

    def denied(self, u, pc, *_):
        self.log.append(("denied", u.reg_read(self.args[0])))
        raise Denied

    def check(self, command, rotate, busy=None, tag=0):
        m = self.m
        self.active = self.sites[:3] if command == LEVEL else self.sites[3:]
        self.rotate = rotate
        self.log = []
        m.wr(self.command, command)
        m.wq(self.root + self.slot, self.refs[0])
        for j, cell in enumerate(self.refs):
            m.wr(cell, pack("<3Q", 3, 1, tag if busy == j else 0))
        wanted = []
        for j, (pc, ret, _, ref, _, _) in enumerate(self.active):
            owner = j if rotate else 0
            wanted.append(("read", pc, owner))
            if j == busy:
                wanted.append(("denied", ref))
                break
            wanted.extend(
                [("write", owner, MASK), ("call", ret, j), ("write", owner, 0)]
            )
        try:
            m.invoke(self.button, self.root, self.command, len(command))
        except Denied:
            eq(busy is not None, True)
        eq(self.log, wanted)
        for j, cell in enumerate(self.refs):
            eq(m.rd(cell, 24), pack("<3Q", 3, 1, tag if busy == j else 0))

    def suite(self, negative):
        rejected = 0
        for command, count in ((LEVEL, 3), (ROOM, 2)):
            self.check(command, False)
            self.check(command, True)
            if negative:
                pristine = self.sites
                for j in range(count):
                    # Swap only an offline Location address with the other branch.
                    a = j if command == LEVEL else 3 + j
                    b = 3 + (j % 2) if command == LEVEL else j
                    changed = list(pristine[a])
                    changed[3] = pristine[b][3]
                    self.sites = list(pristine)
                    self.sites[a] = tuple(changed)
                    try:
                        self.check(command, True, j, 1)
                    except AssertionError as mismatch:
                        ((actual, expected),) = mismatch.args
                        eq(actual[:-1], expected[:-1])
                        eq(actual[-1], ("denied", pristine[a][3]))
                        eq(expected[-1], ("denied", pristine[b][3]))
                        rejected += 1
                    else:
                        raise AssertionError("wrong caller accepted")
                    finally:
                        self.sites = pristine
            for index in range(count):
                for tag in (1, MASK):
                    self.check(command, True, index, tag)
        eq(rejected, 5 if negative else 0)
        return rejected


def originals(negative):
    seen = set()
    for row in samples():
        eq(row[:2] in seen, False)
        seen.add(row[:2])
        sites = describe(*row)
        version, arch, m, button, _, _, _, targets = row
        slot, key, _ = SLOT[version]
        driver = Driver(
            arch,
            m,
            button,
            targets,
            sites,
            slot=slot,
            key=key,
            port=0x16F8 if version == "2.0.60" else None,
        )
        bad = driver.suite(negative)
        print(
            *row[:2],
            hex(row[3]),
            "unchanged=2 rotated=2 busy=10 rejected",
            bad,
            "load/Location",
            *[f"{s[0]:#x}/{s[5][0]}:{s[5][1]}" for s in sites],
        )
    eq(len(seen), 14)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    opt = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    originals(opt.negative)
