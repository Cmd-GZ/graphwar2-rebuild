#!/usr/bin/env python3
"""Recount the independent Teamwork M6 exclusion audit without reclassifying Linux.

The optional M6 workspace is read-only. Its fixed v2 universe is a sample,
not the result of running the same selectors against today's ledger.
"""
import argparse
import csv
from collections import Counter, defaultdict
import hashlib
import io
from pathlib import Path
import subprocess

from v2_task_d12_calls import LinuxElf, REPO_ROOT, check

FIX = REPO_ROOT / "re/fixtures"
OUT = FIX / "teamwork_coverage.tsv"
PROJECTION_SHA = "ecc011887efe846d111ba668697fa16c19b2307b15b195efd5f5d12076d9264a"
BASE = "3b9e203c2261898800aa0b480e6bb8ccf37ad11d"
SOURCES = {
    "ledgers/audit_coverage.tsv": "189c16da17be757848361ee5bb918e8210cdcbc6b601ffa2ffc07438bf39e6d2",
    "ledgers/set_b_audit.tsv": "04f947ebc59ef6d44cf1390c1b8f25a255123c2c755ec837fdc6d49540745803",
    "deliverables/source_gaps.tsv": "3d7eba7606762280f44b92da09f1bb9f10ccc789aae6b1bc56b270101b6e1409",
}
FIELDS = ("addr audit_set fde_start fde_end triage_cls triage_sub triage_layer cluster_id "
          "split risk_tier audit_depth audit_verdict reclassified_domain evidence_grade "
          "cross_module evidence_ref").split()
TAGS = ("cls", "sub", "layer")


def rows(data):
    return list(csv.DictReader((s for s in data.decode().splitlines() if not s.startswith("#")),
                               delimiter="\t"))


def project(root):
    def load(rel):
        data = (root / rel).read_bytes()
        check(hashlib.sha256(data).hexdigest() == SOURCES[rel], f"changed M6 input: {rel}")
        return rows(data)

    b = load("ledgers/set_b_audit.tsv")
    flags = {r["addr"] for r in b if "cross-module-misattrib" in r["l4_failure_modes"].split("|")}
    gaps = load("deliverables/source_gaps.tsv")
    check([(r["gap_id"], r["primary_fde"]) for r in gaps] == [
        ("gap_001", "0x525f60"), ("gap_002", "0x3a5660"), ("gap_003", "0x4500c0")
    ], "M6 gap list drift")
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=FIELDS, delimiter="\t", lineterminator="\n",
                            extrasaction="ignore")
    writer.writeheader()
    for r in load("ledgers/audit_coverage.tsv"):
        r["cross_module"] = "yes" if r["addr"] in flags else "no"
        writer.writerow(r)
    return buf.getvalue().encode()


def load_inputs(pinned):
    def read(name):
        if pinned:
            return rows(subprocess.check_output(["git", "show", f"{BASE}:re/fixtures/{name}"],
                                                cwd=REPO_ROOT))
        return rows((FIX / name).read_bytes())

    table = read("global_triage.tsv")
    by_addr = {r["addr"]: r for r in table}
    check(len(by_addr) == len(table) == 13263, "unexpected Linux denominator")
    preclass = {r["addr"] for task in ("g13", "g46") for r in read(f"v2_task_{task}_preclass.tsv")
                if r["verdict"] == "preclass"}
    groups = {}
    for addr, r in by_addr.items():
        if not r["cls"].startswith("na:"):
            continue
        tests = {
            "A": "graphwarrust" in r["name"] or r["sub"] in ("drop-glue", "vtable-shim"),
            "B": r["layer"] == "L4-prop" and addr not in preclass,
            "C": r["layer"] == "L5-region",
        }
        for key, selected in tests.items():
            if selected:
                check(addr not in groups, f"overlap at {addr}")
                groups[addr] = key
    return by_addr, groups


def recount(sample, elf):
    check(list(sample[0]) == FIELDS, "M6 projection schema")
    group = {r["addr"]: r["audit_set"] for r in sample}
    check(len(group) == len(sample) == 6099, "M6 denominator / duplicate")
    check(Counter(group.values()) == {"A": 425, "B": 713, "C": 4961}, "M6 partition")
    holdout = defaultdict(list)
    partitions = {}
    for r in sample:
        addr = r["addr"]
        lo, hi = elf.fde_of(int(addr, 16))
        check((hex(lo), hex(hi)) == (r["fde_start"], r["fde_end"]), f"{addr}: FDE mismatch")
        screened = r["audit_depth"] == "automated-screening"
        check(screened == (r["audit_verdict"] == "unverified-screened")
              == (r["evidence_grade"] == "推断"), f"{addr}: screening promoted")
        cluster = r["cluster_id"]
        check(partitions.setdefault(cluster, r["split"]) == r["split"], f"{cluster}: split leak")
        if r["split"] == "holdout":
            check(not screened, f"no ground truth for {addr}")
            holdout[cluster].append(r)

    check(len(partitions) == 4244 and len({r["fde_start"] for r in sample}) == 5305, "cluster / FDE counts")
    check(Counter(r["audit_depth"] for r in sample) == {
        "automated-screening": 3685, "deep-analysis": 2059, "external-evidence-confirmed": 355
    }, "audit depth")
    check(Counter(r["audit_verdict"] for r in sample) == {
        "unverified-screened": 3685, "confirmed-non-game": 2394,
        "confirmed-game-covered": 19, "confirmed-game-gap": 1
    }, "M6 historical verdict counts")
    check([r["addr"] for r in sample if r["audit_verdict"] == "confirmed-game-gap"] == ["0x525f60"],
          "only gap_001 is in the sample")
    gdext = [r for r in sample if r["audit_set"] == "C" and r["triage_sub"] == "region:gdext"]
    check(Counter(r["audit_verdict"] for r in gdext) == {
        "unverified-screened": 276, "confirmed-non-game": 57, "confirmed-game-covered": 4
    }, "C region:gdext audit boundary")
    flagged = [r for r in sample if r["cross_module"] == "yes"]
    check(len(flagged) == 92 and all(r["audit_set"] == "B" for r in flagged), "B flags")

    # A cluster with any high-risk member is predicted positive. A positive
    # includes already covered game logic, not just missing implementations.
    blind = Counter()
    for members in holdout.values():
        pred = any(r["risk_tier"] == "high" for r in members)
        actual = any(r["audit_verdict"].startswith("confirmed-game-") for r in members)
        blind[("T" if pred == actual else "F") + ("P" if pred else "N")] += 1
    check(blind == {"TP": 2, "FN": 1, "FP": 63, "TN": 159}, "blind cluster confusion matrix")
    print(f"M6 {len(group)} starts / {len(partitions)} clusters. "
          f"Holdout {len(holdout)} clusters {dict(blind)}. B flags {len(flagged)}. "
          f"C region:gdext {len(gdext)} starts.")
    return group


def compare(sample, group, pinned, list_new):
    table, selected = load_inputs(pinned)
    changed = [r["addr"] for r in sample if any(
        r["triage_" + k] != table[r["addr"]][k] for k in TAGS)]
    if pinned:
        check(group == selected and not changed, f"{BASE}: v2 sample binding failed")
    added = {a: v for a, v in selected.items() if a not in group}
    removed = {a for a, v in group.items() if selected.get(a) != v}
    label = BASE[:8] if pinned else "current"
    print(f"{label} cls/sub/layer drift {len(changed)}, newly eligible {dict(Counter(added.values()))}, "
          f"left or moved {len(removed)}")
    if list_new:
        for addr, bucket in sorted(added.items()):
            print(addr, bucket, table[addr]["layer"], table[addr]["name"], sep="\t")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true", help="recreate from the original M6 directory")
    parser.add_argument("--audit-root", type=Path, help="M6 directory with ledgers/ and deliverables/")
    parser.add_argument("--baseline", action="store_true", help="reselect against pinned git commit 3b9e203c")
    parser.add_argument("--list-new", action="store_true", help="list newly eligible addresses")
    args = parser.parse_args()
    if args.write and not args.audit_root:
        parser.error("--write requires --audit-root")
    data = project(args.audit_root) if args.audit_root else OUT.read_bytes()
    if args.check and args.audit_root:
        check(data == OUT.read_bytes(), "M6 projection differs")
    check(hashlib.sha256(data).hexdigest() == PROJECTION_SHA, "M6 projection checksum")
    sample = rows(data)
    group = recount(sample, LinuxElf(REPO_ROOT / ".reference/game/libgraphwarrust.so"))
    if args.baseline or args.write:
        compare(sample, group, True, False)
    compare(sample, group, False, args.list_new)
    if args.write:
        OUT.write_bytes(data)


if __name__ == "__main__":
    main()
