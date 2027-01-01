#!/usr/bin/env python3
"""Compare ordinary Linux avatar registrations and live clicks with 2.0.60.

Replay the actual registered closures. Mock storage and engine services.
The player comparison stops at the two VBox calls. Only the reference
executes the individual icon paints.
"""

import argparse
import json
import struct
from pathlib import Path

from grid_callback_order import Click, Grid, LiveLoader, Loader, OUT, SHA256, eq, words
from player_machine import DI, SI, DX, SP, IP
from player_machine import CX, R8
from player_grid_oracle import VBOXES


class NormalLoader(LiveLoader):
    """Exercise each live subscriber under the two ordinary save policies."""

    def string(self, text):
        value = text.encode()
        p = self.new(len(value), 1)
        self.wr(p, value)
        return p, len(value)

    keys = Grid.keys

    def __init__(self, path, fixture, host):
        super().__init__(path, fixture, host)
        eq((self.typed, self.groups is not None), (True, True))
        self.config = self.alloc(24 + 176) + 24
        self.wr(self.config - 24, words(1, 1, 0) + bytes(176))
        Grid.set_config(self, "yellow")
        self.callbacks = {}
        self.pending = None
        self.events = []
        self.saves = []
        self.item = "yellow"
        self.refresh_pc = self.pick("::GraphwarPlayerScreenControl>::update_buttons_background")
        self.watch(self.refresh_pc, self.refresh)
        self.hook("::GraphwarPlayerScreenControl>::update_buttons_background_in_vbox", self.paint)
        self.hook("::GraphwarPlayerConfig>::save", self.save)
        self.hook(self.find("::GraphwarNodes>::get_node_by_name::<", "::GraphwarRootNode>"), self.query)
        self.hook("::GraphwarRootNode>>::bind", self.borrow)
        self.hook("::BorrowState>::decrement_shared", self.end_borrow)
        self.hook("::RefCounted>::init_ref", self.retain)
        for pc, name in self.symbols:
            if name.endswith("::Texture2D>>::check_rtti"):
                self.hook(pc, self.clone_tex)

    def save(self, u):
        eq((u.reg_read(DI), self.rq(self.config - 8)), (self.config, 2**64 - 1))
        self.events.append("save")
        self.saves.append(self.keys(24))

    def query(self, u):
        eq(self.rq(self.config - 8), 0)
        eq((u.reg_read(SI), u.reg_read(DX)), (6, 1006))
        eq(self.rd(u.reg_read(CX), u.reg_read(R8)), b"GraphwarRootNode")
        eq(self.keys(96)[0], self.item)
        self.events.append("root")
        return self.output(u, words(1, 24, 1024, 0))

    def borrow(self, u):
        eq(self.rd(u.reg_read(DI), 16), words(24, 1024))
        u.reg_write(DX, self.root)
        return self.guard

    def end_borrow(self, u):
        eq(u.reg_read(SI), self.guard + 16)
        self.wq(u.reg_read(DI), self.audit.release_tag)

    def clone_tex(self, u):
        eq(self.rd(u.reg_read(DI), 16), words(*self.icon))
        eq(self.rd(u.reg_read(SI), u.reg_read(DX)), b"clone")

    def retain(self, u):
        eq(self.ref_checked, self.has_ref_check)
        self.ref_checked = False
        eq(self.rd(u.reg_read(DI), 16), words(*self.icon))
        return 1

    def paint(self, u):
        self.borrows()
        eq((u.reg_read(SI), u.reg_read(DX)), (21 + self.box_index, 1021 + self.box_index))
        eq((u.reg_read(CX), u.reg_read(R8)), self.icon)
        self.events.append("box")

    def borrows(self, lookup=False):
        if self.pending:
            eq(self.rq(self.ctrl - 8), 2**64 - 1)
            eq(self.rd(self.loader, 24), words(2, 1, 1))
        else:
            super().borrows(lookup)

    def vbox(self, u):
        if not self.events or self.events[-1] not in ("hash", "box"):
            return super().vbox(u)
        self.borrows()
        self.box_index += 1
        eq((u.reg_read(SI), u.reg_read(DX)), (6, 1006))
        eq(self.rd(u.reg_read(CX), u.reg_read(R8)), VBOXES[self.box_index].encode())
        return self.output(u, words(1, 21 + self.box_index, 1021 + self.box_index))

    def refresh(self, u, *_):
        self.idle()
        eq(self.rq(self.config - 8), 0)
        a, b, c, d = (u.reg_read(r) for r in (DI, SI, DX, CX))
        eq(a, self.ctrl)
        if self.direct_loader:
            eq(d, self.loader + 24)
            self.ref_key = b, c
        else:
            eq(u.reg_read(SP) < b < self.stack + 0x1000, True)
            eq(self.rq(b), self.loader + 24)
            self.ref_key = c, d
        eq(self.rd(*self.ref_key), self.item.encode())
        if self.pending:
            eq(self.ref_key, self.pending)
        self.box_index = 0
        self.events.append("refresh")

    def lookup_hash(self, u):
        if not self.events:
            return super().lookup_hash(u)
        self.idle()
        eq(self.events[-1], "refresh")
        eq(u.reg_read(DI), self.fields[0] + 32)
        eq((u.reg_read(SI), u.reg_read(DX)), self.ref_key)
        self.key = self.item
        k, self.bucket, self.icon = self.buckets[0][self.key]
        self.events.append("hash")
        return k

    def icon_clone(self, u):
        if self.events and self.releases:
            ptr = u.reg_read(DI)
            eq(u.reg_read(SP) < ptr <= self.stack - 16, True)
            eq(self.rd(ptr, 16), words(*self.icon))
            self.borrows()
            u.reg_write(DX, self.icon[1])
            return self.icon[0]
        ret = super().icon_clone(u)
        if self.events:
            self.releases.append(self.icon)
        return ret

    def enter_load(self, u, *args):
        self.wq(self.ctrl, self.config - 24)
        super().enter_load(u, *args)

    def insert(self, u):
        vec = self.rq(self.audit.node + 64)
        closure, vt = struct.unpack("<2Q", self.rd(vec, 16))
        eq(closure, self.audit.box)
        self.callbacks[self.key] = (self.rq(vt + 32), closure)
        self.audit.insert(u, self.insert_pc)
        self.configured.append((self.group, self.key))
        Loader.insert(self, u)

    def check_live(self, rows):
        self.probe(False)
        self.uc.hook_del(self.audit.registration)
        eq(self.uc.reg_read(IP), self.after)
        eq(self.events, ["refresh", "hash", "box", "box"])
        eq(self.releases, [])
        eq(self.rd(self.loader, 24), words(1, 1, 1))
        eq(self.rd(self.ctrl - 24, 24), words(1, 59, 2**64 - 1))
        # End the two ready borrows at the synthetic caller boundary.
        self.wq(self.ctrl - 8, 0)
        self.wq(self.loader + 16, 0)
        for row in rows:
            self.events.clear()
            self.saves.clear()
            self.item = row["name"]
            self.pending = self.string(self.item)
            self.wr(self.config + 172, bytes([row["unlocked"]]))
            pc, closure = self.callbacks[self.item]
            self.invoke(pc, closure, *self.pending)
            expect = ["save"] if row["unlocked"] else []
            if row["backgrounds"]:
                eq(row["backgrounds"], 42)
                expect.extend(["root", "refresh", "hash", "box", "box"])
            eq(self.events, expect)
            eq(self.releases, [])
            eq(self.saves, row["saves"])
            eq(self.keys(24), row["saved"])
            eq(self.keys(96), row["active"])
            eq(self.u32(self.config + 168), row["counter"])
            eq(self.rd(self.ctrl - 24, 24), words(1, 59, 0))
            eq(self.rd(self.loader, 24), words(1, 1, 0))
            eq(self.rq(self.config - 8), 0)
        print(
            "refresh",
            hex(self.refresh_pc),
            self.observed_host,
            "checked",
            len(rows),
            "clicks across 57 slots",
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    for label in ("shared", "direct"):
        parser.add_argument("--" + label, type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__ or not (args.shared or args.direct):
        parser.error("enable assertions and supply at least one player")
    data = list(map(json.loads, OUT.read_text().splitlines()))
    [fixture] = [r for r in data if "items" in r]
    rows = [r for r in data if r.get("case") == "click_all" and not r["dead"]]
    eq(
        [(r["unlocked"], r["name"]) for r in rows],
        [(flag, name) for flag in (False, True) for group in fixture["items"] for name in group],
    )
    eq(sum(row["backgrounds"] == 42 for row in rows), 30)
    m = Click()
    eq(m.load_grid(), fixture)
    for row in rows:
        m.events.clear()
        eq(dict(m.click(row["name"], row["unlocked"]), case="click_all"), row)
        expected = ["save"] if row["unlocked"] else []
        if row["backgrounds"]:
            expected.extend(["root", "refresh", "vbox", "vbox"])
        eq(m.events, expected)
    print("Linux reference", SHA256, "checked", len(rows), "clicks")
    for host in ("shared", "direct"):
        for path in getattr(args, host):
            print(host, path)
            NormalLoader(path.resolve(), fixture, host).check_live(rows)


if __name__ == "__main__":
    main()
