#!/usr/bin/env python3
"""Recompute the July 2024 Linux name census without copying any game bytes."""

import argparse
import hashlib
import re
import subprocess
from collections import Counter, defaultdict
from pathlib import Path
from typing import NamedTuple

import coverage_matrix as cm
import function_coverage as fc
import macos_history as mh
import macos_symbols as ms

RE = Path(__file__).resolve().parents[1]
ROOT = RE.parent
REF = ROOT / ".reference"
OLD = REF / "steam/2024-07-30/libgraphwarrust.so"
MIDDLE = REF / "steam/2026-08-19/libgraphwarrust.so"
ANDROID = REF / "steam/android-2.0.60/libgraphwarrust.so"
WIN24 = REF / "steam/2024-07-30-windows/graphwarrust.dll"
WIN60 = REF / "windows/graphwarrust-2.0.60.dll"
EARLY = REF / "windows/graphwarrust-early2026.dll"
LINUX = REF / "game/libgraphwarrust.so"
SHA = {
    OLD: "6eee7bb855d7fc46f6c9e9bb90bb233100b157e10b27c06c8fb9ba07e510db29",
    MIDDLE: "1fe7a7a3f24d8dc7daf19f122fb2c4d57b08127460823cd589726b1f1d6db5c4",
    ANDROID: "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df",
    WIN24: "05c1830b2449e92b48c036bcbab5213e393c7ec90c817ea44dc3f9cd743a0540",
    WIN60: "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8",
    LINUX: "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187",
}
MODULE = re.compile(r"\bgraphwarrust::([a-z][a-z0-9_]*)::")
TYPE = re.compile(r"\bgraphwarrust::([a-z][a-z0-9_]*)::([A-Z]\w*)")
DIRECT = re.compile(r"graphwarrust::([a-z]\w*)::(?:([A-Z]\w*)::)?(\w+)")
DERIVED = re.compile(
    r"graphwarrust::([a-z]\w*)::([A-Z]\w*)::(\w+)::(panic_cold_explicit|(?:\{\{closure\}\}(?:::)?)+)"
)


def check(ok, message):
    if not ok:
        raise ValueError(message)


def pinned(path):
    check(hashlib.sha256(path.read_bytes()).hexdigest() == SHA[path], path)


def command(*args, data=None):
    return subprocess.run(args, input=data, capture_output=True, check=True, text=True).stdout


class Symbol(NamedTuple):
    addr: int
    size: int
    kind: str
    name: str


def demangle(items):
    text = command("c++filt", "-s", "rust", data="".join(i[-1] + "\n" for i in items))
    for (addr, size, kind, _), line in zip(items, text.splitlines(), strict=True):
        name = re.sub(r"::h[0-9a-f]{16}$", "", ms.normalize_path(line))
        check(not name.startswith(("_R", "_ZN")), "need GNU c++filt with rust demangling")
        yield Symbol(addr, size, kind, name)


def elf(path):
    """Only defined FUNC / OBJECT entries in .symtab. Include LOCAL. Exclude .dynsym."""
    pinned(path)
    text = command("readelf", "-sW", path)
    section = text.split("Symbol table '.symtab' contains ")
    check(len(section) == 2, "expected one .symtab")
    items = []
    for line in section[1].split("Symbol table '", 1)[0].splitlines():
        fields = line.split()
        if len(fields) < 8 or fields[3] not in ("FUNC", "OBJECT") or fields[6] == "UND":
            continue
        if "graphwarrust" not in fields[7]:
            continue
        check(fields[7].startswith("_ZN"), "review symbol encoding")
        items.append((int(fields[1], 16), int(fields[2], 0), fields[3], fields[7]))
    return sorted(demangle(items))


def pe(path):
    pinned(path)
    raw = command("nm", "-n", "--defined-only", path)
    text = re.findall(r"^([0-9a-f]+) [tT] (\S*graphwarrust\S*)$", raw, re.M)
    check(text, "missing COFF .text symbols")
    return sorted(demangle([(int(addr, 16), 0, "FUNC", name) for addr, name in text]))


def modules(symbols, funcs_only):
    return {m for s in symbols if not funcs_only or s.kind == "FUNC" for m in MODULE.findall(s.name)}


def types(names):
    # Type-shaped path segments only. Avoid data/static names in unrelated modules.
    return {t for n in names for t in TYPE.findall(n) if not t[1].isupper()}


def groups(symbols):
    table = defaultdict(lambda: defaultdict(set))
    for s in symbols:
        if s.kind != "FUNC":
            continue
        if m := DIRECT.fullmatch(s.name):
            table[m[1], m[2] or "_", m[3]]["direct"].add(s.addr)
        elif m := DERIVED.fullmatch(s.name):
            label = "cold" if m[4] == "panic_cold_explicit" else "closure"
            table[m[1], m[2], m[3]][label].add(s.addr)
        elif s.name.startswith("graphwarrust::"):
            check(
                "::_::<impl serde::" in s.name or "::_::__init::__inner_init" in s.name,
                f"unrecognized project symbol {s}",
            )
    return table


def direct_keys(table):
    return {k for k, v in table.items() if v.get("direct")}


def mac_keys(path):
    # Count direct, inherent project methods separately from trait impls and closures.
    if m := re.fullmatch(r"graphwarrust::([a-z]\w*)::(\w+)", path):
        return m[1], "_", m[2]
    if m := re.fullmatch(r"<graphwarrust::([a-z]\w*)::(\w+)>::(\w+)(?:::<.*>)?", path):
        return m.groups()
    return None


def source():
    methods = defaultdict(list)
    decl = set()
    for path in sorted((ROOT / "src").glob("*.rs")):
        for fn in fc.scan_file(str(path))[0]:
            if not fn.is_test and fn.has_body and not fn.is_local and not fn.impl_trait:
                methods[path.stem, fn.impl_type or "_", fn.name].append(fn.line)
        src = fc.strip_and_comments(path.read_text())[0]
        decl.update(
            (path.stem, s) for s in re.findall(r"\b(?:struct|enum|type|trait)\s+([A-Z]\w*)\b", src)
        )
    return methods, decl


def tsv(rows):
    return "".join("\t".join(map(str, row)) + "\n" for row in rows)


def module_table(old, android, mac):
    data = (RE / "docs/02-module-map.md").read_text().split("#### A.", 1)[1]
    rows = re.findall(r"^\| `(\w+)` \| (\d+) \| ([^|]+) \| (\d+) \|", data, re.M)
    legacy, objs, archived_names = Counter(), Counter(), defaultdict(set)
    kinds = Counter()
    old_any, old_func, target = modules(old, False), modules(old, True), modules(android, False)
    check(len(rows) == len({r[0] for r in rows}) == 78, "need 78 archived rows")
    check(old_func == {r[0] for r in rows}, "historical name set differs")
    check(old_any - old_func == {"graphwar_id_maker"}, "static-only module")
    check(
        len(target) == 82
        and old_any < target
        and target - old_any == {"graphwar_version", "graphwar_ban_list", "graphwar_crash_reporter"},
        "target delta",
    )
    check(
        len([s for s in old if "graphwarrust::GraphwarExtension" in s.name]) == 1, "crate type control"
    )
    for s in old:
        m = MODULE.match(s.name)
        if not m:
            continue
        key = m[1]
        if s.kind == "OBJECT":
            objs[key] += 1
            continue
        if "::_::<impl serde::" in s.name:
            kinds["serde"] += 1
            continue
        legacy[key] += 1
        if "::_::__init::__inner_init" in s.name:
            kinds["gd_init"] += 1
        elif "{{closure}}" in s.name:
            kinds["closure"] += 1
        else:
            kinds["cold" if s.name.endswith("::panic_cold_explicit") else "direct"] += 1
            # Reproduction ONLY: strip the cold suffix and collapse owner names.
            archived_names[key].add(s.name.removesuffix("::panic_cold_explicit").split("::")[-1])
    check(kinds == dict(direct=515, cold=36, closure=105, gd_init=36, serde=13), kinds)
    old_types = types(s.name for s in old if s.kind == "FUNC")
    check(len(old_types) == 184, old_types)
    for module, count, names, methods in rows:
        check(legacy[module] == int(count), f"{module} legacy functions")
        check(len(archived_names[module]) == int(methods), f"{module} legacy leaves")
        recorded = set(re.findall(r"`(\w+)`", names))
        actual = {t for m, t in old_types if m == module}
        if module == "graphwar_event":
            check(names.startswith("73 ") and len(actual) == 73, "event type count")
        else:
            check(actual == recorded, f"{module} types {actual} != {recorded}")
    check(sum(legacy.values()) == 692 and len(legacy) == 76, legacy)
    check(sum(map(len, archived_names.values())) == 387, archived_names)
    check(sum(objs.values()) == 37, objs)
    check({p.stem for p in (ROOT / "src").glob("*.rs")} == target | {"lib"}, "current modules")
    check(
        {
            r["module"].removesuffix(".rs")
            for r in mh.tsv("module_denom_audit.tsv")
            if r["android"] == "yes"
        }
        == target,
        "Android manifest",
    )
    # Keep crate-root types out of the module count.
    projection = cm.android_symtab_modules(OLD)
    snd = cm.android_symtab_modules(ANDROID)
    check(projection and snd, "readelf and Rust demangling required")
    check("GraphwarExtension.rs" not in projection, "crate-root type counted as module")
    check(set(snd) == {m + ".rs" for m in target}, "target projection")
    check(
        sum(d["func"] for d in projection.values()) == 705
        and sum(d["obj"] for d in projection.values()) == 37,
        "projection totals",
    )
    check(set(projection) == {m + ".rs" for m in old_any}, "root marker")
    print("Linux 2024 78 archived rows, 76 projected owners, 692 FUNC, 387 leaves, 184 type names")
    print(
        "Including OBJECT:",
        len(old_any),
        "modules. 2.0.60 Android:",
        len(target),
        "modules. Extra in Android:",
        sorted(target - old_any),
    )
    result = [
        (
            "module",
            "historical_FUNC_appearance",
            "historical_projected_FUNC",
            "historical_leaf_names",
            "historical_type_names",
            "strict_FUNC",
            "strict_OBJECT",
            "android_FUNC",
            "android_OBJECT",
            "macOS_any_position",
        )
    ]
    for k in sorted(target):
        d = projection.get(k + ".rs", {})
        a = snd[k + ".rs"]
        x = ",".join(v for v, mods in mac.items() if k in mods)
        result.append(
            (
                k,
                int(k in old_func),
                legacy[k],
                len(archived_names[k]),
                ",".join(sorted(t for m, t in old_types if m == k)) or "-",
                d.get("func", 0),
                d.get("obj", 0),
                a["func"],
                a["obj"],
                x or "-",
            )
        )
    return tsv(result)


def macos():
    versions, _ = mh.load()
    check(
        mh.symbol_table(versions) == (RE / "fixtures/macos_history_delta.tsv").read_text(),
        "macOS history mismatch",
    )
    check(
        ms.render(versions["2.0.60"]) == (RE / "fixtures/macos_symbols.tsv").read_text(),
        "macOS 2.0.60 mismatch",
    )
    table, all_names, path_modules = defaultdict(set), set(), {}
    paths = set()
    for version, images in versions.items():
        names = {s for image in images.values() for s in image.names}
        paths.update(mh.project_paths(images))
        path_modules[version] = {m for s in names for m in MODULE.findall(s)}
        all_names.update(names)
        for name in names:
            key = mac_keys(name)
            if key:
                table[key].add(version)
    check(len(paths) == 853 and len(table) == 419, "macOS corpus")
    parents = {mac_keys(s.split("::{closure", 1)[0]) for s in paths if "::{closure" in s}
    return table, all_names, path_modules, parents


def fmt(row, kind):
    return ",".join(hex(a) for a in sorted(row.get(kind, []))) or "-"


def locations(groups, key):
    d = groups.get(key, {})
    return (
        "/".join(f"{kind}:{fmt(d, kind)}" for kind in ("direct", "cold", "closure") if kind in d) or "-"
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="verify both existing tables")
    mode.add_argument("--emit", action="store_true", help="write the two tables in re/fixtures")
    args = parser.parse_args()
    old, android = elf(OLD), elf(ANDROID)
    mac, all_mac, mac_modules, mac_closures = macos()
    mod = module_table(old, android, mac_modules)
    pinned(WIN24)
    check(WIN24.read_bytes() == EARLY.read_bytes(), "old Windows alias changed")
    win24, win60 = groups(pe(WIN24)), groups(pe(WIN60))
    methods, dt = source()
    o, a = groups(old), groups(android)
    d, ad = direct_keys(o), direct_keys(a)
    old_types = types(s.name for s in old)
    present = types(s.name for s in android) | types(all_mac)
    check(len(old_types) == 185 and old_types <= dt and old_types <= present, "type alignment")
    check(len(d) == 388 and len(ad) == 404 and len(o) == 428, "direct/parent counts")
    check(sum(len(o[k]["direct"]) for k in d) == 515, "old direct entries")
    check(
        len({s.addr for s in old if s.kind == "FUNC" and MODULE.match(s.name)}) == 705,
        "multiple symbols per old entry",
    )
    check(
        len({s.name for s in old if s.kind == "FUNC" and MODULE.match(s.name)}) == 508,
        "distinct paths after normalizing legacy hashes",
    )
    check(len([s for s in old if s.kind == "FUNC"]) == 1315, "all referenced Linux FUNC")
    check(len({k[0] for k in d}) == 74, "modules with ordinary entries")
    for table, symbol_table in [(o, old), (a, android)]:
        check({k[0] for k in table} <= modules(symbol_table, False), "owners outside modules")
    check(len(d - ad) == 26 and len(d - mac.keys()) == 17, "platform delta")
    delta = d - ad - mac.keys()
    pure = delta - direct_keys(win24) - direct_keys(win60)
    sig = ("backtracer", "_", "handle_interrupt")
    transform = ("graphwar_draw_util", "GraphwarDrawUtil", "set_plane_transform")
    check(len(delta) == 17 and pure == {sig}, f"extra keys {pure}")
    check(len(delta & direct_keys(win60)) == 7 and len(delta & direct_keys(win24)) == 16, "PE names")
    check(len(delta & mac_closures) == 4 and delta & mac_closures == delta & a.keys(), "level names")
    cold = {k for k, v in o.items() if "cold" in v and k not in d}
    other_cold = cold - a.keys() - mac.keys() - mac_closures
    check(
        len(cold) == 4
        and {k[2] for k in other_cold}
        == {"get_event_discriminant", "effect_info_event", "process_events"},
        "cold parent delta",
    )
    check(all(win24[k].get("cold") and k not in direct_keys(win24) for k in other_cold), "older PE cold")
    check(not (o.keys() - d - cold - a.keys() - mac.keys() - mac_closures), "additional closure parent")
    pending = {transform}
    check(o.keys() - methods.keys() == pending, "check source rename/reintroduction")
    check(d - methods.keys() == pending, "direct-only comparison")
    print(f"Linux direct ordinary keys {len(d)} / {sum(len(o[k]['direct']) for k in d)} entries.")
    print(
        f"Current source hits {len(d & methods.keys())} direct and {len(o.keys() & methods.keys())} incl. parents."
    )
    print(
        "17 missing as direct entries in both Android & macOS; 7 also Windows 2.0.60, "
        "9 historical Windows only, 1 Linux-only:",
        pure,
    )
    print(
        "Old Windows bytes match the stale early2026 alias. New cold-only parent names:",
        sorted(k[2] for k in other_cold),
    )
    helper = {
        (r["module"], r["owner"], r["method"]): r["classification"]
        for r in mh.tsv("cross_platform_helpers.tsv")
    }
    check(len(helper) == 24, "helper ledger")
    rows = [
        (
            "module",
            "owner",
            "method",
            "linux24_direct",
            "linux24_cold",
            "linux24_closure",
            "android60",
            "mac_versions_direct",
            "mac_closure_parent",
            "win24",
            "win60",
            "src_declaration",
            "helper_class",
            "contrast",
        )
    ]
    for key in sorted(o):
        label = "-"
        if key in delta:
            label = (
                "target-win-direct"
                if key in direct_keys(win60)
                else ("also-old-win" if key in direct_keys(win24) else "old-linux-only")
            )
        elif key in other_cold:
            label = "cold-parent-only"
        rows.append(
            (
                *key,
                fmt(o[key], "direct"),
                fmt(o[key], "cold"),
                fmt(o[key], "closure"),
                locations(a, key),
                ",".join(sorted(mac.get(key, []))) or "-",
                "yes" if key in mac_closures else "-",
                locations(win24, key),
                locations(win60, key),
                "yes" if key in methods else "no",
                helper.get(key, "-"),
                label,
            )
        )
    for filename, data in [("jul24_modules.tsv", mod), ("jul24_methods.tsv", tsv(rows))]:
        target = RE / "fixtures" / filename
        payload = data.encode("utf-8")
        if args.emit:
            target.write_bytes(payload)
        else:
            check(target.read_bytes() == payload, f"{filename} differs")
        print(filename, len(data.splitlines()) - 1, hashlib.sha256(payload).hexdigest())


if __name__ == "__main__":
    main()
