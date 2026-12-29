"""Check early help and version exits in two isolated instances of the same engine."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess

from godot_pair import ROOT, isolated_home, pair


def early_exits():
    fixture = ROOT / "fixtures/root_args_truth.jsonl"
    rows = [
        row
        for row in map(json.loads, fixture.read_text().splitlines())
        if row["exit"] is not None
    ]
    assert len(rows) == 5
    assert {tuple(row["argv"][1:]) for row in rows} == {
        ("--", "--help"),
        ("--", "-h"),
        ("--", "--version"),
        ("--", "-V"),
        ("--", "--help", "--bogus"),
    }
    assert all(row["exit"] == 0 and row["stdout"] for row in rows)
    return rows


def check(client, debug):
    with pair(client, snapshot_client=True) as (work, original, rebuilt):
        library = work / "client/libgw2_rebuild.so"
        print("library", sha256(library.read_bytes()).hexdigest())
        total = 0
        for index, row in enumerate(early_exits()):
            expected = row["stdout"].encode()
            outputs = []
            for side, command in enumerate((original, rebuilt)):
                result = subprocess.run(
                    [*command, "--headless", "--quit-after", "3", *row["argv"][1:]],
                    env=isolated_home(work / f"{index}-{side}"),
                    cwd=work,
                    capture_output=True,
                    timeout=35,
                )
                assert result.returncode == 0 and not result.stderr, (
                    row["case"],
                    side,
                    result.returncode,
                    result.stderr[:512],
                )
                assert (
                    result.stdout.endswith(expected)
                    and result.stdout.count(expected) == 1
                ), (
                    row["case"],
                    side,
                    result.stdout[:180],
                )
                outputs.append(result.stdout)
            reference = outputs[0]
            if debug:
                # The debug profile changes gdext's announced safety level only.
                label = b", safeguards balanced)\n"
                assert reference.removesuffix(expected).endswith(label)
                reference = reference.replace(label, b", safeguards strict)\n", 1)
            assert reference == outputs[1], (
                row["case"],
                "stdout including startup banner",
            )
            total += len(expected)
            print(row["case"], len(expected), len(outputs[0]))
        print("PASS 5 pairs, including", total, "CLI bytes")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--client", type=Path, required=True)
    parser.add_argument(
        "--debug", action="store_true", help="expect strict gdext safeguards"
    )
    args = parser.parse_args()
    check(args.client, args.debug)
