"""Drive the unstripped Linux player in Unicorn without a socket or wall time.

Use the real client constructor, TypeId registry, queue, subscribers, request
handlers and serializer. As in room_cycle_oracle, set #7's server-role byte to
exercise the room's rules in the 22-manager client container. No peer IO runs.
"""

import struct

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RDX as DX

from game_client_oracle import HIGH, START
from linux_oracle import _require
from listener_paths import BORROWED, OWNED
from manager_sync_oracle import words
from player_machine import Machine
from room_lookup_oracle import socket

# Slots in client registration order. These are the ones used during settlement.
MANAGERS = {
    1: "tick_handler",
    6: "plane_pos_manager",
    7: "game_state_manager",
    8: "function_manager",
    10: "team_manager",
    11: "life_manager",
    12: "obstacle_manager",
    13: "turn_manager",
    14: "effect_manager",
    15: "mode_manager",
    17: "entity_effect_manager",
}


# The replay endpoint is also Some(addr) on older Option<SocketAddr> builds.
REPLAY_ENDPOINT = socket("::1", 0)

# Optimized clients inline either the TCP wrapper or its generic body.
# Machine.pick requires a single distinct address across the two spellings.
PLAYER_CLIENT_CTOR = (
    "::GraphwarGameClient>::new",
    "::GraphwarGameClient>::with_transport::<std::net::tcp::TcpStream>",
)


class PlayerRoom(Machine):
    def __init__(self, path, seed, *, drain_opening=True, first_subscription=1):
        super().__init__(path)
        self.seed = seed
        self.delivered = []
        self.history = []
        self.client = self.alloc(72)
        addr = self.alloc(32)
        self.wr(addr, REPLAY_ENDPOINT)
        self.ident = self.pick("::GraphwarIdMaker>::get_unique_id::CURRENT_ID")
        _require(self.u32(self.ident) == 1, "expected a new process")
        _require(type(first_subscription) is int and 1 <= first_subscription <= 0xffffffff - 69,
                 "first subscription")
        if first_subscription != 1:
            self.wr(self.ident, struct.pack("<I", first_subscription))
        self.invoke(
            self.pick(PLAYER_CLIENT_CTOR),
            self.client,
            addr,
            0,
            0,
            0,
        )
        self.queue = self.rq(self.client)
        self.handler = self.client + 8
        self.modules = self.client + 64
        _require(self.rq(self.handler) == self.queue and self.rq(self.queue) == 24, "queue references")
        _require(self.rq(self.rq(self.modules) + 48) == 22, "client module count")
        _require(self.u32(self.ident) == first_subscription + 69, "client subscription count")
        self.qadd = self.pick("::GraphwarEventQueue>::add_event")
        self.pump = self.pick("::GraphwarEventHandler>::process_events")
        self.remote = self.pick("::GraphwarRemoteEventHandler>::handle_server_remote_event")
        # Old builds wrapped a mutable stream reference in a second buffer.
        request = "::GraphwarRemoteEventHandler>::handle_client_remote_event::"
        self.request = self.pick(
            (request + "<std::net::tcp::TcpStream>", request + "<&mut std::net::tcp::TcpStream>")
        )
        self.encode = self.pick("::GraphwarEvent>::serialize")
        self.managers = {i: self.manager(name) for i, name in MANAGERS.items()}
        self.tick, self.gsm = self.managers[1], self.managers[7]
        self.uc.hook_add(UC_HOOK_MEM_WRITE, self.dequeue, begin=self.queue + 48, end=self.queue + 48)
        if drain_opening:
            _require(self.step() == [b'{"GameStateInfo":{"game_state":"Connecting"}}'], "startup event")
        else:
            _require(self.rq(self.queue + 48) + self.rq(self.queue + 72) == 1, "queued opening")

    def host(self, u, name):
        a, b, n = (u.reg_read(r) for r in (DI, SI, DX))
        if name == "clock_gettime":
            self.wr(b, struct.pack("<QQ", *divmod(START, 10**9)))
            return 0
        if name in ("pthread_atfork", "__cxa_thread_atexit_impl", "__register_atfork"):
            return 0
        if name == "syscall" and a == 318:
            _require(n <= 256, "entropy length")
            self.wr(b, bytes(range(n)))
            return n
        if name == "getrandom" and b == 16:
            self.wr(a, struct.pack("<QQ", self.seed, 45678))
            return b
        return super().host(u, name)

    def bind_name(self):
        # Both Linux room fixtures request an explicit port. Older players
        # passed the formatted address through a borrowed string closure.
        name = "gw2_rebuild::graphwar_game_server::game_server_thread::{closure#0}"
        if any(n == name for _, n in self.symbols):
            return name
        return OWNED if any(n == OWNED for _, n in self.symbols) else BORROWED

    def check_bind_address(self, u, port):
        s = u.reg_read(SI)
        expected = f"[::]:{port}".encode()
        owned = self.bind_name() == OWNED
        if owned:
            cap, s, n = struct.unpack("<QQQ", self.rd(s, 24))
            _require(n <= cap, "owned bind address")
        else:
            n = u.reg_read(DX)
        _require(n == len(expected) and self.rd(s, n) == expected, "bind address")
        if owned:
            self.discard(s, cap, 1)

    def manager(self, slug):
        name = "Graphwar" + "".join(w.title() for w in slug.split("_"))
        key = f"::get_module_wk::<gw2_rebuild::graphwar_{slug}::{name}>"
        rc = self.invoke(self.pick(key), self.modules)
        # Release just this probe's temporary clone. The registry owns the object.
        _require(rc and self.rq(rc) > 1, ("manager lookup", name))
        self.wr(rc, struct.pack("<Q", self.rq(rc) - 1))
        return rc + 24

    def event(self, tag, body):
        ptr = self.alloc(72)
        data = (struct.pack("<Q", HIGH + tag) + body).ljust(72, b"\0")
        _require(len(data) == 72, ("event length", tag, len(data)))
        self.wr(ptr, data)
        return ptr

    def dequeue(self, uc, access, p, n, new, _):
        if new + 1 != self.rq(p):
            return
        # pop_front advanced head before storing the decremented length.
        cap, base, head, count = struct.unpack("<4Q", self.rd(self.queue + 24, 32))
        _require(0 < count <= cap and head < cap, "queue bounds")
        self.delivered.append(self.rd(base + 72 * ((head - 1) % cap), 72))

    def serialize(self, row):
        # The monotonic guest heap never reuses deallocated event payloads.
        raw = self.alloc(72)
        self.wr(raw, row)
        out = self.alloc(24)
        self.invoke(self.encode, out, raw)
        cap, ptr, n = struct.unpack("<3Q", self.rd(out, 24))
        _require(0 < n <= cap < 1 << 23, "event output")
        result = self.rd(ptr, n)
        self.discard(ptr, cap, 1)
        return result

    def string(self, text):
        b = text.encode()
        p = self.new(len(b), 1) if b else 1
        self.wr(p, b)
        return struct.pack("<3Q", len(b), p, len(b))

    def step(self, tag=None, body=b"", tick=None):
        self.delivered.clear()
        if tick is not None:
            self.wr(self.tick + 64, words(tick))
        if tag in (0, 5):
            self.invoke(self.qadd, self.queue + 24, self.event(tag, body))
        elif tag is not None:
            self.invoke(self.remote, self.event(tag, body), self.client, self.modules)
        self.invoke(self.pump, self.handler)
        _require(self.rq(self.queue + 48) == self.rq(self.queue + 72) == 0, "undrained queue")
        stream = [self.serialize(e) for e in self.delivered]
        self.history.append(stream)
        return stream

    def client_request(self, cid, tag, body=b""):
        _require(tag in (8, 32, 34, 38), "request may require a transport")
        stream = self.alloc(160)
        self.invoke(self.request, cid, self.event(tag, body), stream, self.client, self.modules)
        _require(self.rd(stream, 160) == bytes(160), "request wrote to the unused stream")
        self.step()

    def setup(self, wall, omit):
        """Mirror the initial state and submissions in room_cycle_oracle.Room."""
        self.wr(self.gsm + 284, b"\1")
        self.step(30, words(1))
        for cid in (11, 12):
            self.step(5, words(cid))
            self.client_request(cid, 8, words(cid))
        _require(self.u32(self.ident) == 76, "room ids")
        if wall:
            self.step(40, struct.pack("<ddd", 0.0, 0.0, float(wall)))
        turn = self.managers[13]
        if not omit:
            self.invoke(self.pick("::GraphwarTurnManager>::set_turn_mode"), turn, 1)
        for sid in (74, 71):
            if not omit or sid == 74:
                self.step(26, struct.pack("<dddI", -4.0 if sid == 71 else 4.0, 0.0, 0.4, sid))
            self.invoke(self.pick("::GraphwarLifeManager>::set_alive"), self.managers[11], sid, 1, 0, 0)
            self.invoke(self.pick("::GraphwarTurnManager>::set_turn"), turn, sid - 1, sid)
        self.wr(self.tick + 64, words(120))
        self.invoke(self.pick("::GraphwarGameStateManager>::set_state"), self.gsm, 2)
        self.step()

    def advance(self, now):
        self.step(0, words(now), now)
