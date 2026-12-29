#!/usr/bin/env python3
"""Static SG-03 comparison for unstripped, optimized x86-64 Linux player libraries.

No library loading, process attachment, callbacks or signals. Keep the
masked code comparison separate from the registration and dispatch tests.
"""

import argparse
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from subprocess import check_output

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from capstone.x86 import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from v3_gap_b3_signal_handler import Elf64Image, REPO_ROOT

ORIGINAL = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
CS = Cs(CS_ARCH_X86, CS_MODE_64)
CS.detail = True
LENGTH = 155
# v3_gap_b3_signal_handler.tsv and the two inline printing templates.
TARGETS = {
    0x13: 0x92E2C0,
    0x1F: 0x1A6299,
    0x2B: 0x906630,
    0x39: 0x8F8BC0,
    0x44: 0x90CF00,
    0x50: 0x1A2492,
    0x5C: 0x906630,
    0x6E: 0x50BCC0,
    0x79: 0x925623,
    0x84: 0x4DA680,
    0x89: 0x925623,
    0x8F: 0x9254AB,
    0x95: 0x925623,
}
TEMPLATES = {0x1F: b"Signal ", 0x50: b"Backtrace: "}
NAMES = {
    0x13: "<i32 as core::fmt::Display>::fmt",
    0x2B: "std::io::stdio::_print",
    0x39: "<std::backtrace::Backtrace>::force_capture",
    0x44: "<std::backtrace::Backtrace as core::fmt::Display>::fmt",
    0x79: "core::panicking::panic_cannot_unwind",
    0x8F: "core::panicking::panic_in_cleanup",
}


def need(ok, detail):
    if not ok:
        raise ValueError(detail)


def disasm(image, address, size):
    result = list(CS.disasm(image.read_va(address, size), address))
    need(sum(x.size for x in result) == size, f"incomplete disassembly at {address:#x}")
    return result


def ref(ins):
    for op in ins.operands:
        if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
            return ins.address + ins.size + ins.disp
    if ins.mnemonic == "call" and ins.operands[0].type == X86_OP_IMM:
        return ins.operands[0].imm
    return None


def normalized_body(image, reloc, address):
    data = bytearray(image.read_va(address, LENGTH))
    targets = {}
    for ins in disasm(image, address, LENGTH):
        target = ref(ins)
        if target is None:
            continue
        offset = ins.address - address
        targets[offset] = reloc.get(target, target)
        if ins.disp_size:
            index, size = ins.disp_offset, ins.disp_size
        else:
            index, size = ins.imm_offset, ins.imm_size
        need(size == 4, "unexpected displacement")
        data[offset + index : offset + index + size] = bytes(size)
    need(targets.keys() == TARGETS.keys(), "masked the wrong operands")
    for offset, text in TEMPLATES.items():
        template = bytes([len(text)]) + text + b"\xc0\x01\x0a\0"
        need(image.read_va(targets[offset], len(template)) == template, "print template")
    need(targets[0x2B] == targets[0x5C], "print calls")
    need(targets[0x79] == targets[0x89] == targets[0x95], "unwind calls")
    # Backtrace cleanup tests the enum, adjusts its address and shares the
    # normal path's inner destructor. Keep its short conditional branch intact.
    drop = targets[0x84]
    last = disasm(image, drop, 15)[-1]
    need(
        last.mnemonic == "jmp"
        and last.operands[0].type == X86_OP_IMM
        and last.operands[0].imm == targets[0x6E]
        and last.imm_size == 4,
        "cleanup jump",
    )
    return bytes(data), image.read_va(drop, 11), targets


def original():
    image = Elf64Image(REPO_ROOT / ".reference/game/libgraphwarrust.so")
    need(sha256(image.data).hexdigest() == ORIGINAL, "original SHA-256")
    rel, ext = image.parse_rela()
    need(rel[0x9BAC98] == 0x3C2530 and ext[0x9BA7C0] == "signal", "GOT controls")
    regs = disasm(image, 0x3A2E2B, 36)
    need([ref(i) for i in regs[:2]] == [0x4B9490, 0x9BA7C0], "original registration")
    need(
        [i.op_str for i in regs[2:]]
        == ["edi, 0xa", "rsi, rbx", "r14", "edi, 0xc", "rsi, rbx", "r14"],
        "original order",
    )
    need(
        rel[0x9BF800] == 0x90FCD0 and rel[0x9BA9C8] == 0x8F5CC0 and ext[0x9BE368] == "syscall",
        "write and lock slots",
    )
    for site, op, slot in [
        (0x906684, "call", 0x9BF800),
        (0x90FE13, "call", 0x9BA9C8),
        (0x8F8BFB, "lock cmpxchg", 0x9C3A10),
        (0x8F8D3B, "lea", 0x9C3A10),
        (0x8F8D42, "call", 0x9BA9C8),
        (0x8F5D12, "mov", 0x9BE368),
    ]:
        ins = next(CS.disasm(image.read_va(site, 15), site, count=1))
        need((ins.mnemonic, ref(ins)) == (op, slot), f"unexpected lock anchor {site:#x}")
    need(
        [i.mnemonic for i in regs] == ["lea", "mov", "mov", "mov", "call", "mov", "mov", "call"],
        "original registration opcodes",
    )
    mask, drop, actual = normalized_body(image, rel, 0x4B9490)
    need(actual == TARGETS, "original role addresses")
    print("Linux original", hex(0x4B9490), "masked bytes", len(mask), sha256(mask).hexdigest())
    return mask, drop


def symbols(path):
    names = defaultdict(set)
    functions = {}
    for line in check_output(
        ["nm", "-nCS", "--defined-only", str(path.resolve())], text=True, errors="replace"
    ).splitlines():
        cols = line.split(maxsplit=3)
        if len(cols) != 4 or len(cols[0]) != 16 or len(cols[1]) != 16:
            continue
        addr, size, _, name = cols
        start = int(addr, 16)
        names[start].add(name)
        functions[name] = start, int(size, 16)
    return names, functions


def roles(names, targets):
    for offset, expected in NAMES.items():
        need(expected in names[targets[offset]], f"target mismatch at +{offset:#x}")
    need(
        any(
            x.startswith("<std::sync::lazy_lock::LazyLock<")
            and x.endswith(" as core::ops::drop::Drop>::drop")
            for x in names[targets[0x6E]]
        ),
        "inner drop name",
    )
    need(
        any(
            x.startswith("core::ptr::drop_") and x.endswith("<std::backtrace::Backtrace>")
            for x in names[targets[0x84]]
        ),
        "backtrace drop name",
    )


def wiring(image, functions, ext, body, record):
    def ops(key):
        return disasm(image, *functions[key])

    def node(method):
        keys = [
            x
            for x in functions
            if "::GraphwarRootNode as " in x and x.endswith("::INode>::" + method)
        ]
        need(len(keys) == 1, f"root {method}")
        return ops(keys[0])

    prefix = "gw2_rebuild::linux_signals::"
    pending = functions[prefix + "PENDING"][0]
    install = functions[prefix + "install"][0]
    ready = node("ready")
    need(
        [i.address - ready[0].address for i in ready if i.mnemonic == "call" and ref(i) == install]
        == [0x1B],
        "ready registration",
    )
    setter = ops(prefix + "install")
    calls = [
        n
        for n, i in enumerate(setter)
        if i.mnemonic == "call" and ext.get(ref(i)) in ("sigaction", "signal")
    ]
    need(
        [ext[ref(setter[n])] for n in calls] == ["sigaction", "signal", "sigaction", "signal"],
        "registration calls",
    )
    for pos, sig in zip(calls[1::2], (10, 12), strict=True):
        addr, num = setter[pos - 2 : pos]
        need(
            addr.mnemonic == "lea"
            and addr.op_str.startswith("rsi, ")
            and ref(addr) == record
            and num.mnemonic == "mov"
            and num.op_str == f"edi, {sig:#x}",
            "callback pointer",
        )
    record_ops = ops(prefix + "record")
    need(
        [i.mnemonic for i in record_ops if ref(i) is not None] == ["mov", "lock cmpxchg"]
        and {ref(i) for i in record_ops if ref(i) is not None} == {pending},
        "record references",
    )
    need(not any(i.mnemonic == "call" for i in record_ops), "record call")
    process = node("process")
    track = [
        (i.mnemonic, ref(i), i.address - process[0].address)
        for i in process
        if ref(i) in (pending, body)
    ]
    need(
        [(op, target) for op, target, _ in track]
        == [("mov", pending), ("xchg", pending), ("call", body)],
        "deferred capture",
    )
    return track[-1][-1]


def compare(path, expected, seen, negative):
    image = Elf64Image(path)
    digest = sha256(image.data).hexdigest()
    need(
        image.machine == 62 and digest != ORIGINAL and digest not in seen,
        "need distinct player x86-64 Linux binaries",
    )
    seen.add(digest)
    rel, ext = image.parse_rela()
    names, funcs = symbols(path)
    name = "gw2_rebuild::backtracer::handle_interrupt"
    need(name in funcs and funcs[name][1] == LENGTH, "missing 155-byte handle_interrupt")
    body = funcs[name][0]
    record = funcs["gw2_rebuild::linux_signals::record"][0]
    mask, drop, targets = normalized_body(image, rel, body)
    need((mask, drop) == expected, "normalized bytes differ")
    roles(names, targets)
    offset = wiring(image, funcs, ext, body, record)
    print(
        digest, f"record={record:#x} body={body:#x} process+{offset:#x}", len(targets), "references"
    )
    if not negative:
        return
    controls = [
        lambda: roles(names, {**targets, 0x39: targets[0x2B]}),
        lambda: wiring(image, funcs, ext, body, body),
        lambda: wiring(image, funcs, ext, record, record),
        lambda: normalized_body(image, {**rel, targets[0x1F]: targets[0x50]}, body),
        lambda: normalized_body(image, {**rel, targets[0x6E]: targets[0x84]}, body),
    ]
    for n, exercise in enumerate(controls):
        try:
            exercise()
        except ValueError:
            continue
        raise ValueError(f"negative control {n} was accepted")
    print("rejected", len(controls), "negative controls")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--player", type=Path, required=True, action="append")
    args = parser.parse_args()
    expected = original()
    seen = set()
    for path in args.player:
        compare(path, expected, seen, args.negative)


if __name__ == "__main__":
    main()
