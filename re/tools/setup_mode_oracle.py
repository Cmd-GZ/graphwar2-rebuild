#!/usr/bin/env python3
"""Run Linux setup frames and forced title writes with real mode and state managers.

The scene controls and texture handles are substitutes. Registration, event
decoding, state updates, hash table probes and control flow run in the image.
"""
import argparse
import itertools
import struct

from setup_control_oracle import DI, DX, SI
from setup_messages_oracle import Messages

MODES = (
    ("AxisModeButton", 0x47dc00, 0x1f7, "Axis", ("NoAxis", "OnlyMain", "EveryFive", "EveryUnit")),
    ("FunctionModeButton", 0x47e020, 0x1f0, "Function", ("NormalFunction", "DiffEqFunction")),
    ("TurnModeButton", 0x47e020, 0x1f1, "Turn", ("SequentialTurns", "SimultaneousTurns")),
    ("TurnTimeButton", 0x47dd60, 0x1f8, "Time", ("Timer30s", "Timer1m", "Timer2m",
                                              "Timer3m", "Timer5m", "TimerInf")),
)
FLAGS = [flag for _, _, flag, _, _ in MODES] + [0x1f2]
OPTIONS = [name for name, *_ in MODES] + ["LockButton"]


def packets(values, title):
    events = [{name+"ModeInfo": {name.lower()+"_mode": variants[v]}}
              for (_, _, _, name, variants), v in zip(MODES, values[:4], strict=True)]
    events.extend([{"LockInfo": {"lock": bool(values[4])}}, {"GameNameInfo": {"game_name": title}}])
    return events


class Options(Messages):
    def __init__(self, *, buttons=31, missing=False):
        super().__init__()
        self.updates = []
        self.mask = buttons
        self.missing_key = missing
        registry = {self.types[k][0]: rc for _, k, _, rc in self.registry}
        self.state = registry["GraphwarGameStateManager"]
        self.watched_cells = [self.loader, registry["GraphwarModeManager"], registry["GraphwarTurnManager"],
                     self.state, self.backend-24]
        for i in range(5):
            if not buttons & (1 << i):
                self.wr(self.scene+24+32*i, bytes(32))
        for i, (_, hash_pc, _, _, variants) in enumerate(MODES):
            keys = [k for k in range(len(variants)) if not (missing and k == 1)]
            self.populate(i, hash_pc, keys)
        self.wr(self.loader+24+0x260, struct.pack("<4Q", 142, 2, 141, 2))
        self.sites = {0x46abc0: "mode", 0x46b740: "turn", 0x462c10: "read",
                      0x47dc00: "key", 0x47e020: "key", 0x47dd60: "key",
                      0x41ce80: "clone", 0x46be70: "state", 0x3ed260: "title",
                      self.rq(0x9bc170): "edit"}
        for pc in self.sites:
            self.trace(pc, self.observe_options)

    def populate(self, i, hash_pc, keys):
        table = self.loader + 24 + i*48
        self.wr(table+32, struct.pack("<2Q", 12345, 67890))
        key = self.alloc(1)
        ctrl = self.alloc(16*24 + 32) + 16*24
        group = bytearray([255] * 16)
        for k in keys:
            self.wr(key, bytes([k]))
            h = self.invoke_sparse(hash_pc, table+32, key)
            slot = h & 15
            while group[slot] != 255:
                slot = (slot+1) & 15
            group[slot] = h >> 57
            self.wr(ctrl-24*(slot+1), struct.pack("<3Q", k, 101+10*i+k, 2))
        self.wr(ctrl, group*2)
        self.wr(table, struct.pack("<4Q", ctrl, 15, 14-len(keys), len(keys)))

    def guards(self):
        # Texture loader, modes, turns, game state and backend.
        return tuple(struct.unpack("<q", self.rd(p+16, 8))[0] for p in self.watched_cells)

    def observe_options(self, uc, pc):
        name = self.sites[pc]
        a, b, c = map(uc.reg_read, (DI, SI, DX))
        args = ()
        if name == "key":
            i, remainder = divmod(a-self.loader-0x38, 48)
            assert remainder == 0 and 0 <= i < 4 and MODES[i][1] == pc
            key = self.rd(b, 1)[0]
            assert self.rd(self.scene+FLAGS[i], 1)[0] == key
            args = (i, key)
        elif name == "clone":
            args = (self.rq(a),)
        elif name == "title":
            assert (b, c) == (self.rq(self.state+32), self.rq(self.state+40))
            args = (self.rd(b, c).decode(),)
        elif name == "edit":
            args = (b,)
        self.updates.append((name, self.guards(), *args))

    def icon(self, uc):
        button = self.nodes[self.rq(uc.reg_read(DI))]
        self.updates.append(("write", self.guards(), button, self.rq(uc.reg_read(SI))))

    def cached(self):
        return tuple(self.rd(self.scene+off, 1)[0] for off in FLAGS)

    def check(self, values, *, leader=False, visible=True):
        old = self.cached()
        self.updates.clear()
        title = "设置-" + "".join(map(str, values))
        self.frame("options", *packets(values, title), visible=visible)
        if not visible:
            assert self.cached() == old and not self.updates
            return
        base = (0, 0, 0, 0, 1)
        loader = (1, 0, 0, 0, 1)
        modes = (1, 1, 0, 0, 1)
        want = [("mode", loader), ("turn", modes)]
        current = list(old)
        for i, key in enumerate(values[:4]):
            if not self.mask & (1 << i):
                continue
            if i == 2:
                want.append(("read", (1, 1, 1, 0, 1)))
            if old[i] == key:
                continue
            current[i] = key
            want.append(("key", modes, i, key))
            if not (self.missing_key and key == 1):
                token = 101+10*i+key
                want.extend([("clone", modes, token), ("write", modes, OPTIONS[i], token)])
        want.append(("edit", base, int(leader)))
        if not leader:
            want.extend([("state", base), ("title", (0, 0, 0, -1, 1), title)])
        if self.mask & 16:
            want.append(("state", loader))
            if old[4] != values[4]:
                current[4] = values[4]
                token = 141+values[4]
                want.extend([("clone", loader, token), ("write", loader, "LockButton", token)])
        assert tuple(current) == self.cached(), (values, old, self.cached())
        assert self.updates == want, (values, self.updates, want)
        assert self.guards() == (0,)*5

    def forced(self, title):
        self.updates.clear()
        self.invoke_sparse(0x4c4850, self.scene)
        expected = [] if title is None else [
            ("state", (0, 0, 0, 0, 1)), ("title", (0, 0, 0, -1, 1), title)]
        assert self.updates == expected, self.updates
        assert not self.rq(self.backend-8)


def main():
    if not __debug__:
        raise SystemExit("Enable assertions.")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    g = Options()
    combos = list(itertools.product(*(range(len(m[-1])) for m in MODES), range(2)))
    for values in combos:
        g.check(values)
    print(len(combos), "consecutive combinations of four modes and the room lock")
    on, off = (1,)*5, (0,)*5
    for mask in range(32):
        t = Options(buttons=mask)
        assert t.cached() == off  # Controlled zeroed scene, not a default constructor.
        t.check(on, visible=False)
        t.check(on)
        t.check(on)
        t.check(off)
    g = Options(missing=True)
    g.check(on)
    g.check(on)
    g.check(off)
    print("32 button masks, hidden and repeated frames, four missing map keys")
    g.forced("设置-00000")
    g.remote_event("NewConnection", connection_id=77)
    g.remote_event("PlayerInfo", player_id=701, connection_id=77)
    g.check(on, leader=True)
    g.forced("设置-11111")
    edit = g.rd(g.scene, 24)
    g.wr(g.scene, bytes(24))
    g.forced(None)
    g.wr(g.scene, edit)
    g.run("stop")
    g.forced(None)
    print("forced titles for member, leader, missing editor and stopped client")


if __name__ == "__main__":
    main()
