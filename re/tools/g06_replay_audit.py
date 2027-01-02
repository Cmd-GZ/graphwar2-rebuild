#!/usr/bin/env python3
"""G06 / C-13 key-level replay audit and original Linux 2.0.60 crater proofs.

Covers three independent verification axes without bare assertions (python -O safe):
1. All 1,080 scored windows across fire/default, batch/default, and batch_conv
   batch/strict: non-last vs last craters, death gaps (368/380 vs 348/380),
   direct vs projected ordering (1066/1080 vs 1080/1080), and §1003 crater
   progression (raw -> decode -> forced -> whole-game fixed).
2. All 9 unscored calculation windows (8 empty closed + 1 sync-tail truncated)
   and all 119 excluded files (4 empty-only + 1 cut-only + 114 no-calculation),
   verifying zero hidden settlement/combat events and linking the 2 post-save
   recorder-buffer spillover files by exact tick, entity IDs, and f64 bits.
3. Original Linux 2.0.60 binary verification (via Unicorn on libgraphwarrust.so)
   of the 7 remaining §1003 crater mismatch windows (80, 178, 227, 941, 972,
   1042, 1064): RNG placement word pairs, wire PosInfo bit-identity, prior-window
   prefix identity, and exact room/receiver/recorder crater divergence.
"""

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor
import gc
from hashlib import sha256
import json
import multiprocessing
import os
from pathlib import Path
import struct
import sys

import ballistic_residuals as br
import bit_exact_attrib as ba
import prefire_corpus as pc
import prefire_history as ph
import replay_hole_census as hc
import replay_joint_schedule as joint
import replay_queue_trace as qt
import replay_window_edges as rwe

DEATH_EFFECTS = frozenset({"DeathEffect", "AshEffect", "SparkEffect"})
ALLOWED_DIFF_PATHS = frozenset(
    {
        "FunctionInfo.corrected_function",
        "FunctionPoints.end_x",
        "EffectInfo.pos_x",
        "EffectInfo.pos_y",
    }
)
FORBIDDEN_NOCALC_KINDS = frozenset(
    {
        "FunctionPoints",
        "FunctionActive",
        "DestroyObstacle",
        "QueueDestroyObstacle",
        "LifeQueuedDeath",
    }
)

# The 7 remaining §1003 windows where forced selection has >= 1 crater mismatch,
# paired as (row_index, lose_opening, win_opening, target_shooter_id, axis_char).
SEVEN_CRATER_PAIRS = (
    (80, 0, 1, 184300, "x"),
    (178, 3, 1, 3593, "x"),
    (227, 0, 2, 231, "y"),
    (941, 0, 1, 255, "x"),
    (972, 3, 2, 627, "x"),
    (1042, 64, 72, 1067, "x"),
    (1064, 0, 1, 1550470, "x"),
)


def check(condition, message):
    """Always-active invariant check (safe under python -O)."""
    if not condition:
        raise ValueError(message)


def u64_delta(before, after):
    """Unsigned IEEE-754 u64 bit-pattern differences (after - before)."""
    check(len(before) == len(after), "delta length mismatch")
    return tuple(int(b) - int(a) for a, b in zip(before, after, strict=True))


def _load_axis_records(path):
    rows = ba.records(path)
    check(bool(rows), f"empty axis file: {path}")
    return rows


def _index_axis(rows, expected_keys, expected_excluded, label):
    """Strict key-level validator rejecting missing/duplicate/reordered/swapped rows."""
    table = {}
    excluded = set()
    prev_file = ""
    prev_key = None
    for row in rows:
        check(isinstance(row, dict) and isinstance(row.get("file"), str), f"{label}: bad row")
        name = row["file"]
        check(name >= prev_file, f"{label}: file order regression at {name}")
        prev_file = name
        if "error" in row:
            check(set(row.keys()) == {"file", "error"}, f"{label}: extra keys in error row")
            check(name not in excluded, f"{label}: duplicate excluded file {name}")
            excluded.add(name)
            continue
        batch = row.get("batch")
        check(type(batch) is int and batch >= 0, f"{label}: invalid batch index in {name}")
        key = (name, batch)
        check(key not in table, f"{label}: duplicate scored key {key}")
        check(key in expected_keys, f"{label}: unexpected scored key {key}")
        if prev_key is not None:
            check(key > prev_key, f"{label}: key order regression {prev_key} -> {key}")
        prev_key = key
        tick, owners = expected_keys[key]
        check(
            type(row.get("tick")) is int
            and row["tick"] == tick
            and row.get("owners") == owners
            and type(row.get("shots")) is int
            and row["shots"] == len(owners),
            f"{label}: header field mismatch at {key}",
        )
        for flag in ("content_ok", "order_ok", "kind_seq_ok", "counter_ok"):
            check(type(row.get(flag)) is bool, f"{label}: non-bool {flag} at {key}")
        for field in ("invalid", "missing", "extra", "collapsed"):
            check(type(row.get(field)) is int and row[field] == 0, f"{label}: nonzero {field} at {key}")
        check(
            isinstance(row.get("killed"), list)
            and all(type(x) is int for x in row["killed"])
            and isinstance(row.get("obs_deaths"), list)
            and all(type(x) is int for x in row["obs_deaths"]),
            f"{label}: invalid death lists at {key}",
        )
        table[key] = row
    check(
        excluded == expected_excluded | {"MANIFEST.tsv", "SHA256SUMS"},
        f"{label}: excluded file set mismatch",
    )
    check(list(table.keys()) == list(expected_keys.keys()), f"{label}: scored key set or order mismatch")
    return table


def audit_unscored_and_excluded(snapshot_dir):
    """Independently audit all 9 unscored calculation windows and 119 excluded files."""
    files = hc.snapshot(snapshot_dir)
    check(len(files) == 401, f"expected 401 frozen replays, got {len(files)}")

    events_by_file = {}
    unscored_windows = []
    excluded_files = {
        "empty_only": [],
        "cut_only": [],
        "no_calc": [],
    }
    nocalc_terminal = Counter()
    nocalc_special = {
        "empty_gzip": [],
        "spillover": [],
        "pre_fire": [],
        "pre_life_false": [],
    }
    scored_files = set()
    window_families = Counter()
    expected_keys = {}
    no_closed_window_files = set()
    regular_and_nonregular = {}

    for path in files:
        evs = list(rwe.read(path))
        events_by_file[path.name] = evs
        wins = list(rwe.windows(evs))
        file_fams = []
        for j, (turn, at, end, closed) in enumerate(wins):
            fam, owners, seq, lag, n_missing, retired = rwe.classify(evs, turn, at, end, closed)
            window_families[fam] += 1
            file_fams.append(fam)
            if fam in ("empty", "cut"):
                window_slice = evs[at:end]
                tail_slice = evs[end:]
                if fam == "empty":
                    check(
                        closed
                        and not owners
                        and seq == ["GameStateInfo", "GameStateInfo"]
                        and not any(k in FORBIDDEN_NOCALC_KINDS | {"EffectInfo"} for _, k, _ in window_slice)
                        and not any(
                            k in FORBIDDEN_NOCALC_KINDS | {"EffectInfo"}
                            or (k == "LifeInfo" and not v["alive"])
                            for _, k, v in tail_slice
                        ),
                        f"unexpected event in empty window {path.name}/{j}",
                    )
                else:
                    check(
                        not closed
                        and end == len(evs)
                        and len(owners) == 1
                        and seq == ["GameStateInfo", "FunctionInfo", "FunctionPoints", "GameStateInfo"]
                        and not any(k in {"FunctionActive", "DestroyObstacle", "EffectInfo"} for _, k, _ in window_slice),
                        f"unexpected event in cut window {path.name}/{j}",
                    )
                unscored_windows.append(
                    {
                        "file": path.name,
                        "batch": j,
                        "family": fam,
                        "tick": evs[at][0],
                        "end_tick": evs[end - 1][0],
                        "file_lines": len(evs),
                        "closed": closed,
                        "seq": seq,
                        "tail_kinds": [k for _, k, _ in tail_slice],
                    }
                )
            else:
                scored_files.add(path.name)
                expected_keys[(path.name, j)] = (evs[at][0], owners)
                regular_and_nonregular[(path.name, j)] = {
                    "family": fam,
                    "seq": seq,
                    "lag": lag,
                    "late_fires": n_missing,
                    "retired": retired,
                }

        if not wins:
            no_closed_window_files.add(path.name)
            excluded_files["no_calc"].append(path.name)
            kinds = Counter(k for _, k, _ in evs)
            for forbidden in FORBIDDEN_NOCALC_KINDS:
                check(kinds[forbidden] == 0, f"hidden {forbidden} in no-calc file {path.name}")
            # Verify zero live->dead combat transitions in no-calc files.
            alive_state = {}
            life_false_count = 0
            for t, k, v in evs:
                if k == "EntityRemoved":
                    alive_state.pop(v["entity_id"], None)
                elif k == "LifeInfo":
                    eid = v["entity_id"]
                    if not v["alive"]:
                        check(
                            alive_state.get(eid) is not True,
                            f"combat live->dead LifeInfo in no-calc file {path.name} entity {eid} tick {t}",
                        )
                        life_false_count += 1
                    alive_state[eid] = v["alive"]
                elif k == "EffectInfo":
                    check(
                        v["effect_type"] != "ExplosionEffect",
                        f"hidden ExplosionEffect in no-calc file {path.name}",
                    )
            states = [v["game_state"] for _, k, v in evs if k == "GameStateInfo"]
            term = states[-1] if states else "no_state"
            nocalc_terminal[term] += 1
            if not evs:
                nocalc_special["empty_gzip"].append(path.name)
            elif not states:
                # Must be post-EndingGame recorder-buffer spillover (2 DeathEffect + 2 EntityRemoved).
                check(
                    len(evs) == 4
                    and [k for _, k, _ in evs] == ["EffectInfo", "EffectInfo", "EntityRemoved", "EntityRemoved"]
                    and all(evs[i][2]["effect_type"] == "DeathEffect" for i in (0, 1))
                    and len({t for t, _, _ in evs}) == 1,
                    f"unexpected stateless no-calc file {path.name}",
                )
                nocalc_special["spillover"].append(
                    {
                        "file": path.name,
                        "tick": evs[0][0],
                        "entities": [evs[2][2]["entity_id"], evs[3][2]["entity_id"]],
                        "effect_ids": [evs[0][2]["effect_id"], evs[1][2]["effect_id"]],
                        "positions": [list(hc.xy(evs[0][2])), list(hc.xy(evs[1][2]))],
                    }
                )
            else:
                check(kinds["EffectInfo"] == 0, f"unexpected EffectInfo in stated no-calc file {path.name}")
            if kinds["FunctionFire"] > 0:
                check(kinds["FunctionFire"] == 1, f"multiple pre-fires in {path.name}")
                nocalc_special["pre_fire"].append(path.name)
            if life_false_count > 0:
                nocalc_special["pre_life_false"].append({"file": path.name, "count": life_false_count})
        elif file_fams == ["cut"]:
            no_closed_window_files.add(path.name)
            excluded_files["cut_only"].append(path.name)
        elif all(f == "empty" for f in file_fams):
            excluded_files["empty_only"].append(path.name)

    # Link every post-save spillover file to its immediate predecessor replay by exact tick, entity IDs, and f64 bits.
    for sp in nocalc_special["spillover"]:
        tick = sp["tick"]
        ents = set(sp["entities"])
        pts = set(map(tuple, sp["positions"]))
        matches = []
        for cand_name, cand_evs in events_by_file.items():
            if cand_name == sp["file"] or not cand_evs:
                continue
            last_t, last_k, last_v = cand_evs[-1]
            if last_t != tick or last_k != "GameStateInfo" or last_v["game_state"] != "EndingGame":
                continue
            cand_removed = {v["entity_id"] for t, k, v in cand_evs if t == tick and k == "EntityRemoved"}
            cand_pos = {
                hc.xy(v)
                for _, k, v in cand_evs
                if k == "PosInfo" and v["entity_id"] in ents
            }
            if ents <= cand_removed and pts == cand_pos:
                matches.append(cand_name)
        check(len(matches) == 1, f"ambiguous spillover parent for {sp['file']}: {matches}")
        sp["parent_file"] = matches[0]
        sp["seconds_after_parent"] = int(sp["file"]) - int(matches[0])

    check(len(unscored_windows) == 9, f"expected 9 unscored windows, got {len(unscored_windows)}")
    check(window_families["empty"] == 8 and window_families["cut"] == 1, f"bad unscored breakdown: {window_families}")
    check(len(scored_files) == 282, f"expected 282 scored files, got {len(scored_files)}")
    check(len(expected_keys) == 1080, f"expected 1080 scored windows, got {len(expected_keys)}")
    check(len(no_closed_window_files) == 115, f"expected 115 no-closed-window files, got {len(no_closed_window_files)}")
    check(len(excluded_files["empty_only"]) == 4, "expected 4 empty-only files")
    check(len(excluded_files["cut_only"]) == 1, "expected 1 cut-only file")
    check(len(excluded_files["no_calc"]) == 114, "expected 114 no-calc files")
    check(len(nocalc_special["spillover"]) == 2, "expected 2 spillover files")

    summary = {
        "files_total": len(files),
        "files_scored": len(scored_files),
        "files_excluded": len(files) - len(scored_files),
        "files_no_closed_window": len(no_closed_window_files),
        "files_empty_only": excluded_files["empty_only"],
        "files_cut_only": excluded_files["cut_only"],
        "files_no_calc_count": len(excluded_files["no_calc"]),
        "nocalc_terminal_states": dict(sorted(nocalc_terminal.items())),
        "nocalc_hidden_settlement_events": 0,
        "nocalc_special": nocalc_special,
        "window_families": dict(sorted(window_families.items())),
        "unscored_windows": unscored_windows,
    }
    return summary, expected_keys, no_closed_window_files, regular_and_nonregular


def audit_scored_axes(
    snapshot_dir,
    axis_paths,
    queue_paths,
    joined_path,
    expected_keys,
    no_closed_window_files,
    window_meta,
    *,
    variants_path=None,
    schedules_path=None,
):
    """Audit non-last craters, deaths (368/380 vs 348/380), and ordering across all 1,080 windows."""
    axis_names = ("fire", "batch", "batch_conv")
    check(len(axis_paths) == 3 and len(queue_paths) == 3, "need 3 axis json and 3 queue files")
    axes = {}
    for name, path in zip(axis_names, axis_paths, strict=True):
        rows = _load_axis_records(path)
        axes[name] = _index_axis(rows, expected_keys, no_closed_window_files, name)

    # 1. Cross-axis equivalence on everything except batch_conv's per-shot killed list.
    shared_fields = (
        "content_ok",
        "order_ok",
        "kind_seq_ok",
        "counter_ok",
        "our_kinds",
        "obs_kinds",
        "diffs",
        "blocked",
        "obs_destroy",
        "queued_deaths",
        "obs_deaths",
    )
    for key in expected_keys:
        f_row, b_row, c_row = axes["fire"][key], axes["batch"][key], axes["batch_conv"][key]
        for field in shared_fields:
            check(
                f_row[field] == b_row[field] == c_row[field],
                f"cross-axis mismatch at {key}.{field}",
            )
        check(f_row["killed"] == b_row["killed"], f"fire vs batch killed mismatch at {key}")
        check(
            sorted(set(c_row["killed"])) == sorted(f_row["killed"]),
            f"dedup(batch_conv.killed) != fire.killed at {key}",
        )

    # 2. Ordering audit (direct 1066/1080 vs projected 1080/1080; order_ok == content_ok == 652/1080).
    order_stats = Counter()
    non_regular_windows = []
    for key, f_row in axes["fire"].items():
        meta = window_meta[key]
        fam = meta["family"]
        projected = [tag for tag in meta["seq"] if tag not in (rwe.FIRE, rwe.ASH)]
        check(
            f_row["kind_seq_ok"] is True
            and f_row["counter_ok"] is True
            and f_row["our_kinds"] == f_row["obs_kinds"] == projected,
            f"projected kind sequence mismatch at {key}",
        )
        diff_paths = {d["path"] for d in f_row["diffs"]}
        check(diff_paths <= ALLOWED_DIFF_PATHS, f"unexpected diff path at {key}: {diff_paths}")
        check(
            f_row["content_ok"] is f_row["order_ok"] is (not diff_paths),
            f"order_ok/content_ok/diffs inconsistency at {key}",
        )
        order_stats["scored"] += 1
        order_stats["direct_regular"] += int(fam == "regular")
        order_stats["direct_pending"] += int(fam == "pending")
        order_stats["direct_ash"] += int(fam == "ash")
        order_stats["projected_kind_seq_ok"] += int(f_row["kind_seq_ok"])
        order_stats["content_ok"] += int(f_row["content_ok"])
        order_stats["order_ok"] += int(f_row["order_ok"])
        order_stats["content_ok_order_fail"] += int(f_row["content_ok"] and not f_row["order_ok"])
        if fam != "regular":
            non_regular_windows.append(
                {
                    "file": key[0],
                    "batch": key[1],
                    "family": fam,
                    "lag": meta["lag"],
                    "late_fires": meta["late_fires"],
                    "content_ok": f_row["content_ok"],
                }
            )

    check(order_stats["direct_regular"] == 1066, f"unexpected regular count: {order_stats}")
    check(order_stats["projected_kind_seq_ok"] == 1080, "projected kind_seq_ok != 1080")
    check(order_stats["content_ok"] == 652 and order_stats["order_ok"] == 652, "content/order != 652")
    check(order_stats["content_ok_order_fail"] == 0, "found pure intra-block order failure")

    # 3. Queue-trace + delayed first-delivery order + deaths audit (368/380 vs 348/380).
    files = hc.snapshot(snapshot_dir)
    qt_summary, qt_log = qt.audit(files, axis_paths, queue_paths)
    check(qt_summary == json.loads(qt.OUT.read_bytes()), "queue trace summary mismatch")
    if joined_path is not None:
        check(qt_log == joined_path.read_bytes(), "joined.jsonl digest mismatch")

    joined_rows = [json.loads(line) for line in qt_log.splitlines()]
    check(len(joined_rows) == 1080, f"expected 1080 joined rows, got {len(joined_rows)}")

    death_gap_windows = []
    conv_repeat_windows = []
    death_stats = Counter()
    for i, (name, b, origin, end_rel, details) in enumerate(joined_rows):
        key = (name, b)
        f_row = axes["fire"][key]
        c_row = axes["batch_conv"][key]
        lifes = [d for d in details if d[0][0] == "life"]
        check(len(lifes) == len(f_row["queued_deaths"]), f"life count mismatch at {key}")
        if not lifes:
            check(not f_row["killed"] and not f_row["obs_deaths"], f"unexpected death at {key}")
            continue
        death_stats["scheduled_windows"] += 1
        death_stats["scheduled_keys"] += len(lifes)
        f_ok = sorted(f_row["killed"]) == sorted(f_row["obs_deaths"])
        c_ok = sorted(c_row["killed"]) == sorted(c_row["obs_deaths"])
        death_stats["fire_batch_deaths_ok"] += int(f_ok)
        death_stats["batch_conv_deaths_ok"] += int(c_ok)
        # Verify every missing death in fire/batch is either removed_before_due or record_ends_before_due.
        missing_entities = []
        for (_, eid), due, times, removed in lifes:
            if times:
                check(times[0] == due, f"first death off schedule at {key} eid={eid}")
                death_stats["observed_first_deaths"] += 1
                death_stats["observed_repeat_rows"] += len(times) - 1
            else:
                if removed is not None and removed < due:
                    reason = "removed_before_due"
                else:
                    check(end_rel < due, f"unexplained missing death at {key} eid={eid}")
                    reason = "record_ends_before_due"
                death_stats[reason] += 1
                missing_entities.append({"entity": eid, "due": due, "removed": removed, "end_rel": end_rel, "reason": reason})
        check(f_ok == (not missing_entities), f"death mismatch classification error at {key}")
        if missing_entities:
            death_gap_windows.append({"row": i, "file": name, "batch": b, "missing": missing_entities})
        counts = Counter(c_row["killed"])
        repeated = {eid: cnt for eid, cnt in counts.items() if cnt > 1}
        if repeated:
            check(not c_ok, f"batch_conv matched despite repeated killed at {key}")
            conv_repeat_windows.append({"row": i, "file": name, "batch": b, "repeated": repeated})
            death_stats["batch_conv_repeat_keys"] += len(repeated)
            death_stats["batch_conv_extra_entries"] += sum(cnt - 1 for cnt in repeated.values())

    gap_keys = {(w["file"], w["batch"]) for w in death_gap_windows}
    conv_rep_keys = {(w["file"], w["batch"]) for w in conv_repeat_windows}
    check(gap_keys.isdisjoint(conv_rep_keys), "gap windows and batch_conv repeat windows overlap")
    check(
        death_stats["scheduled_windows"] == 380
        and death_stats["scheduled_keys"] == 874
        and death_stats["fire_batch_deaths_ok"] == 368
        and death_stats["batch_conv_deaths_ok"] == 348
        and len(death_gap_windows) == 12
        and len(conv_repeat_windows) == 20
        and death_stats["removed_before_due"] == 3
        and death_stats["record_ends_before_due"] == 15
        and death_stats["batch_conv_repeat_keys"] == 86
        and death_stats["batch_conv_extra_entries"] == 106,
        f"unexpected death audit totals: {dict(death_stats)}",
    )

    # 4. Non-last and last crater progression audit across all 294 visible-hole windows.
    crater_raw = Counter()
    raw_earlier_only_rows = []
    for i, (name, b, _, _, details) in enumerate(joined_rows):
        holes = [d for d in details if d[0][0] == "hole"]
        if not holes:
            continue
        visible = [h for h in holes if h[2]]
        if not visible:
            crater_raw["unseen_cut_windows"] += 1
            crater_raw["unseen_cut_points"] += len(holes)
            continue
        check(len(visible) == len(holes), f"mixed visible/unseen holes at row {i}")
        crater_raw["visible_windows"] += 1
        crater_raw["visible_points"] += len(visible)
        crater_raw["multi_hole_windows"] += int(len(visible) > 1)
        crater_raw["non_last_points"] += len(visible) - 1
        ok_flags = [h[4] == h[5] for h in visible]
        crater_raw["raw_points_ok"] += sum(ok_flags)
        crater_raw["raw_last_ok"] += int(ok_flags[-1])
        crater_raw["raw_non_last_ok"] += sum(ok_flags[:-1])
        crater_raw["raw_all_ok"] += int(all(ok_flags))
        if ok_flags[-1] and not all(ok_flags):
            raw_earlier_only_rows.append(i)

    check(
        crater_raw["visible_windows"] == 294
        and crater_raw["visible_points"] == 342
        and crater_raw["non_last_points"] == 48
        and crater_raw["unseen_cut_windows"] == 7
        and crater_raw["raw_last_ok"] == 207
        and crater_raw["raw_all_ok"] == 194
        and crater_raw["raw_non_last_ok"] == 30
        and crater_raw["raw_points_ok"] == 237
        and len(raw_earlier_only_rows) == 13,
        f"unexpected raw crater counts: {dict(crater_raw)}",
    )

    forced_crater = None
    if variants_path is not None and schedules_path is not None:
        forced_crater = _audit_forced_and_fixed_craters(
            joined_rows, variants_path, schedules_path
        )

    return {
        "ordering": {
            "stats": dict(sorted(order_stats.items())),
            "non_regular_windows": non_regular_windows,
            "delayed_first_deliveries": qt_summary["counts"]["first_deliveries"],
            "delayed_combined_order_changed": qt_summary["counts"]["combined_order_changed"],
            "delayed_hole_order_changed": qt_summary["counts"]["hole_order_changed"],
        },
        "deaths": {
            "stats": dict(sorted(death_stats.items())),
            "gap_windows": death_gap_windows,
            "batch_conv_repeat_windows": conv_repeat_windows,
        },
        "craters": {
            "raw": dict(sorted(crater_raw.items())),
            "raw_earlier_only_rows": raw_earlier_only_rows,
            "forced_and_fixed": forced_crater,
        },
    }


def _audit_forced_and_fixed_craters(joined_rows, variants_path, schedules_path):
    """Verify §1003 forced (288/294 last, 287/294 all, 47/48 non-last) and §750 fixed (294/294)."""
    votes = {tuple(k): v for k, v in map(json.loads, variants_path.read_bytes().splitlines())}
    schedules = {tuple(k): v for k, v in map(json.loads, schedules_path.read_bytes().splitlines())}
    byfile = defaultdict(list)
    for name, b, *_ in joined_rows:
        byfile[name].append((name, b))
    fixed = {name: joint.survivors([votes[k][0] for k in keys]) for name, keys in byfile.items()}

    counts = Counter()
    forced_missed_all = []
    forced_missed_last = []
    forced_missed_non_last = []
    forced_crater_ok_content_miss = []
    route_invariance = True

    for i, (name, b, _, _, details) in enumerate(joined_rows):
        key = (name, b)
        holes = [d for d in details if d[0][0] == "hole" and d[2]]
        if not holes:
            continue
        grid, forced, _ = votes[key]
        tab = schedules[key]
        whole = fixed[name]
        # Verify crater schedules are route-invariant across all 4 math routes for every opening.
        for op_routes in tab:
            base_holes = op_routes[0][1]
            if any(col[1] != base_holes for col in op_routes[1:]):
                route_invariance = False
        dst = [tuple(h[5]) for h in holes]
        f_recv = [tuple(pt[3]) for pt in tab[forced][0][1]]
        w_recv = [tuple(pt[3]) for pt in tab[whole[0][0]][whole[0][1]][1]]
        check(w_recv == dst, f"whole-game fixed crater mismatch at row {i}")
        f_flags = [a == b_xy for a, b_xy in zip(f_recv, dst, strict=True)]
        counts["forced_points_ok"] += sum(f_flags)
        counts["forced_last_ok"] += int(f_flags[-1])
        counts["forced_non_last_ok"] += sum(f_flags[:-1])
        counts["forced_all_ok"] += int(all(f_flags))
        counts["fixed_points_ok"] += len(dst)
        counts["fixed_last_ok"] += 1
        counts["fixed_non_last_ok"] += len(dst) - 1
        counts["fixed_all_ok"] += 1
        if not all(f_flags):
            forced_missed_all.append(
                {
                    "row": i,
                    "file": name,
                    "batch": b,
                    "forced_opening": forced,
                    "holes": len(dst),
                    "slot_matches": f_flags,
                    "forced_content_ok": bool(grid[forced][0]),
                }
            )
            if not f_flags[-1]:
                forced_missed_last.append(i)
            if not all(f_flags[:-1]):
                forced_missed_non_last.append(i)
        elif not grid[forced][0]:
            forced_crater_ok_content_miss.append(i)

    check(route_invariance, "math route changed a crater schedule")
    check(
        counts["forced_points_ok"] == 335
        and counts["forced_last_ok"] == 288
        and counts["forced_non_last_ok"] == 47
        and counts["forced_all_ok"] == 287
        and counts["fixed_points_ok"] == 342
        and counts["fixed_all_ok"] == 294
        and [r["row"] for r in forced_missed_all] == [80, 178, 227, 941, 972, 1042, 1064]
        and forced_missed_last == [178, 227, 941, 972, 1042, 1064]
        and forced_missed_non_last == [80]
        and forced_crater_ok_content_miss == [30, 1041],
        f"unexpected forced/fixed crater summary: {dict(counts)}",
    )
    return {
        "counts": dict(sorted(counts.items())),
        "route_invariant_craters": route_invariance,
        "forced_missed_windows": forced_missed_all,
        "forced_missed_last_rows": forced_missed_last,
        "forced_missed_non_last_rows": forced_missed_non_last,
        "forced_crater_ok_content_miss_rows": forced_crater_ok_content_miss,
    }


def _native_room_and_receiver_batch(mode, obstacles, prior_holes, shot_specs, pos_check=None):
    """Run a 1- or 2-shot batch through original Linux 2.0.60 Room + Receiver + Recorder."""
    import prefire_history_native as hn  # noqa: F401
    from recording_endpoint_oracle import Destination, Source, frame, team
    from room_cycle_oracle import words

    class NativeCraterRoom(Source):
        def wire(self, data):
            raw, out = self.alloc(72), self.alloc(24)
            self.wr(raw, data)
            self.invoke(0x504500, out, raw)
            capacity, address, length = struct.unpack("<3Q", self.rd(out, 24))
            check(0 < length <= capacity < (1 << 16), "room wire length")
            body = self.rd(address, length)
            event = json.loads(body)
            if hasattr(self, "packets") and (
                ("FunctionInfo" in event and event["FunctionInfo"]["corrected_function"] is not None)
                or "FunctionPoints" in event
                or event.get("EffectInfo", {}).get("effect_type") == "ExplosionEffect"
            ):
                self.packets.append(body)
            if hasattr(self, "hole_packets") and "QueueDestroyObstacle" in event:
                self.hole_packets.append(body)
            return event

        def serialize_pos(self, sid, x, y):
            raw, out = self.alloc(72), self.alloc(24)
            self.wr(raw, struct.pack("<QdddI", (1 << 63) + 26, x, y, 0.5, sid).ljust(72, b"\0"))
            self.invoke(0x504500, out, raw)
            capacity, address, length = struct.unpack("<3Q", self.rd(out, 24))
            check(0 < length <= capacity < (1 << 16), "pos wire length")
            return self.rd(address, length)

        def submit_batch(self, specs):
            self.packets = []
            self.hole_packets = []
            if len(specs) == 1:
                right, x, y, text = specs[0]
                conn, sid = (12, 74) if right else (11, 71)
                self.step(26, struct.pack("<dddI", x, y, 0.5, sid))
                self.client_request(conn, 34, self.string(text) + words(sid - 1))
                self.client_request(conn, 32, words(sid - 1))
                for c in (conn, conn, 23 - conn):
                    self.client_request(c, 38)
            else:
                check(len(specs) == 2 and specs[0][0] != specs[1][0], "need opposite-team 2-shot pair")
                for right, x, y, text in specs:
                    conn, sid = (12, 74) if right else (11, 71)
                    self.step(26, struct.pack("<dddI", x, y, 0.5, sid))
                for right, x, y, text in specs:
                    conn, sid = (12, 74) if right else (11, 71)
                    self.client_request(conn, 34, self.string(text) + words(sid - 1))
                    self.client_request(conn, 32, words(sid - 1))
                for c in (11, 12):
                    self.client_request(c, 38)
            active = {
                m["FunctionActive"]["active_tick"]
                for s in self.steps
                for m in s["stream"]
                if "FunctionActive" in m
            }
            check(len(active) == 1, f"ambiguous active tick: {active}")
            return active.pop() - 60, list(self.packets), list(self.hole_packets)

    gc.collect()
    both = len(shot_specs) == 2
    room_right = (not shot_specs[0][0]) if both else shot_specs[0][0]
    room = NativeCraterRoom(room_right, mode == "DiffEqFunction", 0.0, 5.0, 100, both=both)
    for c in obstacles:
        room.step(40, struct.pack("<ddd", *c))
    for c in prior_holes:
        room.step(41, struct.pack("<ddd", *c))
    pos_wire = room.serialize_pos(*pos_check) if pos_check else None
    origin_tick, packets, q_packets = room.submit_batch(shot_specs)

    recv = Destination()
    for addr in (0x5041B0, 0x3E2830, 0x3C2530, 0x456810, 0x3D4FA0, 0x3D5740, 0x3F20F0, 0x3F1D30):
        check(addr not in recv.hook_funcs, f"receiver function hooked: {hex(addr)}")
    for op_name in ("tick", "start", "success", "tick"):
        recv.step(op_name)
    setup_frames = [
        frame("GameStateInfo", game_state="Setup"),
        frame("SoldierInfo", soldier_id=71, player_id=70),
        frame("SoldierInfo", soldier_id=74, player_id=73),
        team(1, 71),
        team(2, 74),
        frame("FunctionModeInfo", function_mode=mode),
    ]
    if pos_wire is not None:
        setup_frames.append(len(pos_wire).to_bytes(2, "big") + pos_wire)
    wire_frames = setup_frames + [len(b).to_bytes(2, "big") + b for b in packets + q_packets]
    r1 = recv.step(data=b"".join(wire_frames))
    check(not r1["pending"], "unconsumed receiver bytes")

    room_holes = []
    due_ticks = sorted({json.loads(b)["QueueDestroyObstacle"]["tick"] for b in q_packets})
    for b in q_packets:
        q = json.loads(b)["QueueDestroyObstacle"]
        room_holes.append((q["tick"] - origin_tick, hc.xy(q), (q["pos_x"], q["pos_y"], q["radius"])))
    for dt in due_ticks:
        recv.wr(recv.tick + 64, struct.pack("<I", dt - 1))
        recv.step("tick")
    saved = recv.record("root_a")
    rec_raw_lines = saved["plain"].splitlines()
    rec_lines = [json.loads(line) for line in rec_raw_lines]
    rec_pos_lines = [
        line for line, parsed in zip(rec_raw_lines, rec_lines, strict=True) if "PosInfo" in parsed["event"]
    ]
    rec_pos_bits = [hc.xy(line["event"]["PosInfo"]) for line in rec_lines if "PosInfo" in line["event"]]
    rec_holes = [
        (line["tick"] - origin_tick, hc.xy(line["event"]["DestroyObstacle"]))
        for line in rec_lines
        if "DestroyObstacle" in line["event"]
    ]
    rec_explosions = [
        (line["event"]["EffectInfo"]["start_tick"] - origin_tick, hc.xy(line["event"]["EffectInfo"]))
        for line in rec_lines
        if line["event"].get("EffectInfo", {}).get("effect_type") == "ExplosionEffect"
    ]
    rec_finfo = [
        line["event"]["FunctionInfo"]["corrected_function"]
        for line in rec_lines
        if "FunctionInfo" in line["event"]
    ]
    rec_fpts = [
        (
            hc.word(line["event"]["FunctionPoints"]["start_x"]),
            hc.word(line["event"]["FunctionPoints"]["start_y"]),
            hc.word(line["event"]["FunctionPoints"]["end_x"]),
        )
        for line in rec_lines
        if "FunctionPoints" in line["event"]
    ]
    return {
        "rec_pos_lines": rec_pos_lines,
        "rec_pos_bits": rec_pos_bits,
        "room_holes": room_holes,
        "rec_holes": rec_holes,
        "rec_explosions": rec_explosions,
        "rec_finfo": rec_finfo,
        "rec_fpts": rec_fpts,
    }


def _verify_one_native_row(task):
    """Worker proving one of the 7 residual crater windows in original Linux 2.0.60."""
    import prefire_history_native as hn
    import prefire_native as pn

    (row_idx, lose_op, win_op, target_sid, axis_char), snapshot_dir, prefire_bin, joined_rows, sched_entry = task
    name, target_b, _, _, details = joined_rows[row_idx]
    evs = list(pc.read(snapshot_dir / name))
    reqs = [r for _, r in pc.project(evs)]
    setup = reqs[0]["open"]
    mode, teams, obstacles = hn.terrain(setup)
    [profile] = pc.invoke(prefire_bin, "--predict", [{"open": setup}])
    op = ph.Opening(profile)

    # Confirm lose and win differ ONLY in the single specified axis of target_sid by +/-1 ULP.
    axis_idx = op.offset[target_sid] + (0 if axis_char == "x" else 1)
    diff_axes = [
        k for k in range(len(op.axes)) if op.positions[lose_op][k] != op.positions[win_op][k]
    ]
    check(diff_axes == [axis_idx], f"row {row_idx}: expected single diff axis {axis_idx}, got {diff_axes}")
    lose_bits = op.positions[lose_op][axis_idx]
    win_bits = op.positions[win_op][axis_idx]
    check(abs(win_bits - lose_bits) == 1, f"row {row_idx}: expected 1-ULP delta")
    support_map = dict(op.axes[axis_idx][1])

    # 1. Original Linux 2.0.60 Oracle().place(0x465a70) verification for all RNG word pairs.
    word_pairs_verified = pn.check_word_pairs(dict(profile)[target_sid], teams[target_sid] == "Team2")

    # 2. Replay prior batches natively in original Linux 2.0.60 to accumulate exact prior craters.
    prior_holes = []
    prior_batches_verified = 0
    cross_window_same_prefix = None

    if row_idx == 227:
        b0_specs = [
            (
                teams[s] == "Team2",
                ph.value(op.positions[lose_op][op.offset[s]]),
                ph.value(op.positions[lose_op][op.offset[s] + 1]),
                t,
            )
            for s, t in reqs[1]["turn"]["shots"]
        ]
        b0 = _native_room_and_receiver_batch(mode, obstacles, (), b0_specs)
        b0_obs = sorted(
            [(d[1], tuple(d[5])) for d in joined_rows[row_idx - 1][4] if d[0][0] == "hole"],
            key=lambda x: x[0],
        )
        check(b0["rec_holes"] == b0_obs, f"row 227 batch 0 native crater mismatch")
        prior_holes.extend(h[2] for h in b0["room_holes"])
        prior_batches_verified = 1
    elif row_idx == 972:
        for b_i in range(target_b):
            [(s, t)] = reqs[b_i + 1]["turn"]["shots"]
            spec = [
                (
                    teams[s] == "Team2",
                    ph.value(op.positions[lose_op][op.offset[s]]),
                    ph.value(op.positions[lose_op][op.offset[s] + 1]),
                    t,
                )
            ]
            rb = _native_room_and_receiver_batch(mode, obstacles, tuple(prior_holes), spec)
            obs_b = sorted(
                [(d[1], tuple(d[5])) for d in joined_rows[row_idx - target_b + b_i][4] if d[0][0] == "hole"],
                key=lambda x: x[0],
            )
            check(rb["rec_holes"] == obs_b, f"row 972 batch {b_i} native crater mismatch")
            prior_holes.extend(h[2] for h in rb["room_holes"])
        prior_batches_verified = target_b
    elif row_idx == 1042:
        # Cross-window fork: target shooter 1067 fires and digs a crater in batch 1 (row 1041)
        # under BOTH openings 64 and 72 with bit-for-bit identical output, then forks in batch 2 (row 1042).
        t1 = dict(reqs[2]["turn"]["shots"])[target_sid]
        obs_1041 = sorted(
            [(d[1], tuple(d[5])) for d in joined_rows[row_idx - 1][4] if d[0][0] == "hole"],
            key=lambda x: x[0],
        )
        b1_runs = {}
        for label, op_idx in (("lose", lose_op), ("win", win_op)):
            ox = ph.value(op.positions[op_idx][op.offset[target_sid]])
            oy = ph.value(op.positions[op_idx][op.offset[target_sid] + 1])
            r1 = _native_room_and_receiver_batch(
                mode, obstacles, (), [(teams[target_sid] == "Team2", ox, oy, t1)], pos_check=(target_sid, ox, oy)
            )
            check(r1["rec_holes"] == obs_1041, f"row 1042 prior batch 1041 ({label}) mismatch")
            b1_runs[label] = r1
        cross_window_same_prefix = (
            b1_runs["lose"]["rec_pos_lines"] == b1_runs["win"]["rec_pos_lines"]
            and b1_runs["lose"]["room_holes"] == b1_runs["win"]["room_holes"]
            and b1_runs["lose"]["rec_holes"] == b1_runs["win"]["rec_holes"]
            and b1_runs["lose"]["rec_explosions"] == b1_runs["win"]["rec_explosions"]
            and b1_runs["lose"]["rec_finfo"] == b1_runs["win"]["rec_finfo"]
            and b1_runs["lose"]["rec_fpts"] == b1_runs["win"]["rec_fpts"]
        )
        check(cross_window_same_prefix, "row 1042 batch 1041 differed between openings 64 and 72")
        prior_holes.extend(h[2] for h in b1_runs["win"]["room_holes"])
        prior_batches_verified = 1

    # 3. Replay target window for BOTH lose and win openings in original Linux 2.0.60.
    obs_holes_by_tick = sorted(
        [(d[1], tuple(d[5])) for d in details if d[0][0] == "hole"],
        key=lambda x: x[0],
    )
    target_shots = reqs[target_b + 1]["turn"]["shots"]
    if row_idx == 1042:
        # Only slot 0 (1067) hits an obstacle in 1042; other 2 shots carve 0 craters.
        run_shots = [(target_sid, dict(target_shots)[target_sid])]
    else:
        run_shots = target_shots

    runs = {}
    for label, op_idx in (("lose", lose_op), ("win", win_op)):
        specs = [
            (
                teams[s] == "Team2",
                ph.value(op.positions[op_idx][op.offset[s]]),
                ph.value(op.positions[op_idx][op.offset[s] + 1]),
                t,
            )
            for s, t in run_shots
        ]
        tx = ph.value(op.positions[op_idx][op.offset[target_sid]])
        ty = ph.value(op.positions[op_idx][op.offset[target_sid] + 1])
        res = _native_room_and_receiver_batch(
            mode, obstacles, tuple(prior_holes), specs, pos_check=(target_sid, tx, ty)
        )
        # Cross-check bit-for-bit against Rust schedules if provided.
        if sched_entry is not None:
            rust_holes = sorted(
                [(due, tuple(room_xy), tuple(recv_xy)) for _, due, room_xy, recv_xy in sched_entry[op_idx][0][1]],
                key=lambda x: x[0],
            )
            native_room_sorted = sorted([(due, xy) for due, xy, _ in res["room_holes"]], key=lambda x: x[0])
            check(
                [(due, rxy) for due, rxy, _ in rust_holes] == native_room_sorted,
                f"row {row_idx} ({label}): Rust vs original Linux 2.0.60 room crater mismatch",
            )
            check(
                [(due, dxy) for due, _, dxy in rust_holes] == res["rec_holes"],
                f"row {row_idx} ({label}): Rust vs original Linux 2.0.60 receiver crater mismatch",
            )
        runs[label] = res

    same_recorded_pos = (
        runs["lose"]["rec_pos_lines"] == runs["win"]["rec_pos_lines"]
        and runs["lose"]["rec_pos_bits"] == runs["win"]["rec_pos_bits"]
        and len(runs["lose"]["rec_pos_lines"]) == 1
    )
    check(same_recorded_pos, f"row {row_idx}: paired openings did not record identical PosInfo")
    check(runs["lose"]["rec_holes"] != obs_holes_by_tick, f"row {row_idx}: lose opening unexpectedly matched")
    check(runs["win"]["rec_holes"] == obs_holes_by_tick, f"row {row_idx}: win opening failed to match replay")

    # Compute exact room & receiver bit deltas on the differing crater(s).
    lose_room_sorted = sorted([(t, xy) for t, xy, _ in runs["lose"]["room_holes"]], key=lambda x: x[0])
    win_room_sorted = sorted([(t, xy) for t, xy, _ in runs["win"]["room_holes"]], key=lambda x: x[0])
    room_deltas = [
        {"rel_due": t1, "delta_win_minus_lose": list(u64_delta(xy1, xy2))}
        for (t1, xy1), (t2, xy2) in zip(lose_room_sorted, win_room_sorted, strict=True)
        if t1 == t2
    ]
    recv_deltas = [
        {"rel_due": t1, "delta_win_minus_lose": list(u64_delta(xy1, xy2))}
        for (t1, xy1), (t2, xy2) in zip(runs["lose"]["rec_holes"], runs["win"]["rec_holes"], strict=True)
        if t1 == t2
    ]

    return {
        "row": row_idx,
        "file": name,
        "batch": target_b,
        "mode": mode,
        "shooter": target_sid,
        "axis": axis_char,
        "lose_opening": lose_op,
        "win_opening": win_op,
        "start_bits_lose": hex(lose_bits),
        "start_bits_win": hex(win_bits),
        "start_bit_delta": int(win_bits) - int(lose_bits),
        "support_lose_win": [support_map[lose_bits], support_map[win_bits]],
        "oracle_word_pairs_verified": word_pairs_verified,
        "same_recorded_pos_info": same_recorded_pos,
        "prior_batches_verified_native": prior_batches_verified,
        "prior_holes_applied": len(prior_holes),
        "cross_window_same_prefix": cross_window_same_prefix,
        "matches_rust_bit_exact": sched_entry is not None,
        "lose_matches_replay": False,
        "win_matches_replay": True,
        "room_crater_deltas": room_deltas,
        "recv_crater_deltas": recv_deltas,
    }


def verify_seven_craters_native(snapshot_dir, prefire_bin, joined_path, schedules_path, selected_rows, jobs):
    """Run original Linux 2.0.60 binary proof on the selected §1003 residual crater windows."""
    joined_rows = [json.loads(line) for line in joined_path.read_bytes().splitlines()]
    schedules = (
        {tuple(k): v for k, v in map(json.loads, schedules_path.read_bytes().splitlines())}
        if schedules_path is not None
        else {}
    )
    pairs = [p for p in SEVEN_CRATER_PAIRS if p[0] in selected_rows]
    check(len(pairs) == len(selected_rows), f"unknown native row(s): {selected_rows}")
    tasks = []
    for spec in pairs:
        row_idx = spec[0]
        name, b = joined_rows[row_idx][0], joined_rows[row_idx][1]
        tasks.append((spec, snapshot_dir, prefire_bin, joined_rows, schedules.get((name, b))))
    if jobs <= 1 or len(tasks) <= 1:
        results = [_verify_one_native_row(t) for t in tasks]
    else:
        with ProcessPoolExecutor(
            min(jobs, len(tasks)), mp_context=multiprocessing.get_context("spawn")
        ) as pool:
            results = list(pool.map(_verify_one_native_row, tasks))
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--snapshot", type=Path, required=True)
    parser.add_argument("--json", type=Path, nargs=3, metavar=("FIRE", "BATCH", "CONV"))
    parser.add_argument("--queues", type=Path, nargs=3, metavar=("FIRE", "BATCH", "CONV"))
    parser.add_argument("--joined", type=Path)
    parser.add_argument("--variants", type=Path)
    parser.add_argument("--schedules", type=Path)
    parser.add_argument("--bins", type=Path, help="directory containing release prefire binary")
    parser.add_argument("--native", action="store_true", help="verify all 7 crater windows in original Linux 2.0.60")
    parser.add_argument("--native-rows", type=str, help="comma-separated subset of the 7 rows (e.g. 941,80,1042)")
    parser.add_argument("--jobs", type=int, default=4, choices=range(1, 9))
    parser.add_argument("--output", type=Path, help="write JSON report to path")
    args = parser.parse_args(argv)

    check(not os.environ.get("LD_PRELOAD"), "unset LD_PRELOAD before running audit")
    check(os.environ.get("GW2_SETTLE_ORDER", "sample") == "sample", "require sample settle order")

    unscored_summary, expected_keys, no_closed, window_meta = audit_unscored_and_excluded(args.snapshot)
    report = {"unscored_and_excluded": unscored_summary}

    if args.json is not None or args.queues is not None:
        check(args.json is not None and args.queues is not None, "--json and --queues must be given together")
        report["scored_axes"] = audit_scored_axes(
            args.snapshot,
            args.json,
            args.queues,
            args.joined,
            expected_keys,
            no_closed,
            window_meta,
            variants_path=args.variants,
            schedules_path=args.schedules,
        )

    if args.native or args.native_rows:
        check(args.bins is not None and args.joined is not None, "--native requires --bins and --joined")
        selected = (
            {p[0] for p in SEVEN_CRATER_PAIRS}
            if args.native
            else {int(x.strip()) for x in args.native_rows.split(",") if x.strip()}
        )
        report["native_seven_craters"] = verify_seven_craters_native(
            args.snapshot,
            (args.bins / "prefire").resolve(strict=True),
            args.joined,
            args.schedules,
            selected,
            args.jobs,
        )

    text = json.dumps(report, indent=2, sort_keys=True) + "\n"
    if args.output is not None:
        args.output.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
