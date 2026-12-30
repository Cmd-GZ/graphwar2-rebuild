"""Find the checked replacement before and after two LLVM passes in four player builds."""

import argparse
from hashlib import sha256
from pathlib import Path
import re
from subprocess import check_output

from bot_evolution_sites import elf, player_sites
from linux_oracle import _require as check
from player_machine import player_elf_machines

SOURCE = "source/src/graphwar_function_evolutionator.rs"
SOURCE_SHA = "cd015e0d9d159499c6e668c159b50e74cc98a133ffbeaad7d61fa91ed9a47a0f"
RANKS = {("eq", 0), ("ugt", 1), ("ugt", 2)}
BEFORE = "Before EarlyCSEPass"
AFTER = "After EarlyCSEPass"
JUMP = ("Before JumpThreadingPass", "After JumpThreadingPass")
STAGES = (BEFORE, AFTER) + 2 * (("After InlinerPass", BEFORE, AFTER) + JUMP * 2)
ROLES = ("arm96", "arm99", "linux96", "linux99")
VERSIONS = {
    "96": "1.96.0 (ac68faa20 2026-05-25)",
    "99": "1.99.1 (58cf8f9c3 2026-10-13)",
}
METHOD = r"GraphwarFunctionEvolutionator19calculate_functions(?:17h[\da-f]{16}E)?$"


def check_inputs(folder):
    names = [SOURCE, "plain.so", "plain.log", "focus.so", "focus.log"]
    paths = [folder / n for n in [*names, "SHA256SUMS"]]
    for p in paths:
        check(p.is_file() and p.resolve() == p.absolute(), ("artifact", p))
    check(
        len({(p.stat().st_dev, p.stat().st_ino) for p in paths}) == len(paths),
        "reused diagnostic file",
    )
    sums = {n: sha256((folder / n).read_bytes()).hexdigest() for n in names}
    # Only use the expected file names, never open paths from the manifest.
    rows = (folder / "SHA256SUMS").read_text().splitlines()
    check(
        sorted(rows) == sorted(f"{h}  {n}" for n, h in sums.items()), "build manifest"
    )
    check(sums[SOURCE] == SOURCE_SHA, "unexpected evolution source")
    check(sums["plain.so"] == sums["focus.so"], "different binaries with pass logging")
    logs = {kind: (folder / f"{kind}.log").read_text() for kind in ("plain", "focus")}
    for kind, log in logs.items():
        check(
            re.search(r"^ +Compiling gw2-rebuild v", log, re.M)
            and re.search(r"^ +Finished .*release", log, re.M),
            ("unfinished build", kind),
        )
        check(("*** IR Dump" in log) == (kind == "focus"), ("incorrect pass log", kind))
    return logs["focus"]


def length_slot(body, ptr):
    check(
        re.search(
            r"^  " + ptr + r" = getelementptr inbounds (?:nuw )?i8, ptr %\d+, i64 16$",
            body,
            re.M,
        ),
        ("length offset", ptr),
    )


def classify(body):
    """Require all three incoming edges, including the sense of each predicate."""
    if "option13unwrap_failed" not in body:
        return "-"
    check(body.count("option13unwrap_failed") == 1, "multiple unwrap targets")
    pairs = re.findall(r"^(\d+):(.*?)(?=\n\n|\n\})", body, re.S | re.M)
    blocks = dict(pairs)
    check(len(pairs) == len(blocks), "repeated block")
    bad = [k for k, v in blocks.items() if "option13unwrap_failed" in v]
    check(len(bad) == 1, "unwrap block")
    key = bad[0]
    parents = re.findall(r"%(\d+)", blocks[key].splitlines()[0])
    check(len(set(parents)) == len(parents) == 3, ("predecessors", parents))
    check(set(parents) <= blocks.keys(), "unknown predecessor")
    check(len(re.findall(r"label %" + key + r"\b", body)) == 3, "incoming edges")
    guards = []
    slots = set()
    for parent in parents:
        m = re.search(
            r"^  br i1 (%\d+|false|true), label %(\d+), label %(\d+)",
            blocks[parent],
            re.M,
        )
        check(m and (m[2] == key) != (m[3] == key), ("branch", parent))
        for_failure = m[2] == key
        test = m[1]
        if test in ("false", "true"):
            check((test == "true") != for_failure, "constant takes failure edge")
            guards.append(test)
        else:
            cmp = re.search(
                r"^  " + test + r" = icmp (eq|ugt) i64 (%\d+), (\d+)$",
                blocks[parent],
                re.M,
            )
            check(cmp and (cmp[1] == "eq") == for_failure, ("length test", parent))
            load = re.search(
                r"^  " + cmp[2] + r" = load i64, ptr (%\d+),", blocks[parent], re.M
            )
            check(load, ("length load", parent))
            slots.add(load[1])
            guards.append((cmp[1], int(cmp[3])))
    if guards.count("false") == 1 and guards.count("true") == 2:
        return "C"
    check(set(guards) == RANKS and len(slots) == 1, ("ranks", guards, slots))
    length_slot(body, slots.pop())
    return "L"


def shared_read(body):
    """The first three get() checks survive on a common SSA length."""
    grouped = {}
    for cmp in re.finditer(
        r"^  (%\d+) = icmp (eq|ugt) i64 (%\d+), ([012])$", body, re.M
    ):
        br = re.search(
            r"^  br i1 " + cmp[1] + r", label %(\d+), label %(\d+)", body, re.M
        )
        if br:
            exit_block = br[1 if cmp[2] == "eq" else 2]
            grouped.setdefault((cmp[3], exit_block), []).append((cmp[2], int(cmp[4])))
    hits = [
        value for (value, _), g in grouped.items() if len(g) == 3 and set(g) == RANKS
    ]
    check(len(hits) == 1, ("shared get check", hits))
    load = re.search(r"^  " + hits[0] + r" = load i64, ptr (%\d+),", body, re.M)
    check(load, "shared length read")
    length_slot(body, load[1])


def history(text, symbol, folded):
    dumps = re.split(r"^; \*\*\* IR Dump (.*?) on (\S+) \*\*\*\n", text, flags=re.M)
    check(tuple(dumps[1::3]) == STAGES, "wrong or incomplete pass history")
    result = []
    for stage, name, raw in zip(STAGES, dumps[2::3], dumps[3::3], strict=True):
        expected = f"({symbol})" if stage == "After InlinerPass" else symbol
        check(
            name == expected
            and raw.count("\ndefine ") == 1
            and raw.count("\n}\n") == 1,
            "interleaved function",
        )
        check("\ndefine void @" + symbol + "(" in raw, "definition")
        result.append(classify(raw))
        if result[-1] == "C":
            shared_read(raw)
    trajectory = "".join(result)
    want = "--" + "L" * 9 + "CC---" if folded else "--" + "L" * 14
    check(trajectory == want, ("change of branch history", trajectory, want))
    return trajectory


def examine(folder, role, machine):
    binary = folder / "plain.so"
    arm = role.startswith("arm")
    check(machine == (183 if arm else 62), "ELF machine")
    text = check_inputs(folder)
    versions = check_output(["readelf", "-p", ".comment", binary], text=True)
    check(
        set(re.findall(r"rustc version (.*)", versions)) == {VERSIONS[role[-2:]]},
        ("compiler", role),
    )
    symbols = [
        s.split()[-1]
        for s in check_output(["nm", "--defined-only", binary], text=True).splitlines()
        if re.search(METHOD, s)
    ]
    check(len(symbols) == 1, ("method", symbols))
    elide = role == "arm99"
    if arm:
        android = re.findall(r"Android \(([0-9]+),", versions)
        check(android == ["11889484" if role == "arm96" else "12470979"], ("NDK", role))
    print(role, history(text, symbols[0], elide))
    sites = player_sites((folder / SOURCE).read_text())
    elf(binary, arm, sites, elide)


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--build", required=True, type=Path)
    args = p.parse_args()
    paths = [args.build / r / "plain.so" for r in ROLES]
    machines = player_elf_machines(paths)
    for r, path in zip(ROLES, paths, strict=True):
        examine(path.parent, r, machines[path])
    print(
        "PASS: four byte-identical plain/diagnostic pairs; L=length C=constant -=absent"
    )


if __name__ == "__main__":
    main()
