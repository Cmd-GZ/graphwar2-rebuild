#!/usr/bin/env python3
"""Follow the 33 unhandled downstream variants through dispatch, stdout and drop.

Decode valid local inputs only. No sockets, actual stdout or game session.
The fixed UTC and captured arguments follow remote_platforms. --previous
expects the old single-argument println path, --player the two-argument path.
"""

import argparse
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from history_recording_pair import ArmRoom, LinuxRoom
from macos_symbols import Mach, slices
from player_machine import player_elf_machines
from remote_platforms import Platform, Reference, inputs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn import arm64_const as a
from unicorn import x86_const as x

# String fields in the downstream default-arm subset of event_layout_truth.
FIELDS = {
    3: (8,), 4: (8, 32), 22: (8,), 34: (8,), 50: (8,), 52: (8,),
    54: (8,), 59: (8,), 62: (0,), 65: (8, 32), 70: (8,),
}
UTC = b"2026-01-01 00:00:00.123 UTC"
PREFIX = b"[" + UTC + b"] src/graphwar_remote_event_handler.rs"


def verify(tag, previous, ops, message, line, expected):
    if previous:
        body = ["timestamp", ("u16", tag), "free-prefix", "print", "free-msg", "free-utc"]
        assert message == expected.removesuffix(b"\n")
    else:
        body = [("discriminant", tag), "print", "free-msg"]
        assert message == expected.removeprefix(PREFIX + b":129 - ").removesuffix(b"\n")
    order = [0, "now", *body, 0]
    for off in FIELDS.get(tag, ()):
        if off:  # Room name capacity occupies the enum head for GameInfo.
            order.append(off)
        order.extend([off + 8, ("free", off)])
    assert ops == order, (tag, ops)
    assert line == expected, (tag, line)


def negatives(tag, previous, ops, message, line, expected):
    # Only the recorded traces change, never the guest's event discriminant.
    bad = []
    if tag == 62:
        altered = ops.copy()
        pos = 3 if previous else 2
        altered[pos] = (altered[pos][0], 17)
        bad = [
            (previous, altered, message, line),
            (previous, ops[1:], message, line),
            (previous, ops[:1] + [8] + ops[1:], message, line),
            (previous, [op for op in ops if op != "free-msg"], message, line),
            (previous, ops[:-1], message, line),
            (previous, ops, message + b"\n", line),
            (previous, ops, message, line[:-1]),
            (not previous, ops, message, line),
        ]
    elif tag == 4:
        altered = ops.copy()
        altered[-1], altered[-4] = altered[-4], altered[-1]
        bad.append((previous, altered, message, line))
    for args in bad:
        try:
            verify(tag, *args, expected)
        except AssertionError:
            continue
        raise AssertionError(("accepted incorrect trace", tag, args))
    return len(bad)


class Probe(Platform):
    def __init__(self, name, stamp, *, image=None, path=None, previous=False):
        self.active = False
        self.previous = previous
        self.base = 0
        self.outputs = []
        self.drops = []
        self.clocks = 0
        if name in ("Linux", "Android"):
            self.name, self.stamp = name, stamp
            self.windows = False
            self.android = self.arm = name == "Android"
            self.args = (
                (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1, a.UC_ARM64_REG_X2)
                if self.arm else (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX)
            )
            self.vm = m = (ArmRoom if self.arm else LinuxRoom)(path)
            self.decode, self.server = m.decoder, m.remote
            if path:
                def find(end):
                    (site,) = {pc for pc, s in m.names if s.endswith(end)}
                    return site

                now, stdout, self.format, free = map(find, (
                    ("::Utc>::now", "::Utc::now"), "std::io::stdio::_print",
                    "alloc::fmt::format::format_inner", "__rustc::__rust_dealloc",
                ))
            elif self.arm:
                now, stdout, self.format, free = 0x6C30F8, 0x81A7FC, 0x82FA28, 0x4D93F4
            else:
                now, stdout, self.format, free = 0x74B510, 0x906630, 0x91DED0, 0x528070
            for p, callback in [(now, self.clock), (stdout, self.capture)]:
                m.uc.hook_add(UC_HOOK_CODE, callback, begin=p, end=p)
        else:
            super().__init__(name, stamp, image)
            m = self.vm
            if self.windows:
                self.base = m.pe.image_base
                (free,) = [
                    pc for pc, names in m.text.items()
                    if any(n.endswith("___rust_dealloc") for n in names)
                ]
            else:
                free = image.one("__rustc::__rust_dealloc")
        self.pc = a.UC_ARM64_REG_PC if self.arm else x.UC_X86_REG_RIP
        if name == "Linux":
            original = m.hooks[free]
            m.hooks[free] = lambda u: self.dealloc(u) or original(u)
        else:
            m.uc.hook_add(UC_HOOK_CODE, self.dealloc, begin=free, end=free)
        m.uc.hook_add(UC_HOOK_CODE, self.inner, begin=self.format, end=self.format)
        self.event = m.alloc(72)
        m.uc.hook_add(UC_HOOK_MEM_READ, self.read, begin=self.event, end=self.event + 71)
        m.uc.ctl_flush_tb()
        role = "previous" if previous else "player" if path else "original"
        digest = sha256(path.read_bytes()).hexdigest() if path else ""
        print(name, role, digest, hex(self.server - self.base))

    def caller(self, u):
        ret = (u.reg_read(a.UC_ARM64_REG_LR) if self.arm
               else self.vm.rq(u.reg_read(x.UC_X86_REG_RSP)))
        return hex(ret - self.base)

    def read(self, u, op, p, n, v, _):
        if self.active:
            assert n == 8
            self.ops.append(p - self.event)
            if p == self.event:
                self.sites.append(("head", hex(u.reg_read(self.pc) - self.base)))

    def dealloc(self, u, *_):
        if self.active:
            ptr, cap, align = (u.reg_read(r) for r in self.args[:3])
            assert ptr in self.watched, ("unexpected deallocation", cap, self.ops)
            kind, size = self.watched.pop(ptr)
            assert (cap, align) == (size, 1)
            self.ops.append(kind)

    def clock(self, u, *_):
        assert self.active
        self.ops.append("now")
        self.sites.append(("now-return", self.caller(u)))
        super().clock(u)

    def inner(self, u, *_):
        if not self.active:
            return
        m = self.vm
        args = u.reg_read(self.args[1 if self.arm else 2])
        first, fn = unpack("<2Q", m.rd(args, 16))
        if not self.previous:
            disc = m.rq(first)
            assert disc < 74, "expected logical discriminant in inner format"
            self.ops.append(("discriminant", disc))
        elif self.ops[-1] == "now":
            # The old first argument is a borrowed &str.
            ptr, size = unpack("<2Q", m.rd(first, 16))
            assert size == len(UTC) and m.rd(ptr, size) == UTC, "expected previous UTC prefix"
            self.watched[ptr] = ("free-utc", 32)
            self.ops.append("timestamp")
        else:
            cap, ptr, size = unpack("<3Q", m.rd(first, 24))
            assert len(PREFIX) == size <= cap and m.rd(ptr, size) == PREFIX
            self.watched[ptr] = ("free-prefix", cap)
            raw = m.rd(m.rq(args + 16), 2)
            self.ops.append(("u16", unpack("<H", raw)[0]))
            fn = m.rq(args + 24)
        self.sites.append(("format-return", self.caller(u), "callback", hex(fn - self.base)))

    def capture(self, u, *_):
        assert self.active
        self.ops.append("print")
        self.sites.append(("print-return", self.caller(u)))
        m = self.vm
        template, args = (u.reg_read(r) for r in self.args[:2])
        p = m.rq(args + (0 if self.previous else 16))
        cap, ptr, size = unpack("<3Q", m.rd(p, 24))
        assert 0 < size <= cap <= 4096
        self.watched[ptr] = ("free-msg", cap)
        self.message = m.rd(ptr, size)
        if self.previous:
            clone = m.alloc(40 + cap)
            m.wr(clone, pack("<5Q", clone + 16, m.rq(args + 8), cap, clone + 40, size)
                 + self.message)
            self.outputs.append((template, clone))
            self.ret(u)
        else:
            super().capture(u)

    def fire(self, row, expected, negative):
        m = self.vm
        data = row["event"].encode()
        wire = m.alloc(len(data))
        m.wr(wire, data)
        e = self.event
        self.aggregate(self.decode, e, wire, len(data))
        tag = row["tag"]
        assert m.rq(e) == row["head"] == (17 if tag == 62 else (1 << 63) + tag)
        self.ops, self.sites, self.watched = [], [], {}
        self.message = None
        for off in FIELDS.get(tag, ()):
            cap, ptr, size = unpack("<3Q", m.rd(e + off, 24))
            assert 0 < size <= cap <= 4096 and m.rd(ptr, size) in data
            self.watched[ptr] = (("free", off), cap)
        # These default arms need neither a queue nor a resolver.
        self.active = True
        m.invoke(self.server, e, 0, 0)
        self.active = False
        assert not self.watched
        ((template, args),) = self.outputs
        self.outputs.clear()
        out = m.alloc(24)
        self.aggregate(self.format, out, template, args)
        got = m.rd(m.rq(out + 8), m.rq(out + 16))
        sample = tag, self.previous, self.ops, self.message, got, expected.encode()
        verify(*sample)
        if tag == 62:
            print("GameInfo head=17", self.ops, self.sites)
        return negatives(*sample) if negative else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    for kind in ("previous", "player"):
        parser.add_argument("--" + kind, type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    machines = player_elf_machines(args.previous, args.player)
    all_frames = inputs()
    frames = [(row, line) for up, row, line in all_frames if not up]
    tags = {r["tag"] for r, _ in frames}
    assert len(tags) == len(frames) == 33 and FIELDS.keys() <= tags
    assert sum(map(len, FIELDS.values())) == 13
    stamp = Reference().run_full(all_frames[:1])

    def run(name, **kw):
        p = Probe(name, stamp, **kw)
        rejected = sum(p.fire(row, line, args.negative) for row, line in frames)
        assert p.clocks == 33 and rejected == (9 if args.negative else 0)
        print("33 diagnostics, 13 owned strings released, rejected", rejected)

    for name in ("Linux", "Android", "Windows"):
        run(name)
    for arch, data in slices().items():
        run(arch, image=Mach(arch, data, extra_crates=[b"__rust_dealloc"]))
    for path in args.previous + args.player:
        run("Android" if machines[path] == 183 else "Linux",
            path=path, previous=path in args.previous)


if __name__ == "__main__":
    main()
