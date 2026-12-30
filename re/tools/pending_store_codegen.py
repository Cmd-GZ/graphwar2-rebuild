"""Check both set_state paths at each ARM64 scheduling boundary and in the linked library."""

import argparse
from hashlib import sha256
from pathlib import Path
import re
import subprocess

from pending_manifest import check_base, check_group
from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs

from crossarch_emu import elf_sections

STAGES = [
    ("After", "aarch64-isel"),
    ("Before", "machine-scheduler"),
    ("After", "machine-scheduler"),
    ("Before", "postmisched"),
    ("After", "postmisched"),
]
# P = capacity and pointer, L = length, R = release, D = decrement the strong reference.
ORDER = {"PLRD": "C", "PRLD": "A", "LPRD": "B", "RPLD": "D"}
SEQUENCES = {
    "v0": ("CCCCB", "CCCCB", "CCCCC", "CCCCC"),
    "legacy": ("CCDDA", "CCCCB", "CCDDD", "CCCCC"),
}
SUFFIXES = ("plain", "early", "late", "both")


def fields(block):
    """Follow the pair's base and +16 references, including merged aliases after RA."""
    stores = [line for line in block.splitlines() if "(store (" in line]
    assert len(stores) == 4, stores
    [pair] = [s for s in stores if "STRQui " in s]
    refs = re.findall(r"\(store \(s128\) into %ir\.(\d+), align 8\)", pair)
    assert refs and len(set(refs)) == len(refs)
    vector = pair.split(" :: ")[0].split(", ")[-2].split()[-1]
    seq, aliases = "", {}
    for s in stores:
        head, meta = s.split(" :: ")
        base, offset = head.split(", ")[-2:]
        base = base.split()[-1]
        names = re.findall(r"into %ir\.(\d+)( \+ 16)?", meta)
        assert len(names) == len(refs)
        if s == pair:
            assert offset == "0"
            field = "P"
        else:
            assert "STRXui " in head
            if base == vector:
                assert offset == "2" and names == [(r, " + 16") for r in refs]
                field = "L"
            else:
                assert offset in ("0", "2") and all(not add for _, add in names)
                field = "R" if offset == "2" else "D"
        aliases[field] = tuple(k for k, _ in names)
        seq += field
    assert sorted(seq) == sorted("PLRD")
    return ORDER[seq], set(zip(aliases["P"], aliases["R"], aliases["D"], strict=True))


def store_blocks(mir):
    blocks = re.split(r"(?m)^[ \t]*(?:\d+B\s+)?bb\.\d+", mir)
    return [b for b in blocks if "STRQui " in b]


def final_operands(mir):
    # Equal role order does not imply the same register allocation.
    [block] = store_blocks(mir)
    args = []
    for line in block.splitlines():
        if "(store (" not in line:
            continue
        head = line.split(" :: ")[0]
        src, dest = re.findall(r"\$([qx]\d+)", head)
        offset = {"0": "", "2": ", #0x10"}[head.rsplit(", ", 1)[-1]]
        args.append(f"{src}, [{dest}{offset}]")
    assert len(args) == 4
    return args


def orders(mir, joined):
    rows = [fields(b) for b in store_blocks(mir)]
    assert len(rows) == (1 if joined else 2)
    assert len({order for order, _ in rows}) == 1
    names = set().union(*(refs for _, refs in rows))
    assert len(names) == 2
    return rows[0][0], names


def stages(dump, symbol):
    found = []
    for body in dump.split("# *** IR Dump ")[1:]:
        header, code = body.split("\n", 1)
        if not code.startswith("# Machine code for function " + symbol + ":"):
            continue
        [key] = re.findall(r"^(Before|After) .* \(([^)]+)\) \*\*\*:", header)
        found.append((key, code.split("# End machine code for function ", 1)[0]))
    assert [k for k, _ in found] == STAGES
    rows = [orders(mir, i >= 3) for i, (_, mir) in enumerate(found)]
    assert all(alias == rows[0][1] for _, alias in rows)
    return "".join(r[0] for r in rows), tuple(m for _, m in found)


def linked(path, data, kind):
    assert data[:6] == b"\x7fELF\x02\x01" and data[18:20] == b"\xb7\0"
    names = subprocess.check_output(["nm", "-Sn", "--defined-only", path], text=True)
    tail = "" if kind == "v0" else r"17h[\da-f]{16}E"
    [row] = re.findall(
        r"^(\w+) (\w+) [Tt] (\S+GraphwarGameStateManager9set_state" + tail + r")$",
        names,
        re.M,
    )
    pc, size, symbol = int(row[0], 16), int(row[1], 16), row[2]
    [text] = [s for s in elf_sections(data) if s["name"] == ".text"]
    assert text["va"] <= pc <= text["va"] + text["size"] - size
    start = pc - text["va"] + text["off"]
    code = data[start : start + size]
    ops = list(Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm_lite(code, pc))
    assert len(ops) * 4 == size
    [i] = [
        i
        for i, (_, _, op, arg) in enumerate(ops)
        if op == "str" and arg.startswith("q")
    ]
    head, end = i, i
    while head and ops[head - 1][2] in ("str", "ldr", "sub", "subs"):
        head -= 1
    while end < len(ops) and ops[end][2] in ("str", "ldr", "sub", "subs"):
        end += 1
    roles, pcs, operands = "", [], []
    for addr, _, op, arg in ops[head:end]:
        if op != "str":
            continue
        [dest] = re.findall(r"\[(x\d+)(?:, #0x10)?\]", arg)
        if arg.startswith("q"):
            assert dest == "x21" and "#" not in arg
            role = "P"
        elif "#0x10" in arg:
            role = {"x21": "L", "x20": "R"}[dest]
        else:
            role = "D"
        roles += role
        pcs.append(hex(addr))
        operands.append(arg)
    assert data == path.read_bytes()
    return symbol, ORDER[roles], pcs, operands


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--dir", type=Path, required=True)
    args = p.parse_args()
    if not __debug__:
        p.error("assertions required")
    check_base(args.dir)
    check_group(args.dir)
    check_group(args.dir / "legacy")
    seen = set()
    for kind, expected in SEQUENCES.items():
        root = args.dir / "legacy" if kind == "legacy" else args.dir
        before_post = {}
        for key, want in zip(SUFFIXES, expected, strict=True):
            path = root / (key + ".so")
            data = path.read_bytes()
            suffix = "" if key == "plain" else "-" + key
            assert data == (root / ("traced" + suffix + ".so")).read_bytes()
            digest = sha256(data).hexdigest()
            assert digest not in seen
            seen.add(digest)
            symbol, final, sites, operands = linked(path, data, kind)
            seq, mir = stages((root / ("dumps" + suffix)).read_text(), symbol)
            early_off = key in ("early", "both")
            late_off = key in ("late", "both")
            assert (mir[1] == mir[2]) == early_off, (kind, key, "pre-RA")
            assert (mir[3] == mir[4]) == late_off, (kind, key, "post-RA")
            if key == "plain":
                baseline = mir[:2]
            assert mir[:2] == baseline
            if not late_off:
                before_post[early_off] = mir[:4]
            assert mir[:4] == before_post[early_off]
            assert final_operands(mir[-1]) == operands, (kind, key, operands)
            assert seq == want and final == seq[-1], (kind, key, seq, final)
            print(kind, key, digest[:12], seq, *sites)
    print("PASS 8 Android libraries, both paths before merging, 5 stages per build")


if __name__ == "__main__":
    main()
