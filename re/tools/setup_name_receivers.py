#!/usr/bin/env python3
"""Match incoming setup names to their actual receiving row before leader checks.

A synthetic transport and one stable Label handle per row replace Godot. Name,
player and setup maps, both receive queues and setup refresh run as machine code.
"""

import argparse
from collections import Counter
import gc
from hashlib import sha256
import json
import re
from pathlib import Path
from unittest.mock import patch

from linux_oracle import LinuxOracle, REF_DIR, REPO_ROOT, SHA256, emu, _require as check
from player_machine import CX, DI, R8, SI, SP, player_elf_machines
from server_connection_oracle import frame
from setup_receive_order import Burst
from setup_pair import q


class Labels(Burst):
    def __init__(self, path):
        self.labels = {}
        self.owners = {}
        self.shown = {}
        self.calls = []
        self.swap = False
        self.sites = set()
        super().__init__(path)
        self.slots = 5

    def node(self, u):
        name = self.text(u, CX, R8)
        if name != "PlayerNameLabel":
            return super().node(u)
        out = u.reg_read(DI)
        row = self.nodes[u.reg_read(SI)]
        super().node(u)
        # The original probe creates a new stand-in each time; keep the
        # same handle for repeated searches inside the same entry.
        label = self.labels.setdefault(row, self.m.rq(out + 8))
        check(self.owners.setdefault(label, row) == row)
        self.shown.setdefault(row, "")
        if self.swap:
            check(len(self.labels) == 2)
            (label,) = (p for owner, p in self.labels.items() if owner != row)
        self.m.wr(out + 8, q(label))
        self.calls.append(("lookup", row))

    def log(self, *args):
        u = self.m.uc
        if args[0] == "name":
            ident = u.reg_read(DI) & 0xFFFFFFFF
            row = self.nodes[u.reg_read(SI)]
            self.calls.append(("update", row, ident))
        if args[0] == "write":
            label = self.m.rq(u.reg_read(DI))
            owner = self.owners[label]
            self.calls.append(("set", owner, args[1]))
            self.shown[owner] = args[1]
            if self.original:
                self.sites.add(self.m.rq(u.reg_read(SP)))
        return super().log(*args)

    def names(self):
        m = self.m
        table = self.refs[7] + 48
        names = {}
        for bucket in LinuxOracle.buckets(m, table, 32):
            pid = m.u32(bucket)
            cap, start, n = (m.rq(bucket + i) for i in (8, 16, 24))
            check(pid not in names and n <= cap <= 1024 and start)
            names[pid] = bytes(m.rd(start, n)).decode() if n else ""
        check(len(names) == m.rq(table + 24))
        return names

    def roster(self):
        m = self.m
        pmap = self.refs[3] + 48
        tmap = m.rq(self.refs[4] + 48) + 24
        players = {m.u32(p): m.u32(p + 4) for p in LinuxOracle.buckets(m, pmap, 8)}
        teams = {m.u32(p): 1 + m.rd(p + 4, 1)[0] for p in LinuxOracle.buckets(m, tmap, 8)}
        check(m.rq(pmap + 24) == len(players) and m.rq(tmap + 24) == len(teams))
        check(set(teams.values()) <= {1, 2}, teams)
        return players, teams

    def show(self, key, *bursts):
        seq = [self.turn(buf) for buf in bursts]
        players, teams = self.roster()
        names = self.names()
        self.calls = []
        # Capture an immutable trace. During the next receive cycle shared
        # getter probes may append unrelated calls to the same hook list.
        events = tuple(self.step([]))
        check(events[-1][2] == ("leader",), key)
        check(names == self.names() and (players, teams) == self.roster(), key)
        rows = {}
        for team, off in enumerate((0x170, 0x1A0), 1):
            count = 0
            for bucket in LinuxOracle.buckets(self.m, self.scene + off, 24):
                pid = self.m.u32(bucket)
                check(pid not in rows)
                row = self.nodes[self.m.rq(bucket + 8)]
                rows[pid] = (team, row, self.shown[row])
                count += 1
            check(count == self.m.rq(self.scene + off + 24))
        check(
            {pid: row[0] for pid, row in rows.items()}
            == {pid: teams[pid] for pid in players.keys() & teams.keys()}
        )
        return dict(
            key=key,
            turns=seq,
            pending=len(self.buf),
            names=names,
            rows=rows,
            players=players,
            teams=teams,
            calls=self.calls,
            trace=events,
        )


def verify(s):
    seen, expected = set(), []
    for op in s["calls"]:
        if op[0] != "update":
            continue
        _, row, pid = op
        check(pid not in seen and row == s["rows"][pid][1], (s["key"], op, s["rows"]))
        seen.add(pid)
        expected.extend([op, ("lookup", row)])
        if pid in s["names"]:
            expected.append(("set", row, s["names"][pid]))
    check(seen == set(s["rows"]), s["key"])
    check(s["calls"] == expected, ("receiver", s["key"], s["calls"], expected))


def player(i, connection=None):
    return frame("PlayerInfo", player_id=i, connection_id=91 + i if connection is None else connection)


def name(i, text):
    return frame("NameInfo", entity_id=i, name=text)


def team(i, number):
    return frame("TeamInfo", entity_id=i, team=f"Team{number}")


def gone(i):
    return frame("EntityRemoved", entity_id=i)


def unteam(i):
    return frame("RemoveTeam", entity_id=i)


def controls(path):
    sim = Labels(path)
    both = player(7) + team(7, 1) + player(8) + team(8, 2)
    a = sim.show("twins", both + name(7, "same") + name(8, "same"))
    verify(a)
    normal = sim.show("normal")
    verify(normal)
    sim.swap = True
    crossed = sim.show("crossed")
    check(normal["trace"] == crossed["trace"], "old trace must be indistinguishable")
    check(normal["rows"] == crossed["rows"] and normal["names"] == crossed["names"])
    try:
        verify(crossed)
    except AssertionError as err:
        check(err.args[0][0] == "receiver", err)
    else:
        raise AssertionError("crossed writes escaped check")
    print("Rejected swapped label handles on two equal names; legacy trace and shown text identical")


def cases():
    mid = name(8, "二号")
    cut = mid.index("二".encode()) + 1
    yield "unassigned", player(7) + player(8) + frame("BotAdded", player_id=8, connection_id=99, level=3)
    yield "team2+name-early", team(8, 2) + name(7, "同名")
    yield "twins", name(8, "同名") + team(7, 1)
    yield "partial-utf8", name(7, "Alpha") + mid[:cut]
    yield "distinct", mid[cut:]
    yield ("stable",)
    yield "swap", team(7, 2) + team(8, 1)
    yield "same-team", team(8, 2)
    yield "late-rename", name(7, "") + name(8, "Alpha")
    yield "both-named", name(7, "旧") + name(8, "旧")
    yield "no-visible-gap", gone(7), player(7, 42) + team(7, 2)
    yield "other-renamed", name(8, "new")
    yield "clear-explicit", name(7, "")
    yield "before-gap", name(7, "old")
    yield "gap", gone(7)
    yield "again", player(7, 52) + team(7, 2)
    yield "new-name", name(7, "new")
    yield "no-team", unteam(7)
    yield "renamed-unassigned", name(7, "later")
    yield "team-back", team(7, 1)
    yield "unassigned-between-refreshes", unteam(7), team(7, 1)
    yield "one-turn", gone(7) + player(7, 88) + team(7, 1) + name(7, "X")
    yield "confirm", player(7, 88) + team(7, 1)
    yield "finish", gone(7) + gone(8)


def run(path, trace):
    sim = Labels(path)
    frames = {}
    counts = Counter()
    for key, *bursts in cases():
        s = sim.show(key, *bursts)
        verify(s)
        check(key not in frames)
        frames[key] = s
        counts.update(c[0] for c in s["calls"])
        if trace:
            print(key, s["pending"], s["players"], s["teams"], s["names"], s["rows"], s["calls"])
    check(counts == {"update": 39, "lookup": 39, "set": 34}, counts)
    check(sum(len(s["trace"]) for s in frames.values()) == 6058)
    if path is None:
        check(sim.sites == {0x4C202D})
    check(len(frames) == 24)
    check({key: s["pending"] for key, s in frames.items() if s["pending"]} == {"partial-utf8": 38})
    check(frames["unassigned"]["rows"] == {})
    check(frames["team2+name-early"]["rows"] == {8: (2, "row1", "")})
    check(frames["twins"]["rows"] == {7: (1, "row2", "同名"), 8: (2, "row1", "同名")})
    check(frames["partial-utf8"]["names"] == {7: "Alpha", 8: "同名"})
    check(frames["distinct"]["names"] == {7: "Alpha", 8: "二号"})
    check(frames["swap"]["rows"] == {7: (2, "row4", "Alpha"), 8: (1, "row3", "二号")})
    check(frames["no-visible-gap"]["names"] == {8: "旧"})
    check(frames["other-renamed"]["rows"] == {7: (2, "row4", "旧"), 8: (2, "row5", "new")})
    check(frames["clear-explicit"]["rows"][7] == (2, "row4", ""))
    check(frames["again"]["rows"][7] == (2, "row6", ""))
    check(frames["renamed-unassigned"]["names"] == {7: "later", 8: "new"})
    check(7 not in frames["renamed-unassigned"]["rows"])
    check(frames["team-back"]["rows"][7] == (1, "row7", "later"))
    check(frames["one-turn"]["rows"] == {8: (2, "row5", "new")})
    check(frames["confirm"]["rows"][7] == (1, "row8", ""))
    check(frames["finish"]["rows"] == {})
    print(
        len(frames),
        "setup frames",
        dict(counts),
        sum(len(s["trace"]) for s in frames.values()),
        "trace entries",
    )
    return frames


def census(path, gap):
    sim = Labels(path)
    # The separate 24-step run exercises five slots. Avoid unrelated slot work in the byte sweep.
    sim.slots = 0
    stream = gone(7) + player(7, 48) + team(7, 2)
    check((len(gone(7)), len(player(7, 48)), len(team(7, 2)), len(stream)) == (35, 51, 45, 131))
    seed = player(7, 42) + team(7, 2) + name(7, "old") + player(8) + team(8, 1) + name(8, "peer")
    counts = Counter()
    traces = []
    for n in range(len(stream) + 1):
        steps = []

        def take(key, *bursts):
            record = sim.show(key, *bursts)
            verify(record)
            steps.append(record)
            return record

        before = take("seed", seed)
        old = before["rows"][7]
        check(old[0] == 2 and old[2] == "old")
        check(before["players"] == {7: 42, 8: 99})
        if gap:
            middle = take("middle", stream[:n])
            partial = n - max(x for x in (0, 35, 86, 131) if x <= n)
            check(middle["pending"] == partial and (7 in middle["rows"]) == (n < 35), n)
            end = take("end", stream[n:])
            turns = middle["turns"] + end["turns"]
        else:
            end = take("end", stream[:n], stream[n:])
            turns = list(end["turns"])
        # The constructor advances twice. Every fifteenth sample the
        # first receive also queues TickRequest after remote delivery.
        if n % 15 == 14:
            tokens = turns[0].split()
            check(tokens[1 + int(n >= 35) + int(n >= 86)] == "Q1", (n, turns))
            turns[0] = " ".join(t for t in tokens if t != "Q1")
            check(tokens.count("Q1") == 1)
        follow = take("only-player", player(7, 68))
        check(follow["turns"] == ["Q0 R13 Q13"], (n, follow["turns"]))
        check(not end["pending"] and not follow["pending"])
        check(all(step["rows"][8] == before["rows"][8] for step in steps))
        check(end["names"] == follow["names"] == {8: "peer"})
        check(end["players"] == ({7: 48, 8: 99} if 35 <= n < 86 else {8: 99}), n)
        check(follow["players"] == {7: 68, 8: 99})
        teams = {7: 2, 8: 1} if 35 <= n < 131 else {8: 1}
        check(end["teams"] == follow["teams"] == teams, (n, end["teams"]))
        final = end["rows"].get(7)
        after = follow["rows"].get(7)
        if 35 <= n < 86:
            check(turns == ["Q0 R14 Q14 Q25 Q6", "Q0 R13 R24 Q13 Q24"], (n, turns))
            check(final == after and final[0] == 2)
            if gap:
                check(final[1] != old[1] and final[2] == "")
                counts["new"] += 1
            else:
                check(final == old)
                counts["retained"] += 1
        elif 86 <= n < 131:
            check(turns == ["Q0 R14 R13 Q14 Q13 Q25 Q6", "Q0 R24 Q24"], (n, turns))
            check(final is None and after[0] == 2 and after[1] != old[1] and after[2] == "")
            counts["team-only"] += 1
        else:
            entire = "Q0 R14 R13 R24 Q14 Q13 Q24 Q25 Q6"
            check(turns == (["Q0", entire] if n < 35 else [entire, "Q0"]), (n, turns))
            check(final is after is None)
            counts["absent"] += 1
        traces.append(sha256(json.dumps(steps, sort_keys=True).encode()).digest())
    check(counts == {"new" if gap else "retained": 51, "team-only": 45, "absent": 36})
    print(f"132 cuts, middle refresh {gap}: {dict(counts)}", sha256(b"".join(traces)).hexdigest())
    return traces


def exercise(path, trace):
    controls(path)
    gc.collect()
    frames = run(path, trace)
    gc.collect()
    marks = []
    for gap in (False, True):
        marks.append(census(path, gap))
        gc.collect()
    return frames, marks


def check_scenes():
    # Only the model's initial value is inferred. The two stored scenes
    # do not supply any initial text for the label.
    for team_no in (1, 2):
        name = f"team{team_no}_entry.tscn"
        original = (REPO_ROOT / "re/recovered-src" / name).read_bytes()
        client = REPO_ROOT / "client"
        check(original == (client / "scenes/screens" / name).read_bytes(), name)
        check(
            (client / (name + ".remap")).read_text().splitlines()
            == ["[remap]", "", f'path="res://scenes/screens/{name}"']
        )
        labels = [
            block.split("\n[", 1)[0]
            for block in original.decode().split("[node ")
            if block.startswith('name="PlayerNameLabel" ')
        ]
        check(len(labels) == 1 and 'type="Label"' in labels[0].splitlines()[0], name)
        check(not re.search(r"(?m)^\s*text\s*=", labels[0]), name)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", required=True)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    check_scenes()
    images = player_elf_machines(args.player)
    check(all(arch == 62 for arch in images.values()), "Linux x86_64 player required")
    ref = REF_DIR / "game/libgraphwarrust.so"
    check(sha256(ref.read_bytes()).hexdigest() == SHA256)
    print("Linux original", SHA256)
    with patch.object(emu, "SO", str(ref)):
        a, marks = exercise(None, args.trace)
        for path in images:
            b, other = exercise(path, args.trace)
            check(a.keys() == b.keys())
            for key in a:
                check(a[key] == b[key], (path, key))
            for gap, (xs, ys) in enumerate(zip(marks, other, strict=True)):
                for n, (x, y) in enumerate(zip(xs, ys, strict=True)):
                    check(x == y, (path, gap, n))
    print("PASS Linux setup label receivers, 1 original and", len(images), "player builds")


if __name__ == "__main__":
    main()
