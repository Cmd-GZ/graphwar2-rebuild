#!/usr/bin/env python3
"""Android 2.0.60 ARM64 client frame, Setup and pending bot lifetime. Offline."""

import argparse
import gc
import hashlib
import struct

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from crossarch_emu import A64, TRAP, a64c as reg

SHA = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
START, STEP, HIGH, MASK = 1_000_000_123_456_789, 16_666_666, 1 << 63, 2**64 - 1
PC, LR = reg.UC_ARM64_REG_PC, reg.UC_ARM64_REG_X30
WAIT = b'{"GameStateInfo":{"game_state":"WaitingForFunctions"}}'
TURN = b'{"TurnInfo":{"player_id":7,"soldier_id":101}}'
END = b'{"GameStateInfo":{"game_state":"EndingGame"}}'
SETUP = b'{"GameStateInfo":{"game_state":"Setup"}}'
OTHER = b'{"EntityRemoved":{"entity_id":8}}'
REMOVE = b'{"EntityRemoved":{"entity_id":7}}'
STAGES = {
    0x4A0AB4: "G",
    0x40B298: "P",
    0x40A9BC: "C",
    0x40B6E0: "T",
    0x486970: "Q",
    0x4A34C4: "W",
}
LIFETIME = {
    0x406BA4: "stop",
    0x4087FC: "disconnect",
    0x48A8A0: "transport",
    0x417758: "dropClient",
    0x41B268: "dropRegistry",
    0x4B3668: "dropManager",
    0x3C1908: "dropBot",
    0x4370A4: "dropRx",
    0x406BD0: "clearClient",
    0x4B0098: "removed",
    0x4AF258: "turn",
    0x4AE624: "tickBot",
    0x4A0E14: "lookupBot",
    0x4A4660: "lookupBotWeak",
    0x406C0C: "stopServer",
}
DROP = ["dropBot", "detach", "dropRx", "rx=0", "closed=1"]


def pack(*words):
    return struct.pack(f"<{len(words)}Q", *words)


class VM(A64):
    now = START
    wire = b""
    creates = 0
    tracing = False

    def __init__(self, mode=2):
        super().__init__()
        assert hashlib.sha256(self.data).hexdigest() == SHA
        assert self.imports[self.rq(0x8AFFC0)] == "pthread_detach"
        # Empty root screens, no pending controls, save, recording, LAN or server.
        self.root = self.alloc(0x1800)
        self.rc = self.alloc(656)
        self.wr(self.rc, pack(1, 1, 0, 2))
        self.backend = self.rc + 24
        self.wq(self.backend + 0x60, 4)
        self.wq(self.backend + 0x110, HIGH + 1)
        for off, value in (
            (0x90, 3),
            (0xA0, 3),
            (0xB0, HIGH),
            (0xC8, HIGH),
            (0x15D8, 10**9),
            (0x1668, self.rc),
            (0x1704, mode),
        ):
            self.wq(self.root + off, value)
        self.client = self.backend + 0x1E0
        self.h = self.client + 8
        self.watch(0x41EE98, self.no_file)
        self.go(0x409C70, self.alloc(64), 0, sret=self.client)
        self.q, self.r = self.rq(self.client), self.rq(self.client + 64)
        assert self.rq(self.r + 48) == 22 and self.rq(self.q + 48) == 1
        self.t, self.b, self.c = map(self.module, (0x4A0AB4, 0x4A0E14, 0x4A05A4))
        [self.vt] = [
            self.rq(p + 24)
            for p in self.rows(self.r + 24, 32)
            if self.rq(p + 16) == self.b
        ]
        assert self.rq(self.vt) == 0x4B3668
        slots = [
            (
                self.rq(a),
                self.u32(p),
                self.rq(self.rq(p + 16) + 32),
                self.rq(self.rq(p + 8)),
            )
            for a in self.rows(self.h + 8, 56)
            for p in self.rows(a + 8, 24)
        ]
        assert len(slots) == 69 and not any(tag == 30 for tag, *_ in slots)
        assert sorted(s[:3] for s in slots if s[-1] == self.b) == [
            (0, 60, 0x4B0214),
            (14, 62, 0x4B0274),
            (43, 61, 0x4B0244),
        ]
        self.go(0x486970, self.h)  # Connecting
        self.reset()
        for addr in {
            *STAGES,
            *LIFETIME,
            0x486B04,
            0x486A78,
            0x48FD60,
            0x3A5EA8,
            0x4AE6E0,
        }:
            self.watch(addr, self.visit)
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE,
            self.write,
            begin=self.b + 16,
            end=self.b + 16,
            user_data="borrow",
        )
        self.uc.ctl_flush_tb()

    def reset(self):
        self.stages, self.pops, self.actions, self.callbacks = "", [], [], []
        self.states, self.borrows = [], []
        self.empty_polls = 0
        self.tracing = True

    def watch(self, addr, fn):
        self.uc.hook_add(UC_HOOK_CODE, lambda u, p, *_: fn(p), begin=addr, end=addr)

    def no_file(self, pc):
        assert self.uc.reg_read(LR) == 0x392F44
        assert self.rd(self.x(0), self.x(1)) == b"user://campaign.save"
        self.wq(self.x(8), 0)
        self.uc.reg_write(PC, self.uc.reg_read(LR))

    def go(self, pc, *args, **kw):
        return self.call(pc, args, max_steps=2_000_000, **kw)

    def x(self, i):
        return self.uc.reg_read(reg.UC_ARM64_REG_X0 + i)

    def u32(self, addr):
        return int.from_bytes(self.rd(addr, 4), "little")

    def rows(self, base, size):
        ctrl, n = self.rq(base), self.rq(base + 8) + 1
        assert n <= 128
        return [
            ctrl - size * (j + 1) for j, c in enumerate(self.rd(ctrl, n)) if c < 128
        ]

    def module(self, get):
        obj = self.go(get, self.r + 24)
        assert self.rq(obj) == 2
        self.wq(obj, 1)  # release temporary lookup
        return obj

    def _do_import(self, name):
        if name == "clock_gettime":
            assert self.x(0) == 1
            self.wr(self.x(1), pack(*divmod(self.now, 10**9)))
            return 0
        if name == "syscall" and self.x(0) == 278:
            self.wr(self.x(1), bytes(range(self.x(2))))
            return self.x(2)
        if name == "getenv":
            assert self.rd(self.x(0), 15) == b"RUST_MIN_STACK\0"
            return 0
        if name == "recv":
            assert self.x(0) == 42 and self.x(3) in (0, 2)
            if not self.wire:
                self.wr(TRAP + 0x8000, struct.pack("<I", 11))  # EAGAIN
                return MASK
            data = self.wire[: self.x(2)]
            self.wr(self.x(1), data)
            if not self.x(3):
                self.wire = self.wire[len(data) :]
            return len(data)
        if name == "close":
            assert self.x(0) == 42
            return 0
        if name == "pthread_create":
            assert self.uc.reg_read(LR) == 0x80D1C8 and self.x(2) == 0x81CCF8
            self.creates += 1
            self.wq(self.x(0), 31337)  # success, no execution of the thread
            return 0
        if name == "pthread_detach":
            assert self.x(0) == 31337 and self.uc.reg_read(LR) == 0x3C1950
            self.actions.append("detach")
            return 0
        assert name != "pthread_join", "unexpected join"
        return super()._do_import(name)

    def visit(self, pc):
        if pc in STAGES and self.tracing:
            code = STAGES[pc]
            self.stages += code
            if code != "W":
                strong, borrow = {
                    "G": (1 if len(self.stages) == 1 else 2, 0),
                    "P": (2, MASK),
                    "C": (2, 0),
                    "T": (3, MASK),
                    "Q": (2, 0),
                }[code]
                assert self.rq(self.t) == strong and self.rq(self.t + 16) == borrow
                assert self.rq(self.r + 16) == int(code == "G")
            if code in "PT":
                assert self.x(0) == self.t + 24
        if pc == 0x486B04:  # after releasing queue borrow
            assert self.rq(self.q + 16) == 0
            self.pops.append(self.x(9) - HIGH)
            if self.pops[-1] == 30:
                self.states.append(self.rd(self.uc.reg_read(reg.UC_ARM64_REG_SP), 1)[0])
        if pc == 0x486A78:
            assert self.rq(self.q + 16) == self.rq(self.t + 16) == 0
            self.callbacks.append(self.rq(self.x(1)) - HIGH)
        if pc == 0x48FD60:
            p = self.x(5)
            assert self.rq(p) == 1 and self.rq(p + 32) == 600000
            assert struct.unpack("<6I", self.rd(p + 104, 24)) == (7, 101, 55, 40, 5, 15)
            self.channel = self.rq(p + 8)
        if pc == 0x4AE6E0:
            assert self.x(8) == HIGH and self.x(26) == self.bot + 8
            self.empty_polls += 1
        if pc == 0x3A5EA8:
            self.actions.append(self.rd(self.x(1), self.x(2)).decode())
        if pc in LIFETIME:
            if pc in (0x4B0098, 0x4AF258, 0x4AE624):
                assert self.x(0) == self.b + 24 and self.rq(self.b + 16) == MASK
            if pc == 0x4B3668:
                assert self.x(0) == self.b + 16 and self.rq(self.b) == 0
            if pc == 0x4370A4:
                assert self.rq(self.x(0) + 8) == self.channel
            self.actions.append(LIFETIME[pc])

    def check_frame(self, n, tags):
        assert self.stages == "GP" + ("CGTQWWP" if 14 in tags else "CGTQWP") * n, (
            self.stages
        )
        assert self.pops == tags, self.pops
        assert self.callbacks.count(0) == 6 * n and 30 not in self.callbacks
        assert not {"lookupBot", "lookupBotWeak"}.intersection(self.actions)
        assert self.borrows == [MASK, 0] * sum(tag in (0, 14, 43) for tag in tags)
        if self.rq(self.client):
            assert (
                self.rq(self.t) == 1
                and self.rq(self.t + 16) == self.rq(self.q + 16) == 0
            )

    def frame(self, *events, state, tags):
        self.reset()
        self.wire = b"".join(len(e).to_bytes(2, "big") + e for e in events)
        self.now += STEP + 1
        self.go(0x39C8A0, self.root, stop_at=0x39F130)
        assert self.uc.reg_read(PC) == 0x39F130 and not self.wire
        assert self.rd(self.root + 0x1705, 1) == bytes([state])
        values = {WAIT: 2, END: 6, SETUP: 1}
        assert self.states == [values[e] for e in events if e in values]
        assert self.empty_polls == int(hasattr(self, "bot"))
        self.check_frame(1, [0, *tags])

    def worker(self):
        self.go(0x4AEDB8, self.b + 24, 7, 55, 40, 5, 15)
        self.tracing = False
        self.go(0x486970, self.h)
        stream = self.rq(self.c + 24 + 48) + 24
        assert self.u32(stream) == 0xFFFFFFFF
        self.wr(stream, struct.pack("<I", 42))
        self.frame(WAIT, state=2, tags=[30])
        self.frame(TURN, state=2, tags=[43])
        [self.bot] = self.rows(self.b + 48, 120)
        assert self.u32(self.bot) == 7 and self.u32(self.bot + 48) == 101
        self.saved = self.rd(self.bot + 8, 40)
        assert (
            self.saved[:16] == pack(1, self.channel) and self.rq(self.bot + 40) == 31337
        )
        for addr, key in [
            (self.channel + 0x188, "rx"),
            (self.channel + 0x80, "closed"),
            (self.bot + 8, "task"),
        ]:
            self.uc.hook_add(
                UC_HOOK_MEM_WRITE, self.write, begin=addr, end=addr, user_data=key
            )
        self.uc.ctl_flush_tb()
        self.alive(True)

    def write(self, uc, access, addr, size, value, name):
        if name == "borrow":
            assert uc.reg_read(PC) in (0x3D6648, 0x3D6664)
            self.borrows.append(value & MASK)
            return
        self.actions.append(f"{name}={value}")
        if name in ("rx", "closed"):
            assert uc.reg_read(PC) == (0x4370DC if name == "rx" else 0x4370F4)

    def alive(self, ok):
        assert self.creates == 1
        assert self.rq(self.channel + 0x180) == 1
        assert self.rq(self.channel + 0x188) == int(ok)
        assert self.rq(self.channel + 0x80) & 1 == int(not ok)
        if ok:
            assert self.rows(self.b + 48, 120) == [self.bot]
            assert self.rd(self.bot + 8, 40) == self.saved


def due(age, n, first=0, frozen=False, reader=False):
    m = VM()
    raw = m.alloc(72)
    m.wr(raw, pack(HIGH + 30, 1))  # Setup before the frame
    m.go(0x3E6DF0, raw, m.c + 80, m.c + 88)
    assert m.rq(m.q + 48) == 1
    m.wr(m.t + 88, struct.pack("<I", first))
    m.now += age
    if frozen:
        m.wr(m.t + 56, struct.pack("<QI", *divmod(m.now, 10**9)))
        m.now += 10**9
    if reader:
        m.wq(m.b + 16, 1)
    m.reset()
    m.go(0x40AC00, m.client, stop_at=0x836C70 if reader else None)
    if reader:
        assert m.uc.reg_read(PC) == 0x836C70 and m.uc.reg_read(LR) == 0x3D66CC
        assert m.pops == [30, 0] and m.callbacks[-1] == 0
        assert m.rq(m.b) == 2 and m.rq(m.b + 16) == 1
    else:
        tags = [30] + [0] * n + ([1] if first == 59 else []) if n else []
        m.check_frame(n, tags)
        assert m.rq(m.q + 48) == int(n == 0) and m.u32(m.t + 88) == first + n
    print(
        f"clock age={age} first={first} frozen={frozen} reader={reader} "
        f"{m.stages} pops={m.pops} remaining={m.rq(m.q + 48)}"
        + (" panic@3d66c8" if reader else "")
    )


def root_case(mode, timing):
    m = VM(mode)
    m.worker()
    if timing == "prior":
        m.frame(END, state=6, tags=[30])
        m.alive(True)
        assert m.actions == ["tickBot"]
    same = timing == "same"
    m.frame(
        *([END, SETUP] if same else [SETUP]), state=1, tags=[30, 30] if same else [30]
    )
    stop = mode == 1 and timing == "prior"
    m.alive(not stop)
    print(
        f"root mode={mode} EndingGame={timing} pops={m.pops} states={m.states}",
        *m.actions,
    )
    if stop:
        assert m.actions == [
            "tickBot",
            "stop",
            "disconnect",
            "transport",
            "dropClient",
            "dropRegistry",
            "dropManager",
            *DROP,
            "clearClient",
            "stopServer",
            "Campaign",
        ]
        assert not m.rq(m.client)
        return
    assert m.rq(m.client) and m.actions == (
        ["tickBot"] if mode == 1 else ["tickBot", "GameSetup"]
    )
    m.frame(TURN, state=1, tags=[43])
    assert m.actions == ["tickBot", "turn"]
    m.alive(True)
    print("  repeat TurnInfo(7,101): starts=1 rx=1 closed=0 emptyPoll=1")
    if (mode, timing) == (2, "prior"):
        m.frame(OTHER, state=1, tags=[14])
        m.alive(True)
        assert m.actions == ["tickBot", "removed"]
        m.frame(REMOVE, state=1, tags=[14])
        assert not m.rows(m.b + 48, 120) and m.rq(m.client)
        m.alive(False)
        assert m.actions == ["tickBot", "removed", *DROP]
        print("  remove(8) retained, remove(7)", *m.actions)


def stop_case(owner):
    m = VM()
    m.worker()
    external = owner != "sole"
    if external:
        m.reset()
        assert m.go(0x4A0E14, m.r + 24) == m.b and m.rq(m.b) == 2
        assert m.actions == ["lookupBot"]  # positive control
        if owner == "reader":
            m.wq(m.b + 16, 1)
    m.reset()
    m.go(0x406BA4, m.backend)
    assert not m.rq(m.client) and not m.borrows
    order = ["stop", "disconnect", "transport", "dropClient", "dropRegistry"]
    assert m.actions == order + ([] if external else ["dropManager", *DROP]) + [
        "clearClient"
    ]
    print("stop", owner, *m.actions)
    m.alive(external)
    if external:
        assert m.rq(m.b) == 1 and m.rq(m.b + 16) == int(owner == "reader")
        m.reset()
        clone = m.alloc(16)
        m.wr(clone, pack(m.b, m.vt))
        m.wq(m.b + 16, 0)
        m.wq(
            m.b, 0
        )  # external owner's last decrement, then actual Rc<dyn Any>::drop_slow
        m.go(0x41C930, clone)
        assert m.actions == ["dropManager", *DROP]
        m.alive(False)
        print("  last owner", *m.actions)
    m.reset()
    m.go(0x406BA4, m.backend)
    assert m.actions == ["stop", "clearClient"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if not __debug__:
        raise SystemExit("Assertions must be enabled.")
    print("Android ARM64", SHA)
    for args in [
        (0, 0),
        (STEP - 1, 0),
        (STEP, 0),
        (STEP + 1, 1),
        (50_000_000, 3),
        (STEP + 1, 1, 59),
        (STEP, 0, 0, True),
        (STEP + 1, 1, 0, True),
        (STEP + 1, 1, 0, False, True),
    ]:
        due(*args)
        gc.collect()
    for mode in [1, 2]:
        for timing in ["absent", "prior", "same"]:
            root_case(mode, timing)
            gc.collect()
    for owner in ["sole", "clone", "reader"]:
        stop_case(owner)
        gc.collect()
    print("PASS")
