#!/usr/bin/env python3
"""Observe C-34 on pinned Linux Godot, with and without temporary stream retention.

Run only inside a loopback namespace. Launch a fresh child for each sample.
The default uses synthetic replay inputs for both clients. --selftest instead
uses the development build, a local server, and the private replay snapshot.
Do not infer hang frequency from runs under the debugger.
"""

import argparse
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

from audio_frame_scene import PATHS, SCENE, check_ui, fixture
from godot_audio_watch import CATEGORIES, MAX_STOPS, ROUTES
from godot_expected import verify_godot_diagnostics
from godot_pair import REPO_ROOT, isolated_home, pair
from replay_start_scene import REPLAY_READY
from self_audit_live import verify_selftest

MONITOR = Path(__file__).resolve().with_name("godot_audio_watch.py")
HOLD = """
var _kept_streams: Array[AudioStreamGenerator] = []

func _keep_audio_stream(n: AudioStreamPlayer) -> void:
\tvar stream := n.stream as AudioStreamGenerator
\tif stream != null and not _kept_streams.has(stream):
\t\t_kept_streams.append(stream)

func _on_audio_node(n: Node) -> void:
\tif n is AudioStreamPlayer:
\t\tn.tree_exiting.connect(_keep_audio_stream.bind(n), CONNECT_ONE_SHOT)

func _initialize() -> void:
\tnode_added.connect(_on_audio_node)
"""


def once(text, key, replacement):
    if text.count(key) != 1:
        raise ValueError(f"scene anchor count for {key!r}: {text.count(key)}")
    return text.replace(key, replacement)


def run_scene(home, program, args, environment, limit):
    commands = [
        "set print thread-events off",
        "set disable-randomization off",
        "set startup-with-shell off",
        "set pagination off",
        "set confirm off",
        "set follow-fork-mode parent",
        "set detach-on-fork on",
        "handle SIGPIPE nostop noprint pass",
        "starti",
        f"python exec(open({str(MONITOR)!r}).read()); watches=install()",
        "continue",
    ]
    command = [
        "timeout",
        "-k",
        "10",
        str(limit),
        "gdb",
        "-nx",
        "-q",
        "--batch",
        "--return-child-result",
        "-iex",
        "set auto-load off",
        "-iex",
        "set debuginfod enabled off",
    ]
    for step in commands:
        command.extend(["-ex", step])
    env = dict(environment, DEBUGINFOD_URLS="", XDG_STATE_HOME=str(home / "state"))
    env.pop("GW2_CRASH_REPORTS", None)
    result = subprocess.run(
        [*command, "--args", *program, "--headless", "--disable-crash-handler", *args],
        env=env,
        cwd=home,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        errors="replace",
        check=False,
    )
    if result.returncode or re.search(r"^MIX stopped", result.stdout, re.M):
        reason = "no monitor report"
        for line in result.stdout.splitlines():
            if line.startswith(
                ("MIX stopped", "Python Exception", "@@SELFTEST_DONE", "@@SELFTEST_COVERAGE")
            ):
                reason = line[:224] if line.startswith("MIX stopped") else line[:145]
                if line.startswith(("MIX stopped", "Python Exception")):
                    break
        raise RuntimeError(
            f"{home.name}: debugger or child exited with {result.returncode} ({reason})"
        )
    return result.stdout


def read_counts(log, held):
    verify_godot_diagnostics("audio mix", log)
    if re.search(
        r"Python Exception|Error occurred in Python|^SCRIPT ERROR:|^MIX stopped", log, re.M
    ):
        raise ValueError("monitor or scene error")
    def counters(fields):
        result = dict(fields)
        if len(result) != len(fields):
            raise ValueError("duplicate mix field")
        return result

    [row] = [s[4:] for s in log.splitlines() if s.startswith("MIX ")]
    stats = json.loads(row, object_pairs_hook=counters)
    if not isinstance(stats, dict):
        raise ValueError("invalid mix record")
    required = {"pending", "matched", "set", "stops", "skip_enter", "skip_step"}
    groups = ("other", "matched")
    pairs = {f"pair_{group}_{source}_{kind}"
             for group in groups for source in ROUTES for kind in CATEGORIES}
    optional = pairs | {"other", "block512", "residue"} | {
        f"{field}_{group}"
        for field in ("zero", "output", "zero_rate", *ROUTES)
        for group in groups
    }
    if not required <= stats.keys() or stats.keys() - required - optional:
        raise ValueError("unexpected monitor fields")
    if any(type(n) is not int or n < 0 for n in stats.values()):
        raise ValueError("invalid counts")
    paired = stats["matched"] + stats.get("other", 0)
    if (
        not stats["set"]
        or not stats["matched"]
        or stats["pending"]
        or stats["stops"] > MAX_STOPS
        or stats["stops"] != 3 * paired + stats["set"] + stats["skip_enter"] + stats["skip_step"]
    ):
        raise ValueError(f"incomplete or unexpected mix observations: {stats}")
    if any(stats.get(field, 0) > paired for field in ("block512", "residue")):
        raise ValueError(f"inconsistent block observations: {stats}")
    for group in groups:
        totals = {kind: 0 for kind in CATEGORIES}
        for source in ROUTES:
            row = {kind: stats.get(f"pair_{group}_{source}_{kind}", 0) for kind in CATEGORIES}
            if sum(row.values()) != stats.get(f"{source}_{group}", 0):
                raise ValueError(f"incomplete rate provenance: {stats}")
            for kind, amount in row.items():
                totals[kind] += amount
        if (
            sum(totals.values()) != stats.get(group, 0)
            or totals["output"] != stats.get("output_" + group, 0)
            or totals["zero"] != stats.get("zero_rate_" + group, 0)
            or totals["zero"] + totals["small"] + totals["overflow"] != stats.get("zero_" + group, 0)
        ):
            raise ValueError(f"inconsistent rate observations: {stats}")
    if held and (stats.get("other") or stats.get("zero_matched") or stats.get("output_matched")):
        raise ValueError(f"generator tag or step changed with retention: {stats}")
    return stats


def replay_text(held):
    text = REPLAY_READY + SCENE
    if held:
        text = once(text, "    var report = []", "    var held_streams = []\n    var report = []")
        key = '                tracks.append(["humm",'
        text = once(
            text,
            key,
            "                if not held_streams.has(n.stream):\n"
            "                    held_streams.append(n.stream)\n" + key,
        )
        text = once(
            text,
            '    print("RESULT ",',
            '    print("RETAINED ",held_streams.size())\n    print("RESULT ",',
        )
    return text


def check_cleanup(log, held):
    if (
        re.search(r"^ERROR:", log, re.M)
        or log.count("DONE\n") != 1
        or re.findall(r"^DONE.*$", log, re.M) != ["DONE"]
        or re.findall(r"^RETAINED (.*)$", log, re.M) != (["1"] if held else [])
    ):
        raise ValueError("incomplete replay or cleanup")


def replay(work, original, rebuilt):
    for case in PATHS:
        views = []
        for held in (False, True):
            script = work / f"scene-{case}-{int(held)}.gd"
            script.write_text(replay_text(held), encoding="utf-8")
            for name, program in (("original", original), ("rebuilt", rebuilt)):
                home = work / f"{case}-{name}-hold{int(held)}"
                go = home / "go"
                env = isolated_home(home)
                env.update(GW2_GO=str(go), GW2_REPLAY=str(fixture(home, case)))
                go.touch()
                log = run_scene(
                    home,
                    program,
                    [
                        "--script",
                        script,
                        "--max-fps",
                        "100",
                        "--",
                        "--broker-address=127.0.0.1:9",
                        "--logger-port=0",
                        "--crash-report-address=127.0.0.1:9",
                    ],
                    env,
                    125,
                )
                try:
                    check_cleanup(log, held)
                except ValueError as exc:
                    raise ValueError(f"{home.name}: {exc}") from exc
                [row] = [json.loads(x[7:]) for x in log.splitlines() if x.startswith("RESULT ")]
                views.append(check_ui(row))
                print(home.name, read_counts(log, held), flush=True)
        if any(view != views[0] for view in views[1:]):
            raise ValueError(f"{case}: UI or sounds differed")


def read_selftest(log, held, script=None):
    coverage = verify_selftest(log, script)
    held_counts = re.findall(r"^RETAINED (.+)$", log, re.M)
    if (held and (len(held_counts) != 1 or int(held_counts[0]) <= 0)) or (
        not held and held_counts
    ):
        raise ValueError("missing or unexpected retained generators")
    return coverage, read_counts(log, held), int(held_counts[0]) if held else 0


def selftest(work, program, server):
    snapshot = REPO_ROOT / ".reference/replays/gw2-replays-snapshot/replays"
    if (
        not server.is_file()
        or not os.access(server, os.X_OK)
        or not (snapshot / "MANIFEST.tsv").is_file()
    ):
        raise ValueError("the local test server and replay snapshot are required")
    dest = work / "re" / "fixtures"
    dest.mkdir(parents=True)
    shutil.copy(REPO_ROOT / "re/fixtures/replay_player84.txt", dest)
    runner = work / "client/tools/selftest_runner.gd"
    script = runner.read_text(encoding="utf-8")
    for held in (False, True):
        home = work / f"selftest-hold{int(held)}"
        env = dict(
            isolated_home(home), GW2_SNAPSHOT=str(snapshot), GW2_NET_SERVER=str(server.resolve())
        )
        env.pop("GW2_SELFTEST_GROUP_DUMP", None)
        if held:
            extra = once(script, "func _initialize() -> void:\n", HOLD)
            extra = once(
                extra, "\tquit(code)", '\tprint("RETAINED ", _kept_streams.size())\n\tquit(code)'
            )
            runner.write_text(extra, encoding="utf-8")
        log = run_scene(
            home,
            program,
            ["--script", "res://tools/selftest_runner.gd", "--", "--selftest"],
            env,
            350,
        )
        coverage, stats, n = read_selftest(log, held, runner.with_name("selftest.gd"))
        print(home.name, coverage, stats, "retained", n, flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--client", required=True, type=Path)
    p.add_argument(
        "--selftest", type=Path, metavar="SERVE_MATCH", help="Run the developer suite only"
    )
    args = p.parse_args()
    if not __debug__:
        p.error("inherited UI checks require assertions")
    with pair(args.client.resolve(), snapshot_client=True) as (work, original, rebuilt):
        if args.selftest:
            selftest(work, rebuilt, args.selftest)
        else:
            replay(work, original, rebuilt)
        print("Complete captures. Report tag changes and zero steps separately.")


if __name__ == "__main__":
    main()
