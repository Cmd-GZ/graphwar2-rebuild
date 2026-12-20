"""Offline trace analysis, wire parsing, comparison, and ledger checks for id_lifetime_probe.py."""
from __future__ import annotations

from bisect import bisect_left
from collections import Counter, defaultdict
from itertools import zip_longest
import gzip
import hashlib
import json
from pathlib import Path


def require(valid: bool, explanation: str) -> None:
    if not valid:
        raise ValueError(explanation)


def u32(value) -> int:
    require(type(value) is int and 0 <= value <= 0xffffffff, f"expected u32, got {value!r}")
    return value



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
    counter_final = u32(trace["counter_final"])
    attach = [e for e in lifecycle if e["kind"] == "dlopen_attach"]
    require(len(attach) == 1, "Expected exactly one library attachment")
    initial_counter = u32(attach[0]["initial_counter"])
    # A trace spans less than one complete u32 cycle. Bound work by actual
    # observations even if a malformed final counter advertises billions of IDs.
    before_ids = [u32(a["before"]) for a in allocs]
    for a in allocs:
        require(u32(a["after"]) == (a["before"] + 1) & 0xffffffff, "invalid derived after ID")
    expected_total = (counter_final - initial_counter) & 0xffffffff
    alloc_by_off = {(a["before"] - initial_counter) & 0xffffffff: a for a in allocs}
    offsets = sorted(alloc_by_off)
    dup_ids = [k for k, c in Counter(before_ids).items() if c > 1]
    extra_ids = [alloc_by_off[k]["before"] for k in offsets if k >= expected_total]
    missing_ids = []
    prev = 0
    for k in [*offsets, expected_total]:
        stop = min(k, expected_total, prev + 20 - len(missing_ids))
        missing_ids.extend((initial_counter + i) & 0xffffffff for i in range(prev, stop))
        if k >= expected_total or len(missing_ids) == 20:
            break
        prev = k + 1

    # 2. Per-phase accounting with atomic-counter interval conservation (mod 2^32).
    mark_snapshots = []
    for ev in lifecycle:
        if ev["kind"] == "phase_mark":
            mark_snapshots.append({"seq": ev["seq"], "tag": ev["tag"], "counter": ev["counter"]})

    phase_intervals = []
    prev_tag = "pre_dlopen"
    prev_cnt = initial_counter
    for snap in mark_snapshots:
        cur_cnt = u32(snap["counter"])
        phase_intervals.append((prev_tag, prev_cnt, cur_cnt))
        prev_tag = snap["tag"]
        prev_cnt = cur_cnt
    phase_intervals.append((prev_tag, prev_cnt, counter_final))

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
        for off in offsets[bisect_left(offsets, start_off):bisect_left(offsets, end_off)]:
            a = alloc_by_off[off]
            in_interval += 1
            cats[a["cat"]] += 1
            roles[a["role"]] += 1
            if a["phase"] != ph:
                boundary_crossings.append(
                    {"id": a["before"], "interval_phase": ph, "tagged_phase": a["phase"], "role": a["role"]}
                )
        known_sum = sum(cats.get(c, 0) for c in CATEGORIES)
        unknown_cats = {k: v for k, v in cats.items() if k not in CATEGORIES}
        ph_ok = (start_off <= end_off <= expected_total and delta == in_interval == known_sum
                 and not unknown_cats and not dup_ids)
        if not ph_ok:
            all_phases_conserved = False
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

    # A hook's callback may run later than another thread's callback.
    # Sort by the atomic return value for the process-wide allocation order.
    allocs = sorted(allocs, key=lambda a: (a["before"] - initial_counter) & 0xffffffff)
    # Distinguish client-local IDs from server IDs in the observations.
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

    # Historical ledger field: an effect not observed at BOTH ends. Includes
    # main-thread local effects and incomplete observations at disconnect.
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
        ent["entity_removed_cb_order"] = er_order_by_server.get(srv, [])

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
        require(len(enters) == len(leaves), f"unbalanced {enter_kind}")
        last = -1
        for en, lv in zip(enters, leaves):
            require(last < en < lv, f"overlapping or reversed {enter_kind}")
            last = lv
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
        "allocation_order": [[a["before"], a["cat"], a["role"]] for a in allocs],
        "server_observations": server_observations(wire, per_server),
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
        with gzip.open(gz, "rt", encoding="utf-8") as f:
            for line in f:
                row = json.loads(line)
                ev = row["event"]
                require(isinstance(ev, dict) and len(ev) == 1, f"invalid replay event in {gz}")
                k, v = next(iter(ev.items()))
                events.append({"type": k, "payload": v})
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


def server_observations(frames: list[dict], servers: dict) -> dict:
    """Summarize the opening and ordered turn notifications, not a full wire comparison."""
    observed = {}
    for role in servers:
        obstacles, positions, turns = [], [], []
        for frame in frames:
            if frame["dir"] != "tx" or frame["role"] != role:
                continue
            obj = json.loads(frame["raw"])
            if "TurnInfo" in obj:
                v = obj["TurnInfo"]
                turns.append([v["player_id"], v["soldier_id"]])
            elif not turns and "AddObstacle" in obj:
                obstacles.append(obj["AddObstacle"])
            elif not turns and "PosInfo" in obj:
                v = obj["PosInfo"]
                positions.append([v["entity_id"], v["pos_x"], v["pos_y"], v["radius"]])
        canonical = json.dumps(obstacles, sort_keys=True, separators=(",", ":")).encode()
        observed[role] = dict(obstacles=len(obstacles), obstacle_sha256=hashlib.sha256(canonical).hexdigest(),
                              positions=positions, turns=turns)
    return observed


def compare_summaries(orig: dict, reb: dict) -> dict:
    """Compare measured fields in reporting order. No claim of causal order or whole-game parity."""
    oa, ra = (r.get("analysis") or {} for r in (orig, reb))
    diffs, phases, wire, inputs = [], [], [], []

    def compare(target, stage, left, right):
        if left == right:
            return
        if isinstance(left, list) and isinstance(right, list):
            for i, (x, y) in enumerate(zip_longest(left, right)):
                if x != y or i >= min(len(left), len(right)):
                    target.append(dict(stage=stage, index=i, orig=x, rebuilt=y))
                    return
        target.append(dict(stage=stage, orig=left, rebuilt=right))

    for key in ("driver_cfg", "seed_campaign_save", "pin_hash", "pin_chacha"):
        def value(run):
            if key == "driver_cfg":
                return public_config(run[key])
            return run.get(key)
        compare(inputs, key, value(orig), value(reb))
    for side, run, a in (("original", orig, oa), ("rebuilt", reb, ra)):
        if not (run.get("saw_done") and not run.get("script_errors")
                and a.get("conservation_ok") and a.get("phase_conservation_ok")):
            diffs.append(dict(stage="incomplete_or_nonconserving", target=side))
    if oa and ra:
        def backend(a):
            return [[b["id"], b.get("caller"), b.get("event")] for b in a["backend_subs"]]
        compare(diffs, "boot_backend_subs", backend(oa), backend(ra))
        for key in ("sub_lifecycle", "client_sub_events", "recorder_sub_events", "server_sub_events"):
            compare(diffs, key, oa[key], ra[key])
        # The backend forwards subscriptions in HashMap order.
        def resubs(a):
            return [dict(Counter(x)) for x in a["resub_events"]]
        compare(diffs, "resubscribe_multisets", resubs(oa), resubs(ra))
        for key in ("initial_counter", "totals_by_cat", "allocation_order", "counter_final"):
            compare(diffs, key, oa[key], ra[key])
        compare(diffs, "servers", sorted(oa["per_server"]), sorted(ra["per_server"]))
        for srv in sorted(oa["per_server"].keys() & ra["per_server"].keys()):
            osrv, rsrv = oa["per_server"][srv], ra["per_server"][srv]
            for key in sorted(osrv.keys() | rsrv.keys()):
                compare(diffs, f"{srv}/{key}", osrv.get(key), rsrv.get(key))
            for key in ("obstacles", "obstacle_sha256", "positions", "turns"):
                compare(wire, f"{srv}/{key}", oa["server_observations"][srv][key],
                        ra["server_observations"][srv][key])
        compare(phases, "phases", oa["phases"], ra["phases"])
        compare(phases, "boundaries", oa["boundary_crossings"], ra["boundary_crossings"])

    all_diffs = inputs + diffs + phases + wire
    return dict(first_diff=all_diffs[0] if all_diffs else None, input_diffs=inputs,
                structural_diffs=diffs, phase_diffs=phases, observed_wire_diffs=wire,
                orig_conservation_ok=oa.get("conservation_ok"), rebuilt_conservation_ok=ra.get("conservation_ok"))


def public_config(config: dict) -> dict:
    return {k: v for k, v in config.items() if k not in ("write_ip_file", "read_ip_file")}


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
        print(f"  effects not observed at both ends ({len(a['unbroadcast_effects'])}): {a['unbroadcast_effects']}")
    print(f"  wire_summary: {a['wire_summary']}")
    print(f"  replays saved: {len(res['replays'])}")
    for rp in res["replays"]:
        print(f"    replay {rp['file']}: players={rp['players']} soldiers={rp['soldiers']} targets={rp['targets']} effects={rp['effects']}")
    if res["script_errors"]:
        print(f"  script_errors: {res['script_errors']}")


def sanitize_ledger_row(group: str, run_id: str, round_idx: int, target: str, role: str, res: dict) -> dict:
    a = res.get("analysis") or {}
    cfg = public_config(res["driver_cfg"])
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
