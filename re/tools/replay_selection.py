#!/usr/bin/env python3
"""Exercise Linux replay button selection on synthetic files and a real guest channel."""

import argparse
from pathlib import Path
from struct import unpack

from linux_oracle import _require as check
from player_machine import IP
from replay_control_oracle import CX, DI, DX, R8, SI, SP, Screen, named, packed
from replay_owner import eq, words
from replay_row_lifetime import Browser

NAME = "123"
FIRST = ["initial"]
MUT, ONCE = 0x4C69A0, 0x4D9140
DROP_RX = 0x404750
SIGN = 1 << 63
CASES = {
    "unchanged": (packed([named("initial")]), FIRST),
    "same-count": (packed([named("changed")]), ["changed"]),
    "replaced": (packed([named("a"), named("b")]), ["a", "b"]),
    "empty": (packed([]), []),
    "bad": (b"broken", []),
    "removed": (None, []),
}


class Missing(Exception):
    pass


class Click(Screen):
    def __init__(self, missing=False):
        super().__init__()
        self.channel = self.rq(self.ctrl + 8)
        check(self.rq(self.root + 0xA0) == 1 and self.rq(self.root + 0xA8) == self.channel)
        check(self.rq(0x9BA870) == 0x925410)
        for pc in (MUT, ONCE, DROP_RX, 0x402A80, 0x3F7770, 0x3C9950, 0x3FA4A0):
            check(pc not in self.hook_funcs, hex(pc))
        self.missing = missing
        self.storage = {NAME: packed([named(FIRST[0])])}
        self.update([NAME])
        self.sites = []
        self.trace(0x925410, self.unwrap)
        for p in (0x4C7B59, 0x4C7BAE, 0x4C7BCF, 0x4C7BFA, 0x4C8ABF):
            self.trace(p, self.observe)
        self.trace(0x4C6A06, self.result)
        self.trace(0x4C6A3D, self.drop_item)
        self.trace(0x4C6A5C, self.drop_vec)

    def observe(self, u, pc):
        self.sites.append((pc, self.rq(self.channel + 0x180)))

    def unwrap(self, u, pc):
        p = u.reg_read(DI)
        check(self.rd(self.rq(p), self.rq(p + 8)) == b"src/graphwar_replay_control.rs")
        check((self.u32(p + 16), self.u32(p + 20)) == (100, 76))
        self.observe(u, pc)
        raise Missing

    def find(self, u):
        if self.rd(u.reg_read(CX), u.reg_read(R8)) == b"PlayReplayButton" and self.missing:
            self.wr(u.reg_read(DI), bytes(24))
            return u.reg_read(DI)
        return super().find(u)

    def result(self, u, _):
        self.results.append(self.rd(u.reg_read(SP) + 24, 24))

    def drop_item(self, u, _):
        self.drops.append(u.reg_read(DI))

    def drop_vec(self, u, _):
        self.releases.append(tuple(map(u.reg_read, (DI, SI, DX))))

    def sending(self, u, pc):
        super().sending(u, pc)
        _, ptr, length = unpack("<3Q", self.sent)
        check(length <= 2)
        for i in range(length):
            item = ptr + 80 * i
            check(self.rq(item) == SIGN + 29 and self.u32(item + 72) == 1)
            self.payload.append(self.string(item + 8))

    def run(self, entry, closed, data, expected):
        check(self.process()["game"] == FIRST[0])
        check(self.sites == [(0x4C7B59, 1), (0x4C7BAE, 1), (0x4C7BCF, 1), (0x4C7BFA, 2)])
        self.sites.clear()
        channel = self.channel
        check(self.rq(channel + 0x188) == 1 and self.rq(channel + 0x80) == 0)
        if closed:
            self.invoke_sparse(DROP_RX, self.root + 0xA0)
        check(self.rq(channel + 0x188) == 1 - closed and self.rq(channel + 0x80) == closed)

        # Keep the directory array populated but replace its sole result.
        self.names = ["unrelated"]
        self.storage = {} if data is None else {NAME: data}
        self.sent = None
        self.log, self.payload, self.results, self.drops, self.releases = [], [], [], [], []
        self.invoke_sparse(entry, self.buttons[NAME], 1, 0)
        check(self.log == [["scan", False], ["load", False, NAME]], self.log)
        check(self.reader_games() == [NAME] and self.read_count == int(data is not None))
        check(self.payload == expected and self.rq(channel + 0x180) == 2 - (entry == ONCE))
        check(len(self.results) == 1)
        cap, ptr, length = unpack("<3Q", self.sent)
        block = self.rq(channel + 0x88)
        if closed:
            check(self.results == [self.sent] and not block)
            check(self.drops == [ptr + i * 80 for i in range(length)])
            check(self.releases == ([(ptr, cap * 80, 8)] if cap else []))
        else:
            check(unpack("<Q", self.results[0][:8])[0] == SIGN)
            check(block and self.rd(block, 24) == self.sent and self.rq(block + 24) == 1)
            check(not self.drops and not self.releases)
            self.transfers = [self.sent]
            self.pump()
            check(not self.transfers and self.log[2:] == [["start", length], ["backend"], ["screen"]])
        check(not self.sites)
        print(
            "FnOnce" if entry == ONCE else "FnMut",
            "closed" if closed else "open",
            "read",
            self.read_count,
            "events",
            length,
            "dropped",
            len(self.drops),
            "vector-releases",
            len(self.releases),
        )


class PlayerClick(Browser):
    def __init__(self, path, *, previous=False):
        super().__init__(path, previous=previous)
        self.fail, self.preset, self.limited = None, False, False
        self.ordered = []
        self.idx = 0
        # Install the actual callback and leave its row in place.
        self.clicking = False
        self.pump()
        self.clicking = True
        self.chan = self.rq(self.ctrl + 8)
        self.capture, vtable = unpack("<2Q", self.rd(self.rq(self.button + 64), 16))
        eq(self.rd(vtable + 8, 16), words(40, 8))
        self.entries_by_kind = {ONCE: self.rq(vtable + 24), MUT: self.rq(vtable + 32)}
        eq(
            self.entries_by_kind[MUT],
            self.pick("::GraphwarReplayScreenControl>::update_replay_list::{closure#0}"),
        )
        self.rx = self.out + 8
        eq(self.rd(self.ctrl, 16), self.rd(self.rx, 16))
        self.hooks.pop(self.read_entry)
        self.drop_rx = self.pick(
            "::mpmc::Receiver<alloc::vec::Vec<gw2_rebuild::graphwar_game_recorder::EventInfo>> as core::ops::drop::Drop>::drop"
        )
        self.watch(
            self.pick(
                "::mpmc::Sender<alloc::vec::Vec<gw2_rebuild::graphwar_game_recorder::EventInfo>>>::send"
            ),
            self.sending,
        )
        drop = "drop_in_place" if self.rustc_196 else "drop_glue"
        for pc in self.sites(f"core::ptr::{drop}::<gw2_rebuild::graphwar_event::GraphwarEvent>"):
            self.watch(pc, self.drop_event)
        array = "<u8 as godot_core::builtin::collections::packed_array_element::PackedElement>::"
        if previous:
            self.hook("::GString as core::convert::From<&str>>::from", self.path)
        path_type = (
            "godot_core::builtin::strings::gstring::GString" if previous else "alloc::string::String"
        )
        for fn, callback in [
            ("::GraphwarReplayReader>::load_games", self.scan),
            (f"::FileAccess>::open::<&{path_type}>", self.open),
            ("::FileAccess>::get_buffer", self.get_buffer),
            ("::RefCounted>::unreference", self.close_file),
            ("godot_core::builtin::to_usize", lambda u: u.reg_read(DI)),
            (array + "op_is_empty", lambda _: int(not self.content)),
            (array + "ffi_index_const", lambda _: self.packed_data),
            (array + "op_size", lambda _: len(self.content)),
            (array + "ffi_destroy", lambda _: 0),
        ]:
            self.hook(fn, callback)

    def copy(self, u, *args):
        if not self.clicking:
            return super().copy(u, *args)
        p = u.reg_read(SI)
        eq(p, self.capture + 16)
        eq(self.rd(self.rq(p + 8), self.rq(p + 16)), NAME.encode())
        self.actions.append("copy")

    def scan(self, u):
        if self.previous:
            eq(self.rd(u.reg_read(SI), u.reg_read(DX)), b"user://replays/")
        eq(self.rd(u.reg_read(DI), 24), words(0, 8, 0))
        self.actions.append("scan")
        return self.result(u, words(1, self.block(self.text(b"unrelated"), 8), 1))

    def path(self, u):
        eq(self.rd(u.reg_read(DI), u.reg_read(SI)), b"user://replays/" + NAME.encode())
        return 907

    def open(self, u):
        p = u.reg_read(SI)
        eq(u.reg_read(DX), 1)
        if self.previous:
            eq(self.rq(p), 907)
        else:
            eq(self.rd(self.rq(p + 8), self.rq(p + 16)), b"user://replays/" + NAME.encode())
        self.actions.append("open")
        return self.result(u, words(int(self.content is not None), 205, 206))

    def get_buffer(self, u):
        eq((self.rq(u.reg_read(SI)), u.reg_read(DX)), (205, 10_000_000))
        self.actions.append("read")
        return self.result(u, words(11, 12))

    def close_file(self, u):
        eq(self.rq(u.reg_read(DI)), 205)
        self.actions.append("close")
        return 0

    def sending(self, u, *_):
        self.actions.append("send")
        eq(self.rd(u.reg_read(SI), 16), self.rd(self.ctrl, 16))
        self.sent = self.rd(u.reg_read(DX), 24)
        cap, ptr, n = unpack("<3Q", self.sent)
        check(n <= 2, n)
        if cap:
            eq(self.blocks[ptr], (cap * 80, 8))
        for i in range(n):
            item = ptr + 80 * i
            eq((self.rq(item), self.u32(item + 72)), (SIGN + 29, 1))
            name = self.rq(item + 16)
            self.allocations.append(name)
            self.payload.append(self.rd(name, self.rq(item + 24)).decode())
        if cap:
            self.allocations.append(ptr)

    def drop_event(self, u, *_):
        if self.sent is not None:
            self.drops.append(u.reg_read(DI))

    def run_click(self, entry, closed, content, expected):
        channel = self.chan
        self.actions, self.payload, self.allocations, self.drops = [], [], [], []
        self.content, self.sent = content, None
        if content:
            self.packed_data = self.alloc(len(content))
            self.wr(self.packed_data, content)
        eq(self.rq(channel + 0x188), 1)
        if closed:
            self.invoke(self.drop_rx, self.rx)
        eq((self.rq(channel + 0x188), self.rq(channel + 0x80)), (1 - int(closed), int(closed)))
        try:
            self.invoke(self.entries_by_kind[entry], self.capture, 1, 0)
        except Exception:
            print(hex(self.uc.reg_read(IP)), self.actions)
            raise
        prefix = ["scan"] if self.previous else ["scan", "copy"]
        eq(self.actions, prefix + ["open"] + ([] if content is None else ["read", "close"]) + ["send"])
        eq(self.payload, expected)
        self.senders(2 - int(entry == ONCE))
        block = self.rq(channel + 0x88)
        _, ptr, n = unpack("<3Q", self.sent)
        if closed:
            eq(block, 0)
            eq(self.drops, [ptr + i * 80 for i in range(n)])
            eq([p for p in self.frees if p in self.allocations], self.allocations)
        else:
            check(block)
            eq(self.rd(block, 32), self.sent + words(1))
            eq(self.drops, [])
            check(all(p in self.blocks for p in self.allocations))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path)
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O to retain the imported oracle checks")
    broken = Click(missing=True)
    try:
        broken.process()
    except Missing:
        check(broken.sites == [(0x4C7B59, 1), (0x4C8ABF, 1), (0x925410, 1)], broken.sites)
        check(not broken.buttons)
    else:
        raise AssertionError("missing button returned")
    print("Missing PlayReplayButton: unwrap at 100:76, no sender clone")
    for label, (content, names) in CASES.items():
        print(label)
        for entry in (MUT, ONCE):
            for closed in (False, True):
                Click().run(entry, closed, content, names)
                if args.player:
                    PlayerClick(args.player).run_click(entry, closed, content, names)
    images = "both images" if args.player else "original"
    print(f"{4 * len(CASES)} click cases ({images}) and the original missing-button path matched")


if __name__ == "__main__":
    main()
