"""C-41. Run the FunctionFire arm in the original and 12 already linked CGU controls.

The first column of edges names the caller, the second the callee.
H = remote handler, R = report_fired_function, T = retain, Q = add_event,
P = push_back_mut. A symbol alias by itself does not establish a call.
"""

import argparse
import re
import subprocess
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
from android_grid import REF, ORIGINAL
from pending_manifest import UNITS, check_base, check_group
from pending_visibility import Probe, MUT, FIRE, SOLDIERS
from pending_schedule import check_roles, inline_result

# Keep raw retain aliases, including legacy hashes. Only match exact endpoint methods.
NAMES = {
    "H": "26GraphwarRemoteEventHandler26handle_server_remote_event",
    "R": "24GraphwarGameStateManager21report_fired_function",
    "Q": "18GraphwarEventQueue9add_event",
}


def kind(name):
    stem = re.sub(r"17h[0-9a-f]{16}E$", "", name)
    if "5alloc3vec" in stem and "6retain" in stem:
        return "T"
    if "9vec_deque" in stem and "13push_back_mut" in stem:
        return "P"
    return next((k for k, n in NAMES.items() if stem.endswith(n)), None)


def remarks(path):
    out = {}
    for line in path.read_text().splitlines():
        hit = re.search(
            r"inline \((\w+)\): (\S+) (will not be |not )?inlined into (\S+) (.*)",
            line.replace("'", ""),
        )
        if not hit:
            continue
        key = (kind(hit[2]), kind(hit[4]))
        if key in (("R", "H"), ("Q", "R"), ("T", "R")):
            assert key not in out
            cost = inline_result(hit[1], hit[3], hit[5])
            value = "unavailable" if cost is None else f"{hit[1]}({cost})"
            out[key] = (value, hit[2])
    return ("/".join(out[tuple(k)][0] for k in ("RH", "QR", "TR")), out["T", "R"][1])


def trace(path, retain):
    p = Probe(path, "A", False)  # Only the unmeasured setup and wire sender are reused.
    p.setup()
    p.send(30, 2)
    p.pump()
    m, ids = p.m, p.ids()
    assert set(ids) == SOLDIERS and len(ids) == 6 and m.rq(p.g - 8) == 0
    PCs, accesses = [], []

    def memory(uc, access, addr, width, value, _):
        if (
            addr == p.g - 8
            or p.pending <= addr < p.pending + 24
            or addr == m.queue + 48
        ):
            accesses.append(
                (
                    len(PCs) - 1,
                    addr,
                    width,
                    value if access == UC_MEM_WRITE else None,
                    m.rq(p.g - 8),
                )
            )

    m.uc.hook_add(UC_HOOK_CODE, lambda uc, pc, n, d: PCs.append(pc))
    m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, memory)
    m.uc.ctl_flush_tb()
    p.send(FIRE, ids[0])
    p.check_queue([(FIRE, ids[0])])
    assert p.ids() == ids[1:] and m.rq(p.g - 8) == m.rq(m.queue + 16) == 0
    check, lock, unlock = (
        accesses[0],
        next(e for e in accesses if e[1] == p.g - 8 and e[3] is not None),
        accesses[-1],
    )
    assert check[1:] == (p.g - 8, 8, None, 0) and unlock[1:] == (p.g - 8, 8, 0, MUT)
    assert lock[2] == 8 and lock[3] & MUT == MUT and lock[4] == 0
    first = next(e for e in accesses if p.pending <= e[1] < p.pending + 24)
    assert first[1:4] == (p.pending + 16, 8, None)
    assert first[4] == (0 if first[0] < lock[0] else MUT)
    [queued] = [e for e in accesses if e[1:] == (m.queue + 48, 8, 1, MUT)]
    assert check[0] < first[0] < queued[0] < unlock[0]
    names, ranges = defaultdict(set), {}
    for line in subprocess.check_output(
        ["nm", "-nS", "--defined-only", path or REF], text=True
    ).splitlines():
        row = line.split()
        if len(row) == 4 and row[2] in ("t", "T") and (k := kind(row[3])):
            start, end = int(row[0], 16), int(row[0], 16) + int(row[1], 16)
            names[start].add(row[3])
            assert ranges.setdefault((start, end), k) == k
    assert (m.remote, "H") in [(a, k) for (a, _), k in ranges.items()]
    code = PCs[check[0] : unlock[0] + 1]

    def insn(pc):
        return next(p.disasm.disasm_lite(m.rd(pc, 4), pc))[2:]

    # Observe the success arm and check the alternate direct borrow-panic target.
    assert check[0] + 2 < min(lock[0], first[0])
    op, dest = insn(code[2])
    assert op == "cbnz" and dest.startswith("x8, #") and code[3] == code[2] + 4
    assert insn(int(dest.split("#")[1], 16) + 8) == ("bl", f"#{p.panic:#x}")
    owners = {}
    for pc in set(code):
        [owners[pc]] = [k for (lo, hi), k in ranges.items() if lo <= pc < hi]
    calls, details = [], []
    for pc, target in zip(code, code[1:]):
        op, args = insn(pc)
        if owners[pc] == owners[target]:
            assert op not in ("bl", "blr", "br", "ret")
        elif op != "ret":
            assert op in ("b", "bl") and args == f"#{target:#x}" and names[target]
            if owners[target] == "T":
                assert retain in names[target] and target == PCs[first[0]]
            calls.append(owners[pc] + owners[target])
            details.append(f"{calls[-1]}:{pc:x}-{op}-{target:x}")
    assert ("HR" in calls) == ("R" in ranges.values())
    read = PCs[first[0]]
    loc = owners[read]
    assert insn(read) == (
        "ldr",
        {"H": "x12, [x21, #0x70]", "R": "x12, [x0, #0x58]", "T": "x13, [x0, #0x10]"}[
            loc
        ],
    )
    assert (loc == "H") == (first[4] == 0)
    alias = ",".join(f"{a:x}({len(ns)})" for a, ns in names.items() if retain in ns)
    return (
        " ".join(calls),
        loc,
        f"{PCs[check[0]]:x}/{PCs[lock[0]]:x}/{read:x}",
        " ".join(details),
        f"{owners[PCs[queued[0]]]}:{PCs[queued[0]]:x}",
        alias or "-",
    )


def run(directory):
    check_base(directory)
    for folder in (directory, directory / "legacy"):
        check_group(folder, only=UNITS)
    assert __debug__ and sha256(REF.read_bytes()).hexdigest() == ORIGINAL
    print(
        "toolchain\tcase\tremarks(R>H/Q>R/T>R)\tedges\tfirst_in\tcheck/mark/first\tcalls\tqueued\tretain_symbol(alias_count)\tsha256"
    )
    ref = trace(None, None)
    assert ref[:3] == ("HR RQ", "R", "3e7fe8/3e7ff8/4ab5ec")
    assert ref[4] == "Q:3d7af4"
    print("original", "2.0.60", "-", *ref, ORIGINAL, sep="\t")
    seen = set()
    for tool, legacy in (("1.99.1", ""), ("1.96.0", "legacy")):
        for key, expected, reader, publisher in [
            ("cgu1", "HR", "R", "R"),
            ("cgu4", "HQ", "H", "Q"),
            ("cgu8", "HQ", "H", "Q"),
            ("off4", "HT HQ QP" if legacy else "HT HQ", "T", "P" if legacy else "Q"),
            ("off8", "HR RT RQ QP", "T", "P"),
            ("off16", "HR RT RP" if legacy else "HT HQ QP", "T", "P"),
        ]:
            base = directory / legacy / "unit"
            path = base / f"{key}.so"
            remark, retain = remarks(base / f"{key}-remark")
            wanted = {
                "cgu1": "missed(430)/success(215)/success(-14930)",
                "cgu4": "success(165)/unavailable/unavailable",
                "cgu8": "unavailable/unavailable/unavailable",
                "off4": "success(165)/unavailable/unavailable",
                "off8": "unavailable/unavailable/unavailable",
                "off16": "unavailable/success(170)/unavailable"
                if legacy
                else "success(165)/unavailable/unavailable",
            }
            assert remark == wanted[key]
            data = path.read_bytes()
            digest = sha256(data).hexdigest()
            assert f"rustc version {tool} ".encode() in data
            assert digest not in seen
            seen.add(digest)
            result = trace(path, retain)
            check_roles(result, expected, reader, publisher)
            print(tool, key, remark, *result, digest, sep="\t", flush=True)

    assert len(seen) == 12


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--dir", type=Path, required=True)
    args = p.parse_args()
    if not __debug__:
        p.error("assertions required")
    run(args.dir)
