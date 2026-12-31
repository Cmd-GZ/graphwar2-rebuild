#!/usr/bin/env python3
"""Inventory evidence and check candidate records. A receipt is not a proof."""

from __future__ import annotations

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import pickletools
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
TIER = {"high", "medium", "low"}


def need(ok, message):
    if not ok:
        raise ValueError(message)


def numbered(prefix, count):
    return {f"{prefix}{n:02}" for n in range(1, count + 1)}


def unique(pairs):
    out = {}
    for key, value in pairs:
        need(key not in out, f"duplicate key {key}")
        out[key] = value
    return out


def requirements(doc):
    checks = {}
    for section, prefix, count in (("acceptance", "G", 9), ("review", "R", 4)):
        begin, end = (f"<!-- {section}:{mark} -->" for mark in ("begin", "end"))
        need(doc.count(begin) == doc.count(end) == 1, section)
        lines = doc.split(begin)[1].split(end)[0].strip().splitlines()
        need(len(lines) == 2 + count, f"{section}: missing or extra requirements")
        for line in lines[2:]:
            fields = [s.strip() for s in line.split("|")]
            need(
                len(fields) == 5
                and all(fields[1:4])
                and not fields[0]
                and not fields[4],
                line,
            )
            key = fields[1]
            need(
                key in numbered(prefix, count) and key not in checks,
                f"bad requirement {key}",
            )
            checks[key] = fields[2]
    return checks


def conflicts(doc):
    states = {}
    for line in doc.splitlines():
        need(
            not re.match(r"^\s*(?:\*\*)?C-\d+", line), "missing conflict row delimiter"
        )
        if not line.lstrip().startswith("|"):
            continue
        if line.startswith(("| 编号 |", "|---")):
            continue
        match = re.match(r"^\| \*\*(C-\d{2,})（([^）]+)）\*\* \|", line)
        need(match, f"malformed conflict row: {line[:55]}")
        key, state = match.groups()
        need(key not in states, f"duplicate conflict {key}")
        if key == "C-21":
            state = state.removeprefix("时标，")
        if key == "C-23" and state == "归属已裁决，历史口径保留":
            state = "已关闭"
        status = state.split("，")[0]
        need(status in {"已关闭", "开放", "部分裁决"}, f"{key}: {state}")
        states[key] = status
    need(
        set(states) == numbered("C-", max(43, len(states))),
        "conflict inventory changed",
    )
    return states


def table(root, name, key="addr", fields=None):
    path = (
        root
        / "re"
        / ("docs/coverage-matrix.tsv" if name == "matrix" else f"fixtures/{name}.tsv")
    )
    rows = [
        s.split("\t")
        for s in path.read_text(encoding="utf-8").splitlines()
        if s and not s.startswith("#")
    ]
    need(rows, f"empty {name}")
    if fields is None:
        fields = rows.pop(0)
    need(
        rows and len(fields) == len(set(fields)) and key in fields,
        f"{name}: header or body",
    )
    result = {}
    for i, values in enumerate(rows, 1):
        need(len(values) == len(fields), f"{name} row {i}: wrong width")
        row = dict(zip(fields, values))
        k = row[key]
        if key in {"addr", "android_addr", "fde_start"}:
            need(k == hex(int(k, 16)), f"{name}: invalid key {k}")
        need(k and k not in result, f"{name}: missing or duplicate {k}")
        result[k] = row
    return result


def low_probe_index(root, sizes, second):
    """Only check the assignments. Running the probes requires external samples."""
    from low_fde_groups import DIGEST

    rows = table(root, "low_fde_probes", "fde_start")
    low = {
        k
        for k, row in second.items()
        if row["risk_tier"] == "low" and row["verdict"] == "preclass"
    }
    need(rows.keys() == low, "low FDE probe partition")
    fields = ("fde_start", "fde_end", "history", "probe")
    lines = ["\t".join(fields)]
    for k, row in rows.items():
        end = row["fde_end"]
        need(
            tuple(row) == fields
            and row["fde_start"] == k
            and end == second[k]["fde_end"] == hex(int(k, 16) + sizes[k])
            and int(second[k]["fde_size"]) == sizes[k],
            f"low FDE probe extent {k}",
        )
        lines.append("\t".join(row.values()))
    need(
        sha256(("\n".join(lines) + "\n").encode()).hexdigest() == DIGEST,
        "low FDE probe membership",
    )
    for probe in {row["probe"] for row in rows.values()}:
        need((root / "re/tools" / f"{probe}.py").is_file(), f"missing {probe}")


def unwind(root, linux):
    """Merge the five historical sources by address, retaining the F/H intersection."""
    sizes = {
        a: int(r["size_fde"], 16) for a, r in linux.items() if r["size_fde"] != "—"
    }
    counts = Counter()
    groups = {}
    for name in (
        "c1_intersect",
        "c23_parents",
        "c48_offdenom",
        "f_c5missed",
        "h_missing_fdes",
    ):
        key = "addr" if name in ("c23_parents", "c48_offdenom") else "fde_start"
        group = table(root, "v2_task_" + name, key)
        if name == "c23_parents":
            for a, r in group.items():
                need(r["in_ghidra_13263"] == str(a in linux).lower(), f"C23 {a}")
            group = {a: r for a, r in group.items() if a not in linux}
        groups[name] = set(group)
        counts.update(group.keys())
        for a, r in group.items():
            size = int(r["fde_end"], 16) - int(a, 16)
            need(
                a not in linux and size > 0 and sizes.setdefault(a, size) == size,
                f"{name}: {a}",
            )
    h = groups["h_missing_fdes"]
    dup = h & groups["f_c5missed"]
    need(
        {a: n for a, n in counts.items() if n > 1} == dict.fromkeys(dup, 2),
        "unexpected FDE overlap",
    )
    need(
        (len(sizes), sum(counts.values()), len(counts)) == (13426, 1557, 1545),
        "FDE totals",
    )
    first = table(root, "v3_task_f1_hrest_2hop", "fde_start")
    second = table(root, "v3_task_f2_hrest_rest", "fde_start")
    need(
        not first.keys() & second.keys() and first.keys() | second.keys() == h - dup,
        "H partition",
    )
    need(
        all(
            r["verdict"] in {"resolved", "preclass"} and r["risk_tier"] in TIER
            for r in second.values()
        ),
        "FDE review class",
    )
    pending = Counter(
        r["risk_tier"] for r in second.values() if r["verdict"] == "preclass"
    )
    low_probe_index(root, sizes, second)
    return sizes, pending


def originals(base, linux, sizes):
    # Inspect only the integer opcodes of the pinned export. Never unpickle it.
    blob = (base / "upstream/analysis/funcstarts_ghidra_va.pkl").read_bytes()
    so = base / "game/libgraphwarrust.so"
    need(
        sha256(blob).hexdigest()
        == "b9bba35bbca95ce1040109b0a711cf77d0ff2d678b7e0b5f7220db588df74c3a",
        "Ghidra digest",
    )
    need(
        sha256(so.read_bytes()).hexdigest()
        == "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187",
        "Linux digest",
    )
    keys = [hex(v) for op, v, _ in pickletools.genops(blob) if op.name == "BININT"]
    need(len(keys) == len(linux) and set(keys) == linux.keys(), "Ghidra keys")

    def elf(opt):
        return subprocess.check_output(["readelf", opt, str(so.resolve())], text=True)

    section = re.search(r"\.text\s+PROGBITS\s+(\w+)\s+\w+\s+(\w+)", elf("-SW"))
    need(section, "missing .text")
    lo, n = (int(x, 16) for x in section.groups())
    need(all(lo <= int(a, 16) < lo + n for a in linux), "key outside .text")
    spans = re.findall(r" FDE .*pc=([\da-f]+)\.\.([\da-f]+)", elf("-wF"))
    frames = unique((int(a, 16), int(b, 16)) for a, b in spans)
    need(
        len(frames) == 13430
        and {hex(a): b - a for a, b in frames.items() if lo <= a < lo + n} == sizes,
        "Linux FDE starts or sizes",
    )


def android_inventory(rows, pins):
    # §143 already reviewed these five volume-gated rows. Two are derived,
    # three map to Linux closures. No other unknown inherits that decision.
    legacy = {
        "0x3b0bd8": None,
        "0x46b9f8": None,
        "0x3db8a8": "0x4661a0",
        "0x4820a8": "0x44e8f0",
        "0x4cef94": "0x4d2600",
    }
    groups = {}
    n = 0
    review = []
    unknown = set()
    for addr, r in rows.items():
        state = r["verdict"]
        if state in {"denom:in", "na:gdext-glue", "na:other"}:
            continue
        if state == "unknown":
            if addr in legacy:
                unknown.add(addr)
                k = legacy[addr]
                need(
                    r["subclass"] == "volume-gate"
                    and (
                        k is None
                        or k in pins
                        and k in r["linux_pair"].removeprefix("K-join:").split(";")
                    ),
                    addr,
                )
            else:
                review.append(addr)
            continue
        match, _, denom = state.partition("/")
        need(
            denom == "denom:no-loc"
            and match
            in {"implemented", "implemented-alt", "scaffold-only", "real-missing"},
            addr,
        )
        group = r["src_fn_group"]
        decision = (match, r["subclass"], r["ours_src"])
        need(
            group not in ("", "—") and groups.setdefault(group, decision) == decision,
            f"Android group {group}",
        )
        n += 1
    need(unknown == legacy.keys(), "review Android volume-gate dispositions")
    for group, (match, kind, source) in groups.items():
        if (
            match != "implemented"
            or source in ("", "—")
            or kind
            not in {
                "no-loc:inherent",
                "no-loc:trait",
                "no-loc:typed-anchor",
                "no-loc:free",
                "no-loc:layered",
            }
        ):
            review.append(group)
    return n, len(groups), review


def inventory(root, reference=None):
    docs = root / "re/docs"
    checks = requirements((docs / "ACCEPTANCE.md").read_text(encoding="utf-8"))
    issues = conflicts((docs / "CONFLICTS.md").read_text(encoding="utf-8"))
    gaps = table(root, "v3_source_gaps", "gap_id")
    need(set(gaps) == numbered("SG-", max(11, len(gaps))), "SG inventory changed")
    for key, row in gaps.items():
        state = row["status"]
        need(
            state
            in {
                "open-src-fix",
                "open-platform-limited",
                "closed-after-v3",
                "closed-in-3b9e203c",
                "closed-in-v3",
            },
            f"{key}: {state}",
        )
        issues[key] = "开放" if state.startswith("open-") else "已关闭"

    modules = table(root, "matrix", "module")
    files = list((root / "src").iterdir())
    need(
        Counter(r["scope"] for r in modules.values()) == {"graphwar": 66, "other": 16}
        and all(p.is_file() and not p.is_symlink() for p in files)
        and {p.name for p in files} == modules.keys() | {"lib.rs"}
        and all(r["ours_file"] == "src/" + m for m, r in modules.items()),
        "module set",
    )
    linux = table(root, "global_triage")
    hard = table(root, "function_coverage", 0, range(16))
    need(
        len(linux) == 13263
        and len(hard) == 527
        and {a for a, r in linux.items() if r["attributed"] == "hard"} == hard.keys(),
        "Linux or location population",
    )
    counts = Counter(r["cls"] for r in linux.values())
    need(
        set(counts)
        <= {
            "na:std-mono",
            "na:gdext-glue",
            "na:other",
            "implemented",
            "unknown",
            "real-missing",
        },
        "unexpected Linux class",
    )
    missing = [a for a, r in linux.items() if r["cls"] in {"real-missing", "unknown"}]
    pins = {a: r[5].partition("(")[0] for a, r in hard.items() if r[6] == "F1"}
    need(
        pins.keys()
        == {
            a
            for a, r in linux.items()
            if r["cls"] == "implemented" and r["sub"] == "F1"
        },
        "F1 dispositions",
    )
    for addr, r in hard.items():
        need(r[6] in {"F1", "F2", "F3", "F4"}, f"location grade {addr}")
        if (
            r[6] != "F1"
            and not (
                r[6] == "F3"
                and r[13].startswith("na:")
                and linux[addr]["cls"].startswith("na:")
            )
            and addr not in missing
        ):
            missing.append(addr)
    mult = Counter(pins.values())
    shared = table(root, "shared_entries")
    need(
        {a: r["pin"] for a, r in shared.items()}
        == {a: p for a, p in pins.items() if mult[p] > 1},
        "shared entries",
    )
    android = table(root, "denom_outside", "android_addr")
    need(len(android) == 1244, "Android inventory")
    n, groups, android_pending = android_inventory(android, pins)
    team = table(root, "teamwork_coverage")
    weak = {a for a, r in linux.items() if r["layer"] in {"L4-prop", "L5-region"}}
    need(weak <= team.keys() <= linux.keys() and len(team) == 6099, "regional evidence")
    known = {
        "confirmed-game-gap",
        "confirmed-game-covered",
        "confirmed-non-game",
        "unverified-screened",
    }
    need(
        all(
            r["audit_verdict"] in known
            and (
                r["risk_tier"] in TIER
                or (addr == "0x438830" and r["risk_tier"] == "calibration-excluded")
            )
            for addr, r in team.items()
        ),
        "Teamwork audit verdict",
    )
    need(
        {k for k, r in team.items() if r["audit_verdict"] == "confirmed-game-gap"}
        == {"0x525f60"},
        "review SG-01 correspondence",
    )
    screened = Counter(
        team[a]["risk_tier"]
        for a in weak
        if team[a]["audit_verdict"] == "unverified-screened"
    )
    need(screened.keys() <= TIER, "regional risk")
    sizes, pending = unwind(root, linux)
    if reference is not None:
        originals(reference, linux, sizes)
    incomplete = [k for k, state in issues.items() if state != "已关闭"]
    lines = [
        f"modules {len(modules)} | Linux .text {len(linux)} | implemented {counts['implemented']}",
        f"F1 {len(pins)}/{len(hard)} | unique pins {len(mult)} | shared {len(set(r['pin'] for r in shared.values()))} ({len(shared)} rows)",
        f"Android no-loc {n} entries in {groups} groups | §143 reviewed 5 volume-gated rows",
        f"Android review ({len(android_pending)}): {' '.join(android_pending)}",
        f".text FDE {len(sizes)} | common {len(linux.keys() & sizes.keys())} | outside {len(sizes.keys() - linux.keys())}",
        f"V3 F2 preclass {sum(pending.values())} {dict(pending)} | regional screening only {sum(screened.values())} {dict(screened)}",
        f"Low FDE assignments {pending['low']} | probe execution NOT RUN",
        "Linux reference: " + ("keys and FDE verified" if reference else "NOT RUN"),
    ]
    for prefix, state in (("C-", "开放"), ("C-", "部分裁决"), ("SG-", "开放")):
        ids = [k for k, s in issues.items() if s == state and k.startswith(prefix)]
        lines.append(f"{prefix} {state} ({len(ids)}): {' '.join(ids)}")
    lines.append(
        f"unknown or missing Linux entries ({len(missing)}): {' '.join(missing)}"
    )
    lines.extend(f"{key}  {name}" for key, name in checks.items())
    return checks, incomplete + missing + android_pending, lines


def revision(root):
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root, text=True).strip()

    need(
        not git("status", "--porcelain", "--untracked-files=no"), "dirty tracked files"
    )
    need(
        not git(
            "ls-files",
            "--others",
            "--exclude-standard",
            "--",
            ".",
            ":(exclude).codex-attachments/**",
        ),
        "untracked project files",
    )
    return git("rev-parse", "--verify", "HEAD")


FIELDS = ("decision", "command", "source", "result", "reopen", "report", "sha256")


def template(commit, checks):
    return {
        "revision": commit,
        "checks": {k: dict.fromkeys(FIELDS, "") for k in checks},
    }


def verify_review(path, commit, checks):
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)
    need(
        isinstance(data, dict)
        and data.keys() == {"revision", "checks"}
        and data["revision"] == commit,
        "wrong review revision or schema",
    )
    entries = data["checks"]
    need(
        isinstance(entries, dict) and entries.keys() == checks.keys(),
        "wrong review IDs",
    )
    folder = path.resolve().parent
    used = set()
    for key, item in entries.items():
        need(isinstance(item, dict), f"{key}: invalid record")
        decision = item.get("decision")
        extra = {
            "verified": (),
            "bounded": ("alternatives",),
            "exception": ("approval", "impact"),
        }
        need(
            isinstance(decision, str)
            and decision in extra
            and (key.startswith("R") or decision == "verified"),
            f"{key}: decision",
        )
        need(
            item.keys() == set(FIELDS + extra[decision])
            and all(isinstance(v, str) and v.strip() for v in item.values()),
            f"{key}: evidence required",
        )
        name = Path(item["report"])
        need(not name.is_absolute() and ".." not in name.parts, f"{key}: report path")
        report = (folder / name).resolve(strict=True)
        need(
            report.is_relative_to(folder)
            and report.is_file()
            and report != path.resolve(),
            f"{key}: not a local report",
        )
        blob = report.read_bytes()
        digest = sha256(blob).hexdigest()
        need(
            blob.strip() and digest == item["sha256"] and digest not in used,
            f"{key}: empty, changed or repeated report",
        )
        used.add(digest)


def main(argv=None, root=ROOT):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--inventory", action="store_true", help="list evidence and outstanding issues"
    )
    mode.add_argument(
        "--template",
        action="store_true",
        help="write an empty review form for clean HEAD to stdout",
    )
    mode.add_argument(
        "--require-ready",
        action="store_true",
        help="require a complete packet for human review",
    )
    parser.add_argument("--originals", type=Path, metavar="REFERENCE")
    parser.add_argument("--review", type=Path, metavar="FILE")
    args = parser.parse_args(argv)
    if args.review and not args.require_ready:
        parser.error("--review requires --require-ready")
    try:
        checks, pending, lines = inventory(root, args.originals)
        if args.template:
            print(json.dumps(template(revision(root), checks), indent=2))
            return 0
        print(*lines, sep="\n")
        if args.review:
            verify_review(args.review, revision(root), checks)
        if not args.require_ready:
            print("INVENTORY ONLY — no acceptance decision")
            return 0
        missing = [
            name
            for name, value in (
                ("--originals", args.originals),
                ("--review", args.review),
            )
            if not value
        ]
        if pending or missing:
            print("NOT READY:", *pending, *missing)
            return 1
        print("Packet complete for human review. Equivalence has not been certified.")
        return 0
    except (ValueError, KeyError, OSError, subprocess.CalledProcessError) as e:
        print(f"acceptance input error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
