"""Compare four initial hash states across both Linux connection handlers in memory."""

import gc
import json
import struct
import sys
from hashlib import sha256
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "swarm-dispatch-host"))
import argparse

from game_client_oracle import HIGH
from player_machine import DI, SI, SP
from result_authority import LEADER
from result_authority_player import (
    BuiltRoom,
    LinuxOracle,
    OriginalRoom,
    subscriber_maps,
)
from server_connection_oracle import V4, frame
from unicorn import UC_HOOK_CODE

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


def run(a, b, path):
    fd = LEADER
    m = OriginalRoom(b, first=a) if path is None else BuiltRoom(path, b, first=a)
    table, obj = snapshot(m)
    assert table["key"] == [a, b] and table["maps"][5]["key"] == [a + 11, b]
    assert all(t["key"][1] == b for t in table["maps"].values())
    callbacks, outgoing, queued, sites, pcs = [], [], [], [], {}
    q = 0x3D3530 if not path else m.qadd
    w = (
        0x3D89E0
        if not path
        else m.pick("::GraphwarStreamBuffer>::write_event::<std::net::tcp::TcpStream>")
    )

    def trace(u, pc, *_):
        tag = m.rq(u.reg_read(SI)) - HIGH
        sp = u.reg_read(SP)
        if pc == q and tag in NAMES and tag != 5:
            ident, start, ret = callbacks[-1]
            assert sp < start and m.rq(start) == ret
            queued.append((ident, tag))
            sites.append(hex(m.rq(sp)))
        elif pc == w:
            assert m.u32(u.reg_read(DI)) == fd
            outgoing.append(tag)
        elif tag == 5 and pc != q:
            ident = obj[(u.reg_read(DI), pc)]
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
    assert queued == [(i, t) for i, _, _ in callbacks for t in BATCH.get(i, [])]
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
        "  queue (subscriber,tag,callback,enqueue return)",
        [(*item, pcs[item[0]], s) for item, s in zip(queued, sites, strict=True)],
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
