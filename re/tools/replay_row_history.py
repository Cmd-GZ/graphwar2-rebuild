"""Static replay browser comparison. Run at repo root with .reference/venv/bin/python -B."""

import hashlib
import re
import struct

from capstone import Cs, CS_ARCH_X86, CS_MODE_64

from desktop_history import releases, release_path, RUST
from loc_xrefs import Elf
from win_names import PE

MD = Cs(CS_ARCH_X86, CS_MODE_64)
LEA = re.compile(rb"[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]")
SCENE, FMT = b"res://replay_entry.tscn", b"%Y-%m-%d %H:%M:%S"
SRC = b"src/graphwar_replay_control.rs"
LOC = [
    (100, 76),
    (170, 124),
    (173, 127),
    (176, 133),
    (182, 141),
    (188, 133),
    (194, 133),
    (202, 133),
]
LOAD, UPDATE, CLICK = (
    "load_entry_info",
    "update_replay_list",
    "update_replay_list::closure",
)
ROOT = b"_ZN119_$LT$graphwarrust..graphwar_root_node..GraphwarRootNode$u20$as$u20$godot_core..gen..classes..node..re_export..INode$GT$7process"
CTRL = b"_ZN12graphwarrust23graphwar_replay_control27GraphwarReplayScreenControl"
READER = b"_ZN12graphwarrust22graphwar_replay_reader20GraphwarReplayReader"
NAMES = {
    CTRL + b"15load_entry_info": LOAD,
    CTRL + b"18update_replay_list": UPDATE,
    CTRL + b"18update_replay_list28_$u7b$$u7b$closure$u7d$$u7d$": CLICK,
    CTRL + b"7process": "process",
    ROOT: "root",
    READER + b"9load_game": "reader",
    READER + b"10load_games": "list",
}
EXPECTED = {
    ("l45", LOAD): 0x5A25C0,
    ("w45", LOAD): 0x1800EFF10,
    ("w47", LOAD): 0x180174560,
    ("w48", LOAD): 0x18012F730,
    ("w56", UPDATE): 0x18003D350,
    ("w57", UPDATE): 0x180129CA0,
}
ROOTS = {"l56": 0x3D4BB0, "l57": 0x513E30, "l60": 0x3A5760}


def need(ok, *details):
    if not ok:
        raise ValueError(details)


def pe_names(e):
    # Stream only long COFF .text symbols, including local static functions.
    sec, buf, strings, i = e.sec(".text"), e.data, e.ptrsym + e.nsym * 18, 0
    while i < e.nsym:
        pos = e.ptrsym + i * 18
        i += 1 + buf[pos + 17]
        zero, off, val, part = struct.unpack_from("<IIIh", buf, pos)
        p = strings + off
        if not zero and part == sec["idx"] and buf.startswith((CTRL, READER, ROOT), p):
            yield buf[p : buf.index(0, p)], e.image_base + sec["vaddr"] + val


def elf_names(e):
    if ".symtab" not in e.by:
        return
    sec = e.sec(".symtab")
    strings = e.secs[sec["link"]]["offset"]
    for pos in range(sec["offset"], sec["offset"] + sec["size"], 24):
        off, typ, _, part, val, _ = struct.unpack_from("<IBBHQQ", e.data, pos)
        p = strings + off
        if (
            typ & 15 == 2
            and part == e.sec(".text")["i"]
            and e.data.startswith((CTRL, READER), p)
        ):
            yield e.data[p : e.data.index(0, p)], val


def elf_ranges(e):
    h = e.sec(".eh_frame_hdr")
    off, base = h["offset"], h["addr"]
    need(e.data[off : off + 4] == b"\x01\x1b\x03\x3b", "FDE encoding")
    for i in range(e.u32(base + 8)):
        start, fde = struct.unpack_from("<ii", e.data, off + 12 + 8 * i)
        delta, length = struct.unpack("<iI", e.read(base + fde + 8, 8))
        need(fde + 8 + delta == start, "FDE start")
        yield base + start, base + start + length


def find_scene(e, ends):
    # Independent anchor for stripped Linux. Recheck on decoded instruction boundaries below.
    sec = e.sec(".text")
    p = e.off2va(e.data.index(SCENE))
    matches = []
    for m in LEA.finditer(e.data, sec["offset"], sec["offset"] + sec["size"]):
        pc = sec["addr"] + m.start() - sec["offset"]
        if pc + 7 + struct.unpack_from("<i", e.data, m.start() + 3)[0] == p:
            matches.extend(a for a, b in ends.items() if a <= pc < b)
    [a] = matches
    return a


def rip(ins):
    pc, size, _, args = ins
    m = re.search(r"rip ([+-]) (0x[\da-f]+)", args)
    return pc + size + int(m[1] + m[2], 16) if m else None


def calls(code):
    return [
        (pc, int(arg, 16))
        for pc, _, op, arg in code
        if op == "call" and arg.startswith("0x")
    ]


def targets(code, dest):
    return [pc for pc, t in calls(code) if t == dest]


def transfer(code, meta, separate, win):
    # Check all 88 bytes of the metadata transfer, including matching source and destination.
    if separate:
        idx = next(i for i, x in enumerate(code) if x[0] == separate)
        out, reg = ("rcx" if win else "rdi"), "rcx"
        [dest] = [
            int(m[1], 16)
            for _, _, op, arg in code[idx - 6 : idx]
            if op == "lea" and (m := re.fullmatch(out + r", \[rsp \+ (0x\w+)\]", arg))
        ]
        idx += 1
        off = 0
        start = (
            next(
                i
                for i, (_, _, op, arg) in enumerate(meta)
                if op == "mov" and arg == "qword ptr [rcx + 0x50], rax"
            )
            - 2
        )
        block = meta[start : start + 13]
    else:
        idx = next(
            i
            for i, (_, _, op, arg) in enumerate(code)
            if op == "cmp" and re.fullmatch(r"qword ptr \[rsp \+ 0x\w+\], 0", arg)
        )
        reg = "rsp"
        dest = off = int(code[idx][3].split(" + ")[1].split("]")[0], 16) - 64
        block = code[idx - 12 : idx]
    [src] = [
        int(m[1], 16) - 80
        for _, _, op, arg in meta
        if op == "mov"
        and (m := re.fullmatch(r"dword ptr \[rsp \+ (0x\w+)\], 0x1030000", arg))
    ]
    need(
        any(x[2:] == ("mov", f"dword ptr [rsp + {src + 72:#x}], 0") for x in meta),
        "initial tag",
    )
    regs, copies = {}, []
    for _, _, op, arg in block:
        need(op in ("mov", "movups", "movaps", "movdqu", "movdqa"), "copy opcode", op)
        dst, val = arg.split(", ")
        if m := re.fullmatch(r"(xmmword|qword) ptr \[rsp \+ (0x\w+)\]", val):
            regs[dst] = (int(m[2], 16) - src, m[1])
        elif m := re.fullmatch(r"(xmmword|qword) ptr \[(\w+)(?: \+ (0x\w+))?\]", dst):
            n = int(m[3] or "0", 16) - off
            need(m[2] == reg and regs[val] == (n, m[1]), "copy source", arg)
            copies.append((n, m[1]))
    need(
        sorted(copies) == [(n, "xmmword") for n in range(0, 80, 16)] + [(80, "qword")],
        "copy range",
    )
    need(
        code[idx][2:] == ("cmp", f"qword ptr [rsp + {dest + 64:#x}], 0")
        and code[idx + 1][2] == "je",
        "empty field test",
    )
    return block[0][0], code[idx][0]


def row_arguments(code, meta, separate, read_site, win):
    """Track both words of the filename and the address passed through to the reader."""
    k = next(i for i, x in enumerate(code) if x[0] == separate)
    r = next(i for i, x in enumerate(meta) if x[0] == read_site)
    fields = [x[2:] for x in code]
    before = [x[2:] for x in meta[:r]]
    if win:
        block = [
            ("lea", "r8, [rax + rcx*8]"),
            ("mov", "rdx, qword ptr [rax + rcx*8 + 8]"),
            ("mov", "r8, qword ptr [r8 + 0x10]"),
            ("lea", "rcx, [rsp + 0x150]"),
            ("mov", "qword ptr [rsp + 0x138], rdx"),
            ("mov", "r9, rbx"),
        ]
        save, passed, saved, dest = "rbx, rcx", "r14, r9", "r14", "rdx"
        copies = [("mov", "rdi, r8"), ("mov", "rbx, rdx")]
    else:
        block = [
            ("lea", "rdx, [rax + rdi*8]"),
            ("mov", "rsi, qword ptr [rax + rdi*8 + 8]"),
            ("mov", "rdx, qword ptr [rdx + 0x10]"),
            ("lea", "rdi, [rsp + 0x138]"),
            ("mov", "qword ptr [rsp + 0x120], rsi"),
            ("mov", "qword ptr [rsp + 0x80], r10"),
            ("mov", "rcx, r10"),
        ]
        save, passed, saved, dest = "r10, rdi", "r12, rcx", "r12", "rsi"
        copies = [("mov", "r14, rdx"), ("mov", "r15, rsi")]
    need(fields[k - len(block) : k] == block, "file pointer, length and output")
    i = fields.index(("mov", save))
    need(
        not any(
            args.startswith(save.split(",")[0] + ",") for _, args in fields[i + 1 : k]
        ),
        "reader base",
    )
    j = before.index(("mov", passed))
    need(
        before[j + 1 : j + 3] == copies and before[-1] == ("mov", f"{dest}, {saved}"),
        "reader forwarding",
    )
    need(
        not any(args.startswith(saved + ",") for _, args in before[j + 1 :]),
        "saved reader base",
    )


def inspect(row, contexts):
    win = row["os"] == "windows"
    version = int(row["project_version"][4:])
    tag = row["build"]
    path = release_path(row, RUST)
    e = PE(path) if win else Elf(path)
    need(hashlib.sha256(e.data).hexdigest() == row["rust_sha256"], tag, "file SHA-256")
    names = {}
    for raw, addr in pe_names(e) if win else elf_names(e):
        base = re.sub(rb"17h[a-f0-9]{16}E(?:\.llvm\.\d+)?$", b"", raw)
        if base in NAMES:
            key = NAMES[base]
            need(key not in names, tag, "duplicate symbol", key)
            if key == UPDATE:
                need(b".llvm." in raw, tag, "LLVM suffix")
            names[key] = addr
    named = win or ".symtab" in e.by
    need(named == (win or version <= 50), tag, "symbol table")
    need(
        not named or {"process", "reader", "list", CLICK} <= names.keys(),
        tag,
        "positive symbols",
    )
    for key in (LOAD, UPDATE):
        need(names.get(key) == EXPECTED.get((tag, key)), tag, key)
    ends = (
        {e.image_base + a: e.image_base + b for a, b in e.pdata_funcs()}
        if win
        else dict(elf_ranges(e))
    )
    rel = {} if win else e.relative_relocs()

    def ptr(p):
        return e.u64(p) if win else rel.get(p)

    def body(a):
        result = list(MD.disasm_lite(e.read(a, ends[a] - a), a))
        need(result[-1][0] + result[-1][1] == ends[a], tag, "incomplete decode", hex(a))
        return result

    if tag == "l60":
        got = rip(next(MD.disasm_lite(e.read(0x3C30C1, 6), 0x3C30C1)))
        need(got == 0x9BAC98 and ptr(got) == 0x3C2530, "Linux GOT control")
    a = names.get(UPDATE, names.get("process")) if win else find_scene(e, ends)
    need(not named or a == names.get(UPDATE, names["process"]), tag, "scene parent")
    if UPDATE in names:
        p = names["process"]
        [ins] = MD.disasm_lite(e.read(p, 5), p)
        need(ins[2:] == ("jmp", hex(a)), tag, "tail transfer")
    root_call = 0
    if version >= 56:
        root = names["root"] if win else ROOTS[tag]
        [root_call] = targets(body(root), a)
        need(root_call - root == (0x1322 if win else 0x13AB), tag, "root site")
        contexts[win].add(e.read(root_call - 15, 15) + e.read(root_call + 5, 8))
    code = body(a)
    head = 56 if version >= 56 else 40
    [i] = [
        i
        for i, (_, _, op, arg) in enumerate(code[:48])
        if op == "mov"
        and re.fullmatch(r"qword ptr \[r(?!sp)\w+ \+ " + hex(head) + r"\], \w+", arg)
    ]
    pc, _, _, arg = code[i]
    jump = next(j for j, x in enumerate(code[:i]) if x[2] == "je")
    counter = code[i + 1][3]
    first = "rcx" if win else "rdi"
    need(
        code[jump - 2][2:] == ("mov", f"{counter}, qword ptr [{first} + {head + 8:#x}]")
        and code[jump - 1][2:] == ("test", f"{counter}, {counter}")
        and [x[2] for x in code[i - 5 : i]]
        in (
            ["cmp", "cmovae", "neg", "lea", "inc"],
            ["cmp", "cmovae", "neg", "add", "inc"],
        ),
        tag,
        "queue guard",
    )
    need(
        code[i + 1][2] == "dec"
        and code[i + 2][2:]
        == ("mov", arg.split(" + ")[0] + f" + {head + 8:#x}], " + code[i + 1][3]),
        tag,
        "queue stores",
    )
    refs = [(x[0], t) for x in code if x[2] == "lea" and (t := rip(x))]
    [scene] = [p for p, t in refs if e.read(t, len(SCENE)) == SCENE]
    [play] = [p for p, t in refs if e.read(t, 16) == b"PlayReplayButton"]
    loc = [
        struct.unpack("<II", e.read(t + 16, 8))
        for _, t in refs
        if e.u64(t + 8) == len(SRC) and ptr(t) and e.read(ptr(t), len(SRC)) == SRC
    ]
    need(
        sorted(loc) == [(line - (5 if version < 56 else 0), col) for line, col in LOC],
        tag,
        "Location",
        loc,
    )
    [table] = {
        t
        for _, t in refs
        if e.u64(t + 8) in (40, 48) and e.u64(t + 16) == 8 and ptr(t + 32) in ends
    }
    click = ptr(table + 32)
    need(
        e.u64(table + 8) == (48 if version in (53, 54) else 40)
        and names.get(CLICK, click) == click,
        tag,
        "capture",
    )
    click_calls = calls(body(click))
    scan, read = click_calls[0][1], click_calls[2 if win else 1][1]
    need(
        not named or (scan, read) == (names["list"], names["reader"]),
        tag,
        "click reader",
    )
    if tag == "l60":
        need(
            (a, scan, read, table, click)
            == (0x4C6F40, 0x3D76F0, 0x3D7950, 0x95F150, 0x4C69A0),
            "Linux target",
        )
    separate = 0
    meta = code
    if LOAD in names:
        [separate] = targets(code, names[LOAD])
        meta = body(names[LOAD])
    [read_site] = targets(meta, read)
    if separate:
        row_arguments(code, meta, separate, read_site, win)
        # Keep the call and output structure, corrupt only the length operand.
        changed = code.copy()
        k = next(i for i, x in enumerate(code) if x[0] == separate) - (4 if win else 5)
        changed[k] = (*changed[k][:3], changed[k][3].replace(" + 0x10]", " + 8]"))
        try:
            row_arguments(changed, meta, separate, read_site, win)
        except ValueError as failure:
            need(
                failure.args[0][0] == "file pointer, length and output",
                tag,
                "argument control",
            )
        else:
            raise ValueError((tag, "incorrect length accepted"))
    [fmt] = [
        x[0]
        for x in meta
        if x[2] == "lea" and (t := rip(x)) and e.read(t, len(FMT)) == FMT
    ]
    copy, check = transfer(code, meta, separate, win)
    if tag in ("l45", "l60"):
        # Negative controls change only an in-memory decoded comparison.
        altered = code.copy()
        k = next(i for i, x in enumerate(code) if x[0] == check)
        altered[k] = (*code[k][:3], "qword ptr [rsp + 0x158], 0")
        try:
            transfer(altered, meta, separate, win)
        except ValueError as failure:
            need(
                failure.args[0][0] in ("copy source", "empty field test"),
                tag,
                "negative control",
            )
        else:
            raise ValueError((tag, "incorrect +64 comparison accepted"))
    need(pc < (separate or read_site) < check < scene < play, tag, "physical anchors")
    return [
        tag,
        row["manifest"],
        "named" if named else "stripped",
        root_call,
        names.get("process"),
        a,
        pc,
        code[i + 2][0],
        separate,
        names.get(LOAD),
        read_site,
        read,
        fmt,
        copy,
        check,
        scene,
        play,
        table,
        click,
    ]


def main():
    rows = [r for r in releases().values() if r["os"] in ("windows", "linux")]
    need(len(rows) == 21, "21-image inventory")
    contexts = {False: set(), True: set()}
    records = [inspect(r, contexts) for r in rows]
    need(all(len(c) == 1 for c in contexts.values()), "root call contexts")
    # Real controls: same release, different visibility. A closure does not count as a direct method.
    by = {r[0]: r for r in records}
    need(len(by) == 21, "duplicate release")
    for v in ("47", "48"):
        need(
            by["w" + v][9] and not by["l" + v][9] and by["l" + v][2] == "named",
            "platform counterexample",
        )
    need(
        by["w60"][4] == by["w60"][5] and by["w60"][18] != by["w60"][5],
        "closure counterexample",
    )
    print(
        "build manifest symbols root_call process_symbol row_body head_store len_store load_call load_symbol reader_call reader fmt copy cmp64 scene play vtable click".replace(
            " ", "\t"
        )
    )
    for row in records:
        print(
            "\t".join((hex(x) if isinstance(x, int) else x) if x else "-" for x in row)
        )


if __name__ == "__main__":
    main()
