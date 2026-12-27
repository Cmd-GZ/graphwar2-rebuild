#!/usr/bin/env python3
"""Count recorded simultaneous selections, independent of the server memory probe.

Use EndOfTurnInfo records to group TurnInfo across ticks. A zero soldier ID
removes a player from the active turn. Count prior SoldierInfo evidence
separately from unknown ownership at the moment of the announcement.
"""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
import json

from removal_replays import ROOT, attrib, read


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def count(events):
    c = Counter(files=1)
    owners = {}
    selected = {}
    active = []
    turns = []
    need_wait = False
    for tick, kind, d in events:
        if kind == "SoldierInfo":
            sid, pid = d["soldier_id"], d["player_id"]
            c["ownership"] += 1
            check(
                sid not in owners or pid == owners[sid], "owner change before removal"
            )
            owners[sid] = pid
        elif kind == "EntityRemoved":
            owners.pop(d["entity_id"], None)
        elif kind == "TurnInfo":
            sid, pid = d["soldier_id"], d["player_id"]
            turns.append((tick, pid, sid))
            c["turn_info"] += 1
            if sid:
                if sid in owners:
                    check(
                        owners[sid] == pid, "TurnInfo disagrees with prior SoldierInfo"
                    )
                    c["owner_seen"] += 1
                else:
                    c["owner_missing"] += 1
            else:
                c["zero"] += 1
        elif kind == "EndOfTurnInfo":
            check(turns and not need_wait, "unexpected turn boundary")
            need_wait = True
            selected = {}
            c["groups"] += 1
            if any(t != tick for t, _, _ in turns):
                c["not_all_at_end_tick"] += 1
            if len({t for t, _, _ in turns}) > 1:
                c["split_turn_info"] += 1
            for _, p, s in turns:
                if not s:
                    continue
                check(p not in selected, "duplicate active player")
                check(s not in selected.values(), "duplicate active soldier")
                selected[p] = s
            check(bool(selected), "zero active players")
            if len(selected) > 1:
                c["multiple"] += 1
            turns = []
        elif kind == "FunctionActive" and d["active_tick"] is not None:
            active.append(d["owner_id"])
        elif kind == "GameStateInfo":
            state = d["game_state"]
            if state == "WaitingForFunctions":
                check(need_wait, "missing end of turn record")
                need_wait = False
                c["waits"] += 1
            elif state == "CalculatingResults":
                c["calculating"] += 1
                if len(selected) > 1:
                    c["multiple_calc"] += 1
                check(bool(selected), "no candidates")
                for p, s in selected.items():
                    if s in owners:
                        check(owners[s] == p, "owner mismatch at calculation")
                        c["owner_at_calc"] += 1
                    else:
                        c["unknown_at_calc"] += 1
            elif state == "ExecutingResults":
                c["executing"] += 1
                c["active"] += len(active)
                check(len(active) == len(set(active)), "duplicate FunctionActive")
                check(
                    set(active) <= set(selected.values()), "unexpected FunctionActive"
                )
                if set(active) != set(selected.values()):
                    c["subset"] += 1
                active = []
            elif state in {"Setup", "Disconnected", "Connecting"}:
                selected = {}
    check(not (turns or active or need_wait), "trailing partial group")
    return c


def main():
    a = ArgumentParser(description=__doc__)
    a.add_argument("--snapshot", type=Path, required=True)
    path = a.parse_args().snapshot
    baseline = json.loads((ROOT / "fixtures/guardrails.json").read_text())
    if attrib.check_corpus(baseline, path):
        raise ValueError("expected the frozen replay set")
    c = Counter()
    for file in sorted(path.iterdir()):
        if file.name.isdecimal():
            c.update(count(read(file)))
    check(
        c
        == Counter(
            files=401,
            ownership=4556,
            turn_info=1494,
            owner_seen=1321,
            owner_missing=150,
            zero=23,
            groups=1234,
            waits=1234,
            multiple=145,
            not_all_at_end_tick=50,
            calculating=1089,
            multiple_calc=134,
            owner_at_calc=1291,
            unknown_at_calc=23,
            executing=1088,
            active=1290,
            subset=21,
        ),
        c,
    )
    print(c)
    try:
        count(
            [
                (1, "TurnInfo", dict(player_id=7, soldier_id=101)),
                (2, "TurnInfo", dict(player_id=8, soldier_id=101)),
                (2, "EndOfTurnInfo", {}),
            ]
        )
    except ValueError as ex:
        check(str(ex) == "duplicate active soldier", str(ex))
    else:
        raise ValueError("aliased synthetic control accepted")


if __name__ == "__main__":
    main()
