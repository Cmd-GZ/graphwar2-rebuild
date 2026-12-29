#!/usr/bin/env python3
"""Run the public native checks. No installed game, personal files or secrets."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

from check_player_build_isolation import (
    check_binary as check_binary, check_player_dep_info as check_player_dep_info,
    require,
)
from clean_player import export_player
from check_player_export import check_export
from player_ci import (
    IOS, TARGETS, annotate, cargo_run, check_ios_library as check_ios_library,
    failed_checks as failed_checks, native_host, summary, test_report,
)

ROOT = Path(__file__).resolve().parents[2]
SUITES = (
    "enum_codec_truth",
    "event_layout_truth",
    "events",
    "function_token_truth",
    "game_recorder_truth",
    "graphwar_event",
    "graphwar_color_manager",
    "graphwar_module_container",
    "graphwar_player_manager",
    "graphwar_rank_manager",
    "graphwar_name_manager",
    "replay_reader_truth",
    "replay_player_truth",
    "replay_function_truth",
    "lobby_replay_control_truth",
    "graphwar_replay_control",
    "diff_conv",
    "diffconv_parity",
    "replay_diff",
    "replay_endings_truth",
)
PRIVATE = {
    "real_corpus_replays_that_are_byte_identical",
    "conv_layer_matches_the_kernel_bit_for_bit_on_the_fixed_sample",
    "full_corpus_parity_matches_the_documented_command",
    "all_replay_frames_match_sender_and_linux_receiver",
    "replay_list_and_clicks_on_frozen_snapshot",
    "real_corpus_smoke_if_present",
    "recorded_inputs_up_to_each_ending",
    "replay_endpoints_and_original_point_vectors",
    "original_checkpoint_tables_on_every_frozen_replay",
    "frozen_replays_compare_original_input_and_typed_reencode_separately",
}


def player_stage(stage, target):
    """Run only the player scripts from the selected commit in a fresh process."""
    with tempfile.TemporaryDirectory(prefix="gw2-native-") as work:
        root = Path(work).resolve() / "source"
        commit = export_player(root)
        print(f"Player {stage} from {commit}", flush=True)
        receipt = root.parent / "player-result"
        env = os.environ.copy()
        if stage == "smoke" and env.get("GODOT"):
            # Resolve relative paths and PATH entries before changing the working directory.
            from client_toolchain import supplied_godot
            env["GODOT"] = os.fspath(supplied_godot(env["GODOT"]))
        subprocess.run(
            [sys.executable, "-E", "-s", "-B", "-X", "utf8",
             "build_support/player_ci.py", stage, target, "--receipt", str(receipt)],
            cwd=root, env=env, check=True,
        )
        require(
            not receipt.is_symlink() and receipt.is_file()
            and receipt.read_bytes() == f"{stage} {target}\n".encode("ascii"),
            f"missing or wrong completion record for {stage} on {target}",
        )
        check_export(ROOT, commit, root)
        summary(f"Verified clean {stage} source at `{commit[:12]}` before and after the check.")


def build_player(target):
    player_stage("player", target)


def smoke(target):
    player_stage("smoke", target)


def _test_lines(output):
    counts = re.findall(
        r"^test result: (ok|FAILED)\. (\d+) passed; (\d+) failed; (\d+) ignored;"
        r" (\d+) measured; (\d+) filtered out;",
        output,
        re.M,
    )
    ignored = re.findall(r"^test (\S+) \.\.\. ignored(?:, .*)?$", output, re.M)
    passed = re.findall(r"^test (\S+)(?: - should panic)? \.\.\. ok$", output, re.M)
    return counts, ignored, passed


def totals(counts):
    return tuple(sum(int(row[i]) for row in counts) for i in (1, 2, 3))


WINDOWS_ORACLE = "windows_function::original_windows_function_entries"


def declared_cases(suite, windows):
    """These integration suites use top-level tests plus one Windows-only module."""
    source = (ROOT / "re/tests" / f"{suite}.rs").read_text(encoding="utf-8")
    names = re.findall(
        r"^#\[test\]\s*\n(?:#\[(?:cfg_attr|ignore|should_panic)\b[^\]]*\]\s*\n)*"
        r"fn (\w+)\(",
        source,
        re.M,
    )
    require(
        len(set(names)) == source.count("#[test]") > 0,
        f"review test declarations for {suite}",
    )
    cases = set(names)
    if windows and suite == "function_token_truth":
        cases.add(WINDOWS_ORACLE)
    return cases


def results(output):
    output = test_report(output)
    counts, ignored, passed = _test_lines(output)
    blocks = re.split(r"^[ \t]*Running (.+)$", output, flags=re.M)
    return counts, ignored, passed, list(zip(blocks[1::2], blocks[2::2]))


def suite_rows(blocks, windows):
    """Account for each selected binary, including missing or aborted runs."""
    suffix = r"\.exe" if windows else ""
    private = PRIVATE | ({WINDOWS_ORACLE} if windows else set())
    rows = {}
    for label, text in blocks:
        header = re.fullmatch(
            r"(?:re/)?tests/(\w+)\.rs \((?:.*/)?\1-[0-9a-f]+" + suffix + r"\)",
            label.replace("\\", "/"),
        )
        if not header or header[1] not in SUITES:
            continue  # validate also requires exactly one block per selected suite
        suite = header[1]
        if suite in rows:
            rows[suite] = ("duplicate", None)
            continue
        counts, ignored, passed = _test_lines(text)
        if len(counts) != 1:
            rows[suite] = ("incomplete", None)
            continue
        row = counts[0]
        n, failed, skipped = totals(counts)
        expected = declared_cases(suite, windows)
        failures = re.findall(r"^test (\S+)(?: - should panic)? \.\.\. FAILED$", text, re.M)
        if not (
            re.findall(r"^running (\d+) tests?$", text, re.M) == [str(len(expected))]
            and row[4:] == ("0", "0")
            and n == len(passed)
            and failed == len(failures)
            and skipped == len(ignored)
            and n + failed + skipped == len(expected)
            and set(passed + failures + ignored) == expected
            and set(ignored) == expected & private
        ):
            rows[suite] = ("inconsistent", None)
            continue
        state = "ran" if n else "ignored only"
        if failed or row[0] != "ok":
            state = "failed"
        rows[suite] = (state, (n, failed, skipped))
    return {name: rows.get(name, ("not reported", None)) for name in SUITES}


def suite_table(rows):
    lines = [
        "| Regression suite | Passed | Failed | Ignored | Status |",
        "| --- | ---: | ---: | ---: | --- |",
    ]
    for name, (state, counts) in rows.items():
        values = " | ".join(map(str, counts)) if counts is not None else "— | — | —"
        lines.append(f"| `{name}` | {values} | {state} |")
    return "\n".join(lines)


def validate(counts, ignored, passed, blocks, *, windows=False, report=False):
    private = PRIVATE | ({WINDOWS_ORACLE} if windows else set())
    rows = suite_rows(blocks, windows)
    if report:
        summary(suite_table(rows))
    require(
        len(rows) == len(blocks) == len(SUITES)
        and all(state in {"ran", "ignored only"} for state, _ in rows.values()),
        "missing, duplicate, failed or inconsistent suite results",
    )
    n, failed, skipped = totals(counts)
    require(
        len(counts) == len(SUITES) and n > 0 and not failed,
        "missing or unsuccessful suites",
    )
    require(
        all(
            row[0] == "ok" and row[4:] == ("0", "0") and int(row[1]) + int(row[3]) > 0
            for row in counts
        ),
        "empty, filtered or incomplete test run",
    )
    require(
        skipped == len(ignored) == len(private) and set(ignored) == private,
        "unexpected ignored tests or a private test counted as executed",
    )
    require(
        n == len(passed) and not private.intersection(passed),
        "unaccounted passes or a private test reported as passed",
    )


def regressions():
    require(
        not (ROOT / ".reference").exists(),
        "run public tests in a clean checkout without .reference",
    )
    require(
        not any(
            v in os.environ
            for v in (
                "GW2_REPLAY_DIR",
                "GW2_PARITY_FULL",
                "GW2_REQUIRE_REPLAY_SNAPSHOT",
                "GW2_ORACLE_PYTHON",
                "GW2_T126_PRINT_CHILD",
            )
        ),
        "public checks cannot use local replay or child-process overrides",
    )
    cmd = [
        "cargo",
        "test",
        "--locked",
        "-p",
        "gw2-re",
        "--no-default-features",
        "--no-fail-fast",
    ]
    for name in SUITES:
        cmd += ["--test", name]
    cmd += ["--", "--test-threads=1", "--format", "pretty"]
    process = cargo_run(cmd, cwd=ROOT)
    counts, ignored, passed, blocks = results(process.stdout)
    windows = sys.platform == "win32"
    n, failed, skipped = totals(counts)
    if process.returncode != 0:
        summary(suite_table(suite_rows(blocks, windows)))
        summary(
            f"**Regression command failed** · {failed} reported failures · {skipped} ignored "
            f"· {len(counts)}/{len(SUITES)} suites reported. No overall pass."
        )
    not_run = set(ignored) & (PRIVATE | {WINDOWS_ORACLE})
    if not_run:
        summary(
            "**Not run** · private replays, Windows DLL or explicit opt-in required\n\n"
            + "\n".join(f"- `{name}`" for name in sorted(not_run))
        )
    summary(
        "**Scope** · Public regression tests use checked-in fixtures. "
        "The optional recorder and replay machine-code "
        "comparisons are outside the test counts."
    )
    process.check_returncode()
    validate(counts, ignored, passed, blocks, windows=windows, report=True)
    ran = sum(int(row[1]) > 0 for row in counts)
    annotate(
        "notice",
        f"{n} passed, {failed} failed, {skipped} ignored. {ran}/{len(SUITES)} suites ran tests.",
    )
    summary(
        f"**Public regression results** · {n} passed · {failed} failed · {skipped} ignored "
        f"· {ran}/{len(SUITES)} suites ran tests · {len(counts) - ran} entirely ignored"
    )


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("stage", choices=("player", "tests", "smoke"))
    cli.add_argument("target", choices=(*TARGETS, IOS))
    args = cli.parse_args()
    if args.target == IOS and args.stage != "player":
        cli.error("iPhoneOS is a compile-only target")
    try:
        native_host(args.target)
        if args.stage == "player":
            build_player(args.target)
        elif args.stage == "smoke":
            smoke(args.target)
        else:
            regressions()
    except Exception as exc:
        annotate(
            "error", f"{args.stage} on {args.target} failed ({type(exc).__name__})."
        )
        summary(f"**Failed** · {args.stage} on `{args.target}`. See the failing step.")
        raise


if __name__ == "__main__":
    main()
