#!/usr/bin/env python3
"""Locate six shot sampler calls and execute four short samples against the Linux trace."""

import argparse
from collections import Counter
from functools import partial
import gc
from hashlib import sha256
import json
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64, CS_OP_IMM
from unicorn import UC_HOOK_CODE, arm64_const as a, x86_const as x

from linux_libm_sites import register_calls, rip_slots
import parser_boundaries as pb
from parser_boundaries import check, q
from sampler_oracle import ARM, X86, OUT, LinuxOracle, Sampler, cases


def references():
    rows = [json.loads(row) for row in OUT.read_text().splitlines()]
    class OrderedSampler(Sampler):
        def arguments(self, uc, pc, *args):
            super().arguments(uc, pc, *args)
            self.order.append(self.sites.index(pc))

    sampler = OrderedSampler(LinuxOracle())
    inputs = list(cases())
    for i in (0, 2, 76, 82):
        row = rows[i]
        sampler.order = []
        check(sampler.sample(*inputs[i]) == row, i)
        row["sequence"] = sampler.order
        vec = sampler.parse(row["text"])
        cap, ptr, n = struct.unpack("<3Q", sampler.e.rd(vec, 24))
        yield i, row, cap, sampler.e.rd(ptr, n * 16), bytes(sampler.trace), sampler.points


def scan(image, tag, target, arm):
    if tag == "linux":
        start, stop = pb.Ctx(image.elf.path).fde_extent(0x3C2530)
    else:
        match = "22GraphwarShotCalculator18calculate_function"
        sym, = (s for s in image.elf.symtab() if s["type"] == 2 and match in s["name"])
        start, stop = sym["value"], sym["value"] + sym["size"]
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    code = {i.address: i for i in md.disasm(image.elf.read(start, stop - start), start)}
    check(max(code) + code[max(code)].size == stop, tag)
    direct = "bl" if arm else "call"
    sites = {}
    grow = None
    # The first call on these ELF targets grows the initially empty point buffer.
    for pc, ins in code.items():
        if ins.mnemonic == direct and ins.operands[0].type == CS_OP_IMM:
            dest = ins.operands[0].imm
            if dest == target:
                sites[pc] = direct
            if grow is None:
                grow = dest
        for slot in [] if arm else rip_slots(ins):
            kind, dest = image.rel.get(slot, (None, None))
            if kind != image.relk:
                continue
            if grow is None and ins.mnemonic == direct:
                grow = dest
            if dest == target:
                for call in [pc] if ins.mnemonic == direct else register_calls(code, ins):
                    check(call not in sites, call)
                    sites[call] = f"{code[call].op_str}@{slot:#x}"
    check(len(sites) == 6 and grow not in (None, target), (tag, sites))
    returns = {pc + code[pc].size: pc for pc in sites}
    return start, stop, grow, sites, returns


def execute(tag, u, pcs, *, path, samples, a64, previous):
    target = pcs["evaluate_recursive"]
    start, stop, grow, sites, returns = scan(pb.Side(path, tag), tag, target, a64)
    print(f"{tag} {start:#x} -> {target:#x}", *[f"{p:#x}:{value}" for p, value in sites.items()])
    base = 0x10000000
    u.mem_map(base, 0x20000)
    vec, data, out, buf, end, top = (base + off for off in (0, 64, 512, 1024, 4096, 0x1F000))
    r, w = u.reg_read, u.reg_write
    reg = a.UC_ARM64_REG_D0 if a64 else x.UC_X86_REG_XMM0
    pc = a.UC_ARM64_REG_PC if a64 else x.UC_X86_REG_RIP

    def caller():
        if a64:
            return r(a.UC_ARM64_REG_LR)
        return struct.unpack("<Q", u.mem_read(r(x.UC_X86_REG_RSP), 8))[0]

    def allocate(uc, *_):
        # Simulate only the first two RawVec growths of the point buffer.
        ret = caller()
        slot = r(a.UC_ARM64_REG_X0 if a64 else x.UC_X86_REG_RDI)
        cap, ptr, n = struct.unpack("<3Q", u.mem_read(slot, 24))
        check(start <= ret < stop and (cap, ptr, n) in ((0, 8, 0), (4, buf, 4)), (tag, i, cap, ptr, n))
        u.mem_write(slot, q(8 if cap else 4, buf))
        if not a64:
            w(x.UC_X86_REG_RSP, r(x.UC_X86_REG_RSP) + 8)
        w(pc, ret)

    def evaluate(uc, *_):
        ret = caller()
        if start <= ret < stop:
            sequence.append(returns[ret])
            trace.extend(q(*(r(reg + j) & ((1 << 64) - 1) for j in range(3))))

    u.hook_add(UC_HOOK_CODE, allocate, begin=grow, end=grow)
    u.hook_add(UC_HOOK_CODE, evaluate, begin=target, end=target)
    observed = {}
    for i, row, capacity, tokens, expected, points in samples:
        trace, sequence = bytearray(), []
        u.mem_write(vec, q(capacity, data, len(tokens) // 16))
        u.mem_write(data, tokens)
        u.mem_write(out, bytes(24))
        u.mem_write(buf, b"\xCC" * 128)
        if a64:
            w(a.UC_ARM64_REG_SP, top)
            w(a.UC_ARM64_REG_LR, end)
            args = (a.UC_ARM64_REG_X8, a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1, a.UC_ARM64_REG_X2)
        else:
            w(x.UC_X86_REG_RSP, top - 8)
            u.mem_write(top - 8, q(end))
            args = (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX, x.UC_X86_REG_RCX)
        for k, v in zip(args, (out, vec, int(row["flip"]), row["mode"])):
            w(k, v)
        for j, bits in enumerate(row["args"]):
            w(reg + j, int(bits, 16))
        u.emu_start(start, end, count=500000)
        check(r(pc) == end and trace == expected, (tag, i, len(trace), len(expected)))
        check(u.mem_read(out, 24) == q(row["capacity"], buf, row["size"]), (tag, i, "header"))
        check(u.mem_read(buf, len(points)) == points, (tag, i, "points"))
        check(u.mem_read(data, len(tokens)) == tokens, (tag, i, "input tokens"))
        counts = Counter(sequence)
        order = tuple(counts)
        check(observed.setdefault(row["mode"], order) == order, (tag, i, order))
        check(list(counts.values()) == [n for n in row["calls"] if n], (tag, i, counts))
        offset = 2 if row["mode"] else 0
        check([offset + order.index(p) for p in sequence] == row["sequence"], (tag, i, "call order"))
    actual = observed[0] + observed[1]
    check(len(set(actual)) == 6 and set(actual) == set(sites), tag)
    if tag in ("linux", "android"):
        check(actual == (ARM if a64 else X86), actual)
    print("normal,half,k1,k2,k3,k4:", *map(hex, actual), "four cases OK")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("upstream machine-code probes require assertions; run without -O")
    samples = list(references())
    paths = [("linux", pb.REF / "game/libgraphwarrust.so"),
             ("android", pb.REF / "steam/android-2.0.60/libgraphwarrust.so")]
    inputs = [p.resolve(strict=True) for p in args.player]
    check(len(set(inputs)) == len(inputs) and not set(inputs) & {p.resolve() for _, p in paths}, "duplicate input")
    for tag, path in paths + [(str(p), p) for p in inputs]:
        print("sha256", sha256(path.read_bytes()).hexdigest())
        pb.elf(path, tag, token_probe=partial(execute, path=path, samples=samples))
        gc.collect()
    print("checked 2 originals and", len(inputs), "player builds")


if __name__ == "__main__":
    main()
