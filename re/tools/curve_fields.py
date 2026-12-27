#!/usr/bin/env python3
"""Check the active-tick load and packed-color argument at the Linux, Windows, Android and Apple drawer boundaries."""

import argparse
import hashlib
import re
import subprocess
from pathlib import Path

import entity_source_gap as g
from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from linux_oracle import SHA256
from linux_oracle import _require as check
from owner_drop_oracle import player_image


def chosen(n):
    if not ("graphwar_plane" in n or "function_drawer" in n):
        return
    n = re.sub("::h[0-9a-f]*$", "", n.replace("..", "::"))
    if "::GraphwarPlane as" in n and n.endswith(">::draw"):
        return "draw"
    if "function_drawer::FunctionDrawer" in n and n.endswith("::update_function"):
        return "update"


def filter_names(rows):
    out = {}
    for p, n in rows:
        token = chosen(n)
        if token:
            check(token not in out, n)
            out[token] = p
    check("draw" in out, out)
    return out


def refs():
    elf = g.LinuxElf(g.REF_DIR / "game/libgraphwarrust.so")
    check(hashlib.sha256(elf.data).hexdigest() == SHA256)
    yield (
        "linux",
        False,
        {"draw": 0x4B5DF0, "update": 0x498C70},
        lambda p: elf.rd(p, 0x1600),
    )
    so = g.Elf(g.find_so())
    check(hashlib.sha256(so.data).hexdigest() == g.ANDROID)
    rows = [
        (p, n, s) for n, p, s in so.symbols() if "function_drawer" in n or "graphwar_plane" in n
    ]
    sizes = {p: s for p, n, s in rows}
    yield (
        "android",
        True,
        filter_names((p, g.pretty(n)) for p, n, _ in rows),
        lambda p: so.read(p, sizes[p]),
    )
    for ver in g.WINDOWS:
        pe = g.PE(g.REF_DIR / "windows" / f"graphwarrust-{ver}.dll")
        check(hashlib.sha256(pe.data).hexdigest() == g.WINDOWS[ver])
        sec = pe.sec(".text")
        rows = (
            (p + sec["vaddr"] + pe.image_base, g.pretty(n))
            for n, p, i, *_ in pe.symbols()
            if i == sec["idx"] and ("function_drawer" in n or "graphwar_plane" in n)
        )
        sizes = {pe.image_base + p: q - p for p, q in pe.pdata_funcs()}
        yield "win-" + ver, False, filter_names(rows), lambda p: pe.read(p, sizes[p])
    for ver, arches in g.load()[0].items():
        for arch, m in arches.items():
            yield (
                ver + "-" + arch,
                m.arch == "arm64",
                filter_names((m.one(n), n) for n in m.names if chosen(n)),
                m.span,
            )


def player(path):
    names = {}
    sizes = {}
    for ln in subprocess.check_output(["nm", "-SnC", str(path)], text=True).splitlines():
        cols = ln.split(None, 3)
        if len(cols) != 4:
            continue
        token = chosen(cols[3])
        if token:
            check(token not in names, ln)
            names[token] = int(cols[0], 16)
            sizes[names[token]] = int(cols[1], 16)
    ce, _ = player_image(path)

    def rd(p):
        n = sizes[p]
        a, b, o, *_ = next(s for s in ce.segs if s[0] <= p and p + n <= s[1])
        return ce.data[p - a + o : p - a + o + n]

    return path.parent.name, False, names, rd


def report(tag, arm, names, read, original):
    dis = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)

    dis.detail = True

    def code(k):
        p = names[k]
        return list(dis.disasm(read(p), p))

    draw = code("draw")
    ops = [i.mnemonic + " " + i.op_str for i in draw]
    [conv] = [
        j
        for j, op in enumerate(ops)
        if op in ("ucvtf d0, w8", "cvtsi2sd xmm0, rax", "cvtsi2sd xmm0, rcx")
    ]
    if arm:
        [tick] = [
            k for k in range(conv - 3, conv) if re.fullmatch(r"ldur w8, \[x\d+, #-4\]", ops[k])
        ]
        check("fsub d0, d8, d0" in ops[conv + 1 : conv + 4], tag)
    else:
        if ops[conv].endswith("rcx"):
            move = re.fullmatch(r"mov ecx, (ebp|r14d)", ops[conv - 2])
            check(move, (tag, ops[conv - 2]))
            temp = move[1]
            [tick] = [
                k
                for k in range(conv - 10, conv - 2)
                if re.fullmatch(rf"mov {temp}, dword ptr \[r.+ - 4\]", ops[k])
            ]
            # Both carriers are nonvolatile across the color lookup.
            aliases = {
                "ebp": {"rbp", "ebp", "bp", "bpl"},
                "r14d": {"r14", "r14d", "r14w", "r14b"},
            }
            for ins in draw[tick + 1 : conv - 2]:
                writes = {ins.reg_name(r) for r in ins.regs_access()[1]}
                check(not writes & aliases[temp], (tag, ins.address, temp))
        else:
            tick = conv - 2
            check(re.fullmatch(r"mov eax, dword ptr \[r.+ - 4\]", ops[tick]), tag)
        check(ops[conv + 2] == "subsd xmm1, xmm0", tag)
    if "update" in names:
        [call] = [
            j
            for j, i in enumerate(draw)
            if i.mnemonic in ("call", "bl") and i.op_str.lstrip("#") == hex(names["update"])
        ]
        use = [i.mnemonic + " " + i.op_str for i in code("update")]
        near = ops[call - 21 : call]
        if arm:
            check(
                "orr w8, w10, w8, lsl #8" in near and "orr w5, w8, w9, lsl #16" in near,
                near,
            )
            channel = "w25" if "mov x25, x5" in use[:16] else "w5"
            check(
                {
                    f"and w8, {channel}, #0xff",
                    f"ubfx w8, {channel}, #8, #8",
                    f"ubfx w8, {channel}, #0x10, #8",
                }
                <= {re.sub(r"ubfx w(?:9|10),", "ubfx w8,", op) for op in use},
                tag,
            )
            pack = call - 21 + near.index("orr w5, w8, w9, lsl #16")
        elif tag.startswith("win-"):
            check(
                "shl edx, 8" in near and ("shl eax, 0x10" in near or "shl ecx, 0x10" in near),
                near,
            )
            pack = call - 21 + near.index("mov dword ptr [rsp + 0x28], eax")
            check(
                "mov r15d, dword ptr [rsp + 0x108]" in use
                or "mov eax, dword ptr [rsp + 0x118]" in use,
                tag,
            )
        else:
            if original:
                check("shl edx, 8" in near and "shl r9d, 0x10" in near, near)
                pack = call - 21 + near.index("or r9d, edx")
            else:
                pack = call - 21 + near.index("mov r9d, eax")
            check(
                any(i in use[:20] for i in ("mov ebx, r9d", "mov r14d, r9d"))
                or {"movzx eax, r9b", "movd xmm0, r9d", "shr r9d, 0x10"} <= set(use[:20]),
                tag,
            )
        check(conv < pack < call, tag)
        dest = f"{draw[call].address:#x} -> {names['update']:#x}"
    else:
        check(not original, tag)
        [pack] = [
            idx
            for idx, op in enumerate(ops)
            if op == "or r15, rax" and ops[idx - 1] == "shl r15d, 0x10"
        ]
        check("word ptr" in ops[pack - 3] and "byte ptr" in ops[pack - 2], tag)
        check(
            "shr eax, 0x10" in ops and "movzx eax, ch" in ops and "movzx eax, cl" in ops,
            tag,
        )
        dest = "inlined"
    print(
        tag,
        "tick",
        hex(draw[tick].address),
        hex(draw[conv].address),
        "rgb",
        hex(draw[pack].address),
        dest,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", action="append", default=[], type=Path)
    args = parser.parse_args()
    count = 0
    for row in refs():
        report(*row, True)
        count += 1
    check(count == 12, count)
    for p in args.player:
        report(*player(p), False)
