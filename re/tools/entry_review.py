#!/usr/bin/env python3
"""Recheck screened M6 Godot entries and v3 unknowns on the two pinned images.

Selectors come from the historical tables. Recompute the verdicts without
reading today's ledger. Its generator can then load the pinned TSV without
needing either image or any disassembly dependencies.
"""
import argparse
from collections import Counter
import csv
import hashlib
import io
from pathlib import Path

from teamwork_followup import DOMAIN, FIX

TSV = "entry_review.tsv"
FIELDS = ("addr cohort fde_start fde_end old_cls old_sub old_layer cls sub role "
          "domain_grade linux_name_grade probe mac_x64 evidence").split()
PROBES = {
    "gdext": "teamwork_gdext_catalog",
    "clap": "clap_calls",
    "http": "headers_6b",
    "runtime": "runtime_calls",
    "io": "io_6d",
    "net": "net_helpers",
    "support": "support_67",
    "writers": "library_writers",
    "region": "library_writers",
}
SIZES = {"gdext": 267, "clap": 3, "http": 21, "runtime": 31, "io": 17,
         "net": 17, "support": 28, "writers": 2, "region": 3}
EXPECTED = "68cd566cd22b4a73078f378e49ac4987b265b52180e0511cee1515b5bb03a188"
PREFIX = "L6-review-"
UNKNOWN = ("unknown", "no-evidence", "L-none")
OLD = dict.fromkeys(PROBES, UNKNOWN)
OLD["gdext"] = ("na:gdext-glue", "region:gdext", "L5-region")
OLD["region"] = ("na:other", "region:third", "L5-region")


def require(test, reason):
    if not test:
        raise ValueError(f"{TSV}: {reason}")


def selectors():
    import teamwork_review as m6

    def pinned(path, digest):
        data = path.read_bytes()
        require(hashlib.sha256(data).hexdigest() == digest, f"changed input {path.name}")
        return m6.rows(data)

    gdext, regional = {}, {}
    for r in pinned(m6.OUT, m6.PROJECTION_SHA):
        a = int(r["addr"], 16)
        if (r["audit_set"] == "C" and r["triage_sub"] == "region:gdext"
                and r["audit_depth"] == "automated-screening" and 0x890000 <= a < 0x8c0000):
            require(tuple(r["triage_" + k] for k in ("cls", "sub", "layer")) == OLD["gdext"], hex(a))
            gdext[a] = int(r["fde_start"], 16), int(r["fde_end"], 16)
        if (r["audit_set"] == "C" and r["triage_sub"] == "region:third"
                and r["cluster_id"] == "cl_0558" and r["audit_depth"] == "automated-screening"):
            require(tuple(r["triage_" + k] for k in ("cls", "sub", "layer")) == OLD["region"], hex(a))
            regional[a] = int(r["fde_start"], 16), int(r["fde_end"], 16)
    cli = pinned(FIX / "v3_task_e_clap_regex.tsv",
                 "eaadc23d44a28ae2a742bc26b433d2a591272ad500657369d9bd0cd000ab8c08")
    net = pinned(FIX / "v3_task_e_net.tsv",
                 "615133f3427e02df1d4411a7bc14b39d3a509f402bcab46c34f8d9f41681dc08")

    def unresolved(rows):
        hits = {}
        for r in rows:
            if r["verdict"] == "unknown":
                a = int(r["addr"], 16)
                require(a not in hits, f"duplicate v3 entry {a:#x}")
                hits[a] = a, a + int(r["fde_size"])
        return hits

    pending = unresolved(net)
    require(len(pending) == 118, "v3 network count")
    # Two ASCII tail calls already have independent M6 verdicts.
    for address in (0x6b4480, 0x6b8700):
        require(address in pending, "missing M6 entry")
        del pending[address]

    def group(*prefixes):
        return {a: span for a, span in pending.items() if a >> 16 in prefixes}

    support = group(0x67, 0x6a)
    writers = {a: span for a, span in support.items() if span[1] - a == 471}
    groups = {
        "gdext": gdext,
        "clap": unresolved(cli),
        "http": group(0x6b),
        "runtime": group(0x52, 0x53),
        "io": group(0x6d),
        "net": group(0x59, 0x81),
        "support": {a: span for a, span in support.items() if a not in writers},
        "writers": writers,
        "region": regional,
    }
    covered = [a for k, hits in groups.items() if k != "clap" and OLD[k] == UNKNOWN for a in hits]
    require(len(covered) == len(pending) and set(covered) == set(pending), "v3 network partition")
    require({k: len(v) for k, v in groups.items()} == SIZES, "historical sample sizes")
    return groups


def generate(sources=None, rustc=None):
    from v2_task_d12_calls import LinuxElf, REPO_ROOT
    import clap_calls
    import headers_6b
    import io_6d
    import library_writers
    import net_helpers
    import runtime_calls
    import support_67
    import teamwork_gdext_catalog

    baseline = selectors()
    elf = LinuxElf(REPO_ROOT / ".reference/game/libgraphwarrust.so")
    writers = library_writers.verify(elf, rustc)
    require(set(writers) == set(baseline["writers"]) | set(baseline["region"]), "writers")
    observations = {
        "gdext": teamwork_gdext_catalog.verify(),
        "clap": clap_calls.verify(elf, sources),
        "http": headers_6b.verify(elf, sources),
        "runtime": runtime_calls.verify(elf),
        "io": io_6d.verify(elf, sources),
        "net": net_helpers.verify(elf),
        "support": support_67.verify(elf),
        "writers": {a: writers[a] for a in baseline["writers"]},
        "region": {a: writers[a] for a in baseline["region"]},
    }
    if rustc:
        io_6d.compare_compile(elf, rustc)
    require(observations.keys() == baseline.keys() == PROBES.keys(), "cohort set")
    records = {}
    for cohort, hits in observations.items():
        require(hits.keys() == baseline[cohort].keys(), f"{cohort} sample")
        for addr, (cls, sub, role, mac, note) in hits.items():
            start, end = elf.fde_of(addr)
            require(addr not in records and (start, end) == baseline[cohort][addr],
                    f"duplicate or wrong FDE {addr:#x}")
            records[addr] = (hex(addr), cohort, hex(start), hex(end), *OLD[cohort], cls, sub, role,
                             "观测", "推断", PROBES[cohort], hex(mac) if mac else "-", note)
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter="\t", lineterminator="\n")
    writer.writerow(FIELDS)
    writer.writerows(records[a] for a in sorted(records))
    return buf.getvalue().encode()


def classify(data):
    table = csv.DictReader(io.StringIO(data.decode()), delimiter="\t")
    require(table.fieldnames == FIELDS, "schema")
    out, counts, splits = {}, Counter(), {}
    for r in table:
        require(None not in r and all(v and v.strip() == v and not set("\t\n\r").intersection(v)
                                      for v in r.values()), "empty or malformed field")
        a, lo, hi = (int(r[k], 16) for k in ("addr", "fde_start", "fde_end"))
        group = r["cohort"]
        require(a not in out and lo <= a < hi and hex(a) == r["addr"], f"address or range {a:#x}")
        require(PROBES.get(group) == r["probe"] and
                tuple(r["old_" + k] for k in ("cls", "sub", "layer")) == OLD[group], f"provenance {a:#x}")
        require(r["domain_grade"] == "观测" and r["linux_name_grade"] == "推断"
                and r["cls"] in DOMAIN, f"domain or grade {a:#x}")
        require((lo != a) == (r["sub"] == "dup:ghidra-split"), f"entry vs fragment {a:#x}")
        if lo != a:
            require(r["cls"] == "na:other" and group == "gdext", f"fragment class {a:#x}")
            splits[a] = lo
        counts[group] += 1
        out[a] = dict(cls=r["cls"], sub=r["sub"], layer=PREFIX + group, name=r["role"],
                      attributed="fragment" if lo != a else "entry", module="—",
                      evid=f"观测 入口归属或指令片段，Linux 完整符号名推断。见 fixtures/{TSV} 与 tools/{r['probe']}.py")
    require(counts == SIZES and len(splits) == 4, "cohort or fragment count")
    require(all(lo in out and lo not in splits for lo in splits.values()), "fragment without parent")
    require(list(out) == sorted(out), "entry order")
    require(hashlib.sha256(data).hexdigest() == EXPECTED, "pinned observations changed")
    return out


def entries(root, starts, coverage, previous, manual):
    table = classify((Path(root) / "fixtures" / TSV).read_bytes())
    for a in table:
        require(a in starts and a not in coverage and a not in previous and a not in manual,
                f"entry outside denominator or collision {a:#x}")
    return table


def check_live(expected, data=None):
    from teamwork_review import rows

    if data is None:
        data = (FIX / "global_triage.tsv").read_bytes()
    live = {}
    for r in rows(data):
        if r["layer"].startswith(PREFIX):
            a = int(r["addr"], 16)
            require(a not in live, f"duplicate live entry {a:#x}")
            live[a] = r
    require(live.keys() == expected.keys(), "live address set")
    for a, fields in expected.items():
        require(all(live[a][k] == v for k, v in fields.items()), f"live mismatch {a:#x}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    parser.add_argument("--check-global", action="store_true")
    parser.add_argument("--sources", type=Path, help="check local Cargo registry sources too")
    parser.add_argument("--rustc", type=Path, help="also compare rustc 1.96.0 standard-library samples")
    args = parser.parse_args()
    data = generate(args.sources, args.rustc)
    table = classify(data)
    if args.check_global:
        check_live(table)
    if args.write:
        (FIX / TSV).write_bytes(data)
    else:
        require(data == (FIX / TSV).read_bytes(), "checked observations differ from TSV")
    for c in PROBES:
        print(c, dict(Counter(e["cls"] for e in table.values() if e["layer"] == PREFIX + c)))


if __name__ == "__main__":
    main()
