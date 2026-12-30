"""Check tag 33 across inlining, scheduling and linked ARM64 code in the 1.96.0 sample."""

import argparse
from hashlib import sha256
from pathlib import Path
import re
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from android_grid import REF, ORIGINAL
from crossarch_emu import elf_sections
from pending_manifest import check_base, check_group
from pending_schedule import inline_result

HANDLE = "26GraphwarRemoteEventHandler26handle_server_remote_event"
REPORT = "24GraphwarGameStateManager21report_fired_function"
QUEUE = "18GraphwarEventQueue9add_event"


def image(data, label):
    assert data[:6] == b"\x7fELF\x02\x01" and data[18:20] == b"\xb7\0"
    sections = {s["name"]: s for s in elf_sections(data)}
    text, symbols, start = (
        sections[".text"],
        sections[".symtab"],
        sections[".strtab"]["off"],
    )
    table = data[symbols["off"] : symbols["off"] + symbols["size"]]
    entries = {}
    for idx, info, _, sec, va, size in struct.iter_unpack("<IBBHQQ", table):
        if info & 15 == 2 and sec and size:
            raw = data[start + idx : data.index(b"\0", start + idx)].decode()
            for suffix in (HANDLE, REPORT, QUEUE, "panic_already_borrowed"):
                if re.sub(r"17h[0-9a-f]{16}E$", "", raw).endswith(suffix):
                    assert suffix not in entries
                    entries[suffix] = raw, va, size

    def code(key):
        name, va, size = entries[key]
        off = va - text["va"]
        assert 0 <= off <= text["size"] - size
        off += text["off"]
        md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        ops = [row[2:] for row in md.disasm_lite(data[off : off + size], va)]
        assert len(ops) * 4 == size
        return name, va, ops

    handle, h, caller = code(HANDLE)
    report, r, callee = code(REPORT)
    call = ("bl", f"#{r:#x}")
    assert caller.count(call) == 1
    i = caller.index(call)
    guard = ("ldr", "x8, [x21, #0x10]")
    slot = "-0x70" if label == "original" else "-0x68"
    before = [guard, ("stur", f"x21, [x29, #{slot}]")]
    assert caller[i - 9] == ("mov", "x21, x0")
    assert caller[i - 8][0] == "cbz" and caller[i - 8][1].startswith("x0, #")
    assert caller[i - 7 : i - 5] == (before[::-1] if label == "both" else before)
    assert caller[i - 5][0] == "cbnz" and caller[i - 5][1].startswith("x8, #")
    target = int(caller[i - 5][1].split("#")[1], 16)
    assert h <= target <= h + 4 * (len(caller) - 3)
    assert caller[(target - h) // 4 + 2] == (
        "bl",
        f"#{entries['panic_already_borrowed'][1]:#x}",
    )
    assert caller[i - 4 : i] == [
        ("mov", "x8, #-1"),
        ("str", "x8, [x21, #0x10]"),
        ("add", "x0, x21, #0x18"),
        ("mov", "w1, w20"),
    ]
    third = "str" if label == "original" else "stp"
    assert [mn for mn, _ in callee[:4]] == ["sub", "stp", third, "add"]
    assert all("x0" not in arg for _, arg in callee[:4])
    assert callee[4] == ("ldr", "x12, [x0, #0x58]") and callee[5][0] == "cbz"
    assert callee[5][1].startswith("x12, #")
    assert [mn for mn, _ in callee[6:10]] == {
        "original": ["ldr", "mov", "sub", "add"],
        "plain": ["ldr", "mov", "sub", "add"],
        "early": ["ldr", "sub", "mov", "add"],
        "late": ["mov", "ldr", "sub", "add"],
        "both": ["ldr", "sub", "add", "mov"],
    }[label]
    queue = ("bl", f"#{entries[QUEUE][1]:#x}")
    assert callee.count(queue) == int(label == "original")
    if label == "original":
        assert r + callee.index(queue) * 4 == 0x4AB650
    check = h + 4 * (i - 7 + (label == "both"))
    print(
        label,
        sha256(data).hexdigest()[:12],
        "check/write/call/report/read",
        *(hex(pc) for pc in (check, h + 4 * (i - 3), h + 4 * i, r, r + 16)),
        "report bytes",
        len(callee) * 4,
    )
    return handle, report


def match(pattern, text):
    result = re.search(pattern, text)
    assert result, ("missing IR pattern", pattern)
    return result


def ir(text, report):
    """Identify the non-null, unborrowed path from the outer tag dispatch."""
    blocks = dict(re.findall(r"^(\d+):([^\n]*(?:\n  .*)*)", text, re.M))
    tag = match(r"\bi64 33, label %(\d+)", text)[1]
    soldier = match(r"(%\d+) = load i32, ptr ", blocks[tag])[1]
    obj, target = match(
        r"(%\d+) = invoke .*GraphwarModuleContainer13get_module_wk.*\n +to label %(\d+)",
        blocks[tag],
    ).groups()
    ready = match(
        rf"icmp eq ptr {obj}, null\n +br i1 %\d+, label %\d+, label %(\d+)",
        blocks[target],
    )[1]
    flag, ok, busy = match(
        rf"(%\d+) = getelementptr .*ptr {obj}, i64 16\n"
        r" +(%\d+) = load i64, ptr \1, .*\n"
        r" +(%\d+) = icmp eq i64 \2, 0\n"
        r" +br i1 \3, label %(\d+), label %(\d+)",
        blocks[ready],
    ).group(1, 4, 5)
    assert "panic_already_borrowed" in blocks[busy]
    pre, call = blocks[ok].split(f"invoke void @{report}(")
    assert "load " not in pre
    arg = match(
        rf"store i64 -1, ptr {flag}, .*\n +(%\d+) = getelementptr .*ptr {obj}, i64 24",
        pre,
    )[1]
    assert f"{arg}, i32 noundef {soldier})" in call
    return (tag, ok)


def inspect(text, handle, report, label):
    snapshots = re.findall(
        rf"; \*\*\* IR Dump (Before|After) InlinerPass on \({handle}\) \*\*\*\n(.*?\n\}})",
        text,
        re.S,
    )
    assert [when for when, _ in snapshots] == ["Before", "After"] * 2
    sites = [ir(code, report) for _, code in snapshots]
    stages = re.findall(
        rf"# \*\*\* IR Dump (Before|After) [^\n]+ \((\S+)\) \*\*\*:\n"
        rf"# Machine code for function {handle}: (.*?)# End machine code for function {handle}\.",
        text,
        re.S,
    )
    assert [(a, b) for a, b, _ in stages] == [
        ("After", "aarch64-isel"),
        ("Before", "machine-scheduler"),
        ("After", "machine-scheduler"),
        ("Before", "postmisched"),
        ("After", "postmisched"),
    ]
    assert [stages[j][2] == stages[j + 1][2] for j in (1, 3)] == [
        label in ("early", "both"),
        label in ("late", "both"),
    ]
    for _, _, code in stages:
        pre, _ = code.split(f"BL @{report},")
        guard, branch = re.sub(r"killed |renamable |:gpr64\w*", "", pre).rsplit(
            "(%ir-block.", 2
        )[1:]
        reg, base = match(r"(\S+) = LDRXui (\S+), 2 :: .*from %ir\.", guard).groups()
        assert f"CBNZX {reg}," in guard and "LDR" not in branch
        assert re.search(
            rf"(\S+) = (?:MOVi64imm -1|MOVNXi 0, 0)\n[^\n]*STRXui \1, {re.escape(base)}, 2 ::",
            branch,
        )
        dest = match(rf"(\S+) = nuw ADDXri {re.escape(base)}, 24, 0", branch)[1]
        assert dest == "$x0" or f"$x0 = COPY {dest}" in branch
    print("IR tag/block", sites, "five stages call after borrow")
    return snapshots, stages[:2]


def remarks(directory, available, missing, expected_cost):
    """A missing definition is not a cost comparison. Inspect this build only."""
    data = (directory / "plain.so").read_bytes()
    assert data == (directory / "remark.so").read_bytes()
    methods = (QUEUE, REPORT, HANDLE)
    lines = (directory / "remark").read_text().splitlines()
    for (src, dst), cost in ((available, expected_cost), (missing, None)):
        [(status, rejected, why)] = [
            (record[1], record[3], record[5])
            for line in lines
            if (
                record := re.search(
                    r"inline \((\w+)\): '?(\S+?)'? (will not be )?inlined into '?(\S+?)'? (.*)",
                    line,
                )
            )
            and all(
                re.sub(r"17h[0-9a-f]{16}E$", "", record[i]).endswith(methods[n])
                for i, n in ((2, src), (4, dst))
            )
        ]
        assert inline_result(status, rejected, why) == cost
        print(sha256(data).hexdigest()[:12], methods[src], "into", methods[dst], why)


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--dir", type=Path, required=True)
    p.add_argument(
        "--compare-remarks",
        type=Path,
        help="also check both inline remarks, passing the 1.99.1 directory",
    )
    args = p.parse_args()
    if not __debug__:
        p.error("requires assertions")
    root = args.dir.resolve().parent
    check_base(root)
    if not args.dir.samefile(root / "legacy"):
        p.error("--dir must select the legacy build")
    check_group(args.dir)
    if args.compare_remarks:
        if not args.compare_remarks.samefile(root):
            p.error("--compare-remarks must select the same build root")
        check_group(root, only={"plain.so", "remark.so", "remark"})
    ref = REF.read_bytes()
    assert sha256(ref).hexdigest() == ORIGINAL
    image(ref, "original")
    hashes = set()
    for label in ("plain", "early", "late", "both"):
        suffix = "" if label == "plain" else "-" + label
        data = (args.dir / (label + ".so")).read_bytes()
        assert data == (args.dir / ("traced" + suffix + ".so")).read_bytes()
        key = sha256(data).digest()
        assert key not in hashes
        hashes.add(key)
        handle, report = image(data, label)
        common = inspect(
            (args.dir / ("dumps" + suffix)).read_text(), handle, report, label
        )
        if label == "plain":
            baseline = common
        assert common == baseline
    if args.compare_remarks:
        remarks(args.dir, (0, 1), (1, 2), 170)
        remarks(args.compare_remarks, (1, 2), (0, 1), 165)
    print("PASS 4 outlined builds, 4 IR snapshots and 5 stages each")


if __name__ == "__main__":
    main()
