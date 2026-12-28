#!/usr/bin/env python3
"""Verify the audio map's insert and the (u32, FunctionAudioData) drop glue.

Run --check for Linux and the Mac symbol paths. Pass --player repeatedly
for unstripped Linux release players.
"""

import argparse
from pathlib import Path
import struct
from itertools import combinations

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from addr_probe import Ctx, ghidra_starts
from linux_oracle import REF_DIR, _require as check
from player_machine import Machine, DI, SI, DX

REF = REF_DIR / "game/libgraphwarrust.so"
TYPE = "graphwarrust::graphwar_audio_control::FunctionAudioData"
MAP = f"<hashbrown::map::HashMap<u32, {TYPE}, std::hash::random::RandomState>>"
PROCESS, OWNER, INSERT, RETAIN = 0x4BFE10, 0x5268D0, 0x443780, 0x4449B0
RAW, PAIR, VALUE, RESERVE = 0x4844F0, 0x480790, 0x43CC10, 0x4947D0
EXTENTS = {
    PROCESS: 0x4C11CC,
    OWNER: 0x526CEE,
    INSERT: 0x443997,
    RETAIN: 0x444BEF,
    RAW: 0x4845C7,
    PAIR: 0x480811,
    VALUE: 0x43CC8D,
    RESERVE: 0x494E21,
}
EDGES = {
    PROCESS: [INSERT, RETAIN],
    OWNER: [RAW, RAW],
    INSERT: [RESERVE, VALUE],
    RETAIN: [PAIR],
    RAW: [PAIR],
}
LINUX_SITES = {
    PROCESS: (0x4C0285, 0x4C030E),
    OWNER: (0x526923, 0x526C05),
    INSERT: (0x44395E, 0x443984),
    RETAIN: (0x444A45,),
    RAW: (0x48454C,),
}
MAC = {
    "x86_64": (
        0x55140,
        0x83E90,
        0x10CDC0,
        0x106FB0,
        0xAC1C0,
        0xA6BA0,
        0x107AD0,
        0x58E390,
    ),
    "arm64": (0xF760C, 0x34D78, 0xAEA58, 0xA8DAC, 0x7F068, 0x7ABD4, 0xA9588, 0x4C3948),
}


def validate(starts):
    """Recheck the Linux original before projecting two main-table entries."""
    return reference(starts)[0]


def reference(starts, negative=False):
    starts = set(starts)
    check(
        len(starts) == 13263
        and starts.intersection(EXTENTS) == set(EXTENTS) - {OWNER, VALUE},
        "denominator",
    )
    m = Machine(REF, reference=True)
    normalized, engine, mapping = shapes(m, True, negative)
    trials(m, engine, mapping)
    rows = {
        INSERT: (
            "na:std-mono",
            "spec-hash",
            MAP + "::insert",
            "观测 0x4c0285 插表，0x44395e 经槽 0x9bbba0 调用扩容，0x443984 清理时调用值析构 0x43cc10。",
        ),
        PAIR: (
            "na:std-mono",
            "drop-glue",
            f"core::ptr::drop_in_place::<(u32, {TYPE})>",
            "观测 0x444a45 与 0x48454c 共调键值对析构，含游戏自定义释放。有效时先 queue_free，再减 PCM 引用。",
        ),
    }
    return rows, normalized


def named(items, module):
    t = module + "::graphwar_audio_control::FunctionAudioData"
    control = module + "::graphwar_audio_control::GraphwarAudioControl"
    suffix = {
        PROCESS: f"<{control}>::process",
        OWNER: f"<alloc::rc::Rc<core::cell::RefCell<{control}>>>::drop_slow",
        INSERT: MAP.replace(TYPE, t) + "::insert",
        RAW: f"<hashbrown::raw::RawTable<(u32, {t})> as core::ops::drop::Drop>::drop",
    }
    hits = {k: set() for k in EXTENTS}
    for pc, name in items:
        for k, v in suffix.items():
            if name == v:
                hits[k].add(pc)
        if t not in name:
            continue
        if name.startswith("core::ptr::drop_"):
            if name.endswith(f"::<{t}>"):
                hits[VALUE].add(pc)
            elif name.endswith(f"::<(u32, {t})>"):
                hits[PAIR].add(pc)
        if ">>::retain::" in name and "::create_new_function_audios::" in name:
            hits[RETAIN].add(pc)
        if ">>::reserve_rehash::" in name:
            hits[RESERVE].add(pc)
    check(all(len(v) == 1 for v in hits.values()), hits)
    return {k: v.pop() for k, v in hits.items()}


def check_calls(mapping, calls):
    known = set(mapping.values())
    check(len(known) == len(EXTENTS), "ambiguous audio paths")
    for caller, callees in EDGES.items():
        found = [t for t in calls(mapping[caller]) if t in known]
        check(
            found == [mapping[k] for k in callees],
            ("audio calls", hex(caller), list(map(hex, found))),
        )


def macs():
    from macos_closures import direct_calls
    from macos_symbols import images

    pieces = images()
    check(set(pieces) == set(MAC), "Mac architectures")
    for arch, image in pieces.items():
        symbols = named(
            ((a, n) for n, addrs in image.names.items() for a in addrs), "graphwarrust"
        )
        check(tuple(symbols.values()) == MAC[arch], (arch, symbols))
        check_calls(symbols, lambda pc: (t for _, t in direct_calls(image, pc)))
        print(arch, "audio map paths verified")


def shapes(m, original, negative):
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    if original:
        ctx = Ctx(REF)
        check(
            all(ctx.fde_extent(pc) == (pc, end) for pc, end in EXTENTS.items()),
            "Linux FDE",
        )
        check(m.rq(0x9BAC98) == 0x3C2530, "GOT control")
        mapping = {pc: pc for pc in EXTENTS}
    else:
        mapping = named(m.symbols, "gw2_rebuild")

    def instructions(pc):
        end = EXTENTS[pc] if original else min(p for p, _ in m.symbols if p > pc)
        return md.disasm(m.rd(pc, end - pc), pc)

    def calls(pc):
        sites = []
        for ins in instructions(pc):
            if ins.mnemonic != "call":
                continue
            op = ins.operands[0]
            if op.type == X86_OP_IMM:
                check(not original or ins.address != 0x44395E, "audio reserve GOT call")
                target = op.imm
            elif op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                slot = ins.address + ins.size + op.mem.disp
                if original and ins.address == 0x44395E:
                    check(slot == 0x9BBBA0, "audio reserve GOT slot")
                target = m.rq(slot)
            else:
                continue
            if original and target in EXTENTS:
                sites.append(ins.address)
            yield target
        if original and pc in LINUX_SITES:
            check(
                tuple(sites) == LINUX_SITES[pc], ("Linux audio sites", hex(pc), sites)
            )

    check_calls(mapping, calls)
    if negative:
        # Each pairwise swap in this audio call graph must be distinguishable.
        graph = {mapping[k]: tuple(calls(mapping[k])) for k in EXTENTS}
        count = 0
        for i, j in combinations(EXTENTS, 2):
            wrong = {**mapping, i: mapping[j], j: mapping[i]}
            try:
                check_calls(wrong, graph.__getitem__)
            except AssertionError:
                count += 1
            else:
                raise ValueError(f"undetected swap {i:#x} vs {j:#x}")
        print("swapped role controls rejected", count)

    # Compare instruction bytes with exactly eight four-byte relocatable
    # operands removed per function. Resolve the engine and PCM calls too.
    def shape(key):
        pc = mapping[key]
        code = bytearray(m.rd(pc, EXTENTS[key] - key))
        operands = []
        masked = 0
        for ins in md.disasm(bytes(code), pc):
            for op in ins.operands:
                if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                    off = ins.disp_offset
                    ref = ins.address + ins.size + op.mem.disp
                    if ins.mnemonic == "lea":
                        check(m.rd(ref, 10) == b"upcast_ref", "RTTI")
                    else:
                        operands.append(m.rq(ref))
                elif op.type == X86_OP_IMM and ins.mnemonic == "call":
                    off = ins.imm_offset
                    operands.append(op.imm)
                else:
                    continue
                start = ins.address - pc + off
                check(ins.size == off + 4, "non-rel32")
                code[start : start + 4] = bytes(4)
                masked += 4
        check(masked == 32 and ins.address + ins.size == pc + len(code), "drop extent")
        check(len(operands) == 7 and operands[3] == operands[4], ("calls", operands))
        return bytes(code), operands[:4]

    pair, engine = shape(PAIR)
    value, other = shape(VALUE)
    check(engine == other, "value and pair callees")
    if original:
        check(engine == [0x89B090, 0x4060F0, 0x8AEA80, 0x524850], engine)
    else:
        check(
            engine[0] == m.pick("::InstanceId>::lookup_validity")
            and engine[2] == m.pick("::Node>::queue_free"),
            engine,
        )
    print("insert, pair, value", *(hex(mapping[k]) for k in (INSERT, PAIR, VALUE)))
    return (pair, value), engine, mapping


def trials(m, engine, mapping):
    valid, rtti, free, _ = engine

    def engine_call(uc, pc, *_):
        arg = uc.reg_read(DI)
        check(m.rq(pcm) == refs, "PCM decremented before engine returned")
        check(arg == (instance if pc == valid else obj + 16), "handle")
        if pc == rtti:
            check(
                uc.reg_read(DX) == 10 and m.rd(uc.reg_read(SI), 10) == b"upcast_ref",
                "RTTI argument",
            )
        events.append({valid: "valid", rtti: "check", free: "free"}[pc])

    def dec(uc, access, address, width, value, *_):
        if address == pcm:
            check(width == 8 and value == refs - 1, "decrement")
            events.append("pcm")

    for pc in (valid, rtti, free):
        m.uc.hook_add(UC_HOOK_CODE, engine_call, begin=pc, end=pc)
        m.hooks[pc] = lambda _: int(alive)
        m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)

    pcm = m.alloc(40)
    samples = m.alloc(14)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, dec, begin=pcm, end=pcm + 7)
    for key in (PAIR, VALUE):
        base = m.alloc(48)
        obj = base + (8 if key == PAIR else 0)
        for refs in (1, 2):
            for instance, alive in ((0, False), (1101, False), (1101, True)):
                events = []
                m.wr(base, struct.pack("<Q", 210))
                m.wr(obj, struct.pack("<QQQQQ", pcm, 0, 1001, instance, 0))
                m.wr(pcm, struct.pack("<5Q", refs, 1, 7, samples, 7))
                m.blocks = {pcm: (40, 8), samples: (14, 2)}
                m.frees.clear()
                m.invoke(mapping[key], base)
                expected = (
                    ["valid", "check", "free"]
                    if alive
                    else ["valid"]
                    if instance
                    else []
                ) + ["pcm"]
                check(events == expected, (events, expected))
                check(m.frees == ([samples, pcm] if refs == 1 else []), m.frees)
                check(m.rq(pcm) == refs - 1, "PCM final count")
    print("pair and value, live / dead / absent, final / shared PCM: 12/12")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    _, expected = reference(ghidra_starts(), args.negative)
    macs()
    if not args.player:
        print("SKIP optional Linux player comparison (no --player)")
    for path in args.player:
        m = Machine(path)
        normalized, engine, mapping = shapes(m, False, args.negative)
        check(expected == normalized, "drop shapes do not match after masking rel32")
        print("129 + 125 bytes matched after masking call and RIP-relative operands")
        trials(m, engine, mapping)


if __name__ == "__main__":
    main()
