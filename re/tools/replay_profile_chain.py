"""Pair shots by replay, turn counter and soldier, in recorded order."""

from collections import Counter, defaultdict

from linux_oracle import _require as check

STAGES = {"FunctionFire": "F", "FunctionInfo": "I", "FunctionPoints": "P", "FunctionActive": "A"}
STYLES = {f"bot_{i}" for i in range(6)}
WAIT = "WaitingForFunctions"
CALC = "CalculatingResults"
SYNC = "SynchronizingResults"
SIM = "SimultaneousTurns"


def incomplete(rows, fire, player, soldier, seq, matched, mode):
    """Classify only by later records of this same turn, stopping at the next counter."""
    tail = rows[fire + 1 :]
    end = next((j for j, (k, _) in enumerate(tail) if k == "TurnCountInfo"), len(tail))
    part = tail[:end]
    if seq == "FIP":
        check(matched and mode == "SequentialTurns" and end == len(tail))
        check(
            [k for k, _ in part]
            == ["GameStateInfo", "FunctionInfo", "FunctionPoints", "GameStateInfo"]
        )
        check([part[i][1]["game_state"] for i in (0, 3)] == [CALC, SYNC])
        return "eof_sync"

    check(seq == "F" and mode == SIM)
    if end == len(tail):
        if not matched:
            check(len(part) == 7 and part[-1] == ("GameStateInfo", {"game_state": "Disconnected"}))
            part = part[:-1]
        else:
            check(len(part) in (0, 9))
        check(
            all(
                k == "FunctionInfo" and d["owner_id"] != soldier and d["corrected_function"] is None
                for k, d in part
            )
        )
        return "disconnected" if not matched else ("eof_drafts" if part else "eof_fire")

    check(not matched)
    path = []
    for kind, data in part:
        if kind == "EntityRemoved" and data["entity_id"] in (player, soldier):
            path.append("p" if data["entity_id"] == player else "s")
        elif kind == "GameStateInfo":
            path.append(data["game_state"])
        elif kind == "FunctionActive":
            check(data["owner_id"] != soldier)
            if "other" not in path:
                path.append("other")
    check(
        path in [[*prefix, CALC, SYNC, "other", "ExecutingResults"] for prefix in ("pss", "ppss")]
    )
    return "removed_twice" if path[1] == "p" else "removed_once"


def inspect(rows, pool):
    """Use stream order, never tick order. Shots have no independent fire ID."""
    players, owners, names, skins = set(), {}, {}, {}
    state = mode = function_mode = None
    turn = -1
    turns, profiles, starts = {}, {}, {}
    stages = defaultdict(str)
    first_seen = {}
    fires, active, repeated = Counter(), set(), Counter()
    result = Counter()
    for j, (kind, data) in enumerate(rows):
        if kind == "PlayerInfo":
            players.add(data["player_id"])
        elif kind == "SoldierInfo":
            owners[data["soldier_id"]] = data["player_id"]
        elif kind == "NameInfo":
            names[data["entity_id"]] = data["name"]
        elif kind == "SkinGraphicsInfo":
            skins[data["entity_id"]] = data["graphics_str"]
        elif kind == "EntityRemoved":
            entity = data["entity_id"]
            players.discard(entity)
            for table in (names, owners, skins):
                table.pop(entity, None)
        elif kind == "FunctionModeInfo":
            function_mode = data["function_mode"]
        elif kind == "TurnModeInfo":
            mode = data["turn_mode"]
        elif kind == "GameStateInfo":
            state = data["game_state"]
        elif kind == "TurnCountInfo":
            turn += 1
            check(turn == data["turn_count"], "turn counter")
        elif kind == "TurnInfo":
            soldier = data["soldier_id"]
            check(turn >= 0)
            if soldier == 0:
                result["zero_turn"] += 1
                continue
            key = turn, soldier
            check(key not in turns, "repeated turn for real soldier")
            turns[key] = data["player_id"]
            first_seen[key] = soldier in owners, turns[key] in names
        elif kind in STAGES:
            if kind == "FunctionInfo" and data["corrected_function"] is None:
                continue
            stage = STAGES[kind]
            soldier = data["soldier_id" if stage == "F" else "owner_id"]
            key = turn, soldier
            check(key in turns and owners.get(soldier) == turns[key], "turn owner")
            player = turns[key]
            check(player in players and skins[player] == skins[soldier], "soldier appearance")
            profile = names[player], skins[player]
            check(profiles.setdefault(key, profile) == profile, "changed profile")
            matched = profile[0] in pool
            check(matched == (profile[1] in STYLES), "partial profile match")
            seq = stages[key] + stage
            check("FIPA".startswith(seq), "repeated or out-of-order shot stage")
            stages[key] = seq
            if stage == "F":
                check(state in (WAIT, CALC), "unexpected fire phase")
                starts[key] = j, matched, mode, state
                result[first_seen[key]] += 1
                fires[turn] += 1
                repeated[soldier] += 1
                if state == CALC:
                    result["late"] += 1
                    check(not matched)
            elif stage == "A":
                check(state == SYNC, "activation phase")
                active.add(turn)
                if matched:
                    result[function_mode] += 1
            else:
                check(state == CALC, "info/points phase")

    for key, seq in stages.items():
        _, soldier = key
        j, matched, mode, phase = starts[key]
        result[seq, matched] += 1
        if seq != "FIPA":
            check(phase == WAIT, "unfinished shot outside waiting phase")
            reason = incomplete(rows, j, turns[key], soldier, seq, matched, mode)
            result[reason] += 1
            result["incomplete"] += 1
    check(result["incomplete"] <= 1, "multiple partial chains per file")
    result.update(
        {
            "files": 1,
            "matched_files": int(bool(result["FIPA", True])),
            "events": len(rows),
            "real_turn": len(turns),
            "unfired": len(turns) - len(stages),
            "fired_turns": len(fires),
            "active_turns": len(active),
            "multi": sum(q > 1 for q in fires.values()),
            "repeat_files": int(any(q > 1 for q in repeated.values())),
            "repeat_soldiers": sum(q > 1 for q in repeated.values()),
            "extra_fires": sum(q - 1 for q in repeated.values()),
        }
    )
    return result


def controls(rows, pool):
    """Negative checks only reorder or duplicate in-memory rows."""
    i = next(j for j, (k, _) in enumerate(rows) if k == "FunctionPoints")
    j = next(
        j
        for j, (k, d) in enumerate(rows)
        if k == "FunctionInfo"
        and d["corrected_function"] is not None
        and d["owner_id"] == rows[i][1]["owner_id"]
    )
    swapped = list(rows)
    swapped[i], swapped[j] = swapped[j], swapped[i]
    f = next(n for n, (k, _) in enumerate(rows) if k == "FunctionFire")
    for changed in (swapped, rows[: i + 1] + rows[i:], rows[: f + 1] + rows[f:]):
        try:
            inspect(changed, pool)
        except AssertionError as err:
            check(str(err) == "repeated or out-of-order shot stage")
        else:
            raise AssertionError("bad shot accepted")


def verify(totals):
    check(
        totals
        == {
            "files": 401,
            "matched_files": 106,
            "NormalFunction": 209,
            "DiffEqFunction": 93,
            "events": 103183,
            "real_turn": 1471,
            "zero_turn": 23,
            "unfired": 169,
            "fired_turns": 1085,
            "active_turns": 1080,
            "multi": 131,
            "late": 15,
            (True, True): 1035,
            (True, False): 132,
            (False, False): 135,
            "incomplete": 12,
            "repeat_files": 105,
            "repeat_soldiers": 157,
            "extra_fires": 623,
            ("FIPA", True): 302,
            ("FIPA", False): 988,
            ("FIP", True): 1,
            ("F", True): 3,
            ("F", False): 8,
            "removed_once": 4,
            "removed_twice": 3,
            "disconnected": 1,
            "eof_fire": 2,
            "eof_drafts": 1,
            "eof_sync": 1,
        },
        "frozen chain inventory",
    )
    print("401 files, 103183 rows. TurnInfo: 1471 nonzero (169 without fire), 23 zero.")
    print("At fired TurnInfo: 1035 with owner and name, 132 without name, 135 without either.")
    print("1085 turn groups with fire (131 multiple), 1080 with activation.")
    print("105 files reuse 157 soldiers across turns (623 later fires). 15 fires during calculation.")
    for kind, stage in STAGES.items():
        yes = sum(totals[seq, True] for seq in ("FIPA", "FIP", "F") if stage in seq)
        no = sum(totals[seq, False] for seq in ("FIPA", "FIP", "F") if stage in seq)
        label = "corrected FunctionInfo" if kind == "FunctionInfo" else kind
        print(f"{label}: {yes}/{yes + no} rows with matching name and skin")
    print("Matched activations: 106 files, 209 Normal and 93 DiffEq. Controller identity unknown.")
    print("Unmatched profiles without activation: 7 removed before calculation, 1 disconnect.")
    print("Matching profiles without activation: 2 end on fire, 1 after drafts, 1 at sync.")
    print("Negative controls: swapped info and points, duplicate points and duplicate fires rejected.")
