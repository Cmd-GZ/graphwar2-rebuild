#!/usr/bin/env python3
"""Inventory integration tests from a complete Cargo player-build check, without running them."""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FEATURES = {"gdext-bindings", "player-build"}
# Diagnose source-level incompatibilities separately from broken crate metadata or compiler failures.
SOURCE_ERRORS = set(
    "E0061 E0107 E0116 E0252 E0277 E0282 E0308 E0405 E0422 E0425 E0432 E0433 E0599 E0603 E0609 E0614 E0689".split()
)


def require(ok, detail):
    if not ok:
        raise ValueError(detail)


def inventory(stream, root, target):
    root = root.resolve()
    tests = {file.stem: file for file in (root / "re/tests").glob("*.rs")}
    require(tests, f"no tests found under {root}")
    libraries = {"gw2_rebuild": root / "src/lib.rs", "gw2_re": root / "re/src/lib.rs"}
    seen = set()
    compiled = set()
    errors = {}
    status = None
    metadata_dir = None
    for line in stream:
        require(status is None, "unexpected data after build-finished")
        item = json.loads(line)
        reason = item["reason"]
        if reason == "build-finished":
            status = item["success"]
            require(type(status) is bool, "invalid build result")
            continue
        if reason == "build-script-executed":
            continue
        require(reason in ("compiler-message", "compiler-artifact"), reason)
        unit = item["target"]
        name = unit["name"]
        test = unit["kind"] == ["test"]
        if test:
            require(name in tests and Path(unit["src_path"]) == tests[name], f"unexpected suite: {name}")
        if reason == "compiler-message":
            message = item["message"]
            if message["level"] == "failure-note":
                require(test and name in errors, f"unexplained failure note for {name}")
            require(message["level"] != "ice", f"compiler failure for {name}")
            if message["level"] == "error":
                code = (message.get("code") or {}).get("code")
                require(test and code in SOURCE_ERRORS, f"review compiler diagnostic: {name} {code}")
                require(name not in compiled, f"conflicting results for {name}")
                errors.setdefault(name, set()).add(code)
            continue
        if not test and name not in libraries:
            continue
        require(set(item["features"]) == FEATURES, f"wrong features for {name}")
        profile = item["profile"]
        require(type(profile["test"]) is bool and profile["opt_level"] == "3", f"wrong profile for {name}")
        require(profile["test"] or not test, f"not a test build: {name}")
        if not test:
            require(Path(unit["src_path"]) == libraries[name], f"unexpected library: {name}")
            if not profile["test"]:
                require(name not in seen, f"duplicate library: {name}")
                seen.add(name)
        files = [Path(f) for f in item["filenames"]]
        require(len(files) == 1 and files[0].suffix == ".rmeta"
                and files[0].parts[-4:-1] == (target, "release", "deps")
                and files[0].stem.startswith(f"lib{name}-"),
                f"expected {target} release metadata for {name}")
        if metadata_dir is None:
            metadata_dir = files[0].parent
        require(files[0].parent == metadata_dir, f"mixed build directories for {name}")
        if test:
            require(name not in compiled and name not in errors, f"duplicate result for {name}")
            compiled.add(name)
    require(status is not None, "incomplete Cargo stream")
    require(status == (not errors), "unexplained Cargo result")
    require(seen == set(libraries), "missing player or research library")
    missing = set(tests).difference(compiled, errors)
    require(not missing, f"no outcome for: {sorted(missing)}")
    return sorted(compiled), {name: sorted(errors[name]) for name in sorted(errors)}


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("log", type=Path, help="Cargo --message-format=json output from --tests --keep-going")
    cli.add_argument("--root", type=Path, default=ROOT, help="source tree used for that check")
    cli.add_argument("--target", required=True, help="explicit Rust target triple used for that check")
    cli.add_argument("--names", action="store_true", help="list only compiled test targets, one per line")
    args = cli.parse_args()
    try:
        with args.log.open(encoding="utf-8") as stream:
            compiled, errors = inventory(stream, args.root, args.target)
    except (KeyError, TypeError, OSError, ValueError) as error:
        cli.error(str(error))
    print(f"{args.target}: {len(compiled)} compiled, {len(errors)} compile failures, no tests executed",
          file=sys.stderr)
    if args.names:
        for name in compiled:
            print(name)
    else:
        print(json.dumps(dict(target=args.target, compiled=compiled, failed=errors), indent=2))


if __name__ == "__main__":
    main()
