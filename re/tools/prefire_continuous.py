"""Two fixed Linux room openings across six windows, with a separate recorder.

Run with .reference/venv/bin/python -B. The original room and receiver
keep their own terrain, calculation, and publication state. Delivery is
limited to selected tags, not an unmodified recording of a network link.
No result is fed to a sender. Only pre-calculation player requests and setup
are passed to a sender, whose manager state persists between requests.
"""

import argparse
import ctypes as ct
import gc
import gzip
import hashlib
import json
import os
import struct
from itertools import islice
from pathlib import Path

import prefire_math as pm
from prefire_math import frame, hn, pc, ph, pn, team, words

CASES = {
    "1783428287": (
        "64324f8e23554ac6b901b757b1dd7f5ef4f5b5b10bedac82f91e6e27562303fa",
        (94, 169, 183, 211, 227),
        1,
        15,
    ),
    "1783428358": ("bf14697f1943d42197eb268e8bd76fbc5a0e2ce049ed768d31a5472e722da16f", (96,), 2, 17),
}


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def plan(binary, name):
    path = ph.SNAPSHOT / name
    digest, ends, count, nobs = CASES[name]
    assert sha(path.read_bytes()) == digest
    # Keep replay results out of the room. Open only at the first cutoff.
    [(i, q), *turns] = pc.project(islice(pc.read(path), ends[-1] + 1))
    assert tuple(j for j, _ in turns) == ends and i == ends[0]
    (raw,) = pc.invoke(binary, "--predict", [q])
    ob = ph.Opening(raw)
    assert ob.rank == tuple(range(count)) and ob.weighted == 0
    setup = q["open"]
    mode, teams, obstacles = hn.terrain(setup)
    assert mode == "DiffEqFunction" and len(obstacles) == nobs
    skins = {}
    radii = {}
    live = {}
    owners = {}
    modes = {}
    for wire in setup:
        ((k, v),) = json.loads(wire).items()
        if k == "SkinGraphicsInfo":
            skins[v["entity_id"]] = v["graphics_str"]
        if k == "PosInfo":
            radii[v["entity_id"]] = v["radius"]
        if k == "LifeInfo":
            live[v["entity_id"]] = v["alive"]
        if k == "SoldierInfo":
            owners[v["soldier_id"]] = v["player_id"]
        if k in ("TurnModeInfo", "TimeModeInfo", "AxisModeInfo"):
            modes[k] = next(iter(v.values()))
    assert modes == dict(
        TurnModeInfo="SequentialTurns", TimeModeInfo="Timer2m", AxisModeInfo="EveryUnit"
    )
    ids = {}
    for t, sids in [("Team1", (71, 72)), ("Team2", (74, 75))]:
        members = sorted(s for s in ob.offset if teams[s] == t)
        assert len(members) == 2 and len({owners[s] for s in members}) == 1
        assert teams[owners[members[0]]] == t
        ids.update(zip(members, sids, strict=True))
    assert len(ids) == len(ob.offset) == 4
    assert all(live[s] and radii[s] == 0.5 for s in ids)
    inputs = []
    h = hashlib.sha256(ph.line(q))
    for _, r in turns:
        assert not r["turn"]["removed"]
        ((sid, text),) = r["turn"]["shots"]
        inputs.append((ids[sid], text))
        h.update(ph.line(r))
    assert inputs[0][0] == 74
    choices = []
    for coords in ob.positions:
        roster = {}
        for sid, idx in ob.offset.items():
            xy = tuple(map(ph.value, coords[idx : idx + 2]))
            roster[ids[sid]] = xy, skins[sid], skins[owners[sid]]
        choices.append((roster, obstacles, inputs))
    print("lock", name, ends, "setup+requests", h.hexdigest(), "candidates", len(choices))
    return choices, ids


def summaries(stream):
    (active,) = [m["FunctionActive"]["active_tick"] for m in stream if "FunctionActive" in m]
    fx = [m["EffectInfo"] for m in stream if "EffectInfo" in m]
    deaths = [
        m["LifeInfo"]["entity_id"] for m in stream if "LifeInfo" in m and not m["LifeInfo"]["alive"]
    ]
    holes = [
        struct.pack("<ddd", *hn.circle(m["DestroyObstacle"])).hex()
        for m in stream
        if "DestroyObstacle" in m
    ]
    return dict(
        effects=[(d["effect_type"], d["start_tick"] - active) for d in fx],
        deaths=deaths,
        holes=holes,
    )


class StreamRoom(pm.Room):
    def invoke(self, addr, *args, **kwargs):
        result = super().invoke(addr, *args, **kwargs)
        if addr == 0x504500 and hasattr(self, "sent"):
            cap, ptr, n = struct.unpack("<3Q", self.rd(args[0], 24))
            assert 0 < n <= cap < 65536
            self.sent.append(self.rd(ptr, n))
        return result

    def record(self, event, stream, conn=None):
        super().record(event, stream, conn)
        if not stream or not hasattr(self, "chunk"):
            return
        for body, msg in zip(self.sent[-len(stream) :], stream, strict=True):
            assert json.loads(body) == msg
            (kind,) = msg
            if kind == "FunctionInfo" and msg[kind]["corrected_function"] is None:
                continue
            if kind == "GameStateInfo" and msg[kind]["game_state"] == "Setup":
                continue
            if kind in (
                "FunctionInfo",
                "FunctionPoints",
                "EffectInfo",
                "FunctionActive",
                "TurnInfo",
                "EndOfTurnInfo",
                "TurnCountInfo",
                "GameStateInfo",
                "DestroyObstacle",
                "LifeInfo",
            ):
                self.chunk.append(body)


def sender(lib, roster, obstacles, turns, *, room_type=StreamRoom):
    room = room_type(lib, True, True, 0.0, 5.0, 100)
    assert all(
        a not in room.hook_funcs
        for a in (0x3DEE00, 0x3D3630, 0x3C2BC0, 0x463DA0, 0x4759F0, 0x504500)
    )
    room.step(48, words(2))
    for sid, (pos, skin, owner_skin) in sorted(roster.items()):
        if sid in (71, 74):
            room.step(51, room.string(owner_skin) + words(sid - 1))
        room.step(51, room.string(skin) + words(sid))
        room.invoke(0x454B40, room.managers[11], sid, 1, 0)
        room.step()
        room.step(26, struct.pack("<dddI", *pos, 0.5, sid))
    first = []
    room.sent = []
    for c in obstacles:
        room.sent.clear()
        room.step(40, struct.pack("<ddd", *c))
        assert "AddObstacle" in json.loads(room.sent[0])
        first.append(room.sent[0])
    # Room has already announced 71 then 74. Give both teams the complete
    # sorted cycle. Start on 74 with 71 next on the other team.
    for pid, sid in [(70, 72), (73, 75), (73, 74)]:
        room.invoke(0x4638F0, room.managers[13], pid, sid)
    room.step()
    packets = [first]
    result = []
    previous = None
    for i, (check_sid, text) in enumerate(turns):
        room.chunk = []
        room.steps = []
        room.packets = []
        room.math_calls = []
        before = room.snapshot_room()
        first_mask = room.grid(room.mask)
        assert before["phase"] == 2 and before["turn"] == i
        (sid,) = before["pending"]
        assert check_sid == sid
        if i:
            assert before == previous and first_mask == result[-1]["mask"][1]
        room.turn_cycle(sid >= 74, text)
        after = previous = room.snapshot_room()
        last_mask = room.grid(room.mask)
        assert len(room.stores) == len(room.configs) == i + 1 and not room.exchanges
        path = room.stores[-1]
        assert len(room.packets) == 3
        info, points, hit = map(json.loads, room.packets)
        assert info["FunctionInfo"]["owner_id"] == points["FunctionPoints"]["owner_id"] == sid
        assert struct.pack("<dd", *map(hit["EffectInfo"].get, ("pos_x", "pos_y"))) == path[-16:]
        assert points["FunctionPoints"]["end_x"] == hit["EffectInfo"]["pos_x"]
        stream = [m for step in room.steps for m in step["stream"]]
        summary = summaries(stream)
        queued = [struct.pack("<ddd", *c).hex() for c in hn.craters(stream)]
        assert queued == summary["holes"]
        assert bool(queued) == (before["grid"] != after["grid"])
        assert summary["effects"][-1] == ("ExplosionEffect", len(path) // 16 // 30)
        if i + 1 < len(turns):
            assert after["phase"] == 2 and after["turn"] == i + 1
            (ann,) = [m["TurnInfo"]["soldier_id"] for m in stream if "TurnInfo" in m]
            assert after["pending"] == [ann]
            (end,) = [m["EndOfTurnInfo"] for m in stream if "EndOfTurnInfo" in m]
            assert end["time_mode"] == "Timer2m"
        else:
            assert any(m.get("GameStateInfo", {}).get("game_state") == "EndingGame" for m in stream)
        print(
            "room",
            i,
            sid,
            len(path) // 16,
            before["grid"],
            after["grid"],
            "holes",
            len(queued),
            "deaths",
            summary["deaths"],
            "effects",
            summary["effects"],
        )
        result.append(
            dict(
                sid=sid,
                mask=(first_mask, last_mask),
                pts=len(path) // 16,
                room_sha=sha(path),
                grid=(before["grid"], after["grid"]),
                **summary,
            )
        )
        assert all(body in room.chunk for body in room.packets)
        packets.append(room.chunk)
    return packets, result


def receiver(lib, packets, result):
    client = pm.Receiver(lib)
    assert all(a not in client.hook_funcs for a in (0x5041B0, 0x3E2830, 0x3D4FA0, 0x3D5740))
    frames = [frame("GameStateInfo", game_state="Setup")]
    for sid in (71, 72, 74, 75):
        frames.append(frame("SoldierInfo", soldier_id=sid, player_id=70 if sid < 74 else 73))
        frames.append(team(1 if sid < 74 else 2, sid))
        frames.append(frame("LifeInfo", entity_id=sid, alive=True))
    frames.append(frame("FunctionModeInfo", function_mode="DiffEqFunction"))
    frames.append(frame("TimeModeInfo", time_mode="Timer2m"))
    for op in ("tick", "start", "success", "tick"):
        client.step(op)

    def inject(frames):
        row = client.step(data=b"".join(frames))
        assert not row["pending"] and len(row["remote"]) == len(frames)

    def framed(b):
        return len(b).to_bytes(2, "big") + b

    def mask():
        from room_cycle_oracle import RoomSnapshot

        return RoomSnapshot.grid(client, client.rq(client.registry[11][3] + 24 + 24))

    obstacles, *batches = packets
    inject(frames + list(map(framed, obstacles)))
    for i, (summary, chunk) in enumerate(zip(result, batches, strict=True)):
        assert len(summary["mask"][0]) == len(summary["mask"][1]) == 600000
        assert mask() == summary["mask"][0]
        inject(list(map(framed, chunk)))
        assert mask() == summary["mask"][1]
        assert len(client.stores) == i + 1
    assert len(client.files) == 1
    plain = gzip.decompress(client.files[0]).decode()
    events = [json.loads(line)["event"] for line in plain.splitlines()]
    shots = [
        e
        for e in events
        if "FunctionInfo" in e
        or "FunctionPoints" in e
        or e.get("EffectInfo", {}).get("effect_type") == "ExplosionEffect"
    ]
    assert len(shots) == 3 * len(result), [next(iter(e)) for e in events]
    assert events[-1]["GameStateInfo"]["game_state"] == "EndingGame"
    assert [
        m["LifeInfo"]["entity_id"] for m in events if "LifeInfo" in m and not m["LifeInfo"]["alive"]
    ] == [sid for r in result for sid in r["deaths"]]
    assert [m["TurnInfo"]["soldier_id"] for m in events if "TurnInfo" in m] == [
        r["sid"] for r in result[1:]
    ]
    assert sum("DestroyObstacle" in m for m in events) == sum(len(r["holes"]) for r in result)
    for i, (row, path) in enumerate(zip(result, client.stores, strict=True)):
        info, pts, fx = shots[i * 3 : i * 3 + 3]
        assert info["FunctionInfo"]["owner_id"] == pts["FunctionPoints"]["owner_id"] == row["sid"]
        fields = pn.fields(shots, i)
        assert b"".join(fields[1:3]) == path[:16] and fields[3] == path[-16:-8]
        row.update(client_pts=len(path) // 16, client_sha=sha(path), fields=fields)
    print(
        "receiver",
        [r["client_pts"] for r in result],
        len(events),
        "records",
        sum("DestroyObstacle" in m for m in events),
        "holes",
    )


def grade(name, ids, result):
    events = list(pc.read(ph.SNAPSHOT / name))
    windows = list(pc.windows(events))
    checks = []
    for i, ((a, b, c), row) in enumerate(zip(windows, result, strict=True)):
        assert a == CASES[name][1][i]
        captured = [{k: v} for _, k, v in events[a : b + 1]]
        (owner,) = [ids[m["FunctionInfo"]["owner_id"]] for m in captured if "FunctionInfo" in m]
        assert owner == row["sid"]
        actual = pn.fields(captured, 0)
        diff = [f for f, x, y in zip(hn.FIELDS, row["fields"], actual, strict=True) if x != y]
        rest = summaries([{k: v} for _, k, v in events[a:c]])
        rest["deaths"] = [ids[s] for s in rest["deaths"]]
        aux = {k: (row[k], rest[k]) for k in rest if row[k] != rest[k]}
        checks.append((diff, aux))
        print("grade", i, "six_diff", diff, "side_diff", aux)
    return checks


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--libm231", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__ or os.environ.get("LD_PRELOAD") or os.environ.get("GW2_SETTLE_ORDER"):
        parser.error("need assertions and unset LD_PRELOAD, GW2_SETTLE_ORDER")
    ph.snapshot()
    print("prefire", sha(args.binary.read_bytes()))
    plans = {name: plan(args.binary, name) for name in CASES}
    host = Path("/usr/lib/libm.so.6").resolve(strict=True)
    assert sha(host.read_bytes()) == pm.HOST_SHA
    libs = {
        "host": dict.fromkeys(pm.IMPORTS, ct.CDLL(str(host))),
        "steam": dict.fromkeys(pm.IMPORTS, pm.Math(libm231=args.libm231).lib),
    }
    trials = {}
    for name, (choices, ids) in plans.items():
        for branch, inputs in enumerate(choices):
            for source in ("steam", "host"):
                key = (name, branch, source)
                print("compute", *key)
                gc.collect()
                packets, result = sender(libs[source], *inputs)
                gc.collect()
                receiver(libs["host"], packets, result)
                trials[key] = result
    for source in ("steam", "host"):
        first = trials[pm.CASE[0], 0, source]
        assert [r["sid"] for r in first] == [74, 71, 75, 71, 75]
        assert sum(len(r["holes"]) for r in first) == 2
        assert [x for r in first for x in r["deaths"]] == [72, 74, 71]
        assert [r["pts"] for r in first] == [
            4666,
            2914,
            4078 if source == "steam" else 4080,
            8246,
            3637,
        ]
    for key, result in trials.items():
        print("score", *key)
        name, branch, source = key
        checks = grade(name, plans[name][1], result)
        print("six_all", all(not d for d, aux in checks))
        for i, (d, aux) in enumerate(checks):
            expect_d = []
            expect_aux = {}
            if name == "1783428358":
                if source == "host":
                    expect_d = ["pos_y"]
                expect_aux = {"deaths": ([71, 72], [71, 72, 72])}
            elif i == 2 and source == "host":
                expect_d = ["end_x", "pos_x", "pos_y"]
                expect_aux = {
                    "effects": (
                        [("DeathEffect", 117), ("ExplosionEffect", 136)],
                        [("DeathEffect", 117), ("ExplosionEffect", 135)],
                    )
                }
            assert (d, aux) == (expect_d, expect_aux)
    for source in ("steam", "host"):
        a, b = (trials["1783428358", branch, source][0] for branch in (0, 1))
        print(
            "distinct inputs, same recorder fields",
            source,
            a["room_sha"] == b["room_sha"],
            a["client_sha"] == b["client_sha"],
        )
        assert a["fields"] == b["fields"]
        assert a["room_sha"] != b["room_sha"] and a["client_sha"] == b["client_sha"]
    print("OK all fixed pairs and controls, including the extra observed death notification")


if __name__ == "__main__":
    main()
