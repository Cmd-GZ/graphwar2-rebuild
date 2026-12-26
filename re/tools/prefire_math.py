#!/usr/bin/env python3
"""C-13, §65.3 / §286. Replay the two residuals with independently bound math libraries.

Use the prefix through CalculatingResults to plan both rooms and controls.
Forward each room's packets to both receivers and save through the original
gzip writer. Grade the frozen window after completing the entire matrix.
"""

import argparse
import ctypes as ct
import gc
import gzip
import hashlib
from itertools import islice
import json
import os
from pathlib import Path
import struct

from unicorn.x86_const import UC_X86_REG_RDX

import prefire_corpus as pc
import prefire_history as ph
import prefire_history_native as hn
import prefire_native as pn
from eval_oracle import linux_math_symbol
from manager_sync_oracle import words
from math_function_native import Math
from recording_endpoint_oracle import Destination, Source, frame, team

# Select cases identified in the existing diagnostic corpus, not a best fit.
CASE = "1783428287", 2
TWO = "1783428358", 0
HOST_SHA = "3f8e6b51b408826f4c48e537e5fd5fe955bfc3a78905516994de0d8ff14f9ff9"
IMPORTS = {"exp", "cos", "sin", "pow", "tan", "log", "log10"}


def plan(binary, case, branch):
    path = next(p for p in ph.snapshot() if p.name == case[0])
    cuts = list(islice(ph.cuts(ph.events(path)), case[1] + 1))
    cutoff = cuts[-1][0]
    req = [r for _, r in pc.project(islice(pc.read(path), cutoff + 1))]
    raw, *rows = pc.invoke(binary, "--predict", req)
    setup = req[0]["open"]
    trial, *fixed = pc.invoke(
        binary, "--predict", [{"trial": [setup, branch]}, *req[1:]]
    )
    opening = ph.Opening(raw)
    assert len(cuts) == case[1] + 1 and trial == raw
    assert opening.rank == ((0,) if case == CASE else (0, 1))
    assert cutoff == (183 if case == CASE else 96)
    digest = hashlib.sha256(ph.line(req[0]))
    game = []
    for request, pair, wires in zip(req[1:], rows, fixed, strict=True):
        digest.update(ph.line(request))
        if case == CASE:
            game.append(
                (digest.digest(), ph.Forecast(opening, request["turn"], pair, [wires]))
            )
    if case == CASE:
        assert all(c == ph.Choice((0,), 1, 0, 0) for c in ph.walk(cuts, game))
    else:
        assert len(set(opening.origins(req[-1]["turn"]))) == 2
    mode, teams, obstacles = hn.terrain(setup)
    assert mode == "DiffEqFunction" and all(not r["turn"]["removed"] for r in req[1:])
    ((owner, text),) = req[-1]["turn"]["shots"]
    assert teams[owner] == "Team2"
    live, skins, radii = {}, {}, {}
    for wire in setup:
        msg = json.loads(wire)
        if "PosInfo" in msg:
            d = msg["PosInfo"]
            radii[d["entity_id"]] = d["radius"]
        if "SkinGraphicsInfo" in msg:
            d = msg["SkinGraphicsInfo"]
            skins[d["entity_id"]] = d["graphics_str"]
        if "LifeInfo" in msg:
            d = msg["LifeInfo"]
            live[d["entity_id"]] = d["alive"]
    roster = {}
    for sid, offset in opening.offset.items():
        assert live[sid] and radii[sid] == 0.5 and teams[sid] in ("Team1", "Team2")
        xy = tuple(map(ph.value, opening.positions[branch][offset : offset + 2]))
        roster[sid] = teams[sid], xy, skins[sid]
    assert len(roster) == 4
    previous = [json.loads(w) for wires in fixed[:-1] for w in wires]
    assert not any("LifeQueuedDeath" in m for m in previous)
    holes = hn.craters(previous)
    assert (len(obstacles), len(holes)) == ((15, 1) if case == CASE else (17, 0))
    print(
        "Prefix",
        cutoff,
        digest.hexdigest(),
        "obstacles",
        len(obstacles),
        "holes",
        len(holes),
    )
    return (case, roster, owner, text, obstacles, holes), (
        path,
        cutoff,
        rows,
        fixed[-1],
    )


class Traced:
    """Bind only the seven scalar imports, leaving game functions untouched."""

    def __init__(self, lib, *args):
        self.lib = lib
        self.exchanges = {}
        self.math_calls = []
        self.stores = []
        super().__init__(*args)
        assert all(a not in self.hook_funcs for a in (0x3C2530, 0x456810, 0x4EB9D0))
        self.trace(0x456810, self.capture)
        self.math_calls.clear()

    def bind_function_math(self):
        resolved = set()
        for addr, symbol in list(self.imports.items()):
            name = symbol.partition("@")[0]
            if name not in IMPORTS:
                continue
            n = 2 if name == "pow" else 1
            fn = linux_math_symbol(self.lib[name], name, n)

            def call(uc, name=name, n=n, fn=fn):
                args = tuple(self.xmm_get(i) for i in range(n))
                out = fn(*args)
                if isinstance(self, Source):
                    if len(self.math_calls) in self.exchanges:
                        other, expected_args = self.exchanges.pop(len(self.math_calls))
                        assert name == "exp" and pc.as_u64(args[0]) == pc.as_u64(
                            expected_args[0]
                        )
                        replacement = linux_math_symbol(other["exp"], "exp", 1)(*args)
                        assert abs(pc.as_u64(out) - pc.as_u64(replacement)) == 1
                        out = replacement
                    self.math_calls.append((name, args, out))
                self.xmm_set(0, out)

            assert addr not in self.hook_funcs
            del self.imports[addr]
            self.hook(addr, call)
            resolved.add(name)
        assert resolved == IMPORTS

    def capture(self, uc, _):
        cap, ptr, count = struct.unpack("<3Q", self.rd(uc.reg_read(UC_X86_REG_RDX), 24))
        assert 0 < count <= min(cap, 20001)
        self.stores.append(bytes(self.rd(ptr, 16 * count)))


class Room(Traced, Source):
    pass


class Receiver(Traced, Destination):
    pass


def send(lib, case, roster, owner, text, obstacles, holes, *, exchanges=None):
    gc.collect()
    room = Room(lib, True, True, 0.0, 5.0, 100)
    # Synthetic peer IDs. Reserve 74 for the pre-announced shooter.
    for i, t in enumerate(("Team1", "Team2")):
        members = sorted(
            (sid for sid in roster if roster[sid][0] == t),
            key=lambda s: (s != owner, s),
        )
        assert len(members) == 2
        for j, real in enumerate(members):
            sid = ((71, 72), (74, 75))[i][j]
            assert (sid == 74) == (real == owner)
            room.step(51, room.string(roster[real][2]) + words(sid))
            room.invoke(0x454B40, room.managers[11], sid, 1, 0)
            room.step()
            room.step(26, struct.pack("<dddI", *roster[real][1], 0.5, sid))
    for tag, circles in ((40, obstacles), (41, holes)):
        for c in circles:
            room.step(tag, struct.pack("<ddd", *c))
    accepted, attempts, third = [0], [], set()
    room.trace(0x3C2734, lambda uc, pc: third.add(len(room.math_calls)))
    room.trace(0x3C28D9, lambda uc, pc: accepted.append(len(room.math_calls)))

    def trial(uc, pc):
        attempts.append(
            (len(accepted), len(room.math_calls), room.xmm_get(0), room.xmm_get(1))
        )

    room.trace(0x3C27CE, trial)
    room.math_calls.clear()
    room.exchanges = dict(exchanges or {})
    length, _ = room.submit(12, 74, *roster[owner][1], text)
    assert not room.exchanges
    (path,) = room.stores
    assert len(path) == length * 16
    stream = [m for step in room.steps for m in step["stream"]]
    assert not hn.craters(stream)
    assert length == len(accepted)
    hits = [
        (item[1], item[2])
        for item in room.steps[1]["after"]["shots"]
        if item[0] == "hit"
    ]
    assert hits == ([(72, 3534)] if case == CASE else [(71, 1090), (72, 3418)])
    deaths = [
        m["EffectInfo"]
        for m in stream
        if m.get("EffectInfo", {}).get("effect_type") == "DeathEffect"
    ]
    events = list(map(json.loads, room.packets))
    (active,) = [
        m["FunctionActive"]["active_tick"] for m in stream if "FunctionActive" in m
    ]
    hit = events[-1]["EffectInfo"]
    assert (hit["pos_x"], hit["pos_y"]) == struct.unpack_from(
        "<dd", path, len(path) - 16
    )
    times = tuple(d["start_tick"] - active for d in deaths) + (
        hit["start_tick"] - active,
    )
    assert times == tuple(i // 30 for sid, i in hits) + (length // 30,)
    print("Room", hits, "points", length, "relative times", times)
    return room.packets, path, room.math_calls, times, accepted, attempts, third


def receive(lib, packets):
    gc.collect()
    client = Receiver(lib)
    assert all(
        a not in client.hook_funcs for a in (0x5041B0, 0x3E2830, 0x3D4FA0, 0x3D5740)
    )
    frames = [
        frame("GameStateInfo", game_state="Setup"),
        frame("SoldierInfo", soldier_id=74, player_id=73),
        team(2, 74),
        frame("FunctionModeInfo", function_mode="DiffEqFunction"),
    ]
    frames.extend(len(body).to_bytes(2, "big") + body for body in packets)
    remote, plain, _ = client.receive(frames)
    (path,) = client.stores
    recorded = [json.loads(line)["event"] for line in plain.splitlines()[-3:]]
    fields = pn.fields(recorded, 0)
    assert b"".join(fields[1:3]) == path[:16] and fields[3] == path[-16:-8]
    assert fields[4] == struct.pack("<d", remote[-2]["FunctionPoints"]["end_x"])
    assert remote[-1] == recorded[-1]
    return path, fields


def trace_diff(host, steam):
    """Separate differences lost to rounding from the first stored difference."""
    a, b = (r[2] for r in (host, steam))
    for row in (a, b):
        assert all(v[0] == ("exp", "sin", "cos")[j % 3] for j, v in enumerate(row))

    def report(i):
        assert a[i][:2] == b[i][:2] and a[i][0] == "exp"
        assert abs(pc.as_u64(a[i][2]) - pc.as_u64(b[i][2])) == 1
        print("exp", i, a[i][1][0].hex(), "returns", a[i][2].hex(), b[i][2].hex())

    i = next(j for j, (x, y) in enumerate(zip(a, b)) if x != y)
    report(i)
    assert i == 2592 and a[i + 1] != b[i + 1] and a[i + 2][2] == b[i + 2][2]
    assert next(n for n, k in enumerate(host[4]) if k > i) == 124
    j = next(j for j, (x, y) in enumerate(zip(host[5], steam[5])) if x != y)
    u, v = host[5][j], steam[5][j]
    assert u[:3] == v[:3] and u[:2] == (3786, 85050)
    # A bisection attempt evaluates k2, k3 and k4. At the final attempt
    # producing point 3786, k3 uses an exp with a one-bit return difference.
    k = next(k for k in range(host[4][3785], u[1]) if a[k] != b[k])
    assert k == 85044 and k in host[6] and k in steam[6]
    assert host[4][3785:3787] == steam[4][3785:3787] == [85020, 85050]
    report(k)
    print("First differing candidate", j, "dx", u[2], "dy", u[3], v[3])
    a, b = (r[1] for r in (host, steam))
    for offset, axis, expected in ((8, "y", 3786), (0, "x", 3793)):
        i = next(
            i
            for i in range(offset, min(len(a), len(b)), 16)
            if a[i : i + 8] != b[i : i + 8]
        )
        assert i // 16 == expected
        print(
            "First differing",
            axis,
            expected,
            *(struct.unpack_from("<d", p, i)[0].hex() for p in (a, b)),
        )
    assert host[4][3792:3794] == [85176, 85197] and steam[4][3792:3794] == [
        85176,
        85206,
    ]
    print(
        "dx trials for point 3793",
        [[x[2] for x in r[5] if x[0] == 3793] for r in (host, steam)],
    )


def trace_second(host, steam):
    a, b = host[2], steam[2]
    assert len(a) == len(b) == 87466
    for row in (a, b):
        assert all(x[0] == ("exp", "sin")[i % 2] for i, x in enumerate(row))
    assert next(i for i, (x, y) in enumerate(zip(a, b)) if x != y) == 6638
    assert [a[6638][1][0].hex(), a[6638][2].hex(), b[6638][2].hex()] == [
        "-0x1.b8144a776269ap+3",
        "0x1.1de68ca805d37p-20",
        "0x1.1de68ca805d38p-20",
    ]
    j = next(i for i, (x, y) in enumerate(zip(host[5], steam[5])) if x != y)
    assert j == 9651 and host[5][j][:3] == steam[5][j][:3]
    assert host[5][j][:2] == (2773, 63458)
    assert host[4][2772:2774] == steam[4][2772:2774] == [63438, 63458]
    assert [k for k in range(63438, 63458) if a[k] != b[k]] == [
        63452,
        63453,
        63454,
        63455,
    ]
    for k in (63452, 63454):
        assert a[k][1] == b[k][1] and a[k][1][0].hex() == "0x1.120e44e4c681cp+3"
        assert (k in host[6]) == (k in steam[6]) == (k == 63454)
        assert (a[k][2].hex(), b[k][2].hex()) == (
            "0x1.478dd6f0f88dbp+12",
            "0x1.478dd6f0f88dcp+12",
        )
    pa, pb = host[1], steam[1]
    assert len(pa) == len(pb) == 3884 * 16
    assert all(pa[i : i + 8] == pb[i : i + 8] for i in range(0, len(pa), 16))
    i = next(i for i in range(8, len(pa), 16) if pa[i : i + 8] != pb[i : i + 8])
    assert i // 16 == 2773
    print(
        "First differing y",
        i // 16,
        *(struct.unpack_from("<d", p, i)[0].hex() for p in (pa, pb)),
    )


def first_point(a, b):
    """Find the first *retained* difference, even on a path of different length."""
    return next(
        (
            p // 16
            for p in range(0, min(len(a), len(b)), 16)
            if a[p : p + 16] != b[p : p + 16]
        ),
        min(len(a), len(b)) // 16,
    )


def isolate(case, rooms, libs, inputs, base, alternate):
    """Post-hoc intervention. Change only exp calls in the first different step.

    Follow the target, since a different step size can shift later call indices.
    Check argument bits again inside the hook. No saved points enter the integrator.
    """
    control, target = rooms[base], rooms[alternate]
    src_exp = linux_math_symbol(libs[base]["exp"], "exp", 1)

    def substitute(indices):
        trial = send(
            libs[base],
            *inputs,
            exchanges={k: (libs[alternate], target[2][k][1]) for k in indices},
        )

        for index in indices:
            name, args, result = trial[2][index]
            wanted = target[2][index]
            assert name == wanted[0] == "exp"
            assert tuple(map(pc.as_u64, (*args, result))) == tuple(
                map(pc.as_u64, (*wanted[1], wanted[2]))
            )
        return trial

    def matches(trial, expected):
        # Sent packets and all point bits, plus relative effect times.
        return trial[:2] == expected[:2] and trial[3] == expected[3]

    first = next(i for i, (x, y) in enumerate(zip(control[2], target[2])) if x != y)
    early = substitute([first])
    assert matches(early, control) and early[4:] == control[4:]
    del early
    print(base, "lost to rounding at", first)
    trial = control
    applied = []
    changed = []
    while not matches(trial, target):
        point = first_point(trial[1], target[1])
        assert 0 < point < len(target[4])
        assert not changed or changed[-1] < point
        changed.append(point)
        start, end = target[4][point - 1 : point + 1]
        add = []
        for k in range(start, end):
            name, args, out = target[2][k]
            if name == "exp" and src_exp(*args) != out:
                add.append(k)
        assert add and len(changed) <= 10
        if case == TWO and len(changed) == 1:
            assert add == [63452, 63454]
            for single in add:
                part = substitute([single])
                assert first_point(part[1], target[1]) == point
                y = struct.unpack_from("<d", part[1], point * 16 + 8)[0].hex()
                assert y == "0x1.8468b635eb39cp+3"
                print(base, "single", single, "y", y)
                del part
        print(base, "difference at", point, "swap", add)
        applied.extend(add)
        trial = substitute(applied)
    assert trial[4] == target[4]
    print(base, "matches", alternate, "using", applied, "on", changed)
    if case == CASE:
        if base == "host":
            assert applied == [85044, 87948, 90756] and changed == [3786, 3908, 4031]
        else:
            assert applied == [85044, 88284] and changed == [3786, 3931]
    else:
        assert applied == [
            63452,
            63454,
            65688,
            65690,
            71816,
            71818,
            74568,
            74570,
            83180,
            83182,
        ]
        assert changed == [2773, 2872, 2873, 3152, 3153, 3282, 3686, 3687]


def grade(binary, case, scoring, rooms, recorded):
    providers = {"host", "steam"}
    assert set(rooms) == providers
    assert set(recorded) == {(s, r) for s in providers for r in providers}
    path, cutoff, predictions, frozen = scoring
    with gzip.open(path, "rt", encoding="utf-8") as f:
        lines = list(f)
    bounds = list(islice(pc.windows(list(pc.read(path))), len(predictions)))
    jobs = [
        dict(prediction=pair, observed=lines[a : b + 1])
        for (a, b, _), pair in zip(bounds, predictions, strict=True)
    ]
    assert len(jobs) == case[1] + 1
    scores = pc.grade(binary, jobs)
    assert all(
        all(v == [True, i < case[1], i < case[1]] for v in pair)
        for i, pair in enumerate(scores)
    )
    a, b, _ = bounds[-1]
    assert a == cutoff
    actual = [json.loads(line)["event"] for line in lines[a : b + 1]]
    prediction = list(map(json.loads, predictions[-1][1]))
    assert (
        pn.fields(prediction, 0)
        == pn.fields(list(map(json.loads, frozen)), 0)
        == recorded["host", "host"][1]
    )
    old = json.loads((ph.OUT.parent / "recording_corpus.json").read_bytes())
    assert old["single_shooter_misses"] == [list(CASE)]
    target = pn.fields(actual, 0)
    (active,) = [
        m["FunctionActive"]["active_tick"] for m in actual if "FunctionActive" in m
    ]
    times = tuple(
        m["EffectInfo"]["start_tick"] - active for m in actual if "EffectInfo" in m
    )
    print("Capture", (a, b), "death and explosion vs active", times)
    if case == TWO:
        assert times == (36, 113, 129)
        for (source, rec), (path, fields) in recorded.items():
            diff = [
                k for k, x, y in zip(hn.FIELDS, fields, target, strict=True) if x != y
            ]
            print(source, "->", rec, "kept", len(path) // 16, "mismatch", diff)
            assert diff == (["pos_y"] if source == "host" else [])
            assert len(path) == 3883 * 16 and rooms[source][3] == times
            distance = abs(
                int.from_bytes(fields[-1], "little")
                - int.from_bytes(target[-1], "little")
            )
            assert distance == (1516 if source == "host" else 0)
        return
    assert times == (117, 135)
    host_path = recorded["host", "host"][0]
    assert host_path[8:16] != rooms["host"][1][8:16]  # one decode of start_y
    assert (
        abs(
            int.from_bytes(host_path[8:16], "little")
            - int.from_bytes(rooms["host"][1][8:16], "little")
        )
        == 1
    )
    for (s, r), (path, fields) in recorded.items():
        diff = [k for k, x, y in zip(hn.FIELDS, fields, target, strict=True) if x != y]
        print(
            s,
            "->",
            r,
            "kept",
            len(path) // 16,
            "mismatch",
            diff,
            "relative ticks",
            rooms[s][3],
        )
        expected = (
            ["end_x", "pos_x", "pos_y"]
            if s == "host"
            else ["end_x"]
            if r == "steam"
            else []
        )
        assert diff == expected and rooms[s][3] == (117, 136 if s == "host" else 135)
        assert len(path) // 16 == (
            4078 if r == "steam" else 4080 if s == "host" else 4079
        )
        if (s, r) == ("steam", "host"):
            assert path == host_path[:-16]

            def x(word):
                return struct.unpack("<d", word)[0]

            assert x(host_path[-16:-8]) < x(fields[4]) < x(fields[3])
            print("Clipping bracket", x(host_path[-16:-8]), x(fields[4]), x(fields[3]))


def locate(binary):
    """Recheck §165's unique-origin stratum without ranking any alternative."""
    jobs = [(p, i, r) for p in ph.snapshot() for i, r in pc.project(pc.read(p))]
    forecasts = pc.invoke(binary, "--predict", (r for _, _, r in jobs))
    keys, requests = [], []
    for (path, at, req), pair in zip(jobs, forecasts, strict=True):
        if "open" in req:
            opening = ph.Opening(pair)
            windows = {
                a: (j, b) for j, (a, b, _) in enumerate(pc.windows(list(pc.read(path))))
            }
            with gzip.open(path, "rt", encoding="utf-8") as f:
                lines = list(f)
        elif (
            at in windows
            and req["turn"]["shots"]
            and len(set(opening.origins(req["turn"]))) == 1
        ):
            j, end = windows[at]
            keys.append((path.name, j))
            requests.append(dict(prediction=pair, observed=lines[at : end + 1]))
    assert len(keys) == len(set(keys)) == len(requests) == 889
    scores = pc.grade(binary, requests)
    bad = [key for key, pair in zip(keys, scores, strict=True) if not pair[1][1]]
    assert len(scores) == 889 and bad == [CASE]
    print("§165 unique-origin batches", len(scores), "weighted mismatches", bad)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--libm231", type=Path)
    parser.add_argument(
        "--locate-only",
        action="store_true",
        help="recheck all 889 unambiguous §165 batches",
    )
    parser.add_argument(
        "--isolate",
        action="store_true",
        help="also substitute individual exp results on the first branch of each case",
    )
    args = parser.parse_args()
    if args.locate_only and args.isolate:
        parser.error("--locate-only excludes --isolate")
    if (
        not __debug__
        or os.environ.get("LD_PRELOAD")
        or os.environ.get("GW2_SETTLE_ORDER", "sample") != "sample"
    ):
        parser.error("enable assertions and unset LD_PRELOAD and GW2_SETTLE_ORDER")
    binary = args.binary.resolve(strict=True)
    if args.locate_only:
        return locate(binary)
    if not args.libm231:
        parser.error("need --libm231 for native checks")
    selections = [
        (case, branch, *plan(binary, case, branch))
        for case, branch in ((CASE, 0), (TWO, 0), (TWO, 1))
    ]
    host = Path("/usr/lib/libm.so.6").resolve(strict=True)
    assert hashlib.sha256(host.read_bytes()).hexdigest() == HOST_SHA
    libs = {
        "host": dict.fromkeys(IMPORTS, ct.CDLL(str(host))),
        "steam": dict.fromkeys(IMPORTS, Math(libm231=args.libm231).lib),
    }
    results = []
    for case, branch, inputs, scoring in selections:
        print("Case", case, "trial", branch)
        rooms = {name: send(lib, *inputs) for name, lib in libs.items()}
        (trace_diff if case == CASE else trace_second)(rooms["host"], rooms["steam"])
        for base, alternate in (("host", "steam"), ("steam", "host")):
            swapped = send(dict(libs[base], exp=libs[alternate]["exp"]), *inputs)
            expected = rooms[alternate]
            assert swapped[:2] == expected[:2] and swapped[3] == expected[3]
            print(
                base,
                "with",
                alternate,
                "exp matches",
                alternate,
                "path, packets and timing",
            )
            del swapped
            if args.isolate and branch == 0:
                isolate(case, rooms, libs, inputs, base, alternate)
        recorded = {}
        for source, (packets, path, calls, times, *_) in rooms.items():
            print(
                source,
                "sent",
                len(path) // 16,
                "calls",
                len(calls),
                "last",
                [x.hex() for x in struct.unpack("<dd", path[-16:])],
            )
            for rec, lib in libs.items():
                recorded[source, rec] = receive(lib, packets)
        results.append(
            (
                case,
                scoring,
                {k: (None, r[1], None, r[3]) for k, r in rooms.items()},
                recorded,
            )
        )
        del rooms, calls
        gc.collect()

    for case, scoring, rooms, recorded in results:
        grade(binary, case, scoring, rooms, recorded)


if __name__ == "__main__":
    main()
