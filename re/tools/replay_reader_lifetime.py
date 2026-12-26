#!/usr/bin/env python3
"""Check replay reader lifetimes with synthetic files at Godot's I/O boundary."""

import argparse
import gzip
from hashlib import sha256
from pathlib import Path
from struct import pack

from crossarch_emu import A64, a64c
from linux_oracle import _require
from player_machine import DI, SI
from replay_control_oracle import named, packed
from replay_reader_oracle import Reader
from unicorn import UC_HOOK_CODE

NAME = b"123"
PATH = b"user://replays/" + NAME
GOOD = packed([named("hello")])
PLAIN = gzip.decompress(GOOD)
CASES = {
    "missing": None,
    "zero": b"",
    "broken": b"broken",
    "truncated": GOOD[:-4],
    "no-lines": packed([]),
    "valid": GOOD,
}


def words(*xs):
    return pack(f"<{len(xs)}Q", *xs)


class Events:
    """Classify only the marked buffers, ignoring serde scratch allocations."""

    def begin(self, body):
        self.body, self.order = body, []
        self.path_cap = 0
        self.path_ptr = None

    def path_arg(self, arg):
        _require(self.rd(self.rq(arg + 8), self.rq(arg + 16)) == PATH)
        self.path_cap = self.rq(arg)
        self.path_ptr = self.rq(arg + 8)
        self.order.append("open")

    def freed(self, ptr, size):
        if size == 32768:
            self.order.append("buf")
        elif size == 43784:
            self.order.append("state")
        elif size >= len(PATH) and self.rd(ptr, len(PATH)) == PATH:
            _require(self.path_cap in (0, size) and self.path_ptr in (None, ptr))
            self.path_cap = size
            self.order.append("path")
        elif size == len(NAME) and self.rd(ptr, size) == NAME:
            self.order.append("name")
        elif self.body and size == len(self.body) and self.rd(ptr, size) == self.body:
            self.order.append("vec")
        elif size >= len(PLAIN) and self.rd(ptr, len(PLAIN)) == PLAIN:
            self.order.append("text")

    def unreference(self, gd):
        _require(self.rd(gd, 16) == words(205, 206))
        self.order.append("file")
        return 0


class Linux(Events, Reader):
    def __init__(self):
        super().__init__()
        self.hook(0x405D20, lambda _: 0)  # Godot RefCounted RTTI
        self.hook(self.rq(0x9BA8B8), lambda u: self.unreference(u.reg_read(DI)))
        self.hook(self.rq(0x9BA920), self.destroy_packed)
        self.trace(self.rq(0x9BA5A0), lambda u, _: self.freed(u.reg_read(DI), u.reg_read(SI)))
        self.trace(0x3D8012, lambda *_: self.order.append("inflate"))
        self.trace(0x3D8229, lambda *_: self.order.append("parse"))

    def open(self, u):
        self.path_arg(u.reg_read(SI))
        out = super().open(u)
        if self.open_ok:
            # Non-null Gd pointer AND InstanceId to exercise the drop branch.
            self.wr(out + 8, words(205, 206))
        return out

    def get_buffer(self, u):
        _require(self.rd(u.reg_read(SI), 16) == words(205, 206))
        self.order.append("read")
        self.packed_arg = super().get_buffer(u)
        return self.packed_arg

    def destroy_packed(self, u):
        _require(u.reg_read(DI) == self.packed_arg)
        self.order.append("packed")
        return 0

    def run(self, body):
        self.begin(body)
        self.load(NAME.decode(), body or b"", body is not None)
        return self.rq(self.dest + 16)


X0, X8, PC, LR = (getattr(a64c, "UC_ARM64_REG_" + name) for name in ("X0", "X8", "PC", "X30"))


class Android(Events, A64):
    def __init__(self):
        super().__init__()
        _require(
            sha256(self.data).hexdigest()
            == "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
        )
        self.reader, self.dest, self.buf = self.alloc(24), self.alloc(24), self.alloc(256)
        self.wr(self.reader, words(0, 8, 0))
        for pc in (
            0x41EB94,
            0x382798,
            0x7B28C4,
            0x7B82BC,
            0x7B8278,
            0x7B8364,
            0x7B83B0,
            0x3835D8,
            0x7D3AA4,
            0x4D93F4,
            0x3DA4E4,
            0x3DA714,
        ):
            self.uc.hook_add(UC_HOOK_CODE, self.boundary, begin=pc, end=pc)

    def boundary(self, u, pc, *_):
        x, y, z = (u.reg_read(reg) for reg in (X0, X0 + 1, X8))
        if pc == 0x4D93F4:
            self.freed(x, y)
            return
        if pc in (0x3DA4E4, 0x3DA714):
            self.order.append("inflate" if pc == 0x3DA4E4 else "parse")
            return
        val = 0
        if pc == 0x41EB94:
            _require(y == 1)
            self.path_arg(x)
            self.wr(z, words(0, 0, 0) if self.body is None else words(1, 205, 206))
        elif pc == 0x7B28C4:
            _require(self.rd(x, 16) == words(205, 206) and y == 10_000_000)
            self.order.append("read")
            self.wr(z, words(11, 12))
        elif pc == 0x7B82BC:
            val = int(not self.body)
        elif pc == 0x7B8364:
            val = self.buf
        elif pc == 0x7B83B0:
            val = len(self.body)
        elif pc == 0x7B8278:
            _require(self.rd(x, 16) == words(11, 12))
            self.order.append("packed")
        elif pc == 0x7D3AA4:
            self.unreference(x)
        else:
            _require(pc in (0x382798, 0x3835D8))  # Godot RTTI
        u.reg_write(X0, val)
        u.reg_write(PC, u.reg_read(LR))

    def run(self, body):
        self.begin(body)
        filename, chars = self.alloc(24), self.alloc(len(NAME))
        self.wr(filename, words(len(NAME), chars, len(NAME)))
        self.wr(chars, NAME)
        if body:
            _require(len(body) <= 256)
            self.wr(self.buf, body)
        self.call(0x3DA370, (self.reader, filename), sret=self.dest, max_steps=1_000_000)
        return self.rq(self.dest + 16)


def observe_player(path, body, previous):
    from replay_selection import MUT, PlayerClick

    class Player(Events, PlayerClick):
        def __init__(self):
            super().__init__(path, previous=previous)
            self.begin(body)
            array = "<u8 as godot_core::builtin::collections::packed_array_element::PackedElement>::"
            self.hook(array + "ffi_destroy", lambda _: self.order.append("packed"))
            release = self.one("__rustc::__rust_dealloc")
            dealloc = self.hooks[release]

            def discard(u):
                self.freed(u.reg_read(DI), u.reg_read(SI))
                return dealloc(u)

            self.hooks[release] = discard
            read_to_string = self.pick(
                "::default_read_to_string<flate2::gz::read::GzDecoder<&[u8]>>::{closure#0}>"
            )
            parse = self.pick(
                "::de::from_trait::<serde_json::read::StrRead, gw2_rebuild::graphwar_game_recorder::EventInfo>"
            )
            self.watch(read_to_string, lambda *_: self.order.append("inflate"))
            self.watch(parse, lambda *_: self.order.append("parse"))

        def open(self, u):
            p = u.reg_read(SI)
            if previous:  # Directory's temporary GString
                _require(self.rq(p) == 907)
                self.order.append("open")
            else:
                _require(self.rq(p) != 907, "old temporary GString passed to open")
                self.path_arg(p)
            return super().open(u)

        def close_file(self, u):
            self.unreference(u.reg_read(DI))
            return super().close_file(u)

        def get_buffer(self, u):
            self.order.append("read")
            return super().get_buffer(u)

    vm = Player()
    vm.run_click(MUT, False, body, ["hello"] if body == GOOD else [])
    return vm.order, vm.path_cap


def expected(name, previous=False):
    if name == "missing":
        return ["open", "path", "name"]
    read = ["open", "read"]
    drop = ["buf", "state"]
    parse = ["parse"] * {"no-lines": 1, "valid": 2}.get(name, 0)
    text = ["text"] if name in ("valid", "truncated") else []
    vec = [] if name == "zero" else ["vec"]
    if previous:
        return read + ["file", "packed", "path", "inflate"] + drop + parse + text + vec + ["name"]
    return read + ["packed", "inflate"] + parse + text + drop + vec + ["file", "path", "name"]


def main():
    if not __debug__:
        raise SystemExit("Do not disable checks in the upstream oracles")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--previous", type=Path)
    group.add_argument("--player", type=Path)
    args = parser.parse_args()
    linux, android = Linux(), Android()
    for name, body in CASES.items():
        n, m = linux.run(body), android.run(body)
        print(name, n, m, linux.path_cap, *linux.order, flush=True)
        _require(n == m == int(body == GOOD))
        if n:
            # Tick is u32. The next four bytes in EventInfo can retain stack data.
            for vm in [linux, android]:
                event = vm.rq(vm.dest + 8)
                _require(vm.rq(event) == (1 << 63) + 29 and vm.rd(event + 72, 4) == bytes([1, 0, 0, 0]))
                _require(vm.rd(vm.rq(event + 16), vm.rq(event + 24)) == b"hello")
        _require(linux.path_cap == android.path_cap == 30)
        _require(linux.order == android.order, android.order)
        _require(linux.order == expected(name), linux.order)
        if args.player or args.previous:
            observed, cap = observe_player(args.player or args.previous, body, bool(args.previous))
            print("player", name, cap, *observed)
            _require(cap == (len(PATH) if args.previous else 30), cap)
            _require(observed == expected(name, bool(args.previous)), observed)


if __name__ == "__main__":
    main()
