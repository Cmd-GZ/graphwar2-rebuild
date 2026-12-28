#!/usr/bin/env python3
"""Exercise replay parity acceptance against read-only inputs and disposable directories."""

import argparse
import gzip
import json
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from bit_exact_attrib import check_corpus

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = ROOT / ".reference/replays/gw2-replays-snapshot/replays"
SAMPLE = ("1782640359", "1782640836", "1782674519", "1793899173", "1782760054")
FIXED = "conv_layer_matches_the_kernel_bit_for_bit_on_the_fixed_sample"
FULL = "full_corpus_parity_matches_the_documented_command"


def build():
    cmd = [
        "cargo",
        "test",
        "--offline",
        "--locked",
        "--release",
        "--test",
        "diffconv_parity",
        "--no-run",
        "--message-format=json",
    ]
    env = dict(os.environ, GW2_REQUIRE_REPLAY_SNAPSHOT="1", GW2_PARITY_FULL="1", GW2_REPLAY_DIR=str(SNAPSHOT))
    rows = subprocess.check_output(cmd, cwd=ROOT, env=env, text=True)
    (binary,) = [
        item["executable"]
        for item in map(json.loads, rows.splitlines())
        if item.get("executable") and item["target"]["name"] == "diffconv_parity"
    ]
    return binary


def check(binary, test, path, detail, *, reject=False):
    run = subprocess.run(
        [binary, "--exact", test, "--nocapture"],
        cwd=ROOT,
        env=dict(os.environ, GW2_REPLAY_DIR=str(path)),
        timeout=240,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
    )
    want = "0 passed; 1 failed; 0 ignored" if reject else "1 passed; 0 failed; 0 ignored"
    if (run.returncode != 0) != reject or want not in run.stdout or detail not in run.stdout:
        raise RuntimeError(f"{test} {path.name}: expected {want}, {detail}\n{run.stdout[-1500:]}")
    print(path.name, "rejected" if reject else "accepted", detail, flush=True)


def exercise(binary, root):
    empty = gzip.compress(b"", mtime=0)
    start = b'{"event":{"GameStateInfo":{"game_state":"CalculatingResults"}},"tick":1}\n'
    window = start + b'{"event":{"GameStateInfo":{"game_state":"ExecutingResults"}},"tick":1}\n'
    bad = b"\x1f\x8b\x08malformed"
    for name, replacement, detail in (
        ("fixed", None, "文件 5；结算批 18"),
        ("missing", None, "missing replay"),
        ("bad-gzip", bad, "cannot read or decode replay"),
        ("empty", empty, "no complete settlement"),
        ("unclosed", start, "no complete settlement"),
        ("no-shots", window, "no shots compared"),
    ):
        folder = root / name
        folder.mkdir()
        for file in SAMPLE:
            if name == "fixed" or file != SAMPLE[1]:
                (folder / file).symlink_to(SNAPSHOT / file)
            elif replacement is not None:
                (folder / file).write_bytes(replacement)
        check(binary, FIXED, folder, detail, reject=name != "fixed")

    mixed = root / "mixed"
    mixed.mkdir()
    for key, blob in (
        ("empty", empty),
        ("open", start),
        ("closed", window),
        ("MANIFEST.tsv", bad),
        ("SHA256SUMS", bad),
    ):
        (mixed / key).write_bytes(blob)
    check(binary, FULL, mixed, "no replay shots compared", reject=True)
    (mixed / SAMPLE[0]).symlink_to(SNAPSHOT / SAMPLE[0])
    check(binary, FULL, mixed, "读入 4 份，零事件 1，非空无完整结算窗 1，有窗无发射 1，有发射 1")
    extra = mixed / "extra"
    for blob in (bad, b'{"tick":1}\n', b'{"event":{"Example":{}}}\n', start.rstrip() + b"{}\n"):
        extra.write_bytes(blob)
        check(binary, FULL, mixed, "cannot read or decode replay", reject=True)
    extra.unlink()
    extra.symlink_to(root / "absent")
    check(binary, FULL, mixed, "cannot stat", reject=True)
    extra.unlink()
    extra.mkdir()
    check(binary, FULL, mixed, "expected replay file", reject=True)

    alias = root / "alias"
    alias.symlink_to(SNAPSHOT, target_is_directory=True)
    check(binary, FULL, alias, "[全语料] 读入 401 份，零事件 2，非空无完整结算窗 113，有窗无发射 4，有发射 282")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    guard = json.loads((ROOT / "re/fixtures/guardrails.json").read_text(encoding="utf-8"))
    if check_corpus(guard, SNAPSHOT):
        raise SystemExit("a complete local replay snapshot is required")
    binary = build()
    with TemporaryDirectory(prefix="gw2-replay-") as tmp:
        exercise(binary, Path(tmp))


if __name__ == "__main__":
    main()
