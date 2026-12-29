#!/usr/bin/env python3
"""Observe pending-fire publication in two ARM64 game server threads under Unicorn.

Compare Android 2.0.60 with each supplied player library. Advance the guest
clock and supply two in-memory peers. No OS listener, control channel, native
thread or real device. Guest call and store hooks make assertions, not edits.
"""

import argparse
import gc
from hashlib import sha256
import json
from pathlib import Path
from struct import pack, unpack

from capstone import CS_ARCH_ARM64, CS_MODE_ARM, Cs
from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    UC_MEM_WRITE,
    arm64_const as a,
)

from crossarch_emu import MAGIC, STACK, STACK_SZ
from history_recording_pair import ArmRoom
from linux_oracle import LinuxOracle, _require as check
from player_machine import player_elf_machines, rustc_196
from server_connection_oracle import frame

HIGH = 1 << 63
MUT = (1 << 64) - 1
PC = a.UC_ARM64_REG_PC
LR = a.UC_ARM64_REG_X30
SP = a.UC_ARM64_REG_SP
ORDER = {"A": "cap ptr release len drop", "B": "len cap ptr release drop"}
SPAN = {"A": "str str ldr ldr str subs str", "B": "str sub subs str str str"}


def inspect_stores(order, stores, actual):
    """Constrain every instruction between the first write and the final Rc decrement."""
    check([name for name, pc in stores] == ORDER[order].split(), ("store order", order, stores))
    sites = dict(stores)
    check(sites["cap"] == sites["ptr"] and len(set(sites.values())) == 4, "pair store")
    check(
        [op for pc, size, op, args in actual] == SPAN[order].split(),
        ("unexpected publication span", actual),
    )
    check(
        {pc for pc, size, op, _ in actual if op == "str"} == set(sites.values()),
        "unexpected writes",
    )
    start = stores[0][1]
    check(
        all(size == 4 and pc == start + i * 4 for i, (pc, size, _, _) in enumerate(actual)),
        "discontinuous publication span",
    )


class Host(ArmRoom):
    def legacy_call(self, caller, name, count):
        matches = {p for p, n in self.names if n == name}
        size = min(p for p, _ in self.names if p > caller) - caller
        targets = [
            int(operand.removeprefix("#"), 0)
            for _, _, op, operand in self.disasm.disasm_lite(self.rd(caller, size), caller)
            if op == "bl"
        ]
        hits = [p for p in targets if p in matches]
        check(len(hits) == count and len(set(hits)) == 1, ("direct calls", name, hits))
        return hits[0]

    def __init__(self, path, mode, order):
        self.clock_reads = self.tick_count = 0
        super().__init__(path)
        self.order = order
        self.mode = mode
        self.sim = mode != "sequential"
        self.timeout = mode == "timeout"
        self.sync = 3605 if self.timeout else 7
        self.end = self.sync + 161
        self.first = (92, 96) if self.sim else (96,)
        self.next = (93, 95) if self.sim else (92,)
        self.trace, self.stages = [], []
        self.routes, self.events, self.acks = [], [], []
        self.net, self.accepts, self.calls, self.tags = [], [], [], []
        self.fds = [8, 9]
        self.rx = {fd: b"" for fd in self.fds}
        self.tx = {fd: bytearray() for fd in self.fds}
        self.stage = self.active_points = self.callback = None
        self.registrations, self.handlers = [], set()
        self.disasm = Cs(CS_ARCH_ARM64, CS_MODE_ARM)

        def symbol(ref, name):
            if not path:
                return ref
            (pc,) = {p for p, n in self.names if n == name}
            return pc

        def method(ref, owner, name):
            return self.pick(f"::Graphwar{owner}>::{name}") if path else ref

        self.thread = symbol(0x483574, "gw2_rebuild::graphwar_game_server::game_server_thread")
        self.new = method(0x482CC4, "GameServer", "new")
        self.sub = method(0x486BC8, "EventHandler", "subscribe_to_event")
        self.port_high = self.reference or rustc_196(path)
        if path and self.port_high and any(
            n == "gw2_rebuild::graphwar_server_connection_handler::GraphwarServerConnectionHandler<L>::new"
            for _, n in self.names
        ):
            # Old symbols omit the generic type. Resolve both calls to the
            # port sender and both bind attempts from their respective owners.
            self.port = self.legacy_call(self.thread, "std::sync::mpmc::Sender<T>::send", 2)
            connection = self.legacy_call(
                self.thread,
                "gw2_rebuild::graphwar_server_connection_handler::GraphwarServerConnectionHandler<L>::new",
                1,
            )
            self.bind = self.legacy_call(connection, "std::sys::net::connection::each_addr", 2)
            self.legacy_call(
                self.bind, "<std::sys::net::connection::socket::TcpListener>::bind::inner", 1
            )
        else:
            self.port = symbol(
                0x428264,
                "<std::sync::mpmc::Sender<core::result::Result<u16, alloc::string::String>>>::send",
            )
            self.bind = symbol(
                0x45CF6C,
                "std::sys::net::connection::each_addr::<&str, <std::sys::net::connection::socket::TcpListener>::bind::inner, std::sys::net::connection::socket::TcpListener>",
            )
        self.local = symbol(0x80B154, "<std::net::tcp::TcpListener>::local_addr")
        self.nonblock = symbol(0x80B674, "<std::net::tcp::TcpListener>::set_nonblocking")
        self.tick_site = method(0x40B6E0, "TickHandler", "tick")
        self.remote_site = method(
            0x3E3AD0, "RemoteEventHandler", "handle_client_remote_event::<std::net::tcp::TcpStream>"
        )
        self.push = method(0x3D7A40, "EventQueue", "add_event")
        self.state = method(0x4AE398, "GameStateManager", "set_state")
        self.query = method(0x49AA78, "TurnManager", "get_current_turn_soldiers")
        self.points = method(0x4ABAD4, "GameStateManager", "handle_function_points")
        self.function = {
            method(ref, "GameStateManager", s): s
            for s, ref in (
                ("start_game", 0x4A5B38),
                ("fire_functions", 0x4A7160),
                ("execute_results", 0x4A8558),
                ("queue_end_turn_trigger::{closure#0}", 0x4ABC00),
            )
        }
        # The handler calls its registered FnMut callbacks through one BLR.
        check(0 < self.sub - self.pump < 2048, "event handler bounds")
        ((self.dispatch, reg),) = [
            (pc, opnd)
            for pc, _, op, opnd in self.disasm.disasm_lite(
                self.rd(self.pump, self.sub - self.pump), self.pump
            )
            if op == "blr"
        ]
        check(reg in ("x8", "x9"))
        self.target = int(reg[1:])
        for pc in (
            self.sub,
            self.port,
            self.bind,
            self.local,
            self.nonblock,
            self.tick_site,
            self.remote_site,
            self.push,
            self.state,
            self.query,
            self.points,
            self.dispatch,
            self.dispatch + 4,
            *self.function,
        ):
            self.uc.hook_add(UC_HOOK_CODE, self.enter, begin=pc, end=pc)

    def x(self, i):
        return self.uc.reg_read(a.UC_ARM64_REG_X0 + i)

    def now(self):
        self.clock_reads += 1
        s, ns = divmod(self.clock_reads * 17_000_000, 1_000_000_000)
        self.uc.reg_write(a.UC_ARM64_REG_X1, ns)
        return 400 + s

    def play(self):
        srv = self.alloc(128)
        self.call(self.new, (0, 0, 0), sret=srv, max_steps=2000000)
        info, flag = self.rq(srv + 72), self.rq(srv + 80)
        check((self.sizes[info], self.sizes[flag]) == (96, 24), "room Arcs")
        # Model the owner and its worker clone. No control messages on a due tick.
        for p in (info, flag):
            check(self.rq(p) == 1)
            self.wq(p, 2)
        self.wr((STACK + STACK_SZ - 0x2000) & ~15, bytes(24))
        args = (0, 0, 0, 0, 0, 0, info, flag)
        if not self.reference:
            channels = self.alloc(72)
            self.wr(channels, pack("<8Q8x", *args))
            args = (channels,)
        self.call(self.thread, args, max_steps=280_000_000)
        return self.finish()

    def installed(self):
        check(
            not hasattr(self, "handler") and self.net == ["bind", "local", 7],
            "listener initialization",
        )
        check(self.rq(self.x(1)) == (HIGH if self.port_high else MUT))
        check(self.rd(self.x(1) + 8, 2) == pack("<H", 35469), "port")
        # Original moves the handler after registration. Players keep one receiver.
        if self.reference:
            self.handler = self.uc.reg_read(SP) + 0x70
        else:
            (self.handler,) = self.handlers
            check(self.handler == self.uc.reg_read(SP) + (0x30 if self.port_high else 0x40))
        self.queue = self.rq(self.handler)
        container = self.rq(self.handler + 56)
        check(
            self.rq(container + 48) == 20
            and self.rq(self.queue) == 21
            and self.rq(self.queue + 48) == 1
        )
        check(len(self.registrations) == 88 and self.tags == [30])
        regs = {
            self.rq(b + 16) + 24: self.rq(self.rq(b + 24) + 8)
            for b in LinuxOracle.buckets(self, container + 24, 32)
        }
        check(len(regs) == 20 and regs[self.g] == 304)
        (self.t,) = [
            p for p, b in regs.items() if b == 40 and self.sizes.get(self.rq(p + 24)) == 120
        ]
        self.mutex = self.rq(self.t + 24) + 16
        self.pending = self.g + 72
        check(self.ids() == () and self.rd(self.g + 284, 1) == b"\1")
        # The original resync callback enqueues four effects outside the
        # out-of-line add_event entry. Read the queue at the borrow boundary.
        check(self.rq(self.rq(self.queue + 32) + self.rq(self.queue + 40) * 72) == HIGH + 30)
        self.enqueues = [(0, 30)]
        self.prev_count = 1
        self.effect_releases = []
        self.bulk = []
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.queue_released, begin=self.queue + 16, end=self.queue + 23
        )
        for p, n in ((self.g - 24, 120), (self.t - 24, 24)):
            self.uc.hook_add(
                UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.memory, begin=p, end=p + n - 1
            )

    def queue_released(self, u, op, addr, width, value, _):
        if value != 0:
            return
        cap, p, i, n = unpack("<4Q", self.rd(self.queue + 24, 32))
        check(n <= cap and n + 1 >= self.prev_count, "queue bounds")
        if n > self.prev_count + 1:
            self.bulk.append((self.tick_count, self.callback, n - self.prev_count))
        for j in range(self.prev_count, n):
            item = p + (i + j) % cap * 72
            tag = self.rq(item) - HIGH
            check(0 <= tag <= 73, "bad enqueue tag")
            self.enqueues.append((self.tick_count, tag))
            if tag == 56:
                self.effect_releases.append((self.tick_count, self.callback, hex(u.reg_read(PC))))
        self.prev_count = n

    def supply(self):
        k = self.tick_count
        if k == 1:
            for fd in self.rx:
                self.rx[fd] = frame("NewConnectionRequest", major_version="2.0", minor_version="60")
        elif k in (2, 3):
            self.rx[k + 6] = frame("NewPlayerRequest", connection_id=k + 87)
        elif k == 4 and self.sim:
            self.rx[8] = frame("TurnModeChangeRequest")
        elif k == 5:
            self.rx[8] = frame("GameStartRequest")
        elif k == 7 or (self.sim and k == 6):
            player = 91 + 3 * (k - 6)
            payload = frame("FunctionUpdateRequest", player_id=player, function="10x")
            if not self.timeout:
                payload += frame("FunctionFireRequest", player_id=player)
            self.rx[k + 2] = payload
        elif k == self.sync + 1:
            for fd in self.rx:
                self.rx[fd] = frame("FunctionsCalculated")
        elif self.timeout and k % 50 == 0:
            for fd in self.rx:
                self.rx[fd] = frame("TickRequest")

    def _do_import(self, name):
        if (
            name == "free"
            and self.stage
            and "old" in self.stage
            and self.x(0) == self.stage["old"][1]
        ):
            check(
                self.rq(self.t - 8) == 1
                and self.rq(self.g - 8) == MUT
                and self.u32(self.mutex) == 0
            )
            check(self.rq(self.queue + 16) == 0 and not self.stores)
            self.trace.append("free")
        if name == "syscall" and self.x(0) == 278:  # getrandom
            n = self.x(2)
            check(n <= 128)
            if n:
                self.wr(self.x(1), bytes((i * 37 + 11) & 255 for i in range(n)))
            return n
        if name == "syscall" and self.x(0) == 242:  # accept4
            check(self.x(1) == 7 and self.u32(self.x(3)) >= 16)
            if self.fds:
                fd = self.fds.pop(0)
                self.accepts.append(fd)
                self.wr(
                    self.x(2),
                    pack("<H", 2) + pack(">H", 1177 + fd) + bytes([192, 0, 2, fd]) + bytes(8),
                )
                self.wr(self.x(3), pack("<I", 16))
                return fd
            self.wq(super()._do_import("__errno"), 11)
            return MUT
        if name in ("recv", "recvfrom"):
            fd = self.x(0)
            if not self.rx[fd]:
                self.wq(super()._do_import("__errno"), 11)
                return MUT
            payload = self.rx[fd][: self.x(2)]
            self.wr(self.x(1), payload)
            if not self.x(3) & 2:
                self.rx[fd] = self.rx[fd][len(payload) :]
            return len(payload)
        if name in ("send", "sendto", "write"):
            self.tx[self.x(0)].extend(self.rd(self.x(1), self.x(2)))
            return self.x(2)
        if name in ("setsockopt", "ioctl", "fcntl"):
            check(self.x(0) in (7, 8, 9))
            return 0
        return super()._do_import(name)

    def words(self):
        return unpack("<3Q", self.rd(self.pending, 24))

    def ids(self):
        cap, p, n = self.words()
        check(n <= cap <= 8, "unexpected pending header")
        return tuple(self.u32(p + i * 4) for i in range(n))

    def tail(self):
        cap, p, i, n = unpack("<4Q", self.rd(self.queue + 24, 32))
        check(0 < n <= cap and self.rq(self.queue + 16) == 0)
        a0 = p + (i + n - 1) % cap * 72
        check(
            self.rq(a0) == HIGH + 30 and self.rd(a0 + 8, 1)[0] == self.stage["phase"], "FIFO tail"
        )
        return n

    def enter(self, u, pc, size, _):
        k = self.tick_count
        if pc in (self.bind, self.local, self.nonblock, self.port):
            if pc == self.bind:
                check(self.x(1) == 6 and self.rd(self.x(0), 6) == b"[::]:0")
                self.net.append("bind")
                self.wr(self.x(8), pack("<IIQ", 0, 7, 0))
            elif pc == self.local:
                check(self.u32(self.x(0)) == 7)
                self.net.append("local")
                self.wr(self.x(8), pack("<H4xH24x", 0, 35469))
            elif pc == self.nonblock:
                self.net.append(self.u32(self.x(0)))
                u.reg_write(a.UC_ARM64_REG_X0, 0)
            else:
                self.installed()
                self.wq(self.x(8), HIGH + 1 if self.port_high else MUT - 1)
            u.reg_write(PC, u.reg_read(LR))
        elif pc == self.sub:
            self.handlers.add(self.x(0))
            self.registrations.append(self.rd(self.x(1), self.x(2)))
        elif pc == self.tick_site:
            check(not any(self.rx.values()) and self.u32(self.x(0) + 64) == k, "tick source")
            # Stop before incrementing the next tick. The worker does not unwind.
            if k == self.end:
                u.reg_write(PC, MAGIC)
                return
            self.tick_count += 1
            self.supply()
        elif pc == self.remote_site:
            self.calls.append((k, self.x(0), self.rq(self.x(1)) - HIGH))
        elif pc == self.push:
            tag = self.rq(self.x(1)) - HIGH
            self.tags.append(tag)
            if self.stage:
                check(
                    self.x(0) == self.queue + 24 and self.rq(self.queue + 16) == MUT and tag == 30
                )
                check(self.rd(self.x(1) + 8, 1)[0] == self.stage["phase"])
                self.trace.append("queue")
        elif pc == self.state:
            if k == 0:
                self.g = self.x(0)
                check(self.x(1) & 255 == 1)
            else:
                self.begin(self.x(1) & 255, u.reg_read(LR) - 4)
        elif pc in self.function:
            self.routes.append((k, self.function[pc]))
        elif pc == self.query and self.stage:
            check(
                self.x(0) == self.t
                and self.rq(self.t - 8) == 1
                and self.words() == self.stage["old"]
            )
            self.stage["queued"] = self.tail()
            self.trace.append("query")
        elif pc == self.dispatch:
            check(self.callback is None and not self.stage, "callback overlapped publication")
            tag = self.rq(self.x(1)) - HIGH
            self.callback = tag
            if tag == 30 and k >= 5:
                check(
                    self.rq(self.g - 8) == 0
                    and self.rq(self.t - 8) == 0
                    and self.rq(self.queue + 16) == 0
                )
                self.events.append(
                    (
                        k,
                        self.rd(self.x(1) + 8, 1)[0],
                        self.rd(self.g + 288, 1)[0],
                        self.ids(),
                        self.x(self.target),
                    )
                )
        elif pc == self.dispatch + 4:
            check(self.active_points is None)
            self.callback = None
        elif pc == self.points:
            check(self.callback == 37 and self.x(0) == self.g and self.rq(self.g - 8) == MUT)
            check(k == self.sync and self.rd(self.g + 288, 1) == b"\4")
            owner = self.u32(self.x(1) + 32)
            check(self.active_points is None and owner in self.ids(), "points owner")
            self.active_points = (owner, self.ids())
            self.access = []

    def begin(self, phase, site):
        index = len(self.stages)
        expected = [(5, 2), (self.sync, 4), (self.end, 2)]
        check(
            not self.stage and self.x(0) == self.g and expected[index] == (self.tick_count, phase)
        )
        check(
            self.rq(self.g - 8) == MUT and self.rq(self.g - 24) == 2 and self.rq(self.t - 8) == 0,
            "missing outer loan",
        )
        check(self.ids() == () and self.words()[0] == (4 if index else 0))
        check(
            self.u32(site) == 0x94000000 | (((self.state - site) // 4) & 0x3FFFFFF),
            "not a direct call",
        )
        self.trace = []
        self.stores = []
        self.stage = dict(
            tick=self.tick_count, site=hex(site), phase=phase, old=self.words(), loan=hex(self.loan)
        )
        if self.reference:
            check(site == (0x4A650C, 0x4A7D00, 0x4ABF9C)[index], "origin site")

    def memory(self, u, op, addr, width, value, _):
        pc = u.reg_read(PC)
        value &= MUT
        write = op == UC_MEM_WRITE
        if addr == self.g - 8 and write:
            if value == MUT:
                self.loan = pc
            if self.stage:
                check(value == 0 and self.rq(self.g - 8) == MUT, "state release")
                self.complete(pc)
            if self.active_points is not None:
                check(value == 0 and self.rq(self.g - 8) == MUT)
                check(self.access == [(16, False), (8, False), (16, True)], self.access)
                owner, prior = self.active_points
                check(self.ids() == tuple(i for i in prior if i != owner))
                self.acks.append((owner, prior, self.ids()))
                self.active_points = None
            return
        if self.pending <= addr < self.pending + 24:
            check(self.callback != 30, "pending header accessed during GameStateInfo callback")
            if self.active_points is not None:
                check(self.rq(self.g - 8) == MUT)
                if not self.access:
                    check(pc == getattr(self, "reader", pc))
                    self.reader = pc
                self.access.append((addr - self.pending, write))
        m = self.stage
        if not m:
            return
        check(self.rq(self.g - 8) == MUT and self.rq(self.g - 24) == 2)
        if "done" in m:
            return
        if self.pending <= addr < self.pending + 24:
            if not write:
                check(not self.stores, "pending header read in publication span")
                return
            check(self.u32(self.mutex) == 0 and self.tail() == m["queued"])
            check(width in (8, 16) and (addr - self.pending) % 8 == 0)
            for j in range(0, width, 8):
                self.stores.append((("cap", "ptr", "len")[(addr - self.pending + j) // 8], pc))
        if not write:
            return
        if addr == self.t - 8:
            if value == 1:
                check(self.rq(addr) == 0)
                self.trace.append("borrow")
            else:
                check(value == 0 and self.rq(addr) == 1 and self.u32(self.mutex) == 0)
                # Observe raw header words only. Do not form a slice at this point.
                self.middle = self.words()
                self.stores.append(("release", pc))
        elif addr == self.t - 24:
            if value == self.rq(addr) + 1:
                check(value == (3 if self.timeout or m["phase"] == 2 else 2), "turn Rc peak")
                m["peak"] = value
                self.trace.append("strong")
            else:
                check(self.rq(addr) == m["peak"] == value + 1 and self.rq(self.t - 8) == 0)
                self.stores.append(("drop", pc))
                self.commit()

    def commit(self):
        m = self.stage
        start, end = self.stores[0][1], self.stores[-1][1] + 4
        check(0 < end - start <= 32)
        inspect_stores(
            self.order,
            self.stores,
            list(self.disasm.disasm_lite(self.rd(start, end - start), start)),
        )
        expected = ["queue", "strong", "borrow", "query"] + (["free"] if m["old"][0] else [])
        check(self.trace == expected, ("publication phases", self.trace))
        check(self.tail() == m["queued"])
        final = self.words()
        check(final[0] == 4 and self.ids() == (self.next if len(self.stages) == 2 else self.first))
        check(self.middle == (final if self.order == "B" else final[:2] + m["old"][2:]))
        m.update(
            done=self.ids(), during=self.middle[2], stores=[hex(pc) for name, pc in self.stores]
        )
        del m["old"]

    def complete(self, pc):
        check(
            self.stage["done"] == self.ids()
            and self.rq(self.t - 8) == 0
            and self.rq(self.t - 24) == 1
        )
        self.stage["release"] = hex(pc)
        self.stages.append(self.stage)
        self.stage = None

    def finish(self):
        check(
            self.accepts == [8, 9] and self.tick_count == self.end and self.rq(self.queue + 48) == 0
        )
        check(
            not self.stage
            and self.callback is None
            and self.active_points is None
            and len(self.stages) == 3
        )
        check(
            self.rq(self.g - 8) == self.rq(self.t - 8) == 0
            and self.rq(self.g - 24) == self.rq(self.t - 24) == 1
        )
        check(
            self.routes
            == [
                (5, "start_game"),
                (self.sync, "fire_functions"),
                (self.sync + 1, "execute_results"),
                (self.end, "queue_end_turn_trigger::{closure#0}"),
            ],
            self.routes,
        )
        check(
            self.acks
            == [(owner, self.first[i:], self.first[i + 1 :]) for i, owner in enumerate(self.first)],
            self.acks,
        )
        expected = [
            (5, 2, 2, self.first),
            (self.sync, 3, 4, self.first),
            (self.sync, 4, 4, ()),
            (self.sync + 1, 5, 5, ()),
            (self.end, 2, 2, self.next),
        ]
        check(
            [e[:4] for e in self.events] == [row for row in expected for _ in range(2)], self.events
        )
        targets = {e[4] for e in self.events}
        check(
            len(targets) == 2
            and all({a[4], b[4]} == targets for a, b in zip(self.events[::2], self.events[1::2]))
        )
        check(self.tags.count(37) == len(self.first) and self.tags.count(38) == 1)
        check(self.tags.count(33) == len(self.first))
        check(
            [t for k, conn, t in self.calls if t != 1]
            == [4, 4, 8, 8]
            + [20] * self.sim
            + [31]
            + ([34] + [32] * (not self.timeout)) * len(self.first)
            + [38, 38],
            self.calls,
        )
        check(all(self.tx.values()))
        check(self.bulk == [(5, 0, 13)], ("batched setup", self.bulk))
        expected_tags = [t for k, t in self.enqueues if not (self.reference and k == 5 and t == 56)]
        check(self.tags == expected_tags, "queue method vs released queue")
        check(
            [(k, active) for k, active, pc in self.effect_releases]
            == [(2, 0)] * 2 + [(3, 0)] * 2 + [(5, 5)] * 4,
            "effect origin",
        )
        reports = {fd: downlink(raw, self.first) for fd, raw in self.tx.items()}
        print(
            json.dumps(
                dict(
                    order=self.order,
                    case=self.mode,
                    sha256=sha256(self.data).hexdigest(),
                    stages=self.stages,
                    points=self.acks,
                    reader=hex(self.reader),
                    queued=len(self.enqueues),
                    calls=len(self.calls),
                    entries=len(self.tags),
                    resync=self.effect_releases[-1][2],
                    subscribers=sorted(map(hex, targets)),
                    wire=reports,
                )
            )
        )
        return self.tx, self.enqueues, self.calls


def downlink(raw, first):
    i, n = 0, 0
    points, states = [], []
    while i < len(raw):
        z = int.from_bytes(raw[i : i + 2], "big")
        i += 2
        check(0 < z <= len(raw) - i, "partial frame")
        evt = json.loads(raw[i : i + z])
        check(len(evt) == 1)
        if "GameStateInfo" in evt:
            states.append(evt["GameStateInfo"]["game_state"])
        if "FunctionPoints" in evt:
            points.append(evt["FunctionPoints"]["owner_id"])
        i += z
        n += 1
    wait = "WaitingForFunctions"
    check(
        states[-5:]
        == [wait, "CalculatingResults", "SynchronizingResults", "ExecutingResults", wait],
        states,
    )
    check(tuple(points) == first, "downlink points")
    return n, len(raw), sha256(raw).hexdigest()


def negatives(players, length_first):
    """Perturb only the expected order or a private copy of an observation."""
    from unittest import TestCase

    tc = TestCase()
    for path in [None, *players]:
        wrong = "A" if path in length_first else "B"
        with tc.assertRaisesRegex(AssertionError, "store order"):
            Host(path, "simultaneous", wrong).play()
        gc.collect()
    host = Host(None, "simultaneous", "A")
    host.play()
    rows = host.stores
    start, stop = rows[0][1], rows[-1][1] + 4
    span = list(host.disasm.disasm_lite(host.rd(start, stop - start), start))
    inspect_stores("A", rows, span)
    split = list(rows)
    split[1] = ("ptr", start + 4)
    with tc.assertRaisesRegex(AssertionError, "pair store"):
        inspect_stores("A", split, span)
    span[3] = (start + 12, 4, "bl", "<test>")
    with tc.assertRaisesRegex(AssertionError, "publication span"):
        inspect_stores("A", rows, span)
    with tc.assertRaisesRegex(AssertionError, "partial frame"):
        downlink(host.tx[8][:-1], host.first)
    host.enqueues.remove((5, 30))
    with tc.assertRaisesRegex(AssertionError, "queue method vs released queue"):
        host.finish()
    print("rejected wrong orders, split pair, call, truncated frame and missing enqueue")


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--negative", action="store_true")
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--length-first-arm", type=Path, action="append", default=[])
    p.add_argument("--player", type=Path, action="append", default=[])
    args = p.parse_args()
    check(__debug__, "requires assertions")
    players = player_elf_machines(args.player, args.length_first_arm)
    if not players or set(players.values()) != {183}:
        p.error("requires Android ARM64 players")
    for mode in ("simultaneous", "sequential", "timeout"):
        expected = Host(None, mode, "A").play()
        for path in players:
            order = "B" if path in args.length_first_arm else "A"
            actual = Host(path, mode, order).play()
            check(actual == expected, ("wire, released queue or dispatch", mode))
            print(mode, "two endpoint streams, enqueue tags and request calls match")
            gc.collect()
    if args.negative:
        negatives(players, args.length_first_arm)


if __name__ == "__main__":
    main()
