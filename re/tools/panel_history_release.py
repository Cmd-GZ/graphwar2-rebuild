#!/usr/bin/env python3
"""Compare module and row lifetimes through the end of the function list.

Runs the Linux 2.0.60 machine code and, optionally, unstripped Linux
players. Observes Rc changes and materialized RefCell writes. A shared
borrow optimized down to a load/check is not counted. Cut off on entry
to the third tick lookup, before the play/pause icon update.
"""

import argparse
from pathlib import Path

from unicorn import UC_HOOK_MEM_WRITE

from entity_ring_oracle import initial
from linux_oracle import _require as check
from panel_rows import Reader
from player_machine import IP

MODULES = ("Tick", "GameState", "Function", "History", "Turn", "Soldier", "Mode", "Name", "Color")
RETURN_PCS = (
    0x3DDB99,
    0x3DDBB4,
    0x3DDBCF,
    0x3DDBEA,
    0x3DDC05,
    0x3DDC20,
    0x3DDC3B,
    0x3DDC56,
    0x3DDC69,
)
HISTORY_PCS = {"-borrow:Color": 0x3DDAA4, "-borrow:Name": 0x3DDB70, "-borrow:History": 0x3DDB8D}


class ListReader(Reader):
    def __init__(self, path):
        super().__init__(path)
        for key, base in self.cells.items():
            for delta in (0, 16):
                a = base + delta
                self.uc.hook_add(UC_HOOK_MEM_WRITE, self.change, (key, delta), begin=a, end=a)
        self.uc.ctl_flush_tb()

    def reset(self):
        super().reset()
        self.seq = []
        self.rc_pcs = []
        self.last = {}

    def change(self, u, access, addr, size, value, selected):
        if not self.reading or self.lookups != 2:
            return
        key, offset = selected
        diff = value - self.rq(addr)
        check(size == 8 and diff in (-1, 1), ("unexpected write", key, offset, size, diff))
        pc = u.reg_read(IP)
        event = ("+" if diff == 1 else "-") + ("borrow:" if offset else "") + key
        if offset == 0 and diff == -1:
            self.rc_pcs.append(pc)
        self.last[event] = pc
        self.seq.append(event)

    def clear(self, u):
        self.seq.append("clear")
        return super().clear(u)

    def enter(self, *args):
        self.seq.append("append")
        return super().enter(*args)


def contract(label, events, show, clear, current, history):
    active = MODULES if show and clear else MODULES[:2]
    additions = ["+" + k for k in active]
    releases = ["-" + k for k in active[::-1]]
    check(
        events[: len(active)] == additions and events[-len(active) :] == releases, (label, events)
    )
    inner = events[len(active) : -len(active)]
    check(
        inner.count("clear") == int(clear) and inner.count("append") == history + current,
        (label, inner),
    )
    if not show or not clear:
        check(inner == (["clear"] if clear else []), (label, inner))
        return
    check(inner[0] == "clear" and inner[-1] == "-borrow:History", (label, inner))
    history_index = inner.index("+borrow:History")
    rows = inner[history_index + 1 : -1]
    check(inner[:history_index].count("append") == current, (label, inner))
    check(rows.count("append") == history, (label, rows))
    for i, event in enumerate(rows):
        if event == "append":
            check(
                i > 0
                and i + 1 < len(rows)
                and rows[i - 1 : i + 2] == ["-borrow:Color", "append", "-borrow:Name"],
                (label, rows),
            )


def capture(path):
    obj = ListReader(path)
    obj.feed(initial())
    rows = {}

    def take(label, n, m, events=(), show=True, clear=True, **kw):
        before = {k: obj.rq(b) for k, b in obj.cells.items()}
        obj.run(events, **kw)
        check(before == {k: obj.rq(b) for k, b in obj.cells.items()}, ("leaked Rc", label))
        contract(label, obj.seq, show, clear, n, m)
        if obj.ref and show and clear:
            check(tuple(obj.rc_pcs) == RETURN_PCS, (label, obj.rc_pcs))
            if m:
                check(all(obj.last[k] == pc for k, pc in HISTORY_PCS.items()), (label, obj.last))
        rows[label] = obj.seq

    def function(soldier):
        return "FunctionInfo", dict(owner_id=soldier, function="x", corrected_function="y")

    def player(pid, name):
        return "NameInfo", dict(entity_id=pid, name=name)

    take("empty", 0, 0, toggle=True)
    take("missing", 0, 0, [function(107)])
    take("one", 1, 1, [player(7, "One")], refresh=0)
    take("two", 2, 2, [player(11, ""), function(111)])
    take("history-only", 0, 2, [("GameStateInfo", dict(game_state="ExecutingResults"))])
    take("hidden", 0, 0, show=False, toggle=True)
    take("clean-hidden", 0, 0, show=False, clear=False, refresh=0xFFFFFFFF)
    take("shown", 0, 2, toggle=True)
    take("clean-shown", 0, 0, clear=False)
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    args = parser.parse_args()
    ref = capture(None)
    for path in args.player:
        actual = capture(path)
        check(actual == ref, (path, [k for k in ref if actual[k] != ref[k]]))
    controls = 0
    for i in range(1, len(MODULES)):
        bad = list(ref["one"])
        bad[-i - 1], bad[-i] = bad[-i], bad[-i - 1]
        try:
            contract("swapped release", bad, True, True, 1, 1)
        except AssertionError:
            controls += 1
    check(controls == 8, "accepted a swapped release")
    print(
        f"Linux + {len(args.player)} players, {len(ref)} frames per library, "
        f"{sum(map(len, ref.values()))} observations each, {controls} rejected swaps"
    )


if __name__ == "__main__":
    main()
