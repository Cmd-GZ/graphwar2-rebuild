#!/usr/bin/env python3
"""Replay the membership, reference, and named checks for the low FDEs.

Run from the complete research tree with local evidence. A missing image or
skipped check is a failure. This does not update the historical v3 ledger.
"""

import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from low_fde_groups import HERE, index_bytes, check_output
from low_fde_sites import req
from player_machine import player_elf_machines, rustc_196


def matrix(player, temp, groups):
    scope = temp / "scope.tsv"
    common = ["--check", "--negative"]
    yield "low_fde_scope", [*common, "--tsv", scope]
    yield "low_fde_groups", common
    for name in sorted(groups):
        report = temp / (name + ".tsv")
        base = ["--negative", "--player96", player]
        args = ["--check", *base]
        if name in ("f2_prior_roles", "f2_context_sites") or name.endswith("_mentions"):
            args = common
        elif name == "f2_stub_sites":
            args = [*common, "--mac"]
        elif name == "f2_slot_families":
            args.extend(["--scope", scope, "--output", report])
        elif name == "f2_mixed_refs":
            args = [*base, "--write", report]
        elif name == "f2_short_refs":
            args = base
        elif name == "f2_group_refs":
            args = [*base, "--tsv", report]
        elif name in ("f2_release_sites", "f2_interior_cfg", "f2_long_calls"):
            args.extend(["--tsv", report])
        elif name == "f2_direct_small":
            args.extend(
                ["--scope", scope, "--tsv", report, "--names", temp / "names.tsv"]
            )
        yield name, args


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player96", type=Path, required=True)
    p.add_argument("--verbose", action="store_true")
    opt = p.parse_args()
    if not __debug__:
        p.error("requires assertions")
    player = opt.player96.resolve(strict=True)
    req(
        player_elf_machines([player])[player] == 62 and rustc_196(player),
        "Linux Rust 1.96 comparison library",
    )
    print(
        "Linux comparison SHA-256", sha256(player.read_bytes()).hexdigest(), flush=True
    )
    groups = Counter(
        line.split("\t")[3] for line in index_bytes().decode().splitlines()[1:]
    )
    req(len(groups) == 20 and sum(groups.values()) == 682, "wrong primary index")
    with TemporaryDirectory() as tmp:
        done = set()
        for name, args in matrix(player, Path(tmp), groups):
            req(
                name not in done and name.isidentifier(), "duplicate or malformed check"
            )
            cmd = [sys.executable, "-B", HERE / (name + ".py"), *args]
            result = subprocess.run(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
            )
            if opt.verbose or result.returncode:
                sys.stdout.buffer.write(result.stdout)
                sys.stdout.buffer.flush()
            result.check_returncode()
            check_output(name, groups.get(name), result.stdout)
            for arg in args:
                if isinstance(arg, Path) and arg.parent == Path(tmp):
                    req(arg.stat().st_size > 0, name + " did not write a report")
            print("checked", name, flush=True)
            done.add(name)
        req(len(done) == 22, "incomplete matrix")
    print("PASS 2 index checks and 20 probes, 682 distinct primary subjects")


if __name__ == "__main__":
    main()
