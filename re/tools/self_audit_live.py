#!/usr/bin/env python3
"""Live runtime, Xvfb, Godot headless, and negative-control helpers for `self_audit.py`.

Split out of `re/tools/self_audit.py` to keep both modules cleanly under the
100 KB Tier 1 code budget while preserving the strict non-swallowing audit
contract across all live dual-end tools (`dual_end_diffeq_room`,
`dual_end_replay_truth`, `dual_end_bot_profile_truth`, etc.).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from typing import TYPE_CHECKING, Any, Callable

from godot_expected import ANSI, verify_godot_diagnostics, verify_import

if TYPE_CHECKING:
    from self_audit import AuditContext, StepResult, StepSpec

SELFTEST_COVERAGE_RE = re.compile(
    r"@@SELFTEST_COVERAGE\s+groups=(\d+)\s+checks=(\d+)\s+expected=(\d+)\s+missing=(\d+)\("
)


def find_free_display_num(start: int = 91, end: int = 180) -> int:
    """Return the first unused X11 display number in `[start, end)`."""
    for num in range(start, end):
        lock = Path(f"/tmp/.X{num}-lock")
        sock = Path(f"/tmp/.X11-unix/X{num}")
        if not lock.exists() and not sock.exists():
            return num
    raise RuntimeError(f"no free Xvfb display number in [{start}, {end})")


def parse_selftest_coverage(output: str) -> dict[str, int] | None:
    """Parse the `@@SELFTEST_COVERAGE` line emitted by `client/tools/selftest.gd`."""
    match = None
    for m in SELFTEST_COVERAGE_RE.finditer(output):
        match = m
    if match is None:
        return None
    return {
        "groups": int(match.group(1)),
        "checks": int(match.group(2)),
        "expected": int(match.group(3)),
        "missing": int(match.group(4)),
    }


HEADLESS_SERVER_PORT = 35245

# Reviewed script names. A partial client tree must not quietly shrink the suite.
PRINTED_CHECKS = frozenset(
    f"{name}_check.gd"
    for name in (
        "assemble base_classes curve_on_screen draw_classes entity_drawer function_drawer gdext "
        "obstacle_drawer plane_on_screen play_flow process_loop recovered_view signal_classes "
        "spike_class"
    ).split()
)
HEADLESS_CHECKS = PRINTED_CHECKS.union(
    f"{name}_check.gd"
    for name in (
        "audio_replay curve_replay drawer_subscriptions entity_replay global_broker lan_broadcast "
        "media_capture server_lifetime setup_messages setup_rows"
    ).split()
)


def _check_summary(name: str, log: str) -> int:
    """Require the named script's terminal record, including its own count."""
    label = "SPIKE" if name == "spike_class_check.gd" else name.removesuffix("_check.gd").upper()
    rows = [s for s in log.splitlines() if s.startswith(label + " ")]
    if len(rows) != 1:
        raise ValueError(f"expected one {label} summary, got {len(rows)}")
    if name == "media_capture_check.gd":
        pattern = r"MEDIA_CAPTURE checks=([1-9]\d*) failures=0"
    else:
        suffix = {
            "server_lifetime_check.gd": f", port {HEADLESS_SERVER_PORT}",
            "setup_rows_check.gd": ", 60 steps",
            "setup_messages_check.gd": ", 21 steps",
        }.get(name, "")
        pattern = label + r" ([1-9]\d*) passed, 0 failed" + suffix
    if name == "setup_messages_check.gd" and re.search(r"^[ \t]*TITLES ", log, re.M):
        raise ValueError("paired setup printed titles instead of checking them")
    match = re.fullmatch(pattern, rows[0])
    if not match or re.search(r"^[ \t]*(?:FAIL(?:ED:)? |SKIP )", log, re.M):
        raise ValueError(f"failed or incomplete {label} summary")
    verify_godot_diagnostics(name, log)
    if name in PRINTED_CHECKS:
        # These scripts print one success line from each ok() call.
        lines = log.splitlines()
        end = lines.index(rows[0])
        successes = [i for i, line in enumerate(lines) if line.startswith("ok   ") and line[5:].strip()]
        if len(successes) != int(match[1]) or successes[-1] >= end:
            raise ValueError(f"{label} assertions differ from the summary")
    return int(match[1])


def _selftest_groups(script: Path) -> dict[str, int]:
    source = script.read_text(encoding="utf-8")
    tables = re.findall(r"^const GROUP_EXPECT := \{\n(.*?)^\}$", source, re.M | re.S)
    if len(tables) != 1:
        raise ValueError("missing or duplicate GROUP_EXPECT")
    expected = {}
    for line in tables[0].splitlines():
        row = re.fullmatch(r'\s*"(\w+)":\s*([1-9]\d*),?\s*', line)
        if not row or row[1] in expected:
            raise ValueError("bad GROUP_EXPECT entry")
        expected[row[1]] = int(row[2])
    if not expected:
        raise ValueError("empty GROUP_EXPECT")
    return expected


def verify_selftest(log: str, script: Path | None = None) -> dict[str, int]:
    """Check the complete group ledger and completion marker, in addition to exit status."""
    verify_godot_diagnostics("selftest", log)
    if "@@SELFTEST_CAMPAIGN_FAILURE" in log:
        raise ValueError("campaign readiness failed")
    coverage = parse_selftest_coverage(log)
    if (
        not coverage
        or log.count("@@SELFTEST_COVERAGE") != 1
        or not coverage["groups"]
        or not coverage["checks"]
        or coverage["checks"] != coverage["expected"]
        or coverage["missing"]
        or re.search(r"^[ \t]*(?:SKIP |FAIL |SCRIPT ERROR:|@@SELFTEST_(?:SKIP|TIMEOUT))", log, re.M)
    ):
        raise ValueError(f"missing selftest coverage: {coverage}")
    expected = (
        f"@@SELFTEST_COVERAGE groups={coverage['groups']} checks={coverage['checks']} "
        f"expected={coverage['expected']} missing=0(claimed 0 / degraded 0 / silent 0)"
    )
    if expected not in log.splitlines():
        raise ValueError("incomplete or degraded coverage summary")
    groups = re.findall(
        r"^@@SELFTEST_GROUP (\S+) +checks=(\d+) +fails=0 +skips=0 +total=(\d+)$",
        log, re.M,
    )
    if (
        len(set(name for name, _, _ in groups)) != coverage["groups"]
        or len(groups) != log.count("@@SELFTEST_GROUP")
        or len(groups) != coverage["groups"]
    ):
        raise ValueError("missing, skipped, failed or duplicate group")
    if script is not None and {name: int(n) for name, n, _ in groups} != _selftest_groups(script):
        raise ValueError("selftest groups differ from GROUP_EXPECT")
    checks = 0
    for name, n, total in groups:
        checks += int(n)
        if checks != int(total):
            raise ValueError(f"inconsistent group total in {name}")
    if checks != coverage["checks"]:
        raise ValueError("inconsistent coverage")
    if (
        re.findall(r"^SELFTEST .*$", log, re.M) != [f"SELFTEST {checks} passed, 0 failed"]
        or re.findall(r"^@@SELFTEST_DONE.*$", log, re.M) != ["@@SELFTEST_DONE code=0"]
    ):
        raise ValueError("selftest did not finish")
    markers = re.findall(r"^(?:@@SELFTEST_(?:GROUP|COVERAGE|DONE)|SELFTEST) ", log, re.M)
    if markers != ["@@SELFTEST_GROUP "] * len(groups) + ["@@SELFTEST_COVERAGE ", "SELFTEST ", "@@SELFTEST_DONE "]:
        raise ValueError("out-of-order selftest report")
    return coverage



def _stage_godot_repo_links(repo_root: Path, ref_dir: Path, stage_root: Path) -> None:
    """Symlink repo-root sibling directories so `res://../re/...`, `../src`, and `../.reference` resolve."""
    for name in ("re", "src", "rsc"):
        src_path = (repo_root / name).resolve()
        dst_path = stage_root / name
        if src_path.exists() and not dst_path.exists():
            os.symlink(src_path, dst_path)
    if ref_dir.exists():
        dst_ref = stage_root / ".reference"
        if not dst_ref.exists():
            os.symlink(ref_dir.resolve(), dst_ref)


def _run_tampered_client_negative(tool_rel: str) -> Callable[[AuditContext, StepSpec], StepResult]:
    def _handler(ctx: AuditContext, spec: StepSpec) -> StepResult:
        import self_audit as sa

        dev_so = ctx.dev_so_path()
        if not dev_so.is_file():
            return sa.StepResult(
                name=spec.name,
                group=spec.group,
                cmd=spec.display_cmd or tool_rel,
                rc=1,
                duration_s=0.0,
                status="fail",
                expected_rc=spec.expected_rc,
                summary_tail=f"dev .so missing for tampered-client probe: {dev_so}",
            )
        work_root = ctx.repo_root / ".agent-work" / "self-audit-neg"
        work_root.mkdir(parents=True, exist_ok=True)
        tmp_dir = Path(tempfile.mkdtemp(prefix="tampered-client-", dir=work_root))
        try:
            client_dir = tmp_dir / "client"
            client_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ctx.repo_root / "client" / "project.godot", client_dir / "project.godot")
            local_dev = client_dir / "local_dev.so"
            shutil.copy2(dev_so, local_dev)
            gdext_text = (
                "[configuration]\n"
                'entry_symbol = "gdext_rust_init"\n'
                "compatibility_minimum = 4.1\n\n"
                "[libraries]\n"
                'linux.debug.x86_64 = "res://local_dev.so"\n'
                'linux.release.x86_64 = "res://local_dev.so"\n'
            )
            (client_dir / "gw2rebuild.gdextension").write_text(gdext_text, encoding="utf-8")
            cmd = [ctx.venv_python, str(ctx.repo_root / tool_rel), "--client", str(client_dir)]
            return sa._run_subprocess_step(ctx, spec, cmd)
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    return _handler


def validate_diffeq_report(data: dict[str, Any]) -> tuple[list[str], dict[str, Any], str]:
    """Validate emitted `dual_end_diffeq_room.py` JSON report and summarize key metrics."""
    errors: list[str] = []
    if data.get("ok") is not True:
        errors.append(f"report ok={data.get('ok')!r} != True")
    if data.get("function_mode") != "DiffEqFunction":
        errors.append(f"function_mode={data.get('function_mode')!r} != 'DiffEqFunction'")
    results = data.get("results") or []
    if len(results) != 2:
        errors.append(f"expected 2 DiffEq interop scenarios, found {len(results)}")
    cmp = data.get("cross_run_comparison") or {}
    if cmp.get("orig_rk4_oracle_all_ok") is not True:
        errors.append("orig_rk4_oracle_all_ok != True")
    if cmp.get("intra_room_client_parity_all_ok") is not True:
        errors.append("intra_room_client_parity_all_ok != True")
    for entry in results:
        name = entry.get("scenario", "?")
        if entry.get("match") is not True:
            errors.append(f"scenario {name} match != True")
        tap = entry.get("wire_tap") or {}
        if tap.get("injected_frames", 1) != 0 or tap.get("modified_frames", 1) != 0:
            errors.append(f"scenario {name} wire tap non-zero injection/modification: {tap}")
        if entry.get("contract_errors"):
            errors.append(f"scenario {name} contract_errors: {entry['contract_errors']}")
    details = {
        "total_scenarios": len(results),
        "passed_scenarios": data.get("passed_scenarios", 0),
        "orig_rk4_oracle_all_ok": cmp.get("orig_rk4_oracle_all_ok"),
        "rebuilt_so_sha256": (data.get("artifact_identity") or {}).get("actual_loaded_so_sha256"),
    }
    summary = (
        f"DiffEq RK4 3-way bit-exact: {details['passed_scenarios']}/{details['total_scenarios']} "
        f"scenarios PASS (orig_rk4_oracle_all_ok={details['orig_rk4_oracle_all_ok']})"
    )
    return errors, details, summary


def validate_replay_report(data: dict[str, Any]) -> tuple[list[str], dict[str, Any], str]:
    """Validate emitted `dual_end_replay_truth.py` JSON report (including CP 4 suppression)."""
    errors: list[str] = []
    if data.get("ok") is not True:
        errors.append(f"report ok={data.get('ok')!r} != True")
    parity = data.get("parity") or {}
    if parity.get("ok") is not True or parity.get("divergence_count") != 0:
        errors.append(f"replay parity failed: ok={parity.get('ok')!r}, divergences={parity.get('divergence_count')!r}")
    orig_cp4 = (data.get("original") or {}).get("checkpoint_4_endgame") or {}
    reb_cp4 = (data.get("rebuilt") or {}).get("checkpoint_4_endgame") or {}
    if orig_cp4.get("popup_visible") is not False:
        errors.append(f"original CP 4 EndingGame popup_visible={orig_cp4.get('popup_visible')!r} != False")
    if reb_cp4.get("popup_visible") is not False:
        errors.append(f"rebuilt CP 4 EndingGame popup_visible={reb_cp4.get('popup_visible')!r} != False")
    orig_cp1 = ((data.get("original") or {}).get("checkpoint_1_after_vf") or {}).get("line_summary", {}).get("lines") or [{}]
    orig_cp3 = ((data.get("original") or {}).get("checkpoint_3_turn2") or {}).get("line_summary", {}).get("lines") or [{}]
    details = {
        "replay": (data.get("replay") or {}).get("filename"),
        "divergence_count": parity.get("divergence_count"),
        "cp1_points": orig_cp1[0].get("point_count", 0),
        "cp3_points": orig_cp3[0].get("point_count", 0),
        "cp4_orig_popup_visible": orig_cp4.get("popup_visible"),
        "cp4_rebuilt_popup_visible": reb_cp4.get("popup_visible"),
        "rebuilt_so_sha256": (data.get("artifact_identity") or {}).get("actual_loaded_so_sha256"),
    }
    summary = (
        f"Replay 5-phase PASS (replay={details['replay']}, divergences={details['divergence_count']}, "
        f"cp1_pts={details['cp1_points']}, cp3_pts={details['cp3_points']}, "
        f"cp4_popup=False/False)"
    )
    return errors, details, summary


def validate_bot_profile_report(data: dict[str, Any]) -> tuple[list[str], dict[str, Any], str]:
    """Validate emitted `dual_end_bot_profile_truth.py` JSON report (Suites A & B)."""
    errors: list[str] = []
    if data.get("ok") is not True:
        errors.append(f"report ok={data.get('ok')!r} != True")
    bots = data.get("suite_a_bot_interop") or []
    if len(bots) != 2:
        errors.append(f"expected 2 Suite A bot interop scenarios, found {len(bots)}")
    for entry in bots:
        sc = entry.get("scenario", "?")
        if entry.get("match") is not True:
            errors.append(f"Suite A {sc} match != True")
        tap = entry.get("wire_tap") or {}
        if tap.get("injected_bytes", 1) != 0 or tap.get("modified_bytes", 1) != 0:
            errors.append(f"Suite A {sc} wire tap non-zero bytes: {tap}")
        shot = entry.get("bot_shot") or {}
        if shot.get("line_sha256_bit_exact") is not True:
            errors.append(f"Suite A {sc} bot_shot line_sha256_bit_exact != True")
    prof = data.get("suite_b_profile_audio")
    if not isinstance(prof, dict) or prof.get("match") is not True:
        errors.append(f"Suite B profile/audio match != True ({prof!r})")
        cfg_eq = False
        prof_divs = None
    else:
        par = prof.get("parity") or {}
        cfg_eq = bool((par.get("disk_player_config") or {}).get("byte_identical"))
        prof_divs = par.get("divergence_count")
        if not cfg_eq:
            errors.append("Suite B player.config byte_identical != True")
        if prof_divs != 0:
            errors.append(f"Suite B divergence_count={prof_divs!r} != 0")
    details = {
        "bot_passed": sum(1 for r in bots if r.get("match") is True),
        "bot_total": len(bots),
        "profile_match": isinstance(prof, dict) and prof.get("match") is True,
        "player_config_byte_identical": cfg_eq,
        "profile_divergences": prof_divs,
        "rebuilt_so_sha256": (data.get("artifact_identity") or {}).get("actual_loaded_so_sha256"),
    }
    summary = (
        f"Bot AI + PlayerScreen/Audio PASS (bot={details['bot_passed']}/{details['bot_total']} bit-exact, "
        f"player.config_byte_eq={cfg_eq}, profile_divs={prof_divs})"
    )
    return errors, details, summary


def make_live_json_step_handler(
    *,
    tool_rel: str,
    validator: Callable[[dict[str, Any]], tuple[list[str], dict[str, Any], str]],
    use_xvfb_display: bool = False,
    display_start: int = 91,
) -> Callable[[AuditContext, StepSpec], StepResult]:
    """Build a handler running a live dual-end tool with `--out-json` and strict JSON validation."""
    def _handler(ctx: AuditContext, spec: StepSpec) -> StepResult:
        import self_audit as sa

        live_dir = ctx.repo_root / ".agent-work" / "self-audit-live"
        live_dir.mkdir(parents=True, exist_ok=True)
        out_json = live_dir / f"{spec.name}.json"
        if out_json.exists():
            out_json.unlink()

        cmd = [
            ctx.venv_python,
            str(ctx.repo_root / tool_rel),
            "--rebuilt-so",
            str(ctx.player_so_path()),
            "--out-json",
            str(out_json),
        ]
        if use_xvfb_display:
            disp = find_free_display_num(start=display_start)
            cmd.extend(["--display-num", str(disp)])

        res = sa._run_subprocess_step(ctx, spec, cmd)
        if res.status != "pass":
            return res

        if not out_json.is_file():
            res.status = "fail"
            res.rc = 1
            res.summary_tail = f"MISSING REQUIRED JSON REPORT: {out_json}\n{res.summary_tail}"
            return res

        try:
            data = json.loads(out_json.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            res.status = "fail"
            res.rc = 1
            res.summary_tail = f"INVALID JSON REPORT ({out_json}): {exc}\n{res.summary_tail}"
            return res

        errors, details, summary = validator(data)
        details["out_json"] = str(out_json)
        res.details.update(details)
        if errors:
            res.status = "fail"
            res.rc = 1
            res.summary_tail = (
                "LIVE JSON CONTRACT VALIDATION FAILED:\n"
                + "\n".join(errors)
                + "\n"
                + res.summary_tail
            )
            return res

        res.summary_tail = f"{res.summary_tail}\n{summary}"
        return res

    return _handler


def build_dual_end_live_steps(ctx: AuditContext, add: Callable[..., None]) -> None:
    """Register all live dual-end verification steps (reusing release `player-build` `.so`)."""
    vpy, root = ctx.venv_python, ctx.repo_root
    player_so = ctx.player_so_path()
    live_dir = root / ".agent-work" / "self-audit-live"

    if ctx.rebuilt_so_override is None:
        add(
            "build_player_release_so",
            "dual_end_live",
            (
                "cargo",
                "build",
                "--frozen",
                "--release",
                "-p",
                "gw2-rebuild",
                "--lib",
                "--no-default-features",
                "--features",
                "player-build",
            ),
        )
    def _run_broker_cli_probe(run_ctx: AuditContext, spec: StepSpec) -> StepResult:
        import self_audit as sa

        cmd = [
            run_ctx.venv_python,
            str(run_ctx.repo_root / "re/tools/broker_cli_probe.py"),
            "--rebuilt-so",
            str(run_ctx.player_so_path()),
            "--display-num",
            str(find_free_display_num()),
            "--check-rooms",
        ]
        return sa._run_subprocess_step(run_ctx, spec, cmd)

    add(
        "broker_cli_probe",
        "dual_end_live",
        handler=_run_broker_cli_probe,
        needs_loopback=True,
        display_cmd=(
            f"{vpy} re/tools/broker_cli_probe.py --rebuilt-so {player_so} "
            "--display-num <free> --check-rooms"
        ),
    )
    add(
        "dual_end_room_truth",
        "dual_end_live",
        (vpy, str(root / "re/tools/dual_end_room_truth.py"), "--rebuilt-so", str(player_so)),
        needs_loopback=True,
    )
    add(
        "dual_end_physics_room",
        "dual_end_live",
        (vpy, str(root / "re/tools/dual_end_physics_room.py"), "--rebuilt-so", str(player_so)),
        needs_loopback=True,
    )
    add(
        "dual_end_diffeq_room",
        "dual_end_live",
        handler=make_live_json_step_handler(
            tool_rel="re/tools/dual_end_diffeq_room.py",
            validator=validate_diffeq_report,
            use_xvfb_display=False,
        ),
        needs_loopback=True,
        display_cmd=(
            f"{vpy} re/tools/dual_end_diffeq_room.py --rebuilt-so {player_so} "
            f"--out-json {live_dir / 'dual_end_diffeq_room.json'}"
        ),
    )
    add(
        "dual_end_replay_truth",
        "dual_end_live",
        handler=make_live_json_step_handler(
            tool_rel="re/tools/dual_end_replay_truth.py",
            validator=validate_replay_report,
            use_xvfb_display=True,
            display_start=92,
        ),
        needs_loopback=True,
        display_cmd=(
            f"{vpy} re/tools/dual_end_replay_truth.py --rebuilt-so {player_so} "
            f"--display-num <free> --out-json {live_dir / 'dual_end_replay_truth.json'}"
        ),
    )
    add(
        "dual_end_bot_profile_truth",
        "dual_end_live",
        handler=make_live_json_step_handler(
            tool_rel="re/tools/dual_end_bot_profile_truth.py",
            validator=validate_bot_profile_report,
            use_xvfb_display=True,
            display_start=94,
        ),
        needs_loopback=True,
        display_cmd=(
            f"{vpy} re/tools/dual_end_bot_profile_truth.py --rebuilt-so {player_so} "
            f"--display-num <free> --out-json {live_dir / 'dual_end_bot_profile_truth.json'}"
        ),
    )
    add(
        "multi_candidate_victory_check",
        "dual_end_live",
        (vpy, str(root / "re/tools/multi_candidate_victory_check.py"), "--rebuilt-so", str(player_so)),
        needs_loopback=True,
    )
    add(
        "dual_end_pilot_strict_check",
        "dual_end_live",
        (
            vpy,
            str(root / "re/tools/dual_end_pilot.py"),
            "--check",
            "--strict-rebuilt-sha",
            "--rebuilt-so",
            str(player_so),
        ),
        needs_loopback=True,
    )


def build_negative_steps(ctx: AuditContext, add: Callable[..., None]) -> None:
    """Register all adversarial negative controls (dev `.so`, orig `.so`, tampered `--client`)."""
    vpy, root = ctx.venv_python, ctx.repo_root
    dev_so, orig_so = ctx.dev_so_path(), ctx.orig_so_path()

    if ctx.dev_so_override is None:
        add(
            "build_dev_gdext_so",
            "negatives",
            ("cargo", "build", "--frozen", "-p", "gw2-rebuild", "--lib", "--features", "gdext-bindings"),
        )
    for tag, rel_tool, extra in (
        ("pilot", "re/tools/dual_end_pilot.py", ("--run",)),
        ("broker_cli", "re/tools/broker_cli_probe.py", ()),
        ("room_truth", "re/tools/dual_end_room_truth.py", ()),
        ("physics_room", "re/tools/dual_end_physics_room.py", ()),
        ("diffeq_room", "re/tools/dual_end_diffeq_room.py", ()),
        ("replay_truth", "re/tools/dual_end_replay_truth.py", ()),
        ("bot_profile_truth", "re/tools/dual_end_bot_profile_truth.py", ()),
        ("multi_victory", "re/tools/multi_candidate_victory_check.py", ()),
    ):
        add(
            f"neg_{tag}_reject_dev_so",
            "negatives",
            (vpy, str(root / rel_tool), *extra, "--rebuilt-so", str(dev_so)),
            expected_rc="nonzero",
            expected_output_substrings=("REJECTED", "gw2_"),
            needs_loopback=True,
        )
        add(
            f"neg_{tag}_reject_orig_so",
            "negatives",
            (vpy, str(root / rel_tool), *extra, "--rebuilt-so", str(orig_so)),
            expected_rc="nonzero",
            expected_output_substrings=("REJECTED", "ORIG_SO_SHA256"),
            needs_loopback=True,
        )
    for tag, rel_tool in (
        ("room_truth", "re/tools/dual_end_room_truth.py"),
        ("physics_room", "re/tools/dual_end_physics_room.py"),
        ("diffeq_room", "re/tools/dual_end_diffeq_room.py"),
        ("replay_truth", "re/tools/dual_end_replay_truth.py"),
        ("bot_profile_truth", "re/tools/dual_end_bot_profile_truth.py"),
    ):
        add(
            f"neg_tampered_client_{tag}",
            "negatives",
            handler=_run_tampered_client_negative(rel_tool),
            expected_rc="nonzero",
            expected_output_substrings=("REJECTED", "gw2_"),
            needs_loopback=True,
            display_cmd=f"{vpy} {rel_tool} --client <tampered-dev-gdextension>",
        )


POLYGON_ERROR = "ERROR: Invalid polygon data, triangulation failed."


def _polygon_errors(log: str, script: Path) -> dict[str, Any]:
    """Count messages on the shared pipe. Adjacent group ends do not identify a draw caller."""
    log = ANSI.sub("", log)
    count = log.count(POLYGON_ERROR)
    if not count:
        return {}
    try:
        known = _selftest_groups(script)
    except (OSError, ValueError):
        known = {}
    rows: list[dict[str, Any]] = []
    pending = 0
    previous = None
    done = False
    totals: dict[tuple[str | None, str | None, bool], int] = {}
    current: dict[bool, int] = {}

    def close_interval(end: str | None) -> None:
        # Only group names verified against the script can enter the report.
        for after, hits in current.items():
            key = previous, end, after
            totals[key] = totals.get(key, 0) + hits
        current.clear()

    for number, line in enumerate(log.splitlines(), 1):
        if line.startswith("@@SELFTEST_GROUP "):
            match = re.fullmatch(r"@@SELFTEST_GROUP (\w+) +checks=\d+ +fails=\d+ +skips=\d+ +total=\d+", line)
            following = match[1] if match and match[1] in known else None
            close_interval(following)
            previous = following
            for item in rows[pending:]:
                item["next_group_end"] = previous
            pending = len(rows)
        if line.startswith("@@SELFTEST_DONE "):
            done = True
        hits = line.count(POLYGON_ERROR)
        if hits:
            current[done] = current.get(done, 0) + hits
        for _ in range(min(hits, 16 - len(rows))):
            rows.append(dict(line=number, previous_group_end=previous, next_group_end=None, after_done=done))
    close_interval(None)
    intervals = [
        dict(previous_group_end=a, next_group_end=b, after_done=after, count=hits)
        for (a, b, after), hits in totals.items()
    ]
    return {"count": count, "first": rows, "intervals": intervals}


def _run_headless(
    cmd: list[str], cwd: Path, env: dict[str, str], timeout: int, *, merge: bool = False
) -> subprocess.CompletedProcess[str]:
    """Require a clean engine exit, even after the script reports success."""
    try:
        result = subprocess.run(
            cmd, cwd=cwd, env=env, stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT if merge else subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", check=False, timeout=timeout,
        )
        if result.stderr is None:
            result.stderr = ""
        return result
    except subprocess.TimeoutExpired as exc:
        # Captured pipes on TimeoutExpired can still be bytes in text mode.
        def text(value: str | bytes | None) -> str:
            return value.decode("utf-8", "replace") if isinstance(value, bytes) else value or ""

        message = f"Godot did not exit within {timeout}s"
        return subprocess.CompletedProcess(cmd, 124, text(exc.stdout), f"{text(exc.stderr)}\n{message}")


def _selftest_summary(log: str, coverage: dict[str, int] | None, ok: bool) -> str:
    """The coverage counter includes failed assertions and says nothing about skips."""
    if coverage is None:
        return "FAIL missing @@SELFTEST_COVERAGE"
    counts = (
        f"{coverage['checks']}/{coverage['expected']} "
        f"(groups={coverage['groups']}, missing={coverage['missing']})"
    )
    if ok:
        return "PASS " + counts
    summary = "FAIL checks=" + counts
    rows = re.findall(r"^SELFTEST (.*)$", log, re.M)
    if len(rows) == 1:
        reported = re.fullmatch(r"(\d+) passed, (\d+) failed(?:, \d+ skipped)?", rows[0])
        if reported and int(reported[1]) + int(reported[2]) == coverage["checks"]:
            summary += ", reported " + rows[0]
    return summary


def _godot_failure(proc: subprocess.CompletedProcess[str]) -> str:
    """Keep assertion failures even when an unrelated engine backtrace ends stderr."""
    import self_audit as sa

    stdout = proc.stdout.splitlines()
    stderr = proc.stderr.splitlines()
    reasons = [s.strip() for s in stdout if s.lstrip().startswith(("FAIL ", "@@SELFTEST_SKIP "))]
    result = [s for s in stdout if s.startswith(("SELFTEST ", "@@SELFTEST_TIMEOUT"))]
    errors = [s for s in stderr + stdout if s.lstrip().startswith(("ERROR:", "SCRIPT ERROR:", "thread "))]
    highlights = result[-1:] + reasons[:4] + errors[:2]
    if proc.returncode == 124:
        groups = [s for s in stdout if s.startswith("@@SELFTEST_GROUP ")]
        highlights.extend(groups[-1:])
    if not highlights:
        return sa.summarize_output(proc.stdout, proc.stderr)
    if proc.returncode == 124 and stderr:
        highlights.append(stderr[-1])
    return "\n".join(line[:240] for line in highlights)


def run_godot_suite(ctx: AuditContext, spec: StepSpec) -> StepResult:
    """Run all 24 headless `client/tools/*_check.gd` scripts + `selftest` against a fresh staged debug build."""
    import self_audit as sa

    t0 = time.monotonic()
    godot = ctx.godot_bin_path()
    if not godot.is_file():
        return sa.StepResult(
            name=spec.name,
            group=spec.group,
            cmd="headless Godot 24/24 + selftest",
            rc=1,
            duration_s=time.monotonic() - t0,
            status="fail",
            summary_tail=f"Godot binary not found: {godot}",
        )
    dev_so = ctx.dev_so_path()
    serve_match = ctx.target_dir / "debug" / "examples" / "serve_match"
    if not dev_so.is_file() or not serve_match.is_file():
        return sa.StepResult(
            name=spec.name,
            group=spec.group,
            cmd="headless Godot 24/24 + selftest",
            rc=1,
            duration_s=time.monotonic() - t0,
            status="fail",
            summary_tail=f"missing fresh debug artifacts: so={dev_so.is_file()} serve_match={serve_match.is_file()}",
        )

    work_root = ctx.repo_root / ".agent-work" / "self-audit-godot"
    work_root.mkdir(parents=True, exist_ok=True)
    stage_root = Path(tempfile.mkdtemp(prefix="run-", dir=work_root))
    try:
        staged_client = stage_root / "client"
        shutil.copytree(
            ctx.repo_root / "client",
            staged_client,
            ignore=shutil.ignore_patterns(".godot", "*.so", "*.dll", "*.dylib", "assets"),
        )
        _stage_godot_repo_links(ctx.repo_root, ctx.ref_dir, stage_root)
        shutil.copy2(dev_so, staged_client / "libgw2_rebuild.so")
        repo_assets = ctx.repo_root / "client" / "assets"
        if repo_assets.is_dir():
            os.symlink(repo_assets.resolve(), staged_client / "assets")
        else:
            pck = ctx.ref_dir / "game" / "Graphwar.pck"
            if pck.is_file():
                ex = subprocess.run(
                    [
                        ctx.sys_python,
                        str(ctx.repo_root / "re/tools/extract_assets.py"),
                        "--pck",
                        str(pck),
                        "--out",
                        str(staged_client / "assets"),
                    ],
                    cwd=ctx.repo_root,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                if ex.returncode != 0:
                    return sa.StepResult(
                        name=spec.name,
                        group=spec.group,
                        cmd="extract_assets for staged godot",
                        rc=ex.returncode,
                        duration_s=time.monotonic() - t0,
                        status="fail",
                        summary_tail=sa.summarize_output(ex.stdout, ex.stderr),
                    )

        def _mk_env(tag: str) -> dict[str, str]:
            home = stage_root / f"home-{tag}"
            data = home / "data"
            cfg = home / "config"
            cache = home / "cache"
            pics = home / "pictures"
            for d in (home, data, cfg, cache, pics):
                d.mkdir(parents=True, exist_ok=True)
            (cfg / "user-dirs.dirs").write_text(f'XDG_PICTURES_DIR="{pics}"\n', encoding="utf-8")
            env = ctx.cargo_env().copy()
            # The paired trace mode emits titles instead of comparing them.
            env.pop("GW2_SETUP_TRACE", None)
            env.pop("GW2_SETUP_ROWS", None)
            # The optional table dump is not part of the group ledger.
            env.pop("GW2_SELFTEST_GROUP_DUMP", None)
            env.update({
                "HOME": str(home),
                "XDG_DATA_HOME": str(data),
                "XDG_CONFIG_HOME": str(cfg),
                "XDG_CACHE_HOME": str(cache),
                "GW2_NET_SERVER": str(serve_match),
                "GW2_SERVE_MATCH": str(serve_match),
                "GW2_SNAPSHOT": str(ctx.replays_dir_path()),
                "GW2_BROKER_ADDR": "off",
                "GW2_CAPTURE_TEST_DIR": str(pics),
            })
            return env

        imp = _run_headless(
            [str(godot), "--headless", "--path", str(staged_client), "--import"],
            ctx.repo_root, _mk_env("import"), timeout=300,
        )
        error = None
        if imp.returncode:
            error = _godot_failure(imp)
        else:
            try:
                verify_import(f"{imp.stdout}\n{imp.stderr}")
            except ValueError as exc:
                error = f"import (rc=0 rejected): {exc}"
        if error is not None:
            return sa.StepResult(
                name=spec.name,
                group=spec.group,
                cmd="godot --headless --import",
                rc=imp.returncode or 1,
                duration_s=time.monotonic() - t0,
                status="fail",
                summary_tail=error,
            )

        scripts = sorted((staged_client / "tools").glob("*_check.gd"))
        failures: list[str] = []
        found = {p.name for p in scripts}
        missing = sorted(HEADLESS_CHECKS - found)
        unknown = sorted(found - HEADLESS_CHECKS)
        if missing or unknown:
            failures.append(f"script inventory differs: missing={missing} unexpected={unknown}")
        skipped: list[str] = []
        completed: dict[str, int] = {}
        for sc in scripts:
            extra_args: list[str] = []
            if sc.name == "lan_broadcast_check.gd":
                extra_args = ["--", "--broadcast-port=0"]
            elif sc.name == "server_lifetime_check.gd":
                extra_args = ["--", "--broadcast-port=0", f"--server-port={HEADLESS_SERVER_PORT}"]
            cmd = [
                str(godot),
                "--headless",
                "--path",
                str(staged_client),
                "--script",
                f"res://tools/{sc.name}",
                *extra_args,
            ]
            proc = _run_headless(cmd, ctx.repo_root, _mk_env(sc.stem), timeout=120)
            if proc.returncode == 0:
                output = f"{proc.stdout}\n{proc.stderr}"
                if re.search(r"^[ \t]*SKIP ", output, re.M):
                    skipped.append(sc.name)
                    failures.append(f"{sc.name}: skipped assertions")
                    continue
                try:
                    completed[sc.name] = _check_summary(sc.name, output)
                except ValueError as exc:
                    failures.append(f"{sc.name}: {exc}")
            else:
                failures.append(
                    f"{sc.name} (rc={proc.returncode}): "
                    f"{_godot_failure(proc)}"
                )

        # Run selftest and enforce strict @@SELFTEST_COVERAGE missing=0 (reject degraded runs even if rc=0)
        st_cmd = [
            str(godot),
            "--headless",
            "--path",
            str(staged_client),
            "--script",
            "res://tools/selftest_runner.gd",
            "--",
            "--selftest",
        ]
        st = _run_headless(st_cmd, ctx.repo_root, _mk_env("selftest"), timeout=300, merge=True)
        script = staged_client / "tools" / "selftest.gd"
        polygons = _polygon_errors(st.stdout, script)
        output = f"{st.stdout}\n{st.stderr}"
        cov = parse_selftest_coverage(output)
        selftest_ok = False
        if st.returncode != 0:
            failures.append(f"selftest (rc={st.returncode}): {_godot_failure(st)}")
        else:
            try:
                verify_selftest(output, script)
                if "ERROR:" in ANSI.sub("", output):
                    raise ValueError("Godot diagnostic on an incomplete output line")
            except (ValueError, OSError) as exc:
                failures.append(f"selftest (rc=0 rejected): {exc}")
            else:
                selftest_ok = True

        campaign_failures = [
            row[:240] for row in output.splitlines() if row.startswith("@@SELFTEST_CAMPAIGN_FAILURE ")
        ]
        failures.extend(campaign_failures)

        if polygons:
            first = polygons["first"][0]
            failures.append(
                f"selftest polygon errors={polygons['count']}, first line={first['line']}, "
                f"adjacent group ends={first['previous_group_end']!r}, {first['next_group_end']!r}"
            )

        passed = len(completed)
        summary = (
            f"headless *_check.gd: {passed}/{len(scripts)} passed; "
            f"selftest={_selftest_summary(output, cov, selftest_ok)}"
        )
        if failures:
            summary += "\n" + "\n".join(failures)
        return sa.StepResult(
            name=spec.name,
            group=spec.group,
            cmd=f"godot --headless ({len(scripts)} *_check.gd + selftest)",
            rc=1 if failures else 0,
            duration_s=time.monotonic() - t0,
            status="fail" if failures else "pass",
            summary_tail=summary,
            details={
                "check_scripts_total": len(scripts),
                "check_scripts_passed": passed,
                "check_scripts_missing": missing,
                "check_scripts_skipped": skipped,
                "check_assertion_counts": completed,
                "selftest_ok": selftest_ok,
                "selftest_coverage": cov,
                **({"campaign_failures": campaign_failures} if campaign_failures else {}),
                **({"selftest_polygon_errors": polygons} if polygons else {}),
            },
        )
    finally:
        shutil.rmtree(stage_root, ignore_errors=True)
