#!/usr/bin/env python3
"""Conservation-verified HashMap/HashSet construction-order comparison (original Linux 2.0.60 vs rebuilt).

Tracks every RandomState::new::KEYS k0 increment on every thread (main, server#*, search#*),
verifies 100% k0 conservation (zero gaps between consecutive writes), canonicalizes every
construction site, and separates production implementation differences from upstream gdext,
dev-only diagnostic scaffolds, and proven wall-clock polling-frame timing.
"""
from __future__ import annotations

import argparse
from pathlib import Path
import sys

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from bot_opening_scene import worker_entry
from gdext_startup import check_raw_prefix, player_profile
from godot_pair import pair
from id_lifetime_probe import DEFAULT_CLIENT

# Re-export modular helpers so existing imports from hashmap_order_scene remain stable.
from hashmap_order_analysis import (
    STARTUP_PHASES,
    annotate_and_verify,
    canonical_orig,
    canonical_reb,
    canonical_reb_release,
    compare_main_ledger,
    compare_thread_ledgers,
    expand_canonical,
    extract_map_type,
    is_dev_diag_event,
    resolve_rebuilt_frame,
    simplify_rebuilt_stack,
    strip_validated_regex_triples,
    summarize_pair,
)
from hashmap_order_runner import TraceFailure, build_agent_js, run_traced, run_two_process_traced
from hashmap_order_scenarios import (
    CUSTOM_DRIVER,
    EXTRA_CASES_GD,
    ScenarioSpec,
    assert_executed_matches_requested,
    parse_only_selector,
    resolve_selected_scenarios,
    scenarios_list,
)
from hashmap_order_static import (
    DEV_DIAG_FIRST_FRAME_MARKERS,
    DEV_DIAG_MARKERS,
    GDEXT_REB_MARKERS,
    LEDGER,
    ORIG_FN_NAMES,
    ORIG_FORCE_UPDATE_CB_FN,
    ORIG_GDEXT_SITES,
    ORIG_GETIT_FNS,
    ORIG_RESUB_FN,
    ORIG_SHARED_CALLER_FNS,
    ORIG_SO,
    ORIG_TLS_GOT,
    TEXTURE_LOADER_ORDER,
    extract_orig_k0_sites,
    extract_rebuilt_release_k0_sites,
    find_orig_fde,
    parse_elf_sections,
    parse_fdes,
    resolve_rebuilt_backend_subs,
    resolve_rebuilt_force_update_cb,
    resolve_rebuilt_release_hooks,
    resolve_rebuilt_rs_sites,
    static_check,
)
from hashmap_order_truth import (
    OUT,
    atomic_write_truth,
    check_player_counts,
    load_truth_file,
    validate_cli_modes,
    verify_against_truth,
)

__all__ = [
    "STARTUP_PHASES", "annotate_and_verify", "canonical_orig", "canonical_reb", "canonical_reb_release",
    "compare_main_ledger", "compare_thread_ledgers", "expand_canonical", "extract_map_type", "is_dev_diag_event",
    "resolve_rebuilt_frame", "simplify_rebuilt_stack", "strip_validated_regex_triples", "summarize_pair",
    "TraceFailure", "build_agent_js", "run_traced", "run_two_process_traced", "CUSTOM_DRIVER", "EXTRA_CASES_GD",
    "ScenarioSpec", "assert_executed_matches_requested", "parse_only_selector", "resolve_selected_scenarios",
    "scenarios_list", "DEV_DIAG_FIRST_FRAME_MARKERS", "DEV_DIAG_MARKERS", "GDEXT_REB_MARKERS", "LEDGER",
    "ORIG_FN_NAMES", "ORIG_FORCE_UPDATE_CB_FN", "ORIG_GDEXT_SITES", "ORIG_GETIT_FNS", "ORIG_RESUB_FN",
    "ORIG_SHARED_CALLER_FNS", "ORIG_SO", "ORIG_TLS_GOT", "TEXTURE_LOADER_ORDER", "extract_orig_k0_sites",
    "extract_rebuilt_release_k0_sites", "find_orig_fde", "parse_elf_sections", "parse_fdes",
    "resolve_rebuilt_backend_subs", "resolve_rebuilt_force_update_cb", "resolve_rebuilt_release_hooks",
    "resolve_rebuilt_rs_sites", "static_check", "OUT", "atomic_write_truth", "check_player_counts",
    "load_truth_file", "validate_cli_modes", "verify_against_truth", "DEFAULT_CLIENT", "build_arg_parser",
    "execute_scenarios", "main",
]


def _format_summary_line(row: dict) -> str:
    if row.get("kind") == "two_process":
        parts = []
        for sub in ("host", "remote"):
            sr = row[sub]
            s_str = ", ".join(f"{k}={v['count']}" for k, v in sr["servers"].items())
            parts.append(
                f"{sub}(servers=[{s_str}] main_biz={sr['main_orig_biz']}/{sr['main_reb_biz']} "
                f"non_rx={sr['main_non_regex_biz']} gdext={sr['gdext_orig']}/{sr['gdext_reb']} "
                f"dev_diag={sr['dev_diag_count']})"
            )
        return f"{row['scenario']:20s} " + " | ".join(parts)
    s_str = ", ".join(f"{k}={v['count']}" for k, v in row["servers"].items())
    q_str = ", ".join(f"{k}={v['count']}" for k, v in row["searches"].items())
    return (
        f"{row['scenario']:20s} servers=[{s_str}] searches=[{q_str}] "
        f"main_biz={row['main_orig_biz']}/{row['main_reb_biz']} "
        f"non_rx={row['main_non_regex_biz']} "
        f"gdext={row['gdext_orig']}/{row['gdext_reb']} dev_diag={row['dev_diag_count']}"
    )


def build_arg_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--client", type=Path, default=DEFAULT_CLIENT)
    ap.add_argument("--only", help="Comma-separated scenario names (strictly validated)")
    ap.add_argument("--include-tier3", action="store_true", help="Also run tier-3 31k-map bot searches")
    ap.add_argument(
        "--include-extended",
        action="store_true",
        help="Also run extended scenarios (p3_diffeq_tier3, p2_two_process_remote)",
    )
    ap.add_argument(
        "--all",
        action="store_true",
        dest="include_all",
        help="Run all scenarios (equivalent to --include-tier3 --include-extended)",
    )
    ap.add_argument("--strict-main", action="store_true", help="Check the staged player's binding prefix and reject diagnostic maps on main")
    ap.add_argument("--handoff-stack", action="store_true",
                    help="In --case1-handoff, also check the calls enclosing each echo construction")
    ap.add_argument("--case1-handoff", choices=("passive", "peek", "delay"),
                    help="Observe the first handoff instead of the fixed wait in --check --only p3_bot_case1")
    ap.add_argument("--rematch-polygons", action="store_true",
                    help="Trace rejected geometry in --check --only p3_bot4_rematch")
    ap.add_argument("--p1-tail", action="store_true",
                    help="Add parser/shot call context to p1_mid server mismatch diagnostics")
    ap.add_argument("--static-check", action="store_true", help="Verify Linux 2.0.60 static sites and TSV ledger only")
    ap.add_argument("--write", action="store_true", help="Atomically write truth summary (mutually exclusive with --check)")
    ap.add_argument("--check", action="store_true", help="Independently verify live runs against a truth file")
    ap.add_argument("--out", type=Path, default=None, help="Distinct output truth JSONL path for --write")
    ap.add_argument("--truth", type=Path, default=None, help="Read-only truth JSONL path for --check")
    return ap


def execute_scenarios(
    specs: list[ScenarioSpec],
    client_path: Path,
    *,
    strict_main: bool,
    p1_tail: bool = False,
    rematch_polygons: bool = False,
) -> tuple[list[dict], str | None]:
    results: list[dict] = []
    with pair(client_path, snapshot_client=True) as (stage, _, client):
        reb_dir = client[-1]
        image = reb_dir / "libgw2_rebuild.so"
        profile = player_profile(image) if strict_main else None
        reb_worker = worker_entry(image)

        def summarize(name, orig, reb, phases):
            row = summarize_pair(name, orig, reb, strict_main=strict_main, allowed_polling_phases=phases)
            if profile is not None:
                check_raw_prefix(orig["ledgers"]["main"]["events"], False, "old-lazy")
                check_raw_prefix(reb["ledgers"]["main"]["events"], True, profile)
                check_player_counts(row, profile)
            return row

        for spec in specs:
            if spec.kind == "two_process":
                orig_pair = run_two_process_traced(
                    "original", reb_dir, stage,
                    host_cfg_base=spec.driver_cfg,
                    scenario_name=spec.name, pin_hash=spec.seed, pin_chacha=spec.chacha,
                    turn_mode=spec.driver_cfg.get("turn_mode", "seq"),
                    soldiers=int(spec.driver_cfg.get("soldiers", 2)),
                    timeout_s=spec.timeout_s,
                )
                reb_pair = run_two_process_traced(
                    "rebuilt", reb_dir, stage,
                    host_cfg_base=spec.driver_cfg,
                    scenario_name=spec.name, pin_hash=spec.seed, pin_chacha=spec.chacha,
                    turn_mode=spec.driver_cfg.get("turn_mode", "seq"),
                    soldiers=int(spec.driver_cfg.get("soldiers", 2)),
                    timeout_s=spec.timeout_s,
                )
                host_row = summarize(f"{spec.name}[host]", orig_pair["host"], reb_pair["host"], frozenset())
                remote_row = summarize(
                    f"{spec.name}[remote]", orig_pair["remote"], reb_pair["remote"], spec.allowed_polling_phases
                )
                row = dict(scenario=spec.name, kind="two_process", host=host_row, remote=remote_row)
            else:
                trace_tail = p1_tail and spec.name == "p1_mid"
                orig_bot = (0x438780, spec.bot_inputs) if spec.bot_inputs else None
                reb_bot = (reb_worker, spec.bot_inputs) if spec.bot_inputs else None
                orig = run_traced(
                    "original", spec.driver_cfg, reb_dir, stage,
                    scenario_name=spec.name, pin_hash=spec.seed, pin_chacha=spec.chacha,
                    bot_test=orig_bot,
                    p1_tail=trace_tail,
                    rematch_polygons=rematch_polygons,
                    seed_campaign_save=spec.seed_campaign_save,
                    seed_replay=spec.seed_replay,
                    timeout_s=spec.timeout_s,
                )
                reb = run_traced(
                    "rebuilt", spec.driver_cfg, reb_dir, stage,
                    scenario_name=spec.name, pin_hash=spec.seed, pin_chacha=spec.chacha,
                    bot_test=reb_bot,
                    p1_tail=trace_tail,
                    rematch_polygons=rematch_polygons,
                    seed_campaign_save=spec.seed_campaign_save,
                    seed_replay=spec.seed_replay,
                    timeout_s=spec.timeout_s,
                )
                if mode := spec.driver_cfg.get("handoff_probe"):
                    import hashmap_handoff
                    for data in (orig, reb):
                        hashmap_handoff.check(data, mode)
                row = summarize(spec.name, orig, reb, spec.allowed_polling_phases)
            results.append(row)
            print(_format_summary_line(row), flush=True)
    assert_executed_matches_requested(specs, results)
    return results, profile


def main(argv: list[str] | None = None) -> None:
    ap = build_arg_parser()
    args = ap.parse_args(argv)

    if args.handoff_stack and not args.case1_handoff:
        ap.error("--handoff-stack requires --case1-handoff")
    if args.case1_handoff and (
        not args.check or args.write or args.static_check or args.only != "p3_bot_case1"
        or args.truth is not None or args.out is not None
    ):
        ap.error("--case1-handoff requires --check --include-tier3 --only p3_bot_case1 and the standard fixtures")
    if args.rematch_polygons and (
        not args.check or args.write or args.static_check or args.only != "p3_bot4_rematch"
    ):
        ap.error("--rematch-polygons requires --check --only p3_bot4_rematch")
    if args.p1_tail and (args.static_check or args.write):
        ap.error("--p1-tail is a live diagnostic and cannot be combined with --static-check or --write")
    if args.static_check:
        if args.write or args.check or args.only is not None or args.out is not None or args.truth is not None:
            ap.error("--static-check cannot be combined with --write/--check/--only/--out/--truth")
        static_check()
        return

    include_tier3 = args.include_tier3 or args.include_all
    include_extended = args.include_extended or args.include_all
    try:
        resolved_specs = resolve_selected_scenarios(
            args.only,
            include_tier3=include_tier3,
            include_extended=include_extended,
        )
        if args.case1_handoff:
            import hashmap_handoff
            [spec] = resolved_specs
            resolved_specs = [hashmap_handoff.scenario(spec, args.case1_handoff, args.handoff_stack)]
        if args.p1_tail and not any(s.name == "p1_mid" for s in resolved_specs):
            raise ValueError("--p1-tail requires selecting p1_mid")
        full_suite_names = [s.name for s in scenarios_list(include_tier3=True, include_extended=True)]
        target_write, target_truth = validate_cli_modes(
            write=args.write,
            check=args.check,
            out_path=args.out,
            truth_path=args.truth,
            only_arg=args.only,
            requested_specs=resolved_specs,
            full_suite_names=full_suite_names,
            default_out=OUT,
            strict_main=args.strict_main,
        )
    except (ValueError, FileNotFoundError) as exc:
        raise SystemExit(f"error: {exc}") from exc

    static_check()
    results, profile = execute_scenarios(
        resolved_specs, args.client, strict_main=args.strict_main, p1_tail=args.p1_tail,
        rematch_polygons=args.rematch_polygons,
    )

    if target_write is not None:
        atomic_write_truth(target_write, results, requested_specs=resolved_specs, default_out=OUT, profile=profile)
        print(f"wrote {len(results)} scenarios atomically to {target_write}")

    if target_truth is not None:
        verify_against_truth(
            results,
            target_truth,
            requested_specs=resolved_specs,
            strict_main=args.strict_main,
            profile=profile,
        )
        print(
            f"{len(results)} scenarios matched {target_truth.name} with "
            "0 conservation gaps and 0 server/search/business diffs"
        )


if __name__ == "__main__":
    try:
        main()
    except TraceFailure as exc:
        # Keep a nonzero exit without printing absolute traceback paths.
        raise SystemExit(str(exc)) from None
