#!/usr/bin/env python3
"""Compare the two Linux rooms and four clients in separate Unicorn guests.

Give each guest one thread-local hash stream. Use the two clients' own
uplinks, including FunctionsCalculated, inside their respective rooms.
Simulate listener setup, file descriptors, successful client connection
before the handshake, and the order in which guest event pumps run.
No host sockets, threads, scene, video, or persistent state.
"""

import argparse
import gc
from hashlib import sha256
import ipaddress
import json
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from client_connection_oracle import assigned_id
from eval_oracle import linux_math_symbol
from game_client_oracle import ALLOCATION, HIGH
from level_generator_oracle import Oracle
from linux_oracle import LinuxOracle, _require as check
from manager_sync_oracle import words
from player_client_machine import PLAYER_CLIENT_CTOR, PlayerRoom
from player_machine import Machine, TCP_HANDLER, DI, SI, DX, CX, SP, IP, XMM0, R8, rustc_196
from result_authority import (
    Room,
    check_batch,
    check_settlement,
    check_strokes,
    check_uplink,
    LENGTHS,
    Observations,
    Peer,
    Watch,
    grid,
    get,
    request,
    frames,
    play,
    LEADER,
    GUEST,
    CLIENTS,
    V6,
    FD,
)
from server_connection_oracle import LISTENER, PORT

TCP = "std::net::tcp::TcpStream"
ORIGINAL_HASH = (0x3E6260, 0x47B5B0, 0x45E360)
# The earlier probe seeded some RandomState accessors separately. Compare
# actual Tick table keys, and explicitly test the original labels below.
PEER_KEYS = {77: 75, 12345: 12343}


def unified(vm, second=None, *, first=4):
    for fn in ORIGINAL_HASH:
        del vm.hook_funcs[fn]
    if second is not None:
        del vm.hook_funcs[0x94ECD0]

        def entropy(u):
            u.reg_write(DX, second)
            return first

        vm.hook_funcs[vm.rq(0x9BA798)] = entropy
    tls = vm.alloc(65536)

    def resolve(u):
        off = vm.rq(u.reg_read(DI) + 8)
        check(off < 65536, "ELF TLS offset")
        return tls + off

    vm.hook(0x94ECD0, resolve)


class OriginalRoom(Room):
    def __init__(self, second, *, first=4):
        self.first, self.second = first, second
        super().__init__()

    def start_thread(self):
        unified(self, self.second, first=self.first)
        super().start_thread()


class OriginalPeer(Peer):
    def invoke(self, addr, *args, **kwargs):
        if addr == 0x517690:
            unified(self)
            return self.invoke_sparse(addr, *args)
        return super().invoke(addr, *args, **kwargs)


def subscriber_maps(m):
    buckets = LinuxOracle.buckets
    rows = {}
    for entry in buckets(m, m.handler + 8, 56):
        tag = m.rq(entry)
        check(tag not in rows)
        rows[tag] = (
            (m.rq(entry + 40), m.rq(entry + 48)),
            [m.u32(slot) for slot in buckets(m, entry + 8, 24)],
        )
    return rows


class Guest(PlayerRoom):
    def io(self):
        self.errno = self.alloc(4)
        self.wr(self.errno, words(11))  # EAGAIN
        self.bufs, self.writes = {}, {}
        self.incoming = []
        self.libm1 = {
            n: linux_math_symbol(self.libm, n) for n in ("log", "exp", "sin", "cos")
        }

    def host(self, u, name):
        if name == "__errno_location":
            return self.errno
        if name in ("recv", "send"):
            fd, addr, n, flags = (u.reg_read(r) for r in (DI, SI, DX, CX))
            check(n > 0)
            if self.is_server:
                check(fd in CLIENTS)
            else:
                check(fd == FD and self.u32(self.stream + 16) == 1)
            if name == "recv":
                check(flags in (0, 2))
                if not self.bufs.get(fd):
                    return -1
                chunk = self.bufs[fd][: n if flags else min(n, 9)]
                if not flags:
                    self.bufs[fd] = self.bufs[fd][len(chunk) :]
                self.wr(addr, chunk)
                return len(chunk)
            # Exercise write_all on partial sends, as in server_connection_oracle.
            n = min(n, 17)
            self.writes[fd] = self.writes.get(fd, b"") + self.rd(addr, n)
            return n
        if name == "sincos":
            return Oracle.sincos(self, u)
        if name in ("log", "exp", "sin", "cos"):
            result = self.libm1[name](self.xmm_get(0))
            u.reg_write(XMM0, struct.unpack("<Q", struct.pack("<d", result))[0])
            return None
        return super().host(u, name)

    def xmm_get(self, i):
        check(i == 0)
        bits = self.uc.reg_read(XMM0) & ((1 << 64) - 1)
        return struct.unpack("<d", struct.pack("<Q", bits))[0]

    def mask(self):
        arc = self.rq(self.managers[12] + 24)
        check(self.rq(arc + 40) == 600_000 and self.u32(arc + 16) == 0)
        return self.rd(self.rq(arc + 32), 600_000)

    def drain(self, packets):
        self.prepare_wire(packets)
        return self.dispatch_wire()

    def prepare_wire(self, packets):
        # Clear the previous sample before advancing either guest. A tick can
        # itself receive, send or dispatch before the explicit event pump.
        self.writes.clear()
        self.incoming.clear()
        self.delivered.clear()
        self.bufs.update(packets)

    def dispatch_wire(self):
        self.invoke(self.pump, self.handler)
        check(not any(self.bufs.values()))
        check(self.rq(self.queue + 48) == self.rq(self.queue + 72) == 0)
        return [json.loads(self.serialize(e)) for e in self.delivered]


class BuiltPeer(Guest):
    is_server = False

    def invoke(self, addr, *args):
        if not hasattr(self, "modules"):
            # Same unspecified IPv4:0 as the reference client. No bot is requested.
            check(addr == self.pick(PLAYER_CLIENT_CTOR))
            self.wr(args[1], bytes(32))
        return super().invoke(addr, *args)

    def __init__(self, path, seed):
        super().__init__(path, seed)
        self.io()
        self.conn = self.registered_module(TCP_HANDLER, self.client)
        self.stream = self.rq(self.conn + 48)
        state = self.rq(self.conn + 72)
        self.next_tick = self.pick("::GraphwarGameClient>::tick")
        self.decode = self.pick("::GraphwarEvent>::deserialize")
        self.step_wire(b"", None)
        check(
            self.u32(self.stream + 24) == 0xFFFFFFFF and self.rd(state + 21, 1) == b"\0"
        )
        # End of a successful connection worker. The queued handshake and all
        # subsequent frame processing run in the guest.
        self.wr(self.stream + 24, words(FD))
        self.wr(state + 21, b"\2")
        self.step_wire(b"", None)
        check(self.u32(self.tick + 64) == 2 and self.rd(self.gsm + 284, 1) == b"\0")
        check(self.rd(self.conn + 104, 1) == b"\1")

    def step_wire(self, data, local):
        self.prepare_wire({FD: data})
        self.invoke(self.next_tick, self.client)
        if local:
            raw = json.dumps(local, separators=(",", ":")).encode()
            p, event = self.alloc(len(raw)), self.alloc(72)
            self.wr(p, raw)
            self.invoke(self.decode, event, p, len(raw))
            check(
                self.rq(event) < HIGH + 74
                and json.loads(self.serialize(self.rd(event, 72))) == local
            )
            self.invoke(self.qadd, self.queue + ALLOCATION, event)
        events = self.dispatch_wire()
        check(
            self.u32(self.stream + 16)
            == self.rq(self.conn - 8)
            == self.rq(self.gsm - 8)
            == 0
        )
        connected, ident = assigned_id(self)
        return dict(
            events=events,
            remote=[json.loads(self.serialize(e)) for e in self.incoming],
            tick=self.u32(self.tick + 64),
            connected=connected,
            id=ident,
            game=self.rd(self.gsm + 288, 1)[0],
            writes=self.writes.get(FD, b"").hex(),
        )


class Park(Exception):
    pass


def port_payload_register(m, send):
    """Identify Sender::send's ABI from its first use of RSI or an alias."""
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    for ins in cs.disasm(m.rd(send, 64), send):
        if ins.mnemonic.startswith(("j", "ret", "call")):
            break
        reads, writes = ins.regs_access()
        if not any(ins.reg_name(r) in ("rsi", "esi", "si", "sil") for r in reads + writes):
            continue
        if ins.mnemonic == "mov" and ins.op_str.endswith(", qword ptr [rsi]"):
            return DX  # &Sender, &Result
        if ins.mnemonic == "test" and ins.op_str == "rsi, rsi":
            return CX  # Sender tag, channel pointer, &Result
        break
    raise ValueError(("unrecognized port sender ABI", hex(send)))


class BuiltRoom(Guest):
    first_subscription = 1
    is_server = True
    waiting = Room.waiting

    def __init__(self, path, second, *, first=4):
        self.seed, self.second = first, second
        Machine.__init__(self, path)
        self.io()
        self.delivered = []
        self.ident = self.pick("::GraphwarIdMaker>::get_unique_id::CURRENT_ID")
        if self.first_subscription != 1:
            check(self.u32(self.ident) == 1)
            self.wr(self.ident, words(self.first_subscription))
        self.qadd = self.pick("::GraphwarEventQueue>::add_event")
        self.pump = self.pick("::GraphwarEventHandler>::process_events")
        self.encode = self.pick("::GraphwarEvent>::serialize")
        for name, cb in (
            (self.bind_name(), self.bind),
            ("<std::net::tcp::TcpListener>::local_addr", self.local),
            ("<std::net::tcp::TcpListener>::set_nonblocking", self.nonblock),
        ):
            pc = self.one(name)
            self.hooks[pc] = cb
            self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=pc, end=pc)
        check(
            self.one(f"<{TCP}>::set_nonblocking")
            == self.one("<std::net::tcp::TcpListener>::set_nonblocking"),
            "std shared nonblocking",
        )
        prior = (
            "::GameServerData>::subscribe_room_info_for::<std::net::tcp::TcpListener>"
        )
        self.inline_registration = not any(
            n.endswith((prior, "::GameServerData::subscribe_room_info_for"))
            for _, n in self.symbols
        )
        if self.inline_registration:
            sub = self.pick("::GraphwarEventHandler>::subscribe_to_event")
            self.publisher = self.room_update()
            self.registered_rooms = []
        else:
            sub = self.pick(prior)
        self.uc.hook_add(UC_HOOK_CODE, self.subscribe, begin=sub, end=sub)
        send = self.one(
            "<std::sync::mpmc::Sender<core::result::Result<u16, alloc::string::String>>>::send"
        )
        # The sender carries Result<u16, String>. Inspect the active payload
        # against the compiler-specific Ok niche before copying server state.
        self.port_ok = HIGH if rustc_196(path) else (1 << 64) - 1
        self.port_payload = port_payload_register(self, send)
        self.uc.hook_add(UC_HOOK_CODE, self.ready, begin=send, end=send)
        # Stop before the first port write. Give the mock list sender a unique
        # pointer so a scalarized receiver cannot match an empty channel slot.
        channels, room, state = self.alloc(72), self.alloc(360), self.alloc(64)
        for p in (room, state):
            self.wr(p, struct.pack("<QQ", 2, 1))
        self.channels = channels
        self.port_sender = (1, self.alloc(16))
        self.wr(channels, struct.pack("<QQ", *self.port_sender))
        self.wr(channels + 48, struct.pack("<QQHHB", room, state, 1, PORT, 0))
        try:
            self.invoke(
                self.pick("::graphwar_game_server::game_server_thread"), channels
            )
        except Park:
            pass
        else:
            raise AssertionError("missed room setup boundary")
        self.handler = self.server + 32
        self.queue = self.rq(self.handler)
        self.modules = self.server + 88
        check(self.rq(self.queue) == 21 and self.u32(self.ident) == self.first_subscription + 88)
        check(self.rq(self.rq(self.modules) + 48) == 20)
        check(struct.unpack("<3Q", self.rd(self.rq(self.modules), 24)) == (10, 17, 0))
        self.managers = {
            i: self.manager(n)
            for i, n in (
                (1, "tick_handler"),
                (7, "game_state_manager"),
                (12, "obstacle_manager"),
            )
        }
        self.tick, self.gsm = self.managers[1], self.managers[7]
        self.base = self.registered_module(
            "gw2_rebuild::graphwar_server_connection_handler::GraphwarServerConnectionHandler"
        )
        check(
            self.rq(self.base + 104) == self.queue
            and self.rq(self.base + 112) == self.rq(self.modules)
        )
        check(struct.unpack("<IHB", self.rd(self.base + 120, 7)) == (LISTENER, PORT, 0))
        check(self.rd(self.gsm + 284, 1) == b"\1")
        self.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.dequeue, begin=self.queue + 48, end=self.queue + 48
        )
        self.uc.ctl_flush_tb()
        check(self.drain({}) == [{"GameStateInfo": {"game_state": "Setup"}}])

    def subscribe(self, u, *_):
        if not self.inline_registration:
            self.src = u.reg_read(SI)
            return
        vt = u.reg_read(R8)
        if self.rq(vt + 32) != self.publisher:
            return
        owner = u.reg_read(DI) - 32
        callback = u.reg_read(CX)
        check(self.rq(vt + 8) == 24 and self.rq(vt + 16) == 8, "room closure size")
        check(
            self.rd(callback, 24)
            == self.rd(owner + 88, 8)
            + self.rd(owner + 104, 8)
            + self.rd(owner + 96, 8),
            "room closure handles",
        )
        name = self.rd(u.reg_read(SI), u.reg_read(DX))
        self.registered_rooms.append((owner, callback, name))
        self.src = owner

    def ready(self, u, *_):
        check(struct.unpack("<QQ", self.rd(self.channels, 16)) == self.port_sender)
        if self.port_payload == DX:
            check(u.reg_read(SI) == self.channels)
        else:
            check((u.reg_read(SI), u.reg_read(DX)) == self.port_sender)
        payload = u.reg_read(self.port_payload)
        actual = struct.unpack("<QH", self.rd(payload, 10))
        check(
            actual == (self.port_ok, PORT), ("port payload", actual, self.port_ok, PORT)
        )
        if self.inline_registration:
            from room_registration_history import EVENTS

            check(
                tuple(n.decode() for _, _, n in self.registered_rooms) == EVENTS,
                "room subscriptions",
            )
            check(
                {p for p, _, _ in self.registered_rooms} == {self.src}
                and len({cb for _, cb, _ in self.registered_rooms}) == 9,
                "room callback ownership",
            )
        self.server = self.alloc(120)
        self.wr(self.server, self.rd(self.src, 120))
        raise Park

    def bind(self, u):
        check(self.rd(u.reg_read(SI), u.reg_read(DX)) == f"[::]:{PORT}".encode())
        self.wr(u.reg_read(DI), words(0, LISTENER))
        return u.reg_read(DI)

    def nonblock(self, u):
        check(u.reg_read(SI) & 1 and self.u32(u.reg_read(DI)) in (LISTENER, *CLIENTS))
        return 0

    def local(self, u):
        check(self.u32(u.reg_read(SI)) == LISTENER)
        self.wr(u.reg_read(DI), struct.pack("<HIH", 0, 0, PORT))
        return u.reg_read(DI)

    def host(self, u, name):
        if name == "getrandom" and u.reg_read(SI) == 16:
            self.wr(u.reg_read(DI), struct.pack("<QQ", self.seed, self.second))
            return 16
        if name == "accept4":
            check(u.reg_read(DI) == LISTENER)
            if not self.accepted:
                return -1
            fd, ip = self.accepted.pop(0)
            port = (1000 + fd).to_bytes(2, "big")
            addr = ipaddress.ip_address(ip)
            if addr.version == 6:
                data = struct.pack("<H2sI16sI", 10, port, 0, addr.packed, 0)
            else:
                data = struct.pack("<H2s4s8s", 2, port, addr.packed, b"")
            check(self.u32(u.reg_read(DX)) >= len(data))
            self.wr(u.reg_read(SI), data)
            self.wr(u.reg_read(DX), words(len(data)))
            return fd
        return super().host(u, name)

    def step_wire(self, now, accept, uplink):
        self.prepare_wire(uplink)
        self.accepted = list(accept)
        self.wr(self.tick + 64, words(now))
        self.invoke(self.qadd, self.queue + ALLOCATION, self.event(0, words(now)))
        events = self.dispatch_wire()
        check(not self.accepted)
        return events


def return_sites(m, entry):
    # Optimized builds move and sometimes duplicate a method's epilogue.
    # Match observed returns to their live stack frame in Observations.leave.
    end = min(pc for pc, _ in m.symbols if pc > entry)
    insns = Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(m.rd(entry, end - entry), entry)
    sites = [pc for pc, _, op, _ in insns if op == "ret"]
    check(sites, ("no return", hex(entry)))
    return sites


class BuiltWatch(Observations):
    def __init__(self, m):
        super().__init__(m, m.managers[12], m.mask)
        sites = {
            "::GraphwarGameStateManager>::fire_functions": "fire",
            "::GraphwarShotCalculator>::calculate_shot_results": "solve",
            "::GraphwarShotCalculator>::calculate_function": "sample",
            "::GraphwarFunctionManager>::set_function_points": "store",
            "::GraphwarGameStateManager>::handle_function_points": "points",
            "::GraphwarGameStateManager>::execute_results": "execute",
            "::GraphwarObstacleManager>::queue_destroy_obstacle": "schedule",
            "::GraphwarObstacleManager>::destroy_obstacle": "dig",
            "::GraphwarObstacleManager>::handle_tick_event": "tick",
        }
        if m.is_server:
            sites[
                f"::GraphwarRemoteEventHandler>::handle_client_remote_event::<{TCP}>"
            ] = "up"
        else:
            sites[f"::GraphwarClientConnectionHandler<{TCP}>>::tick"] = "tcp"
            sites["::GraphwarRemoteEventHandler>::handle_server_remote_event"] = "down"
        for suffix, what in sites.items():
            pc = m.pick(suffix)
            m.uc.hook_add(UC_HOOK_CODE, self.observe, user_data=what, begin=pc, end=pc)
            if what in ("points", "up", "dig", "execute"):
                for ret in return_sites(m, pc):
                    m.uc.hook_add(
                        UC_HOOK_CODE, self.on_return, user_data=what, begin=ret, end=ret
                    )
        # emit may inline add_event. Read committed slots at the end of
        # each mutable queue borrow, after both length and data are written.
        self.before = None
        word = m.queue + 16
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.commit, begin=word, end=word)
        m.uc.ctl_flush_tb()

    def commit(self, u, kind, addr, width, value, _):
        m = self.m
        check(width == 8)
        if value in (-1, (1 << 64) - 1):
            check(self.before is None and m.rq(addr) == 0)
            self.before = m.rq(m.queue + 48)
        elif self.before is not None:
            check(value == 0 and m.rq(addr) == (1 << 64) - 1)
            cap, base, head, size = struct.unpack("<4Q", m.rd(m.queue + 24, 32))
            check(size <= cap and head < cap)
            for i in range(self.before, size):
                p = base + ((head + i) % cap) * 72
                tag = m.rq(p) - HIGH
                if tag in LENGTHS:
                    self.publish(m.u32(m.tick + 64), tag, u.reg_read(IP), p)
            self.before = None

    def on_return(self, u, pc, sz, what):
        self.leave(u, self.m.u32(self.m.tick + 64), what)

    def observe(self, u, pc, sz, what):
        m = self.m
        tick = m.u32(m.tick + 64)
        a, b = (u.reg_read(r) for r in (DI, SI))
        ret = m.rq(u.reg_read(SP))
        if what == "up":
            self.enter(u, tick, what)
            m.incoming.append([a, m.rq(b) - HIGH])
        elif what == "down":
            check(m.u32(m.stream + 16) == 1 and m.rq(m.conn - 8) == (1 << 64) - 1)
            check(b == m.conn + 56 and u.reg_read(DX) == m.conn + 64)
            m.incoming.append(m.rd(a, 72))
            if m.rq(a) == HIGH + 41:
                self.pending.append((tick, m.rq(m.managers[12] + 56)))
        elif what in ("tick", "tcp"):
            self.ticks.setdefault(tick, []).append(what)
        else:
            if what in ("points", "execute", "dig"):
                self.enter(u, tick, what)
            self.calls.append((tick, what, ret))

    def verify(self, ref, due, trace):
        def actions(log):
            return [(tick, name) for tick, name, ret in log]

        check(self.before is None and not self.active)
        check(
            self.confirmations == ref.confirmations,
            (self.confirmations, ref.confirmations),
        )
        check(self.strokes == ref.strokes, "crater write sequence differs")
        check(actions(ref.calls) == actions(self.calls), (ref.calls, self.calls))
        check(actions(ref.queued) == actions(self.queued), (ref.queued, self.queued))
        check(ref.events == self.events, (ref.events, self.events))
        check(ref.pending == self.pending, (ref.pending, self.pending))
        check(
            {k: [e for e in v if e != "skip"] for k, v in ref.ticks.items()}
            == self.ticks
        )
        if trace:
            if self.confirmations:
                print(
                    "38 and execution (tick, connection, boundary, waiting, state)",
                    self.confirmations,
                )
            print(
                "calls",
                [(t, v, hex(p)) for t, v, p in self.calls],
                "queued (release PC)",
                [(t, v, hex(p)) for t, v, p in self.queued],
            )
            hashes = [sha256(b).hexdigest()[:16] for b in self.strokes]
            print(
                "dig masks (entry, ret) SHA-256 prefixes",
                list(zip(hashes[::2], hashes[1::2], strict=True)),
            )
        return (self.ticks[due], self.pending, len(self.events[41]))


class Link:
    def __init__(self, path, label):
        self.label = label
        self.key = PEER_KEYS[label]
        self.ref = OriginalPeer(self.key)
        self.built = BuiltPeer(path, self.key)
        self.r = Watch(self.ref)
        self.b = BuiltWatch(self.built)
        check(self.ref.writes == self.built.writes and FD in self.ref.writes)
        check(subscriber_maps(self.ref) == subscriber_maps(self.built))
        self.mapping = subscriber_maps(self.ref)[0]
        check(self.mapping[0] == (self.key + 4, 45678))
        check(sum(len(v) for k, v in subscriber_maps(self.ref).values()) == 69)
        for m, obstacle in (
            (self.ref, self.ref.registry[11][3] + ALLOCATION),
            (self.built, self.built.managers[12]),
        ):
            rows = {
                m.u32(row): m.rq(m.rq(row + 8)) + ALLOCATION
                for entry in LinuxOracle.buckets(m, m.handler + 8, 56)
                if m.rq(entry) == 0
                for row in LinuxOracle.buckets(m, entry + 8, 24)
            }
            check(rows[3] == m.conn and rows[51] == obstacle, "tick subscribers")
        self.uplink = (self.ref.writes[FD], self.built.writes[FD])
        check_uplink(self.uplink[0], 0)

    def pump(self, packets, local):
        a = self.ref.step(data=packets[0], local=local)
        b = self.built.step_wire(packets[1], local)
        check(not a["closed"] and not a["pending"] and a["socket"])
        for field, value in b.items():
            check(a[field] == value, (field, a[field], value))
        self.uplink = (bytes.fromhex(a["writes"]), self.built.writes.get(FD, b""))
        return a["game"]


def compare(path, label, leaders, delayed, second, trace):
    ref, built = OriginalRoom(second), BuiltRoom(path, second)
    check(subscriber_maps(ref) == subscriber_maps(built))
    check(sum(len(v) for k, v in subscriber_maps(ref).values()) == 88)
    rw, bw = Watch(ref), BuiltWatch(built)
    links = {fd: Link(path, seed) for fd, seed in zip(CLIENTS, leaders, strict=True)}
    execute = 11 if delayed else 9
    due = execute + (77 if second == 78901 else 129)
    owner, player = LEADER, None
    held, packets, snapshots = {}, [], []
    waiting, acks = [], []
    counts = [0, 0, 0, 0]
    for now in range(1, due + 2):
        if delayed and now == 9:
            held["ack"] = links[GUEST].uplink
            links[GUEST].uplink = (b"", b"")
        if delayed and now == 11:
            check(not any(links[GUEST].uplink))
            links[GUEST].uplink = held.pop("ack")
        accept = [(LEADER, "127.0.0.1"), (GUEST, V6)] if now == 1 else []
        up = [
            {fd: link.uplink[i] for fd, link in links.items() if link.uplink[i]}
            for i in range(2)
        ]
        check(up[0] == up[1])
        origin = ref.step(now, accept=accept, receive=list(up[0].items()))
        events = built.step_wire(now, accept, up[1])
        check(origin["connections"] == [[89, 8], [90, 9]] and not origin["closed"])
        check(origin["stream"] == events, (now, "server event stream"))
        check(
            origin["dispatch"] == built.incoming,
            (now, origin["dispatch"], built.incoming),
        )
        check(origin["ids"] == built.u32(built.ident))
        check(ref.writes == built.writes, (now, "server output"))
        check(ref.waiting() == built.waiting())
        for i, group in enumerate((up[0], ref.writes)):
            counts[2 * i] += sum(len(frames(x)) for x in group.values())
            counts[2 * i + 1] += sum(map(len, group.values()))
        acks.extend((now, cid) for cid, tag in built.incoming if tag == 38)
        if now == 3:
            check(
                [ref.invoke(0x3E5910, ref.base + 112, cid) & 1 for cid in (89, 90)]
                == [1, 0]
            )
        if now == 4:
            turn = get(events, "TurnInfo")
            player = turn["player_id"]
            owners = {
                ref.u32(p): ref.u32(p + 4) for p in ref.buckets(ref.managers[4] + 24, 8)
            }
            owner = owners[player] - 81
            check(
                (player, turn["soldier_id"], owner)
                == (94, 96, LEADER if second == 78901 else GUEST)
            )
        if 8 <= now <= execute:
            waiting.append(ref.waiting())
            check(
                waiting[-1] == ([89, 90] if now == 8 else [90] if now < execute else [])
            )
        if now in (8, execute, due):
            check(ref.writes[LEADER] == ref.writes[GUEST])
            packets.append(ref.writes[LEADER])
        for fd, link in links.items():
            pair = (ref.writes.get(fd, b""), built.writes.get(fd, b""))
            check_batch(pair[0], now, execute, due)
            if delayed and fd == GUEST:
                if now in (execute, due):
                    held["down"] = pair
                    pair = (b"", b"")
                elif now in (execute + 1, due + 1):
                    check(not any(pair))
                    pair = held.pop("down")
            action = request(
                now, LEADER if fd == (LEADER if now == 3 else owner) else GUEST, player
            )
            phase = link.pump(pair, action)
            check_uplink(link.uplink[0], now)
            if now == 8:
                check(phase == 4)
            if now == execute:
                check(phase == (4 if delayed and fd == GUEST else 5))
        if due - 1 <= now <= due + 1:
            original = [grid(ref)] + [grid(link.ref) for link in links.values()]
            rebuilt = [built.mask()] + [link.built.mask() for link in links.values()]
            check(original == rebuilt, (now, "grid mismatch"))
            snapshots.append(original)
    check(not held and all(not any(link.uplink) for link in links.values()))
    check(sorted(acks) == [(9, 89), (execute, 90)], acks)
    check_settlement(packets, execute, due)
    rw.verify(execute, due)
    summary = [bw.verify(rw, due, trace)]
    for fd, link in links.items():
        # Watch.verify identifies its two expected callback orders by the
        # labels in result_authority. Actual visitor IDs and keys are checked
        # independently before running the trial.
        link.r.verify(execute, due, link.label, int(delayed and fd == GUEST))
        summary.append(link.b.verify(link.r, due, trace))
    before, at, after = snapshots
    check(before[0] == before[1] == before[2] and before[0] != at[0] == after[0])
    once, twice = at[0], at[leaders.index(77) + 1]
    check(once == at[leaders.index(12345) + 1])
    check(after[1:] == ([twice, twice] if delayed else at[1:]))
    for watcher in (rw, *(link.r for link in links.values())):
        check_strokes(watcher, before[0], once, twice)
    diff = [
        (i, x, y) for i, (x, y) in enumerate(zip(once, twice, strict=True)) if x != y
    ]
    check(diff and all(x < y < 255 for i, x, y in diff), diff[:2])
    check(
        (len(diff), diff[0])
        == ((22, (555476, 58, 103)) if second == 78901 else (26, (68165, 58, 103)))
    )
    check(
        counts == ([13, 490, 226, 14794] if second == 78901 else [15, 530, 244, 16440])
    )
    print(
        label,
        "keys",
        [link.mapping for link in links.values()],
        "owner connection",
        owner + 81,
        "waiting",
        waiting,
        "acks",
        acks,
    )
    print(
        label,
        "up/down frames & bytes",
        counts,
        "due",
        due,
        "order, pending, digs",
        summary,
        "diff",
        len(diff),
        diff[0],
    )
    return packets, [before[0], once, twice]


def control(path):
    for old, new in PEER_KEYS.items():
        split = subscriber_maps(Peer(old))[0]
        current = subscriber_maps(OriginalPeer(old))[0]
        check(current == subscriber_maps(BuiltPeer(path, old))[0])
        check(split == subscriber_maps(OriginalPeer(new))[0])
        check(split[0] == (old + 2, 45678) and current[0] == (old + 4, 45678))
        check(
            (split[1].index(3) < split[1].index(51))
            != (current[1].index(3) < current[1].index(51))
        )
        print(
            "control", old, "split", split, "shared", current, "same tick map at", new
        )
        gc.collect()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, required=True)
    p.add_argument("--trace", action="store_true")
    p.add_argument(
        "--extra",
        action="store_true",
        help="also change the server hash stream and compare the earlier split-key trials",
    )
    args = p.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O for upstream checks")
    control(args.player)
    initial = compare(args.player, "initial", (77, 12345), False, 78901, args.trace)
    gc.collect()
    check(
        initial == compare(args.player, "swap", (12345, 77), False, 78901, args.trace)
    )
    gc.collect()
    packets, grids = compare(args.player, "late", (77, 12345), True, 78901, args.trace)
    check(grids == initial[1] and packets[::2] == initial[0][::2])
    print("initial grid hashes", [sha256(b).hexdigest() for b in grids])
    if args.extra:
        gc.collect()
        more, next_masks = compare(
            args.player, "second", (77, 12345), False, 45678, args.trace
        )
        check(
            more[2] != packets[2]
            and grids[0] == next_masks[0]
            and grids[1:] != next_masks[1:]
        )
        print("second grid hashes", [sha256(b).hexdigest() for b in next_masks])
        for name, labels, delay, expected in (
            ("initial", (77, 12345), False, initial),
            ("swap", (12345, 77), False, initial),
            ("late", (77, 12345), True, (packets, grids)),
        ):
            gc.collect()
            raw, masks = play("split-" + name, *labels, delay)
            check(raw == expected[0] and list(masks) == expected[1], name)
        print("legacy shot, settlement and impact batches and all three masks matched")


if __name__ == "__main__":
    main()
