#!/usr/bin/env python3
"""Static check of three Rc borrows in independently named campaign-button bodies."""

import argparse
from struct import unpack
import capstone as cs

from level_key_sites import ACTIONS, eq
from macos_history import load
from macos_machine import MachMachine
from turn_type_history import Historical, OLD, named
from windows_machine import WindowsMachine
from windows_pe_check import DEFAULT_DLL, ORIGINAL_SHA256

ROOT = "graphwarrust::graphwar_root_node::GraphwarRootNode"
BACK = "graphwarrust::graphwar_backend::GraphwarBackend"
PROC = f"<{ROOT} as godot_core::gen::classes::node::re_export::INode>::process"
SOURCE = b"src/graphwar_root_node.rs"


def machines():
    for v, mm in load()[0].items():
        for arch, img in mm.items():

            def find(owner, name):
                return img.one(f"<{owner}>::{name}")

            entry = find(ROOT, "process_button_pressed")
            proc = img.one(PROC)
            yield (
                v,
                arch,
                MachMachine(img),
                entry,
                len(img.span(entry)),
                proc,
                len(img.span(proc)),
                [find(BACK, n) for n in ACTIONS],
            )
    for v, old in (("early", True), ("2.0.60", False)):
        rows = named(
            DEFAULT_DLL.with_name("graphwarrust-early2026.dll") if old else DEFAULT_DLL,
            OLD if old else ORIGINAL_SHA256,
        )
        m = Historical() if old else WindowsMachine()

        def find(owner, name):
            (pc,) = [p for p, s in rows if s.split("::h")[0] == f"{owner}::{name}"]
            eq(m.method(owner.split("::")[1:], name, pc - m.pe.image_base), pc)
            return pc

        e = find(ROOT, "process_button_pressed")
        (proc,) = [p for p, s in rows if s == PROC]
        yield (
            v,
            "windows",
            m,
            e,
            min(p for p in m.text if p > e) - e,
            proc,
            min(p for p in m.text if p > proc) - proc,
            [find(BACK, n) for n in ACTIONS],
        )


def sample(v, platform, m, e, size, proc, psize, targets, *, negative):
    arm = platform == "arm64"
    win = platform == "windows"
    d = cs.Cs(cs.CS_ARCH_ARM64, 0) if arm else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    d.detail = True
    code = list(d.disasm(m.rd(e, size), e))
    calls = [
        (j, i.operands[0].imm)
        for j, i in enumerate(code)
        if i.mnemonic in ("bl", "call")
        and i.operands[0].type == cs.CS_OP_IMM
        and i.operands[0].imm in targets
    ]

    def fmt(i):
        return i.mnemonic + " " + i.op_str

    def decode(pc):
        return list(d.disasm(m.rd(pc, 20), pc))

    k = next(j for j, t in calls if t == targets[2])
    idx = [j for j, t in calls if j <= k]
    eq([code[j].operands[0].imm for j in idx], targets)

    caller = list(d.disasm(m.rd(proc, psize), proc))
    edge = [
        i.address
        for i in caller
        if i.mnemonic in ("bl", "call")
        and i.operands[0].type == cs.CS_OP_IMM
        and i.operands[0].imm == e
    ]

    eq(len(edge), 1)
    eq([t for _, t in calls], targets + targets[:2])
    start, rc, key = {
        "early": (159, 0x15E8, 0x90),
        "2.0.53": (190, 0x1638, 0xA8),
        "2.0.54": (190, 0x1638, 0xA8),
        "2.0.57": (214, 0x1668, 0xB8),
        "2.0.60": (225, 0x1668, 0xB8),
    }[v]
    out = []
    rejected = 0

    def check_location(phase, ref):
        addr, n, line, c = unpack("<QQII", m.rd(ref, 24))
        eq(n, len(SOURCE))
        eq(m.rd(addr, n), SOURCE)
        eq((line, c), (start + (0, 1, 3)[phase], 34))
        return line

    for phase, j in enumerate(idx):
        port = phase == 0 and v == "2.0.60"
        base = (
            j
            - (6 if arm else 5)
            - (2 if port else 0)
            - ((1 if arm else 2) if phase == 2 else 0)
        )
        body = [fmt(i) for i in code[base:j]]
        branch = code[base + 2]
        pc = branch.operands[-1].imm
        dst = decode(pc)
        if arm:
            prefix = [
                f"ldr x21, [x19, #{rc:#x}]",
                "ldr x8, [x21, #0x10]",
                f"cbnz x8, #{pc:#x}",
                "mov x8, #-1",
                "str x8, [x21, #0x10]",
            ]
            if port:
                prefix += ["ldrh w2, [x19, #0x16fa]", "ldrh w1, [x19, #0x16f8]"]
            if phase == 2:
                prefix += [f"ldp x1, x2, [x19, #{key:#x}]"]
            prefix += ["add x0, x21, #0x18"]
            release = ["ldr x8, [x21, #0x10]", "add x8, x8, #1", "str x8, [x21, #0x10]"]
            page, low = dst[0].operands[1].imm, dst[1].operands[2].imm
            eq(
                [fmt(i) for i in dst[:2]],
                [f"adrp x0, #{page:#x}", f"add x0, x0, #{low:#x}"],
            )
            ref = page + low
            eq(dst[2].mnemonic, "bl")
            panic = dst[2].operands[0].imm
        else:
            root = "rsi" if win else "r13"
            reg, count1, count2 = ("rcx", "rdx", "r8") if win else ("rdi", "rsi", "rdx")
            prefix = [
                f"mov rbx, qword ptr [{root} + {rc:#x}]",
                "cmp qword ptr [rbx + 0x10], 0",
                f"jne {pc:#x}",
                "mov qword ptr [rbx + 0x10], 0xffffffffffffffff",
                f"lea {reg}, [rbx + 0x18]",
            ]
            if port:
                prefix += (
                    [
                        "movzx edx, word ptr [rsi + 0x16f8]",
                        "movzx r8d, word ptr [rsi + 0x16fa]",
                    ]
                    if win
                    else [
                        "movzx edx, word ptr [r13 + 0x16fa]",
                        "mov esi, dword ptr [r13 + 0x16f8]",
                    ]
                )
            if phase == 2:
                prefix += [
                    f"mov {count1}, qword ptr [{root} + {key:#x}]",
                    f"mov {count2}, qword ptr [{root} + {key + 8:#x}]",
                ]
            release = ["inc qword ptr [rbx + 0x10]"]
            first = dst[0]
            eq(
                (
                    first.mnemonic,
                    first.reg_name(first.operands[0].reg),
                    first.reg_name(first.operands[1].mem.base),
                    dst[1].mnemonic,
                ),
                ("lea", reg, "rip", "call"),
            )
            ref = first.address + first.size + first.operands[1].mem.disp
            panic = dst[1].operands[0].imm
        eq(prefix, body)
        if phase:
            eq(base, idx[phase - 1] + len(release) + 1)
        after = code[j + 1 :]
        if phase == 2 and not win:
            eq(after[0].mnemonic, "b" if arm else "jmp")
            after = decode(after[0].operands[0].imm)
        eq([fmt(i) for i in after[: len(release)]], release)
        line = check_location(phase, ref)
        if negative:
            try:
                check_location((phase + 1) % 3, ref)
            except AssertionError:
                rejected += 1
            else:
                raise AssertionError("rotated source assignment accepted")
        out.append((code[base].address, code[j].address, pc, ref, panic, line))
    eq(len({p for _, _, _, _, p, _ in out}), 1)
    if negative:
        eq(rejected, 3)
    print(
        v,
        platform,
        "rejections",
        rejected,
        "process->button",
        hex(edge[0]),
        hex(e),
        "slot",
        hex(rc),
        "key",
        hex(key),
        "load/call/fail/location/panic/line",
        *["/".join([*map(hex, rest), str(line) + ":34"]) for *rest, line in out],
    )
    if v == "early":
        pc = m.method(
            ("graphwar_root_node", "GraphwarRootNode"), "get_graphwar_backend", 0x174230
        )
        for tag in (0, 1, (1 << 64) - 1):
            root, cell = m.alloc(0x1800), m.alloc(0x400)
            m.wq(root + rc, cell)
            m.wq(cell, 8)
            m.wq(cell + 8, 2)
            m.wq(cell + 16, tag)
            for n in (9, 10):
                eq(m.invoke(pc, root)[0], cell)
                eq(
                    (m.rq(root + rc), m.rq(cell), m.rq(cell + 8), m.rq(cell + 16)),
                    (cell, n, 2, tag),
                )
        print(
            "early Windows",
            hex(pc),
            "get_graphwar_backend 6 calls returned the same Rc; count 8 -> 9 -> 10",
        )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    opt = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    seen = set()
    for tup in machines():
        sample(*tup, negative=opt.negative)
        seen.add(tup[:2])
    eq(len(seen), 10)
