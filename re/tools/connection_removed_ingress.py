#!/usr/bin/env python3
"""Check ConnectionRemoved on both decoded dispatch paths, using real client modules.

No socket, decoder or Godot. Test client queue ownership, not a connected room.
The only upstream substitute made at queue lock is another valid synthetic
String allocation. Downstream, change the synthetic length and ID when the
manager gains a strong owner. Neither change models concurrent gameplay.

--player requires early upstream capture and one inner formatter carrying
the full downstream payload. --previous checks the earlier wildcard/deferred
drop and single-argument stdout. --bound isolates the upstream change alone.
"""

import argparse
import json
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from history_recording_pair import ArmRoom, LinuxRoom
from linux_oracle import ROOT, LinuxOracle
from macos_name_dispatch import Probe as MacProbe
from macos_symbols import Mach, slices
from player_machine import player_elf_machines, rustc_196
from remote_platforms import Platform
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as a
from unicorn import x86_const as x
from windows_name_rank import B, WindowsRoom

HIGH = 1 << 63
MASK = 2 * HIGH - 1
CALLER, FIELD = 0xFED123AB, 0x01234567
REMOTE = "src/graphwar_remote_event_handler.rs"
STOPS = {
    "up": (REMOTE, 311, 21),
    "first": (REMOTE, 464, 23),
    "queue": ("src/graphwar_game_state_manager.rs", 256, 26),
    "second": (REMOTE, 466, 23),
}


def reasons():
    path = ROOT / "fixtures/remote_output_truth.jsonl"
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    selected = [r for r in rows if r["tag"] == 6 and not r["upstream"]]
    pairs = {r["reason"]: r["line"].encode() for r in selected}
    assert len(selected) == len(pairs) == 7 and None in pairs and "" in pairs
    return pairs


class Stop(Exception):
    pass


def borrow_stop(m, p):
    text, n, line, col = unpack("<QQII", m.rd(p, 24))
    assert 0 < n < 256
    raise Stop(m.rd(text, n).decode(), line, col)


class Windows(WindowsRoom):
    def free_record(self, u, *args):
        super().free_record(u, *args)
        self.watch(u)


class Mac(MacProbe):
    def enter(self, u, pc, n, data):
        if pc == self.panic:
            borrow_stop(self.vm, u.reg_read(self.vm.args[0]))
        super().enter(u, pc, n, data)


def verify_order(ops, role, up, arch, staged, stop, incoming, previous, alternate):
    late = role == "previous"
    single = role != "player"
    expected = ["e0"]
    if up:
        if not late:
            expected += ["e8", "e16"]
    else:
        # Intel macOS loads the same four words in a different order.
        fields = ["e8", "e16", "e24"] if single else ["e8", "e16", "e24", "e32"]
        if arch == "x86_64":
            fields = ["e32", "e24", "e8", "e16"]
        expected += fields + ["retain", "G?"]
        if stop != "first":
            expected += ["G+", "state7"]
    if stop != "first":
        expected += ["Q?"]
    if stop not in ("up", "first", "queue"):
        expected += ["Q+", "buffer" if staged else "append", "Q-"]
        if up:
            if late:
                expected += ["e0", "e8"] + (["e16"] if incoming else [])
            if incoming:
                expected += ["free-alternate" if late and alternate else "free-input"]
        else:
            expected += ["G-", "now"] + ["fmt"] * (2 if single else 1)
            expected += ["stdout", "free-message", "G?"]
            if stop != "second":
                expected += ["G+"]
                if previous:
                    expected += ["free-previous"]
                # Compilers schedule the final stores and RefMut release differently.
                if arch == "android":
                    expected += ["G-", "cap", "ptr", "len"]
                elif arch == "x86_64":
                    expected += ["len", "ptr", "cap", "G-"]
                elif arch == "arm64" or single:
                    expected += ["cap", "ptr", "len", "G-"]
                else:
                    expected += ["len", "cap", "ptr", "G-"]
                expected += ["release"]
    assert ops == expected, (role, up, stop, ops, expected)


class Dispatch(Platform):
    def __init__(self, arch, stamp, role="player", path=None, image=None):
        self.arm = arch in ("android", "arm64")
        self.android = arch == "android"
        self.mac = arch in ("arm64", "x86_64")
        self.windows = arch == "windows"
        self.arch, self.stamp, self.role, self.path = arch, stamp, role, path
        self.none = MASK if self.mac or (path and not rustc_196(path)) else HIGH
        self.active = False
        self.outputs = []
        self.clocks = 0
        if self.mac:
            self.guest = Mac(image)
            self.vm = m = self.guest.vm
            self.up, self.down, self.pump = self.guest.up, self.guest.down, self.guest.pump
            self.pc, self.args = m.pc, m.args
            now, stdout, self.format, free = map(
                image.one,
                (
                    "<chrono::offset::utc::Utc>::now",
                    "std::io::stdio::_print",
                    "alloc::fmt::format::format_inner",
                    "__rustc::__rust_dealloc",
                ),
            )
            self.guest.open()
            self.client = self.guest.client
        else:
            self.vm = m = Windows() if self.windows else (ArmRoom if self.arm else LinuxRoom)(path)
            self.down, self.pump = m.remote, m.pump
            self.pc = a.UC_ARM64_REG_PC if self.arm else x.UC_X86_REG_RIP
            self.args = (
                (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1, a.UC_ARM64_REG_X2)
                if self.arm
                else (
                    m.ARGS
                    if self.windows
                    else (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX)
                )
            )
            if path:

                def find(end):
                    (p,) = {p for p, name in m.names if name.endswith(end)}
                    return p

                self.up = m.pick(
                    "::GraphwarRemoteEventHandler>::handle_client_remote_event::<std::net::tcp::TcpStream>"
                )
                panic = m.pick("core::cell::panic_already_borrowed")
                now, stdout, self.format, free = map(
                    find,
                    (
                        ("::Utc>::now", "::Utc::now"),
                        "std::io::stdio::_print",
                        "alloc::fmt::format::format_inner",
                        "__rustc::__rust_dealloc",
                    ),
                )
            elif self.windows:
                self.up, panic = m.up, B + 0x135F430
                m.watch = self.dealloc
                now, stdout, self.format = B + 0x48B850, B + 0x1313150, B + 0x1352E60
            elif self.arm:
                self.up, panic = 0x3E3AD0, 0x836C70
                now, stdout, self.format, free = 0x6C30F8, 0x81A7FC, 0x82FA28, 0x4D93F4
            else:
                self.up, panic = 0x3DEE00, 0x9252F0
                now, stdout, self.format, free = 0x74B510, 0x906630, 0x91DED0, 0x528070
            m.uc.hook_add(
                UC_HOOK_CODE,
                lambda u, *_: borrow_stop(m, u.reg_read(self.args[0])),
                begin=panic,
                end=panic,
            )
            m.open_client()
            self.client = m.client
        if self.mac or self.arm:
            m.uc.hook_add(UC_HOOK_CODE, self.dealloc, begin=free, end=free)
        elif not self.windows:
            original = m.hooks[free]
            m.hooks[free] = lambda u: self.dealloc(u) or original(u)
        for p, callback in [(now, self.clock), (self.format, self.inner), (stdout, self.capture)]:
            m.uc.hook_add(UC_HOOK_CODE, callback, begin=p, end=p)
        self.event, self.stream = m.alloc(72), m.alloc(16)
        self.q = m.rq(self.client)
        # Resolve the sole tag 6 subscriber in the ctor's live registry.
        (self.g,) = [
            m.rq(m.rq(v + 8))
            for b in LinuxOracle.buckets(m, self.client + 16, 56)
            if m.rq(b) == 6
            for v in LinuxOracle.buckets(m, b + 8, 24)
        ]
        registry = m.rq(self.client + 64)
        managers = [m.rq(p + 16) for p in LinuxOracle.buckets(m, registry + 24, 32)]
        assert len(managers) == len(set(managers)) == 22 and self.g in managers
        assert self.q == m.rq(self.client + 8) and m.rq(self.q) == 24
        self.reason = self.g + 192
        self.state = self.g + 312
        assert m.rq(self.g + 240) == self.q and m.rd(self.state, 1) == b"\0"
        assert self.text(self.reason) is None and self.queues() == ([], [])
        for p, n, kind, name in (
            (self.event, 72, UC_HOOK_MEM_READ, "e"),
            (self.g, 320, UC_HOOK_MEM_WRITE, "G"),
            (self.q, 81, UC_HOOK_MEM_WRITE, "Q"),
            (self.g + 16, 8, UC_HOOK_MEM_READ, "G?"),
            (self.q + 16, 8, UC_HOOK_MEM_READ, "Q?"),
        ):
            m.uc.hook_add(kind, self.changed, (p, name), begin=p, end=p + n - 1)
        m.uc.ctl_flush_tb()
        base = B if self.windows else 0
        label = f"macOS-{arch}" if self.mac else arch
        print(
            label,
            role if path else "original",
            sha256(path.read_bytes()).hexdigest() if path else "",
            f"up={self.up - base:#x} down={self.down - base:#x}",
        )

    def text(self, p):
        m = self.vm
        cap, ptr, n = unpack("<3Q", m.rd(p, 24))
        if cap == self.none:
            return None
        assert ptr and n <= cap <= 4096, (cap, ptr, n)
        return cap, ptr, m.rd(ptr, n) if n else b""

    def queues(self):
        m = self.vm

        def item(p):
            tag = m.rq(p) - HIGH
            if tag == 6:
                assert self.text(p + 8) is None
                return tag, unpack("<I", m.rd(p + 32, 4))[0]
            assert tag == 30, tag
            return tag, m.rd(p + 8, 1)[0]

        cap, base, head, n, size, buf, k = unpack("<7Q", m.rd(self.q + 24, 56))
        assert n <= cap and k <= size and n + k <= 32
        return [item(base + 72 * ((head + i) % cap)) for i in range(n)], [
            item(buf + 72 * i) for i in range(k)
        ]

    def mark(self, u, label):
        self.ops.append(label)
        self.sites.append(f"{u.reg_read(self.pc) - (B if self.windows else 0):#x}/{label}")

    def changed(self, u, op, p, n, v, watch):
        if not self.active:
            return
        base, name = watch
        off = p - base
        m = self.vm
        if name == "e":
            assert n == 8
            self.mark(u, "e" + str(off))
        elif name.endswith("?"):
            if m.rq(p) != MASK:  # exclude RefMut release
                self.mark(u, name)
        elif off == 16:
            assert n == 8 and v & MASK in (0, MASK) and m.rq(p) + (v & MASK) == MASK
            if name == "Q" and not v:
                assert self.queues() == self.expected
            self.mark(u, name + ("+" if v else "-"))
            if self.alternate and name == "Q" and v:
                m.wr(self.event + 16, pack("<Q", self.alternate[1]))
                self.injected = True
        elif name == "Q":
            if off in (48, 72):
                self.mark(u, "append" if off == 48 else "buffer")
        elif off == 0:
            assert v in (1, 2)
            self.mark(u, "retain" if v == 2 else "release")
            if self.change and not self.upstream and v == 2:
                m.wr(self.event + 24, pack("<QI", 3, CALLER))
                self.injected = True
        elif off == 312:
            assert n == 1 and v == 7
            self.mark(u, "state7")
        else:
            assert n == 8
            self.mark(u, {192: "cap", 200: "ptr", 208: "len"}[off])

    def dealloc(self, u, *_):
        if self.active:
            p, cap, align = (u.reg_read(r) for r in self.args[:3])
            if p in self.watched:
                label, size = self.watched[p]
                assert (cap, align) == (size, 1)
                self.mark(u, "free-" + label)

    def watch(self, label, field):
        if field is not None and field[0]:
            size, p, _ = field
            assert p not in self.watched
            self.watched[p] = (label, size)
            return True
        return False

    def clock(self, u, *_):
        self.mark(u, "now")
        super().clock(u)

    def inner(self, u, *_):
        if not self.active:
            return
        self.mark(u, "fmt")
        if self.role == "player":
            p = self.vm.rq(u.reg_read(self.args[1 if self.arm else 2]))
            cap = self.none if self.input is None else self.input[0]
            assert self.vm.rq(p) == cap, "formatter did not retain the reason"
            assert self.text(p) == self.input and self.vm.rd(p + 24, 4) == pack("<I", FIELD)

    def capture(self, u, *_):
        self.mark(u, "stdout")
        m = self.vm
        assert self.text(self.reason) == self.previous and self.queues() == self.expected
        assert m.rq(self.g + 16) == m.rq(self.q + 16) == 0 and m.rq(self.g) == 2
        template, args = (u.reg_read(r) for r in self.args[:2])
        assert (m.rd(m.rq(args), 12) == self.stamp) == (self.role == "player"), "stdout shape"
        if self.role == "player":
            assert self.watch("message", self.text(m.rq(args + 16)))
            super().capture(u)
        else:
            # Old builds pass a single formatted String, not (Utc, String).
            msg = self.text(m.rq(args))
            assert self.watch("message", msg)
            cap, _, raw = msg
            clone = m.alloc(40 + cap)
            m.wr(clone, pack("<5Q", clone + 16, m.rq(args + 8), cap, clone + 40, len(raw)) + raw)
            self.outputs.append((template, clone))
            self.ret(u)
        if self.stop == "second":
            m.wr(self.g + 16, pack("<Q", 1))

    def string(self, reason, slack):
        if reason is None:
            return self.none, 1, 0
        raw = reason.encode()
        cap = len(raw) + slack
        ptr = 1
        if cap:
            ptr = self.vm.alloc(cap) if self.arm or self.mac else self.vm.new(cap, 1)
            if self.mac:
                self.guest.blocks[ptr] = cap
            self.vm.wr(ptr, raw + b"." * slack)
        return cap, ptr, len(raw)

    def fire(self, why, up=False, *, change=False, stop=None, slack=9):
        m = self.vm
        self.change, self.upstream, self.stop = change, up, stop
        self.ops, self.sites, self.watched = [], [], {}
        self.injected = False
        self.previous = self.text(self.reason)
        prior = self.watch("previous", self.previous)
        m.wr(self.event, pack("<4QI36x", HIGH + 6, *self.string(why, slack), FIELD))
        self.input = self.text(self.event + 8)
        incoming = self.watch("input", self.input)
        self.alternate = self.string(why, slack) if change and up else None
        if self.alternate:
            assert incoming and self.watch("alternate", self.alternate)
        initial = m.rd(self.state, 1)
        self.expected = self.queues()
        staged = m.rd(self.q + 80, 1) == b"\1"
        if not stop or stop == "second":
            self.expected[staged].append((6, CALLER) if up else (30, 7))
        assert unpack("<3Q", m.rd(self.g, 24)) == (1, 9, 0) and m.rq(self.q + 16) == 0
        if stop in ("up", "first", "queue"):
            m.wr((self.g if stop == "first" else self.q) + 16, pack("<Q", 1))
        self.active = True
        try:
            if up:
                m.invoke(self.up, CALLER, self.event, self.stream, self.client, self.client + 64)
            else:
                m.invoke(self.down, self.event, self.client, self.client + 64)
        except Stop as exc:
            assert stop, exc
            file, line, col = exc.args
            assert file == STOPS[stop][0] and line > 0 and col > 0
            if not self.path:
                assert exc.args == STOPS[stop]
            self.locations.append(f"{file}:{line}:{col}")
        else:
            assert not stop
        finally:
            self.active = False
        criteria = (self.role, up, self.arch, staged, stop, incoming, prior, bool(self.alternate))
        verify_order(self.ops, *criteria)
        assert self.change == self.injected and self.queues() == self.expected
        assert m.rd(self.q + 80, 1) == bytes([staged])
        assert self.text(self.reason) == (self.previous if up or stop else self.input)
        assert m.rd(self.state, 1) == (initial if up or stop == "first" else b"\7")
        if stop:
            expected = (1, 0, 1) if stop == "up" else (2, 1, 0) if stop != "queue" else (2, MASK, 1)
            assert (m.rq(self.g), m.rq(self.g + 16), m.rq(self.q + 16)) == expected
            # The hook stops before unwinding. Restore the borrowed test headers.
            m.wr(self.g, pack("<3Q", 1, 9, 0))
            m.wr(self.q + 16, bytes(8))
        else:
            assert unpack("<3Q", m.rd(self.g, 24)) == (1, 9, 0) and m.rq(self.q + 16) == 0
        if not up and stop in (None, "second"):
            ((template, data),) = self.outputs
            self.outputs.clear()
            out = m.alloc(24)
            self.aggregate(self.format, out, template, data)
            assert self.text(out)[2] == self.lines[why]
            self.prints += 1
        else:
            assert not self.outputs
        if change:
            print(*self.sites)
            self.samples.append((self.ops, criteria))
        self.count += 1

    def drain(self):
        m = self.vm
        before = (m.rd(self.state, 1), self.text(self.reason))
        m.invoke(self.pump, self.client + 8)
        assert self.queues() == ([], []) and before == (m.rd(self.state, 1), self.text(self.reason))

    def run(self, negative):
        self.lines = reasons()
        self.locations, self.samples = [], []
        self.count = self.prints = 0
        text = "You have been kicked."
        self.fire(text, True, change=True)
        self.drain()
        self.fire("Incompatible version.")
        self.fire(text, change=True)
        self.drain()
        for i, why in enumerate(self.lines):
            self.fire(why, True, slack=0 if why == "" else 9)
            self.fire(why, slack=0 if why == "" else 5)
            if i == 3:
                self.drain()
        self.drain()
        self.vm.wr(self.q + 80, b"\1")
        self.fire("")
        self.fire(text, True)
        self.fire(text)
        self.vm.wr(self.q + 80, b"\0")
        for stop in STOPS:
            self.fire("Incompatible version.", stop == "up", stop=stop)
        assert self.count == 24 and self.clocks == self.prints == 12 and len(self.locations) == 4
        print("stops", *self.locations)
        print("checked", self.count, "dispatches,", self.prints, "stdout lines, 4 borrow stops")
        if negative:
            rejected = 0
            for ops, criteria in self.samples:
                role, up, *rest = criteria
                if up:
                    other = "bound" if role == "previous" else "previous"
                    swaps = [("e8", "Q?"), ("Q+", "append"), ("Q-", ops[-1])]
                else:
                    other = "bound" if role == "player" else "player"
                    swaps = [
                        ("e24", "retain"),
                        ("state7", "Q?"),
                        ("G-", "now"),
                        ("fmt", "stdout"),
                        ("stdout", "free-message"),
                        ("free-previous", "ptr"),
                    ]
                variants = [(ops, (other, up, *rest))]
                for left, right in swaps:
                    bad = ops.copy()
                    i, j = ops.index(left), ops.index(right)
                    bad[i], bad[j] = bad[j], bad[i]
                    variants.append((bad, criteria))
                if up:
                    wrong = "free-input" if role == "previous" else "free-alternate"
                    variants.append((ops[:-1] + [wrong], criteria))
                for bad, check in variants:
                    try:
                        verify_order(bad, *check)
                    except AssertionError:
                        rejected += 1
                    else:
                        raise AssertionError(("accepted", bad, check))
            assert rejected == 12
            print("rejected", rejected, "mutations or wrong role")


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    for role in ("previous", "bound", "player"):
        parser.add_argument("--" + role, action="append", type=Path, default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    images = player_elf_machines(args.previous, args.bound, args.player)
    # Utc at 2026-01-01 00:00:00.123, as captured by remote_platforms.Reference.
    stamp = bytes.fromhex("1a40fd00 00000000 c0d45407")
    for arch in ("linux", "android", "windows"):
        Dispatch(arch, stamp).run(args.negative)
    extra = [
        b"panic_already",
        b"__rust_dealloc",
        b"3Utc3now",
        b"5stdio6__print",
        b"5alloc3fmt6format12format_inner",
    ]
    for arch, data in slices().items():
        Dispatch(arch, stamp, image=Mach(arch, data, extra_crates=extra)).run(args.negative)
    for role in ("previous", "bound", "player"):
        for path in getattr(args, role):
            arch = "android" if images[path] == 183 else "linux"
            Dispatch(arch, stamp, role, path).run(args.negative)


if __name__ == "__main__":
    main()
