#!/usr/bin/env python3
"""Cross-check replay tables and clip endpoints on the pinned Mach-O libraries.

Run the original constructors with the same 80-byte projections used by
the Android oracle. Intercept the capacity-growth helper of the two Vec<u32>s
and the libc memory copy used by sort. Run original comparisons, sorting,
deduplication and endpoint lookup. The app and launcher are not started.
"""
import argparse
import json
import struct

from unicorn import Uc, UC_ARCH_ARM64, UC_ARCH_X86, UC_MODE_ARM, UC_MODE_64, UC_HOOK_CODE
from unicorn import arm64_const as arm, x86_const as x86

from bit_exact_attrib import require_snapshot
from macos_history import TARGET, load
from macos_symbols import images
from replay_player_oracle import OUT, Reader, SNAPSHOT, projected_events, tables

PLAYER = "<graphwarrust::graphwar_replay_player::GraphwarReplayPlayer>::"
BACKEND = "<graphwarrust::graphwar_backend::GraphwarBackend>::"
# x86_64 and arm64 entry of the Vec<u32> growth helper (5 call sites).
GROW = {
    "2.0.53": (0x5bc430, 0x4d30dc),
    "2.0.54": (0x5bc330, 0x4d3044),
    "2.0.57": (0x59d280, 0x4ca5ec),
    TARGET: (0x5a2fd0, 0x4cff30),
}
# llvm-objdump --macho --arch=<arch> --indirect-symbols libgraphwarrust.dylib
MEMCPY = {
    "2.0.53": (0x5cb1de, 0x4df734),
    "2.0.54": (0x5cb0de, 0x4df69c),
    "2.0.57": (0x5ac3ee, 0x4dd7b4),
    TARGET: (0x5b2240, 0x4e322c),
}
STATE, VEC, DATA = 0x1000000, 0x1000100, 0x1001000
HEAP, STACK, RETURN = 0x1040000, 0x1080000, 0x1081000


class Replay:
    @classmethod
    def for_image(cls, version, image):
        backend = version in ("2.0.57", TARGET)
        arm64 = image.arch == "arm64"
        growth = GROW[version][arm64]
        assert growth in image.starts
        return cls(version, image.arch, image.data, image.one(PLAYER + "new"),
                   image.one((BACKEND if backend else PLAYER) + "get_next_clip_checkpoint"),
                   backend, growth, MEMCPY[version][arm64])

    def __init__(self, version, arch, data, new, query, backend, growth, copy):
        self.version, self.arch = version, arch
        self.arm = arch == "arm64"
        self.uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM) if self.arm else Uc(UC_ARCH_X86, UC_MODE_64)
        self.uc.mem_map(0, (len(data) + 4095) & ~4095)
        self.uc.mem_write(0, data)
        self.uc.mem_map(STATE, 0x90000)
        self.pc = arm.UC_ARM64_REG_PC if self.arm else x86.UC_X86_REG_RIP
        self.new, self.backend, self.query = new, backend, query
        self.uc.hook_add(UC_HOOK_CODE, self.grow, begin=growth, end=growth)
        self.uc.hook_add(UC_HOOK_CODE, self.copy, begin=copy, end=copy)
        if self.backend:
            self.uc.mem_write(STATE, struct.pack("<Q", 2))
            self.uc.mem_write(STATE + 72, struct.pack("<QQ", 0xDEAD0000000, 1))
            assert self.lookup(0) is None

    def rd(self, p, n):
        return bytes(self.uc.mem_read(p, n))

    def grow(self, uc, addr, size, _):
        ptr = uc.reg_read(arm.UC_ARM64_REG_X0 if self.arm else x86.UC_X86_REG_RDI)
        assert STACK - 0x200 < ptr < STACK
        assert self.rd(ptr, 16) == struct.pack("<QQ", 0, 4)
        assert self.slots < 2
        uc.mem_write(ptr, struct.pack("<QQ", 2049, HEAP + 0x3000 * self.slots))
        self.slots += 1
        self.ret(uc)

    def copy(self, uc, addr, size, _):
        if self.arm:
            out, ptr, n = (uc.reg_read(arm.UC_ARM64_REG_X0 + i) for i in range(3))
        else:
            out, ptr, n = (uc.reg_read(i) for i in (x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX))
            uc.reg_write(x86.UC_X86_REG_RAX, out)
        assert HEAP <= ptr <= STACK - n and HEAP <= out <= STACK - n
        if n:
            uc.mem_write(out, self.rd(ptr, n))
        self.ret(uc)

    def ret(self, uc):
        if self.arm:
            uc.reg_write(self.pc, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(x86.UC_X86_REG_RSP)
            uc.reg_write(self.pc, struct.unpack("<Q", self.rd(sp, 8))[0])
            uc.reg_write(x86.UC_X86_REG_RSP, sp + 8)

    def invoke(self, addr, a, b=0):
        uc = self.uc
        if self.arm:
            uc.reg_write(arm.UC_ARM64_REG_SP, STACK)
            uc.reg_write(arm.UC_ARM64_REG_LR, RETURN)
            uc.reg_write(arm.UC_ARM64_REG_X0, a)
            uc.reg_write(arm.UC_ARM64_REG_X1, b)
        else:
            uc.mem_write(STACK - 8, struct.pack("<Q", RETURN))
            uc.reg_write(x86.UC_X86_REG_RSP, STACK - 8)
            uc.reg_write(x86.UC_X86_REG_RDI, a)
            uc.reg_write(x86.UC_X86_REG_RSI, b)
        uc.emu_start(addr, RETURN, count=1_000_000)
        assert uc.reg_read(self.pc) == RETURN

    def lookup(self, tick):
        self.invoke(self.query, STATE, tick)
        tag = self.uc.reg_read(arm.UC_ARM64_REG_X0 if self.arm else x86.UC_X86_REG_RAX) & 0xffffffff
        assert tag in (0, 1)
        if tag:
            return self.uc.reg_read(arm.UC_ARM64_REG_X1 if self.arm else x86.UC_X86_REG_RDX) & 0xffffffff
        return None

    def check(self, data, case):
        self.slots = 0
        self.uc.mem_write(STATE, b"\x55" * 96)
        self.uc.mem_write(VEC, struct.pack("<QQQ", case["count"], DATA, case["count"]))
        if data:
            self.uc.mem_write(DATA, data)
        if self.arm:
            self.uc.reg_write(arm.UC_ARM64_REG_X8, STATE)
            self.invoke(self.new, VEC)
        else:
            self.invoke(self.new, STATE, VEC)
        assert self.rd(STATE, 16) == bytes(8) + b"\x55" * 8
        assert self.rd(STATE + 16, 24) == self.rd(VEC, 24)
        assert self.rd(STATE + 88, 4) == bytes(4)
        expected = {key: case[key] for key in ("checkpoints", "clips")}
        where = self.version, self.arch, case["replay"]
        assert tables(self, STATE) == expected, where
        for key, value in case["lookups"]:
            assert self.lookup(key) == value, (where, key, value)


def samples():
    if not __debug__:
        raise RuntimeError("verification requires Python assertions")
    require_snapshot(SNAPSHOT)
    cases = [json.loads(s) for s in OUT.read_text().splitlines() if '"lookups"' in s]
    if (len(cases) != 401 or {case["replay"] for case in cases}
            != {p.name for p in SNAPSHOT.iterdir() if p.name.isdigit()}):
        raise ValueError("replay cases do not cover the snapshot")
    reader = Reader()
    for case in cases:
        path = SNAPSHOT / case["replay"]
        vec, n = reader.load(path.name, path.read_bytes())
        assert n == case["count"]
        yield projected_events(reader, vec, n), case


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--history", action="store_true", help="also verify the three historical builds")
    args = parser.parse_args()
    versions = load()[0] if args.history else {TARGET: images()}
    instances = [Replay.for_image(v, image) for v, machs in versions.items() for image in machs.values()]
    cases = []
    for data, case in samples():
        cases.append(case)
        for replay in instances:
            replay.check(data, case)
    lengths = [sum(len(row[k]) for row in cases) for k in ("checkpoints", "clips", "lookups")]
    for replay in instances:
        print(replay.version, replay.arch, hex(replay.new), hex(replay.query),
              f"{len(cases)} replays, {lengths[0]} checkpoints, {lengths[1]} clips, {lengths[2]} queries")


if __name__ == "__main__":
    main()
