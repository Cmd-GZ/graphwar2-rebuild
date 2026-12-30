#!/usr/bin/env python3
"""Observe the real fragment, optional-token and filtered-token buffers.

Follow text through the Linux parser and converter in the same x86-64
machine. The regex, token constructor and collection code run unmodified.
The harness provides heap storage, TLS and imported memory operations.
"""

import argparse
import json
from collections import Counter
from pathlib import Path
from struct import pack, unpack, iter_unpack

from unicorn import UC_HOOK_CODE

from addr_probe import Ctx
from math_function_oracle import token
from player_machine import ReleaseMachine, SP, DI, SI, DX

ROOT = Path(__file__).resolve().parents[2]
# Parser, FunctionToken::new, Regex drop, reorder_recursive.
SITES = {
    48: (0x1A47A0, 0x223A90, 0x19BD80, 0x21B3D0),
    50: (0x21FC90, 0x165520, 0x219650, 0x1CF600),
    60: (0x4ED670, 0x47FD60, 0x501560, 0x4F5450),
}
# Release order. The boolean denotes an immediate caller in MathFunction::new.
ORDER = (("options", True), ("filtered", True), ("fragments", True))
CONTROLS = {
    "previous": (("reused", False), ("filtered", True)),
    "collect": (("options", False), ("filtered", True), ("fragments", True)),
}


def tags(data):
    # Ignore unspecified payload words of unit variants.
    return " ".join(token(i, bits) for i, bits in iter_unpack("<QQ", data))


class Parser(ReleaseMachine):
    def __init__(self, version, path=None):
        super().__init__(version, path)
        if self.original:
            self.parser, self.constructor, self.drop, self.reorder = SITES[version]
        else:
            self.parser = self.pick("::MathFunction>::new")
            self.constructor = self.pick("::FunctionToken>::new")
            self.reorder = self.pick("::PolishNotationConverter>::reorder_recursive")
            drops = (
                "drop_in_place::<regex::regex::string::Regex>",
                "drop_glue::<regex::regex::string::Regex>",
            )
            (self.drop,) = {a for a, name in self.symbols if name.endswith(drops)}
        start, self.end = Ctx(self.binary_file).fde_extent(self.parser)
        assert start == self.parser
        for pc in (self.constructor, self.drop, self.reorder):
            self.uc.hook_add(UC_HOOK_CODE, self.enter, begin=pc, end=pc)
        pc = self.one("__rustc::__rust_dealloc")
        free = self.hooks[pc]

        def release(uc):
            ptr, size, align = map(uc.reg_read, (DI, SI, DX))
            if self.seen and not self.regex_dropped and ptr >= self.fragments:
                assert align == 8
                ret = self.rq(uc.reg_read(SP))
                self.releases.append(
                    (ptr, self.parser < ret < self.end, self.rd(ptr, size))
                )
            return free(uc)

        self.hooks[pc] = release

    def enter(self, uc, pc, size, user):
        if pc == self.reorder:
            if self.infix is None:
                assert self.regex_dropped
                self.infix = self.vector(uc.reg_read(DI))
        elif pc == self.drop:
            assert not self.regex_dropped
            self.regex_dropped = True
        else:
            if self.rq(uc.reg_read(SP)) == self.RET_SENTINEL:
                return
            ptr, length = map(uc.reg_read, (DI, SI))
            assert self.rd(ptr, length) == self.matches[self.seen].encode()
            pair = pack("<QQ", ptr, length)
            if not self.seen:
                self.identify(pair)
            assert self.rd(self.fragments + 16 * self.seen, 16) == pair
            if self.seen in self.replace:
                # Only the separate negative-fragment trials take this path.
                uc.reg_write(DI, self.invalid)
                uc.reg_write(SI, 1)
            self.seen += 1

    def identify(self, first):
        # The harness allocator grows monotonically. The option Vec, if
        # separate, is still uninitialized on the first constructor call.
        n = 16 * len(self.matches)
        (self.fragments,) = [
            p
            for p, (size, align) in self.blocks.items()
            if size >= n and align == 8 and self.rd(p, 16) == first
        ]
        self.capacity = self.blocks[self.fragments][0] // 16
        self.initial = self.rd(self.fragments, n)
        options = [
            p
            for p, layout in self.blocks.items()
            if p > self.fragments
            and layout == (n, 8)
            and self.rd(p, n) == bytes([self.FILL]) * n
        ]
        assert len(options) <= 1
        self.options = options[0] if options else self.fragments

    def vector(self, addr):
        cap, ptr, n = unpack("<3Q", self.rd(addr, 24))
        assert 0 <= n <= cap and n < 4096
        return tags(self.rd(ptr, 16 * n)) if n else ""

    def parse(self, row, replace=()):
        self.replace = replace
        self.matches = row["matched"]
        self.seen = self.capacity = 0
        self.releases = []
        self.regex_dropped = False
        self.infix = None
        data = row["text"].encode()
        ptr = self.new(len(data), 1) if data else 1
        if data:
            self.wr(ptr, data)
        arg, out = self.alloc(24), self.alloc(24)
        self.wr(arg, pack("<QQQ", len(data), ptr, len(data)))
        self.invoke(self.parser, out, arg)
        assert self.regex_dropped and self.seen == len(self.matches)
        assert (self.infix or "") == row["infix"] and self.vector(out) == row["prefix"]
        cap, ptr, _ = unpack("<QQQ", self.rd(out, 24))
        if cap:
            self.discard(ptr, cap * 16, 8)
        assert not self.blocks
        sig = []
        for p, direct, b in self.releases:
            if p == self.fragments == self.options:
                role = "reused"
            elif p == self.fragments:
                role = "fragments"
            else:
                role = "options" if p == self.options else "filtered"
            used = 16 * (self.seen - (len(replace) if role == "filtered" else 0))
            assert len(b) >= used
            if role == "fragments":
                assert b[:used] == self.initial
            else:
                if role in ("options", "reused") and replace:
                    words = list(iter_unpack("<QQ", b[:used]))
                    assert [
                        j for j, (tag, _) in enumerate(words) if tag == self.none
                    ] == list(replace)
                    text = " ".join(
                        token(*pair) for j, pair in enumerate(words) if j not in replace
                    )
                else:
                    text = tags(b[:used])
                assert text == row["raw"]
            sig.append((role, direct, len(b)))
        return tuple(sig)

    def missing(self, order):
        # The normal regex corpus contains no constructor misses. Supply the
        # invalid fragment X at the call boundary, leaving input bytes alone.
        self.seen = 0
        self.invalid = self.alloc(1)
        self.wr(self.invalid, b"X")
        self.none = self.invoke(self.constructor, self.invalid, 1)
        assert self.none in (20, (1 << 64) - 1) and (
            not self.original or self.none == 20
        )
        rows = [
            ("xx", (0,), "0", "0", "0"),
            ("xx", (1,), "0", "0", "0"),
            ("x+x", (1,), "0 0", "0 6 0", "6 0 0"),
            ("x+x", (0, 1, 2), "", "", ""),
        ]
        for text, replace, raw, infix, prefix in rows:
            sig = self.parse(
                dict(
                    text=text, matched=list(text), raw=raw, infix=infix, prefix=prefix
                ),
                replace,
            )
            expected = tuple(item for item in order if raw or item[0] != "filtered")
            assert tuple((k, j) for k, j, _ in sig) == expected, (text, replace, sig)
        print("Injected fragment X", hex(self.none), len(rows), "cases")


def check(machine, rows, order=ORDER):
    result = []
    spare = Counter()
    for i, row in enumerate(rows):
        sig = machine.parse(row)
        n = len(row["matched"])
        assert tuple((role, direct) for role, direct, _ in sig) == (
            order if n else ()
        ), (i, sig)
        spare["spare" if machine.capacity > n else "exact" if n else "empty"] += 1
        result.append(sig)
    print(machine.binary_file.name, hex(machine.parser), dict(spare))
    machine.missing(order)
    return result


def main():
    if not __debug__:
        raise SystemExit("Assertions must be enabled")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--player", type=Path, action="append", required=True)
    ap.add_argument(
        "--history",
        action="store_true",
        help="also require the Linux .48 and .50 releases",
    )
    for role in CONTROLS:
        ap.add_argument("--" + role, type=Path, action="append", default=[])
    args = ap.parse_args()
    fixture = ROOT / "re/fixtures/math_function_truth.jsonl"
    rows = [r for r in map(json.loads, fixture.read_text().splitlines()) if "text" in r]
    assert len(rows) == 81 and sum(len(r["matched"]) for r in rows) == 946
    expected = check(Parser(60), rows)
    if args.history:
        for v in (48, 50):
            assert check(Parser(v), rows) == expected, v
    else:
        print("Linux 2.0.48 and 2.0.50 not requested")
    for path in args.player:
        assert check(Parser(None, path), rows) == expected, path
    for role, order in CONTROLS.items():
        for path in getattr(args, role):
            negative = check(Parser(None, path), rows, order)
            assert sum(x != y for x, y in zip(negative, expected, strict=True)) == 79
            print("Expected differences", role, 79)


if __name__ == "__main__":
    main()
