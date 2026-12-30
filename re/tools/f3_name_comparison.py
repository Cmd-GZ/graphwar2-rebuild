#!/usr/bin/env python3
"""Separate naming, candidate filtering and label drift in the historical P1 score."""

import argparse
from collections import Counter
from copy import copy
from hashlib import sha256
from pathlib import Path

from desktop_history import releases
import f3_na_accept as accept
import f3_unjudgeable as original


def require(ok, message):
    if not ok:
        raise ValueError(message)


def check_inputs():
    inventory = releases()
    inputs = {
        original.TW.DEFAULT_LINUX: inventory["l60"]["rust_sha256"],
        original.TW.DEFAULT_WIN: inventory["w60"]["rust_sha256"],
        original.TW.DEFAULT_WIN_OLD: inventory["w50"]["rust_sha256"],
        original.TW.DEFAULT_ANDROID:
            "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
        original.SM.DEFAULT_FUNCSTARTS:
            "b9bba35bbca95ce1040109b0a711cf77d0ff2d678b7e0b5f7220db588df74c3a",
    }
    for path, expected in inputs.items():
        require(sha256(Path(path).read_bytes()).hexdigest() == expected, f"unexpected {path}")
    v2 = Path(original.V2_TSV).read_text(encoding="utf-8")
    require(sha256(v2.encode()).hexdigest() ==
            "c983203c8b41740436c487633820de9eb67eec69cfccd95df3746b77c1d1244f",
            "historical P1 labels changed")


def spelling(name, normalize, exclude):
    kind = accept.name_class(name)
    if exclude and kind in {"std", "engine"}:
        return None
    if normalize and kind == "game" and name.startswith("<") and " as " in name:
        key = original.SM.name_key(name)
        if key:
            return "::".join(part for part in key if part)
    return accept._norm_cmp(name)


def variant(world, names, normalize, exclude):
    result = copy(world)
    result.raw = {
        tag: {addr: sorted({s for n in ns if (s := spelling(n, normalize, exclude))})
              for addr, ns in symbols.items()}
        for tag, symbols in names.items()
    }
    return result


def score(world, labels):
    rows = original.control_p1(world, labels, verbose=False)
    results = {r["va"]: ("hit" if r["rule_hit"] else "wrong" if r["rule_wrong"] else "silent")
               for r in rows}
    require(len(rows) == len(labels) and results.keys() == labels.keys(), "incomplete P1 cohort")
    return results, accept._p1_summary(rows)


def totals(results):
    counts = Counter(results.values())
    return tuple(counts[k] for k in ("hit", "wrong", "silent"))


def contrast(results):
    base = results["baseline"]
    mixed = results["mixed"]
    lost = {va for va in base if base[va] == "hit" and mixed[va] == "wrong"}
    extra = {va for va in base if base[va] == "silent" and mixed[va] == "wrong"}
    require(len(lost) == 23 and extra == {0x437CE0}, "unexpected hit or silent transitions")
    for key, corrected, filtered in (("mixed", False, False), ("filtered", False, True),
                                     ("normalized", True, False), ("both", True, True)):
        expected = dict(base)
        if not corrected:
            expected.update(dict.fromkeys(lost, "wrong"))
        if not filtered:
            expected.update(dict.fromkeys(extra, "wrong"))
        require(results[key] == expected, f"unexpected address-level transition in {key}")
    return lost


def check_sources(world, names, labels, lost, detail):
    """Trace the post-size-filter candidates back to their unmodified names."""
    witnesses = Counter()
    library = set()
    for va in sorted(lost | {0x437CE0}):
        for tag in ("android", "win", "win_old"):
            for name, places in world.cand(tag, va).items():
                for addr, _, _ in places:
                    raw = [n for n in names[tag][addr] if accept._norm_cmp(n) == name]
                    require(raw, f"untraced {tag} {addr:#x}")
                    if va in lost:
                        require(all(spelling(n, True, False) == labels[va] != name for n in raw),
                                f"not explained by trait spelling at {va:#x}")
                        witnesses[tag] += 1
                    else:
                        library.add((tag, addr, name))
                    if detail:
                        print(hex(va), tag, hex(addr), name, "=>", labels[va])
    require(witnesses == {"android": 23, "win": 22, "win_old": 7}, f"trait witnesses: {witnesses}")
    wrapper = "std::sys::backtrace::__rust_begin_short_backtrace"
    require(library == {("android", 0x48E130, wrapper), ("win", 0x1801850F0, wrapper)},
            "unexpected backtrace witnesses")
    print("trait labels", len(lost), "candidate references", dict(witnesses))


def check(detail=False):
    check_inputs()
    world = original.World(False)
    names = accept.build_name_index(world)
    labels = original.read_v2_truth()
    base, mixed = accept.control_p1_allnames(world, names)
    results = {}
    results["baseline"], summary = score(world, labels)
    require(summary == base and totals(results["baseline"]) == (305, 2, 5), "T121 baseline changed")
    worlds = {key: variant(world, names, norm, exclude)
              for key, norm, exclude in (("mixed", False, False), ("filtered", False, True),
                                         ("normalized", True, False), ("both", True, True))}
    for key, w in worlds.items():
        results[key], summary = score(w, labels)
        if key == "mixed":
            require(summary == mixed, "mismatch with historical R7")
    for key, rows in results.items():
        print("v2", key, *totals(rows))
    lost = contrast(results)
    check_sources(worlds["mixed"], names, labels, lost, detail)

    # Relabelling measures agreement only. It cannot supply independent truth.
    current = {int(f[0], 16): f[1].replace(".rs::", "::") for f in accept.coverage_rows()}
    revised = {va: current[va] for va in labels}
    changes = {va for va in labels if labels[va] != revised[va]}
    updated, _ = score(worlds["both"], revised)
    print("current labels, both", *totals(updated))
    for va in sorted(changes):
        print(hex(va), labels[va], "=>", revised[va])
    require(changes == {0x4782F0, 0x465870, 0x4783F0, 0x437CE0}, "review changed P1 labels")
    expected = dict(results["both"])
    expected[0x4782F0] = expected[0x465870] = "hit"
    require(updated == expected and totals(updated) == (307, 0, 5), "review current agreement")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--detail", action="store_true")
    check(parser.parse_args().detail)
