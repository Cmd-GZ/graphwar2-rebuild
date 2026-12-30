#!/usr/bin/env python3
"""Trace only the Windows queued-death lookup in emulated memory.

The table has synthetic bucket positions and real control groups. A read is an
architectural observation from Unicorn, not a prediction of CPU speculation.
"""

import argparse
from collections import Counter
from pathlib import Path
import struct

from unicorn import UC_ARCH_X86, UC_HOOK_MEM_READ, UC_MODE_64, UC_PROT_EXEC, UC_PROT_READ, Uc
from unicorn.x86_const import (
    UC_X86_REG_RAX,
    UC_X86_REG_RCX,
    UC_X86_REG_RDX,
    UC_X86_REG_RIP,
    UC_X86_REG_RSP,
)

from life_remote_scan import WIN60, Image, check, shape

PAGE = 4096
CODE = 0x100000
STOP = CODE + PAGE - 8
STACK = 0x201008
LIFE = 0x300000
CTRL = 0x302000
DATA = 0x400000
BUCKETS = 64
TARGET = 230


def examples():
    yield {}
    yield {0: [], 16: [], 45: [], 63: []}
    for n in [0, 1, 2, 3, 4, 7, 15, 16, 17, 23, 30, 31, 32, 33, 47, 48, 49, 63, 64, 65]:
        for hit in range(-1, n):
            ids = list(range(1, n + 1))
            if hit >= 0:
                ids[hit] = TARGET
            yield {19: ids}
    # Deleted and empty slots, an empty vector, a repeated ID and a later bucket.
    for index in (0, 15, 16, 32, 63, None):
        table = {0: [1], 2: [], 15: [1, 2], 16: [7] * 33, 32: [33] * 16, 63: [8] * 15}
        if index is not None:
            table[index] += [TARGET, TARGET]
        yield table


def expected(table, chunks):
    reads = []
    for k, ids in sorted(table.items()):
        size = len(ids)
        seen = TARGET in ids
        end = ids.index(TARGET) + 1 if seen else size
        if chunks and end <= size // 16 * 16:
            end = (end + 15) // 16 * 16
        reads.extend((k, i) for i in range(end))
        if seen:
            return True, reads
    return False, reads


class Probe:
    def __init__(self, image, mode):
        pc = image.query
        check(image.win and pc in image.sizes, "missing Windows query")
        instructions = image.ins(pc)
        check(shape(instructions)[0] == mode, "wrong scan mode")
        check(
            image.sizes[pc] < PAGE - 8 and not any(i.mnemonic == "call" for i in instructions),
            "expected a leaf",
        )
        self.uc = u = Uc(UC_ARCH_X86, UC_MODE_64)
        u.mem_map(CODE, PAGE, UC_PROT_EXEC | UC_PROT_READ)
        u.mem_write(CODE, image.read(pc, image.sizes[pc]))
        u.mem_map(0x200000, 2 * PAGE)
        u.mem_map(LIFE, 3 * PAGE, UC_PROT_READ)
        u.mem_map(DATA, BUCKETS * PAGE, UC_PROT_READ)
        u.hook_add(UC_HOOK_MEM_READ, self.record, begin=DATA, end=DATA + BUCKETS * PAGE - 1)

    def record(self, _uc, _access, addr, width, _value, _data):
        # A 16-byte operand can give two 8-byte callbacks.
        k, off = divmod(addr - DATA, PAGE)
        check(off % 4 == 0 and width in (4, 8, 16) and off + width <= PAGE, "unaligned ID read")
        self.reads.extend((k, i) for i in range(off // 4, (off + width) // 4))

    def run(self, table):
        u = self.uc
        flags = bytearray([0xFF] * BUCKETS)
        flags[1] = 0x80
        for k, ids in table.items():
            flags[k] = (k * 7) & 127
            ptr = DATA + k * PAGE
            if ids:
                u.mem_write(ptr, struct.pack(f"<{len(ids)}I", *ids))
            u.mem_write(CTRL - (k + 1) * 32, struct.pack("<I4xQQQ", 101 + k, len(ids), ptr, len(ids)))
        u.mem_write(CTRL, bytes(flags + flags[:16]))
        u.mem_write(
            LIFE + 24,
            struct.pack("<QQQQ", CTRL, BUCKETS - 1, BUCKETS * 7 // 8 - len(table) - 1, len(table)),
        )
        u.mem_write(STACK, struct.pack("<Q", STOP))
        for reg, value in ((UC_X86_REG_RSP, STACK), (UC_X86_REG_RCX, LIFE), (UC_X86_REG_RDX, TARGET)):
            u.reg_write(reg, value)
        self.reads = []
        u.emu_start(CODE, STOP, count=10000)
        check(
            u.reg_read(UC_X86_REG_RIP) == STOP and u.reg_read(UC_X86_REG_RSP) == STACK + 8,
            "missing return",
        )
        result = u.reg_read(UC_X86_REG_RAX) & 255
        check(result in (0, 1), "invalid bool")
        return bool(result), self.reads


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    for opt in ("loop", "contains", "iterator"):
        p.add_argument("--" + opt, type=Path, required=True)
    args = p.parse_args()
    images = [Image(path) for path in (WIN60, args.loop, args.contains, args.iterator)]
    check(len({x.key for x in images}) == 4, "expected four distinct images")
    modes = ("id-first", "id-first", "slice", "end-first")
    probes = [Probe(image, mode) for image, mode in zip(images, modes)]
    counts = Counter()
    for i, table in enumerate(examples()):
        single = expected(table, False)
        vector = expected(table, True)
        actual = [probe.run(table) for probe in probes]
        check(actual == [single, single, vector, single], f"lookup trace {i}")
        counts["cases"] += 1
        counts["found"] += single[0]
        counts["different reads"] += single != vector
        counts["extra IDs"] += len(vector[1]) - len(single[1])
    check(
        counts == {"cases": 578, "found": 555, "different reads": 420, "extra IDs": 3360},
        "expected unchanged decisions and all early matches",
    )
    print("Win64 queued deaths, four images", dict(counts))


if __name__ == "__main__":
    main()
