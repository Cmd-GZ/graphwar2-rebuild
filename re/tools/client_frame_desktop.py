#!/usr/bin/env python3
"""Execute controlled desktop release client frames + backend teardown in Unicorn."""

import argparse
import ast
from dataclasses import dataclass
import gc
import hashlib
import json
from pathlib import Path
import struct
from functools import lru_cache
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_HOOK_MEM_INVALID
from unicorn import arm64_const as arm, x86_const as x86
from windows_machine import WindowsMachine
from macos_machine import MachMachine, mac_imports
from macos_symbols import images
from macos_closures import direct_calls
from guest_random import attach, cursor
from linux_oracle import _require as check, ROOT, SHA256

TICK = 16_666_666
START = 1_000_000_123_456_789
HIGH = 1 << 63
MAX = (1 << 64) - 1
TOKEN = 31337
BASE = ((1, 3, 0), (1, 20, 0), (24, 1, 0), (1, 5, 0))
SHAS = {
    "x86_64": "eabe28f631648a491d8a4ba9e2450f06969edf9d1bb908bacae4877b4b50bbc6",
    "arm64": "a3569009a5f1aea6eaecd37d41633d8aaa8659779828967d46103243fb33ed31",
    "Windows": "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8",
}


class Stopped(Exception):
    pass


@dataclass(frozen=True)
class Frame:
    name: str
    age: int = TICK + 1
    start: int = 0
    state: int | None = None
    paused: bool = False
    busy: str = ""
    pending: bool = False


FRAMES = (
    Frame("idle-queued", age=0, state=1),
    Frame("paused-idle", age=0, paused=True),
    Frame("paused-due", paused=True),
    Frame("due"),
    Frame("catchup", age=3 * TICK + 1),
    Frame("request", start=59),
    *(
        Frame(k, busy=k)
        for k in (
            "registry/r",
            "registry/w",
            "clock/r",
            "clock/w",
            "queue/r",
            "queue/w",
            "bots/r",
        )
    ),
    Frame("setup", state=1),
    Frame("setup-reader", state=1, busy="bots/r"),
    Frame("pending", pending=True),
    Frame("ending-pending", pending=True, state=6),
    Frame("setup-pending", pending=True, state=1),
    Frame("one-ns-before", age=TICK - 1, state=1),
    Frame("exact", age=TICK, state=1),
    Frame("setup-catchup", age=3 * TICK + 1, state=1, pending=True),
)
ROLES = ("clock", "registry", "queue", "bots")


def pack(*args):
    return struct.pack(f"<{len(args)}Q", *args)


@lru_cache(None)
def macs():
    return images()


def rows(m, ptr, width):
    ctrl = m.rq(ptr)
    mask = m.rq(ptr + 8)
    check(mask < 128, (hex(ptr), "bad mask", hex(mask)))
    out = [
        ctrl - width * (i + 1) for i, v in enumerate(m.rd(ctrl, mask + 1)) if v < 128
    ]
    check(len(out) == m.rq(ptr + 24), ("table", len(out), m.rq(ptr + 24)))
    return out


class Run:
    def __init__(self, platform):
        self.phase = "create"
        self.name = platform
        self.win = platform == "Windows"
        self.arm = platform == "arm64"
        self.now = START
        self.m = m = (
            WindowsMachine() if self.win else MachMachine(macs()[platform], lse=True)
        )
        self.base = m.pe.image_base if self.win else 0
        check(
            hashlib.sha256(m.pe.data if self.win else m.image.data).hexdigest()
            == SHAS[platform]
        )
        self.audit = []
        self.starts = []
        self.when = []
        self.trace = []
        self.events = []
        self.action = []
        self.panic = None
        self.chunks = []
        self.wire = b""
        self.fail = False
        self.args = m.ARGS if self.win else m.args
        self.uc = u = m.uc
        self.pc = arm.UC_ARM64_REG_PC if self.arm else x86.UC_X86_REG_RIP
        self.sp = arm.UC_ARM64_REG_SP if self.arm else x86.UC_X86_REG_RSP
        self.lo, self.hi = (
            (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1)
            if self.arm
            else (x86.UC_X86_REG_RAX, x86.UC_X86_REG_RDX)
        )
        self.offset = 0x1E8 if self.win else 0x1E0
        self.entries = {}
        for name, mod, ty, method, addr in (
            ("new", "game_client", "GameClient", "new", 0x1325D0),
            ("process", "game_client", "GameClient", "process", 0x133390),
            ("client_tick", "game_client", "GameClient", "tick", 0x1331D0),
            ("tick", "tick_handler", "TickHandler", "tick", 0x134570),
            ("poll", "tick_handler", "TickHandler", "get_time_to_tick", 0x134170),
            ("pump", "event_handler", "EventHandler", "process_events", 0x134690),
            ("add", "event_queue", "EventQueue", "add_event", 0x18C9C0),
            (
                "level",
                "campaign_control",
                "CampaignControl",
                "get_current_level",
                0x15D420,
            ),
            ("stop", "backend", "Backend", "stop_client", 0x12E440),
            ("disconnect", "game_client", "GameClient", "disconnect", 0x1305B0),
            (
                "connection",
                "client_connection_handler",
                "ClientConnectionHandler",
                "disconnect",
                0x180530,
            ),
            (
                "remote",
                "remote_event_handler",
                "RemoteEventHandler",
                "handle_server_remote_event",
                0x19B180,
            ),
            (
                "turn",
                "computer_player_manager",
                "ComputerPlayerManager",
                "handle_turn_info_event",
                0x5E2F0,
            ),
            (
                "bot_tick",
                "computer_player_manager",
                "ComputerPlayerManager",
                "handle_tick",
                0x5D3E0,
            ),
        ):
            owner = ("graphwar_" + mod, "Graphwar" + ty)
            self.entries[name] = (
                m.method(owner, method, addr)
                if self.win
                else m.image.one("<graphwarrust::" + "::".join(owner) + ">::" + method)
            )

        def at(x, a, w):
            return w if self.win else a if self.arm else x

        self.entries.update(
            {
                k: self.base + at(*pcs)
                for k, pcs in {
                    "spawn": (0x2B7A0, 0x145354, 0x61330),
                    "get": (0x6FA40, 0x23368, 0x51460),
                    "get_wk": (0x71EA0, 0x260B0, 0x534F0),
                    "get_bot": (0x70EE0, 0x24CF4, 0x508E0),
                    "get_conn": (0x71040, 0x24EA8, 0x4FD60),
                    "drop": (0x27C80, 0x1421A4, 0x13DF20),
                    "drop_bot": (0xA6CB0, 0x7AD20, 0x81820),
                    "drop_rx": (0xC48F0, 0xDFB5C, 0x115990),
                    "slow": (0x83400, 0x341E8, 0x141B60),
                    "detach": (0x5B22E2, 0x4E3370, 0x1373EF8),
                    "close": (0x5B2150, 0x4E304C, 0x1373E18),
                    "send": (0x5B2360, 0x4E346C, 0x1373E78),
                    "borrow": (0x5B1B60, 0x4E2A2C, 0x135F430),
                    "mut_borrow": (0x5B1B90, 0x4E2A5C, 0x135F470),
                    "error": (0x5B20FC, 0x4E2F98, 0x1373DB8),
                }.items()
            }
        )
        self.errp = m.alloc(8)
        m.wq(self.errp, 54)
        self.hook(
            self.entries["error"] - self.base,
            lambda *_: 10054 if self.win else self.errp,
        )
        self.hook(self.entries["spawn"] - self.base, self.spawn)
        self.hook(self.entries["detach"] - self.base, self.detach)
        self.hook(self.entries["close"] - self.base, self.close)
        self.hook(self.entries["send"] - self.base, self.send)
        if self.win:
            for label, raw in [
                ("detach", "CloseHandle"),
                ("send", "send"),
                ("close", "closesocket"),
                ("error", "WSAGetLastError"),
            ]:
                check(raw in m.text[self.entries[label]])
            self.live = m.memory_imports()
            self.tls = m.alloc(16)
            m.wr(self.tls, pack(77, 45678))
            self.hook(0xE2700, lambda *_: self.tls)
            self.hook(0x1374178, lambda p, *_: m.wq(p, 10_000_000) or 1)
            thread = self.base + 0x4AFC20
            clock = 0x12F2D10
        else:
            self.locks = {}

            def destroy(p, *_):
                check(self.locks.pop(p) is False)
                return 0

            self.hook(at(0x5B22FA, 0x4E33A0, 0), destroy)
            # Retain mac_imports for memory/TLS. Supply five OS operations here.
            fixed = {
                "_pthread_mutex_destroy": at(0x5B22FA, 0x4E33A0, 0),
                "_pthread_detach": self.entries["detach"],
                "_send": self.entries["send"],
                ("_close" if self.arm else "_close$NOCANCEL"): self.entries["close"],
                "___error": self.entries["error"],
            }
            add = u.hook_add

            def install(k, fn, symbol, *, begin, end):
                if symbol in fixed:
                    check(begin == end == fixed.pop(symbol))
                    return
                return add(k, fn, symbol, begin=begin, end=end)

            u.hook_add = install
            try:
                self.live = mac_imports(
                    m, random_bytes=pack(77, 45678), mutexes=self.locks
                )
            finally:
                u.hook_add = add
            check(not fixed, fixed)
            generator = m.image.one(
                "<graphwarrust::graphwar_level_generator::GraphwarLevelGenerator>::generate_terrain"
            )
            calls = [target for _, target in direct_calls(m.image, generator)]
            thread = calls[2]
            check(calls.count(thread) == 4)
            clock = 0x4861F0 if self.arm else 0x548BF0
        self.rng, self.core = attach(m, thread, self.arm, bytes(range(32)))

        def read_now(*_):
            if self.phase == "frame":
                self.when.append(self.now)
            return divmod(self.now, 10**9)

        self.hook(clock, read_now)
        self.hook(self.entries["level"] - self.base, lambda *_: (0, 0xFFFFFFFF))

        def fault(u, k, a, s, v, _):
            print(
                "fault",
                self.name,
                self.phase,
                hex(a),
                s,
                hex(u.reg_read(self.pc) - self.base),
                [hex(u.reg_read(r)) for r in self.args],
            )
            if not self.arm:
                print(
                    "sp",
                    *[
                        hex(m.rq(u.reg_read(self.sp) + i * 8) - self.base)
                        for i in range(9)
                    ],
                )
            return False

        u.hook_add(UC_HOOK_MEM_INVALID, fault)
        self.backend = m.alloc(640)
        m.wq(self.backend, 2)
        self.client = self.backend + self.offset
        self.handler = self.client + 8
        addr = m.alloc(64)
        if self.arm:
            u.reg_write(arm.UC_ARM64_REG_X8, self.client)
            self.call("new", addr, 0)
        else:
            self.call("new", self.client, addr, 0)
        self.q = m.rq(self.client)
        self.reg = m.rq(self.client + 64)
        check(m.rq(self.handler) == self.q)
        modules = rows(m, self.reg + 24, 32)
        self.mods = {m.rq(p + 16): m.rq(p + 24) for p in modules}
        self.cb = {}
        self.by_id = {}
        for bucket in rows(m, self.handler + 8, 56):
            tag = m.rq(bucket)
            for row in rows(m, bucket + 8, 24):
                num = self.u32(row)
                data = m.rq(row + 8)
                mgr = m.rq(data)
                self.cb[data] = (num, tag, m.rq(m.rq(row + 16) + 32))
                self.by_id[num] = mgr
        check(len(self.mods) == 22 and sorted(self.by_id) == list(range(1, 70)))
        self.h, self.conn, self.bot = [self.by_id[i] for i in (1, 2, 60)]
        self.handles = (self.h, self.reg, self.q, self.bot)
        check(self.snapshot() == BASE)
        check(len(self.cb) == 69 and all(p in self.mods for p in self.by_id.values()))
        check(
            sorted((a, b) for a, b, c in self.cb.values() if b in (0, 1, 30, 43))
            == [(3, 0), (4, 1), (37, 0), (50, 0), (51, 0), (54, 0), (60, 0), (61, 43)]
        )
        check(self.by_id[61] == self.bot and m.rq(self.q + 48) == 1)
        self.entries["manager"] = m.rq(self.mods[self.bot])
        check(self.entries["manager"] == self.base + at(0x77450, 0x2B4EC, 0x646E0))
        check(self.record(m.rq(self.q + 32)) == (30, 0))
        check(m.rd(self.h + 24, 12) == struct.pack("<QI", *divmod(START, 10**9)))
        self.bot_events = []

        def on_bot(u, pc, size, label):
            check(
                u.reg_read(self.args[0]) == self.bot + 24 and m.rq(self.bot + 16) == MAX
            )
            self.bot_events.append(label)

        self.observe("turn bot_tick", on_bot)
        self.phase = "connecting"
        self.call("pump", self.handler)
        check(m.rq(self.q + 48) == 0)

    def u32(self, p):
        return struct.unpack("<I", self.m.rd(p, 4))[0]

    def snapshot(self):
        return tuple(struct.unpack("<3Q", self.m.rd(p, 24)) for p in self.handles)

    def result(self, v):
        u = self.uc
        if isinstance(v, tuple):
            v, hi = v
            u.reg_write(self.hi, hi)
        if v is not None:
            u.reg_write(self.lo, v)
        if self.arm:
            u.reg_write(self.pc, u.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = u.reg_read(self.sp)
            u.reg_write(self.sp, sp + 8)
            u.reg_write(self.pc, self.m.rq(sp))

    def hook(self, rva, fn):
        def cb(u, addr, *_):
            self.result(fn(*(u.reg_read(r) for r in self.args)))

        p = rva + self.base
        self.uc.hook_add(UC_HOOK_CODE, cb, begin=p, end=p)

    def call(self, key, *args):
        pc = self.entries[key] if isinstance(key, str) else key
        r = self.m.invoke(pc, *args)
        return r[0] if self.win else r

    def event(self, tag, *values):
        p = self.m.alloc(72)
        self.m.wr(
            p,
            struct.pack("<Q" + "I" * len(values), HIGH + tag, *values).ljust(72, b"\0"),
        )
        if tag in (10, 30):
            self.call("remote", p, self.client, self.client + 64)
        else:
            self.call("add", self.q + 24, p)

    def spawn(self, *args):
        m = self.m
        if self.arm:
            out = self.uc.reg_read(arm.UC_ARM64_REG_X8)
            p = args[5]
        else:
            out = args[0]
            p = m.rq(self.uc.reg_read(self.sp) + (56 if self.win else 8))
        check(m.rq(p) == 1)
        check(m.rq(p + 32) == 600000)
        check(struct.unpack("<6I", m.rd(p + 104, 24)) == (7, 101, 55, 40, 5, 15))
        self.starts.append(m.rq(p + 8))
        m.wr(out, self.handle)
        return out

    def detach(self, token, *_):
        check(token == TOKEN)
        self.log("handle")
        return int(self.win)

    def send(self, fd, p, n, flags, *_):
        check(fd == 42 and flags == 0 and 0 < n <= 100)
        check(self.locked(self.stream_arc))
        self.log("send")
        self.chunks.append(self.m.rd(p, n))
        if self.fail:
            return MAX
        self.wire += self.chunks[-1]
        return n

    def close(self, fd, *_):
        check(fd == 42)
        check(self.locked(self.stream_arc))
        self.log("close")
        return 0

    def worker(self):
        m = self.m
        self.phase = "bot"
        self.event(10, 0, 7, 55)
        check(cursor(m, self.rng, self.core) == 2 and m.rq(self.q + 48) == 5)
        self.call("pump", self.handler)
        self.refs = m.alloc(32)
        m.wr(self.refs, pack(2, 1, 2, 1))
        self.handle = pack(self.refs, self.refs + 16, TOKEN)
        self.starts = []
        self.event(43, 7, 101)
        self.call("pump", self.handler)
        check(self.bot_events == ["turn"])
        [self.channel] = self.starts
        [self.row] = rows(m, self.bot + 48, 120)
        self.channel_state(True)
        check(self.snapshot() == BASE)

    def channel_state(self, alive):
        m, p = self.m, self.channel
        check(
            (m.rq(p + 0x180), m.rq(p + 0x188), m.rq(p + 0x80) & 1)
            == (1, int(alive), int(not alive))
        )
        n = 1 + int(alive)
        check(m.rd(self.refs, 32) == pack(n, 1, n, 1))
        check(self.starts == [p])
        if alive:
            check(self.u32(self.row) == 7 and self.u32(self.row + 48) == 101)
            check(m.rd(self.row + 8, 40) == pack(1, p) + self.handle)

    def record(self, ptr):
        tag = self.m.rq(ptr) - HIGH
        val = (
            self.u32(ptr + 8)
            if tag == 0
            else self.m.rd(ptr + 8, 1)[0]
            if tag == 30
            else None
        )
        return tag, val

    def store(self, addr, fn, label):
        self.uc.hook_add(UC_HOOK_MEM_WRITE, fn, begin=addr, end=addr, user_data=label)

    def observe(self, keys, fn):
        for name in keys.split():
            pc = self.entries[name]
            self.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc, user_data=name)

    def log(self, key):
        self.audit.append((key, self.uc.reg_read(self.pc) - self.base))

    def frame(self, c):
        m = self.m
        if c.pending:
            self.worker()
        if c.state is not None:
            self.event(30, c.state)
            check(m.rq(self.q + 48) == 1 and m.rq(self.q + 72) == 0)
        self.now = START + c.age
        m.wr(self.h + 88, struct.pack("<I", c.start))
        if c.paused:
            m.wr(self.h + 56, struct.pack("<QI", *divmod(self.now, 10**9)))
            self.now += 10**9
        if c.busy:
            key, mode = c.busy.split("/")
            m.wq(self.handles[ROLES.index(key)] + 16, 1 if mode == "r" else MAX)

        def edge(u, k, loc, size, v, name):
            if self.phase != "frame":
                return
            check(size == 8, (name, size))
            if name == "head":
                check(m.rq(self.q + 16) == MAX and m.rq(self.q + 48) > 0)
                ptr = m.rq(self.q + 32) + 72 * m.rq(loc)
                self.events.append(self.record(ptr))
            else:
                self.trace.append(name + str(v))

        def visit(u, pc, size, name):
            if self.phase != "frame":
                return
            obj = u.reg_read(self.args[0])
            if name in ("mut_borrow", "borrow"):
                ptr, n, line, col = struct.unpack("<QQII", m.rd(obj, 24))
                check(n < 128)
                self.panic = (
                    "exclusive" if name == "borrow" else "shared",
                    m.rd(ptr, n).decode(),
                    line,
                    col,
                )
                self.action.append(("panic", self.snapshot()))
                raise Stopped()
            if name == "callback":
                seq, tag, cb = self.cb[obj]
                check(cb == pc and m.rq(u.reg_read(self.args[1])) == HIGH + tag)
                name = f"cb.{tag}.{seq}"
            elif name in ("get", "get_bot"):
                check(obj == self.reg + 24)
            elif name == "get_wk":
                check(m.rq(obj) == self.reg)
            elif name in ("tick", "poll"):
                check(obj == self.h + 24)
            elif name == "pump":
                check(obj == self.handler)
            elif name == "client_tick":
                check(obj == self.client)
            self.action.append((name, self.snapshot()))
            self.trace.append(name)

        for name, p in zip("crqb", self.handles):
            for i, prefix in enumerate("swb"):
                self.store(p + 8 * i, edge, prefix + name)
        self.store(self.q + 40, edge, "head")
        self.observe(
            "get get_wk get_bot poll client_tick tick pump borrow mut_borrow", visit
        )
        for pc in {pc for seq, tag, pc in self.cb.values() if tag in (0, 1, 30)}:
            self.uc.hook_add(
                UC_HOOK_CODE, visit, begin=pc, end=pc, user_data="callback"
            )
        self.uc.ctl_flush_tb()
        self.phase = "frame"
        try:
            self.call("process", self.client)
        except Stopped:
            check(self.panic)
        self.phase = "after"
        if c.pending:
            self.channel_state(True)
            self.event(43, 7, 101)
            self.call("pump", self.handler)
            self.channel_state(True)
        return (
            self.events,
            self.panic,
            self.u32(self.row + 8) if c.pending else None,
            len(self.starts) if c.pending else None,
        )

    def verify_frame(self, c, original, verbose):
        result = self.frame(c)
        events, panic, thread, starts = result
        m = self.m
        tick = self.u32(self.h + 88)
        queued = (m.rq(self.q + 48), m.rq(self.q + 72))
        names = [name for name, _ in self.action]
        actual = " ".join(self.trace)
        print(
            self.name,
            "frame",
            c.name,
            events,
            panic,
            "tick",
            tick,
            "queued",
            queued,
            "worker",
            thread,
            starts,
            "poll/tick/pump",
            *[names.count(x) for x in ("poll", "tick", "pump")],
            flush=True,
        )
        if verbose:
            print(actual)
            print(self.action)
        if original is not None:
            header = f"{events} {panic} worker {thread} {starts}"
            h, t, a = original
            check(header == h, (c.name, "event or panic", header, h))
            check(t == actual, (c.name, "trace", t, actual))
            check(a == self.action, (c.name, "phase data", a, self.action))
        check("get_bot" not in names and not self.audit)
        if c.busy and c.busy != "registry/r":
            collision = {
                "registry": ("shared", "src/graphwar_game_client.rs", 130, 41),
                "clock": ("exclusive", "src/graphwar_game_client.rs", 132, 28),
                "queue": ("exclusive", "src/graphwar_tick_handler.rs", 76, 26),
                "bots": ("exclusive", "src/weak_caller.rs", 17, 28),
            }
            key = c.busy.split("/")[0]
            check(panic == collision[key], (key, panic))
            check(tick == int(key in ("queue", "bots")))
            check(queued == (0, 0))
            if key == "bots":
                check(self.snapshot()[-1] == (2, 6, 1))
                check(names[-2:] == ["cb.0.60", "panic"])
                check(events == ([(30, 1)] if c.state else []) + [(0, 1)])
            else:
                check(not events)
            return
        steps = max(0, (c.age - 1) // TICK)
        check(not panic and tick == c.start + steps)
        check(queued == (int(not steps and c.state is not None), 0))
        if queued[0]:
            check(
                self.record(m.rq(self.q + 32) + m.rq(self.q + 40) * 72) == (30, c.state)
            )
        deliveries = [(30, c.state)] if steps and c.state is not None else []
        deliveries.extend((0, i + 1 + c.start) for i in range(steps))
        if c.start == 59:
            deliveries.append((1, None))
        check(events == deliveries, (events, deliveries))
        check(
            self.when == ([] if c.paused else [self.now] * (steps + 1)), (c, self.when)
        )
        check(m.rd(self.h + 40, 12) == struct.pack("<QI", *divmod(TICK * steps, 10**9)))
        read = int(c.busy == "registry/r")
        check(self.snapshot() == (BASE[0], (1, 20, read), *BASE[2:]))
        order = [n for n in names if not n.startswith("cb.") and n != "get_wk"]
        check(
            order
            == ["get"]
            + ["poll", "client_tick", "get", "tick", "pump"] * steps
            + ["poll"],
            order,
        )
        check(names.count("get_wk") == steps)
        check(
            sorted(n for n in names if n.startswith("cb."))
            == sorted(
                [f"cb.0.{seq}" for seq in (3, 37, 50, 51, 54, 60)] * steps
                + ["cb.1.4"] * int(c.start == 59)
            )
        )
        for j, (name, (clock, reg, q, bots)) in enumerate(self.action):
            sc = 1 if j == 0 else 3 if name == "tick" else 2
            borrow = MAX if name in ("tick", "poll") else 0
            check(clock == (sc, 3, borrow), (c, name, clock))
            check(
                reg == (1, 20, read + int(name == "get"))
                and q == BASE[2]
                and bots == BASE[3]
            )
        check((thread, starts) == ((1, 1) if c.pending else (None, None)))
        calls = ["bot_tick"] * steps
        check(
            self.bot_events == (["turn", *calls, "turn"] if c.pending else calls),
            self.bot_events,
        )

    def stop(self, owner, mode):
        m = self.m
        self.worker()
        # A real get_module returns an external strong owner. No mutable borrow.
        if owner != "sole":
            check(
                self.call("get_bot", self.reg + 24) == self.bot and m.rq(self.bot) == 2
            )
            self.clone = m.alloc(16)
            m.wr(self.clone, pack(self.bot, self.mods[self.bot]))
            if owner == "reader":
                m.wq(self.bot + 16, 1)
        self.stream_arc = m.rq(self.conn + 24 + 0x30)
        self.state_arc = m.rq(self.conn + 24 + 0x48)
        self.stream = self.stream_arc + (24 if self.win else 28)
        self.state = self.state_arc + (18 if self.win else 25)
        self.fail = mode == "failure"
        check(self.u32(self.stream) == 0xFFFFFFFF)
        if mode != "empty":
            m.wr(self.state, b"\x02")
            if mode != "no-ack":
                m.wr(self.conn + 24, struct.pack("<II", 1, 92))
            if mode != "no-stream":
                m.wr(self.stream, struct.pack("<Q" if self.win else "<I", 42))
            if mode == "conn-reader":
                m.wq(self.conn + 16, 1)

        def visit(u, pc, s, name):
            obj = u.reg_read(self.args[0])
            if name == "borrow":
                ptr, n, line, col = struct.unpack("<QQII", m.rd(obj, 24))
                check(n < 128)
                self.panic = (m.rd(ptr, n).decode(), line, col)
                self.log("panic")
                raise Stopped()
            if name == "connection":
                check(
                    obj == self.conn + 24
                    and m.rq(self.conn + 16) == MAX
                    and m.rq(self.conn) == 2
                )
                check(m.rq(self.reg + 16) == 0)
            if name == "get_conn":
                check(obj == self.reg + 24 and m.rq(self.reg + 16) == 1)
            if name == "drop":
                check(m.rq(self.conn) == 1 and m.rq(self.conn + 16) == 0)
                check(
                    self.u32(self.stream) == 0xFFFFFFFF and m.rd(self.state, 1) == b"\0"
                )
            if name in ("drop", "disconnect"):
                check(obj == self.client)
            if name == "manager":
                check(obj == self.bot + 16)
            if name == "drop_bot":
                check(obj == self.row)
            if name == "drop_rx":
                check(obj == self.row + 8)
            self.log(name)

        def store(u, k, addr, size, v, label):
            check(
                size == {"state": 1, "stream": 8 if self.win else 4}.get(label, 8),
                (label, size),
            )
            if label in ("stream", "state"):
                check(
                    self.locked(
                        self.stream_arc if label == "stream" else self.state_arc
                    )
                )
            self.log(f"{label}={v}")

        self.observe(
            "stop disconnect get_conn connection get_bot drop manager drop_bot drop_rx borrow",
            visit,
        )
        for addr, label in (
            (self.bot, "strong"),
            (self.bot + 16, "borrow"),
            (self.reg, "registry"),
            (self.channel + 0x188, "rx"),
            (self.channel + 0x80, "closed"),
            (self.row + 8, "tag"),
            (self.client, "client"),
            (self.stream, "stream"),
            (self.state, "state"),
        ):
            self.store(addr, store, label)
        self.uc.ctl_flush_tb()
        self.phase = "stop"
        try:
            self.call("stop", self.backend)
        except Stopped:
            check(mode == "conn-reader" and self.panic)
            check(
                m.rq(self.client) == self.q and m.rq(self.bot) == 1 + (owner != "sole")
            )
            self.channel_state(True)
            return
        self.audit.append(("returned", None))
        check(m.rq(self.client) == 0 and self.u32(self.backend) == 2)
        if owner != "sole":
            check(m.rq(self.bot) == 1 and m.rq(self.bot + 8) == 2)
            check(m.rq(self.bot + 16) == int(owner == "reader"))
            self.channel_state(True)
            # Simulate release of the external Ref and last Rc, then run the real
            # dyn Any slow path with the vtable installed by the constructor.
            m.wq(self.bot + 16, 0)
            m.wq(self.bot, 0)
            self.call("slow", self.clone)
        self.channel_state(False)
        check(not getattr(self, "locks", {}))
        check(self.bot not in self.live and self.reg not in self.live)
        # Empty stop writes None again but does not call disconnect or any destructor.
        check(self.audit)
        n = len(self.audit)
        self.call("stop", self.backend)
        check([k for k, pc in self.audit[n:]] == ["stop", "client=0"])
        del self.audit[n:]

    def locked(self, arc):
        m = self.m
        if self.win:
            return m.rd(arc + 16, 1) == b"\1"
        return self.locks[m.rq(arc + 16)]

    def render(self):
        return " ".join(
            key + (f"@{pc:x}" if pc is not None else "") for key, pc in self.audit
        )

    def verify_stop(self, owner, mode, original, wire):
        self.stop(owner, mode)
        print(self.name, "stop", owner, mode, self.panic, self.render(), flush=True)
        names = [k for k, pc in self.audit]
        prefix = ["stop", "disconnect", "get_conn"]
        if mode == "conn-reader":
            check(self.panic == ("src/graphwar_game_client.rs", 118, 57))
            check(names == prefix + ["panic"] and not self.chunks)
            return
        check(not self.panic)
        held = owner != "sole"
        io = {
            "empty": [],
            "no-stream": [],
            "no-ack": ["close"],
            "success": ["send", "send", "close"],
            "failure": ["send", "close"],
        }[mode]
        expected = (
            prefix
            + ["connection"]
            + io
            + [
                "stream=-1" if self.win else "stream=4294967295",
                "state=0",
                "drop",
                "registry=0",
                f"strong={int(held)}",
            ]
        )
        dispose = ["manager", "drop_bot", "handle", "drop_rx", "rx=0", "closed=1"]
        returned = ["client=0", "returned"]
        expected += returned + dispose if held else dispose + returned
        check(names == expected, (owner, mode, names, expected))
        check(self.wire == (wire if mode == "success" else b""))
        check(self.chunks == [wire[:2], wire[2:]][: io.count("send")])
        if original:
            # Linux logs both its detach wrapper and pthread_detach. Keep
            # only the import boundary for a cross-OS handle comparison.
            rename = {"stop": "backend", "drop_bot": "bot"}
            keys = [
                rename.get(k, k)
                for k in names
                if k
                not in ("get_conn", "send", "close", "state=0", "drop_rx", "closed=1")
                and not k.startswith("stream=")
            ]
            check(keys == original[owner], (keys, original[owner]))


STOPS = tuple(
    (owner, mode)
    for owner in ("sole", "held", "reader")
    for mode in ("empty", "success", "failure")
) + (("sole", "no-ack"), ("sole", "no-stream"), ("sole", "conn-reader"))


def packet():
    records = [
        s
        for line in (ROOT / "fixtures/client_connection_truth.jsonl")
        .read_text()
        .splitlines()
        for s in json.loads(line)["steps"]
        if s["op"] == "disconnect" and s["id"] == 92 and s["writes"]
    ]
    wires = {bytes.fromhex(s["writes"]) for s in records}
    [wire] = wires
    check(len(wire) == 58 and wire[:2] == b"\x008")
    check(
        json.loads(wire[2:])
        == {"ConnectionRemoved": {"connection_id": 92, "reason": None}}
    )
    return wire


def read_logs(frame, stop):
    refs = {}
    exits = {}
    if frame:
        raw = frame.read_bytes()
        check(
            hashlib.sha256(raw).hexdigest()
            == "4c3c88a7238e375990bf94b6e62b325a33ad595776384c71647ae107dded84c3"
        )
        lines = raw.decode().splitlines()
        check(lines[0] == "Linux original " + SHA256)
        for i, line in enumerate(lines):
            if " original 0x518400 " in line:
                key, header = line.split(" original 0x518400 ")
                refs[key] = (header, lines[i + 1], ast.literal_eval(lines[i + 2]))
        check(len(refs) == 20)
        for suffix in ("reader", "pending"):
            check(refs.pop("replay-" + suffix) == refs["setup-" + suffix])
        check(set(refs) == {x.name for x in FRAMES[:-3]})
    if stop:
        raw = stop.read_bytes()
        check(
            hashlib.sha256(raw).hexdigest()
            == "ab0dfd5848840dc7d2c54a562e3fc23f9316575f78e410ca2b7da595c9928d64"
        )
        lines = raw.decode().splitlines()
        check(lines[0] == "Linux " + SHA256)
        for line in lines:
            if line.startswith("0x0 "):
                _, owner, mode, *events = line.split()
                check(mode == "0" and events[0] == "backend@5147f0")
                exits[owner] = [k.split("@")[0] for k in events if k != "detach@90c7f0"]
        check(set(exits) == {"sole", "held", "reader"})
    return refs, exits


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--trace", action="store_true")
    p.add_argument(
        "--frame-log", type=Path, help="pinned Linux frame log, including --trace"
    )
    p.add_argument("--stop-log", type=Path, help="pinned Linux stop log")
    p.add_argument("--platform", action="append", choices=SHAS)
    args = p.parse_args()
    check(__debug__, "assertions are required by upstream tools")
    refs, exits = read_logs(args.frame_log, args.stop_log)
    wire = packet()
    print(
        "Linux 2.0.60 saved comparisons",
        len(refs),
        "distinct frames and",
        len(exits),
        "direct stop traces",
    )
    print("Linux fixture ConnectionRemoved", wire.hex())
    for platform in args.platform or SHAS:
        print(platform, SHAS[platform])
        for i, case in enumerate(FRAMES):
            r = Run(platform)
            if i == 0:
                print(
                    platform,
                    "sites",
                    " ".join(f"{k}@{v - r.base:x}" for k, v in r.entries.items()),
                )
            r.verify_frame(case, refs.get(case.name), args.trace)
            del r
            gc.collect()
        for owner, mode in STOPS:
            r = Run(platform)
            r.verify_stop(owner, mode, exits, wire)
            del r
            gc.collect()
        print(
            platform, len(FRAMES), "frames and", len(STOPS), "direct stop cases passed"
        )


if __name__ == "__main__":
    main()
