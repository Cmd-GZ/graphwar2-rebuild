#!/usr/bin/env python3
"""Run the replay screen Rc destructor with distinguishable owned fields.

Linux uses the guest constructor, a synthetic Godot tree and a real channel.
The other images receive the same Rc layout and a shared unbounded Sender.
Only fields read by the destructor are populated on the latter path. No OS
file, real scene, native thread or recorded replay is involved.
"""

import argparse
from itertools import product
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.arm64_const import UC_ARM64_REG_LR, UC_ARM64_REG_PC, UC_ARM64_REG_X0
from macos_machine import MachMachine
from macos_symbols import images
from media_drop_sites import check_android, check_linux
from module_container_oracle import AndroidOracle
from player_machine import DI, DX, IP, SI, SP
from replay_owner import Original, Player, eq, prepare, verify_constructed, words
from windows_machine import WindowsMachine

OWNER = "graphwar_replay_control::GraphwarReplayScreenControl"
RC = "<alloc::rc::Rc<core::cell::RefCell<graphwarrust::" + OWNER + ">>>::drop_slow"
MSG = "alloc::vec::Vec<graphwarrust::graphwar_game_recorder::EventInfo>"
OLD = ("sender", "reader", "deque", "self", "entries")
NORMAL = ("self", "reader", "entries", "deque", "sender")


def endpoint(kind):
    return f"<std::sync::mpmc::{kind}<{MSG}> as core::ops::drop::Drop>::drop"


def sender_field(m, drop):
    # rustc 1.96 can inline the enum dispatch into Rc::drop_slow. The
    # selected counter::Sender lives in the unbounded payload, eight bytes
    # after the tag. Match the direct edge, not mere symbol presence.
    release = (
        f"<std::sync::mpmc::counter::Sender<std::sync::mpmc::list::Channel<{MSG}>>>::release::"
        f"<{endpoint('Sender')}::{{closure#1}}>"
    ).replace("graphwarrust", "gw2_rebuild")
    targets = {p: 32 for p, name in m.symbols if name == release}
    targets.update(
        (p, 24)
        for p, name in m.symbols
        if name == endpoint("Sender").replace("graphwarrust", "gw2_rebuild")
    )
    end = min(pc for pc, _ in m.symbols if pc > drop)
    sites = [
        int(arg, 16)
        for _, _, op, arg in Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(
            m.rd(drop, end - drop), drop
        )
        if op == "call" and arg.startswith("0x") and int(arg, 16) in targets
    ]
    [target] = sites
    return target, targets[target]


def windows_drop(m):
    # The stripped type argument is constrained by the ninth Rc in all
    # three root releases and by the observed offsets, sizes and sender.
    targets = []
    for addr in (0x180047630, 0x18015F6A0, 0x1801DCC60):
        eq(
            any(
                "drop_in_place$LT$graphwarrust..graphwar_root_node..GraphwarRootNode$GT$"
                in name
                for name in m.text[addr]
            ),
            True,
        )
        seen = []
        for _, _, op, arg in Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(
            m.rd(addr, 1024), addr
        ):
            if op not in ("call", "jmp") or not arg.startswith("0x"):
                continue
            target = int(arg, 16)
            if any(
                "Rc$LT$T$C$A$GT$9drop_slow" in name for name in m.text.get(target, ())
            ):
                seen.append(target)
                if op == "jmp":
                    break
        eq(len(seen), 13)
        targets.append(seen[8])
    eq(targets, [0x1801444A0] * 3)
    return targets[0]


class Screen:
    def __init__(self, m, drop, sender, free, rx=None):
        self.m, self.drop, self.rx = m, drop, rx
        self.arm = isinstance(m, AndroidOracle) or getattr(m, "arm", False)
        self.args = (
            [UC_ARM64_REG_X0 + i for i in range(3)] if self.arm else (DI, SI, DX)
        )
        self.invoke = m.invoke_sparse if isinstance(m, Original) else m.invoke
        self.log = None
        if isinstance(m, WindowsMachine):
            self.args = m.ARGS[:3]
            m.hook(free, lambda p, n, a, _: self.release(p, n, a))
        elif isinstance(m, Original):
            m.trace(free, self.observe)
        elif isinstance(m, Player):
            m.watch(free, self.observe)
        else:
            m.uc.hook_add(UC_HOOK_CODE, self.skip, begin=free, end=free)
        sender, self.offset = (
            sender_field(m, drop) if isinstance(m, Player) else (sender, 24)
        )
        m.uc.hook_add(UC_HOOK_CODE, self.sending, begin=sender, end=sender)

    def release(self, p, n, a):
        if self.log is not None:
            name, size, align = self.owned.pop(p)
            eq((n, a), (size, align))
            self.log.append(name)

    def observe(self, u, *_):
        self.release(*(u.reg_read(r) for r in self.args))

    def skip(self, u, *_):
        self.observe(u)
        if self.arm:
            u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))
        else:
            sp = u.reg_read(SP)
            u.reg_write(SP, sp + 8)
            u.reg_write(IP, self.m.rq(sp))

    def sending(self, u, *_):
        eq(u.reg_read(self.args[0]), self.rc + self.offset)
        self.log.append("sender")

    def writes(self, u, op, ptr, size, value, _):
        if ptr == self.rc + 8:
            eq((size, value), (8, self.m.rq(ptr) - 1))
            self.log.append("self" if value == 1 + self.extra else "implicit")
        elif ptr == self.channel + 0x180:
            eq((size, value), (8, int(self.rx is None)))
            self.log.append("count")

    def construct(self, closed):
        m = self.m
        if self.rx is not None:
            prepare(m, "valid")
            self.invoke(getattr(m, "ctor", 0x4C6B40), m.out, 1, 1001)
            verify_constructed(m, 2)
            slot = m.out
            self.rc, self.channel = m.rq(slot), m.rq(slot + 16)
            eq(m.rd(self.rc + 24, 16), words(1, self.channel))
            eq(m.rd(self.channel + 0x180, 16), words(1, 1))
            self.owned[self.channel] = ("channel", 512, 128)
            if closed:
                self.invoke(self.rx, slot + 8)
            eq(m.rq(self.channel + 0x188), int(not closed))
        else:
            # Nonfinal shared Sender. No receiver call on these platforms.
            slot, self.rc = m.alloc(8), m.alloc(184)
            self.channel = (m.alloc(512 + 127) + 127) & ~127
            m.wq(slot, self.rc)
            m.wr(self.rc, words(1, 2, 0, 1, self.channel) + bytes(144))
            m.wq(self.rc + 96, self.rc)
            m.wr(self.channel, bytes(384) + words(2, 1) + bytes(112))
        m.wq(self.rc, 0)
        m.wq(self.rc + 8, 2 + self.extra)
        self.owned[self.rc] = ("rc", 184, 8)
        return slot

    def block(self, name, n, align):
        m = self.m
        ptr = m.new(n, align) if isinstance(m, Player) else m.alloc(n)
        self.owned[ptr] = (name, n, align)
        return ptr

    def text(self, name, length):
        ptr = self.block(name, length + 5, 1)
        self.m.wr(ptr, b"x" * length)
        return words(length + 5, ptr, length)

    def fill(self, wrap):
        m, rc = self.m, self.rc
        empty = words(0, 1, 0)
        vec = self.block("reader", 4 * 24, 8)
        m.wr(vec, self.text("r0", 6) + empty + self.text("r2", 2))
        m.wr(rc + 40, words(4, vec, 3))
        queue = self.block("deque", 4 * 24, 8)
        head = 3 if wrap else 0
        for i in range(4):
            m.wr(queue + 24 * ((head + i) % 4), self.text(f"q{i}", i + 1))
        m.wr(rc + 64, words(4, queue, head, 4))
        group = 8 if self.arm else 16
        mem = self.block("entries", 32 * 41 + group, group)
        ctrl = mem + 32 * 40
        tags = bytearray([255] * 32)
        for i in (0, 19):
            tags[i] = 5 + i
            m.wr(ctrl - 40 * (i + 1), self.text(f"k{i}", i + 2) + words(3, 1003))
        m.wr(ctrl, bytes(tags + tags[:group]))
        m.wr(rc + 104, words(ctrl, 31, 26, 2))

    def run(self, old, content, extra, closed, negative, rotate=False):
        m = self.m
        self.owned = {}
        self.extra = int(extra)
        self.log = None
        slot = self.construct(closed)
        if content:
            self.fill(content == "wrap")
        if rotate:
            # Rotate only the head of a full guest deque. Storage and logical
            # length stay fixed, so the same allocations must be freed once.
            eq(m.rq(self.rc + 80), 3)
            m.wq(self.rc + 80, 0)
        self.log = []
        guard = m.uc.hook_add(UC_HOOK_MEM_WRITE, self.writes)
        try:
            m.uc.ctl_flush_tb()
            self.invoke(self.drop, slot)
        finally:
            m.uc.hook_del(guard)
        if extra:
            eq(m.rq(self.rc + 8), 1)
        if not closed:
            eq(m.rq(self.channel + 0x180), int(self.rx is None))
        if self.rx and not closed:
            self.invoke(self.rx, slot + 8)
        eq(self.owned, {self.rc: ("rc", 184, 8)} if extra else {})
        events = dict(
            self=["self"],
            reader=["r0", "r2", "reader"] if content else [],
            entries=["k0", "k19", "entries"] if content else [],
            deque=["q0", "q1", "q2", "q3", "deque"] if content else [],
            sender=["sender", "count"] + (["channel"] if closed else []),
        )
        tail = (
            ["implicit"]
            + ([] if extra else ["rc"])
            + (["channel"] if self.rx and not closed else [])
        )

        def expected(order):
            return [e for key in order for e in events[key]] + tail

        if rotate:
            eq(self.log == expected(OLD if old else NORMAL), False)
            events["deque"] = ["q1", "q2", "q3", "q0", "deque"]
        eq(self.log, expected(OLD if old else NORMAL))
        if negative:
            eq(self.log == expected(NORMAL if old else OLD), False)
        n = len(self.log)
        self.log = None
        return n

    def suite(self, label, old, negative):
        runs = [
            self.run(old, content, extra, closed, negative)
            for content, extra, closed in product(
                (None, "straight", "wrap"),
                (False, True),
                (False, True) if self.rx else (False,),
            )
        ]
        if negative:
            self.run(old, "wrap", False, bool(self.rx), negative, rotate=True)
        print(
            label,
            hex(self.drop),
            "previous" if old else "original order",
            len(runs),
            "cases",
            sum(runs),
            "observations",
        )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, action="append", default=[])
    p.add_argument("--previous", type=Path, action="append", default=[])
    p.add_argument("--negative", action="store_true")
    p.add_argument("--cross", action="store_true")
    args = p.parse_args()
    if not __debug__:
        p.error("Run without -O to retain shared checks")
    check_linux()
    m = Original()
    eq(m.rq(0x9BA5A0), 0x528070)
    Screen(m, 0x524CA0, 0x402A80, 0x528070, 0x404750).suite(
        "Linux", False, args.negative
    )
    if args.cross:
        check_android()
        Screen(AndroidOracle(), 0x41C9DC, 0x435B60, 0x4D93F4).suite(
            "Android", False, args.negative
        )
        win = WindowsMachine()
        Screen(win, windows_drop(win), 0x180114830, 0x1801E3160).suite(
            "Windows", False, args.negative
        )
        mac = images()
        eq(set(mac), {"arm64", "x86_64"})
        for arch, img in mac.items():
            arm = arch == "arm64"
            entry = img.one(RC)
            eq(entry, 0x354B8 if arm else 0x84580)
            Screen(
                MachMachine(img, lse=True),
                entry,
                img.one(endpoint("Sender")),
                0x174074 if arm else 0x1963D0,
            ).suite("macOS " + arch, False, args.negative)
    for old, paths in ((True, args.previous), (False, args.player)):
        for path in paths:
            m = Player(path)
            drop, rx = (
                m.one(name.replace("graphwarrust", "gw2_rebuild"))
                for name in (RC, endpoint("Receiver"))
            )
            Screen(m, drop, None, m.one("__rustc::__rust_dealloc"), rx).suite(
                "Linux player", old, args.negative
            )
    print(
        "PASS",
        "opposite orders and rotated guest queues distinguished"
        if args.negative
        else "",
    )


if __name__ == "__main__":
    main()
