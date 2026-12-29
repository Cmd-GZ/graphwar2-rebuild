#!/usr/bin/env python3
"""Review dependency families in the medium-risk Linux 2.0.60 off-denominator FDEs.

The historical selection and the annotated, manually reviewed TSV are read-only.
--check-table needs no binaries and makes no claim about the underlying evidence.
--check also rederives the reference graph, inspects named Mac examples, runs
isolated probes and rejects controls. Neither mode rewrites the global ledger.
"""

import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
import re

from acceptance import ROOT, need, table, unique, unwind

TSV = Path(__file__).resolve().parents[1] / "fixtures/fde_dependencies.tsv"
SHA = "44e65dff2aea95eddf606f4941652fac2861225238f3c9ff96316246dc1a46d0"
FIELDS = "addr end family disposition anchor evidence limit".split()
ARC = "atomic_arc_drop_or_sync"
SIZES = {ARC: 101, "general_body_gt32": 7, "tiny_other_le32": 9}
SHIM, DROP = 0x6D5090, 0x6D5200
EXACT = {0x5C3750, 0x5DB8D0, 0x5DBA00, 0x671160, 0x68FFA0, 0x6C9500}
VA = r"0x[0-9a-f]+"
ANCHOR = re.compile(
    rf"(?:(?:call|jmp|lea|rel):{VA}(?:@{VA})?/)+(?:{VA}/)*mac-x64:{VA}(?:/{VA})?"
)


def selection(root):
    main = table(root, "global_triage")
    sizes, pending = unwind(root, main)
    need(
        len(main) == 13263 and pending == {"high": 37, "medium": 155, "low": 682},
        "historical scope",
    )
    old = table(root, "v2_task_h_missing_fdes", "fde_start")
    history = table(root, "v3_task_f2_hrest_rest", "fde_start")
    chosen = {}
    for key, row in history.items():
        family = row["h_struct_family"]
        if (row["verdict"], row["risk_tier"]) != (
            "preclass",
            "medium",
        ) or family not in SIZES:
            continue
        a, end = int(key, 16), int(row["fde_end"], 16)
        prior = old[key]
        need(
            key not in main
            and end - a == sizes[key] == int(row["fde_size"]) == int(prior["fde_size"])
            and hex(end) == prior["fde_end"] == row["fde_end"]
            and prior["struct_family"] == family
            and row["evidence_tier"] == "推断",
            f"history {key}",
        )
        if family != ARC:
            need(
                (family == "tiny_other_le32") == (end - a <= 32), f"length class {key}"
            )
        chosen[a] = prior
    need(
        Counter(row["struct_family"] for row in chosen.values()) == SIZES,
        "dependency cohort",
    )
    return main, sizes, chosen


def classify(raw, chosen):
    # Git may check out a text fixture with CRLF on Windows.
    raw = raw.replace(b"\r\n", b"\n")
    lines = raw.decode("utf-8").splitlines()
    need(lines and lines[0].split("\t") == FIELDS, "column names")
    values = [s.split("\t") for s in lines[1:]]
    need(
        all(
            len(r) == len(FIELDS) and all(v and v == v.strip() for v in r)
            for r in values
        ),
        "row format",
    )
    result = unique((int(r[0], 16), dict(zip(FIELDS, r))) for r in values)
    need(list(result) == sorted(chosen), "missing, extra or unordered FDE")
    for a, r in result.items():
        need(
            r["addr"] == hex(a) and r["end"] == chosen[a]["fde_end"], f"interval {a:#x}"
        )
        need(
            r["disposition"] == "standard" and ANCHOR.fullmatch(r["anchor"]),
            f"scope {a:#x}",
        )
        need(
            r["evidence"].startswith("〔观测〕")
            and r["limit"].startswith("〔推断〕")
            and r["evidence"].count("〔逐位〕") == int(a in EXACT),
            f"grade {a:#x}",
        )
    need(
        "FnOnce vtable shim" in result[SHIM]["family"]
        and "capture cleanup" in result[DROP]["family"],
        "closure method vs destructor",
    )
    need(sha256(raw).hexdigest() == SHA, "pinned observations changed")
    return result


def validate(root=ROOT, path=TSV):
    """Return the reviewed rows keyed by Linux FDE start, without loading private inputs."""
    return classify(path.read_bytes(), selection(root)[2])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--check-table", action="store_true")
    args = parser.parse_args()
    linux, sizes, chosen = selection(ROOT)
    raw = TSV.read_bytes()
    rows = classify(raw, chosen)
    print(
        "117 medium-risk FDEs (101 atomic, 7 general, 9 tiny), 0 primary starts. Linux family names inferred."
    )
    if args.check_table:
        print("Table only. Originals and execution NOT RUN.")
        return

    from fde_dependency_x64 import Audit
    from fde_dependency_channels import channels
    from fde_dependency_search import search
    from fde_dependency_misc import misc

    audit = Audit(ROOT, linux, sizes, rows, chosen)
    lines = raw.splitlines(keepends=True)
    for mutant, why in (
        (b"".join(lines[:-1]), "missing"),
        (raw + lines[-1], "duplicate key"),
        (raw.replace(b"0x52914a", b"0x529149", 1), "interval"),
        (raw.replace(b"standard", b"generated", 1), "scope"),
        (raw.replace("〔观测〕".encode(), "〔逐位〕".encode(), 1), "grade"),
        (raw.replace(b"FnOnce vtable shim", b"capture cleanup", 1), "closure method"),
        (raw.replace(b"HeaderMap", b"PoolClient", 1), "pinned observations"),
    ):
        audit.reject(why, lambda: classify(mutant, chosen))
    groups = [set(check(audit)) for check in (channels, search, misc)]
    need(
        sum(map(len, groups)) == len(rows) and set.union(*groups) == set(rows),
        "probe partition",
    )
    need(
        groups[-1] == {x for x, r in chosen.items() if r["struct_family"] != ARC},
        "probe class",
    )
    need(audit.negatives == 93, "negative control count")
    print(
        f"Verified {len(rows)} dependency intervals. Rejected {audit.negatives} in-memory negative controls."
    )


if __name__ == "__main__":
    main()
