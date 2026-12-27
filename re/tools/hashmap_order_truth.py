"""Truth fixture loading, anti-shrink guards, atomic writing, and independent verification (D2)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from typing import Callable

from godot_pair import REPO_ROOT
from id_lifetime_analysis import require

from hashmap_order_scenarios import ScenarioSpec, assert_executed_matches_requested


OUT = REPO_ROOT / "re/fixtures/hashmap_order_truth.jsonl"

# The archived eager releases have a historical allowance. Live runs select
# exactly one count from the staged ELF before the first process starts.
PLAYER_PREFIX = {"eager": 27, "old-lazy": 32}
ARCHIVED_EAGER = (27, 28)

_REQUIRED_SINGLE_KEYS = frozenset({
    "scenario", "servers", "searches",
    "main_orig_biz", "main_reb_biz", "main_non_regex_biz",
    "main_orig_regex_triples", "main_reb_regex_triples",
    "polling_regex_allowed", "gdext_orig", "gdext_reb",
    "dev_diag_count", "resub_perm_blocks", "main_diffs",
})


def _validate_single_subrow(label: str, sub: dict) -> None:
    missing = _REQUIRED_SINGLE_KEYS - set(sub)
    if missing:
        raise ValueError(f"{label}: missing keys {sorted(missing)}")
    if not isinstance(sub["polling_regex_allowed"], bool):
        raise ValueError(f"{label}: polling_regex_allowed must be bool, got {sub['polling_regex_allowed']!r}")
    if sub["main_diffs"] != 0:
        raise ValueError(f"{label}: refusing truth row with non-zero main_diffs={sub['main_diffs']}")
    if sub["main_non_regex_biz"] != sub["main_orig_biz"] - 3 * sub["main_orig_regex_triples"]:
        raise ValueError(f"{label}: orig non-regex invariant violated: {sub}")
    if sub["main_non_regex_biz"] != sub["main_reb_biz"] - 3 * sub["main_reb_regex_triples"]:
        raise ValueError(f"{label}: reb non-regex invariant violated: {sub}")
    if not sub["polling_regex_allowed"]:
        if sub["main_orig_biz"] != sub["main_reb_biz"]:
            raise ValueError(f"{label}: non-polling row orig/reb main biz mismatch: {sub}")
        if sub["main_orig_regex_triples"] != sub["main_reb_regex_triples"]:
            raise ValueError(f"{label}: non-polling row orig/reb regex triple mismatch: {sub}")


def _validate_row_schema(row: dict) -> None:
    if not isinstance(row, dict) or not isinstance(row.get("scenario"), str) or not row["scenario"]:
        raise ValueError(f"Malformed result row: {row!r}")
    if row.get("kind") == "two_process":
        for sub in ("host", "remote"):
            if sub not in row or not isinstance(row[sub], dict):
                raise ValueError(f"{row['scenario']}: two_process row missing {sub!r}")
            require(row[sub].get("scenario") == f"{row['scenario']}[{sub}]", f"{row['scenario']}: wrong {sub} name")
            _validate_single_subrow(f"{row['scenario']}/{sub}", row[sub])
    else:
        _validate_single_subrow(row["scenario"], row)


def check_player_counts(row: dict, profile: str | None = None) -> None:
    if profile is not None and profile not in PLAYER_PREFIX:
        raise ValueError(f"Unsupported live player profile {profile!r}")
    expected = ARCHIVED_EAGER if profile is None else (PLAYER_PREFIX[profile],)
    require(
        row["gdext_orig"] == 32 and row["gdext_reb"] in expected and row["dev_diag_count"] == 0,
        f"{row['scenario']} strict_main mismatch ({profile or 'archived eager'}): "
        f"gdext_orig={row['gdext_orig']} gdext_reb={row['gdext_reb']} dev_diag={row['dev_diag_count']}",
    )


def _validate_result(spec: ScenarioSpec, row: dict) -> list[dict]:
    _validate_row_schema(row)
    require(row.get("kind", "single") == spec.kind, f"{spec.name}: wrong scenario kind")
    return [row["host"], row["remote"]] if spec.kind == "two_process" else [row]


def load_truth_file(path: Path) -> tuple[list[dict], dict[str, dict]]:
    """Read and validate a truth JSONL file in read-only mode."""
    if path.is_dir():
        raise ValueError(f"Truth fixture path is a directory, not a file: {path}")
    if not path.is_file():
        raise FileNotFoundError(f"Truth fixture file does not exist: {path}")
    raw_lines = [line for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not raw_lines:
        raise ValueError(f"Truth fixture file is empty: {path}")
    rows: list[dict] = []
    by_name: dict[str, dict] = {}
    for idx, line in enumerate(raw_lines, 1):
        try:
            row = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValueError(f"Invalid JSON in {path}:{idx}: {exc}") from exc
        if not isinstance(row, dict) or not isinstance(row.get("scenario"), str) or not row["scenario"]:
            raise ValueError(f"Malformed truth row in {path}:{idx}: missing scenario name")
        _validate_row_schema(row)
        name = row["scenario"]
        if name in by_name:
            raise ValueError(f"Duplicate scenario {name!r} in {path}:{idx}")
        rows.append(row)
        by_name[name] = row
    return rows, by_name


def validate_cli_modes(
    *,
    write: bool,
    check: bool,
    out_path: Path | None,
    truth_path: Path | None,
    only_arg: str | None,
    requested_specs: list[ScenarioSpec],
    full_suite_names: list[str],
    default_out: Path = OUT,
    strict_main: bool = True,
) -> tuple[Path | None, Path | None]:
    """Validate --write/--check/--out/--truth flags BEFORE executing any live runs.

    Enforces:
      - Strict isolation between --write and --check (never self-proving in one run).
      - No partial overwrite, debug-build pollution, or silent shrinking of default_out or
        any existing fuller truth file.
      - Early existence, schema, and coverage check for --check truth file.
    """
    if write and check:
        raise ValueError(
            "Refusing --write together with --check: truth generation and verification "
            "must be separate runs (never verify a file against itself just written)"
        )
    if out_path is not None and not write:
        raise ValueError("--out may only be used together with --write")
    if truth_path is not None and not check:
        raise ValueError("--truth may only be used together with --check")
    if not requested_specs:
        raise ValueError("Refusing empty scenario selection")

    requested_names = [s.name for s in requested_specs]
    requested_set = set(requested_names)
    target_write: Path | None = None
    target_truth: Path | None = None

    if write:
        target_write = out_path if out_path is not None else default_out
        if target_write.is_dir():
            raise ValueError(f"Output truth path is a directory, not a file: {target_write}")
        is_default_target = target_write.resolve() == default_out.resolve()
        if is_default_target and not strict_main:
            raise ValueError(
                f"Refusing --write onto default truth file {default_out} without --strict-main; "
                "use release player-build with --strict-main or pass a distinct --out path"
            )
        if is_default_target and only_arg is not None:
            raise ValueError(
                f"Refusing --write with --only partial selection onto default truth file {default_out}; "
                "pass a distinct --out path for partial exports"
            )
        if target_write.exists():
            existing_rows, _ = load_truth_file(target_write)
            existing_names = [r["scenario"] for r in existing_rows]
            dropped = [n for n in existing_names if n not in requested_set]
            if dropped:
                raise ValueError(
                    f"Refusing --write onto {target_write}: selection ({len(requested_names)} scenarios) "
                    f"would shrink existing truth ({len(existing_names)} scenarios) by dropping {dropped}; "
                    "run the full scenario set (e.g. --all / --include-tier3 --include-extended) "
                    "or pass a distinct new --out path"
                )
        elif is_default_target:
            missing_full = [n for n in full_suite_names if n not in requested_set]
            if missing_full:
                raise ValueError(
                    f"Refusing --write to initialize default truth file {default_out} with partial set; "
                    f"missing {missing_full} (pass --all or use a distinct --out path)"
                )

    if check:
        target_truth = truth_path if truth_path is not None else default_out
        _rows, by_name = load_truth_file(target_truth)
        missing_truth = [n for n in requested_names if n not in by_name]
        if missing_truth:
            raise ValueError(
                f"Truth file {target_truth} is missing requested scenario(s): {missing_truth}"
            )

    return target_write, target_truth


def atomic_write_truth(
    path: Path,
    results: list[dict],
    *,
    requested_specs: list[ScenarioSpec],
    default_out: Path = OUT,
    profile: str | None = None,
    replace_fn: Callable[[str | os.PathLike[str], str | os.PathLike[str]], None] = os.replace,
) -> None:
    """Atomically write truth JSONL while preserving the existing file untouched on any failure."""
    if path.is_dir():
        raise ValueError(f"Output truth path is a directory, not a file: {path}")
    assert_executed_matches_requested(requested_specs, results)
    is_default_target = path.resolve() == default_out.resolve()
    if is_default_target and profile == "old-lazy":
        raise ValueError("The default truth records eager players. Export the lazy run with a distinct --out path")
    for spec, row in zip(requested_specs, results, strict=True):
        for sr in _validate_result(spec, row):
            if is_default_target or profile is not None:
                check_player_counts(sr, profile)

    requested_set = {s.name for s in requested_specs}
    if path.exists():
        existing_rows, _ = load_truth_file(path)
        existing_names = [r["scenario"] for r in existing_rows]
        dropped = [n for n in existing_names if n not in requested_set]
        if dropped:
            raise ValueError(
                f"Refusing atomic write onto {path}: would drop existing scenarios {dropped}"
            )

    payload = "\n".join(json.dumps(r, sort_keys=True, allow_nan=False) for r in results) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    target_mode = (path.stat().st_mode & 0o777) if path.exists() else 0o644
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as fh:
            tmp_path = Path(fh.name)
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, target_mode)
        parsed_rows, _ = load_truth_file(tmp_path)
        if [r["scenario"] for r in parsed_rows] != [r["scenario"] for r in results]:
            raise RuntimeError(f"Round-trip verification failed for staged truth file {tmp_path}")
        replace_fn(tmp_path, path)
        tmp_path = None
        try:
            dir_fd = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(dir_fd)
            finally:
                os.close(dir_fd)
        except OSError:
            pass
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


def _verify_single_row(label: str, r: dict, exp: dict) -> None:
    require(r["servers"] == exp["servers"], f"{label} servers mismatch: {r['servers']} != {exp['servers']}")
    require(r["searches"] == exp["searches"], f"{label} searches mismatch: {r['searches']} != {exp['searches']}")
    require(r["main_diffs"] == 0, f"{label} main_diffs={r['main_diffs']}")
    require(
        r["polling_regex_allowed"] == exp["polling_regex_allowed"],
        f"{label} polling_regex_allowed mismatch: {r['polling_regex_allowed']} != {exp['polling_regex_allowed']}",
    )
    require(
        r["main_non_regex_biz"] == r["main_orig_biz"] - 3 * r["main_orig_regex_triples"],
        f"{label} orig non-regex invariant violated: {r}",
    )
    require(
        r["main_non_regex_biz"] == r["main_reb_biz"] - 3 * r["main_reb_regex_triples"],
        f"{label} reb non-regex invariant violated: {r}",
    )
    require(
        r["main_non_regex_biz"] == exp["main_non_regex_biz"],
        f"{label} non-regex main biz mismatch: {r['main_non_regex_biz']} != {exp['main_non_regex_biz']}",
    )
    if not r["polling_regex_allowed"]:
        require(
            r["main_orig_biz"] == exp["main_orig_biz"] and r["main_reb_biz"] == exp["main_reb_biz"],
            f"{label} main biz mismatch: {r} != {exp}",
        )
        require(
            r["main_orig_regex_triples"] == exp["main_orig_regex_triples"]
            and r["main_reb_regex_triples"] == exp["main_reb_regex_triples"],
            f"{label} regex triple count mismatch: {r} != {exp}",
        )
    require(r["gdext_orig"] == exp["gdext_orig"], f"{label} orig gdext count changed")


def verify_against_truth(
    results: list[dict],
    truth_path: Path,
    *,
    requested_specs: list[ScenarioSpec],
    strict_main: bool = False,
    profile: str | None = None,
) -> None:
    """Independently verify executed scenario results against a pre-existing truth file."""
    assert_executed_matches_requested(requested_specs, results)
    _rows, expected = load_truth_file(truth_path)
    archived = truth_path.resolve() == OUT.resolve()
    for spec, r in zip(requested_specs, results, strict=True):
        name = r["scenario"]
        exp = expected.get(name)
        require(exp is not None, f"Missing fixture row for {name} in {truth_path}")
        for actual, reference in zip(_validate_result(spec, r), _validate_result(spec, exp), strict=True):
            if strict_main or profile is not None:
                check_player_counts(actual, profile)
                check_player_counts(reference, None if archived else profile)
            _verify_single_row(actual["scenario"], actual, reference)
