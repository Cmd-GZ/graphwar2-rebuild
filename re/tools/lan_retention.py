"""Exercise the Linux LAN install, repeated calls and per-room expiry offline.

Execute the pinned reference's backend and each player's root command, with
virtual UDP, libc and clocks. --previous must still call getsockname. Build
each room with a real guest decode and insertion. No real socket is opened.
"""

import gc
import json
from struct import pack, unpack

from lan_lifetime_oracle import Lan, NS, PORT, address
from lan_tick_return import LAN, Player, body, method, observe
from legacy_room import comparison_images
from linux_oracle import ROOT, REF_DIR, _require as check
from player_machine import AX, DI, DX, CX, SI, SP, Machine
from room_lookup_oracle import socket

NOW = 100 * NS
SOCK = "::udp::UdpSocket>::"
BACKEND = "graphwar_backend::GraphwarBackend"
CLOSED = (1 << 32) - 1


class Guest(Player):
    def __init__(self, path, previous):
        self.previous = previous
        if path:
            super().__init__(path)
            self.command = self.pick("::on_start_lan_broadcaster")
            self.install = method(self, BACKEND, "start_lan_broadcaster", optional=True)
            self.process = method(self, LAN, "process")
            slots = [
                self.pick(s)
                for s in (
                    "::socket::UdpSocket>::bind::inner",
                    SOCK + "join_multicast_v6",
                    SOCK + "set_nonblocking",
                    SOCK + "recv_from",
                )
            ]
        else:
            Machine.__init__(self, REF_DIR / "game/libgraphwarrust.so", reference=True)
            self.legacy = True
            self.command = None
            self.install, self.process = 0x514EA0, 0x457790
            slots = [0x90AFE0, 0x8F4610, 0x8F44F0, 0x8F46F0]
            check(
                [self.rq(p) for p in (0x9BAC98, 0x9BA8F8, 0x9BAF28, 0x9BA5A0)]
                == [0x3C2530, 0x8F3A10, 0x90CDD0, 0x528070]
            )
            observe(self, 0x4451C0, self.enter)
            observe(self, 0x44528C, self.compare)
        for p, f in zip(slots, (self.bind, self.join, self.nonblock, self.recv)):
            self.stub(p, f)
        self.owner = self.alloc(24 + 608)
        self.backend = self.owner + 24
        self.slot = self.backend + 0x110
        self.table = self.slot + 0x78
        self.empty = ((1 << 63) + 1) if self.legacy else ((1 << 64) - 2)
        self.wr(self.owner, pack("<3Q", 1, 1, 0))
        # Resolve the two known root layouts. A player build may inline
        # the backend, leaving just the command and the broadcaster.
        if path:
            self.root = self.alloc(5896)
            code = body(self, self.command)
            (bias,) = [
                b
                for b in (0, 0x1500)
                if any(
                    i.op_str.endswith(f"qword ptr [rdi + {b + 0x168:#x}]") for i in code
                )
            ]
            self.wr(self.root + bias + 0x168, pack("<Q", self.owner))
            self.wr(self.root + bias + 0x200, pack("<I", PORT))
        self.clock = []
        self.steps = []
        self.now = NOW
        self.fd = 37
        self.failure = ""
        self.datagram = None
        self.calls = []
        self.queries = 0
        self.release = None
        dealloc = self.one("__rustc::__rust_dealloc")
        drop = self.hooks[dealloc]

        def dealloc_record(u):
            if self.release is not None:
                p, n = u.reg_read(DI), u.reg_read(SI)
                self.release.append((p, self.rd(p, n)))
            return drop(u)

        self.hooks[dealloc] = dealloc_record

    def enter(self, u, *_):
        check(
            u.reg_read(DI) == self.table and self.rq(u.reg_read(SP)) == 0x457C2E,
            "retain caller",
        )
        self.calls.append([])

    def compare(self, u, *_):
        self.calls[-1].append(u.reg_read(AX))

    def host(self, u, name):
        if name == "getsockname":
            check(
                u.reg_read(DI) == self.fd and self.u32(u.reg_read(DX)) >= 28,
                "UDP getsockname",
            )
            self.steps.append("local")
            self.queries += 1
            self.wr(
                u.reg_read(SI), pack("<H", 10) + PORT.to_bytes(2, "big") + bytes(24)
            )
            self.wr(u.reg_read(DX), pack("<I", 28))
            return 0
        if name == "close":
            check(u.reg_read(DI) == self.fd)
            self.steps.append("close")
            return 0
        if name == "clock_gettime":
            if self.clock:
                self.now = self.clock.pop(0)
            self.steps.append("now")
        if name == "write":
            check(u.reg_read(DI) == 1)
            self.steps.append(self.rd(u.reg_read(SI), u.reg_read(DX)))
            return u.reg_read(DX)
        return super().host(u, name)

    def bind(self, u):
        check(address(self.rd(u.reg_read(SI), 32)) == ["::", PORT, 0, 0])
        self.steps.append("bind")
        self.wr(
            u.reg_read(DI),
            pack("<QQ", 1, Lan.error(98))
            if self.failure == "bind"
            else pack("<II", 0, self.fd),
        )

    def join(self, u):
        check(
            self.u32(u.reg_read(DI)) == self.fd
            and self.rd(u.reg_read(SI), 16) == b"\xff\x02" + bytes(13) + b"\x01"
            and u.reg_read(DX) == 0
        )
        self.steps.append("join")
        return Lan.error(19) if self.failure == "join" else 0

    def nonblock(self, u):
        check(self.u32(u.reg_read(DI)) == self.fd and u.reg_read(SI) == 1)
        self.steps.append("nonblock")
        return Lan.error(9) if self.failure == "nonblock" else 0

    def recv(self, u):
        check(self.u32(u.reg_read(SI)) == self.fd and u.reg_read(CX) == 1000)
        self.steps.append("recv")
        if self.datagram is None:
            # Direct ErrorKind tags: NotFound or WouldBlock.
            kind = 0 if self.failure == "recv" else 13
            self.wr(u.reg_read(DI), pack("<QH", kind << 32 | 3, 2))
        else:
            src, data = self.datagram
            check(len(data) <= 1000)
            self.wr(u.reg_read(DI), pack("<Q", len(data)) + src)
            self.wr(u.reg_read(DX), data)
            self.datagram = None

    def start(self, failure):
        self.steps = []
        self.failure = failure
        # A fresh, vacant slot, including the compiler-specific enum niche.
        self.wr(self.slot, pack("<Q", self.empty) + bytes(184))

        def run():
            if self.command:
                self.invoke(self.command, self.root)
                check(self.rq(self.owner + 16) == 0, "backend borrow held")
            else:
                self.invoke(self.install, self.backend, PORT)

        run()
        want = ["now", "bind"]
        if failure != "bind":
            want += ["join", "nonblock"]
            if self.previous:
                want += ["local"]
        check(self.steps == want, ("start", failure, self.steps, want))
        check(
            self.rq(self.slot) != self.empty
            and self.u32(self.slot + 184) == (CLOSED if failure == "bind" else self.fd)
        )
        old = self.rd(self.slot, 192)
        self.steps = []
        run()
        check(not self.steps and old == self.rd(self.slot, 192), "duplicate command")
        # Where available, also call the backend directly, bypassing the root guard.
        if self.command and self.install:
            args = (self.alloc(64),) if self.previous else ()
            self.invoke(self.install, *args, self.backend, PORT)
            direct = ["local"] if self.previous and failure != "bind" else []
            check(
                self.steps == direct and old == self.rd(self.slot, 192),
                "occupied backend",
            )
        if failure == "bind":
            self.tick()
            check(self.steps == ["now", "now"] and not self.calls)

    def tick(self, packet=None):
        self.steps = []
        self.datagram = packet
        self.invoke(self.process, self.slot)
        check(self.datagram is None and not self.clock)

    def rows(self):
        ctl, mask, growth, count = unpack("<4Q", self.rd(self.table, 32))
        check(mask == 31 and self.rd(ctl + 32, 16) == self.rd(ctl, 16))
        raw = self.rd(ctl, 32)
        check(raw.count(0x80) + growth + count == 28)
        rows = []
        for i, tag in enumerate(raw):
            if tag >= 128:
                continue
            p = ctl - 120 * (i + 1)
            key = address(self.rd(p, 32))
            check(address(self.rd(p + 56, 32)) == [key[0], 35245, *key[2:]])
            check(unpack("<QI", self.rd(p + 104, 12)) == (100, 0))
            cap, ptr, size = unpack("<3Q", self.rd(p + 32, 24))
            check(self.blocks[ptr] == (cap, 1) and cap >= size > 0)
            rows.append((tuple(key), self.rd(ptr, size), ptr))
        check(count == len(rows))
        return rows, raw


def trial(path=None, previous=False):
    m = Guest(path, previous)
    for fail in ("join", "bind", "nonblock", ""):
        m.start(fail)
    m.tick()
    check(m.steps == ["now", "recv", "now"] and not m.rq(m.table + 24))
    raw = next(
        x[3]
        for line in (ROOT / "fixtures/lan_lifetime_truth.jsonl")
        .read_text()
        .splitlines()
        for x in json.loads(line)["steps"]
        if x[0] == "send"
    ).encode()
    expected = {}
    # With fixed entropy these scope IDs exercise both erase markers.
    for i in range(28):
        addr = socket("fe80::1", 4321, 2, i + 3)
        name = f"R{i:02}".encode()
        expected[tuple(address(addr))] = name
        m.tick((addr, raw.replace(b"LAN", name)))
        check(m.steps == ["now", "recv"] + ["now"] * (i + 3), ("insert", i, m.steps))
    before, ctrl = m.rows()
    check({k: s for k, s, _ in before} == expected)
    if not path:
        check(m.calls == [[0] * i for i in range(29)])
    check(len(before) == 28 and m.queries == 6 * previous)
    print("bucket scopes", [r[0][-1] for r in before], ctrl.hex())
    edge = NOW + 10 * NS
    # One probe start, eight rooms below the deadline, twenty at it and a probe end.
    m.clock = [edge - 1] * 9 + [edge] * 21
    m.release = []
    m.tick()
    check(m.steps == ["now", "recv"] + ["now"] * 29)
    if not path:
        check(m.calls[-1] == [9] * 8 + [10] * 20)
    kept, dead = m.rows()
    marker = b"src/graphwar_lan_broadcaster_v6.rs:78"
    check(kept == before[:8], "per-bucket cutoff")
    check(m.release[-1][1] == marker, "final TimeProbe cleanup")
    check(
        m.release[:-1] == [(p, name) for _, name, p in before[8:]],
        "expired name ownership",
    )
    m.release = None
    check((dead.count(128), dead.count(255)) == (14, 10), "control mark balance")
    print(
        "retain first eight",
        dead.hex(),
        "getsockname (including direct repeats)",
        m.queries,
    )
    m.failure = "recv"
    m.tick()
    check(
        m.steps
        == [
            "now",
            "recv",
            "now",
            b"[1970-01-01 00:01:50 UTC] src/graphwar_lan_broadcaster_v6.rs:104 - LAN broadcast socket error, closing: entity not found\n",
            "close",
            "now",
        ],
        m.steps,
    )
    check(m.u32(m.slot + 184) == CLOSED and m.rows() == (kept, dead))
    m.tick()
    check(m.steps == ["now", "now"] and m.rows() == (kept, dead))
    if not path:
        check(len(m.calls) == 30)
    return [k for k, _, _ in kept], ctrl, dead


def main():
    paths = comparison_images(__doc__)
    base = trial()
    for path, previous in paths.items():
        gc.collect()
        check(trial(path, previous) == base, ("hash layout", path))
    print(
        "PASS Linux reference,",
        len(paths) - sum(paths.values()),
        "players and",
        sum(paths.values()),
        "previous controls",
    )


if __name__ == "__main__":
    main()
