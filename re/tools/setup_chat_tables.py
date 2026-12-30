#!/usr/bin/env python3
"""Check selected setup chat redraw paths in Windows x64 and Android arm64.

Read caller instructions, not user chat. Never load a library into a process.
Use --previous-* only for long-borrow players. --win and --android expect
per-row loans. All coordinates are Windows RVAs or Android ELF virtual addresses.
"""

import argparse
import re
from pathlib import Path
from struct import iter_unpack, unpack
import subprocess

from android_entity_sites import REF, Static, eq, imm, address, SHARED
from linux_history_contracts import CS, relative
from windows_pe_check import DEFAULT_DLL, load_dll
from setup_row_players import PROCESS


def process(path, arm, original):
    if arm:
        image = Static(path, original)
        names = image.names
        c = image.body(PROCESS)
        rows = [
            (p, f"{op} {arg}".strip(), names.get(imm(arg), "") if op == "bl" else "")
            for p, (op, arg) in c.items()
        ]
    else:
        image = load_dll(path, original)
        names = {}
        aliases = set()
        for line in subprocess.check_output(
            ["nm", "-C", "--defined-only", path], text=True
        ).splitlines():
            a = line.split(None, 2)
            if len(a) == 3 and a[1] in ("T", "t"):
                pc = int(a[0], 16) - image.image_base
                names[pc] = a[2]
                if original and pc == 0x11CA70:
                    aliases.add(a[2])
        if original:
            eq(
                aliases,
                {
                    "graphwarrust::graphwar_player_manager::GraphwarPlayerManager::get_players_from_connection",
                    "graphwarrust::graphwar_soldier_manager::GraphwarSoldierManager::get_soldiers_from_owner",
                },
                "collector aliases",
            )
        [start] = [p for p, name in names.items() if name.endswith(PROCESS)]
        ends = {a: b for a, b, _ in iter_unpack("<III", image.read(*image.data_dirs[3]))}
        c = {op.address: op for op in CS.disasm(image.read(start, ends[start] - start), start)}
        last = c[max(c)]
        eq(last.address + last.size, ends[start], ".pdata")
        rows = [
            (
                p,
                f"{op.mnemonic} {op.op_str}".strip(),
                names.get(relative(op), "") if op.mnemonic == "call" else "",
            )
            for p, op in c.items()
        ]
    [name] = [s for s in names.values() if s.endswith(PROCESS)]
    eq(("graphwarrust" if original else "gw2_rebuild") + PROCESS in name, True, "process")
    return image, c, rows


def target(op):
    return int(op.rsplit(" ", 1)[-1].lstrip("#"), 0)


def locations(image, c, rows, arm):
    by_pc = {p: (op, s) for p, op, s in rows}
    result = {}
    for p, op, _ in chat(rows):
        if not op.startswith(("b.hs ", "b.hi ", "jae ", "ja ")):
            continue
        q = target(op)
        if arm:
            if by_pc.get(q + 8, ("", ""))[1] != SHARED:
                continue
            addr = address(c, q, "x0")
            _, n, row, col = unpack("<QQII", image.rd(addr, 24))
            path = image.rd(image.rel[addr], n)
        else:
            if by_pc.get(q, ("", ""))[0].startswith("mov qword ptr [rsp"):
                q += c[q].size
            if by_pc.get(q + 7, ("", ""))[1] != SHARED:
                continue
            addr = relative(c[q])
            ptr, n, row, col = unpack("<QQII", image.read(addr, 24))
            path = image.read(ptr - image.image_base, n)
        if path == b"src/graphwar_setup_control.rs":
            result[p] = (row, col)
    return result


def chat(rows):
    [start] = [
        i for i, (_, _, name) in enumerate(rows) if "RichTextLabel" in name and "::clear" in name
    ]
    stop = next(i for i in range(start, len(rows)) if "::drop_slow" in rows[i][2])
    return rows[start:stop]


def branch(op):
    s = op.split()[0]
    return s.startswith(("j", "b.")) or s in ("b", "cbz", "cbnz", "tbz", "tbnz")


# Select a single message, one matching player, first probed key hits, no
# borrow failure, valid display, nonzero capacities. For the second route
# skip the name map. Conditional branches are indexed in path order.
def trace(rows, arm, previous, cached, original):
    if previous:
        take = {12, 21}
        # 12: one player, 21: color hit. The old ARM route explicitly
        # branches on Some after loading RGB.
        names = range(14, 19)
        if arm:
            take.add(22)
    else:
        take = {11, 20, 26 if original else 24}
        # 11: one player, 20: color hit. Exit after one row. Original
        # formatting contains two more guards before the loop latch.
        names = range(12, 18)
    # The first branch in names tests the cached Option. The final two
    # are the name key match and skipping the drop of an absent String.
    if cached:
        take.add(names.start)
        take = {n - (len(names) - 1 if n > names.stop - 1 else 0) for n in take}
    else:
        take.update([names.stop - 2, names.stop - 1])
    path = []
    conditions = []
    positions = {p: k for k, (p, _, _) in enumerate(rows)}
    i = 0
    seen = set()
    while i < len(rows):
        p, op, s = rows[i]
        if p in seen:
            raise ValueError(f"repeated block {p:#x}")
        seen.add(p)
        path.append(rows[i])
        i += 1
        if branch(op):
            always = op.startswith(("b ", "jmp "))
            if not always:
                conditions.append(op.split()[0])
            if always or len(conditions) in take:
                q = target(op)
                if q not in positions:
                    raise ValueError(f"exit {p:#x}")
                i = positions[q]
            elif (
                target(op) > rows[-1][0]
                and op.startswith(("b.ne ", "jne "))
                and path[-2][1].startswith(("str ", "dec "))
            ):
                break
    expected = (
        "b.hs cbz b.hs cbz b.hs cbz b.hs b.hs b.hs cbz cbz b.eq cbz b.ne cbz b.eq b.eq b.eq cbz b.eq b.eq b.ne cbz b.ne b.ne"
        if arm and previous
        else "jae je jae je jae je jae jae jae je je je je jne je je je je je je je je je jne jne"
        if previous
        else "b.hi cbz b.hs cbz b.hs cbz b.hs cbz b.hs cbz b.eq b.ne b.hs cbz b.eq b.eq b.eq cbz b.eq b.eq b.eq cbnz b.ls cbz cbz b.eq b.ne"
        if arm
        else "jae je jae je jae je jae je jae je je jne jae je je je je je je je je jne jbe je je je jne"
    ).split()
    if not previous and not original:
        if arm:
            expected[0] = "b.hs"
        del expected[21:23]
    if cached:
        del expected[names.start : names.stop - 1]
    eq(conditions, expected, "chat branches")
    return path


def memory(expr):
    m = re.fullmatch(r"\[(\w+)(?:,\s*#([-0-9a-fx]+)| ([+-]) ([0-9a-fx]+))?\]", expr)
    if not m:
        return None
    base, a, sign, b = m.groups()
    return (base, int(a or b or "0", 0) * (-1 if sign == "-" else 1))


def facts(path, arm):
    # Local value flow for three returned RefCells, their borrow counters
    # and the words of the Vec. Ignore unrelated Godot and SIMD data.
    out = []
    modules = iter("PNC")
    v = {}
    volatile = (
        ["x" + str(i) for i in range(19)]
        if arm
        else ["rax", "rcx", "rdx", "r8", "r9", "r10", "r11"]
    )
    rgb = []
    for i, (pc, line, sym) in enumerate(path):

        def emit(token):
            out.append((token, pc))

        op, _, args = line.partition(" ")
        args = args.replace("qword ptr ", "")
        dst, _, src = args.partition(", ")
        if op in ("bl", "call"):
            if (
                "::from_iter" in sym
                or "::get_soldiers_from_owner" in sym
                or "::get_players_from_connection" in sym
            ):
                base, offset = v["x8" if arm else "rcx"]
                eq(base in ("sp", "x29", "rsp"), True, "Vec result")
                for j, tag in enumerate(("cap", "ptr", "len")):
                    v[(base, offset + 8 * j)] = tag
                emit("Vec")
            elif "__rust_dealloc" in sym and any(
                insn in ("mov w2, #4", "mov r8d, 4") for _, insn, _ in path[i - 2 : i]
            ):
                ptr, size = ("x0", "x1") if arm else ("rcx", "rdx")
                eq((v.get(ptr), v.get(size)), ("ptr", "bytes"), "Vec deallocation")
                emit("free")
            elif "::hash_one" in sym:
                emit("hash")
            elif sym.endswith("::clone") and "String" in sym:
                emit("clone")
            elif "RichTextLabel" in sym and "check_rtti" not in sym:
                emit(sym.replace(">::", "::").split("RichTextLabel::")[-1].split("::")[0])
            for reg in volatile:
                v.pop(reg, None)
            if "::get_module" in sym:
                name = next(modules)
                v["x0" if arm else "rax"] = name
                emit("get" + name)
            continue

        if (arm and op in ("ldur", "ldr") and dst.startswith("b")) or (
            not arm and op == "movzx" and src.startswith(("byte ptr", "word ptr"))
        ):
            rgb.append((pc, src))
        # Probe each map length. The Windows original instead passes the
        # player table to a shared collector whose two symbols are aliases.
        if op in ("ldr", "mov", "cmp") and "0x48]" in args:
            m = memory(dst if op == "cmp" else src)
            if m and m[1] == 72 and v.get(m[0]) in ("P", "N", "C"):
                emit("map" + v[m[0]])
        if op == "lea" and dst == "rdx" and src.endswith("+ 0x18]"):
            m = memory(src)
            if m and v.get(m[0]) == "P":
                emit("mapP")
        if op in ("str", "stur"):
            dst, src = src, dst
        if op == "ldp" and dst.startswith("x"):
            second, addr = src.split(", ", 1)
            t = memory(addr)
            v[dst] = v.get(t)
            v[second] = v.get((t[0], t[1] + 8)) if t else None
            continue
        if op in ("ldr", "ldur", "mov", "str", "stur", "movabs", "dec", "inc"):
            d = memory(dst) or dst
            s = memory(src) or src
            val = v.get(s)
            if isinstance(s, tuple) and s[1] == 16 and v.get(s[0]) in ("C", "P", "N"):
                val = v[s[0]] + "#"
            if isinstance(d, tuple) and d[1] == 16 and v.get(d[0]) in ("C", "P", "N"):
                name = v[d[0]]
                if op == "dec":
                    val = name + "-"
                eq(val in (name + "+", name + "-"), True, f"borrow {pc:x} {val}")
                emit(val)
                continue
            if op in ("dec", "inc"):
                val = (
                    v[dst][0] + ("+" if op == "inc" else "-")
                    if v.get(dst) in ("C#", "P#", "N#")
                    else None
                )
            v[d] = val
        elif op == "lea":
            m = memory(src)
            if m and m[1] == 1 and v.get(m[0]) in ("C#", "P#", "N#"):
                v[dst] = v[m[0]][0] + "+"
            else:
                v[dst] = m
        elif op in ("sub", "add") and arm:
            a, b = src.split(", ", 1)
            val = None
            if b.startswith("#"):
                offset = int(b[1:], 0) * (-1 if op == "sub" else 1)
                if a in ("sp", "x29"):
                    val = (a, offset)
                if b == "#1" and v.get(a) in ("C#", "P#", "N#"):
                    val = v[a][0] + ("+" if op == "add" else "-")
            v[dst] = val
        elif op in ("shl", "lsl"):
            a = src.split(", ")[0] if arm else dst
            v[dst] = "bytes" if src.split(", ")[-1] in ("#2", "2") and v.get(a) == "cap" else None
        elif op in (
            "adrp",
            "xor",
            "and",
            "or",
            "movzx",
            "movsxd",
            "imul",
            "add",
            "sub",
            "eor",
            "mul",
        ):
            v.pop(dst, None)
    return out, rgb


DISPLAY = "push_font_size push_outline_size push_outline_color push_color append_text pop push_color append_text append_text pop pop pop pop"


def verify(path, arm, previous, cached, sites, original):
    events, rgb = facts(path, arm)
    names = "mapN hash clone " if previous else "N+ mapN hash clone N- "
    if arm and not original and not previous:
        # In the two AArch64 player images, the length load follows the
        # successful guard, but precedes the borrow store. There is no call.
        names = "mapN N+ hash clone N- "
    if cached:
        names = ""
    order = "clear getP getN getC "
    order += "P+ N+ C+ mapP Vec free " if previous else "C+ P+ mapP Vec P- "
    order += names + "mapC hash " + DISPLAY
    order += " C- N- P-" if previous else " free C-"
    eq([n for n, _ in events], order.split(), "borrow/call path")
    ix = {p: i for i, (p, _, _) in enumerate(path)}
    mo = {n: ix[p] for n, p in events}
    for role, pc in sites.items():
        if cached and role == "N" and not previous:
            eq(pc in ix, False, "no name borrow")
            continue
        if pc not in ix:
            raise ValueError(f"missing {role} borrow branch")
        eq(0 < mo[role + "+"] - ix[pc] <= 6, True, "borrow follows guard")
    if not cached and arm and not previous:
        guard = ix[sites["N"]]
        a, b = sorted((mo["mapN"], mo["N+"]))
        eq(guard < a < b, True, "name guard before count and store")
        eq(
            any(branch(line) or line.startswith("bl") for _, line, _ in path[guard + 1 : b + 1]),
            False,
            "name interval",
        )
    # Both tables store the key eight bytes before the end of the
    # corresponding bucket. On the color hit, bytes -4..-2 carry RGB.
    eq(len(rgb), 3 if arm else 2, "color loads")
    where = [ix[p] for p, _ in rgb]
    start = "hash" if previous else "push_outline_color"
    stop = "push_font_size" if previous else "push_color"
    first_color = next(ix[p] for n, p in events if n == stop)
    eq(mo[start] < min(where) <= max(where) < first_color, True, "RGB window")
    hit = [line for _, line, _ in path[mo["hash"] : mo["push_font_size"]]]
    args = [expr for _, expr in rgb]
    if arm:
        key = [s for s in hit if re.fullmatch(r"ldur w\d+, \[x\d+, #-8\]", s)]
        eq(len(key), 1, "bucket key")
        base = key[0].split("[")[1].split(",")[0]
        if previous:
            expected = [f"[{base}, #{n}]" for n in (-4, -3, -2)]
        else:
            ptr = memreg(args[0])
            eq(f"sub {ptr}, {base}, #4" in hit, True, "color pointer")
            expected = [f"[{ptr}]", f"[{ptr}, #1]", f"[{ptr}, #2]"]
        eq(args, expected, "RGB offsets")
    elif previous:
        m = re.fullmatch(r"byte ptr \[(.+) - 4\]", args[0])
        if not m:
            raise ValueError("early color pointer")
        eq(args[1], f"word ptr [{m[1]} - 3]", "early GB")
    else:
        ptr = memreg(args[0].removeprefix("byte ptr "))
        eq(args, [f"byte ptr [{ptr}]", f"word ptr [{ptr} + 1]"], "RGB offsets")
        eq(
            any("dword ptr [" + ptr + " - 8]" in op and op.startswith("cmp ") for op in hit),
            True,
            "bucket key",
        )
        eq(f"add {ptr}, -4" in hit, True, "color pointer")
    return events, [p for p, _ in rgb]


def memreg(expr):
    m = memory(expr)
    if not m or m[1]:
        raise ValueError("RGB base")
    return m[0]


def controls(path, arm, previous, sites, events, rgb, original):
    def reject(fn, label):
        try:
            fn()
        except ValueError:
            return
        raise AssertionError("accepted " + label)

    def change(p):
        return [(a, "nop", "") if a == p else (a, op, n) for a, op, n in path]

    for n in ("C-", "N-", "P-", "free"):
        p = dict(events)[n]
        reject(lambda: verify(change(p), arm, previous, False, sites, original), n)
    reject(
        lambda: verify(change(dict(events)["mapN"]), arm, previous, False, sites, original),
        "name count",
    )
    reject(lambda: verify(change(rgb[-1]), arm, previous, False, sites, original), "RGB")
    reject(lambda: verify(path, arm, not previous, False, sites, original), "role")
    reject(lambda: verify(path, arm, previous, True, sites, original), "cache")


def inspect(path, arm, previous, original, negative):
    img, code, rows = process(path, arm, original)
    locations_in_chat = locations(img, code, rows, arm)
    eq(len(locations_in_chat), 3, "source sites")
    if original:
        eq(list(locations_in_chat.values()), [(527, 51), (532, 53), (536, 50)], "source")
    sites = dict(zip("PNC" if previous else "CPN", locations_in_chat))
    print(
        "Android" if arm else "Windows",
        "original" if original else "previous" if previous else "player",
        *(
            f"{k}@{pc:x}={row}:{col}"
            for k, (pc, (row, col)) in zip(sites, locations_in_chat.items())
        ),
    )
    if arm and not original:
        getters = [s for _, _, s in chat(rows) if "::get_module" in s]
        for name, sym in zip(("Player", "Name", "Color"), getters, strict=True):
            eq(sym.endswith(f"::Graphwar{name}Manager>"), True, "manager name")
    for cached in [False, True]:
        p = trace(chat(rows), arm, previous, cached, original)
        if original and not arm:
            eq(any(line == "call 0x11ca70" for _, line, _ in p), True, "collector call")
        fmt = [
            (pc, s)
            for pc, _, s in p
            if "core::fmt::Display>::fmt" in s or s.endswith("::format_inner")
        ]
        eq(len(fmt), 1, "format call")
        eq(fmt[0][1].endswith("::format_inner"), not original, "format boundary")
        events, rgb = verify(p, arm, previous, cached, sites, original)
        keep = {
            "mapN",
            "mapC",
            "mapP",
            "free",
            "Vec",
            "push_color",
            "push_outline_color",
            "pop",
            "push_font_size",
        }
        print(
            "cached" if cached else "uncached",
            f"fmt@{fmt[0][0]:x}",
            *(f"{t}@{a:x}" for t, a in events if t in keep or t.endswith(("+", "-"))),
            "RGB",
            *(f"{a:x}" for a in rgb),
        )
        if negative and not cached:
            controls(p, arm, previous, sites, events, rgb, original)
            print("rejected 8 negative controls")


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--negative", action="store_true")
    for name in ("win", "android", "previous-win", "previous-android"):
        ap.add_argument("--" + name, type=Path, action="append", default=[])
    a = ap.parse_args()
    for arm, ref, previous, current in [
        (False, DEFAULT_DLL, a.previous_win, a.win),
        (True, REF, a.previous_android, a.android),
    ]:
        inspect(ref, arm, False, True, a.negative)
        for old in previous:
            inspect(old, arm, True, False, a.negative)
        for player in current:
            inspect(player, arm, False, False, a.negative)


if __name__ == "__main__":
    main()
