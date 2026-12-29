#!/usr/bin/env python3
"""Check an ordinary button delivery inside the root GdCell loan (original ELFs)."""

import argparse
from functools import partial
import json
from struct import pack
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm, x86_const as x86

import crossarch_emu as emua
from linux_oracle import emu
from level_backend_chain import run, eq, BUTTON, MASK

ARM = {
    "wrapper": 0x3A0E18,
    "dispatch": 0x375534,
    "get": 0x4B5014,
    "loan": 0x7EA27C,
    "process": 0x39C8A0,
    "recv": 0x42DC7C,
    "button": 0x3A6D48,
    "server": 0x406C64,
    "local": 0x407848,
    "setup": 0x406B4C,
    "resume": 0x39DA94,
    "cut": 0x39D828,
    "release": 0x7EA0F8,
    "done": 0x3755C0,
}
LINUX = {
    "wrapper": 0x3AA9A0,
    "dispatch": 0x42A8A0,
    "get": 0x4B0F20,
    "loan": 0x8CAAE0,
    "process": 0x3A5760,
    "recv": 0x3FAF60,
    "button": 0x3B0830,
    "server": 0x5148A0,
    "local": 0x515590,
    "setup": 0x5147B0,
    "resume": 0x3A6D82,
    "cut": 0x3A6A23,
    "release": 0x8CA920,
    "done": 0x42A92F,
}


def validate_outer(a, events, writes, sends):
    labels = "wrapper dispatch get loan process recv button server local setup resume recv cut release done".split()
    free, held = (0, 0, 0, 0), (0, 1, 0, 0)
    eq(
        events,
        [
            (
                name,
                free if i < 4 or name == "done" else held,
                MASK if name in ("server", "local", "setup") else 0,
            )
            for i, name in enumerate(labels)
        ],
    )
    acquire, release = (0x7EA374, 0x7EA1F0) if a else (0x8CABD4, 0x8CAA3B)
    eq(writes, [(acquire, 24, 8, 1), (release, 24, 8, 0)])
    eq(sends, [0x426798 if a else 0x3F3890])


def negative_outer(a, events, writes, sends):
    tests = [
        (events[:5] + events[6:], writes, sends),
        (events[:8] + [("local", (0, 0, 0, 0), MASK)] + events[9:], writes, sends),
        (events[:7] + [("server", (0, 1, 0, 0), 0)] + events[8:], writes, sends),
        (events, writes[:1] + [writes[1], writes[0], writes[1]], sends),
        (events, writes[:-1], sends),
        (events, writes, []),
    ]
    for n, case in enumerate(tests):
        try:
            validate_outer(a, *case)
        except AssertionError:
            continue
        raise AssertionError(("corrupt frame accepted", n))
    return len(tests)


class Frame:
    def __init__(self, m, a, root, rc, command, *, negative):
        self.negative = negative
        self.m, self.arm, self.root, self.rc, self.command = m, a, root, rc, command
        self.pc = arm.UC_ARM64_REG_PC if a else x86.UC_X86_REG_RIP
        self.arg = (
            [arm.UC_ARM64_REG_X0 + i for i in range(3)]
            if a
            else [x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, x86.UC_X86_REG_RDX]
        )
        self.sites = ARM if a else LINUX
        self.stack = (emu.STACK + emu.STACK_SZ - 0x2000) & -16
        self.log, self.writes, self.sends = [], [], []
        self.active = False
        self.ready_rx()
        # Skip idle capture. The only root event is a pending ordinary button.
        m.wr(root + 0x15D8, pack("<I", 1_000_000_000))
        m.wq(root + 0xC8, 1 << 63)
        m.wq(root + 0xA0, 3)
        self.cell = m.alloc(0x50)
        self.inst = m.alloc(24)
        self.argv = m.alloc(32)
        m.wr(self.cell, bytes(0x50))
        m.wq(self.cell + 8, root)
        m.wq(self.inst, self.cell)
        m.wr(self.argv, pack("<Qd", self.argv + 8, 1 / 60))
        if not a:
            eq(
                [m.rq(t) for t in (0x9BAC98, 0x9BA898, 0x9BC000, 0x9BA7E8)],
                [0x3C2530, 0x3A5760, 0x8CAAE0, 0x8CA920],
            )
        for name, pc in self.sites.items():
            m.uc.hook_add(UC_HOOK_CODE, self.visit, name, begin=pc, end=pc)
        sender = 0x426798 if a else 0x3F3890
        m.uc.hook_add(UC_HOOK_CODE, self.sent, begin=sender, end=sender)
        m.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.write, begin=self.cell, end=self.cell + 47
        )

    def ready_rx(self):
        # Use ready's channel creation and boxed callback only; skip the scene scan.
        m = self.m
        root = self.root
        m.wq(root + 0x90, 3)
        if self.arm:
            base = (emua.STACK + emua.STACK_SZ - 0x2000) & -16
            m.wr(base, bytes(0x400))
            m.uc.reg_write(arm.UC_ARM64_REG_X25, root)
            m.uc.reg_write(arm.UC_ARM64_REG_X28, base + 0x120)
            m.wr(base + 0x5C, b"\x01")
            m.call(
                0x39AC5C, iregs=(None,) * 8 + (1,), stop_at=0x39AD60, max_steps=20000
            )
            eq(m.uc.reg_read(self.pc), 0x39AD60)
            off = 0x1B0
        else:
            base = self.stack
            m.wr(base, bytes(0x400))
            m.uc.reg_write(x86.UC_X86_REG_R12, root)
            m.wr(base + 0x1F, b"\x01")
            hit = []
            m.hook(0x3A3745, lambda _: hit.append(1))
            m.invoke_sparse(0x3A3584, stack=base)
            eq(hit, [1])
            off = 0x130
        self.tx = m.rq(base + off)
        vt = m.rq(base + off + 8)
        self.send = m.rq(vt + 32)
        self.data = m.rq(self.tx + 8)
        eq((vt, self.send), (0x84AA70, 0x39C6E0) if self.arm else (0x951360, 0x3A5660))
        eq(m.rq(root + 0x90), 1)
        eq(m.rq(root + 0x98), self.data)
        eq(m.rq(self.data + 0x188), 1)

    def sent(self, u, pc, *_):
        if self.active and not self.log:
            self.sends.append(pc)

    def write(self, u, kind, addr, n, val, _):
        self.writes.append((u.reg_read(self.pc), addr - self.cell, n, val & MASK))

    def visit(self, u, pc, _, name):
        if not self.active:
            return
        m = self.m
        args = [u.reg_read(a) for a in self.arg]
        state = tuple(m.rq(self.cell + off) for off in (16, 24, 32, 40))
        self.log.append((name, state, m.rq(self.rc + 16)))
        if name == "process":
            eq(args[0], self.root)
        if name == "recv":
            eq(args[0 if self.arm else 1], self.root + 0x90)
        if name == "button":
            eq((args[0], m.rd(args[1], args[2])), (self.root, BUTTON))
        if name == "cut":
            # The backend frame after button polling is outside this measurement.
            # Continue via the actual process epilogue and wrapper's guard drop.
            u.reg_write(self.pc, 0x39F158 if self.arm else 0x3A8A37)

    def process(self):
        m = self.m
        self.active = True
        self.log.clear()
        self.writes.clear()
        self.sends.clear()
        args = (self.tx, self.command, len(BUTTON))
        if self.arm:
            m.call(self.send, args, max_steps=2000000)
            m.call(self.sites["wrapper"], (self.inst, self.argv, 0), max_steps=4000000)
        else:
            m.invoke_sparse(self.send, *args, stack=self.stack - 8)
            m.invoke_sparse(
                self.sites["wrapper"], self.inst, self.argv, 0, stack=self.stack - 8
            )
        self.active = False
        validate_outer(self.arm, self.log, self.writes, self.sends)
        rejected = (
            negative_outer(self.arm, self.log, self.writes, self.sends)
            if self.negative
            else 0
        )
        eq(m.rq(self.inst), self.cell)
        eq(m.rq(self.cell + 8), self.root)
        print(
            "GdCell writes",
            [(hex(pc), off, n, v) for pc, off, n, v in self.writes],
            "rejected",
            rejected,
        )
        check_reentry(self.arm, {n: s for n, s, b in self.log})


# entry, dispatch, branch not taken (borrowed), branch taken (unavailable)
# Names verified independently via the actual CallContext at dispatch.
GATES = (
    (
        "process",
        (0x3AA9A0, 0x42A8A0, 0x42A8E2, 0x42AA19),
        (0x3A0E18, 0x375534, 0x375580, 0x375688),
    ),
    (
        "ready",
        (0x3AAA60, 0x42FDF0, 0x42FE21, 0x42FFB0),
        (0x3A0EB4, 0x37AB7C, 0x37ABB8, 0x37AD24),
    ),
    (
        "ready",
        (0x39F1A0, 0x425370, 0x42539E, 0x42550C),
        (0x39879C, 0x370360, 0x370398, 0x3704E0),
    ),
    (
        "purchase_pending",
        (0x3B6190, 0x426430, 0x426460, 0x4265F0),
        (0x3ABCD8, 0x36E754, 0x36E790, 0x36E900),
    ),
    (
        "purchase_confirmed",
        (0x3B5E90, 0x4269E0, 0x426A0E, 0x426B2C),
        (0x3ABD70, 0x370CD4, 0x370D0C, 0x370E0C),
    ),
    (
        "request_permissions_result",
        (0x3B60D0, 0x4243C0, 0x424416, 0x424549),
        (0x3ABEA8, 0x37A21C, 0x37A27C, 0x37A388),
    ),
    (
        "log",
        (0x3B6010, 0x42B180, 0x3B6B20, 0x3B6B20),
        (0x3ABF44, 0x377FEC, 0x3AC48C, 0x3AC48C),
    ),
    (
        "purchase_denied",
        (0x3B5F50, 0x430190, 0x4301BE, 0x4302DC),
        (0x3ABE0C, 0x36F9FC, 0x36FA34, 0x36FB34),
    ),
)


def check_reentry(a, records):
    """Replay the recorded BorrowState in a separate emulation; stop at the guard decision."""
    from level_backend_chain import ArmClient, ClientRuntime

    m = ArmClient() if a else ClientRuntime(12345, None, False)
    u = m.uc
    cell = m.alloc(0x50)
    inst = m.alloc(0x20)
    argv = m.alloc(0x20)
    root = m.alloc(0x1800)
    m.wr(cell, bytes(0x50))
    m.wq(cell + 8, root)
    m.wq(inst, cell)
    m.wr(argv, pack("<Qd", argv + 8, 1 / 60))
    log = []

    def on_dispatch(u, pc, *_):
        ctx = u.reg_read(arm.UC_ARM64_REG_X0 if a else x86.UC_X86_REG_RDI)

        def string(off):
            n = m.rq(ctx + off + 8)
            eq(0 < n <= 64, True)
            return m.rd(m.rq(ctx + off), n).decode()

        log.append((pc, string(8), string(24)))

    def halt(u, pc, *_):
        log.append(pc)
        if not a:
            u.reg_write(x86.UC_X86_REG_RIP, 0xDEADBEEF)
            u.emu_stop()

    sites = ARM if a else LINUX

    def helper(u, pc, *_):
        actual = u.reg_read(arm.UC_ARM64_REG_X0 if a else x86.UC_X86_REG_RSI)
        eq(actual, cell)
        log.append(pc)

    u.hook_add(UC_HOOK_CODE, helper, begin=sites["get"], end=sites["get"])
    # At these two ptrcalls isolate the engine conversion and Gd<Self> construction.
    from plane_state_oracle import GodotCalls

    z = GodotCalls(m)
    extra = m.alloc(64)
    m.wr(extra, pack("<QQQQ", extra + 16, extra + 24, 1, 1))

    def argument():
        eq(z.arg(0), extra + 16)
        log.append("GString")
        return 1

    def string():
        eq(z.arg(0 if a else 1), 1)
        m.wr(z.out(), pack("<QQQQ", 2, 0, 1, 0))
        log.append("String")

    def gd():
        eq(z.arg(0 if a else 1), inst)
        m.wr(z.out(), bytes(24))
        log.append("Gd")

    z.hook(0x89D710, 0x7C666C, argument)
    z.hook(0x8BC9A0, 0x7CD4A8, string)
    z.hook(0x40CB80, 0x387E30, gd)
    total = 0
    for name, linux, android in GATES:
        entry, handler, ok, deny = android if a else linux
        u.hook_add(UC_HOOK_CODE, on_dispatch, begin=handler, end=handler)
        for pc in {ok, deny}:
            u.hook_add(UC_HOOK_CODE, halt, begin=pc, end=pc)
        for sample in ("wrapper", "server", "local", "setup", "done"):
            log.clear()
            state = records[sample]
            m.wr(cell + 16, pack("<4Q", *state))
            expected = ok if sample in ("wrapper", "done") else deny
            method_args = (
                extra if name in ("log", "request_permissions_result") else argv
            )
            args = (
                (inst, argv, 0)
                if name in ("process", "ready")
                else (0, inst, method_args, 0)
            )
            if a:
                m.call(entry, args, stop_at=expected, max_steps=10000)
            else:
                sp = ((emu.STACK + emu.STACK_SZ - 0x2000) & -16) - 8
                m.invoke_sparse(entry, *args, stack=sp)
            if name == "log":
                eq(
                    log,
                    [
                        (handler, "GraphwarRootNode", name),
                        "GString",
                        "String",
                        "Gd",
                        expected,
                    ],
                )
                eq(m.rd(cell + 16, 32), pack("<4Q", *state))
                eq(z.arg(0), 0x855448 if a else 0x955D98)
            else:
                extra_arg = ["GString"] if name == "request_permissions_result" else []
                eq(
                    log,
                    [
                        (handler, "GraphwarRootNode", name),
                        *extra_arg,
                        sites["get"],
                        expected,
                    ],
                )
                eq(m.rd(cell + 16, 32), pack("<4Q", 0, 1, 0, 0))
            total += 1
    eq(total, 40)
    print("separate-state", "Android" if a else "Linux", "open=14 blocked=21 log_tls=5")


def verify_bindings():
    from linux_oracle import ROOT

    fix = ROOT / "fixtures"
    rows = [
        json.loads(s) for s in (fix / "classdb_truth.jsonl").read_text().splitlines()
    ]
    [entry] = [r for r in rows if r.get("name") == "GraphwarRootNode"]
    eq(set(entry["methods"]), {name for name, *_ in GATES} - {"ready", "process"})
    eq((entry["signals"], entry["properties"]), ({}, {}))
    virtuals = [
        s.split("\t")
        for s in (fix / "gdext_virtuals.tsv").read_text().splitlines()
        if s.startswith("GraphwarRootNode\t")
    ]
    eq(
        [
            (name[1:], int(lin, 16), int(a, 16))
            for _, _, name, _, _, lin, a, *_ in virtuals
        ],
        sorted([(n, x[0], y[0]) for n, x, y in GATES[:3]], key=lambda t: t[1]),
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--negative", action="store_true")
    opt = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    verify_bindings()
    from android_grid import symbols
    from module_container_oracle import AndroidOracle

    syms = symbols(AndroidOracle())
    for pc, suffix in [
        (0x4B5014, "GdCellInner<T>::borrow_mut"),
        (0x7EA27C, "BorrowState::increment_mut"),
        (0x7EA0F8, "BorrowState::decrement_mut"),
        (0x426798, "Sender<T>::send"),
        (0x42DC7C, "Receiver<T>::try_recv"),
        (0x39C6E0, "INode>::ready::{{closure}}"),
    ]:
        eq(any(i == pc and s.endswith(suffix) for i, _, s in syms), True)
    for a in (False, True):
        for retry in (False, True):
            run(
                a, retry, opt.negative, frame_type=partial(Frame, negative=opt.negative)
            )
