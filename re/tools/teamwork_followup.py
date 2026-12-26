#!/usr/bin/env python3
"""Resolve flagged M6 B and nearby C entries using original Linux and Mac code.

Only the frozen sample selects B/C. Two tail-call targets and a mislabeled
status table are outside that sample. The live ledger is an optional output
check, never a source of labels. No private Teamwork directory is needed.
"""
import argparse
from collections import Counter
import csv
import hashlib
import io
from pathlib import Path

FIX = Path(__file__).resolve().parents[1] / "fixtures"
TSV = "teamwork_followup.tsv"
FIELDS = ("addr cohort fde_end old_cls old_sub old_layer cls sub role domain_grade "
          "linux_name_grade probe mac_x64 evidence").split()
EXTRAS = {
    0x6b4480: ("unknown", "no-evidence", "L-none"),
    0x6b8700: ("unknown", "no-evidence", "L-none"),
    0x6db8d0: ("na:gdext-glue", "str-godot", "L3-str"),
}
LAYER = {"B": "L6-m6-b", "C": "L6-m6-c", "extra": "L6-m6-extra"}
DOMAIN = {"na:other", "na:std-mono", "na:gdext-glue"}
# A change to the accepted projection requires a fresh binary review.
SHA = "222f8566962519387d8289364d5406c837cbaeeb092273e02c4bb64a7ad619a9"


def require(condition, context):
    if not condition:
        raise ValueError(f"{TSV}: {context}")


def projection():
    import teamwork_review as m6

    data = m6.OUT.read_bytes()
    require(hashlib.sha256(data).hexdigest() == m6.PROJECTION_SHA, "M6 selector checksum")
    selected = {}
    for row in m6.rows(data):
        a = int(row["addr"], 16)
        if row["cross_module"] == "yes":
            require(row["audit_set"] == "B", f"unexpected flag {a:#x}")
        elif not (row["audit_set"] == "C" and row["triage_sub"] == "region:gdext"
                  and row["audit_depth"] == "automated-screening" and 0x440000 <= a < 0x450000):
            continue
        require(a not in selected and a not in EXTRAS, f"duplicate input {a:#x}")
        selected[a] = row
    require(Counter(r["audit_set"] for r in selected.values()) == {"B": 92, "C": 9}, "selection")
    net = m6.rows((FIX / "v3_task_e_net.tsv").read_bytes())
    pending = {int(r["addr"], 16) for r in net if r["verdict"] == "unknown"}
    require({0x6b4480, 0x6b8700} <= pending, "v3 network baseline")
    return selected


def observe(elf, rustc, sources):
    import teamwork_game_drops as game
    import teamwork_gdext_near as near
    import teamwork_http_headers as headers
    import teamwork_io as streams
    import teamwork_std_oracle as std
    import teamwork_storage as storage

    records = {}

    def add(probe, a, cls, sub, role, detail, mac=None):
        require(a not in records, f"overlap at {a:#x}")
        records[a] = (cls, sub, role, "观测", "推断", probe, hex(mac) if mac else "-", detail)

    std.run(elf)
    if rustc:
        std.compare_compile(elf, rustc)
    for a, (caller, guard, tail) in zip(std.ASCII, std.WRAPPERS, strict=True):
        add("std_oracle", a, "na:std-mono", "spec-str", "<[u8]>::eq_ignore_ascii_case_chunks::<16>",
            f"wrapper {caller:#x}, <=15 branch after {guard:#x}, jmp {tail:#x}; six vector loads; "
            "mismatch at each position and 256 case pairs")
    for a in std.KIND:
        add("std_oracle", a, "na:std-mono", "spec-io", "std::io::Error::kind",
            "four tags, OS codes including 2/11/98; 192 B copies")
    for a in std.DROP:
        add("std_oracle", a, "na:other", "drop-glue", "core::ptr::drop_in_place::<std::io::Error> [by-value]",
            "four tags; tag 1 frees payload then owner; 172 B copies")
    for a in std.TRIM:
        add("std_oracle", a, "na:std-mono", "spec-str", "str::trim [Unicode whitespace]",
            "UTF-8 subslices including U+2003, U+00A0; U+200B and U+001C controls; 663 B copies")
    add("std_oracle", std.FLOOR, "na:std-mono", "spec-float", "floor [f64]",
        "0x3f11e0 via 0x9bb280; -1.25 -> -2, signed zero, negative subnormal")
    add("std_oracle", std.SORT, "na:std-mono", "spec-sort",
        "core::slice::sort::shared::smallsort::insertion_sort_shift_left [8 B stride, u8 key]",
        "prefix 2; stable equal keys at 1/4; generic element type not fixed")
    for a, (cls, sub, role, evidence) in storage.verify(elf).items():
        add("storage", a, cls, sub, role, evidence)

    anchors = {row[0]: (row[2], row[3], row[5]) for row in game.UI}
    for a, role in game.verify_game_drops(elf).items():
        if a == game.EVENT:
            evidence = "0x5041b0 -> 0x37b940; 74 tags + 2 niches vs 0x3c9950"
        else:
            caller, table, anchor = anchors[role.removeprefix("graphwarrust::")]
            evidence = (f"class {caller:#x}; table {table:#x} -> {anchor:#x}; "
                        "shared and final field releases")
        add("game_drops", a, "na:other", "drop-glue", f"core::ptr::drop_in_place::<{role}>", evidence)
    for a, (cls, sub, name, mac) in headers.verify(elf).items():
        _, _, sites, count, pc, mc, *_ = headers.SITES[a]
        add("http_headers", a, cls, sub, name,
            f"direct sites/callers {sites}/{count}, Linux {pc:#x} and Mac {mc:#x}; "
            "operand/branch shapes vs reference controls", mac)
    io_notes = {
        0x6d1340: "Write::write_all with Encoder; partial progress, retry and error",
        0x6d1690: "SequentialReader cleanup via 0x6d1697",
        0x6d23a0: "Read table 0x974da0 +32; vectored Decoder",
        0x6d2450: "Read table 0x974d48 +32; vectored EqualReader",
        0x6d2540: "Read table 0x974d48 +24; scalar EqualReader",
        0x6d2600: "Read table 0x974da0 +24; scalar Decoder",
        0x862d20: "clap name generation; separator at 0x29a9c4",
    }
    for a, (cls, sub, role, mac) in streams.verify(elf, sources).items():
        add("io", a, cls, sub, role, io_notes[a], mac)
    for a, (cls, sub, role, mac, detail) in near.verify().items():
        add("gdext_near", a, cls, sub, role, detail, mac)
    return records


def generate(elf, rustc=None, sources=None):
    selected = projection()
    records = observe(elf, rustc, sources)
    diff = records.keys() ^ (selected.keys() | EXTRAS.keys())
    require(not diff, f"uncovered or extra: {sorted(map(hex, diff))}")
    buf = io.StringIO()
    writer = csv.writer(buf, delimiter="\t", lineterminator="\n")
    writer.writerow(FIELDS)
    for a, result in sorted(records.items()):
        lo, hi = elf.fde_of(a)
        require(lo == a, f"not a full FDE: {a:#x}")
        if a in selected:
            r = selected[a]
            cohort = r["audit_set"]
            old = [r["triage_" + k] for k in ("cls", "sub", "layer")]
            require((hex(lo), hex(hi)) == (r["fde_start"], r["fde_end"]), f"M6 FDE {a:#x}")
        else:
            cohort, old = "extra", EXTRAS[a]
        writer.writerow([hex(a), cohort, hex(hi), *old, *result])
    return buf.getvalue().encode()


def classify(data):
    """Translate the verified evidence only. No Capstone or Unicorn needed to load the table."""
    reader = csv.DictReader(io.StringIO(data.decode()), delimiter="\t")
    require(reader.fieldnames == FIELDS, "schema")
    out = {}
    counts = Counter()
    for r in reader:
        require(None not in r and all(v and v.strip() == v and not set("\t\n\r").intersection(v)
                                      for v in r.values()), "empty or malformed field")
        a = int(r["addr"], 16)
        cohort = r["cohort"]
        require(a not in out and hex(a) == r["addr"] and cohort in LAYER
                and (a in EXTRAS) == (cohort == "extra"), f"duplicate or misplaced row {a:#x}")
        require(r["cls"] in DOMAIN and r["domain_grade"] == "观测"
                and r["linux_name_grade"] == "推断", f"scope or grade {a:#x}")
        counts[cohort] += 1
        out[a] = dict(cls=r["cls"], sub=r["sub"], layer=LAYER[cohort], name=r["role"],
                      attributed="entry", module="—",
                      evid=f"观测 行为与归类，Linux 完整符号名推断。见 fixtures/{TSV} 与 tools/teamwork_{r['probe']}.py")
    require(counts == {"B": 92, "C": 9, "extra": 3}, "cohort sizes")
    require(hashlib.sha256(data).hexdigest() == SHA, "pinned projection changed")
    return out


def entries(root, starts, coverage, previous, manual):
    out = classify((Path(root) / "fixtures" / TSV).read_bytes())
    for a in out:
        require(a in starts and a not in coverage and a not in previous and a not in manual,
                f"entry outside denominator or collision {a:#x}")
    return out


def check_live(expected):
    from teamwork_review import rows

    live = rows((FIX / "global_triage.tsv").read_bytes())
    actual = {int(r["addr"], 16): r for r in live if r["layer"].startswith("L6-m6-")}
    require(actual.keys() == expected.keys(), "live M6 address set")
    for a, fields in expected.items():
        require(all(actual[a][k] == v for k, v in fields.items()), f"live ledger mismatch {a:#x}")


def main():
    from v2_task_d12_calls import LinuxElf, REPO_ROOT

    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    parser.add_argument("--check-global", action="store_true", help="also verify live global_triage.tsv")
    parser.add_argument("--rustc", type=Path, help="additional comparison with Linux rustc 1.96.0")
    parser.add_argument("--sources", type=Path, help="also verify six local Cargo source files")
    args = parser.parse_args()
    data = generate(LinuxElf(REPO_ROOT / ".reference/game/libgraphwarrust.so"), args.rustc, args.sources)
    table = classify(data)
    if args.check_global:
        check_live(table)
    if args.write:
        (FIX / TSV).write_bytes(data)
    else:
        require(data == (FIX / TSV).read_bytes(), "regenerate after evidence review")
    for cohort, layer in LAYER.items():
        print(cohort, dict(Counter(e["cls"] for e in table.values() if e["layer"] == layer)))


if __name__ == "__main__":
    main()
