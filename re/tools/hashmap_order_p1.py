"""Check one local room capture, independently of the other process's schedule."""
from __future__ import annotations

from heapq import merge
from itertools import repeat
from struct import unpack

from id_lifetime_analysis import require


# MID requests two rooms with a bot and the default two soldiers. The driver
# marks each button *after* pressing it, so a new server can already be running.
_STEPS = ("lan_lobby", "create_game_pressed", "setup_joined", "bot_added",
          "start_pressed", "play_active", "before_exit", "exited_to_lobby")
_MARKS = ["boot_ready", *(f"m{i}_{step}" for i in (1, 2) for step in _STEPS), "scenario_done"]


SKIP_MARKS = [
    "boot_ready", "lan_lobby", "create_game_pressed", "m1_setup_joined",
    "m1_bot_added", "m1_start_pressed", "m1_play_active", "m2_skip_vote_sent",
    "m2_after_skip", "m3_skip_vote_sent", "m3_after_skip", "final_exited_to_lobby",
    "scenario_done",
]


def _events(trace):
    # Each array is already ordered. Sorting a corrupt array here would hide
    # adjacent swaps. All four arrays draw from the same sequence counter.
    streams = []
    for key in ("lifecycle", "map_inits", "entropy", "wire_frames"):
        rows = trace.get(key)
        require(isinstance(rows, list), f"missing {key}")
        streams.append(zip((row["seq"] for row in rows), repeat(key), rows))
    for expected, (seq, key, row) in enumerate(merge(*streams, key=lambda item: item[0])):
        require(type(seq) is int and seq == expected, f"missing or reordered event at {expected}")
        yield key, row


def _scope(row, entries):
    value = row.get("scope")
    require(isinstance(value, dict) and value.get("kind") in entries
            and all(type(value.get(k)) is int and 0 <= value[k] < 2**32 for k in ("call", "entry", "rva"))
            and value["entry"] == entries[value["kind"]] and value["call"] > 0, "invalid call context")
    return value


def check_room_capture(trace, stdout_marks, entries, *, name, pin_hash):
    """Reject incomplete observations without equating phase cuts or RVAs between builds."""
    require(name in ("p1_mid", "p4_same_room_skip"), "unknown room scenario")
    skip = name == "p4_same_room_skip"
    rooms, expected = (1, SKIP_MARKS) if skip else (2, _MARKS)
    require(stdout_marks == expected, f"incomplete {name} stdout markers")
    require(isinstance(trace, dict), f"missing {name} capture")
    require(isinstance(pin_hash, str) and len(pin_hash) == 32, "invalid server seed")
    seed = bytes.fromhex(pin_hash)
    require(len(seed) == 16, "invalid server seed")
    seed_words = tuple(map(str, unpack("<QQ", seed)))
    marks = [e for e in trace.get("lifecycle", []) if e.get("kind") == "phase_mark"]
    require([e.get("tag") for e in marks] == expected, f"incomplete {name} trace markers")
    main = marks[0]["tid"]
    servers = {e["tid"] for e in trace["lifecycle"] if e.get("kind") == "server_enter"}
    phase = "pre_dlopen"
    owners, active = {}, {}
    for key, row in _events(trace):
        kind = row.get("kind") if key == "lifecycle" else None
        tid, role = row["tid"], row["role"]
        require(phase != "scenario_done", "event after scenario_done")
        if kind == "phase_mark":
            require(tid == main and role == "main", "non-main marker")
            phase = row["tag"]
        require(row["phase"] == phase, f"stale phase at {row['seq']}")
        if key == "map_inits":
            require(type(row["delta"]) is int and row["delta"] > 0
                    and ("frames" not in row or row["delta"] == 1), "invalid map increment")
        if kind == "server_enter":
            room = len(owners) + 1
            prefix = "" if skip else f"m{room}_"
            require(room <= rooms and tid != main and tid not in owners and role == f"server#{room}"
                    and phase in (prefix + "lan_lobby", prefix + "create_game_pressed"),
                    "unexpected server entry")
            owners[tid] = role
            active[tid] = dict(calls=0, stack=[], seeded=False, maps=0)
            continue
        if tid not in servers and not role.startswith("server#"):
            require(kind in (None, "phase_mark"), "unowned server callback")
            if key == "map_inits":
                expected_role = "main" if tid == main else f"tid:{tid}"
                require(role == expected_role and row.get("scope") is None, "unexpected map owner")
            continue
        require(tid in active and role == owners[tid], "server event outside its lifetime")
        state = active[tid]
        stack = state["stack"]
        if kind == "server_leave":
            require(not stack and state["maps"], "incomplete server lifetime")
            require(not entries or state["calls"], "no server call context")
            del active[tid]
        elif kind in ("p1_enter", "p1_leave"):
            require(entries is not None, "unexpected p1 call")
            scope = _scope(row, entries)
            if kind == "p1_enter":
                state["calls"] += 1
                require(scope["call"] == state["calls"], "nonconsecutive server calls")
                stack.append(scope)
            else:
                require(stack and scope == stack[-1], "unbalanced server call")
                stack.pop()
        elif key == "entropy" and row["kind"] == "hash16":
            require(not state["seeded"] and row.get("pinned") is True, "unexpected server seed")
            require((row.get("k0"), row.get("k1")) == seed_words, "wrong server seed words")
            state["seeded"] = True
        elif key == "map_inits":
            require(state["seeded"], "map before server seed")
            if entries:
                require("scope" in row, "missing map context")
                scope = _scope(row, entries) if row["scope"] is not None else None
                require(scope == (stack[-1] if stack else None), "map outside recorded call")
            state["maps"] += 1
        else:
            require(key in ("wire_frames", "entropy"), "unknown server event")
    require(len(owners) == rooms and not active, "missing server entry or exit")
