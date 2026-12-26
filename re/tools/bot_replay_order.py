"""Compare the two case-4 saves with their own wire input and with each other."""

from collections import Counter
import gzip
import hashlib
import json
from itertools import groupby

from id_lifetime_analysis import require, u32


def digest(events) -> str:
    data = json.dumps(events, separators=(",", ":"), sort_keys=True, allow_nan=False).encode()
    return hashlib.sha256(data).hexdigest()


def typed_wire(frames, room):
    """Parse the raw numeric tokens once with the reference serde visitor, before comparing saves."""
    from replay_reader_oracle import Reader

    require(__debug__, "the reader oracle needs assertions")
    lines = []
    for f in frames:
        if (
            f["dir"] == "tx"
            and f["role"] == f"server#{room}"
            and "TickReply" not in json.loads(f["raw"])
        ):
            lines.append('{"event":' + f["raw"] + ',"tick":0}\n')
    text, _ = Reader().through("case4", gzip.compress("".join(lines).encode(), mtime=0))
    events = [json.loads(line)["event"] for line in text.splitlines()]
    require(bool(events) and len(events) == len(lines), "wire event skipped by the reference reader")
    return events


def ash_pairs(rows):
    """Locate only the second half of each repeated, contiguous, same-tick pair."""

    def ash(index):
        return rows[index]["event"].get("EntityEffectInfo", {}).get("effect_type") == "AshEffect"

    result = {}
    for match, indices in groupby(range(len(rows)), key=ash):
        if not match:
            continue
        part = list(indices)
        if len(part) != 4:
            continue
        a, b, c, d = part
        ids = [u32(rows[i]["event"]["EntityEffectInfo"]["entity_id"]) for i in part]
        require(len({u32(rows[i]["tick"]) for i in part}) == 1, "Ash quartet spans ticks")
        require(
            ids[0] != ids[1] and {digest(rows[i]) for i in (a, b)} == {digest(rows[i]) for i in (c, d)},
            "different repeated Ash pair",
        )
        result[c] = ids
    require(len(result) == 2, "expected two repeated Ash pairs")
    return result


def projected_wire(events):
    """The opening, resynchronization and optional final shot in this experiment only."""
    require(events and "NewConnection" in events[0], "missing connection")
    expected = [{"GameStateInfo": {"game_state": "Connecting"}}]
    due = {}
    confirmed = []
    for event in events[1:]:
        ((key, v),) = event.items()
        if key in ("RankInfo", "BotAdded"):
            continue
        if key == "LifeQueuedDeath":
            entity = u32(v["entity_id"])
            require(entity not in due, "duplicate scheduled death")
            due[entity] = u32(v["tick"])
            continue
        if key == "LifeInfo" and v["alive"] is False:
            confirmed.append(u32(v["entity_id"]))
        if key == "EndOfTurnInfo":
            require(v["time_mode"] == "Timer3m", "unexpected input timer mode")
            event = {key: dict(v, time_mode="Timer1m")}
        expected.append(event)
    require(confirmed == list(due), "expected one confirmation per scheduled death")
    if due:
        if expected[-1] == {"GameStateInfo": {"game_state": "Setup"}}:
            expected.pop()
        require(
            expected[-1] == {"GameStateInfo": {"game_state": "EndingGame"}}, "wrong recording boundary"
        )
    return expected, due


def relative(event, active):
    """Cross-process comparison only. Each raw value has already been checked against its own wire."""
    ((tag, data),) = event.items()
    v = dict(data)
    skip = {"NameInfo": "name", "GameNameInfo": "game_name", "EndOfTurnInfo": "end_of_turn_tick"}
    if tag in skip:
        del v[skip[tag]]
    if "connection_id" in v:
        v["connection_id"] = "local"
    if tag in ("FunctionActive", "EffectInfo"):
        v["active_tick" if tag == "FunctionActive" else "start_tick"] -= active
    return [tag, v]


def project(rows, wire):
    expected, due = projected_wire(wire)
    pairs = ash_pairs(rows)
    local = {i + j for i in pairs for j in (0, 1)}
    matched, kept, extra = [], [], []
    deaths = Counter()
    for i, row in enumerate(rows):
        require(set(row) == {"event", "tick"}, "unexpected replay fields")
        tick = u32(row["tick"])
        event = row["event"]
        ((tag, v),) = event.items()
        if tag == "LifeInfo" and v["alive"] is False:
            entity = u32(v["entity_id"])
            require(set(v) == {"alive", "entity_id"} and entity in due, "unexpected recorded death")
            deaths[entity] += 1
            if deaths[entity] > 1:
                require(
                    deaths[entity] == 2 and tick >= due[entity], "early or repeated extra confirmation"
                )
                extra.append((i, entity, tick))
                continue
            require(tick == due[entity], "wrong first death tick")
        if i not in local:
            if len(matched) >= len(expected) or digest(expected[len(matched)]) != digest(event):
                raise ValueError(f"save row {i} ({tag}) differs from projected wire row {len(matched)}")
            matched.append(event)
        kept.append((i, event))
    require(len(matched) == len(expected), "truncated recording")
    ticks = [v["FunctionActive"]["active_tick"] for v in matched if "FunctionActive" in v]
    require(len(ticks) == int(bool(due)), "unexpected activation count")
    active = ticks[0] if ticks else None
    ordered, grouped = [], []
    for i, e in kept:
        entry = relative(e, active)
        ordered.append(entry)
        # The two later rows are individually validated above. Compare them as a pair here only.
        grouped.append(relative(rows[i - 2]["event"], active) if i in local else entry)
    return dict(
        count=len(rows), extra=extra, pairs=pairs, ordered=digest(ordered), grouped=digest(grouped)
    )


def compare_rooms(sessions):
    """First preserve the observed ordering, then test the narrower same-pair equivalence."""
    require(
        len(sessions) == 4 and all(len(s) == 2 for s in sessions), "expected four double-room sessions"
    )
    for room, values in enumerate(zip(*sessions, strict=True), 1):
        orders = [r["ordered"] for r in values]
        print(
            "room",
            room,
            "ordered variants",
            len(set(orders)),
            "ordered differences (setup, popup)",
            [a != b for a, b in zip(orders[:2], orders[2:], strict=True)],
            "extra deaths (original setup/popup, rebuild setup/popup)",
            [len(r["extra"]) for r in values],
            "Ash",
            [list(r["pairs"].values()) for r in values],
            "grouped digest",
            values[0]["grouped"],
            flush=True,
        )
        require(
            len({r["grouped"] for r in values}) == 1,
            f"room {room}: difference beyond verified Ash pairs",
        )
