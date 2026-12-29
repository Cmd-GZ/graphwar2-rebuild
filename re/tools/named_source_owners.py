"""Check named method identities in the four 2.0.60 images. Does not compare behaviour."""

import argparse
import csv
import re
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

import function_coverage as fc
import macos_symbols as ms
import three_way_match as tm
from module_container_oracle import ANDROID
from windows_pe_check import ORIGINAL_SHA256

SCOPES = {
    "room_server_room_provider",
    "server_broker_http_handler",
    "server_broker_provider_connection",
    "server_broker_room_request_handler",
    "server_broker_room_provider_handler",
}
BEFORE_GAPS = {
    ("graphwar_turn_manager", "GraphwarTurnData", "new"),
    (
        "graphwar_function_manager",
        "GraphwarFunctionData",
        "get_corrected_function_text",
    ),
    ("graphwar_function_manager", "GraphwarFunctionData", "get_function_update_tick"),
    ("function_drawer", "FunctionDrawer", "set_z_index"),
}
MAC_ONLY = {
    ("graphwar_game_recorder", "GraphwarGameRecorder", "save_event"),
    ("graphwar_function_input", "GraphwarFunctionInput", "substr"),
    ("graphwar_obstacle_manager", "GraphwarObstacleManager", "get_image"),
}
TRAIT = {"godot_core::init::ExtensionLibrary", "core::ops::drop::Drop"}


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def legacy():
    for file, expected in (
        (tm.DEFAULT_ANDROID, ANDROID),
        (tm.DEFAULT_WIN, ORIGINAL_SHA256),
    ):
        check(
            sha256(Path(file).read_bytes()).hexdigest() == expected,
            "wrong 2.0.60 image",
        )
    elf = tm.SM.Elf(tm.DEFAULT_ANDROID)
    pe = tm.Pe(tm.DEFAULT_WIN)
    for tag, symbols in [
        ("android", [(n, a, True) for n, a, _ in elf.func_symbols()]),
        ("win", pe.coff_symbols()),
    ]:
        raw = [(n, a, t) for n, a, t in symbols if "graphwarrust" in n]
        demangled = tm.SM.demangle([n for n, _, _ in raw])
        for (n, a, t), d in zip(raw, demangled, strict=True):
            own = d.startswith(("graphwarrust::", "<graphwarrust::"))
            check(own == tm.rust_sym.is_game_name(n), "crate selector: " + d)
            if own:
                check(t and a, "not a function: " + d)
                yield tag, a, tm.SM.HASH_SUFFIX.sub("", d)


def apple():
    images = ms.images()
    check(ms.render(images) == ms.TABLE.read_text(), "macos_symbols.tsv drift")
    for arch, image in images.items():
        for name, addresses in image.names.items():
            if name.startswith(("graphwarrust::", "<graphwarrust::")):
                for a in sorted(addresses):
                    yield "mac_" + arch, a, name


def decode(n):
    # Record closures as parent hints, never as independent method bodies.
    if "::_::<impl serde::" in n or "::_::__init::" in n:
        return "generated", None
    if "::GLOBAL_LOGGER::{K#0}::" in n and n.endswith(">::call_once"):
        return "thread-local", None
    m = re.fullmatch(r"<graphwarrust::(\w+)(?:::(\w+))?(?: as (.*))?>::(\w+)(.*)", n)
    if m:
        mod, owner, trait, met, suffix = m.groups()
        if owner is None:
            mod, owner = "lib", mod
        if trait and not (
            trait.startswith("godot_core::gen::classes::") or trait in TRAIT
        ):
            check(
                trait.startswith(
                    (
                        "godot_core::obj::traits::",
                        "serde::",
                        "clap_builder::",
                        "core::any::",
                        "core::clone::",
                        "core::fmt::",
                    )
                ),
                "trait: " + n,
            )
            return "generated-trait", None
        trait = (trait or "").rsplit("::", 1)[-1]
    else:
        m = re.fullmatch(r"graphwarrust::(\w+)::(?:([A-Z]\w*)::)?(\w+)(.*)", n)
        check(m, "unclassified symbol: " + n)
        mod, owner, met, suffix = m.groups()
        trait = ""
    if met.startswith("__godot_"):
        check(owner == "GraphwarButton", "unexpected generated accessor")
        return "godot-accessor", None
    key = mod, owner or "", met, trait
    if "::{closure#" in suffix or "::{{closure}}" in suffix:
        return "closure-parent", key
    if suffix.startswith("::<") and suffix.endswith(">"):
        return "generic", key
    check(not suffix, "unclassified tail: " + suffix)
    return "method", key


def scan(paths):
    result = defaultdict(list)
    for path in paths:
        for f in fc.scan_file(str(path.resolve()))[0]:
            if f.has_body and not f.is_test and not f.is_local:
                result[path.stem, f.impl_type or "", f.name, f.impl_trait].append(
                    f.line
                )
    return result


def v2_tables():
    direct, aliases = {}, {}
    with Path("re/fixtures/name_to_addr_v2.tsv").open() as f:
        for r in csv.DictReader(
            (r for r in f if not r.startswith("#")), delimiter="\t"
        ):
            key = r["module"], r["type"], r["method"]
            check(key not in direct, "duplicate v2 row")
            direct[key] = r
            for entry in r["inline_alias"].split("; "):
                if entry:
                    name, sizes = entry.split("(", 1)
                    aliases[name] = sizes.rstrip(")") + " @ " + r["x86_addr"]
    return direct, aliases


def verify_arity(line, key, symbol):
    method = re.escape(key[2])
    params = re.search(r"\bfn " + method + r"<([^>]+)>\(", line)
    args = re.search(r"::" + method + r"::<(.+)>$", symbol)
    check(params and args, "missing generics " + symbol)
    n = sum(
        not v.strip().startswith("'")
        for v in tm.rust_sym.split_top(params.group(1), ",")
    )
    check(
        len(tm.rust_sym.split_top(args.group(1), ",")) == n, "generic arity " + symbol
    )


def main(src_dir, restored):
    src_files = sorted(src_dir.glob("*.rs"))
    check(len(src_files) == 83, "expected 82 flat modules and lib.rs")
    digest = sha256()
    for p in src_files:
        digest.update(p.name.encode() + b"\0" + p.read_bytes() + b"\0")
    print("src fingerprint", digest.hexdigest())
    if not restored:
        check(
            digest.hexdigest()
            == "a55ce4c08e17e6023c8f5c6ad7f1da323103131fb2aada54484edfa177db1169",
            "comparison requires the src/ tree from 097d2602",
        )
    src = scan(src_files)
    separate = scan([Path("re/scaffold") / (m + ".rs") for m in sorted(SCOPES)])
    direct, aliases = v2_tables()
    rows = list(legacy()) + list(apple())
    counts = Counter(t for t, a, n in rows)
    print("raw names by image", counts)
    check(
        counts == {"android": 970, "win": 1402, "mac_x86_64": 881, "mac_arm64": 881},
        "wrong name count",
    )
    names = defaultdict(lambda: defaultdict(set))
    kinds = Counter()
    for tag, addr, n in rows:
        kind, key = decode(n)
        kinds[kind] += 1
        if key:
            names[kind][key].add((tag, addr))
        if kind == "generic":
            ls = src.get(key, [])
            check(len(ls) == 1, "generic key " + str(key))
            line = (src_dir / (key[0] + ".rs")).read_text().splitlines()[ls[0] - 1]
            verify_arity(line, key, n)
    print("symbol record classes", kinds)
    for k in ("method", "generic", "closure-parent"):
        print(k, len(names[k]), "keys")
    closure_only = (
        names["closure-parent"].keys()
        - names["method"].keys()
        - names["generic"].keys()
    )
    print("closure-only parent hints", len(closure_only))
    check(
        ("graphwar_lan_vbox", "GraphwarLanVBox", "update_game_list", "")
        in closure_only,
        "not a standalone method",
    )
    for k in sorted(closure_only):
        key = k[:2] + (k[2] + "::{{closure}}",)
        if key not in direct:
            alias = aliases.get("::".join(key))
            check(alias, "unlisted closure-parent: " + str(key))
            print("closure via v2 alias", key, alias)
    generic_paths = {n for _, _, n in rows if decode(n)[0] == "generic"}
    print("generic paths", len(generic_paths))
    check(len(generic_paths) == 125 and len(names["generic"]) == 9, "generic census")
    print("generic keys", sorted((k[1], k[2]) for k in names["generic"]))
    missing = set()
    side = set()
    gaps = set()
    no_main, alias_count = 0, 0
    union = names["method"].keys() | names["generic"].keys()
    print("regular or generic, deduplicated by module/owner/method/trait", len(union))
    check(
        len(union) == 627 and names["generic"].keys() <= names["method"].keys(),
        "named methods",
    )
    check(len(closure_only) == 37, "closure parent count")
    for k in sorted(union | closure_only):
        short = k[:3]
        if k[0] in SCOPES:
            check(len(separate.get(k, [])) == 1, "scaffold: " + str(k))
            side.add(k)
            continue
        loc = src.get(k, [])
        if len(loc) != 1:
            missing.add(short)
            print("source: expected one", k, loc)
        if k in closure_only or short in direct:
            continue
        no_main += 1
        group = names["method"].get(k, set()) | names["generic"].get(k, set())
        refs = " ".join(t + ":" + hex(a) for t, a in sorted(group))
        alias = aliases.get("::".join(short))
        hint = alias or "-"
        if k[0] == "lib" and (k[1], "", k[2]) in direct:
            hint = "crate-root entry"
        elif not alias or alias.startswith("win_old="):
            gaps.add(short)
            check(
                {t for t, _ in group} == {"mac_x86_64", "mac_arm64"},
                "expected both Macs",
            )
        else:
            alias_count += 1
        print("outside primary v2:", "::".join(short), loc, refs, hint)
    check(not side & closure_only, "check membership of the separate modules")
    print("separate source modules", Counter(k[0] for k in sorted(side)))
    print(
        "v2 primary exceptions",
        no_main,
        "target aliases",
        alias_count,
        "Mac only",
        len(gaps),
    )
    print("mainline methods missing", sorted(missing))
    check(len(side) == 19, "expected 19 entries in separate modules")
    check(no_main == 9 and alias_count == 5 and gaps == MAC_ONLY, "v2 exceptions")
    check(missing == (set() if restored else BEFORE_GAPS), "change in source keys")
    for k, tag, addr in [
        (("graphwar_backend", "GraphwarBackend", "process", ""), "android", 0x407EF0),
        (("graphwar_backend", "GraphwarBackend", "process", ""), "win", 0x180130000),
        (
            (
                "graphwar_target_manager",
                "GraphwarTargetManager",
                "handle_entity_removed_event",
                "",
            ),
            "mac_x86_64",
            0x17E210,
        ),
    ]:
        check((tag, addr) in names["method"][k], "positive control")
    print("PASS identities only" if restored else "Prior four gaps reproduced")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--before", type=Path, help="also compare the src/ directory from 097d2602"
    )
    args = parser.parse_args()
    if args.before:
        main(args.before, False)
    main(Path("src"), True)
