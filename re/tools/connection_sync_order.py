"""Compare four initial hash states across both Linux connection handlers in memory."""

import argparse
import gc
import json
import struct
from hashlib import sha256
from pathlib import Path

from capstone import CS_ARCH_X86, CS_MODE_64, Cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from game_client_oracle import ALLOCATION, HIGH
from linux_oracle import emu
from player_machine import AX, DI, IP, SI, SP
from result_authority import LEADER
from result_authority_player import (
    BuiltRoom,
    LinuxOracle,
    OriginalRoom,
    subscriber_maps,
)
from server_connection_oracle import V4, frame

MASK = (1 << 64) - 1
EVENT_SIZE = 72
REQ = frame("NewConnectionRequest", major_version="2.0", minor_version="60")
BATCH = {52: [30, 29], 66: [47], 69: [45, 46, 48]}
NAMES = {
    5: "NewConnection",
    30: "GameStateInfo",
    29: "GameNameInfo",
    47: "TurnModeInfo",
    45: "AxisModeInfo",
    46: "FunctionModeInfo",
    48: "TimeModeInfo",
}


def snapshot(m):
    def raw(p):
        ctrl, mask, space, size, a, b = struct.unpack("<6Q", m.rd(p, 48))
        return dict(key=[a, b], mask=mask, size=size, space=space, control=m.rd(ctrl, mask + 1).hex())

    buckets = LinuxOracle.buckets
    table = raw(m.handler + 8)
    sub = {}
    obj = {}
    for e in buckets(m, m.handler + 8, 56):
        tag = m.rq(e)
        sub[tag] = raw(e + 8)
        items = list(buckets(m, e + 8, 24))
        sub[tag]["ids"] = [m.u32(p) for p in items]
        if tag == 5:
            for p in items:
                k = (m.rq(p + 8), m.rq(m.rq(p + 16) + 32))
                assert k not in obj
                obj[k] = m.u32(p)
    table["tags"] = list(sub)
    table["maps"] = sub
    assert {k: (tuple(v["key"]), v["ids"]) for k, v in sub.items()} == subscriber_maps(m)
    assert len(sub) == 44 and sorted(i for s in sub.values() for i in s["ids"]) == list(range(1, 89))
    assert len(obj) == 15
    return table, obj


def extent(m, name):
    start = m.pick(name)
    return range(start, min(pc for pc, _ in m.symbols if pc > start))


def callback_return(m):
    """Locate the call site, then require every observed callback to return there."""
    prefix = "::GraphwarEventHandler>::"
    if any(name.endswith(prefix + "dispatch") for _, name in m.symbols):
        owner = "dispatch"
    else:
        if any(name.endswith(prefix + "process_events_with") for _, name in m.symbols):
            raise ValueError("unknown dispatch boundary")
        owner = "process_events"
    region = extent(m, prefix + owner)
    data = m.rd(region.start, len(region))
    code = Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(data, region.start)
    [ret] = [
        pc + n for pc, n, op, arg in code
        if op == "call" and arg == "qword ptr [rax + 0x20]"
    ]
    return ret


class Enqueues:
    """Witness each queue append inside one live NewConnection callback."""

    def __init__(self, m):
        self.m = m
        self.active = self.lock = self.call = self.slot = None
        self.queued, self.sites = [], []
        if isinstance(m, BuiltRoom):
            self.add = extent(m, "::GraphwarEventQueue>::add_event")
            self.ret = callback_return(m)
            heap, size = m.HEAP_BASE, m.HEAP_SIZE
            self.stack = range(m.STACK_BASE, m.STACK_BASE + m.STACK_SIZE)
        else:
            self.add = range(0x3D3530, 0x3D3630)
            self.ret = 0x3D3730
            heap, size = emu.HEAP, emu.HEAP_SZ
            self.stack = range(emu.STACK, emu.STACK + emu.STACK_SZ)
        assert m.rd(self.ret - 3, 3) == b"\xff\x50\x20"
        m.uc.hook_add(UC_HOOK_CODE, self.leave, begin=self.ret, end=self.ret)
        # VecDeque may reallocate during the fifth append.
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=heap, end=heap + size - 1)

    def enter(self, ident, sp, ret):
        assert self.active is None and ret == self.ret and self.m.rq(self.m.queue + 16) == 0
        assert sp in self.stack and sp + 7 in self.stack
        self.active = (ident, sp, ret)

    def leave(self, u, pc, *_):
        if self.active is not None:
            _, start, ret = self.active
            assert u.reg_read(SP) == start + 8 and pc == self.m.rq(start) == ret
            assert self.lock is self.call is self.slot is None and self.m.rq(self.m.queue + 16) == 0
            self.active = None

    def add_event(self, u):
        m = self.m
        assert self.active is not None and self.call is self.slot is None
        _, start, ret = self.active
        sp, event = u.reg_read(SP), u.reg_read(SI)
        assert sp + 8 == self.lock <= event and event + EVENT_SIZE <= start and m.rq(start) == ret
        assert u.reg_read(DI) == m.queue + ALLOCATION and m.rq(m.queue + 16) == MASK
        self.call = (m.rq(sp), m.rd(event, EVENT_SIZE))

    def store(self, u, _, addr, width, value, __):
        if self.active is None:
            return
        m, q = self.m, self.m.queue
        in_slot = self.slot is not None and self.slot <= addr < self.slot + EVENT_SIZE
        if not in_slot and addr not in (q + 16, q + 48, q + 72, q + 80):
            return
        ident, start, ret = self.active
        sp, pc = u.reg_read(SP), u.reg_read(IP)
        assert sp in self.stack and sp < start and m.rq(start) == ret, "write outside callback frame"
        assert width == 8 and addr % 8 == 0
        value &= MASK
        if addr == q + 16 and value == MASK:
            assert self.lock is None and m.rq(addr) == 0
            assert m.rq(q + 48) == len(self.queued) and m.rq(q + 72) == 0
            assert m.rd(q + 80, 1) == b"\0"
            self.lock = sp
            return
        assert self.lock is not None and m.rq(q + 16) == MASK, "write without queue borrow"
        if addr == q + 48 or in_slot:
            assert (pc in self.add) == (self.call is not None), "add_event path"
            if self.call is None:
                assert sp == self.lock
            else:
                assert sp < self.lock - 8 and m.rq(self.lock - 8) == self.call[0]
        if addr == q + 48:
            cap, base, head, n = struct.unpack("<4Q", m.rd(q + ALLOCATION, 32))
            assert self.slot is None and n == len(self.queued) and value == n + 1 <= cap
            assert head < cap
            self.slot = base + ((head + n) % cap) * EVENT_SIZE
            self.length_pc, self.writes = pc, {}
        elif in_slot:
            assert addr not in self.writes
            self.writes[addr] = value
            if addr == self.slot:
                self.tag_pc = pc
        else:
            assert addr == q + 16 and value == 0 and sp == self.lock
            cap, base, head, n = struct.unpack("<4Q", m.rd(q + ALLOCATION, 32))
            assert head < cap and n == len(self.queued) + 1 <= cap
            assert self.slot == base + ((head + n - 1) % cap) * EVENT_SIZE
            # Check actual stores. Slot zero can still contain the old Setup event.
            assert len(self.writes) == EVENT_SIZE // 8, "incomplete queue slot write"
            assert all(m.rq(p) == v for p, v in self.writes.items()), "queue slot readback"
            tag = m.rq(self.slot) - HIGH
            if self.call is not None:
                after, event = self.call
                assert pc == after and m.rd(self.slot, EVENT_SIZE) == event, "add_event mismatch"
                route = "add_event"
            else:
                assert isinstance(m, BuiltRoom) and ident == 52 and tag in (30, 29)
                route = "send_game_state_info" if tag == 30 else "send_game_name_info"
                body = extent(m, "::GraphwarGameStateManager>::" + route)
                assert self.length_pc in body and self.tag_pc in body and pc in body, "inline owner"
            self.queued.append((ident, tag))
            self.sites.append((route, hex(self.length_pc), hex(self.tag_pc), hex(pc)))
            self.lock = self.call = self.slot = None


def run(a, b, path):
    fd = LEADER
    m = OriginalRoom(b, first=a) if path is None else BuiltRoom(path, b, first=a)
    table, obj = snapshot(m)
    assert table["key"] == [a, b] and table["maps"][5]["key"] == [a + 11, b]
    assert all(t["key"][1] == b for t in table["maps"].values())
    callbacks, outgoing, pcs = [], [], {}
    watch = Enqueues(m)
    q = watch.add.start
    w = (
        0x3D89E0
        if not path
        else m.pick("::GraphwarStreamBuffer>::write_event::<std::net::tcp::TcpStream>")
    )

    def trace(u, pc, *_):
        tag = m.rq(u.reg_read(SI)) - HIGH
        sp = u.reg_read(SP)
        if pc == q:
            if watch.active is not None or (tag in NAMES and tag != 5):
                watch.add_event(u)
        elif pc == w:
            assert m.u32(u.reg_read(DI)) == fd
            outgoing.append(tag)
        elif tag == 5:
            ident = obj[(u.reg_read(DI), pc)]
            assert m.rq(u.reg_read(AX) + 32) == pc
            watch.enter(ident, sp, m.rq(sp))
            pcs[ident] = hex(pc)
            callbacks.append((ident, sp, m.rq(sp)))

    for pc in {pc for _, pc in obj} | {q, w}:
        m.uc.hook_add(UC_HOOK_CODE, trace, begin=pc, end=pc)
    m.uc.ctl_flush_tb()
    if isinstance(m, BuiltRoom):
        m.step_wire(1, [(fd, V4)], {})
        assert not m.writes
        m.step_wire(2, [], {fd: REQ})
    else:
        m.step(1, accept=[(fd, V4)])
        assert not m.writes
        m.step(2, receive=[(fd, REQ)])
    assert watch.active is None
    queued = watch.queued
    assert queued == [(i, t) for i, _, _ in callbacks for t in BATCH.get(i, [])], queued
    raw = m.writes[fd]
    packets = []
    remaining = raw
    while remaining:
        n = int.from_bytes(remaining[:2], "big")
        assert 0 < n <= len(remaining) - 2
        packets.append(remaining[: 2 + n])
        remaining = remaining[2 + n :]
    tags = [next(iter(json.loads(p[2:]))) for p in packets]
    assert [x[0] for x in callbacks] == table["maps"][5]["ids"]
    (ret,) = {x[2] for x in callbacks}
    assert outgoing == [5] + [t for _, t in queued]
    assert tags == [NAMES[t] for t in outgoing] and len(packets) == 7 and len(raw) == 323
    assert packets[0] == frame("NewConnection", connection_id=89)
    assert snapshot(m)[0] == table
    print(
        f"{type(m).__name__} fd={fd} outer={table['key']} tag5={table['maps'][5]['key']}",
        "15 calls",
        table["maps"][5]["ids"],
        "ret",
        hex(ret),
    )
    print(
        "  queue (subscriber,tag,callback,route,length store,tag store,release)",
        [(*item, pcs[item[0]], *s) for item, s in zip(queued, watch.sites, strict=True)],
    )
    print("  frames", *tags, "bytes", len(raw), "sha256", sha256(raw).hexdigest())
    return table, queued, packets


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    orders = {
        (77, 78901): (52, 66, 69),
        (77, 45678): (66, 69, 52),
        (4, 78901): (66, 52, 69),
        (4, 45678): (52, 66, 69),
    }
    samples = {}
    for (first, second), wanted in orders.items():
        sample = run(first, second, None)
        gc.collect()
        player = run(first, second, args.player)
        gc.collect()
        assert sample == player
        _, queued, packets = sample
        assert tuple(dict.fromkeys(i for i, _ in queued)) == wanted
        samples[first, second] = sample
    assert len({b"".join(row[2]) for row in samples.values()}) == 3
    assert len({tuple(sorted(row[2])) for row in samples.values()}) == 1
    maps = [samples[77, k][0]["maps"] for k in (78901, 45678)]
    assert all(sorted(maps[0][k]["ids"]) == sorted(maps[1][k]["ids"]) for k in maps[0])
    assert sum(maps[0][k]["ids"] != maps[1][k]["ids"] for k in maps[0]) == 10
    print("Four matched handshakes, three distinct orders, seven frames each")


if __name__ == "__main__":
    main()
