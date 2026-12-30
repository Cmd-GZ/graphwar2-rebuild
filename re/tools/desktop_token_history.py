"""Measure recursive and folding calls in the supplied desktop releases.

Enter the original evaluator in Unicorn. Determine sites independently from
the decoded caller, keeping tail transfers distinct from calls. The synthetic
stack's return address is never a game address.
"""

import argparse
from bisect import bisect_right
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re
from struct import pack, unpack_from

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64, CS_OP_IMM

import token_dispatch as td
import parser_boundaries as pb
from addr_probe import Ctx
from desktop_history import releases, release_path, RUST
from macos_machine import load_segments
from macos_symbols import CPU, fat_slices, function_starts
from naming_android import Elf64
from win_names import PE

TOKEN, RECURSE, FOLD = KEYS = pb.METHODS[1:4]
LEDGER = Path(__file__).resolve().parents[1] / "fixtures" / "desktop_token_history.tsv"
LEGACY = "12graphwarrust13math_function12MathFunction"
V0 = r"_RNvMNtCs[0-9a-zA-Z]+_12graphwarrust13math_functionNtB2_12MathFunction"
SYMBOLS = {
    key: re.compile(rf"(?:_ZN{LEGACY}{len(key)}{key}17h[0-9a-f]{{16}}E(?:\.llvm\.\d+)?|{V0}{len(key)}{key})")
    for key in KEYS
}


def require(ok, what):
    if not ok:
        raise ValueError(what)


def named(symbols):
    points = {}
    for name, pc in symbols:
        if "MathFunction" not in name:
            continue
        for key, pattern in SYMBOLS.items():
            if pattern.fullmatch(name):
                require(key not in points, f"duplicate {key}")
                points[key] = pc
    require(points.keys() == set(KEYS) and len(set(points.values())) == 3, "ambiguous method names")
    return points


def decode(data, pc, *, arm=False):
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    ops = list(md.disasm(data, pc))
    require(ops and sum(i.size for i in ops) == len(data), f"partial method at {pc:#x}")
    return ops


def direct(ops, dest, mnemonics):
    return [i for i in ops if i.mnemonic in mnemonics
            and i.operands[0].type == CS_OP_IMM and i.operands[0].imm == dest]


def pe_image(path, data):
    pe = PE(path)
    require(pe.machine == 0x8664 and pe.data == data, "unexpected PE")
    text = pe.sec(".text")
    base = pe.image_base
    points = named((name, base + text["vaddr"] + offset)
                   for name, offset, section, *_ in pe.symbols() if section == text["idx"])
    ends = dict(pe.pdata_funcs())
    bodies = {k: decode(pe.read(a, ends[a-base] - (a-base)), a) for k, a in points.items()}
    return points, bodies, lambda: pb.pe_machine(pe)


def infer_roles(edges):
    # All three contain a 184:24 failure path. Only the folder directly calls the token helper.
    tok, = [p for p, dests in edges.items() if not dests.count(p)]
    rec, = [p for p, dests in edges.items() if dests.count(p) == 3 and dests.count(tok) == 0]
    fold, = [p for p, dests in edges.items() if dests.count(p) == 3 and dests.count(tok) == 1]
    require(len(edges) == 3 and len({tok, rec, fold}) == 3, "ambiguous call graph")
    return {TOKEN: tok, RECURSE: rec, FOLD: fold}


def from_location(ctx, elf, body):
    location, = [slot for slot, target in ctx.rel.items()
                 if ctx.read(target, len(pb.FILE)) == pb.FILE
                 and ctx.read(slot + 8, 16) == pack("<QII", len(pb.FILE), 184, 24)]
    text = elf.sec(".text")
    base = text["addr"]
    code = elf.read(base, text["size"])
    edges = {}
    # Identify candidate RIP-relative loads, then check on instruction boundaries.
    for match in re.finditer(rb"(?=[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d])", code):
        pos = match.start()
        pc = base + pos
        if pc + 7 + unpack_from("<i", code, pos + 3)[0] != location:
            continue
        owner = ctx.owner(pc)
        if owner is None:
            continue
        ops = body(owner)
        if any(i.address == pc and i.mnemonic == "lea" and i.size == 7 for i in ops):
            edges[owner] = [i.operands[0].imm for i in ops if i.mnemonic == "call"
                            and i.operands[0].type == CS_OP_IMM]
    return infer_roles(edges)


def elf_image(path, data):
    ctx, elf = Ctx(path), Elf64(path)
    require(elf.em == 62 and elf.data == ctx.elf.data == data, "unexpected ELF")
    frames = dict(ctx.fde_ranges)

    def body(pc):
        return decode(ctx.read(pc, frames[pc]), pc)

    table = elf.symtab()
    if table:
        points = named((s["name"], s["value"]) for s in table if s["type"] == 2)
    else:
        points = from_location(ctx, elf, body)
    bodies = {k: body(a) for k, a in points.items()}

    def machine():
        u = pb.machine(False)
        size = max(s["addr"] + s["size"] for s in elf.secs if s["flags"] & 2)
        require(0 < size < 0x8000000, "ELF virtual size")
        mapped = bytearray((size + 4095) & -4096)
        for s in elf.mapped:
            start, count, offset = s["addr"], s["size"], s["offset"]
            mapped[start:start+count] = data[offset:offset+count]
        for slot, addr in ctx.rel.items():
            require(0 <= slot <= size - 8, "relocation outside image")
            mapped[slot:slot+8] = pack("<Q", addr)
        u.mem_map(0, len(mapped))
        u.mem_write(0, bytes(mapped))
        return u

    return points, bodies, machine


def mac_intel(data, pc, end):
    # LC_FUNCTION_STARTS includes an inline jump table and possibly alignment.
    # The early recursive body only delegates and has no table of its own.
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    for i in md.disasm(data[pc:end], pc):
        if i.mnemonic != "lea" or "rip" not in i.op_str:
            continue
        table = i.address + i.size + i.disp
        require(pc < table < end, "table outside method")
        count, = [n for n in (12, 18) if 0 <= end - table - n * 4 < 16]
        body = decode(data[pc:table], pc)
        targets = {table + off for off in unpack_from(f"<{count}i", data, table)}
        require(targets <= {op.address for op in body}, "table entry outside instructions")
        padding = table + count * 4
        if padding < end:
            require(all(op.mnemonic == "nop" for op in decode(data[padding:end], padding)), "alignment")
        return body
    return decode(data[pc:end], pc)


def mac_image(arch, data):
    magic, cpu, _, typ, count, size = unpack_from("<6I", data)
    require((magic, cpu, typ) == (0xFEEDFACF, CPU[arch], 6), "unexpected dylib")
    tables, boundaries = [], []
    pos = 32
    for _ in range(count):
        cmd, width = unpack_from("<II", data, pos)
        if cmd == 2:
            tables.append(unpack_from("<4I", data, pos + 8))
        elif cmd == 0x26:
            off, n = unpack_from("<II", data, pos + 8)
            boundaries.append(list(function_starts(data[off:off+n])))
        elif cmd == 0x19 and data[pos+8:pos+15] == b"__TEXT\0":
            require(unpack_from("<3Q", data, pos+24)[::2] == (0, 0), "unexpected __TEXT")
        pos += width
    require(pos == 32 + size, "load commands")
    starts, = boundaries
    (off, count, strings, size), = tables
    symbols = []
    for j in range(count):
        index, kind, section, _, address = unpack_from("<IBBHQ", data, off + 16 * j)
        if kind & 0xee == 0x0e and section == 1:
            start = strings + index
            name = data[start:data.index(b"\0", start, strings+size)]
            if b"MathFunction" in name:
                symbols.append((name.decode("ascii").removeprefix("_"), address))
    points = named(symbols)
    arm = arch == "arm64"
    bodies = {}
    for key, pc in points.items():
        require(pc in starts, ("no Mach function start", key, pc))
        end = starts[bisect_right(starts, pc)]
        bodies[key] = decode(data[pc:end], pc, arm=True) if arm else mac_intel(data, pc, end)

    def machine():
        u = pb.machine(arm)
        load_segments(u, data)
        return u

    return points, bodies, machine


def images(row):
    path = release_path(row, RUST)
    data = path.read_bytes()
    require(sha256(data).hexdigest() == row["rust_sha256"], row["build"])
    if row["os"] == "macos":
        parts = {"x86_64": data} if row["build"] == "m45" else fat_slices(data)
        for arch, buf in sorted(parts.items()):
            yield arch, mac_image(arch, buf)
    else:
        reader = {"linux": elf_image, "windows": pe_image}[row["os"]]
        yield "x86_64", reader(path, data)


def transfers(points, bodies, full, win, arm):
    call, jump = ("bl", "b") if arm else ("call", "jmp")
    self_calls = direct(bodies[RECURSE], points[RECURSE], {call})
    require(len(self_calls) == 3, "recursive calls")
    fold, = direct(bodies[FOLD], points[TOKEN], {call, jump})
    require(fold.mnemonic == call, "fold call")
    edges = direct(bodies[RECURSE], points[TOKEN], {call, jump})
    failures = ("recursive token transfers", [hex(i.address) for i in edges])
    require(len(edges) == int(full), failures)
    if not edges:
        return None, (), fold
    edge, = edges
    require(edge.mnemonic == (call if win else jump), failures)
    if win:
        return edge, (edge.address + edge.size,) * 5, fold
    # T returns to R's caller. Two binary nodes and three leaves take a
    # left or right edge twice each. The outer addition returns to the harness.
    left, right, _ = (i.address + i.size for i in self_calls)
    return edge, (left, right, left, right, td.END), fold


def exercise(tag, arch, image):
    points, bodies, machine = image
    full = tag[1:] in ("45", "46", "47", "48", "50")
    arm = arch == "arm64"
    win = tag.startswith("w")
    edge, expected, fold = transfers(points, bodies, full, win, arm)
    opts = dict(win=win, a64=arm, historical_full=full)
    ident = f"{tag}/{arch}"
    pb.execute(ident, machine(), points, **opts)
    raw, rec, unary, binary = td.execute(ident, machine(), points, **opts)
    require(tuple(int(pc, 16) for _, _, pc in rec) == expected, (ident, "recursive returns"))
    require([int(pc, 16) for _, _, pc in binary] == [fold.address + fold.size] * 4, "binary returns")
    require(not unary, (ident, "unary returns"))
    # A control must fail at the ABI check itself, not during emulation.
    try:
        td.execute(ident, machine(), points, win=win, a64=arm, historical_full=not full)
    except AssertionError as exc:
        require(exc.args == ((ident, list(raw)),), (ident, "wrong control failure", exc))
    else:
        raise ValueError(f"{ident}: accepted the opposite argument layout")
    numbers = ",".join(f"{td.num(x):g}" for x in raw)
    sites = (edge.mnemonic, hex(edge.address)) if edge else ("-", "-")
    return [tag, arch, *(hex(points[k]) for k in KEYS), *sites, hex(fold.address), numbers,
            *map(str, (len(rec), len(unary), len(binary)))]


def check():
    lines = ["\t".join(("build", "arch", *KEYS, "recursive_transfer", "recursive_site", "fold_site",
                        "x_y_dy_add_sub", "recursive_visits", "unary_visits", "binary_visits"))]
    population = Counter()
    for tag, row in releases().items():
        for arch, image in images(row):
            fields = exercise(tag, arch, image)
            lines.append("\t".join(fields))
            population[row["os"], arch, fields[5]] += 1
    require(population == {
        ("windows", "x86_64", "call"): 4, ("windows", "x86_64", "-"): 6,
        ("linux", "x86_64", "jmp"): 5, ("linux", "x86_64", "-"): 6,
        ("macos", "x86_64", "jmp"): 4, ("macos", "x86_64", "-"): 6,
        ("macos", "arm64", "b"): 3, ("macos", "arm64", "-"): 6,
    }, population)
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--write", action="store_true")
    args = parser.parse_args()
    result = check()
    if args.write:
        LEDGER.write_text(result, encoding="ascii", newline="\n")
    else:
        require(result == LEDGER.read_text(encoding="ascii"), "desktop token history differs")
    print("Desktop evaluator: 31 builds, 40 slices, 16 full and 24 reduced token entries, 40 controls rejected")
