#!/usr/bin/env python3
"""Compare the same spectator stream with different client tick boundaries.

A synthetic Linux original room emits the frames. Each guest consumes them
through the client's real process method with emulated I/O and draws once
per tick. The recorder holds events in the guest only. No files or sockets.
"""

import argparse
from collections import Counter
import gc
from hashlib import sha256
import json
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, x86_const as x

from linux_oracle import LinuxOracle, REF_DIR, SHA256, emu
from player_machine import player_elf_machines
from ring_draw_lifetime import fl
from ring_join_timing import (
    FD,
    HELLO,
    HIGH,
    HOST,
    START,
    START_GAME,
    TICK,
    V4,
    V6,
    VISITOR,
    OriginalRoom,
    OriginalVisitor,
    PlayerVisitor,
    before_event,
    draw,
    frame,
    frames,
    observe_clock,
    state,
    tags,
    widths,
)

MASK = 2 * HIGH - 1
ACK = frame("FunctionsCalculated")
FINAL = [35, 33, 30, 35, 35, 37, 37, 30]
READY = [92, 94]


def server():
    room = OriginalRoom(78901, first=4)
    tick = 0

    def step(host=b"", visit=b""):
        nonlocal tick
        tick += 1
        up = [(k, v) for k, v in ((HOST, host), (VISITOR, visit)) if v]
        accept = [(HOST, V4)] if tick == 1 else [(VISITOR, V6)] if tick == 5 else []
        room.step(tick, accept=accept, receive=up)
        return room.writes.get(VISITOR, b"")

    add = frame("NewPlayerRequest", connection_id=89)
    for h in (HELLO, add, add, frame("TurnModeChangeRequest")):
        assert not step(host=h)
    setup = step(visit=HELLO)
    opening = step(host=START_GAME)
    assert state(room) == (2, READY)
    ask = frame("TickRequest") + frame("NewPlayerRequest", connection_id=96)
    reply = step(visit=ask)
    assert reply == frame("TickReply", current_tick=7)

    def submit(pid):
        return frame("FunctionUpdateRequest", player_id=pid, function="0") + frame(
            "FunctionFireRequest", player_id=pid
        )

    fire = step(host=submit(90))
    assert state(room) == (2, [94])
    repeat = step(host=submit(90))
    assert state(room) == (2, [94])
    duplicate = frame("FunctionFire", soldier_id=92)
    assert tags(repeat) == ["FunctionInfo"] and fire == repeat + duplicate
    final = step(host=submit(93))
    assert state(room) == (4, [])
    lengths, i = [0], 0
    while i < len(final):
        i += 2 + int.from_bytes(final[i : i + 2], "big")
        lengths.append(i)
    assert i == len(final) == 631 and lengths == [
        0,
        75,
        111,
        166,
        249,
        331,
        452,
        574,
        631,
    ]
    assert (
        sha256(final).hexdigest()
        == "3e30df117d8c9a0007ceb25114ed1b5d32e44150f675b8eea02cb463c3913ab5"
    )
    assert ACK == b'\x00\x1a{"FunctionsCalculated":{}}'
    events = frames(final)
    assert [
        e["FunctionPoints"]["owner_id"] for e in events if "FunctionPoints" in e
    ] == [94, 92]
    assert events[1] == {"FunctionFire": {"soldier_id": 94}}
    assert events[2] == {"GameStateInfo": {"game_state": "CalculatingResults"}}
    assert events[-1] == {"GameStateInfo": {"game_state": "SynchronizingResults"}}
    print(
        "server",
        [len(x) for x in (setup, opening, reply, fire, repeat)],
        "final",
        lengths,
        sha256(final).hexdigest(),
        "ack",
        ACK.hex(),
    )
    return [setup, opening, reply, fire, repeat], final, lengths, duplicate, ask


def inline_insertion(m, new, q, modules):
    """Run start_game_recorder when add_module was inlined into it."""
    from module_registration import INSERT, RECORDER
    from remote_route import decode

    start, insert = m.pick(RECORDER), m.one(INSERT)
    code, calls = decode(m, start)
    (ctor,) = [i for i, target in calls.items() if target == new]
    (put,) = [i for i, target in calls.items() if target == insert]
    assert ctor < put
    returned = code[ctor + 1].address
    events, owners = [], []

    def call(u, pc, *_):
        assert (m.rq(q), m.rq(modules + 8)) == (25, 21)
        assert m.rq(modules + 16) == MASK and m.rq(modules + 48) == 22
        if pc == returned:
            owners.append(u.reg_read(x.UC_X86_REG_RAX))
            assert m.rq(owners[0]) == 1
            events.append("constructed")
            return
        a, b, c = map(
            u.reg_read, (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX)
        )
        if pc == new:
            assert (a, b, c) == (m.handler, q, modules)
            events.append("new")
        else:
            assert pc == insert and a == modules + 24
            assert owners == [c] and m.rq(c) == 2
            events.append("insert")

    def borrow(u, op, addr, size, value, _):
        assert (addr, size) == (modules + 16, 8)
        if value & MASK == MASK:
            assert m.rq(modules + 16) == 0 and m.rq(modules + 48) == 22
            events.append("borrow")
        else:
            # The write hook runs before the guest returns the borrow.
            assert value == 0
            assert m.rq(modules + 16) == MASK and m.rq(modules + 48) == 23
            events.append("release")

    hooks = [
        m.uc.hook_add(UC_HOOK_CODE, call, begin=new, end=new),
        m.uc.hook_add(UC_HOOK_CODE, call, begin=returned, end=returned),
        m.uc.hook_add(UC_HOOK_CODE, call, begin=insert, end=insert),
        m.uc.hook_add(UC_HOOK_MEM_WRITE, borrow, begin=modules + 16, end=modules + 23),
    ]
    m.uc.ctl_flush_tb()
    try:
        m.invoke(start, m.client)
    finally:
        for hook in hooks:
            m.uc.hook_del(hook)
        m.uc.ctl_flush_tb()
    assert events == ["borrow", "new", "constructed", "insert", "release"], events
    (rc,) = owners
    assert m.rq(rc) == 1 and m.rq(modules + 16) == 0
    entries = [m.rq(p + 16) for p in LinuxOracle.buckets(m, modules + 24, 32)]
    assert len(entries) == 23 and entries.count(rc) == 1
    print("recorder inline insertion", hex(start), hex(insert))
    return rc, insert


def install(m, player):
    def subs():
        return [
            (m.rq(b), m.rq(m.rq(v + 8)), m.rq(m.rq(v + 16) + 32))
            for b in LinuxOracle.buckets(m, m.handler + 8, 56)
            for v in LinuxOracle.buckets(m, b + 8, 24)
        ]

    before = subs()
    assert len(before) == 69 and all(k != 33 for k, *_ in before)
    new, insert = 0x3D5260, 0x469C70
    if player:
        new = m.pick("::GraphwarGameRecorder>::new")
        suffix = (
            "::add_module::<gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder>"
        )
        insert = (
            m.pick(suffix) if any(n.endswith(suffix) for _, n in m.symbols) else None
        )
        if insert is None and hasattr(m, "recorder_add_module"):
            insert = m.recorder_add_module()
    q, modules = m.queue, m.rq(m.client + 64)
    assert (m.rq(q), m.rq(modules + 8), m.rq(modules + 16), m.rq(modules + 48)) == (
        24,
        20,
        0,
        22,
    )
    if insert is None:
        rc, insert = inline_insertion(m, new, q, modules)
    else:
        # Recreate the borrow and both count increments for separate calls.
        m.wr(modules + 16, pack("<Q", MASK))
        m.wr(q, pack("<Q", 25))
        m.wr(modules + 8, pack("<Q", 21))
        rc = m.invoke(new, m.handler, q, modules)
        m.invoke(insert, modules + 24, rc)
        assert m.rq(modules + 16) == MASK and m.rq(modules + 48) == 23
        m.wr(modules + 16, pack("<Q", 0))
    assert (m.rq(q), m.rq(modules + 8), m.rq(modules + 16), m.rq(modules + 48)) == (
        25,
        21,
        0,
        23,
    )
    after = subs()
    assert len(after) == 101 and set(before) <= set(after)
    [(owner, callback)] = [(p, pc) for k, p, pc in after if k == 33]
    assert owner == rc and unpack("<3Q", m.rd(rc + 48, 24)) == (rc, q, modules)
    [(points, consume)] = [(p, pc) for k, p, pc in before if k == 37]
    assert points + 24 == m.gsm
    print("pc", *(hex(a) for a in (m.pc, m.remote_pc, new, insert, callback, consume)))
    [(stream, ack)] = [(p, pc) for k, p, pc in before if k == 38]
    assert stream + 24 == m.conn
    return rc + 24, callback, ack


def run(data, path, cuts, control, *, observe=None):
    prefix, final, lengths, duplicate, ask = data
    m = PlayerVisitor(path) if path else OriginalVisitor()
    assert m.writes == {FD: HELLO}
    observe_clock(m)
    rec, save, ack = install(m, path)
    if observe is not None:
        observe(m, rec)
    sent = []
    print("38 callback", hex(ack))
    positions = {}
    for row in frames(prefix[1]):
        if "PosInfo" in row:
            pos = row["PosInfo"]
            positions[unpack("<II", pack("<ff", pos["pos_x"], pos["pos_y"]))] = pos[
                "entity_id"
            ]
    seen = []
    pcs = set()

    def saved(u, pc, *_):
        p = u.reg_read(x.UC_X86_REG_RSI)
        if m.rq(p) == HIGH + 33:
            seen.append((m.u32(p + 8), state(m), m.u32(m.tick + 64)))

    def length(u, op, addr, size, val, _):
        if addr == rec + 16 and size == 8 and val == m.rq(addr) + 1:
            p = m.rq(rec + 8) + (val - 1) * 80
            if m.rq(p) == HIGH + 33:
                pcs.add(u.reg_read(x.UC_X86_REG_RIP))

    def send(u, pc, *_):
        if m.rq(u.reg_read(x.UC_X86_REG_RSI)) == HIGH + 38:
            sent.append((m.u32(m.tick + 64), state(m)))

    m.uc.hook_add(UC_HOOK_CODE, send, begin=ack, end=ack)
    m.uc.hook_add(
        UC_HOOK_CODE, before_event, user_data=m, begin=m.remote_pc, end=m.remote_pc
    )
    m.uc.hook_add(UC_HOOK_CODE, saved, begin=save, end=save)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, length, begin=rec + 16, end=rec + 16)
    m.uc.ctl_flush_tb()
    now = 2
    bases = {}
    rows = []

    def advance(packet):
        nonlocal now
        now += 1
        assert not m.bufs[FD]
        m.bufs[FD], m.seen = packet, []
        m.writes.clear()
        m.delivered.clear()
        incoming = m.incoming if path else m.remote
        incoming.clear()
        m.timer = START + now * TICK + 10_000
        start = m.rq(rec + 16)
        m.invoke(m.pc, *m.args)
        assert m.rq(m.queue + 48) == m.rq(m.queue + 72) == m.u32(m.stream + 16) == 0
        assert (
            not m.bufs[FD]
            and m.rq(m.tick + 16) * 10**9 + m.u32(m.tick + 24) == now * TICK
        )
        tick = m.u32(m.tick + 64)
        wire = m.wire if not path else lambda row: json.loads(m.serialize(row))
        assert [next(iter(wire(e))) for e in incoming] == tags(packet)
        out = m.writes.get(FD, b"")
        raw = [wire(e) for e in m.delivered]
        rec_base, end = m.rq(rec + 8), m.rq(rec + 16)
        assert start <= end <= m.rq(rec) < 256
        recorded = [
            (m.u32(p + 72), wire(m.rd(p, 72)))
            for p in (rec_base + i * 80 for i in range(start, end))
        ]
        if now >= 6:
            assert [
                (tick, e)
                for e in raw
                if next(iter(e)) not in ("Tick", "FunctionsCalculated")
            ] == recorded
            assert out == ACK * sum("FunctionsCalculated" in e for e in raw)
        phase = state(m)
        drawing = draw(m, positions) if now >= 4 else None
        if drawing:
            _, frac, starts, rings = drawing
            assert sorted(rings) == READY
            active = [k for k in sorted(starts) if k in rings]
            assert active == [k for k in READY if k not in phase[1]]
            for key in READY:
                if key in active:
                    assert bases.setdefault(key, frac) == starts[key]
                    elapsed = fl(frac) - fl(bases[key])
                else:
                    elapsed = 0.0
                width = min(1.0471975512 + elapsed / 30, 2.146754979953025)
                assert max(abs(w - width) for w in widths(rings[key])) < 1e-6
            if tick >= 10:
                print(
                    "arc widths",
                    [(key, round(widths(rings[key])[0], 7)) for key in READY],
                )
        else:
            active = []
        print(
            "tick",
            tick,
            "bytes",
            len(packet),
            "before",
            m.seen if now >= 6 else len(m.seen),
            "after",
            phase,
            "closing",
            active,
            "acks",
            tags(out),
            "saved",
            [
                (k, u["FunctionFire"]["soldier_id"])
                for k, u in recorded
                if "FunctionFire" in u
            ],
        )
        rows.append((m.seen, phase, out, raw, recorded, drawing))

    for i, chunk in enumerate(prefix):
        advance(chunk + (duplicate if control and i == 4 else b""))
    groups = list(zip((0, *cuts), (*cuts, len(FINAL))))
    for start, end in groups:
        advance(final[lengths[start] : lengths[end]])
    advance(b"")
    print("33 callback", seen, "recorder store PCs", sorted(map(hex, pcs)))
    assert len(pcs) == 1
    print("38 payloads", sent)
    # Event 2 is the last fire, 6 and 7 are the two point lists, 8 starts
    # synchronization. Only lists processed in the last batch clear the new wait.
    expected_send = []
    for i, (start, end) in enumerate(groups):
        if end == 8:
            phase = (4, READY if start == 7 else [94] if start == 6 else [])
            n = int(start < 6)
        else:
            phase = (2, [94]) if end == 1 else (2, []) if end == 2 else (3, [])
            n = sum(start < k <= end for k in (6, 7))
        assert rows[5 + i][1:3] == (phase, ACK * n)
        expected_send.extend([(10 + i, phase)] * n)
    assert sent == expected_send
    assert rows[-1][1] == rows[-2][1] and not rows[-1][2]
    assert [r[2] for r in rows[1:5]] == [b""] * 4
    assert rows[0][2] == ask
    assert [r[1] for r in rows[1:5]] == [(2, READY), (2, READY), (2, [94]), (2, [94])]
    assert [s[0] for s in rows[3][0]] == [35, 33]
    assert [s[0] for s in rows[4][0]] == ([35, 33] if control else [35])
    assert [s[0] for r in rows[5:] for s in r[0]] == FINAL
    tick, stop = next((10 + i, end) for i, (_, end) in enumerate(groups) if end >= 2)
    observed = (4, READY) if stop == 8 else (2, []) if stop == 2 else (3, [])
    assert seen == (
        [(92, (2, [94]), 8)]
        + ([(92, (2, [94]), 9)] if control else [])
        + [(94, observed, tick)]
    )
    recorded_fires = [
        (t, e["FunctionFire"]["soldier_id"])
        for r in rows
        for t, e in r[4]
        if "FunctionFire" in e
    ]
    assert recorded_fires == [(t, key) for key, _, t in seen]
    assert rows[4][-1][2][92] == rows[3][-1][2][92]
    # Keep the recorder's bits for replay in a fresh guest of the same build.
    # A cross-build comparison must use the serialized events in rows.
    addr, count = m.rq(rec + 8), m.rq(rec + 16)
    assert count == sum(len(row[4]) for row in rows)
    return rows, [m.rd(addr + i * 80, 80) for i in range(count)]


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", action="append", required=True, type=Path)
    p.add_argument(
        "--all-splits",
        action="store_true",
        help="exercise all 128 partitions at the seven message boundaries",
    )
    args = p.parse_args()
    players = player_elf_machines(args.player)
    assert set(players.values()) == {62}
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    print("Linux original", SHA256)
    data = server()
    masks = range(128) if args.all_splits else [0, *(1 << bit for bit in range(7))]
    totals = Counter()
    for mask in (*masks, None):
        ctrl = mask is None
        cuts = tuple(i + 1 for i in range(7) if not ctrl and mask & (1 << i))
        print("case", cuts, "duplicate" if ctrl else "normal")
        gc.collect()
        expected, _ = run(data, None, cuts, ctrl)
        for path in players:
            gc.collect()
            seen, _ = run(data, path, cuts, ctrl)
            assert seen == expected
            print("matched", cuts, ctrl, path.parent.name)
        if not ctrl:
            acks = sum(len(tags(row[2])) for row in expected[5:])
            totals[tuple(expected[-1][1][1]), acks] += 1
    counts = (32, 32, 64) if args.all_splits else (6, 1, 1)
    assert totals == {
        ((), 1): counts[0],
        ((94,), 1): counts[1],
        ((92, 94), 2): counts[2],
    }
    print(
        "partitions",
        sum(totals.values()),
        "by final wait list and acknowledgments",
        dict(totals),
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    main()
