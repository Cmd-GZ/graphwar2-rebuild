#!/usr/bin/env python3
"""Check c45_queue_build.sh outputs and locate the opt ablation inputs.

The opt summary is reconstructed for the input bitcode. Only the final module
has a saved summary. Neither the exact import policy nor release flags follow
from this comparison. Use turn_queue_reads.py for dynamic read counts.
"""

import argparse
from hashlib import sha256
from pathlib import Path
import re
import shlex
import subprocess
import sys

from itch_reference import require
from turn_queue_reads import DIGEST, ElfView, rustc_196

GETTERS = ("GraphwarLifeManager", "GraphwarTickHandler", "GraphwarModeManager")
VARIANTS = {"baseline": (0, 0), "registry_only": (1, 0), "draw_only": (0, 1), "candidate": (1, 1)}
# Input instruction counts differ by one with both edits applied.
# Keep textual lines, actual instructions and the summary separate.
INPUT_COUNTS = {
    "baseline": (78, 56, 56),
    "registry_only": (231, 184, 184),
    "draw_only": (78, 56, 56),
    "candidate": (236, 185, 185),
}
REGISTRY = (
    "30e01c66a6e922a8b3c3664b0c80b223e37e0d39a6ae22426a60252afe877b0a",
    "7b93d9784a0ac44f40de27457ed36ec87dd9a30779e1007d95832bad029e2e58",
)
DRAW = (
    "122ee789f759fe77fccdedd715ea4ebe1efc32059a0dfb070e227f5ec42ea67e",
    "4c7f875d13a361eb61b37c2fa472b016dfd7a1a6538fbc405b049b829d9c965c",
)
TURN = "1a6d6c4997e224b319681b4be32eea33ad741bbab0db4ea94e379effb786fe62"
INPUT = ".thin-lto-input.bc"
IMPORT = ".thin-lto-after-import.bc"
DEFAULT = "address, read_provenance"


def dis(path):
    return subprocess.check_output(["llvm-dis", "-o", "-", path], text=True)


def units(directory):
    files = sorted(directory.glob("gw2_rebuild.gw2_rebuild.*.rcgu" + INPUT))
    require(len(files) == 16, (directory, "expected 16 input units", len(files)))
    symbols = []
    for path in files:
        listing = subprocess.check_output(["llvm-nm", "--defined-only", "-j", path], text=True)
        symbols.extend((path, s) for s in listing.splitlines() if "13get_module_wk" in s or "9next_turn" in s)
    [(caller, turn)] = [(p, s) for p, s in symbols if s.endswith("19GraphwarTurnManager9next_turn")]
    getters = {}
    for name in GETTERS:
        [(path, symbol)] = [(p, s) for p, s in symbols if "13get_module_wk" in s and s.endswith(f"19{name}EB5_")]
        getters[symbol] = path
    [source] = set(getters.values())
    require(source != caller, "expected a cross-unit call")
    return source, list(getters), caller, turn


def counts(path, getters, *, initial):
    # Count instructions via LLVM's C API separately from disassembly lines.
    bc = path.read_bytes()
    listing = subprocess.check_output(["llvm-c-test", "--module-list-functions"], input=bc).decode()
    text = dis(path)
    if initial:
        bc = subprocess.check_output(["opt", "-passes=no-op-module", "-module-summary", "-o", "-", path])
        summary = subprocess.check_output(["llvm-dis", "-o", "-", "-"], input=bc).decode()
    else:
        summary = text
    result = []
    for symbol in getters:
        key = re.escape(symbol)
        [body] = re.findall(r"^define [^\n]*@" + key + r"\([^\n]*\{\n([\s\S]*?)^\}", text, re.M)
        lines = sum(bool(s.strip()) and not s.lstrip().startswith(";") for s in body.splitlines())
        [insts] = re.findall(r"^FunctionDefinition: " + key + r" [^\n]*\n(?: [^\n]*\n)*? #isn: (\d+)$", listing, re.M)
        [reported] = re.findall(r'^\^\d+ = gv: \(name: "' + key + r'"[^\n]*?insts: (\d+)', summary, re.M)
        result.append((lines, int(insts), int(reported)))
    return result


def turn_state(text, turn):
    [(params, body)] = re.findall(
        r"^define [^\n]*@" + re.escape(turn) + r"\(([^\n]* %0)\)[^\n]*\{\n([\s\S]*?)^\}", text, re.M
    )
    pointers = re.findall(r"(%\w+) = getelementptr [^\n]*i8, ptr %0, i64 8\b", body)
    loads = sum(len(re.findall(r"= load ptr, ptr " + re.escape(p) + r"\b", body)) for p in pointers)
    return "readonly" in params, loads


def captures(text, symbol):
    [entry] = re.findall(r"^(?:declare|define) [^\n]*@" + re.escape(symbol) + r"\([^\n]*", text, re.M)
    [attr] = re.findall(r"captures\(([^)]*)\)", entry)
    require(entry.startswith(("declare ", "define available_externally ")), entry)
    return entry.startswith("define available_externally "), attr


def inspect(name, directory, so):
    registry, _ = VARIANTS[name]
    source, getters, caller, turn = units(directory)
    final = source.with_name(source.name.removesuffix(INPUT) + ".bc")
    before = counts(source, getters, initial=True)
    after = counts(final, getters, initial=False)
    require(before == [INPUT_COUNTS[name]] * len(GETTERS), (name, "input", before))
    expected = (215, 171, 171) if registry else (78, 56, 56)
    require(after == [expected] * len(GETTERS), (name, "final", after))

    stem = caller.name.removesuffix(INPUT)
    imported = caller.with_name(stem + IMPORT)
    raw, linked, optimized = [dis(p) for p in (caller, imported, caller.with_name(stem + ".bc"))]
    import_state = (False, DEFAULT) if registry else (True, "none")
    for symbol in getters:
        require(captures(raw, symbol) == (False, DEFAULT), (name, symbol, "input declaration"))
        require(captures(linked, symbol) == import_state, (name, symbol, "after import"))
    states = [turn_state(t, turn) for t in (raw, linked, optimized)]
    require(states == [(False, 4)] * 2 + [(not registry, 4 if registry else 3)], (name, states))

    view = ElfView(so)
    machine = len(view.norm), len(view.ops)
    require(rustc_196(so) and machine == ((3094, 688) if registry else (3120, 697)), (name, machine))
    require(sha256(view.norm).hexdigest() == DIGEST[machine[0]], (name, "normalized next_turn bytes"))
    print(name, "Life/Tick/Mode (text lines, instructions, summary insts) input", before, "final", after)
    print(name, "imported, captures", import_state, "next_turn (readonly, IR loads)", states,
          "x86_64 (bytes, instructions)", machine)
    return imported


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", type=Path, required=True, metavar="BUILD_DIR")
    p.add_argument("--ablate", action="store_true",
                   help="Run opt and the original queue checks on all four verified inputs")
    args = p.parse_args()
    if not __debug__:
        p.error("requires Python assertions")
    root = args.check.resolve(strict=True)
    ablation = []
    print(subprocess.check_output(["opt", "--version"], text=True).splitlines()[1])
    for name, (registry, draw) in VARIANTS.items():
        receipt = (root / f"{name}.sources").read_text().splitlines()
        require(receipt == [
            f"{REGISTRY[registry]}  src/graphwar_module_container.rs",
            f"{DRAW[draw]}  src/graphwar_draw_util.rs",
            f"{TURN}  src/graphwar_turn_manager.rs",
        ], (name, receipt))
        bc = inspect(name, root / name, root / f"{name}.so")
        ablation.extend(["--ablation-bc", str(bc)])
    print("PASS four Linux player variants.")
    command = [sys.executable, "-B", str(Path(__file__).resolve().with_name("c45_queue_cache_audit.py")),
               "--check", "--negative", "--queue-probe", *ablation]
    if args.ablate:
        sys.stdout.flush()
        subprocess.run(command, check=True)
    else:
        print("NOT RUN: opt and original queue checks. Use --ablate or run:")
        print(shlex.join(command))


if __name__ == "__main__":
    main()
