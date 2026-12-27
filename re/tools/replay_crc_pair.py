#!/usr/bin/env python3
"""Compare the Linux 2.0.60 CRC routines with an unstripped rustc 1.96.0 player."""

import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
import struct
import subprocess
import zlib

from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE

from linux_oracle import REF_DIR
from owner_drop_oracle import player_image
from v2_task_d12_calls import LinuxElf, MiniEmu, check

SIMD = "crc32fast::specialized::pclmulqdq::calculate"
NEW = "crc32fast::Hasher::new"
UPDATE = "crc32fast::Hasher::update"
BASE = "crc32fast::baseline::update_fast_16"
TABLE = "crc32fast::table::CRC32_TABLE"
CACHE = "std_detect::detect::cache::CACHE"
DETECT = "std_detect::detect::cache::detect_and_initialize"
XGET = "core::core_arch::x86::xsave::_xgetbv"
STARTS = {
    SIMD: 0x749490,
    NEW: 0x7496A0,
    UPDATE: 0x749720,
    BASE: 0x749750,
    DETECT: 0x91A6A0,
    XGET: 0x91AD30,
    CACHE: 0x9C3A20,
    TABLE: 0x252174,
}
LINKS = {
    SIMD: [0x19EDA0, 0x19CCE0, 0x19CCE0, 0x19C9E0],
    NEW: [CACHE, DETECT, DETECT],
    UPDATE: [],
    BASE: [TABLE] * 3,
    DETECT: [CACHE],
    XGET: [],
}
CROSS = {
    SIMD: [(0x749497, "jb", BASE), (0x74968B, "jne", BASE)],
    UPDATE: [(0x749730, "call", SIMD), (0x74973D, "call", BASE)],
    DETECT: [(0x91A99D, "call", XGET)],
}
LENS = [
    0,
    1,
    3,
    4,
    7,
    8,
    12,
    15,
    16,
    17,
    31,
    32,
    47,
    63,
    64,
    65,
    95,
    127,
    128,
    129,
    191,
    192,
    193,
    255,
    256,
    257,
    511,
    512,
    1023,
    4096,
]


class Rebuilt:
    def __init__(self, path):
        self.path = path
        self.image, _ = player_image(self.path)
        self.starts = {}
        self.lengths = {}
        xgets = {}
        nm = subprocess.check_output(
            ["nm", "-C", "-S", "--defined-only", self.path], text=True
        )
        for line in nm.splitlines():
            fields = line.split(maxsplit=3)
            if len(fields) != 4 or len(fields[1]) < 4:
                continue
            addr, size, _, key = fields
            key = key.replace("<crc32fast::Hasher>", "crc32fast::Hasher")
            if key == XGET:
                xgets[int(addr, 16)] = int(size, 16)
                continue
            if key not in STARTS:
                continue
            check(key not in self.starts, f"duplicate symbol {key}")
            self.starts[key] = int(addr, 16)
            self.lengths[key] = int(size, 16)
        self.rel = self.image.rel
        self.rd = lambda pc, n: LinuxElf.rd(self.image, pc, n)
        if DETECT in self.starts and self.lengths[DETECT] == 0x68F:
            # A bundled core_detect may instantiate its own copy of _xgetbv.
            site = self.starts[DETECT] + 0x91A99D - STARTS[DETECT]
            opcode, rel = struct.unpack("<Bi", self.rd(site, 5))
            target = site + 5 + rel
            check(opcode == 0xE8 and target in xgets, "1.96 std_detect target")
            self.starts[XGET], self.lengths[XGET] = target, xgets[target]
        missing = STARTS.keys() - self.starts.keys()
        check(not missing, f"missing 1.96.0 player symbols {sorted(missing)}")


def body(md, data, pc):
    # Normalize only actual x86 RIP displacements. Keep constants, branches and all calls.
    result = bytearray(data)
    references = []
    instructions = list(md.disasm(data, pc))
    check(sum(op.size for op in instructions) == len(data), "incomplete decode")
    for op in instructions:
        if any(
            arg.type == X86_OP_MEM and arg.mem.base == X86_REG_RIP
            for arg in op.operands
        ):
            # Capstone 5.0.7 reports disp_size=2 for the 0x66 prefix on movdqa.
            # RIP addressing is disp32. Verify all four bytes and any trailing immediate.
            check(
                op.modrm & 0xC7 == 5 and op.disp_offset + 4 + op.imm_size == op.size,
                "unexpected RIP operand",
            )
            check(
                struct.unpack_from("<i", op.bytes, op.disp_offset)[0] == op.disp,
                "disp32",
            )
            references.append(op.address + op.size + op.disp)
            i = op.address - pc + op.disp_offset
            result[i : i + 4] = bytes(4)
    check(result[:4] == data[:4], "unexpected displaced prefix")
    return bytes(result), references, len(instructions)


def static(original, local, verbose=True):
    rows = []
    for key, pointers in LINKS.items():
        p, q = STARTS[key], local.starts[key]
        n = local.lengths[key]
        check(original.fde_map[p] == p + n, f"{key} length")
        a, b = original.rd(p, n), local.rd(q, n)
        x, refs, count = body(original.md, a, p)
        y, refs_local, _ = body(original.md, b, q)
        check(x == y, f"opcodes or branch layout mismatch {key}")
        check(len(refs) == len(refs_local) == len(pointers), f"{key} RIP count")
        for link, r, t in zip(pointers, refs, refs_local):
            if isinstance(link, int):
                check(
                    link == r and original.rd(r, 16) == local.rd(t, 16),
                    "vector constant",
                )
            elif link == TABLE:
                check(r == STARTS[TABLE] and t == local.starts[TABLE], "table LEA")
                check(local.lengths[TABLE] == 16384, "table size")
                check(original.rd(r, 16384) == local.rd(t, 16384), "table data")
            else:
                check(original.rel.get(r) == STARTS[link], f"GOT reference {link}")
                check(local.rel.get(t) == local.starts[link], f"GOT local {link}")
        for data, pc, starts in [(a, p, STARTS), (b, q, local.starts)]:
            edges = [
                (op.address - pc, op.mnemonic, op.operands[0].imm)
                for op in original.md.disasm(data, pc)
                if op.mnemonic.startswith(("j", "call"))
                and op.operands[0].type == X86_OP_IMM
                and not pc <= op.operands[0].imm < pc + n
            ]
            check(
                edges
                == [
                    (site - p, ins, starts[callee])
                    for site, ins, callee in CROSS.get(key, [])
                ],
                "cross-edge",
            )
        candidates = [u for u, v in original.fdes if v - u == n]
        matches = []
        for u in candidates:
            data = original.rd(u, n)
            if data[:4] == b[:4] and body(original.md, data, u)[0] == y:
                matches.append(u)
        check(matches == [p], f"{key} nonunique match {matches}")
        row = (
            hex(p),
            key,
            n,
            count,
            sum(c == d for c, d in zip(a, b)),
            len(refs),
            len(candidates),
            sha256(x).hexdigest(),
        )
        rows.append(row)
        if verbose:
            print(*row)
    for va, ins, slot, label in [
        (0x73F6C4, "call", 0x9BE260, NEW),
        (0x73F6E3, "jmp", 0x9BE270, UPDATE),
    ]:
        op = next(k for k in original.disasm_fde(va) if k.address == va)
        check(
            op.mnemonic == ins
            and original.rip_target(op) == slot
            and original.rel.get(slot) == STARTS[label],
            "flate2 GOT",
        )
    bss = original.secs[".bss"]
    check(
        bss["addr"] <= STARTS[CACHE] <= bss["addr"] + bss["size"] - 24, "cache storage"
    )
    check(local.lengths[CACHE] == 24, "std_detect CACHE")
    return rows


def dynamic(image, addresses):
    h = MiniEmu(image, dispatch_all=False)
    h.STACK_SIZE -= 8  # x86-64 SysV entry alignment for MiniEmu.call.
    addr, buf = h.alloc(48) + 16, h.alloc(max(LENS))
    pattern = bytes((i * 193 + i // 7) & 255 for i in range(max(LENS)))
    h.uc.mem_write(buf, pattern)
    calls = Counter()
    for label in (BASE, SIMD):

        def watch(uc, pc, size, userdata, key=label):
            calls[key] += 1

        h.uc.hook_add(UC_HOOK_CODE, watch, begin=addresses[label], end=addresses[label])
    if addresses is STARTS:
        for mask, variant in [(1, 0), (0x402, 1)]:
            h.uc.mem_write(addresses[CACHE], struct.pack("<Q", mask))
            h.uc.mem_write(addr - 16, b"!" * 48)
            h.call(0x73F6C0, (addr,))
            check(
                h.uc.mem_read(addr, 24)
                == struct.pack("<IIQI", variant, 0, 0, 0) + b"!!!!",
                "outer constructor",
            )
            amount = 0
            seed = 0
            for n in LENS:
                h.call(0x73F6E0, (addr, buf, n))
                seed = zlib.crc32(pattern[:n], seed)
                amount += n
                check(
                    h.uc.mem_read(addr, 24)
                    == struct.pack("<IIQI", variant, seed, amount, amount) + b"!!!!",
                    "outer state",
                )
            print("flate2 wrapper", variant, len(LENS), hex(seed), amount)
    for mask, variant in [(1, 0), (2, 0), (0x400, 0), (0x402, 1)]:
        h.uc.mem_write(addresses[CACHE], struct.pack("<Q", mask))
        h.uc.mem_write(addr - 16, b"!" * 48)
        h.call(addresses[NEW], (addr,))
        check(
            h.uc.mem_read(addr, 16) == struct.pack("<IIQ", variant, 0, 0),
            "1.4.2 constructor",
        )
    traces = []
    for mode in (0, 1):
        calls.clear()
        seed, amount = 0x12345678, 0x100000001
        h.uc.mem_write(addr, struct.pack("<IIQ", mode, seed, amount))
        for n in LENS:
            before = calls.copy()
            pc = addresses[UPDATE]
            h.call(pc, (addr, buf, n))
            seed = zlib.crc32(pattern[:n], seed)
            amount += n
            check(calls[SIMD] - before[SIMD] == mode, "SIMD dispatch")
            scalar = int(not mode or n < 128 or n % 16 != 0)
            check(calls[BASE] - before[BASE] == scalar, f"scalar tail {n} mode={mode}")
            raw = bytes(h.uc.mem_read(addr, 16))
            expected = struct.pack("<IIQ", mode, seed, amount)
            check(raw == expected, f"state {n} {raw.hex()} {expected.hex()}")
            check(
                h.uc.mem_read(addr - 16, 16)
                == h.uc.mem_read(addr + 16, 16)
                == b"!" * 16,
                "guard",
            )
            traces.append((seed, amount, mode))
        print("calls", mode, len(LENS), dict(calls), hex(seed), amount)
        check(calls[SIMD] == len(LENS) * mode, "SIMD dispatch")
        check(calls[BASE] >= sum(n < 128 for n in LENS), "scalar dispatch")
    return traces


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--player", type=Path, required=True, help="1.96.0 Linux player with symbols"
    )
    args = parser.parse_args()
    original = LinuxElf(REF_DIR / "game/libgraphwarrust.so")
    player = Rebuilt(args.player.resolve())
    for name, image in (("reference", original), ("player", player.image)):
        print(name, sha256(image.data).hexdigest())
    print(
        "VA symbol length instructions raw_equal_bytes RIP_fields same_length_FDE normalized_sha256"
    )
    rows = static(original, player)
    print("table", sha256(original.rd(STARTS[TABLE], 0x4000)).hexdigest())
    print("CRC totals", [sum(r[i] for r in rows[:4]) for i in [2, 3, 4, 5]])
    reference = dynamic(original, STARTS)
    check(dynamic(player.image, player.starts) == reference, "different CRC or count")
    print("PASS", len(reference), "scalar and SIMD updates")


if __name__ == "__main__":
    main()
