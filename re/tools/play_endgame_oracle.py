#!/usr/bin/env python3
"""Run the Linux end-game panel with the original client, event stream and managers.

Substitute only the Godot lookup, label, visibility, texture and drop edges
in successful runs. The result byte and synthetic texture tables are inputs.
Fault tests withhold one control or manager at a time.
"""
import argparse
import struct

from unicorn.x86_const import UC_X86_REG_RAX as AX

from play_screen_process_oracle import Panel, DI, SI, DX, CX, R8, initial
from setup_rows_oracle import Rows


MANAGERS = dict(LocalPlayer=0x46c430, ComputerPlayer=0x46b460,
                Team=0x46b8b0, Turn=0x46b740, GameState=0x46be70,
                Player=0x46a490, PlanePos=0x46ad30, Graphics=0x46a8e0)
ICONS = ["SkinIcon", "FaceIcon", "HatIcon"]
FULL = ["yellow", "regular_eyes", "soldier_helmet"]
OTHER = ["green", "no_face", "no_hat"]


class Missing(Exception):
    pass


class Popup(Panel):
    def __init__(self, missing=0):
        super().__init__()
        self.wr(self.ctrl + 24, struct.pack("<2Q", 44, 45))
        self.nodes = {44: "Root"}
        self.missing = missing
        self.tnames = {888: "empty_set"}
        self.wr(self.loader + 0x2a8, struct.pack("<2Q", 888, 889))
        for i, keys in enumerate(zip(FULL, OTHER, strict=True)):
            Rows.texture_table(self, 0x150 + 48*i, keys)
        for addr in (0x4068f0, 0x407580):
            self.hook(addr, lambda _: 0)
        for addr in (0x447d10, 0x447e20):
            self.hook(addr, self.parent)
        for addr in (0x3acb00, 0x3ac770):
            self.hook(addr, self.lookup)
        self.hook(0x3ec410, self.label)
        self.hook(self.rq(0x9ba978), self.visible)
        self.hook(self.rq(0x9baa78), self.nil)
        self.hook(self.rq(0x9baff0), self.variant)
        self.hook(0x3a01a0, self.apply)
        self.hook(self.rq(0x9ba870), self.failed)
        table = self.rq(0x9ba6b0)
        self.wq(table + 0x418, 0x4066c0)
        for key, pc in MANAGERS.items():
            assert key in self.cells
            if key not in ("Turn", "GameState"):  # Traced by Panel.
                self.trace(pc, lambda uc, addr, n=key: self.event("get:" + n))
        self.trace(0x3c2120, lambda uc, pc: self.event("team", uc.reg_read(SI)))
        self.trace(0x3c66a0, lambda uc, pc: self.event("positions"))
        self.trace(0x4be6e0, lambda uc, pc: self.event("overview"))
        self.trace(0x3db3e0, self.icon_entry)
        self.trace(0x3d9000, lambda uc, pc: self.event("tie"))

    def parent(self, uc):
        p = uc.reg_read(SI)
        self.wr(uc.reg_read(DI), struct.pack("<3Q", 0, p, p + 1))

    def lookup(self, uc):
        name = self.rd(uc.reg_read(CX), uc.reg_read(R8)).decode()
        parent = self.nodes[uc.reg_read(SI)]
        self.event("find", parent, name)
        self.n += 1
        handle = 100 + self.n
        self.nodes[handle] = name
        result = struct.pack("<3Q", 1, handle, handle + 1)
        self.wr(uc.reg_read(DI), bytes(24) if self.missing == self.n else result)

    def label(self, uc):
        text = self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode()
        self.event("text", self.nodes[self.rq(uc.reg_read(DI))], text)

    def visible(self, uc):
        self.event("show", self.nodes[self.rq(uc.reg_read(DI))], uc.reg_read(SI) & 1)

    def nil(self, uc):
        self.tex = None

    def variant(self, uc):
        self.tex = self.tnames[self.rq(uc.reg_read(SI))]

    def apply(self, uc):
        assert self.rd(uc.reg_read(DX), uc.reg_read(CX)) == b"set_texture"
        self.event("set", self.nodes[self.rq(uc.reg_read(SI))], self.tex)

    def icon_entry(self, uc, pc):
        assert uc.reg_read(CX) == self.modules
        self.event("icon", uc.reg_read(SI), uc.reg_read(DX))

    def failed(self, uc):
        p, n, line, col = struct.unpack("<2Q2I", self.rd(uc.reg_read(DI), 24))
        raise Missing(self.rd(p, n).decode(), line, col)

    def update(self, winner):
        self.wr(self.cells["GameState"] + 0x137, bytes([winner]))
        self.events.clear()
        self.n = 0
        self.logging = True
        try:
            self.invoke_sparse(0x3da130, self.ctrl, self.client)
        finally:
            self.logging = False
        assert not self.active(), self.active()
        return self.events.copy()


def player(pid, team, names=FULL):
    yield "PlayerInfo", dict(player_id=pid, connection_id=pid+17)
    if team:
        yield "TeamInfo", dict(entity_id=pid, team=f"Team{team}")
    for kind, name in zip(("Skin", "Face", "Hat"), names, strict=True):
        if name is not None:
            yield kind+"GraphicsInfo", dict(entity_id=pid, graphics_str=name)


def position(pid, team):
    if team:
        yield "TeamInfo", dict(entity_id=pid, team=f"Team{team}")
    yield "PosInfo", dict(entity_id=pid, pos_x=1., pos_y=2., radius=.5)


def writes(events):
    return [row for row in events if row[0] in ("text", "set", "show")]


def check_missing(winner, location, *, missing=0, site=None, reference=()):
    p = Popup(missing)
    p.feed(list(initial()))
    if site:
        op, rel = struct.unpack("<Bi", p.rd(site, 5))
        assert op == 0xe8 and site + 5 + rel in MANAGERS.values()
        p.trace(site + 5, lambda uc, pc: uc.reg_write(AX, 0))
    try:
        p.update(winner)
    except Missing as exc:
        path = "src/graphwar_game_client.rs" if site else "src/graphwar_play_screen_control.rs"
        assert exc.args == (path, *location), (missing, site, exc.args)
        if missing:
            assert p.n == missing and p.events[-1][0] == "find"
            upto = [i for i, row in enumerate(reference) if row[0] == "find"][missing-1]
            assert p.events[-1] == reference[upto]
            assert writes(p.events) == writes(reference[:upto])
        else:
            # The graphics getter is reached before the winner slot becomes visible.
            assert len(writes(p.events)) == (0 if site == 0x3da29e else 42)
        return
    raise AssertionError((missing, site, location))


def check_header(events, winner, local=(), human=()):
    start = [
        ("find", ("Root", "TeamVictoryLabel"), {}),
        ("find", ("Root", "SelfVictoryLabel"), {}),
        ("overview", (), {}),
    ]
    start.extend(("get:" + key, (), {"modules": 1})
                 for key in ("LocalPlayer", "ComputerPlayer", "Team", "Turn"))
    start.extend(("team", (pid,), {"LocalPlayer": 1, "Team": 1}) for pid in local)
    start.append(("get:GameState", (), {"modules": 1}))
    if winner == 3:
        assert events == start
        return []
    state = {"GameState": 1}
    team = ["Team 1 Victory!", "Team 2 Victory!", "Tie!"][winner]
    own = ""
    if winner == 2:
        own = "YOU DID NOT WIN"
    elif len(human) == 1:
        own = "YOU WON" if winner in human else "YOU lOST"
    start.extend([("text", ("TeamVictoryLabel", team), state),
                  ("text", ("SelfVictoryLabel", own), state)])
    for index in range(1, 11):
        slot = f"VictoryPlayerContainer{index}"
        start.append(("find", ("Root", slot), state))
        start.extend(("find", (slot, child), state) for child in ICONS)
        start.append(("show", (slot, 0), state))
        start.extend(("set", (icon, None), state) for icon in ICONS)
    start.extend(("get:" + key, (), dict(state, modules=1)) for key in ("Player", "Team"))
    for got, expected in zip(events[:len(start)], start, strict=True):
        assert got == expected, (got, expected)
    return events[len(start):]


def check_icon(events, owner, pid, slot=1, looks=FULL):
    guards = {"GameState": 1, "Team": 1, owner: 1}
    name = f"VictoryPlayerContainer{slot}"
    tie = pid is None
    seq = [("tie", (), guards) if tie else ("icon", (pid, slot), guards),
           ("find", ("Root", name), guards)]
    seq.extend(("find", (name, child), guards) for child in (ICONS[:1] if tie else ICONS))
    if not tie:
        seq.append(("get:Graphics", (), dict(guards, modules=1)))
        guards = dict(guards, Graphics=1)
    seq.append(("show", (name, 1), guards))
    for icon, key in zip(ICONS, looks, strict=True):
        if key:
            seq.extend([("clone", (key,), dict(guards, loader=1)),
                        ("set", (icon, key), dict(guards, loader=1))])
    for got, expected in zip(events[:len(seq)], seq, strict=True):
        assert got == expected, (got, expected)
    return events[len(seq):]


def update(p, winner, local=(), human=()):
    events = p.update(winner)
    normalized = [(k, (p.tnames[a[0]],) if k == "clone" else a, guards)
                  for k, a, guards in events]
    return check_header(normalized, winner, local, human)


def headers():
    from itertools import product
    p = Popup()
    p.feed([*player(7, 1), *player(8, 2, OTHER)])
    count = 0
    for local in ([], [7], [8], [7, 8]):
        for bots, winner in product(([], [7], [8], [7, 8]), range(4)):
            p.players(local, bots)
            tail = update(p, winner, local, {i - 7 for i in set(local) - set(bots)})
            required = {0: [7], 1: [8], 2: [], 3: []}[winner]
            assert [args[0] for k, args, _ in tail if k == "icon"] == required
            assert sum(k == "tie" for k, _, _ in tail) == (winner == 2)
            assert not any(k == "get:PlanePos" for k, _, _ in tail)
            count += 1
    print(f"Popup: {count} outcome, local and bot combinations")


def visuals():
    from itertools import product
    cases = [[name if flag else None for name, flag in zip(FULL, bits)]
             for bits in product((True, False), repeat=3)]
    cases.extend([["skins/yellow", "faces/regular_eyes", "hats/soldier_helmet"],
                  [" yellow", "regular_eyes ", "soldier_helmet\n"],
                  ["", "", ""], ["green", "missing", "soldier_helmet"]])
    for names in cases:
        p = Popup()
        p.feed([*player(7, 1, names), *position(22, 1)])
        tail = update(p, 0)
        assert tail[0] == ("team", (7,), {"GameState": 1, "Team": 1, "Player": 1})
        valid = [name if name in group else None
                 for name, group in zip(names, zip(FULL, OTHER), strict=True)]
        assert not check_icon(tail[1:], "Player", 7, looks=valid)
    p = Popup()
    roster = {pid: (FULL if pid % 2 else OTHER) for pid in range(20, 30)}
    p.feed([event for pid, names in roster.items() for event in player(pid, 1, names)])
    tail = update(p, 0)
    seen = set()
    for i in range(1, 11):
        key, (pid,), guards = tail[0]
        assert key == "team" and guards == {"GameState": 1, "Team": 1, "Player": 1}
        assert pid in roster and pid not in seen
        seen.add(pid)
        tail = check_icon(tail[1:], "Player", pid, i, roster[pid])
    assert not tail and seen == roster.keys()
    print(f"Popup: {len(cases)} exact key cases and ten ordered winner slots")


def fallback():
    p = Popup()
    p.feed([*player(7, 2), *player(8, None), *position(15, 1),
            *position(16, 1), *position(17, None)])
    tail = update(p, 0)
    assert {row[1][0] for row in tail[:2] if row[0] == "team"} == {7, 8}
    assert tail[2:4] == [
        ("get:PlanePos", (), {"GameState": 1, "modules": 1}),
        ("positions", (), {"GameState": 1, "PlanePos": 1})]
    eligible = [args[0] for key, args, _ in tail[4:] if key == "team" and args[0] in (15, 16)]
    assert len(eligible) == 1
    i = next(i for i, row in enumerate(tail) if row[0] == "icon")
    assert not check_icon(tail[i:], "PlanePos", eligible[0], looks=[None]*3)
    for owner in ("Player", "PlanePos", None):
        p = Popup()
        p.feed([*player(7, 1 if owner == "Player" else None),
                *position(21, 1 if owner == "PlanePos" else None)])
        tail = update(p, 2)
        assert any(k == "positions" for k, *_ in tail) == (owner != "Player")
        if owner:
            index = next(i for i, row in enumerate(tail) if row[0] == "tie")
            assert not check_icon(tail[index:], owner, None, looks=["empty_set", None, None])
        else:
            assert not any(k in ("tie", "icon", "show") for k, *_ in tail)
    print("Popup: first matching position, player tie, position tie and no team")


def main():
    if not __debug__:
        raise SystemExit("Enable assertion checks")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.parse_args()
    headers()
    visuals()
    fallback()
    for site in (0x3da29e, 0x3dab03, 0x3dab3a, 0x3dad03, 0x3db780):
        check_missing(0, (152, 49), site=site)
    p = Popup()
    p.feed(list(initial()))
    win, tie = p.update(0), p.update(2)
    slot = [(219, 129), (220, 124), (221, 124), (222, 122)]
    icon = [(233, 125), (234, 120), (235, 120), (236, 118)]
    for n, loc in enumerate([(119, 127), (120, 127)] + slot * 10 + icon, 1):
        check_missing(0, loc, missing=n, reference=win)
    for n, loc in enumerate([(265, 125), (266, 120)], 43):
        check_missing(2, loc, missing=n, reference=tie)
    print("Popup: 5 missing manager and 48 missing widget cases")


if __name__ == "__main__":
    main()
