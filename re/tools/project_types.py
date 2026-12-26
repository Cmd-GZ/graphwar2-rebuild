#!/usr/bin/env python3
"""Audit project paths in 2.0.60 symbols against literal Rust declarations.

--list prints one short witness per key. --check requires a declaration at
module scope. The scan does not expand macros, follow aliases or evaluate cfg.
"""

import argparse
import csv
import re
import subprocess
from collections import Counter, defaultdict

from function_coverage import line_of, strip_and_comments
from itch_reference import REF, ROOT, expected, fingerprint, require
from macos_symbols import demangle, slices

ANDROID = (14979192, "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df")
IMAGE_ROLES = {"android": (175, 15), "x86_64": (200, 0), "arm64": (200, 0), "windows": (176, 16)}
STATICS = {"backtracer::CRASH_LOG_PATH", "backtracer::OS_NAME", "graphwar_logger::GLOBAL_LOGGER"}
FREE = {
    "graphwar_game_server::game_server_thread",
    "graphwar_logger::log_global",
    "graphwar_logger::set_global_logger",
    "graphwar_version::graphwar_version_get_full_version",
}
OWNER = "server_broker_request_connection::ServerBrokerRequestConnectionServer"
PROJECT = re.compile(r"(?<!\w)graphwarrust::(\w+(?:::\w+)?)")
TOKENS = re.compile(r"[{}()\[\]]|\b(struct|enum|fn)\s+(\w+)\s*(<?)")


def images():
    android = (REF / "steam/android-2.0.60/libgraphwarrust.so").read_bytes()
    windows = (REF / "windows/graphwarrust-2.0.60.dll").read_bytes()
    require(fingerprint(android) == ANDROID, "unexpected Android library")
    require(fingerprint(windows) == expected("windows")["graphwarrust.dll"], "unexpected Windows DLL")
    # slices checks the entire universal library and both CPU tags.
    return {"android": android, **slices(), "windows": windows}


def names(arch, data):
    raw = subprocess.check_output(["llvm-nm", "--no-demangle", "--defined-only", "-j", "-"], input=data)
    symbols = {s.decode("ascii") for s in raw.splitlines() if b"graphwarrust" in s}
    if arch in ("x86_64", "arm64"):
        require(all(s.startswith("__R") for s in symbols), arch)
        return demangle([s[1:].removesuffix("$tlv$init") for s in sorted(symbols)])
    # PE import aliases have matching definitions, including data such as class IDs.
    require(all(s.removeprefix("__imp_") in symbols for s in symbols), arch)
    raw = "\n".join(sorted(s for s in symbols if not s.startswith("__imp_"))) + "\n"
    decoded = subprocess.check_output(["c++filt", "--format=rust"], input=raw, text=True).splitlines()
    suffix = re.compile(r"::h[0-9a-f]{16}$")
    require(len(decoded) == raw.count("\n") and all(suffix.search(s) for s in decoded), arch)
    return [suffix.sub("", s) for s in decoded]


def paths(arch, symbols, modules):
    typed, owner, other = {}, {}, defaultdict(set)
    for symbol in sorted(symbols, key=lambda s: (len(s), s)):
        for match in PROJECT.finditer(symbol):
            key = match[1]
            mod, _, name = key.partition("::")
            if mod == "GraphwarExtension":
                other["root"].add(mod)
            elif mod not in modules:
                require(arch == "windows" and name, (arch, symbol))
                other["extra"].add(key)
            elif name == "_":
                other["generated"].add(key)
            elif key in STATICS:
                other["static"].add(key)
            elif key in FREE:
                other["free"].add(key)
            else:
                require(name and name[0].isupper(), (arch, symbol))
                tail = symbol[match.end() :]
                if tail.startswith("::"):
                    owner.setdefault(key, symbol)
                else:
                    # A legacy M::T::method path alone cannot distinguish a type from a module.
                    require(match.start() and symbol[match.start() - 1] in "< &,([", symbol)
                    require(tail and tail[0] in ">, )]", symbol)
                    typed.setdefault(key, symbol)
    return typed, {k: v for k, v in owner.items() if k not in typed}, other


def declarations(src):
    # Keep source offsets while skipping strings and comments, then track scope
    # using balanced groups. Ignore re-exports, aliases and trait declarations.
    masked, comments = strip_and_comments(src)
    require(
        not any(s.startswith("/*") and "/*" in s[2:] for _, s in comments),
        "nested block comment needs manual review",
    )
    groups = []
    for token in TOKENS.finditer(masked):
        if token[1]:
            yield token[2], token[1], line_of(masked, token.start()), bool(groups), bool(token[3])
        elif token[0] in "{[(":
            groups.append(token[0])
        else:
            require(groups and groups.pop() == {"}": "{", "]": "[", ")": "("}[token[0]], token.start())
    require(not groups, "unbalanced Rust source")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="include source location and one witness")
    parser.add_argument("--check", action="store_true", help="fail on missing or nested declarations")
    args = parser.parse_args()
    with (ROOT / "docs/coverage-matrix.tsv").open(encoding="utf8") as f:
        rows = csv.DictReader((line for line in f if not line.startswith("#")), delimiter="\t")
        modules = {row["module"].removesuffix(".rs") for row in rows}
    require(len(modules) == 82, modules)
    roles, extras, witness = defaultdict(dict), defaultdict(set), {}
    for arch, data in images().items():
        typed, owner, other = paths(arch, names(arch, data), modules)
        require((len(typed), len(owner)) == IMAGE_ROLES[arch], (arch, len(typed), len(owner)))
        print(arch, "type positions", len(typed), "only owners", len(owner))
        for role, keys in other.items():
            extras[role].update(keys)
        for role, records in (("T", typed), ("O", owner)):
            for key, symbol in records.items():
                roles[key][arch] = role
                if key not in witness or (role == "T" and witness[key][0] == "O"):
                    witness[key] = role, arch, symbol
    only_owners = {key for key, seen in roles.items() if "T" not in seen.values()}
    require(len(roles) == 201 and only_owners == {OWNER}, (len(roles), only_owners))
    require({k.split("::")[0] for k in roles} == modules - {"graphwar_version"}, "module set changed")
    require(extras["free"] == FREE and extras["static"] == STATICS, extras)
    excluded = {k: len(v) for k, v in sorted(extras.items())}
    require(excluded == dict(extra=6, free=4, static=3, generated=21, root=1), extras)
    print("type positions 200, only owner", OWNER)
    print("free functions", *sorted(FREE))
    print("excluded", excluded)
    if args.list:
        print("presence", *IMAGE_ROLES, "(T type, O owner, - absent)")
        print("outside the 82 modules", *sorted(extras["extra"] | extras["root"]))
    found = defaultdict(list)
    for mod in modules:
        source = (ROOT.parent / "src" / f"{mod}.rs").read_text(encoding="utf8")
        for name, kind, line, nested, generic in declarations(source):
            key = f"{mod}::{name}"
            if (kind == "fn" and key in FREE) or (kind != "fn" and key in roles):
                found[key].append((kind, line, nested, generic))
    require(all(any(not row[2] for row in found[k]) for k in FREE), "missing top-level free function")
    counts, generic, gaps = Counter(), [], []
    for key, seen in sorted(roles.items()):
        rows = found[key]
        if not rows or any(r[2] for r in rows):
            gaps.append((key, "nested" if rows else "missing"))
        else:
            require(len({r[0] for r in rows}) == 1, (key, rows))
            counts[rows[0][0]] += 1
            if any(r[3] for r in rows):
                generic.append(key)
        if args.list:
            presence = "".join(seen.get(arch, "-") for arch in IMAGE_ROLES)
            print(key, presence, ",".join(str(r[1]) for r in rows) or "-", *witness[key], sep="\t")
    print("module-scope keys", sum(counts.values()), dict(counts))
    print("generic in source", len(generic), *generic)
    print("missing or nested", len(gaps), *gaps)
    if args.check:
        require(not gaps, gaps)


if __name__ == "__main__":
    main()
