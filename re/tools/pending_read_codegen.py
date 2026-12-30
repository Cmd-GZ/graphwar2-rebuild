"""Follow FunctionFire's first pending-list length read through Rust 1.99.1 on Android."""

import argparse
import hashlib
from pathlib import Path
import re
import subprocess

from pending_manifest import check_base, check_group
from pending_schedule import FINGERPRINT, check_read_block
from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from crossarch_emu import elf_sections


METHOD = "GraphwarRemoteEventHandler26handle_server_remote_event"
# Selection, before/after pre-RA scheduling, before/after post-RA scheduling.
# W means write the exclusive flag first. R means read the list length first.
ORDERS = dict(plain="WWRRR", early="WWWWR", late="WWRRR", both="WWWWW")


def inline(text, stage):
    """Follow event tag 33 along the non-null, unborrowed path."""
    blocks = dict(re.findall(r"^(\d+):([^\n]*(?:\n  .*)*)", text, re.M))
    tag = re.search(r"\bi64 33, label %(\d+)", text)[1]
    obj, target = re.search(
        r"(%\d+) = invoke .*get_module_wk.*GraphwarGameStateManager.*\n +to label %(\d+)",
        blocks[tag],
    ).groups()
    body = blocks[target]
    ready = re.search(
        rf"icmp eq ptr {obj}, null\n +br i1 %\d+, label %\d+, label %(\d+)", body
    )[1]
    flag, ok, bad = re.search(
        rf"(%\d+) = getelementptr .*ptr {obj}, i64 16\n"
        r" +(%\d+) = load i64, ptr \1, .*\n"
        r" +(%\d+) = icmp eq i64 \2, 0\n"
        r" +br i1 \3, label %(\d+), label %(\d+)",
        blocks[ready],
    ).group(1, 4, 5)
    assert "panic_already_borrowed" in blocks[bad]
    prefix, body = blocks[ok].split(f"store i64 -1, ptr {flag},")
    assert "load " not in prefix
    if stage == 0:
        assert "21report_fired_function(" in body
    elif stage in (1, 2):
        assert re.search(r"6retain.*21report_fired_function0E", body)
    else:
        assert re.search(
            rf"(%\d+) = getelementptr .*ptr {obj}, i64 96\n"
            r"(?: +call void @llvm\.experimental\.noalias.*\n)*"
            r" +(%\d+) = getelementptr .*ptr \1, i64 16\n"
            r" +(%\d+) = load i64, ptr \2, ",
            body,
        )
        assert "report_fired_function" not in body


def machine(text):
    """Match the same guarded field accesses through virtual and physical registers."""
    text = re.sub(r"(?:killed |renamable |:gpr64\w*)", "", text)
    (load,) = re.finditer(r"(\S+) = LDRXui (\S+), 14 :: .*from %ir\.(\d+)", text)
    length, base, read = map(re.escape, load.groups())
    (block,) = [b for b in re.split(r"\bbb\.\d+ \(%ir-block\.", text) if load[0] in b]
    start = text.index(block)
    guard = text[:start].rsplit("(%ir-block.", 2)[-2]
    assert re.search(
        rf"(\S+) = LDRXui {base}, 2 :: .*\n(?:.*\n)?[^\n]*CBNZX \1,", guard
    )
    (store,) = re.finditer(rf"STRXui (\S+), {base}, 2 :: .*into %ir\.(\d+)", block)
    reg, write = store.groups()
    assert re.search(
        rf"{re.escape(reg)} = (?:MOVi64imm -1|MOVNXi 0, 0)\n", block[: store.start()]
    )
    branch = re.search(rf"\bCBZX {length},", block)
    pos = load.start() - start
    assert max(pos, store.start()) < branch.start()
    return ("R" if pos < store.start() else "W"), (block.split(")")[0], write, read)


def inspect(dump, name, label):
    ir = re.findall(
        rf"; \*\*\* IR Dump (Before|After) InlinerPass on \(({name})\) \*\*\*\n(.*?\n\}})",
        dump,
        re.S,
    )
    assert [when for when, _, _ in ir] == ["Before", "After"] * 2
    for stage, (_, _, text) in enumerate(ir):
        inline(text, stage)
    stages = re.findall(
        rf"# \*\*\* IR Dump (Before|After) [^\n]+ \((\S+)\) \*\*\*:\n"
        rf"# Machine code for function {name}: (.*?)# End machine code for function {name}\.",
        dump,
        re.S,
    )
    assert [(when, stage) for when, stage, _ in stages] == [
        ("After", "aarch64-isel"),
        ("Before", "machine-scheduler"),
        ("After", "machine-scheduler"),
        ("Before", "postmisched"),
        ("After", "postmisched"),
    ]
    orders, fields = zip(*(machine(block) for _, _, block in stages))
    assert len(set(fields)) == 1, fields
    assert [stages[i][2] == stages[i + 1][2] for i in (1, 3)] == [
        label in ("early", "both"),
        label in ("late", "both"),
    ]
    post = stages[-1][2]
    (tail,) = re.findall(
        r"LDRXui renamable \$x21, 14 :: [^\n]+\n(?:[^\n]+\n)*\nbb\.\d+ \(%ir-block\.\d+\):\n((?:[^\n]+\n)+)\n",
        post,
    )
    opcodes = re.findall(r"\b(LDRXui|ORRXrs|SUBXri|ADDXri)\b", tail)
    assert (
        "".join(
            dict(LDRXui="L", ORRXrs="M", SUBXri="S", ADDXri="A")[op] for op in opcodes
        )
        == FINGERPRINT[label]
    )
    return "".join(orders), (ir, stages[:2]), fields[0]


def disassemble(path, data, label):
    assert data[:6] == b"\x7fELF\x02\x01" and data[18:20] == b"\xb7\0"
    text = next(s for s in elf_sections(data) if s["name"] == ".text")
    names = subprocess.check_output(["nm", "-Sn", "--defined-only", path], text=True)
    [(addr, size, name)] = re.findall(rf"^(\w+) (\w+) [tT] (\S+{METHOD})$", names, re.M)
    [panic] = re.findall(r"^(\w+) \w+ [tT] \S+panic_already_borrowed$", names, re.M)
    start, size = int(addr, 16), int(size, 16)
    off = start - text["va"]
    assert 0 <= off <= text["size"] - size and data == path.read_bytes()
    off += text["off"]
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    ops = list(md.disasm_lite(data[off : off + size], start))
    assert len(ops) * 4 == size
    (i,) = [
        j
        for j, (_, _, op, arg) in enumerate(ops)
        if op == "ldr" and arg.endswith(", #0x70]")
    ]
    assert ops[i][3] == "x12, [x21, #0x70]"
    (j,) = [k for k in range(i - 3, i) if ops[k][2] == "cbnz"]
    check = ("ldr", "x8, [x21, #0x10]")
    earlier = [r[2:] for r in ops[j - 2 : j]]
    assert check in earlier and ("str", "x21, [sp]") in earlier
    assert (
        ops[j][3].startswith("x8, #")
        and ops[j + 4][2] == "cbz"
        and ops[j + 4][3].startswith("x12, #")
    )
    target = int(ops[j][3].split("#")[1], 16)
    site = (target - start) // 4
    assert 0 <= site < len(ops) - 2 and ops[site][0] == target
    assert ops[site + 2][2:] == ("bl", f"#{int(panic, 16):#x}")
    seq = [op[2:] for op in ops[j + 1 : j + 4]]
    assert seq.pop(i - j - 1) == ("ldr", "x12, [x21, #0x70]")
    assert seq == [("mov", "x8, #-1"), ("str", "x8, [x21, #0x10]")]
    check_read_block(label, [row[2:] for row in ops[j + 5 : j + 9]])
    [w] = [k for k in range(j + 1, j + 4) if ops[k][2:] == ("str", "x8, [x21, #0x10]")]
    assert w != i
    return (
        name,
        ("R" if i < w else "W"),
        tuple(hex(ops[k][0]) for k in (j - 2 + earlier.index(check), w, i)),
    )


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--dir", type=Path, required=True)
    args = p.parse_args()
    if not __debug__:
        p.error("assertions required")
    check_base(args.dir)
    check_group(args.dir)
    hashes = set()
    for label, expected in ORDERS.items():
        suffix = "" if label == "plain" else "-" + label
        path = args.dir / (label + ".so")
        data = path.read_bytes()
        assert data == (args.dir / ("traced" + suffix + ".so")).read_bytes()
        sha = hashlib.sha256(data).hexdigest()
        assert sha not in hashes
        hashes.add(sha)
        name, final, sites = disassemble(path, data, label)
        dump = (args.dir / ("dumps" + suffix)).read_text()
        order, common, fields = inspect(dump, name, label)
        assert expected == order and final == order[-1], (label, order, final)
        if label == "plain":
            baseline = common
        assert common == baseline, label
        print(label, sha[:12], order, fields, "check/write/read", *sites)
    print("PASS 4 builds, matched IR and pre-schedule instructions, 5 stages each")


if __name__ == "__main__":
    main()
