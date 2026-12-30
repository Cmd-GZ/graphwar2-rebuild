#!/usr/bin/env python3
"""Follow both local leadership checks through a Linux GameSetup refresh.

Uses the real synthetic-room managers of setup_options_pair, two substitute
row buttons, a LineEdit, and an in-memory command queue. No socket or GUI.
A mode-button callback can hide the local player between checks. This is
an artificial read boundary, not a network event or an ordinary callback.
"""

import argparse
from collections import Counter
from hashlib import sha256
from pathlib import Path
from struct import unpack

from unicorn import UC_HOOK_MEM_WRITE
from command_path import sites
from game_client_oracle import HIGH
from linux_oracle import REPO_ROOT, SHA256, _require as check, emu
from player_machine import AX, DI, DX, IP, SI, SP, player_elf_machines
from result_authority_player import return_sites
from setup_options_pair import Setup
from setup_pair import EDITS, MUT, ROOM, TITLE, eq, q


class Screen(Setup):
    def run(self, method, **kw):
        eq(method, "ready")
        kw["present"] += (ROOM,)
        return super().run(method, **kw)

    def __init__(self, path):
        self.in_frame = self.keep = False
        super().__init__(path)
        m = self.m
        self.command = sites(m, False, path)[0]
        self.owners = {"R": self.refs[2], "P": self.refs[3]}
        for sym, key in [
            ("local_player", "L"),
            ("game_state", "G"),
            ("mode", "M"),
            ("turn", "T"),
        ]:
            name = "Graphwar" + "".join(w.title() for w in sym.split("_")) + "Manager"
            if self.original:
                [rc] = [p for _, a, _, p in m.registry if m.types[a][0] == name]
            else:
                rc = (
                    m.registered_module(
                        f"gw2_rebuild::graphwar_{sym}_manager::{name}", m.client
                    )
                    - 24
                )
            self.owners[key] = rc
        self.ports = {
            self.scene + 0x1F5: "cache",
            self.loader + 16: "X",
            self.backend + 16: "B",
        }
        for k, p in self.owners.items():
            self.ports[p + 16] = k
            if k != "R":
                self.ports[p] = k + "*"
        self.pcs = set()
        self.first = []
        self.notes = []
        self.install(
            m.rq(0x9BC170) if self.original else 0,
            "::LineEdit>::set_editable",
            self.edit,
        )
        self.install(0x3ED260, "::LineEdit>::set_text::<&str>", self.title)
        entry = (
            0x4C2B90
            if self.original
            else m.pick("::GraphwarSetupControl>::is_leader_local")
        )
        for pc in [0x4C2E23] if self.original else return_sites(m, entry):
            self.hook(pc, self.decision, True)
        for p in self.ports:
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=p, end=p)
        m.uc.ctl_flush_tb()
        eq(m.rd(self.scene + 8, 16), q(*EDITS[ROOM]))
        self.room = m.rd(self.scene, 24)

    def write(self, u, kind, p, n, value, _):
        if self.keep:
            k = self.ports[p]
            eq(n, 1 if k == "cache" else 8)
            self.notes.append((k, value))
            self.pcs.add((k, value, u.reg_read(IP)))

    def idle(self):
        eq(self.m.rq(self.backend + 16), 1)
        eq(self.m.rq(self.loader + 16), 0)
        for k, p in self.owners.items():
            eq(self.m.rq(p + 16), 0)
            if k != "R":
                eq(self.m.rq(p), 1)

    def log(self, *args):
        if self.in_frame and args == ("leader",):
            self.keep = True
            self.idle()
            u = self.m.uc
            eq(u.reg_read(DI), self.backend + 0x1F8)
            self.first.append(self.m.rq(u.reg_read(SP)))
            self.notes.append(("query",))
        elif self.keep and (
            args == ("find", "PlayerListContainer") or args[0] == "disabled"
        ):
            self.idle()
            self.notes.append(args)

    def decision(self, u):
        self.idle()
        eq(self.m.rq(u.reg_read(SP)), self.first[-1])
        self.notes.append(("decision", u.reg_read(AX) & 255))

    def edit(self, u):
        self.idle()
        eq(self.m.rd(u.reg_read(DI), 16), q(*EDITS[ROOM]))
        self.notes.append(("edit", u.reg_read(SI) & 255))

    def title(self, u):
        m = self.m
        state = self.owners["G"]
        eq(m.rd(u.reg_read(DI), 16), q(*EDITS[ROOM]))
        eq(m.rq(state + 16), MUT)
        eq(m.rq(self.backend + 16), 1)
        eq(m.rq(self.loader + 16), 0)
        p, n = u.reg_read(SI), u.reg_read(DX)
        eq((p, n), (m.rq(state + 32), m.rq(state + 40)))
        self.notes.append(("title", m.rd(p, n).decode()))

    def icon(self, u):
        super().icon(u)
        if self.keep:
            self.notes.append(("icon", self.writes[-1][0]))
            if self.flip is not None:
                eq(self.m.rq(self.owners["L"] + 16), 0)
                eq(self.m.rq(self.owners["P"] + 16), 0)
                eq(self.m.rq(self.owners["M"] + 16), 1)
                self.m.wr(self.owners["L"] + 40, q(self.flip))
                self.notes.append(("cut", self.flip))
                self.flip = None

    def begin(self, label):
        self.notes = []
        self.first = []
        self.flip = None
        self.label = label
        self.in_frame = True

    def end(self):
        self.keep = self.in_frame = False
        eq(self.m.rq(self.backend + 16), 0)
        eq(self.m.rq(self.loader + 16), 0)
        for p in self.owners.values():
            eq(self.m.rq(p + 16), 0)
        if self.original and self.first:
            eq(self.first, [0x4D44A2, 0x4D4D35][: len(self.first)])
        return tuple(self.notes)

    def process(self, label, *events, visible=True, box=True, flip=None):
        self.begin(label)
        self.m.wr(self.scene, self.room if box else bytes(24))
        local = self.owners["L"] + 40
        if flip is not None:
            eq(self.m.rq(local), 1)
            eq(self.m.u32(self.m.rq(local - 8)), 91)
            self.m.wr(local, q(1 - flip))
            self.flip = flip
        self.refresh(*events, visible=visible)
        if flip is not None:
            eq(self.flip, None)
            self.m.wr(local, q(1))
        return self.end()

    def force(self):
        self.begin("force")
        self.keep = True
        self.call(self.entries[TITLE], self.scene)
        return self.end()

    def start(self, absent=False):
        m = self.m
        command = b"start_game"
        addr = m.alloc(len(command))
        m.wr(addr, command)
        eq(m.rq(m.queue + 48), 0)
        self.begin("start")
        self.keep = True
        self.call(self.command, self.backend + 24, addr, len(command))
        eq(self.end(), ())
        if absent:
            eq(m.rq(m.queue + 48), 0)
            return ()
        cap, p, h, n = unpack("<4Q", m.rd(m.queue + 24, 32))
        eq(n, 1)
        check(h < cap)
        event = p + h * 72
        eq(m.rq(event), HIGH + 31)
        out = m.alloc(24)
        self.call(self.encode, out, event)
        data = m.rd(m.rq(out + 8), m.rq(out + 16))
        eq(data, b'{"GameStartRequest":{}}')
        self.call(self.pump, m.client + 8)
        eq(m.rq(m.queue + 48), 0)
        return data


def player(n, c=90):
    return {"PlayerInfo": {"player_id": n, "connection_id": c}}


def remove(n):
    return {"EntityRemoved": {"entity_id": n}}


def room(s):
    return {"GameNameInfo": {"game_name": s}}


def axis(mode):
    return {"AxisModeInfo": {"axis_mode": mode}}


def borrow(k, kind=1):
    return [("R", 1), (k + "*", 2), ("R", 0), (k, kind)]


def drop(k):
    return [(k, 0), (k + "*", 1)]


def query(leader):
    return [
        ("query",),
        *borrow("P"),
        *borrow("L"),
        *drop("L"),
        *drop("P"),
        ("decision", leader),
    ]


def text(name):
    if name is None:
        return []
    return [*borrow("G", -1), ("title", name), *drop("G")]


def frame(leader, reset, name, visible=True, box=True, flip=None, initial=False):
    if not visible:
        return ()
    seq = query(leader)
    if reset:
        seq.extend(
            [
                ("cache", leader),
                ("find", "PlayerListContainer"),
                ("disabled", 50, 1 - leader),
                ("disabled", 51, 1 - leader),
            ]
        )
    seq.extend([("X", 1), *borrow("M"), *borrow("T")[:-1]])
    if flip is not None:
        seq.extend([("icon", "AxisModeButton"), ("cut", flip)])
    seq.extend([("T", 1), ("T", 0)])
    if initial:
        seq.append(("icon", "TurnModeButton"))
    seq.extend([("T*", 1), *drop("M"), ("X", 0)])
    if box:
        second = leader if flip is None else flip
        seq.extend([*query(second), ("edit", second)])
        if not second:
            seq.extend(text(name))
    seq.extend([("X", 1), ("X", 0), ("X", 1), ("X", 0), ("B", 0)])
    return tuple(seq)


def test(path):
    g = Screen(path)
    out = {}

    def sample(label, leader, reset, name, *events, initial=False, **kw):
        observed = g.process(label, *events, **kw)
        eq(g.leader(), leader)
        eq(observed, frame(leader, reset, name, initial=initial, **kw))
        out[label] = observed

    def forced(label, name):
        out[label] = g.force()
        eq(out[label], (("B", 1), *text(name), ("B", 0)))

    a, b = "Room A", "Rm 七"
    sample("empty", 0, True, a, room(a), initial=True)
    out["start-empty"] = g.start()
    sample(
        "guest",
        0,
        False,
        a,
        {"NewConnection": {"connection_id": 90}},
        player(94, 89),
        player(91),
    )
    out["start-guest"] = g.start()
    sample("firstrow", 0, True, a, {"TeamInfo": {"entity_id": 91, "team": "Team1"}})
    sample("repeat", 0, False, a)
    sample("hidden", 0, False, b, remove(94), room(b), visible=False)
    sample("now-local", 1, True, b)
    forced("force-local", b)
    out["start-local"] = g.start()
    sample("late-guest", 1, False, b, axis("OnlyMain"), flip=0)
    sample("late-leader", 0, True, b, axis("EveryFive"), flip=1)
    sample("next", 1, True, b)
    sample("no-room", 0, True, b, player(92, 88), box=False)
    forced("force-absent", None)
    sample("again", 0, False, b)
    forced("force-guest", b)
    sample("host", 1, True, b, remove(92))
    # Tear down only the harness backend client slot. No drop, no traffic.
    g.m.wr(g.backend + 0x1F8, bytes(72))
    out["no-client"] = g.process("no-client")
    eq(out["no-client"], ())
    eq(g.leader(), 1)
    forced("force-no-client", None)
    out["start-no-client"] = g.start(absent=True)
    return out, g.pcs


def negative(gold):
    for case, key, wrong in [
        ("empty", ("P", 1), ("L", 1)),
        ("firstrow", ("disabled", 51, 1), None),
        ("late-guest", ("edit", 0), ("edit", 1)),
        ("late-leader", ("edit", 1), ("edit", 0)),
        ("force-local", ("G", -1), ("G", 1)),
        ("again", ("title", "Rm 七"), None),
        ("force-absent", ("B", 0), ("title", "")),
        ("start-guest", b"Request", b"Reject"),
    ]:
        src = gold[case]
        if isinstance(src, bytes):
            altered = src.replace(key, wrong)
        else:
            idx = src.index(key)
            altered = src[:idx] + (() if wrong is None else (wrong,)) + src[idx + 1 :]
        try:
            eq(altered, src)
        except AssertionError:
            continue
        raise AssertionError(case)
    print("negative: 8 trace mutations rejected")


def scene():
    scene = REPO_ROOT / "client/scenes/screens/game_setup.tscn"
    eq(scene.read_bytes(), (REPO_ROOT / "re/recovered-src/GameSetup.tscn").read_bytes())
    lines = scene.read_text().splitlines()

    def node(name):
        [idx] = [
            i
            for i, line in enumerate(lines)
            if line.startswith(f'[node name="{name}" ')
        ]
        return idx, lines[idx].split('parent="')[1].split('"')[0] + "/" + name

    _, rows = node("PlayerListContainer")
    i, button = node("StartButton")
    check(not button.startswith(rows + "/"))
    eq(lines[i + 1], 'input_text = "start_game"')


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--player", type=Path, action="append", required=True)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--trace", action="store_true")
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    check(__debug__, "run without -O")
    eq(sha256(Path(emu.SO).read_bytes()).hexdigest(), SHA256)
    check(
        all(v == 62 for v in player_elf_machines(args.player).values()),
        "Linux x86-64 only",
    )
    scene()
    for path in [None, *args.player]:
        got, pcs = test(path)
        if path is None:
            gold = got
        else:
            eq(got, gold)
        digest = sha256((path or Path(emu.SO)).read_bytes()).hexdigest()
        counts = Counter(
            k[0] if isinstance(k, tuple) else "start"
            for val in got.values()
            for k in (val if isinstance(val, tuple) else [val])
        )
        print(digest, len(got), "cases", dict(counts))
        if args.trace:
            for label, trace in got.items():
                print(label, trace)
            print(
                "writes",
                " ".join(f"{k}={value}@{pc:#x}" for k, value, pc in sorted(pcs)),
            )
    if args.negative:
        negative(gold)


if __name__ == "__main__":
    main()
