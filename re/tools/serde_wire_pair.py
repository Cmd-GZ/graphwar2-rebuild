#!/usr/bin/env python3
"""Compare synthetic PosInfo frames in five original 2.0.60 images and a Linux player.

Run each guest's decoder and encoder. For Linux also pass individual gzip
records through load_game and save_game with the Godot I/O stubs. No game
installation is written. This is a finite set of inputs, not a frequency study.
"""

import argparse
from hashlib import sha256
from pathlib import Path
import re
import struct

from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import UC_ARM64_REG_D0 as D0

from replay_corpus_pair import Reader, fixture_data
from event_layout_oracle import AndroidLayout, LinuxLayout
from event_platforms import DesktopLayout
from linux_oracle import _require as check
from macos_symbols import Mach, slices
from player_machine import DI, SI, SP, XMM0, Machine

# Decimal token, decoded pos_x bits, re-encoded token. Read the bits from
# the original event at +8, never by converting the input with Python float.
BASE = (
    ("0", 0x0000000000000000, "0.0"),
    ("-0", 0x8000000000000000, "-0.0"),
    ("1.0", 0x3FF0000000000000, "1.0"),
    ("1e-4", 0x3F1A36E2EB1C432D, "0.0001"),
    ("1e-5", 0x3EE4F8B588E368F1, "0.00001"),
    ("1e-6", 0x3EB0C6F7A0B5ED8D, "1e-6"),
    ("1e-7", 0x3E7AD7F29ABCAF48, "1e-7"),
    ("-0.9906250000000001", 0xBFEFB33333333333, "-0.990625"),
    ("-0.9906250000000002", 0xBFEFB33333333335, "-0.9906250000000002"),
    ("0.8455124082255701", 0x3FEB0E7009B61CE0, "0.8455124082255701"),
    ("0.9999999999999999", 0x3FF0000000000000, "1.0"),
    ("3.141592653589793", 0x400921FB54442D18, "3.141592653589793"),
    ("9999999999999998", 0x4341C37937E07FFF, "9999999999999998.0"),
    ("9999999999999999", 0x4341C37937E08000, "1e16"),
    ("10000000000000000", 0x4341C37937E08000, "1e16"),
    ("1e16", 0x4341C37937E08000, "1e16"),
    ("-1e16", 0xC341C37937E08000, "-1e16"),
    ("1.125e17", 0x4378FAE27693B400, "1.125e17"),
    ("18446744073709551616", 0x43F0000000000000, "1.8446744073709552e19"),
    ("1e100", 0x54B249AD2594C37D, "1e100"),
    ("1e308", 0x7FE1CCF385EBC8A0, "1e308"),
    ("5e-324", 0x0000000000000001, "5e-324"),
)
# Include immediate binary64 neighbours of the notation transitions.
# Some shortest output spellings decode to a *different* value on re-entry.
EDGES = (
    ("10000000000000002", 0x4341C37937E08001, "1.0000000000000002e16"),
    ("-9999999999999998", 0xC341C37937E07FFF, "-9999999999999998.0"),
    ("-10000000000000002", 0xC341C37937E08001, "-1.0000000000000002e16"),
    ("1e+16", 0x4341C37937E08000, "1e16"),
    ("9.9999999999999990e-6", 0x3EE4F8B588E368F0, "9.999999999999999e-6"),
    ("9.999999999999999e-6", 0x3EE4F8B588E368F1, "0.00001"),
    ("1.0000000000000002e-5", 0x3EE4F8B588E368F2, "0.000010000000000000003"),
    ("-5e-324", 0x8000000000000001, "-5e-324"),
    ("1e-323", 0x0000000000000002, "1e-323"),
    ("-1e-323", 0x8000000000000002, "-1e-323"),
    ("2.225073858507201e-308", 0x000FFFFFFFFFFFFF, "2.225073858507201e-308"),
    ("2.2250738585072014e-308", 0x0010000000000000, "2.2250738585072014e-308"),
    ("2.225073858507202e-308", 0x0010000000000001, "2.225073858507202e-308"),
    ("1.7976931348623154e308", 0x7FEFFFFFFFFFFFFE, "1.7976931348623155e308"),
    ("1.7976931348623155e308", 0x7FEFFFFFFFFFFFFF, "1.7976931348623157e308"),
    ("1.7976931348623157e308", 0x7FEFFFFFFFFFFFFF, "1.7976931348623157e308"),
    ("-1.7976931348623154e308", 0xFFEFFFFFFFFFFFFE, "-1.7976931348623155e308"),
    ("-1.7976931348623157e308", 0xFFEFFFFFFFFFFFFF, "-1.7976931348623157e308"),
)
CASES = BASE + EDGES
RYU = "ryu::pretty::format64"
ZMIJ = "<f64 as zmij::private::Sealed>::write_to_zmij_buffer"
ONE = 0x3FF0000000000000
# In case order, hash each saved gzip prefixed by its little-endian u32
# length. Pin the known historical differences in addition to the live pair.
ORIGINAL_GZIP = "d1ff5f5f41493f662c90784cdbdc6b02a017bbbb84af47004c0452dcbd651fa3"
PREVIOUS_GZIP = "403a6457ae292e855b1214fd27e5129ef56a4fdf92d19349eddb629c4ee943fd"


def frame(token):
    return '{"PosInfo":{"entity_id":1,"pos_x":' + token + ',"pos_y":0.0,"radius":1.0}}'


def record(token):
    return '{"event":' + frame(token) + ',"tick":7}'


def expected(token, previous):
    return re.sub(r"e(?=[0-9])", "e+", token) if previous else token


class Player:
    def __init__(self, path):
        vm = self.vm = Machine(path)
        legacy = "gw2_rebuild::graphwar_event::GraphwarEvent::"
        if any(name == legacy + "deserialize" for _, name in vm.symbols):
            self.decode = vm.one(legacy + "deserialize")
            self.encode = vm.one(legacy + "serialize")
        else:
            self.decode = vm.pick("::GraphwarEvent>::deserialize")
            self.encode = vm.pick("::GraphwarEvent>::serialize")
        self.buf, self.event, self.out = [vm.alloc(n) for n in (128, 72, 24)]
        print("player decode, encode", hex(self.decode), hex(self.encode))

    def run(self, tag, text):
        vm = self.vm
        data = text.encode()
        check(len(data) <= 128)
        vm.wr(self.buf, data)
        vm.wr(self.event, b"\xa5" * 72)
        vm.invoke(self.decode, self.event, self.buf, len(data))
        check(vm.rq(self.event) == (1 << 63) + tag, text)
        raw = vm.rd(self.event, 72)
        vm.invoke(self.encode, self.out, self.event)
        cap, p, n = struct.unpack("<3Q", vm.rd(self.out, 24))
        check(0 < n <= cap < 4096)
        wire = vm.rd(p, n)
        vm.discard(p, cap, 1)
        check(not vm.blocks, "unexpected player allocation")
        return raw, wire.decode()


def player_formatter(vm):
    entries = {p for p, n in vm.symbols if n in (RYU, ZMIJ)}
    check(len(entries) == 1, ("expected one player float formatter", entries))
    return entries.pop()


def trace_formatter(vm, pc, reg=XMM0, linux=False):
    calls = []

    def trace(u, *args):
        caller = vm.rq(u.reg_read(SP)) if linux else None
        calls.append((caller, u.reg_read(reg) & ((1 << 64) - 1)))

    vm.uc.hook_add(UC_HOOK_CODE, trace, begin=pc, end=pc)
    vm.uc.ctl_flush_tb()
    return calls


def events(name, driver, vm, pc, reg=XMM0, previous=False):
    calls = trace_formatter(vm, pc, reg, linux=name == "Linux")
    changes = []
    for token, bits, out in CASES:
        calls.clear()
        raw, wire = driver.run(26, frame(token))
        check(raw is not None, (name, token, "rejected"))
        fields = struct.unpack_from("<QQQI", raw, 8)
        check(fields == (bits, 0, ONE, 1), (name, token, fields))
        caller = 0x3CB81E if name == "Linux" else None
        check(
            calls == [(caller, x) for x in (bits, 0, ONE)],
            (name, token, "formatter inputs", calls),
        )
        want = frame(expected(out, previous))
        check(wire == want, (name, token, wire, want))
        if wire != frame(out):
            changes.append(token)
    check(len(changes) == (16 if previous else 0), changes)
    print(name, hex(pc), len(CASES), "decoded and re-encoded, differences", changes)


def originals():
    linux = LinuxLayout()
    check(linux.rq(0x9BADA0) == 0x74EAA0, "Linux format slot")
    # Reuse the fixed error timestamp required by the desktop layouts.
    stamps = []
    linux.trace(
        0x906630, lambda u, pc: stamps.append(linux.rd(linux.rq(u.reg_read(SI)), 12))
    )
    check(linux.run(None, b"") == (None, None))
    [stamp] = stamps
    events("Linux", linux, linux, 0x74EAA0)
    android = AndroidLayout()
    events("Android", android, android, 0x6C69A8, D0)
    windows = DesktopLayout("Windows", stamp)
    events("Windows", windows, windows.platform.vm, 0x1804ACC30)
    for arch, data in slices().items():
        img = Mach(arch, data, extra_crates=[b"3ryu"])
        driver = DesktopLayout(arch, stamp, img)
        events(
            "macOS " + arch,
            driver,
            driver.platform.vm,
            img.one(RYU),
            D0 if arch == "arm64" else XMM0,
        )


class WireReader(Reader):
    def __init__(self, path):
        super().__init__(path)
        self.errors = []
        self.calls = trace_formatter(
            self, 0x74EAA0 if self.ref else player_formatter(self), linux=self.ref
        )

    def rewrite(self, line, data, fields=None):
        self.calls.clear()
        result = self.run("probe", data, True)
        check(
            result["inflated"] == line.encode() and result["parsed"] == [line.encode()],
            line,
        )
        check(self.fields == fields, (line, self.fields, fields))
        if fields:
            check(result["tags"] == [(26, 7)], line)
            caller, args = 0x3CB81E, fields[:3]
        else:
            check(not result["tags"] and not result["plain"], line)
            caller, args = 0x74C9B0, (0x43F0000000000000,)
        check(
            self.calls == [(caller if self.ref else None, x) for x in args],
            (line, self.calls),
        )
        return result

    def step(self, op, tick=1, fault=None):
        # Reader moved the guest's own Vec to the recorder. Inspect its live
        # fields before save_game clears the Vec.
        check(op == "save" and self.rq(self.body + 16) <= 1)
        self.fields = None
        if self.rq(self.body + 16):
            p = self.rq(self.body + 8)
            self.fields = struct.unpack("<QQQI", self.rd(p + 8, 28))
        return super().step(op, tick, fault)

    def release(self, u):
        # This is a transient serde error, not necessarily displayed to users.
        if self.reading:
            p = u.reg_read(DI)
            size, align = self.blocks[p]
            if align == 1 and size >= 12 and self.rd(p, 12) == b"invalid type":
                self.errors.append(self.rd(p, size))
        return super().release(u)


def replays(path, previous):
    original, player = WireReader(None), WireReader(path)
    changed = 0
    digests = [sha256(), sha256()]
    for token, bits, out in CASES:
        line = record(token)
        data = fixture_data(line, "gzip")
        fields = (bits, 0, ONE, 1)
        source = original.rewrite(line, data, fields)
        target = player.rewrite(line, data, fields)
        for vm, result, old, digest in zip(
            (original, player),
            (source, target),
            (False, previous),
            digests,
            strict=True,
        ):
            check(
                result["plain"] == (record(expected(out, old)) + "\n").encode(),
                (token, result["plain"]),
            )
            packed = result["packed"]
            digest.update(struct.pack("<I", len(packed)) + packed)
            if token == "1e16":
                print(
                    "reference" if vm.ref else "player",
                    token,
                    result["plain"],
                    len(packed),
                    sha256(packed).hexdigest(),
                )
        different = out != expected(out, previous)
        check((target["plain"] != source["plain"]) == different, (token, "JSONL"))
        check((target["packed"] != source["packed"]) == different, (token, "gzip"))
        changed += different
    check(changed == (16 if previous else 0))
    print(
        "Linux",
        len(CASES),
        "single-record replays, JSONL and gzip differences",
        changed,
    )
    hashes = [d.hexdigest() for d in digests]
    check(
        hashes == [ORIGINAL_GZIP, PREVIOUS_GZIP if previous else ORIGINAL_GZIP], hashes
    )
    print("length-prefixed gzip SHA256", hashes)
    check(not original.errors and not player.errors, "unexpected error on valid input")
    line = '{"event":{"Tick":{"current_tick":5}},"tick":18446744073709551616}'
    data = fixture_data(line, "gzip")
    for vm, old in [(original, False), (player, previous)]:
        vm.rewrite(line, data)
        value = expected("1.8446744073709552e19", old)
        check(
            vm.errors
            == [f"invalid type: floating point `{value}`, expected u32".encode()],
            vm.errors,
        )
    print("overflow tick, temporary error bytes", original.errors, player.errors)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument(
        "--previous",
        action="store_true",
        help="Require the earlier positive exponent plus signs and gzip differences.",
    )
    parser.add_argument("--check", action="store_true", help="Read-only, the default.")
    args = parser.parse_args()
    check(__debug__, "do not use -O")
    check(args.player.is_file(), ("missing player", args.player))
    check(len(BASE) == 22 and len({t for t, _, _ in CASES}) == 40)
    check(sum(expected(out, True) != out for _, _, out in BASE) == 8)
    originals()
    player = Player(args.player)
    pc = player_formatter(player.vm)
    events("player", player, player.vm, pc, previous=args.previous)
    replays(args.player, args.previous)
    print("PASS", "historical differences" if args.previous else "strict equality")


if __name__ == "__main__":
    main()
