"""Validate archived and fresh experiment matrices independently of the live driver."""
from __future__ import annotations

from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
import re

from godot_pair import FILES
from id_lifetime_cases import Case, matrix, TARGETS
from id_lifetime_analysis import (
    CATEGORIES, analyze_trace, compare_summaries, require, sanitize_ledger_row, sha256_file, u32,
)

ARCHIVE_SHA = "620388a4e69862f6ba303309fd36611105856fa0bb8c9b9879ca5219a3ec8bcf"
MANIFEST_SHA = "b6be91f6a738734a2b93529c81b701390ce224838bb54ca7b8b4f47b1b8c448d"
BUILD_SHA = "eac85fcb639cfed149c8a779ce09c8d64153566ce9d2507cf2bfab0c8a8c1570"
GODOT_SHA = "8d106cbe6144c2dc7e881d61d2429c1a8a76e6b22ef48bd5e48dcf934953f71e"
SCENE_SHA = "9df044cea4af575cb8a50d0cb851682e6705e1571e458bd98def52e75d68a8b0"
REPLAY_SHA = "d30682825fb48cf11480a5a7f23c6e267e3f15fb3c2ac95b023f83b99b4e05ca"
# The 20-byte gzip produced by saving an empty recorder (also in 1782674520).
EMPTY_REPLAY_SHA = "ac73670af3abed54ac6fb4695131f4099be9fbe39d6076c5d0264a6bbdae9d83"
MAPPED = {"accept": "tcp_accept", "players": "player", "soldiers": "soldier", "targets": "target",
          "sync": "start_sync_conn", "expl": "effect_explosion", "hit": "effect_hit",
          "rm_death": "effect_remove_death"}


def expected_hashes(target: str, build_sha: str) -> dict:
    if target == "original":
        return {"godot": GODOT_SHA, **FILES}
    require(re.fullmatch("[0-9a-f]{64}", build_sha) is not None, "invalid client digest")
    return {"godot": GODOT_SHA, "libgw2_rebuild.so": build_sha, "main.tscn": SCENE_SHA}


def room_replays(replays: list[dict], label: str, allow_empty: bool) -> list[dict]:
    """Keep empty exit saves in the ledger, but don't count them as another room."""
    matches = []
    after_match = False
    for rp in replays:
        if u32(rp["num_events"]):
            matches.append(rp)
            after_match = True
        else:
            require(allow_empty and after_match and all(rp[k] == [] for k in
                    ("players", "soldiers", "targets", "effects")), f"{label}: unexpected empty replay")
            after_match = False
    return matches


def validate_row(case: Case, row: dict, *, archived: bool) -> None:
    role, target = row["proc_role"], row["target"]
    label = f"{case.run_id}/{target}/{role}"
    cfg = case.inputs(target, role)
    for key, value in cfg.items():
        require(row[key] == value and type(row[key]) is type(value), f"{label}: wrong {key}")
    require(row["saw_done"] is True, f"{label}: incomplete")
    scenario = cfg["config"]["scenario"]
    replays = row["replays"]
    if scenario == "exit_recreate_midmatch":
        replays = room_replays(replays, label, case.run_id == "g4c_seedB_wait")
    matches = cfg["config"].get("matches", 1)
    if not case.traced:
        for key in ("counter_final", "conservation_ok", "phase_conservation_ok", "totals_by_cat",
                    "per_server", "total_allocs", "wire_summary", "sub_lifecycle",
                    "client_rm_death", "unbroadcast_effects", "backend_sub_count"):
            require(row[key] is None, f"{label}: unexpected instrumentation field {key}")
        require(len(replays) == matches and all(x["num_events"] for x in replays), f"{label}: saved replays")
        if scenario == "exit_recreate_midmatch":
            first = 230
            for rp in replays:
                start = rp["soldiers"][0]
                require(start == first or (first != 230 and start == first + 4), f"{label}: control gap")
                require(rp["players"] == [start - 1, start + 2] and
                        rp["soldiers"] == [start, start + 1, start + 3, start + 4], f"{label}: control roster")
                first = start + 216
        elif scenario == "campaign_consecutive":
            require(replays[0]["targets"] == [232] and all(len(r["targets"]) == 1 for r in replays),
                    f"{label}: campaign control")
        else:
            require(all(sorted(r["players"]) == [229, 232] for r in replays), f"{label}: rematch control")
        return

    require(row["conservation_ok"] is True and row["phase_conservation_ok"] is True, f"{label}: conservation")
    servers = row["per_server"]
    replay = scenario == "replay_playback"
    reopen = scenario in ("exit_recreate_midmatch", "exit_recreate_after_end", "exit_setup_before_start",
                          "campaign_consecutive")
    clients = matches if reopen or replay else 1
    rooms = 0 if replay or role == "remote" else clients
    recorded = 0 if replay else clients
    life = dict(backend_sub=19, server_threads=rooms, client_new=clients, recorder_new=recorded,
                resubscribe=clients, stop_client=clients, stop_server=clients)
    require(row["backend_sub_count"] == 19 and row["sub_lifecycle"] == life, f"{label}: object counts")
    require(set(servers) == {f"server#{i + 1}" for i in range(rooms)}, f"{label}: missing or extra room")
    actual = row["totals_by_cat"]
    require(set(actual) <= set(CATEGORIES) and all(u32(v) > 0 for v in actual.values()), f"{label}: categories")
    require(sum(actual.values()) == u32(row["total_allocs"]) == u32(row["counter_final"]) - 1,
            f"{label}: counter delta")
    expected = Counter(backend_sub=19, event_sub=88 * rooms + 88 * clients + 32 * recorded)
    expected["effect_remove_death"] += len(row["client_rm_death"])
    ids = list(row["client_rm_death"])
    ws = row["wire_summary"]
    require("first_rx_target" in ws and "first_rx_effect" in ws, f"{label}: receive observations")
    if replay:
        require(len(replays) == (5 if archived else 1) and ws["total_frames"] == 0, f"{label}: replay isolation")
    if scenario == "campaign_consecutive":
        require(ws["first_tx_target"] == ws["first_rx_target"] == 232 and
                ws["first_tx_effect"] == ws["first_rx_effect"] == 234, f"{label}: target/explosion observations")

    base = 20
    for i in range(rooms):
        room = servers[f"server#{i + 1}"]
        for field, cat in MAPPED.items():
            expected[cat] += len(room[field])
            ids.extend(room[field])
        require(room["event_sub"] == 88 and len(room["accept"]) == (2 if role == "host" else 1),
                f"{label}: server subscriptions or connections")
        require(base + 189 <= room["accept"][0] <= base + 208, f"{label}: first local connection")
        first = base + 208 + 1
        require(room["players"][0] == first and room["soldiers"][0] == first + 1, f"{label}: roster start")
        callbacks = room["er_cb"]
        require(len(callbacks) == 4 and all(sorted(callbacks[j:j + 2]) == ["gsm", "soldier_mgr"]
                                           for j in (0, 2)), f"{label}: removal callbacks")
        if scenario == "same_room_roster_edit":
            require(room["players"] == [229, 232, 236] and room["soldiers"] == [230, 231, 233, 234, 235, 237, 238]
                    and room["sync"] == [239] and not room["expl"], f"{label}: edit sequence")
        elif scenario == "campaign_consecutive":
            require(room["players"] == [first] and room["soldiers"] == [first + 1, first + 2]
                    and room["targets"] == [first + 3] and room["sync"] == [first + 4], f"{label}: campaign IDs")
        else:
            second = first + (4 if role == "host" else 3)
            require(room["players"] == [first, second] and room["soldiers"] == [first + 1, first + 2, second + 1, second + 2],
                    f"{label}: allocation sequence")
            if scenario == "same_room_rematch":
                require(len(room["sync"]) == len(replays) == matches and room["sync"][0] == second + 3,
                        f"{label}: rematch count")
            elif scenario == "same_room_skip":
                require(room["sync"] == [235, 236, 237] and not room["expl"], f"{label}: skip sequence")
            elif scenario == "exit_setup_before_start":
                require(not room["sync"] and not room["rm_death"] and not replays, f"{label}: setup-only exit")
            else:
                require(room["sync"] == [second + 3], f"{label}: sync ID")
        if scenario == "exit_recreate_midmatch":
            require(len(replays) == rooms and replays[i]["soldiers"] == room["soldiers"],
                    f"{label}: replay vs. allocations")
            effects = room["expl"] + room["hit"] + room["rm_death"]
            require(sorted(effects) == list(range(first + 7, first + 7 + len(effects))), f"{label}: exit effect IDs")
            if cfg["config"]["play_wait_frames"] == 5:
                require(not room["expl"] and not room["hit"] and
                        len(room["rm_death"]) == (4 if callbacks[0] == "gsm" else 0), f"{label}: idle exit order")
        base += 208 + sum(len(room[k]) for k in MAPPED)
    require(expected == Counter(actual), f"{label}: per-role allocation totals")
    require(len(ids) == len(set(ids)) and all(20 <= u32(x) < row["counter_final"] for x in ids),
            f"{label}: duplicate or out-of-range ID")
    if archived:
        # Anchors for the retained observations only. No forced bot turn on fresh runs.
        first_room = servers.get("server#1", {})
        first2 = {"g4a_seedA_0shot": 450, "g4b_seedC_0shot": 446, "g4c_seedB_0shot": 450,
                  "g4c_seedB_1shot_bot3": 451, "g4c_paired_1turn": 452}
        if case.run_id in first2:
            require(servers["server#2"]["soldiers"][0] == first2[case.run_id], f"{label}: second roster")
        if case.run_id == "g4c_seedB_1shot_bot3":
            require(len(first_room["expl"]) == 1 and len(first_room["hit"]) == (target == "original")
                    and len(first_room["rm_death"]) + len(first_room["hit"]) == 4, f"{label}: unequal bot inputs")
        if case.run_id == "g4c_paired_1turn":
            require(row["counter_final"] == 460, f"{label}: concurrent exit")


def validate_rows(rows: list[dict], *, archived: bool) -> None:
    cases = {(c.run_id, t, z): c for c in matrix(archived=archived) for t in TARGETS for z in c.roles}
    require(len(rows) == len(cases) == 68, f"expected 68 distinct matrix rows, got {len(rows)}")
    build = BUILD_SHA if archived else None
    for row in rows:
        key = row["run_id"], row["target"], row["proc_role"]
        require(key in cases, f"unexpected or duplicate row {key}")
        if row["target"] == "rebuilt" and build is None:
            build = row["hashes"]["libgw2_rebuild.so"]
        require(row["hashes"] == expected_hashes(row["target"], build), f"wrong binary identity {key}")
        validate_row(cases.pop(key), row, archived=archived)
    require(not cases, f"missing rows {list(cases)}")


# Ordered event lists from the first original trace, except for the proxy
# subscriptions whose order follows an independent HashMap iteration.
SUBS = {
    "backend": "f522974256d36c2f0b8b951e1c1f78238c7e35a6d6d989e8135139b490c5f54e",
    "server": "ef650be57c7799ebe11d57d42305de16f5ee7fc8f8b4f42c24f85f6ec9d2b8f4",
    "client": "0ddb9a1b3172fa7458e321216078e530e414afe345191a140de7b52bc60c9e3c",
    "recorder": "bee62ef3303cb36022b64476e399a5b94b6ae2ee51235cf69057c26e893191d5",
    "resub": "5a67088824438bd979f10b8c68c539e0813a948f9a19767a6c6536e1c2aa0c88",
}


def validate_capture(res: dict, *, search_inputs: tuple[str, ...] = (),
                     draws_per_worker: int | None = None) -> list[str]:
    """Check the process and its capture, including wire-only player builds."""
    stdout = res["stdout"]
    marks = [s.removeprefix("PHASE_MARK ").strip() for s in stdout.splitlines() if s.startswith("PHASE_MARK ")]
    require(marks and marks[0] == "boot_ready" and marks[-1] == "scenario_done" and
            marks.count("scenario_done") == 1 and "scenario_abort" not in marks, "incomplete scenario")
    require(not any(k in stdout for k in ("SCRIPT ERROR:", "panicked at", "MISSING button", "TIMEOUT waiting")),
            "driver or guest failure")
    for rp in res.get("replays", []):
        require((u32(rp["num_events"]) == 0) == (rp["sha256"] == EMPTY_REPLAY_SHA),
                "empty replay fingerprint mismatch")
    if draws_per_worker is not None:
        require(search_inputs and u32(draws_per_worker) > 0 and len(search_inputs) % draws_per_worker == 0,
                "expected complete search input groups")
    if not res["instrumented"]:
        require(res["returncode"] == 0 and not res.get("trace") and not search_inputs,
                "invalid uninstrumented run")
        return marks
    require(res["saw_done"] is True and not res["script_errors"] and res.get("trace"), "incomplete instrumentation")
    require(res["detach_reason"] == ["process-terminated:None"] and not res.get("forced_stop"),
            "abnormal or forced termination")
    trace = res["trace"]
    all_events = []
    for name in ("lifecycle", "allocs", "wire_frames"):
        events = trace[name]
        seq = [u32(e["seq"]) for e in events]
        require(seq == sorted(seq), f"reordered {name}")
        all_events.extend(seq)
    require(sorted(all_events) == list(range(len(all_events))), "gaps or duplicate sequence numbers")
    worker = [e for e in trace["lifecycle"] if e["kind"].startswith("search_") or e["role"] == "search"]
    if worker or search_inputs:
        require(search_inputs, "unexpected search worker")
        size = draws_per_worker or len(search_inputs)
        pattern = ["search_enter"] + ["search_input"] * size + ["search_leave"]
        require([e["kind"] for e in worker] == pattern * (len(search_inputs) // size),
                "unexpected search draws or worker lifetime")
        other = {e["tid"] for e in trace["lifecycle"] if e["role"] != "search"}
        for start in range(0, len(worker), len(pattern)):
            group = worker[start:start + len(pattern)]
            tid = group[0]["tid"]
            require(tid not in other and all(e["role"] == "search" and e["tid"] == tid for e in group),
                    "search inputs must stay on a separate thread")
        draws = [(e["index"], e["test_input"]) for e in worker if e["kind"] == "search_input"]
        require(draws == list(enumerate(search_inputs)), "incorrect search input sequence")
    require([e["tag"] for e in trace["lifecycle"] if e["kind"] == "phase_mark"] == marks, "missing phase marks")
    return marks


def validate_result(res: dict, *, archived: bool = False, search_inputs: tuple[str, ...] = (),
                    draws_per_worker: int | None = None) -> None:
    """Recompute observations from the trace. Never accept an embedded analysis as evidence."""
    marks = validate_capture(res, search_inputs=search_inputs, draws_per_worker=draws_per_worker)
    if not res["instrumented"]:
        return
    trace = res["trace"]
    a = analyze_trace(trace)
    require(a["initial_counter"] == 1 and a["conservation_ok"], "trace counter mismatch")
    require([s["tag"] for s in a["mark_snapshots"]] == marks, "missing phase marks")
    require(trace["lifecycle"][-1]["kind"] == "phase_mark" and
            a["mark_snapshots"][-1]["counter"] == trace["counter_final"], "missing final counter")
    require([b["id"] for b in a["backend_subs"]] == list(range(1, 20)), "backend IDs")
    require(all(x["role"] in ("main", *a["per_server"]) for x in trace["allocs"]), "unknown allocation thread")
    for kind, count in (("server_thread", len(a["per_server"])),
                        ("start_game", a["totals_by_cat"].get("start_sync_conn", 0))):
        for edge in ("enter", "exit" if kind == "server_thread" else "leave"):
            require(sum(e["kind"] == f"{kind}_{edge}" for e in trace["lifecycle"]) == count,
                    f"unbalanced {kind}_{edge}")
    blocks = dict(backend=[[[b["caller"], b["event"]] for b in a["backend_subs"]]],
                  server=a["server_sub_events"].values(), client=a["client_sub_events"],
                  recorder=a["recorder_sub_events"], resub=[sorted(x) for x in a["resub_events"]])
    for name, lists in blocks.items():
        for events in lists:
            digest = sha256(json.dumps(events, separators=(",", ":")).encode()).hexdigest()
            require(digest == SUBS[name], f"unexpected {name} subscription list ({digest})")
    for seed, kind in (("pin_hash", "hash16"), ("pin_chacha", "chacha32")):
        seen = Counter(e["role"] for e in trace["entropy"] if e["kind"] == kind and e["role"].startswith("server#"))
        wanted = Counter(a["per_server"].keys()) if res[seed] else Counter()
        require(seen == wanted, f"missing or extra {kind} server inputs")
    if not archived:
        require(all(e["role"] in a["per_server"] and e["kind"] in {"hash16", "chacha32"}
                    for e in trace["entropy"]), "unexpected input outside a local server")
    res["analysis"] = a


def load_ledger(path: Path, *, archived: bool) -> list[dict]:
    text = path.read_text(encoding="utf-8")
    require(all(s not in text for s in ("/home/", ".agent-work", "CG")), "local identity or path in ledger")
    rows = [json.loads(s) for s in text.splitlines()]
    validate_rows(rows, archived=archived)
    if archived:
        require(sha256_file(path) == ARCHIVE_SHA, "not the retained ledger from 5e2f158d")
    return rows


def check_ledger_file(path: Path) -> None:
    rows = load_ledger(path, archived=True)
    print(f"Archived ledger: {len(rows)} rows, {len({r['group'] for r in rows})} groups, sha256={ARCHIVE_SHA}")
    print("Summary checks only. Use --check-raw to verify individual measurements.")


def check_raw(directory: Path, ledger: Path, *, archived: bool) -> dict:
    rows = load_ledger(ledger, archived=archived)
    manifest = directory / "SHA256SUMS"
    if archived:
        require(sha256_file(manifest) == MANIFEST_SHA, "not the retained trace manifest")
    files = {f"raw/{r['run_id']}_{r['target']}_{r['proc_role']}.json": r for r in rows}
    digests = {}
    for line in manifest.read_text().splitlines():
        digest, name = line.split("  ", 1)
        require(name in files and name not in digests, f"unknown or duplicate trace {name}")
        digests[name] = digest
    require(digests.keys() == files.keys(), "missing trace digest")
    require({p.name for p in (directory / "raw").glob("*.json")} == {Path(n).name for n in files},
            "unexpected or missing JSON traces")
    counts = Counter()
    pairs = {}
    for name, row in files.items():
        path = directory / name
        require(sha256_file(path) == digests[name], f"trace checksum {name}")
        res = json.loads(path.read_text())
        require(res["meta"]["target"] == row["target"], f"wrong target {name}")
        validate_result(res, archived=archived)
        if row["group"] == "G6_replay_playback":
            require(all(r["sha256"] == REPLAY_SHA for r in res["replays"]), f"wrong replay {name}")
        rebuilt_row = sanitize_ledger_row(row["group"], row["run_id"], row["round"],
                                          row["target"], row["proc_role"], res)
        require(row == rebuilt_row, f"trace and ledger disagree for {name}")
        counts["rows"] += 1
        if not row["instrumented"]:
            counts["controls"] += 1
            continue
        a = res["analysis"]
        counts["allocations"] += a["total_allocs"]
        counts["intervals"] += len(a["phases"])
        counts["wire_frames"] += a["wire_summary"]["total_frames"]
        key = (row["run_id"], row["proc_role"])
        pairs.setdefault(key, {})[row["target"]] = res

    findings = {}
    for (run_id, role), pair in pairs.items():
        compare = compare_summaries(pair["original"], pair["rebuilt"])
        findings[f"{run_id}/{role}"] = compare
        counts["pairs"] += 1
        for name in ("input_diffs", "structural_diffs", "phase_diffs", "observed_wire_diffs", "first_diff"):
            counts[name] += bool(compare[name])
    print("Raw trace integrity and ledger reconstruction:", dict(counts))
    for key, result in findings.items():
        if result["first_diff"]:
            print(key, "first reported difference:", result["first_diff"]["stage"])
    return {"counts": dict(counts), "pairs": findings}
