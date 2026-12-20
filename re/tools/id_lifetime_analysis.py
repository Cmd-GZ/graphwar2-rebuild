"""Offline trace analysis, wire parsing, comparison, and ledger checks for id_lifetime_probe.py."""
from __future__ import annotations

from collections import Counter, defaultdict
import gzip
import hashlib
import json
from pathlib import Path

CATEGORIES = (
    "backend_sub",
    "event_sub",
    "tcp_accept",
    "player",
    "soldier",
    "target",
    "start_sync_conn",
    "effect_explosion",
    "effect_hit",
    "effect_remove_death",
)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def parse_wire_frame(raw: str) -> dict:
    try:
        obj = json.loads(raw)
    except Exception:
        return {"event_type": "INVALID_JSON"}
    if not isinstance(obj, dict) or len(obj) != 1:
        return {"event_type": "UNKNOWN"}
    ev_type, payload = next(iter(obj.items()))
    out = {"event_type": ev_type}
    if isinstance(payload, dict):
        for k in (
            "connection_id",
            "player_id",
            "soldier_id",
            "target_id",
            "entity_id",
            "effect_id",
            "effect_type",
            "game_state",
            "turn_count",
            "alive",
            "reason",
            "game_name",
        ):
            if k in payload:
                out[k] = payload[k]
    return out


def analyze_trace(trace: dict) -> dict:
    allocs = trace["allocs"]
    lifecycle = trace["lifecycle"]
    wire = trace["wire_frames"]
    counter_final = trace["counter_final"]

    # 1. Global bijection / conservation check (u32 wraparound-safe).
    initial_counter = 1
    for ev in lifecycle:
        if ev["kind"] == "dlopen_attach" and ev.get("initial_counter") is not None:
            initial_counter = ev["initial_counter"]
            break
    before_ids = [a["before"] for a in allocs]
    expected_total = ((counter_final - initial_counter) & 0xFFFFFFFF) if counter_final is not None else None
    offsets = [((bid - initial_counter) & 0xFFFFFFFF) for bid in before_ids]
    unique_offs = set(offsets)
    expected_offs = set(range(expected_total)) if expected_total is not None else set()
    missing_ids = sorted(((initial_counter + off) & 0xFFFFFFFF) for off in (expected_offs - unique_offs))
    extra_ids = sorted(((initial_counter + off) & 0xFFFFFFFF) for off in (unique_offs - expected_offs))
    dup_ids = [k for k, c in Counter(before_ids).items() if c > 1]

    # 2. Per-phase accounting with atomic-counter interval conservation (mod 2^32).
    mark_snapshots = []
    for ev in lifecycle:
        if ev["kind"] == "phase_mark":
            mark_snapshots.append({"seq": ev["seq"], "tag": ev["tag"], "counter": ev["counter"]})

    phase_intervals = []
    prev_tag = "pre_dlopen"
    prev_cnt = initial_counter
    for snap in mark_snapshots:
        cur_cnt = snap["counter"] if snap["counter"] is not None else prev_cnt
        phase_intervals.append((prev_tag, prev_cnt, cur_cnt))
        prev_tag = snap["tag"]
        prev_cnt = cur_cnt
    if counter_final is not None:
        phase_intervals.append((prev_tag, prev_cnt, counter_final))

    alloc_by_off = {}
    for a in allocs:
        alloc_by_off[(a["before"] - initial_counter) & 0xFFFFFFFF] = a

    phases_summary = []
    all_phases_conserved = True
    boundary_crossings = []
    for ph, c_before, c_after in phase_intervals:
        delta = (c_after - c_before) & 0xFFFFFFFF
        start_off = (c_before - initial_counter) & 0xFFFFFFFF
        end_off = (c_after - initial_counter) & 0xFFFFFFFF
        cats = Counter()
        roles = Counter()
        in_interval = 0
        for off in range(start_off, end_off):
            a = alloc_by_off.get(off)
            if a is not None:
                in_interval += 1
                cats[a["cat"]] += 1
                roles[a["role"]] += 1
                if a["phase"] != ph:
                    boundary_crossings.append(
                        {"id": a["before"], "interval_phase": ph, "tagged_phase": a["phase"], "role": a["role"]}
                    )
        known_sum = sum(cats.get(c, 0) for c in CATEGORIES)
        unknown_cats = {k: v for k, v in cats.items() if k not in CATEGORIES}
        ph_ok = (delta == in_interval == known_sum) and not unknown_cats
        if not ph_ok:
            all_phases_conserved = False
        if delta > 0 or in_interval > 0 or not ph_ok:
            phases_summary.append(
                {
                    "phase": ph,
                    "counter_before": c_before,
                    "counter_after": c_after,
                    "counter_delta": delta,
                    "total": in_interval,
                    "known_10_sum": known_sum,
                    "phase_conservation_ok": ph_ok,
                    "unknown_cats": unknown_cats,
                    "cats": dict(cats),
                    "roles": dict(roles),
                    "first_id": c_before if delta > 0 else None,
                    "last_after": c_after if delta > 0 else None,
                }
            )

    # 3. Classify server-generated entity/effect/conn IDs vs wire-observed IDs.
    generated = {
        "tcp_accept": [],
        "player": [],
        "soldier": [],
        "target": [],
        "start_sync_conn": [],
        "effect_explosion": [],
        "effect_hit": [],
        "effect_remove_death": [],
    }
    for a in allocs:
        if a["cat"] in generated:
            generated[a["cat"]].append(
                {"id": a["before"], "phase": a["phase"], "role": a["role"], "seq": a["seq"]}
            )

    wire_parsed = []
    wire_seen_ids = defaultdict(list)
    for wf in wire:
        p = parse_wire_frame(wf["raw"])
        rec = {
            "seq": wf["seq"],
            "t_ms": wf["t_ms"],
            "role": wf["role"],
            "phase": wf["phase"],
            "dir": wf["dir"],
            "fd": wf["fd"],
            **p,
        }
        wire_parsed.append(rec)
        ev = p.get("event_type")
        if wf["dir"] == "tx" and wf["role"].startswith("server#"):
            if ev == "PlayerInfo":
                wire_seen_ids["tx_player"].append(p["player_id"])
            elif ev == "SoldierInfo":
                wire_seen_ids["tx_soldier"].append(p["soldier_id"])
            elif ev == "TargetInfo":
                wire_seen_ids["tx_target"].append(p["target_id"])
            elif ev == "EffectInfo":
                wire_seen_ids["tx_effect"].append(p["effect_id"])
            elif ev == "NewConnection":
                wire_seen_ids["tx_new_conn"].append(p["connection_id"])
        elif wf["dir"] == "rx" and wf["role"] == "main":
            if ev == "PlayerInfo":
                wire_seen_ids["rx_player"].append(p["player_id"])
            elif ev == "SoldierInfo":
                wire_seen_ids["rx_soldier"].append(p["soldier_id"])
            elif ev == "TargetInfo":
                wire_seen_ids["rx_target"].append(p["target_id"])
            elif ev == "EffectInfo":
                wire_seen_ids["rx_effect"].append(p["effect_id"])
            elif ev == "NewConnection":
                wire_seen_ids["rx_new_conn"].append(p["connection_id"])

    # Compute unbroadcast effects (allocated on server, never transmitted over TCP).
    tx_eff_set = set(wire_seen_ids["tx_effect"])
    rx_eff_set = set(wire_seen_ids["rx_effect"])
    unbroadcast_effects = []
    for cat in ("effect_explosion", "effect_hit", "effect_remove_death"):
        for item in generated[cat]:
            if item["id"] not in tx_eff_set or item["id"] not in rx_eff_set:
                unbroadcast_effects.append(
                    {
                        "cat": cat,
                        "id": item["id"],
                        "phase": item["phase"],
                        "role": item["role"],
                        "in_tx": item["id"] in tx_eff_set,
                        "in_rx": item["id"] in rx_eff_set,
                    }
                )

    # Extract entity_removed callback order per server thread.
    er_order_by_server: dict[str, list[str]] = defaultdict(list)
    for ev in lifecycle:
        if ev["kind"] == "entity_removed_cb" and ev["role"].startswith("server#"):
            er_order_by_server[ev["role"]].append(ev["who"])

    # Detect cross-thread interleaving intervals (where server & main threads interleave IDs).
    interleavings = []
    for i in range(1, len(allocs)):
        prev, cur = allocs[i - 1], allocs[i]
        if prev["role"] != cur["role"]:
            interleavings.append(
                {
                    "at_seq": cur["seq"],
                    "phase": cur["phase"],
                    "from": f"{prev['role']}:{prev['cat']}({prev['before']})",
                    "to": f"{cur['role']}:{cur['cat']}({cur['before']})",
                }
            )

    # Group players/soldiers/targets by server instance (each room = one server#N).
    per_server = {}
    for a in allocs:
        role = a["role"]
        if not role.startswith("server#"):
            continue
        ent = per_server.setdefault(
            role,
            {
                "cats": Counter(),
                "players": [],
                "soldiers": [],
                "targets": [],
                "tcp_accept": [],
                "start_sync_conn": [],
                "effect_explosion": [],
                "effect_hit": [],
                "effect_remove_death": [],
                "entity_removed_cb_order": [],
            },
        )
        ent["cats"][a["cat"]] += 1
        if a["cat"] == "player":
            ent["players"].append(a["before"])
        elif a["cat"] == "soldier":
            ent["soldiers"].append(a["before"])
        elif a["cat"] == "target":
            ent["targets"].append(a["before"])
        elif a["cat"] in (
            "tcp_accept",
            "start_sync_conn",
            "effect_explosion",
            "effect_hit",
            "effect_remove_death",
        ):
            ent[a["cat"]].append(a["before"])
    for srv, ent in per_server.items():
        ent["cats"] = dict(ent["cats"])
        ent["entity_removed_cb_order"] = er_order_by_server.get(srv, [])[:16]

    # Backend and per-module subscription lifecycle inventory.
    backend_subs = [
        {"id": a["before"], "phase": a["phase"], **(a["detail"] or {})}
        for a in allocs
        if a["cat"] == "backend_sub"
    ]

    server_sub_events: dict[str, list[str | None]] = {}
    for srv in sorted(per_server.keys()):
        server_sub_events[srv] = [
            (a["detail"] or {}).get("event")
            for a in allocs
            if a["cat"] == "event_sub" and a["role"] == srv
        ]

    def extract_main_bracket_subs(enter_kind: str, leave_kind: str) -> list[list[str | None]]:
        enters = [ev["seq"] for ev in lifecycle if ev["kind"] == enter_kind and ev["role"] == "main"]
        leaves = [ev["seq"] for ev in lifecycle if ev["kind"] == leave_kind and ev["role"] == "main"]
        groups: list[list[str | None]] = []
        for en, lv in zip(enters, leaves):
            groups.append(
                [
                    (a["detail"] or {}).get("event")
                    for a in allocs
                    if a["cat"] == "event_sub" and a["role"] == "main" and en < a["seq"] < lv
                ]
            )
        return groups

    client_sub_events = extract_main_bracket_subs("client_new_enter", "client_new_leave")
    recorder_sub_events = extract_main_bracket_subs("recorder_new_enter", "recorder_new_leave")
    resub_events = extract_main_bracket_subs("resubscribe_enter", "resubscribe_leave")

    sub_lifecycle = {
        "backend_sub": len(backend_subs),
        "server_threads": len(per_server),
        "client_new": len(client_sub_events),
        "recorder_new": len(recorder_sub_events),
        "resubscribe": len(resub_events),
        "stop_client": sum(1 for ev in lifecycle if ev["kind"] == "stop_client_enter"),
        "stop_server": sum(1 for ev in lifecycle if ev["kind"] == "stop_server_enter"),
    }

    # Explicit cross-thread uncertainty interval for local tcp_accept vs 19 resubscribe forwarders.
    accept_resub_intervals = []
    for srv, ent in sorted(per_server.items()):
        srv_sub_ids = [a["before"] for a in allocs if a["cat"] == "event_sub" and a["role"] == srv]
        if srv_sub_ids and ent["tcp_accept"]:
            base = srv_sub_ids[0]
            first_accept = ent["tcp_accept"][0]
            lo = (base + 189) & 0xFFFFFFFF
            hi = (base + 208) & 0xFFFFFFFF
            off = (first_accept - base) & 0xFFFFFFFF
            accept_resub_intervals.append(
                {
                    "server": srv,
                    "room_base": base,
                    "interval": [lo, hi],
                    "actual_accept_id": first_accept,
                    "in_interval": 189 <= off <= 208,
                    "interleaved_before_resub_end": 189 <= off < 208,
                }
            )

    totals_by_cat = Counter(a["cat"] for a in allocs)
    global_conserved = (
        expected_total == len(allocs)
        and not missing_ids
        and not extra_ids
        and not dup_ids
        and all(k in CATEGORIES for k in totals_by_cat)
    )
    return {
        "initial_counter": initial_counter,
        "counter_final": counter_final,
        "total_allocs": len(allocs),
        "expected_total": expected_total,
        "phase_conservation_ok": all_phases_conserved,
        "conservation_ok": global_conserved and all_phases_conserved,
        "boundary_crossings": boundary_crossings,
        "missing_ids": missing_ids[:20],
        "extra_ids": extra_ids[:20],
        "dup_ids": dup_ids[:20],
        "totals_by_cat": dict(totals_by_cat),
        "backend_subs": backend_subs,
        "server_sub_events": server_sub_events,
        "client_sub_events": client_sub_events,
        "recorder_sub_events": recorder_sub_events,
        "resub_events": resub_events,
        "sub_lifecycle": sub_lifecycle,
        "accept_resub_intervals": accept_resub_intervals,
        "per_server": per_server,
        "mark_snapshots": mark_snapshots,
        "phases": phases_summary,
        "unbroadcast_effects": unbroadcast_effects,
        "interleavings": interleavings,
        "wire_summary": {
            "total_frames": len(wire_parsed),
            "first_tx_new_conn": wire_seen_ids["tx_new_conn"][0] if wire_seen_ids["tx_new_conn"] else None,
            "first_rx_new_conn": wire_seen_ids["rx_new_conn"][0] if wire_seen_ids["rx_new_conn"] else None,
            "first_tx_player": wire_seen_ids["tx_player"][0] if wire_seen_ids["tx_player"] else None,
            "first_rx_player": wire_seen_ids["rx_player"][0] if wire_seen_ids["rx_player"] else None,
            "first_tx_soldier": wire_seen_ids["tx_soldier"][0] if wire_seen_ids["tx_soldier"] else None,
            "first_rx_soldier": wire_seen_ids["rx_soldier"][0] if wire_seen_ids["rx_soldier"] else None,
            "first_tx_target": wire_seen_ids["tx_target"][0] if wire_seen_ids["tx_target"] else None,
            "first_rx_target": wire_seen_ids["rx_target"][0] if wire_seen_ids["rx_target"] else None,
            "first_tx_effect": wire_seen_ids["tx_effect"][0] if wire_seen_ids["tx_effect"] else None,
            "first_rx_effect": wire_seen_ids["rx_effect"][0] if wire_seen_ids["rx_effect"] else None,
        },
    }


def read_replays_in_home(home_dir: Path) -> list[dict]:
    """Read saved gzip replay files from isolated XDG_DATA_HOME/godot/app_userdata/.../replays/."""
    found = []
    for gz in sorted(home_dir.rglob("replays/*")):
        if not gz.is_file():
            continue
        events = []
        try:
            with gzip.open(gz, "rt", encoding="utf-8", errors="replace") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except Exception:
                        continue
                    ev = row.get("event")
                    if isinstance(ev, dict) and len(ev) == 1:
                        k, v = next(iter(ev.items()))
                        events.append({"tick": row.get("tick"), "type": k, "payload": v})
        except Exception:
            continue
        players = []
        soldiers = []
        targets = []
        effects = []
        seen_p, seen_s, seen_t, seen_e = set(), set(), set(), set()
        for e in events:
            p = e["payload"]
            if not isinstance(p, dict):
                continue
            if e["type"] == "PlayerInfo" and p["player_id"] not in seen_p:
                seen_p.add(p["player_id"])
                players.append(p["player_id"])
            elif e["type"] == "SoldierInfo" and p["soldier_id"] not in seen_s:
                seen_s.add(p["soldier_id"])
                soldiers.append(p["soldier_id"])
            elif e["type"] == "TargetInfo" and p["target_id"] not in seen_t:
                seen_t.add(p["target_id"])
                targets.append(p["target_id"])
            elif e["type"] == "EffectInfo" and p["effect_id"] not in seen_e:
                seen_e.add(p["effect_id"])
                effects.append({"id": p["effect_id"], "type": p.get("effect_type")})
        found.append(
            {
                "file": gz.name,
                "sha256": sha256_file(gz),
                "num_events": len(events),
                "players": players,
                "soldiers": soldiers,
                "targets": targets,
                "effects": effects,
            }
        )
    return found


def compare_summaries(orig: dict, reb: dict) -> dict:
    """Compare two single-process analyzed runs and identify the first divergence."""
    oa = orig.get("analysis") or {}
    ra = reb.get("analysis") or {}
    diffs = []

    # 1. Backend subscriptions at startup (id, caller, event)
    ob = [(b["id"], b.get("caller"), b.get("event")) for b in oa.get("backend_subs", [])]
    rb = [(b["id"], b.get("caller"), b.get("event")) for b in ra.get("backend_subs", [])]
    if ob != rb:
        if Counter((c, e) for _, c, e in ob) != Counter((c, e) for _, c, e in rb):
            diffs.append({"stage": "boot_backend_subs", "kind": "set_mismatch", "orig": ob, "rebuilt": rb})
        else:
            diffs.append({"stage": "boot_backend_subs", "kind": "order_only", "orig": ob, "rebuilt": rb})

    # 2. Exact subscription event sequences (88 server, 69 client, 32 recorder, 19 resubscribe multiset)
    if oa.get("sub_lifecycle") != ra.get("sub_lifecycle"):
        diffs.append(
            {"stage": "sub_lifecycle", "kind": "count_mismatch", "orig": oa.get("sub_lifecycle"), "rebuilt": ra.get("sub_lifecycle")}
        )
    if oa.get("client_sub_events") != ra.get("client_sub_events"):
        diffs.append(
            {
                "stage": "client_sub_events",
                "kind": "sequence_mismatch",
                "orig_lens": [len(x) for x in oa.get("client_sub_events", [])],
                "rebuilt_lens": [len(x) for x in ra.get("client_sub_events", [])],
            }
        )
    if oa.get("recorder_sub_events") != ra.get("recorder_sub_events"):
        diffs.append(
            {
                "stage": "recorder_sub_events",
                "kind": "sequence_mismatch",
                "orig_lens": [len(x) for x in oa.get("recorder_sub_events", [])],
                "rebuilt_lens": [len(x) for x in ra.get("recorder_sub_events", [])],
            }
        )
    o_resub = [Counter(x) for x in oa.get("resub_events", [])]
    r_resub = [Counter(x) for x in ra.get("resub_events", [])]
    if o_resub != r_resub:
        diffs.append({"stage": "resub_events", "kind": "multiset_mismatch", "orig": o_resub, "rebuilt": r_resub})

    # 3. Per-server subscription sequences, category counts, and entity IDs
    o_srvs = sorted(oa.get("per_server", {}).keys())
    r_srvs = sorted(ra.get("per_server", {}).keys())
    if o_srvs != r_srvs:
        diffs.append({"stage": "servers", "kind": "server_count_mismatch", "orig": o_srvs, "rebuilt": r_srvs})
    for srv in sorted(set(o_srvs) & set(r_srvs)):
        osrv = oa["per_server"][srv]
        rsrv = ra["per_server"][srv]
        if oa.get("server_sub_events", {}).get(srv) != ra.get("server_sub_events", {}).get(srv):
            diffs.append({"stage": srv, "kind": "server_sub_sequence_mismatch"})
        for k in (
            "event_sub",
            "tcp_accept",
            "player",
            "soldier",
            "target",
            "start_sync_conn",
            "effect_explosion",
            "effect_hit",
            "effect_remove_death",
        ):
            ov = osrv["cats"].get(k, 0)
            rv = rsrv["cats"].get(k, 0)
            if ov != rv:
                diffs.append({"stage": srv, "kind": f"cat_count:{k}", "orig": ov, "rebuilt": rv})
        if osrv["players"] != rsrv["players"]:
            diffs.append({"stage": srv, "kind": "player_ids", "orig": osrv["players"], "rebuilt": rsrv["players"]})
        if osrv["soldiers"] != rsrv["soldiers"]:
            diffs.append({"stage": srv, "kind": "soldier_ids", "orig": osrv["soldiers"], "rebuilt": rsrv["soldiers"]})
        if osrv["targets"] != rsrv["targets"]:
            diffs.append({"stage": srv, "kind": "target_ids", "orig": osrv["targets"], "rebuilt": rsrv["targets"]})

    # 4. Per-phase total and delta comparison
    o_ph = {p["phase"]: p for p in oa.get("phases", [])}
    r_ph = {p["phase"]: p for p in ra.get("phases", [])}
    all_ph = list(dict.fromkeys([*o_ph.keys(), *r_ph.keys()]))
    phase_diffs = []
    for ph in all_ph:
        oc = o_ph.get(ph, {}).get("cats", {})
        rc = r_ph.get(ph, {}).get("cats", {})
        if oc != rc:
            phase_diffs.append({"phase": ph, "orig": oc, "rebuilt": rc})

    if oa.get("counter_final") != ra.get("counter_final"):
        diffs.append({"stage": "counter_final", "kind": "final_mismatch", "orig": oa.get("counter_final"), "rebuilt": ra.get("counter_final")})

    # Record harmless cross-thread accept/resub interleaving differences separately.
    accept_interleaving_notes = []
    for srv in sorted(set(o_srvs) & set(r_srvs)):
        oa_acc = oa["per_server"][srv]["tcp_accept"]
        ra_acc = ra["per_server"][srv]["tcp_accept"]
        if oa_acc != ra_acc:
            accept_interleaving_notes.append({"server": srv, "orig_accept": oa_acc, "rebuilt_accept": ra_acc})

    return {
        "first_diff": diffs[0] if diffs else (phase_diffs[0] if phase_diffs else None),
        "structural_diffs": diffs,
        "phase_diffs": phase_diffs,
        "accept_interleaving_notes": accept_interleaving_notes,
        "orig_conservation_ok": oa.get("conservation_ok"),
        "rebuilt_conservation_ok": ra.get("conservation_ok"),
        "orig_final": oa.get("counter_final"),
        "rebuilt_final": ra.get("counter_final"),
    }


def print_summary(label: str, res: dict) -> None:
    print(f"\n=== {label} ({res['meta']['target']} / {res['driver_cfg']['scenario']}) ===")
    if not res["instrumented"]:
        print(f"  uninstrumented rc={res['returncode']} elapsed={res['elapsed_s']}s replays={len(res['replays'])}")
        for rp in res["replays"]:
            print(f"    replay {rp['file']}: players={rp['players']} soldiers={rp['soldiers']} targets={rp['targets']} effects={rp['effects']}")
        return
    a = res.get("analysis")
    if not a:
        print(f"  NO TRACE! saw_done={res['saw_done']} errs={res['script_errors']}")
        print(res["stdout"][-1200:])
        return
    print(
        f"  saw_done={res['saw_done']} elapsed={res['elapsed_s']}s "
        f"counter_final={a['counter_final']} allocs={a['total_allocs']} "
        f"conservation_ok={a['conservation_ok']} errs={len(res['script_errors'])}"
    )
    print(f"  totals_by_cat: {a['totals_by_cat']}")
    print(f"  backend_subs ({len(a['backend_subs'])}): " +
          ", ".join(f"{b['id']}:{b.get('caller')}:{b.get('event')}" for b in a["backend_subs"][:6]) + " ...")
    for srv, ent in sorted(a["per_server"].items()):
        print(
            f"  {srv}: players={ent['players']} soldiers={ent['soldiers']} targets={ent['targets']} "
            f"accept={ent['tcp_accept']} sync={ent['start_sync_conn']} "
            f"expl={ent['effect_explosion']} hit={ent['effect_hit']} rm_death={ent['effect_remove_death']} "
            f"er_cb={ent['entity_removed_cb_order'][:4]}"
        )
    if a["unbroadcast_effects"]:
        print(f"  unbroadcast_effects ({len(a['unbroadcast_effects'])}): {a['unbroadcast_effects']}")
    print(f"  wire_summary: {a['wire_summary']}")
    print(f"  replays saved: {len(res['replays'])}")
    for rp in res["replays"]:
        print(f"    replay {rp['file']}: players={rp['players']} soldiers={rp['soldiers']} targets={rp['targets']} effects={rp['effects']}")
    if res["script_errors"]:
        print(f"  script_errors: {res['script_errors']}")


def sanitize_ledger_row(group: str, run_id: str, round_idx: int, target: str, role: str, res: dict) -> dict:
    a = res.get("analysis") or {}
    cfg = {
        k: v
        for k, v in res.get("driver_cfg", {}).items()
        if k not in ("write_ip_file", "read_ip_file")
    }
    client_rm_death = []
    if res.get("trace"):
        client_rm_death = [
            x["before"]
            for x in res["trace"]["allocs"]
            if x["cat"] == "effect_remove_death" and x["role"] == "main"
        ]
    per_srv_compact = {}
    for srv, ent in sorted((a.get("per_server") or {}).items()):
        per_srv_compact[srv] = {
            "event_sub": ent["cats"].get("event_sub", 0),
            "accept": ent["tcp_accept"],
            "players": ent["players"],
            "soldiers": ent["soldiers"],
            "targets": ent["targets"],
            "sync": ent["start_sync_conn"],
            "expl": ent["effect_explosion"],
            "hit": ent["effect_hit"],
            "rm_death": ent["effect_remove_death"],
            "er_cb": ent["entity_removed_cb_order"][:4],
        }
    replays_compact = [
        {
            "num_events": rp["num_events"],
            "players": rp["players"],
            "soldiers": rp["soldiers"],
            "targets": rp["targets"],
            "effects": rp["effects"],
        }
        for rp in res.get("replays", [])
    ]
    return {
        "group": group,
        "run_id": run_id,
        "round": round_idx,
        "target": target,
        "proc_role": role,
        "instrumented": res.get("instrumented", False),
        "pin_hash": res.get("pin_hash", ""),
        "pin_chacha": res.get("pin_chacha", ""),
        "seed_campaign_save": res.get("seed_campaign_save"),
        "config": cfg,
        "hashes": res.get("meta", {}).get("hashes", {}),
        "saw_done": res.get("saw_done", res.get("returncode") == 0),
        "conservation_ok": a.get("conservation_ok") if res.get("instrumented") else None,
        "phase_conservation_ok": a.get("phase_conservation_ok") if res.get("instrumented") else None,
        "counter_final": a.get("counter_final") if res.get("instrumented") else None,
        "total_allocs": a.get("total_allocs") if res.get("instrumented") else None,
        "totals_by_cat": a.get("totals_by_cat") if res.get("instrumented") else None,
        "backend_sub_count": len(a.get("backend_subs", [])) if res.get("instrumented") else None,
        "sub_lifecycle": a.get("sub_lifecycle") if res.get("instrumented") else None,
        "per_server": per_srv_compact if res.get("instrumented") else None,
        "client_rm_death": client_rm_death if res.get("instrumented") else None,
        "unbroadcast_effects": len(a.get("unbroadcast_effects", [])) if res.get("instrumented") else None,
        "wire_summary": a.get("wire_summary") if res.get("instrumented") else None,
        "replays": replays_compact,
    }


def check_ledger_file(path: Path) -> None:
    if not path.is_file():
        raise SystemExit(f"Missing ledger: {path}")
    text = path.read_text(encoding="utf-8")
    for forbidden in ("/home/", ".agent-work", "CG"):
        assert forbidden not in text, f"Forbidden string {forbidden!r} leaked into ledger!"
    rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    assert len(rows) >= 68, f"Expected full matrix rows (>=68), got {len(rows)}"

    by_group: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_group[r["group"]].append(r)
        assert r["saw_done"] is True, f"Incomplete run: {r['run_id']}"
        if r["instrumented"]:
            assert r["conservation_ok"] is True, f"Conservation failed: {r['run_id']}"
            assert r["phase_conservation_ok"] is True, f"Per-phase conservation failed: {r['run_id']}"
            assert r["backend_sub_count"] == 19, f"Expected 19 backend subs: {r['run_id']}"
            tot = r["totals_by_cat"]
            assert sum(tot.values()) == r["total_allocs"] == r["counter_final"] - 1
            assert set(tot.keys()) <= set(CATEGORIES)
            ws = r["wire_summary"]
            assert "first_rx_target" in ws and "first_rx_effect" in ws, f"Missing rx target/effect in wire_summary: {r['run_id']}"

    for r in by_group["G1_restart_proc"]:
        s1 = r["per_server"]["server#1"]
        assert s1["event_sub"] == 88
        assert s1["players"] == [229, 232]
        assert s1["soldiers"] == [230, 231, 233, 234]
        assert s1["sync"] == [235]

    for r in by_group["G2_same_room_rematch"]:
        assert list(r["per_server"].keys()) == ["server#1"]
        assert r["totals_by_cat"]["event_sub"] == 208
        assert r["per_server"]["server#1"]["players"] == [229, 232]
        assert len(r["per_server"]["server#1"]["sync"]) == 3
        assert len(r["replays"]) == 3

    skip_rows = by_group["G2b_same_room_skip"]
    assert {r["target"] for r in skip_rows} == {"original", "rebuilt"}
    for r in skip_rows:
        assert list(r["per_server"].keys()) == ["server#1"]
        assert r["totals_by_cat"]["event_sub"] == 208
        assert r["per_server"]["server#1"]["sync"] == [235, 236, 237]
        assert r["per_server"]["server#1"]["expl"] == []

    roster_rows = by_group["G2b_same_room_roster_edit"]
    assert {r["target"] for r in roster_rows} == {"original", "rebuilt"}
    for r in roster_rows:
        s1 = r["per_server"]["server#1"]
        assert s1["players"] == [229, 232, 236]
        assert s1["soldiers"] == [230, 231, 233, 234, 235, 237, 238]
        assert s1["sync"] == [239]
        assert s1["expl"] == []

    for r in by_group["G4a_pin_seedA_0shot_450"]:
        assert r["per_server"]["server#1"]["rm_death"] == [236, 237, 238, 239]
        assert r["per_server"]["server#2"]["soldiers"] == [450, 451, 453, 454]

    for r in by_group["G4b_pin_seedC_0shot_446"]:
        assert r["per_server"]["server#1"]["rm_death"] == []
        assert r["per_server"]["server#2"]["soldiers"] == [446, 447, 449, 450]

    for r in by_group["G4c_pin_seedB_0shot_450"]:
        assert r["per_server"]["server#1"]["rm_death"] == [236, 237, 238, 239]
        assert r["per_server"]["server#2"]["soldiers"] == [450, 451, 453, 454]

    bot1_rows = by_group["G4c_pin_seedB_1shot_451"]
    assert {r["target"] for r in bot1_rows} == {"original", "rebuilt"}
    for r in bot1_rows:
        s1 = r["per_server"]["server#1"]
        assert len(s1["expl"]) == 1
        assert len(s1["expl"]) + len(s1["hit"]) + len(s1["rm_death"]) == 5
        assert r["per_server"]["server#2"]["soldiers"] == [451, 452, 454, 455]

    paired_1t = by_group["G4c_paired_1turn_exit"]
    assert {r["target"] for r in paired_1t} == {"original", "rebuilt"}
    for r in paired_1t:
        assert r["counter_final"] == 460
        assert r["per_server"]["server#2"]["soldiers"] == [452, 453, 455, 456]

    for r in by_group["G4d_ablation_exit_setup"]:
        assert r["totals_by_cat"].get("effect_remove_death", 0) == 0
        assert r["counter_final"] == 665

    for r in by_group["G5_campaign_consecutive"]:
        assert r["wire_summary"]["first_tx_target"] == r["wire_summary"]["first_rx_target"] == 232
        assert r["wire_summary"]["first_tx_effect"] == r["wire_summary"]["first_rx_effect"] == 234

    for r in by_group["G6_replay_playback"]:
        assert r["totals_by_cat"] == {"backend_sub": 19, "event_sub": 264}
        assert r["counter_final"] == 284

    remotes = [r for r in by_group["G7_two_process_remote"] if r["proc_role"] == "remote"]
    assert len(remotes) >= 4
    for r in remotes:
        assert r["totals_by_cat"] == {"backend_sub": 19, "event_sub": 120}
        assert r["counter_final"] == 140

    uninst_mid = by_group["G8_uninstrumented_midmatch"]
    assert len(uninst_mid) >= 4
    for r in uninst_mid:
        assert len(r["replays"]) == 3
        assert r["replays"][0]["players"] == [229, 232]
        assert r["replays"][0]["soldiers"] == [230, 231, 233, 234]
        assert r["replays"][1]["soldiers"] in ([446, 447, 449, 450], [450, 451, 453, 454])

    print(
        f"id_lifetime_ledger.jsonl OK: {len(rows)} rows across {len(by_group)} groups, "
        f"sha256={sha256_file(path)}"
    )
