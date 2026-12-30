#!/usr/bin/env python3
"""Reopen midway through enumeration, then press the old and current replay controls.
Run guest update, process, pressed closure, directory listing, decoder and mpsc send.
No Godot, network, file, root loop, or player save data. Inject fake directory,
PackedArrays, GString display, texture handles and scene objects at the same boundary.
"""

import argparse
from collections import Counter
from pathlib import Path
from struct import unpack
from replay_control_oracle import Screen, named, event, packed
from replay_row_lifetime import Browser, eq, words, NAMES
from player_machine import DI, SI, DX, CX, R8, IP, player_elf_machines
from linux_oracle import LinuxOracle
from gdext_layout import linux_player_layout

ARRAY = "godot_core::builtin::collections::packed_array_element::PackedElement"
GSTRING = "godot_core::builtin::strings::gstring::GString"
PAYLOAD = "alloc::vec::Vec<gw2_rebuild::graphwar_game_recorder::EventInfo>"
SIGN = 1 << 63


class Shared:
    def setup_test(self):
        self.tracked = {}
        self.steps = []
        self.channel = self.rq(self.ctrl + 8)
        self.ctx = "idle"
        self.queue = []
        self.names = []
        self.removed = set()
        self.owned = []
        self.note = []
        self.storage = {}
        # Supply identical keys, since queue_free iterates raw HashMap buckets.
        eq(self.rq(self.ctrl + 104), 0)
        self.wr(self.ctrl + 112, words(123, 456))

    def guest_data(self):
        games = self.reader_games()
        pending = self.queue_names()
        rows = self.inventory()
        cap, _, head, n = unpack("<4Q", self.rd(self.ctrl + 40, 32))
        eq(len(pending), n)
        eq(self.rq(self.ctrl + 104), len(rows))
        live = [(name, row) for _, name, row in self.owned if row not in self.removed]
        eq(len(live), len(rows))
        eq(dict(live), rows)
        eq(self.rq(self.channel + 0x180), 1 + len(self.owned))
        return (
            games,
            pending,
            cap,
            head,
            list(rows),
            self.rq(self.ctrl + 88),
            self.rq(self.ctrl + 96),
            len(self.owned),
        )

    def inventory(self):
        return {
            self.string(p): self.rq(p + 24) for p in self.buckets(self.ctrl + 80, 40)
        }

    def track_incoming(self):
        self.tracked = {}
        cap, base, head, n = unpack("<4Q", self.rd(self.ctrl + 40, 32))
        for i in range(n):
            p = base + 24 * ((head + i) % cap)
            if self.rq(p) > 0:
                self.tracked[self.rq(p + 8)] = ("pending", self.string(p))
        p = self.ctrl + 16
        n = self.rq(p + 16)
        if n:
            vec = self.rq(p + 8)
            self.tracked[vec] = ("directory", n)
            for j in range(n):
                s = vec + 24 * j
                if self.rq(s) > 0:
                    self.tracked[self.rq(s + 8)] = ("game", self.string(s))
        for p in self.buckets(self.ctrl + 80, 40):
            if self.rq(p) > 0:
                self.tracked[self.rq(p + 8)] = ("key", self.string(p))

    def dealloc(self, u, *_):
        buf, n, a = map(u.reg_read, (DI, SI, DX))
        if buf in self.tracked:
            kind, what = self.tracked.pop(buf)
            if kind == "directory":
                eq((n, a), (24 * what, 8))
            else:
                eq((self.rd(buf, n), a), (what.encode(), 1))
            self.note.append(("drop", kind, what))

    def start_scan(self, u, *_):
        owner = u.reg_read(DI)
        screen = owner == self.ctrl + 16
        eq(screen, self.ctx == "refresh")
        if screen:
            eq(self.rq(self.ctrl + 104), 0)
        else:
            eq(self.rd(owner, 24), words(0, 8, 0))
        self.note.append(("rescan", screen, self.queue_names()))

    def start_load(self, u, *_):
        name = self.string(u.reg_read(DX))
        screen = u.reg_read(SI) == self.ctrl + 16
        eq(screen, self.ctx == "pump")
        self.note.append(("read", screen, name, self.queue_names()))

    def queue_free(self, u):
        ptr = self.rq(u.reg_read(DI))
        [key] = [k for k, v in self.inventory().items() if v == ptr]
        eq(ptr in self.removed, False)
        self.removed.add(ptr)
        self.note.append(("queue_free", key, len(self.inventory())))
        return 0

    def remember(self, box, vt, row):
        name = self.string(box + 16)
        eq(self.rd(box, 16), self.rd(self.ctrl, 16))
        eq(self.rq(vt + 8), 40)
        eq(self.rq(vt + 32), self.mut)
        self.owned.append((box, name, row))
        self.note.append(("button", name, len(self.owned) - 1))

    def record_send(self, u, *_):
        eq(self.ctx, "click")
        eq(self.rd(u.reg_read(SI), 16), self.rd(self.ctrl, 16))
        eq(self.header, None)
        self.header = self.rd(u.reg_read(DX), 24)
        cap, p, n = unpack("<3Q", self.header)
        eq(n <= cap, True)
        data = []
        for i in range(n):
            eq(self.rq(p + 80 * i), SIGN + 29)
            data.append(self.string(p + 80 * i + 8))
        self.note.append(("send", data))

    def directory(self, names):
        self.names = list(names)
        for i in range(len(names)):
            self.wq(self.directories + i * 8, i + 1)

    def refresh(self, names):
        self.note = []
        self.ctx = "refresh"
        self.track_incoming()
        old = self.inventory()
        self.directory(names)
        self.call(self.reload, self.ctrl)
        eq(self.tracked, {})
        eq(self.reader_games(), names)
        eq(self.queue_names(), names[::-1])
        eq(self.inventory(), {})
        eq([r[1] for r in self.note if r[0] == "queue_free"], list(old))
        self.steps.append(("refresh", self.note, self.guest_data()))

    def read_next(self, events):
        self.note = []
        self.ctx = "pump"
        names = self.queue_names()
        self.idx = 0
        self.track_incoming()
        self.tracked = {p: v for p, v in self.tracked.items() if v[0] == "pending"}
        if names:
            self.storage[names[0]] = packed(events) if events is not None else None
        old = len(self.owned)
        self.call(self.process_at, self.ctrl, self.modes)
        eq(self.queue_names(), names[1:])
        eq([ev[2] for ev in self.note if ev[0] == "read"], names[:1])
        eq(list(self.tracked.values()), [("pending", name) for name in names[1:]])
        if len(self.owned) > old:
            eq(self.idx, len(NAMES))
        else:
            eq(self.idx, 0)
        self.steps.append(("pump", self.note, self.guest_data()))

    def click(self, i, names, content):
        self.ctx = "click"
        self.note = []
        self.directory(names)
        old = self.guest_data()
        box, name, row = self.owned[i]
        eq(self.string(box + 16), name)
        self.storage[name] = (
            None if content is None else packed([named(s) for s in content])
        )
        self.note.append(("press", i, name, row in self.removed))
        self.header = None
        self.call(self.mut, box, 1, 0)
        eq(self.guest_data(), old)
        eq([ev[2] for ev in self.note if ev[0] == "read"], [name])
        eq(self.note[-1], ("send", content or []))
        addr = self.rq(self.channel + 0x88)
        eq(bool(addr), True)
        self.queue.append(self.header)
        for j, header in enumerate(self.queue):
            eq(self.rd(addr + 32 * j, 32), header + words(1))
        self.steps.append(("click", self.note, self.guest_data()))

    def run_sequence(self):
        self.refresh(["99", "x", "中", "123", "123", "0123", "123"])
        self.read_next([named("first"), named("same")])
        self.read_next([named("same")])
        self.read_next([named("duplicate")])
        self.read_next([named("cleared"), named("")])
        self.click(0, ["123", "unrelated"], ["staged"])
        # Three names pending. Rescan before the next frame.
        self.refresh(["0042", "42", "123", "absent", "blank"])
        self.click(0, [], ["changed before next frame"])
        self.read_next([])
        self.read_next(None)
        self.read_next([named("new"), event("TurnLimit", "turn_limit", 0)])
        self.click(0, ["other"], ["overwritten"])
        self.click(2, ["other"], ["again", "last"])
        self.click(1, ["123"], None)
        self.read_next([named("same")])
        self.read_next([named("same")])
        self.read_next(None)
        self.refresh(["1", "2", "3", "4", "5", "6", "7", "8", "9", "10", "11"])
        self.read_next([named("third")])
        self.refresh(["123"])
        self.read_next([named("fourth")])
        self.refresh([])
        self.read_next(None)
        self.click(6, [], ["late"])
        eq(
            Counter(step[0] for step in self.steps),
            {"refresh": 5, "pump": 13, "click": 6},
        )
        eq(
            Counter(ev[0] for _, notes, _ in self.steps for ev in notes),
            {
                "drop": 59,
                "read": 17,
                "label": 15,
                "rescan": 11,
                "button": 7,
                "scene_drop": 7,
                "queue_free": 7,
                "press": 6,
                "send": 6,
            },
        )
        return self.steps


class Original(Shared, Screen):
    def __init__(self):
        Screen.__init__(self)
        self.setup_test()
        self.reload, self.process_at, self.mut = 0x4C6CC0, 0x4C6F40, 0x4C69A0
        self.modes = self.textures
        self.call = self.invoke_sparse
        self.trace(0x3D76F0, self.start_scan)
        self.trace(0x3D7950, self.start_load)
        self.trace(self.rq(0x9BA5A0), self.dealloc)
        self.trace(0x88D750, self.refdrop)
        self.traces[0x3F7770] = [self.record_send]

    def find(self, u):
        name = self.rd(u.reg_read(CX), u.reg_read(R8)).decode()
        if name != "ReplaysContainer":
            eq(name, NAMES[self.idx])
            self.idx += 1
        return Screen.find(self, u)

    def refdrop(self, u, *_):
        if self.rq(u.reg_read(DI)) == 105:
            self.note.append(("scene_drop",))

    def free(self, u):
        return self.queue_free(u)

    def release(self, u):
        result = Screen.release(self, u)
        box, vt = unpack("<2Q", self.rd(self.rq(self.button + 64), 16))
        self.remember(box, vt, self.row)
        return result

    def label(self, u):
        self.note.append(("label", self.node, self.string(u.reg_read(SI))))
        return 0


class Built(Shared, Browser):
    string = Screen.string
    buckets = LinuxOracle.buckets
    reader_games = Screen.reader_games
    queue_names = Screen.queue_names

    def __init__(self, path):
        Browser.__init__(self, path)
        # Browser starts with a single fabricated pending name. Release the
        # fixture's two buffers and restore constructor state before refresh.
        p = self.rq(self.ctrl + 48)
        self.discard(self.rq(p + 8), 3, 1)
        self.discard(p, 24, 8)
        self.wr(self.ctrl + 40, words(0, 8, 0, 0))
        self.setup_test()
        self.preset = False
        self.modes = self.texture + 24
        self.process_at = self.pick("::GraphwarReplayScreenControl>::process")
        self.mut = self.pick(
            "::GraphwarReplayScreenControl>::update_replay_list::{closure#0}"
        )
        self.reload = self.update
        self.directories = self.alloc(8192)
        table = linux_player_layout(self, path).binding
        addr = self.alloc(16)
        self.wq(table + 0x11D8, addr)
        self.hook(addr, self.clone_gstr)
        scan = self.pick("::GraphwarReplayReader>::load_games")
        self.hooks.pop(scan)
        self.hooks.pop(self.read_entry)
        self.watch(scan, self.start_scan)
        self.watch(self.read_entry, self.start_load)
        self.watch(
            self.one(f"<std::sync::mpmc::Sender<{PAYLOAD}>>::send"), self.record_send
        )
        self.hook("::DirAccess>::get_files_at::<&str>", self.listing)
        self.hook(self.one(f"<{GSTRING} as core::fmt::Display>::fmt"), self.display)
        self.hook("::FileAccess>::open::<&alloc::string::String>", self.open)
        self.hook("::FileAccess>::get_buffer", self.get_buffer)
        self.hook("godot_core::builtin::to_usize", lambda u: u.reg_read(DI))
        for typename in [GSTRING, "u8"]:
            arr = f"<{typename} as {ARRAY}>::"
            self.hook(
                self.one(arr + "op_is_empty"), lambda u: int(not self.count_packed())
            )
            self.hook(self.one(arr + "op_size"), lambda u: self.count_packed())
            self.hook(
                self.one(arr + "ffi_index_const"),
                lambda u: self.directories if self.in_listing else self.buf,
            )
            self.hook(self.one(arr + "ffi_destroy"), lambda u: 0)
        addr = self.one("__rustc::__rust_dealloc")
        prior = self.hooks[addr]

        def free(u):
            self.dealloc(u)
            return prior(u)

        self.hook(addr, free)
        self.uc.ctl_flush_tb()

    def call(self, pc, *args):
        # These player-side guards supplement the shared event trace.
        self.copies = []
        self.calls = []
        pending = self.queue_names()
        before = len(self.owned)
        self.invoke(pc, *args)
        if self.ctx == "refresh":
            eq(self.copies, self.queue_names())
        elif self.ctx == "click":
            eq(self.copies, [self.string(args[0] + 16)])
        else:
            added = len(self.owned) - before
            eq(self.copies, pending[:1] * (2 + 2 * added))
            expected = ["enter"]
            if added:
                expected.extend(["scene", "add"] + ["tex", "icon"] * 4)
                if any(ev[:2] == ("label", NAMES[-1]) for ev in self.note):
                    expected.append("clear-icon")
            eq(self.calls, expected)

    def copy_slice(self, src, dest, n):
        eq(self.ctx, "pump")
        self.copies.append(self.rd(src, n).decode())

    def copy(self, u, *_):
        self.copies.append(self.string(u.reg_read(SI)))

    def record(self, event):
        # Direct process call, without the root's RefCell guards.
        eq(self.ctx, "pump")
        self.calls.append(event)
        return 0

    def senders(self, n):
        eq(self.rq(self.channel + 0x180), len(self.owned) + n)

    def count_packed(self):
        return len(self.names) if self.in_listing else len(self.content)

    def listing(self, u):
        self.in_listing = True
        eq(self.rd(u.reg_read(SI), u.reg_read(DX)), b"user://replays/")
        return self.result(u, bytes(16))

    def display(self, u):
        i = self.rq(u.reg_read(DI)) - 1
        eq(0 <= i < len(self.names), True)
        name = self.names[i]
        if name:
            self.wr(self.rq(u.reg_read(SI)), self.text(name.encode()))
        return 0

    def clone_gstr(self, u):
        return Screen.clone(self, u)

    def open(self, u):
        self.in_listing = False
        path = self.string(u.reg_read(SI))
        eq(path.startswith("user://replays/"), True)
        eq(u.reg_read(DX), 1)
        self.content = self.storage.get(path[len("user://replays/") :])
        if self.content:
            self.buf = self.block_unowned(self.content)
        return self.result(u, words(int(self.content is not None), 205, 206))

    def block_unowned(self, content):
        ptr = self.alloc(len(content))
        self.wr(ptr, content)
        return ptr

    def get_buffer(self, u):
        eq((self.rq(u.reg_read(SI)), u.reg_read(DX)), (205, 10_000_000))
        return self.result(u, bytes(16))

    def instantiate(self, u):
        self.senders(1)
        eq(self.rd(u.reg_read(DI), 16), words(105, 106))
        self.row = self.alloc(8)
        u.reg_write(DX, 108)
        return self.row

    def upcast(self, u):
        eq((u.reg_read(SI), u.reg_read(DX)), (self.row, 108))
        return self.result(u, words(0, self.row, 108))

    def child(self, u):
        name = self.rd(u.reg_read(CX), u.reg_read(R8)).decode()
        eq(name, NAMES[self.idx])
        eq((u.reg_read(SI), u.reg_read(DX)), (self.row, 108))
        self.idx += 1
        return self.result(u, words(1, 109, 110, 0))

    def bind(self, u):
        self.senders(2)
        self.button = self.alloc(80)
        self.wr(self.button, bytes(56) + words(0, 8, 0))
        return self.result(u, words(self.guard, self.button, 0))

    def release(self, u):
        eq(self.rq(self.button + 72), 1)
        box, vt = unpack("<2Q", self.rd(self.rq(self.button + 64), 16))
        self.remember(box, vt, self.row)
        return self.result(u, words(self.success, 0, 0))

    def insert(self, u, *_):
        eq((u.reg_read(CX), u.reg_read(R8)), (self.row, 108))

    def set_text(self, u, kind):
        self.note.append(("label", NAMES[self.idx - 1], self.string(u.reg_read(SI))))
        return 0

    def unref(self, u):
        p = self.rq(u.reg_read(DI))
        if p == 105:
            self.note.append(("scene_drop",))
        elif p != 205:
            eq(p, self.idx - 3)
        return 0

    def free(self, u):
        return self.queue_free(u)


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, action="append", required=True)
    args = ap.parse_args()
    if not __debug__:
        ap.error("enable assertions")
    eq(set(player_elf_machines(args.player).values()), {62})
    expected = Original().run_sequence()
    eq(len(expected), 24)
    for path in args.player:
        subject = Built(path)
        try:
            actual = subject.run_sequence()
        except Exception:
            print(
                hex(subject.uc.reg_read(IP)),
                subject.ctx,
                "step",
                len(subject.steps),
                subject.note,
            )
            raise
        for i, (left, right) in enumerate(zip(expected, actual, strict=True)):
            if left != right:
                raise AssertionError((path, i, left, right))
        print(path, "matched", len(actual), "steps")


if __name__ == "__main__":
    main()
