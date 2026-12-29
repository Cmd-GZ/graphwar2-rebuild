#!/usr/bin/env python3
"""Census of delayed LifeInfo(false) rows in the frozen recordings.

Count original file order, not a sort by tick. Join scheduled targets by
position at calculation and score only complete, nonempty windows. Never use
a room name or a naked entity number as a cross-recording identity.
"""

import argparse
from collections import Counter, defaultdict
import gzip
from hashlib import sha256
import json
from pathlib import Path
import struct

import ballistic_residuals as br

FIX = Path(__file__).resolve().parents[1] / "fixtures"
AXES = tuple(br.AXES)
DEATHS = {"DeathEffect", "AshEffect", "SparkEffect"}
CALC = "CalculatingResults"
EXEC = "ExecutingResults"


def check(value, reason):
    if not value:
        raise ValueError(reason)


def snapshot(root, guard):
    paths = sorted(root.iterdir())
    check(all(p.is_file() and not p.is_symlink() for p in paths), "unexpected snapshot entry")
    names, data, entries = [], {}, []
    for path in paths:
        payload = path.read_bytes()
        names.append(path.name)
        entries.append(f"{sha256(payload).hexdigest()}  {path.name}")
        if path.name.isdecimal():
            data[path.name] = payload
    check(len(paths) == guard["count"] and len(data) == guard["replays"], "snapshot counts")
    check(entries == guard["files"], "snapshot bytes")
    for rows, key in [(names, "names_sha256"), (entries, "digest_sha256")]:
        check(sha256(("\n".join(rows) + "\n").encode()).hexdigest() == guard[key], key)
    return data


def axes(paths, reference):
    result = {}
    for label, records in br.verified_dumps(paths, reference):
        table = {}
        for row in records:
            if "error" in row:
                continue  # The exact axis includes file-level exclusions.
            key = row["file"], row["batch"]
            check(key not in table, "duplicate axis row")
            table[key] = row
        result[label] = table
    return result


def read(data):
    for line in gzip.decompress(data).splitlines(keepends=True):
        row = json.loads(line)
        ((kind, value),) = row["event"].items()
        if kind == "LifeInfo":
            check(type(value["alive"]) is bool and type(value["entity_id"]) is int, "life fields")
            # The only varying field of a late repeat must be tick.
            expected = {
                "event": {kind: {"entity_id": value["entity_id"], "alive": value["alive"]}},
                "tick": row["tick"],
            }
            check(
                line == (json.dumps(expected, separators=(",", ":")) + "\n").encode(),
                "noncanonical LifeInfo",
            )
        yield row["tick"], kind, value


def schedule(events, positions):
    by_position = defaultdict(list)
    for entity, xy in positions.items():
        by_position[xy].append(entity)
    due = {}
    for _, kind, value in events:
        if kind != "EffectInfo" or value["effect_type"] not in DEATHS:
            continue
        ids = by_position[struct.pack("<dd", value["pos_x"], value["pos_y"])]
        check(len(ids) == 1 and ids[0] not in due, "ambiguous or repeated death effect")
        due[ids[0]] = value["start_tick"]
    return due


def identity(events, out):
    """Check game-boundary witnesses and track the previous reported life state."""
    alive, early, renewed, seen = {}, Counter(), set(), set()
    state, started, clears, zero = "unset", False, 0, 0
    totals, before = out["corpus"], out["before"]
    for _, kind, item in events:
        if kind == "GameStateInfo":
            state = item["game_state"]
            started |= state == CALC
            check(not started or state not in {"Connecting", "Setup"}, "possible restart")
        elif kind == "ClearObstacles" or (kind == "TurnCountInfo" and item["turn_count"] == 0):
            check(not started, "map or turn counter reset")
            clears += kind == "ClearObstacles"
            zero += kind == "TurnCountInfo"
        elif kind == "EntityRemoved":
            alive.pop(item["entity_id"], None)
        elif kind == "LifeInfo":
            z = item["entity_id"]
            if item["alive"]:
                totals["life_true"] += 1
                if alive.get(z) is False:
                    check(not started and z in early, "unexpected revival")
                    renewed.add(z)
            elif not started:
                before[state] += 1
                before["seen_dead" if z in alive else "unseen"] += 1
                check(not alive.get(z), "early live-to-dead transition")
                early[z] += 1
            elif state == EXEC:
                expected_alive = z not in seen
                check(alive.get(z) is expected_alive, "unexpected preceding life state")
                check(z not in early or z in renewed, "unmarked reactivation")
                seen.add(z)
            else:
                raise ValueError("unexpected death outside execution")
            alive[z] = item["alive"]
    check(clears == zero <= 1 and (not started or zero == 1), "multiple or missing starts")
    totals.update(files=1, start_pairs=zero, with_calculation=int(started))
    before.update(
        files=int(bool(early)),
        keys=len(early),
        rows=sum(early.values()),
        reactivated=len(renewed),
        shared_ids=len(seen & early.keys()),
        shared_files=int(bool(seen & early.keys())),
    )
    out["before_frequency"].update(map(str, early.values()))
    return seen


def same_hole(a, b):
    def bits(data):
        return struct.pack("<ddd", data["pos_x"], data["pos_y"], data["radius"])

    return bits(a) == bits(b)


def pattern(lives, events, out):
    """Classify each pair once, including both entities of an ABAB run."""
    ticks = defaultdict(list)
    flags = set()
    for entity, indices in lives.items():
        check(len(indices) in (1, 2), "more than one repeat")
        for rank, index in enumerate(indices):
            ticks[events[index][0]].append((index, entity, "12"[rank]))
        if len(indices) == 1:
            continue
        a, b = indices
        lag = events[b][0] - events[a][0]
        check(lag >= 0, "repeat before first death")
        out["lag"][str(lag)] += 1
        flags.add("late" if lag else "same")
        if b == a + 1:
            continue
        check(b == a + 2, "multiple intervening events")
        _, kind, item = events[a + 1]
        out["intervening"][kind] += 1
        if kind == "LifeInfo":
            check(not item["alive"] and item["entity_id"] in lives, "intervening non-death")
            left, right = sorted([indices, lives[item["entity_id"]]])
            check(left == [left[0], left[0] + 2] and right == [left[0] + 1, left[0] + 3], "not ABAB")
            if a != left[0]:
                continue
            start, label = a, "ABAB"
        elif kind == "DestroyObstacle":
            same = [
                i
                for i in (a - 1, b + 1)
                if 0 <= i < len(events) and events[i][1] == kind and same_hole(events[i][2], item)
            ]
            check(len(same) == 1, "ambiguous hole pair")
            start, label = (a, "AHAH") if same[0] > b else (a - 1, "HAHA")
        else:
            raise ValueError("unexpected intervening event")
        offsets = [row[0] - events[a][0] for row in events[start : start + 4]]
        out["interleavings"][label + " " + ",".join(map(str, offsets))] += 1
    for group in ticks.values():
        names = {}
        word, ranks = "", ""
        for _, z, rank in sorted(group):
            word += names.setdefault(z, chr(65 + len(names)))
            ranks += rank
        out["tick_groups"][word + " " + ranks] += 1
    return flags


def reconcile(rows, tick, owners, due, lives, out):
    okay = rows[0]["content_ok"]
    many = set()
    for axis, row in zip(AXES, rows, strict=True):
        check(
            row["tick"] == tick and row["owners"] == owners and row["shots"] == len(owners),
            "wrong shot",
        )
        check(type(okay) is bool and row["content_ok"] is okay, "content axes disagree")
        queued = row["queued_deaths"]
        check(len(queued) == len(due) and dict(queued) == due, "wrong death schedule")
        check(
            set(row["killed"]) == due.keys() and row["obs_deaths"] == sorted(lives), "wrong hit IDs"
        )
        if not due:
            continue
        hits = Counter(row["killed"])
        repeated = {z for z in hits if hits[z] > 1}
        if axis == "batch_conv":
            many = repeated
        else:
            check(not repeated, "non-unique scheduled ID")
        out[axis].update(
            deaths_checked=1,
            deaths_ok=int(sorted(row["killed"]) == sorted(lives)),
            extra_hits=sum(hits.values()) - len(hits),
            multiple_hit_keys=len(repeated),
            multiple_hit_windows=int(bool(repeated)),
        )
    repeats = {z for z, v in lives.items() if len(v) > 1}
    out["batch_conv"].update(
        also_repeat_keys=len(many & repeats), also_repeat_windows=int(bool(many and repeats))
    )
    return "hit" if okay else "miss"


def scan(name, events, inputs, out):
    observed = identity(events, out)
    starts = [
        i for i, (_, k, v) in enumerate(events) if k == "GameStateInfo" and v["game_state"] == CALC
    ]
    ends = {t for t, k, v in events if k == "GameStateInfo" and v["game_state"] == "EndingGame"}
    pos, previous, found = {}, 0, set()
    files, flags, verdicts = out["corpus"], set(), set()
    scored = False
    for batch, start in enumerate(starts):
        stop = starts[batch + 1] if batch + 1 < len(starts) else len(events)
        executing = [
            i
            for i in range(start, stop)
            if events[i][1] == "GameStateInfo" and events[i][2]["game_state"] == EXEC
        ]
        if not executing:
            check(stop == len(events), "truncated non-final window")
            files["incomplete"] += 1
            continue
        (end,) = executing
        for _, kind, data in events[previous:start]:
            if kind == "PosInfo":
                pos[data["entity_id"]] = struct.pack("<dd", data["pos_x"], data["pos_y"])
            elif kind == "EntityRemoved":
                pos.pop(data["entity_id"], None)
        previous = start
        calc = events[start : end + 1]
        due = schedule(calc, pos)
        owners = [v["owner_id"] for _, k, v in calc if k == "FunctionPoints"]
        lives, removed = defaultdict(list), {}
        for i in range(end + 1, stop):
            t, k, v = events[i]
            if k == "LifeInfo" and not v["alive"]:
                check(t not in ends, "death at ending tick")
                lives[v["entity_id"]].append(i)
            elif k == "EntityRemoved":
                removed.setdefault(v["entity_id"], t)
        if not owners:
            check(not lives and not due, "death without a shot")
            files["empty"] += 1
            continue
        check(
            lives.keys() <= due.keys() and not (lives.keys() & found),
            "unscheduled or repeated across windows",
        )
        found.update(lives)
        for z, when in due.items():
            if z in lives:
                check(events[lives[z][0]][0] == when, "first death off schedule")
            elif z in removed and removed[z] < when:
                files["removed"] += 1
            elif stop == len(events) and events[-1][0] < when:
                files["cutoff"] += 1
            else:
                raise ValueError("missing death")
        check(all((name, batch) in inputs[k] for k in AXES), "missing scored axis row")
        rows = [inputs[k].pop((name, batch)) for k in AXES]
        label = reconcile(rows, events[start][0], owners, due, lives, out)
        scored = True
        group = out[label]
        group.update(
            scored=1,
            scheduled_windows=int(bool(due)),
            scheduled_keys=len(due),
            observed_windows=int(bool(lives)),
            missing_windows=int(len(due) != len(lives)),
            observed_keys=len(lives),
        )
        window = pattern(lives, events, out)
        if window:
            flags.update(window)
            verdicts.add(label)
            group["repeat_windows"] += 1
            group["+".join(sorted(window)) + "_windows"] += 1
        for ids in lives.values():
            if len(ids) == 2:
                a, b = ids
                when = "same" if events[a][0] == events[b][0] else "late"
                group[when] += 1
                group[when + "_adjacent"] += int(b == a + 1)
    check(found == observed, "execution coverage")
    files.update(
        scored_files=int(scored), observed_files=int(bool(observed)), repeat_files=int(bool(flags))
    )
    if flags:
        out["files_by_timing"]["+".join(sorted(flags))] += 1
        out["files_by_repeat_score"]["+".join(sorted(verdicts))] += 1
    return observed


def report(root, files, fixtures):
    guard = json.loads((fixtures / "guardrails.json").read_bytes())
    ref = json.loads((fixtures / "ballistic_residuals.json").read_bytes())
    corpus = snapshot(root, guard["corpus"])
    inputs = axes(files, ref["axes_sha256"])
    out = defaultdict(Counter)
    unique = set()
    for name, data in corpus.items():
        unique.update(scan(name, list(read(data)), inputs, out))
    out["corpus"]["distinct_numeric_ids"] = len(unique)
    for k, table in inputs.items():
        check(not table, "extra axis windows")
        check(
            out["hit"]["scored"] == guard["axes"][k]["content_ok"]
            and out["hit"]["scored"] + out["miss"]["scored"] == guard["axes"][k]["batches"],
            "content drift",
        )
        check(
            all(out[k][key] == guard["axes"][k][key] for key in ("deaths_ok", "deaths_checked")),
            "baseline drift",
        )
    for label in ("hit", "miss"):
        group = out[label]
        group["repeats"] = group["same"] + group["late"]
        group["adjacent"] = group["same_adjacent"] + group["late_adjacent"]
        group["false_rows"] = group["observed_keys"] + group["repeats"]
    totals = out["hit"] + out["miss"]
    out["execution"] = totals
    out["corpus"]["life_false"] = totals["false_rows"] + out["before"]["rows"]
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--snapshot", type=Path, required=True)
    p.add_argument(
        "--json", type=Path, nargs=3, metavar=("FIRE", "BATCH", "BATCH_CONV"), required=True
    )
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--print", action="store_true")
    mode.add_argument("--check", nargs="?", type=Path, const=FIX / "replay_life_census.json")
    args = p.parse_args()
    actual = report(args.snapshot, args.json, FIX)
    text = json.dumps(actual, sort_keys=True, indent=2) + "\n"
    if args.check:
        check(args.check.read_text(encoding="utf-8") == text, "life census drift")
        print("Frozen LifeInfo census OK", dict(actual["execution"]))
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
