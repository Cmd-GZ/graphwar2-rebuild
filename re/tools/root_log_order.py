#!/usr/bin/env python3
"""Trace Linux root log calls in Unicorn with synthetic handles, TLS, clocks and media.

Godot and the file writer are stubbed. For ready, execute only the log between
the crash reporter and first base guard. Stop borrow conflicts at the panic
entry. --video also checks the summary and clip paths. --previous requires
the older single-format root logs and borrowed str TLS argument.
"""

import argparse
import struct
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, x86_const as reg

from media_frame_paths import FrameProbe, sample
from ready_copies import target
from replay_capture_oracle import Video
from screenshot_lifetime import DI, IP, MASK, PERMISSION, SI, SP, Probe, equal, words

STAMP = "[2025-01-01 00:00:00.456 UTC] "
ROOT = "src/graphwar_root_node.rs"
PREFIX = STAMP + ROOT + ":"
MESSAGE = "test-中文"


class BorrowConflict(Exception):
    pass


def ready_span(p):
    if p.original:
        return 0x3A2E83, 0x3A2F78, reg.UC_X86_REG_R12
    m = p.m
    ready = m.pick("::GraphwarRootNode as godot_core::gen::classes::node::re_export::INode>::ready")
    crash = m.pick("::GraphwarCrashReporter>::send_pending_report")
    base = m.pick("::GraphwarRootNode as godot_core::obj::traits::WithBaseField>::base_mut")
    code = list(Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(m.rd(ready, 768), ready))
    [start] = [pc + size for pc, size, op, arg in code if target(m, (pc, size, op, arg)) == crash]
    end = next(row[0] for row in code if target(m, row) == base)
    [root] = [
        args.split(", ")[0]
        for pc, _, op, args in code
        if op == "mov" and args.endswith(", rdi") and pc < start and "[" not in args
    ]
    assert root in ("rbx", "r12", "r13", "r14", "r15") and start < end
    return start, end, getattr(reg, "UC_X86_REG_" + root.upper())


class Trace:
    def __init__(self, p, previous=False, video_ref=False):
        # The video reference runner has its own allocation and handle tables.
        self.p, self.previous = p, previous
        self.ref = ref = video_ref or p.original
        self.m = m = p if video_ref else p.m
        self.logger = p.logger
        self.flag = p.me + 0x1703 if video_ref else p.hi + 0x203
        self.reset()
        clock = m.rq(0x9BA768) if ref else m.pick("::Utc>::now")
        fmt = m.rq(0x9BA718) if ref else m.pick("alloc::fmt::format::format_inner")
        free = m.rq(0x9BA5A0) if ref else m.one("__rustc::__rust_dealloc")
        display = (
            m.rq(0x9BA8E8)
            if ref
            else m.pick("<godot_core::builtin::strings::gstring::GString as core::fmt::Display>::fmt")
        )
        if ref:
            equal((clock, fmt, free), (0x74B510, 0x91DED0, 0x528070), "reference GOT")
        mem = m.uc.hook_add
        mem(UC_HOOK_MEM_WRITE, self.write, begin=self.logger + 16, end=self.logger + 47)
        mem(UC_HOOK_MEM_WRITE, self.write, begin=self.flag, end=self.flag)
        mem(UC_HOOK_CODE, self.utc, begin=clock, end=clock)
        mem(UC_HOOK_CODE, self.format_entry, begin=fmt, end=fmt)
        mem(UC_HOOK_CODE, self.returned)
        hooks = m.hook_funcs if video_ref else m.hooks
        old_display = hooks[display]

        def watch(u):
            dst = m.rq(u.reg_read(SI))
            before = p.rust_string(dst) if video_ref else p.rust(dst)
            token = m.rq(u.reg_read(DI))
            text = p.strings[token if video_ref else token - 1]
            if text in (PERMISSION, p.pictures) and not self.count:
                self.emit("gstring", before)
            result = old_display(u)
            if text == PERMISSION and not before:
                self.buffers[m.rq(dst + 8)] = text
            return result

        hooks[display] = watch
        if video_ref:
            mem(UC_HOOK_CODE, self.free, begin=free, end=free)
        else:
            old_free = hooks[free]

            def release(u):
                self.free(u)
                return old_free(u)

            hooks[free] = release
            panic = m.rq(0x9BA6D0) if ref else m.pick("core::cell::panic_already_borrowed")
            p.hook(panic, self.conflict)
        m.uc.ctl_flush_tb()

    def reset(self):
        self.trace, self.locations = [], []
        self.frames = []
        self.count = 0
        self.active = False
        self.buffers = {}
        self.prefix = None
        self.panic = None

    def emit(self, kind, *args):
        self.trace.append((kind, *args))
        self.locations.append(hex(self.m.uc.reg_read(IP)))

    def utc(self, u, *_):
        assert not self.active
        self.active = True
        self.emit("utc", self.m.rq(self.logger + 16))

    def format_entry(self, u, *_):
        # Ignore filename construction and other formatting between messages.
        if self.active:
            sp = u.reg_read(SP)
            self.frames.append((self.m.rq(sp), sp + 8, u.reg_read(DI)))

    def returned(self, u, pc, *_):
        if not self.frames or pc != self.frames[-1][0]:
            return
        _, top, out = self.frames.pop()
        equal(u.reg_read(SP), top, "format return stack")
        cap, ptr, n = struct.unpack("<QQQ", self.m.rd(out, 24))
        assert 0 < n <= cap < 1024
        text = self.m.rd(ptr, n).decode()
        self.emit("format", text)
        if text.startswith(PREFIX) and text.endswith(" - "):
            self.prefix = (ptr, text)
        elif not self.previous and not text.startswith(STAMP):
            self.buffers[ptr] = text

    def free(self, u, *_):
        ptr = u.reg_read(DI)
        if self.prefix:
            assert ptr != self.prefix[0], "prefix released before borrow"
        if ptr in self.buffers:
            text = self.buffers.pop(ptr)
            equal(self.m.rd(ptr, len(text.encode())), text.encode(), "body bytes at release")
            self.emit("drop", self.m.rq(self.logger + 16), text)

    def write(self, u, _, addr, width, val, data):
        loan = self.m.rq(self.logger + 16)
        if addr == self.logger + 16:
            equal(width, 8, "borrow width")
            if self.prefix:
                assert val, "prefix comparison must occur when taking the borrow"
                ptr, text = self.prefix
                equal(self.m.rd(ptr, len(text)), text.encode(), "prefix at borrow")
                self.prefix = None
            self.emit("take" if val else "release", loan, val & MASK)
            if not val:
                self.active = False
        elif addr == self.logger + 40:
            equal(width, 8, "length width")
            self.count += 1
            base = self.m.rq(self.logger + 32)
            cap, ptr, n = struct.unpack("<QQQ", self.m.rd(base + 24 * (self.count - 1), 24))
            assert 0 < n <= cap < 1024
            self.emit("push", loan, val, self.m.rd(ptr, n).decode())
        elif addr == self.flag:
            self.emit("waiting", loan, width, val)

    def conflict(self, u):
        loc = u.reg_read(DI)
        file, n, line, col = struct.unpack("<QQII", self.m.rd(loc, 24))
        equal(self.m.rd(file, n), ROOT.encode(), "borrow conflict")
        self.panic = line, col
        self.emit("panic")
        raise BorrowConflict

    def check(self, label, wanted, logs):
        equal(self.frames, [], "format returns")
        if self.panic is None:
            equal(self.buffers, {}, "body allocations")
            equal(self.prefix, None, "prefix at completion")
        equal(tuple(self.p.logs()), tuple(logs), label)
        equal(self.trace, wanted, (label, self.locations))
        summary = " ".join(f"{k[0]}@{pc}" for k, pc in zip(self.trace, self.locations))
        print(label, summary, *([self.panic] if self.panic else []))


TAKE = ("take", 0, MASK)
RELEASE = ("release", MASK, 0)


def instance(t, label, logs, busy=False):
    """Both the prefix and message are complete before the instance borrow."""
    wanted = []
    assert logs and (not busy or len(logs) == 1)
    lines = []
    for i, (line, body) in enumerate(logs, start=1):
        head = f"{PREFIX}{line} - "
        lines.append(head + body)
        if t.previous:
            if line == 904:
                wanted.append(("gstring", ""))
            if line in (1302, 861):
                if busy:
                    wanted.append(("panic",))
                    break
                wanted.extend((TAKE, ("utc", MASK)))
                if line == 861:
                    wanted.append(("gstring", head + "Request permissions returned. "))
                wanted.append(("format", head + body))
            else:
                wanted.extend((("utc", int(busy)), ("format", head + body)))
                wanted.append(("panic",) if busy else TAKE)
        else:
            wanted.extend((("utc", int(busy)), ("format", head)))
            if line in (861, 904):
                wanted.append(("gstring", "" if line == 861 else "save_path = "))
            if line != 1302:
                wanted.append(("format", body))
                if line == 861:
                    wanted.append(("drop", int(busy), PERMISSION))
            wanted.append(("panic",) if busy else TAKE)
        if not busy:
            wanted.extend((("push", MASK, i, head + body), RELEASE))
            if not t.previous and line != 1302:
                wanted.append(("drop", 0, body))
            if line == 861:
                wanted.append(("waiting", 0, 1, 0))
    if busy and not t.previous:
        equal(t.prefix[1], head, "prefix before panic")
        equal(list(t.buffers.values()), [] if line == 1302 else [body], "body before panic")
    if busy and t.ref:
        equal(t.panic, (line, 9), "reference borrow conflict")
    equal(bool(t.panic), busy, "conflict reached")
    equal(t.m.rq(t.logger + 16), int(busy), "remaining borrow")
    t.check(label, wanted, [] if busy else lines)


def callbacks(p, t):
    m = p.m
    start, end, receiver = ready_span(p)
    for busy in (False, True):

        def run(fn):
            t.reset()
            m.wr(p.logger + 16, words(int(busy)))
            try:
                fn()
                assert not busy
            except BorrowConflict:
                assert busy

        def ready():
            m.uc.reg_write(SP, m.STACK_BASE + m.STACK_SIZE - 0x3000)
            m.uc.reg_write(receiver, p.root)
            m.uc.emu_start(start, end, timeout=4_000_000)
            equal(m.uc.reg_read(IP), end, "ready boundary")

        p.reset()
        p.calls = []
        run(ready)
        instance(t, f"ready {busy=}", [(1302, "Root node ready")], busy)
        for action, granted in (("grant", "true"), ("deny", "false")):
            p.reset()
            m.wr(p.hi + 0x203, b"\x01")
            run(lambda: p.step(action))
            equal(p.control().waiting, int(busy), "waiting for permission")
            body = f"Request permissions returned. {PERMISSION} = {granted}."
            instance(t, f"{action} {busy=}", [(861, body)], busy)
        p.reset()
        p.step("yes")
        p.step((100, 0))
        run(lambda: p.step((100, 1)))
        logs = [(904, "save_path = /synthetic/图.")]
        if not busy:
            logs.append((939, "saving /synthetic/图/Graphwar/graphwar_1735689600.png = OK."))
        instance(t, f"image {busy=}", logs, busy)


def global_log(p, t):
    m = p.m
    slot = m.tls + 0xD0
    arg = m.alloc(24)
    direct = any(n == "gw2_rebuild::graphwar_logger::log_global" for _, n in m.symbols)
    if direct:
        addr = m.one("gw2_rebuild::graphwar_logger::log_global")
        m.wr(slot + 16, b"\x01")
    else:
        if p.original:
            equal(m.rd(0x39F0B3, 8), bytes.fromhex("488b4708488b7710"), "String fields")
            for pc in (0x42298F, 0x42B396):
                op, rel = struct.unpack("<Bi", m.rd(pc, 5))
                equal((op, pc + 5 + rel), (0xE8, 0x3B6B20), "TLS caller")
            addr, key = 0x3B6B20, 0x955D98
        else:
            addr = m.pick("::with::<gw2_rebuild::graphwar_logger::log_global::{closure#0}, ()>")
            key = m.alloc(8)
            m.wr(key, words(m.alloc(8)))
        p.hook(m.rq(key), lambda _: slot)

    def watch_slot(u, _, a, width, val, data):
        equal((a, width), (slot, 8), "outer TLS borrow")
        t.emit("slot", m.rq(slot), val & MASK, m.rq(p.logger + 16))

    m.uc.hook_add(UC_HOOK_MEM_WRITE, watch_slot, begin=slot, end=slot + 7)
    m.uc.ctl_flush_tb()
    for outer, inner, live in (
        (0, 0, True),
        (1, 0, True),
        (0, MASK, True),
        (0, 1, True),
        (MASK, 0, True),
        (0, 0, False),
    ):
        p.reset()
        p.calls = []
        size = len(MESSAGE.encode())
        # Distinct lengths make a capacity/length mixup observable.
        cap = size + 13
        buf = m.new(cap, 1)
        m.wr(buf, MESSAGE.encode() + b"!" * (cap - size))
        m.wr(arg, words(buf, size) if t.previous else words(cap, buf, size))
        m.wr(slot, words(outer, p.logger if live else 0))
        m.wr(p.logger + 16, words(inner))
        t.reset()
        if direct:
            m.invoke(addr, *((buf, size) if t.previous else (arg,)))
        else:
            m.invoke(addr, key, arg)
        equal((m.rq(slot), m.rq(p.logger + 16)), (outer, inner), "TLS borrow restoration")
        line = STAMP + MESSAGE
        logs, wanted = [], []
        if outer != MASK:
            wanted.append(("slot", outer, outer + 1, inner))
            if live and not inner:
                logs = [line]
                wanted.extend((TAKE, ("utc", MASK), ("format", line), ("push", MASK, 1, line), RELEASE))
            wanted.append(("slot", outer + 1, outer, inner))
        t.check(f"TLS {outer=} {inner=} {live=}", wanted, logs)
        if not direct or t.previous:
            # The caller owns the original buffer across LocalKey::with.
            m.discard(buf, cap, 1)


def video(player):
    p = FrameProbe(player)
    t = Trace(p)
    for summary, line in ((True, 1022), (False, 1096)):
        logs = [
            (904, "save_path = /tmp/图."),
            (line, "saving /tmp/图/Graphwar/graphwar_1735689600.mp4 = Ok(())."),
        ]
        row = sample("synthetic", summary=summary, tick=105, delay=0 if summary else None)
        v = Video(105, [100, 105, 180], False, False)
        v.wq(v.me + 0xC8, 0)
        v.wr(v.me + 0x16FC, struct.pack("<I", 105))
        v.wr(v.me + 0x1702, bytes([summary]))
        v.wr(v.me + 0x15C8, struct.pack("<2I", int(summary), 0))
        r = Trace(v, video_ref=True)
        v.frame((100, 0), False)
        instance(r, f"video reference {summary=}", logs)
        t.reset()
        p.replay(row)
        instance(t, f"video player {summary=}", logs)


def check(path, previous=False):
    p = Probe(path)
    t = Trace(p, previous)
    callbacks(p, t)
    global_log(p, t)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, required=True, help="unstripped candidate Linux player")
    parser.add_argument("--previous", type=Path, help="also require the historical single-format behavior")
    parser.add_argument("--video", type=Path, help="unstripped candidate with video codecs")
    args = parser.parse_args()
    if not __debug__:
        parser.error("verification requires Python assertions")
    check(None)
    check(args.player)
    if args.previous:
        check(args.previous, True)
    if args.video:
        video(args.video)
    print("PASS ready, permissions, screenshot and TLS", "(including previous)" if args.previous else "")
    print("PASS summary and clip" if args.video else "No --video supplied, summary and clip not run")


if __name__ == "__main__":
    main()
