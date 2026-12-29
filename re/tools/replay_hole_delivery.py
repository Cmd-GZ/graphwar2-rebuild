#!/usr/bin/env python3
"""Replay three two-shot settlements through real Linux TCP clients and recorders.

The room runs to the last deadline plus one. Receivers consume its downstream
bytes in order, then one synthetic end event requests a save. Upstream writes
do not drive the room. Delay controls move only the arrival ticks of the two
DestroyObstacle frames. Clock, entropy, socket and Godot files are scripted.
"""

import argparse
import gc
import gzip
import json
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE

import shot_settlement_order as order
from function_fire_batches import install
from game_client_oracle import HIGH
from linux_oracle import LinuxOracle, REF_DIR, SHA256, emu
from player_machine import DI, SI, SP, XMM0, player_elf_machines
from result_authority import frames
from room_recorder_pair import RecorderPeer
from result_authority_player import OriginalPeer, return_sites, subscriber_maps
from room_recorder_pair import files
from server_connection_oracle import frame

ASK = "QueueDestroyObstacle"
DIG = "DestroyObstacle"
END = frame("GameStateInfo", game_state="EndingGame")
MGR = "::GraphwarObstacleManager>::"

# Inject two known wall pixels on the last two boards, on both sides.
CASES = (1, 3, 4)
ORDERS = {2: "OT", 77: "TO"}  # obstacle and transport callbacks
DELAYS = ((0, 0), (0, 1), (1, 1), (1, 44), (-1, -1))


def bitmap(m, terrain):
    arc = m.rq(terrain + 24)
    assert m.rq(arc + 40) == 600_000 and m.u32(arc + 16) == 0
    return m.rd(m.rq(arc + 32), 600_000)


def downstream(path, case):
    seed, (text, other), cells, _, _, _ = case
    gc.collect()
    r = order.Room(path, seed, cells)
    first = r.a.managers[12]
    second = r.b.manager("obstacle_manager")

    def image():
        raw = bitmap(r.a, first)
        assert bitmap(r.b, second) == raw
        return raw

    before = image()
    r.step(order.shoot(90, text))
    r.step(order.shoot(93, other))
    r.snapshot = order.results(r.a)
    assert r.snapshot == order.results(r.b)
    assert not r.step() and r.a.waiting() == r.b.waiting() == [89]
    assert order.results(r.a) == r.snapshot == order.results(r.b)
    deadlines = order.check_batch(r, case, r.step(order.ACK))
    assert len(r.execute) == 2 and image() == before
    after = {}
    for t in range(10, max(deadlines) + 2):
        due = deadlines.get(t, {})
        actual = r.step()
        assert actual == [e for ev in due.values() for e in ev]
        if order.HOLE in due:
            after[t] = image()
    assert all(e["DestroyObstacle"]["radius"] == 0.5 for t in after for e in frames(r.wire[t - 1]))
    return r.wire, before, after


def pending(m, obstacle):
    result = {}
    for b in LinuxOracle.buckets(m, obstacle + 32, 32):
        t, cap, p, n = unpack("<I4xQQQ", m.rd(b, 32))
        assert t not in result and 0 < n <= cap and n <= 2
        result[t] = [m.rd(p + 24 * i, 24) for i in range(n)]
    assert len(result) == m.rq(obstacle + 56)
    return result


def connect(path, seed):
    gc.collect()
    if path:
        m = RecorderPeer(path, seed)
        m.pc, m.remote_pc = m.next_tick, m.remote
        obstacle = m.managers[12]
    else:
        m = OriginalPeer(seed)
        m.pc, m.remote_pc = 0x518240, 0x3E2830
        m.invoke = m.invoke_sparse
        obstacle = m.registry[11][3] + 24
    rec, cb, _ = install(m, path)
    if not path:
        assert cb == 0x3D4FA0
    saved, counts = files(m, path, rec)
    return m, rec, saved, counts, obstacle


class Changes:
    def __init__(self, m, obs, path, *, collect_incoming=True):
        # The table is sampled after adding the recorder subscriptions.
        ids = []
        (tick_table,) = [e for e in LinuxOracle.buckets(m, m.handler + 8, 56) if m.rq(e) == 0]
        for slot in LinuxOracle.buckets(m, tick_table + 8, 24):
            receiver = m.rq(m.rq(slot + 8)) + 24
            if receiver in (m.conn, obs):
                assert m.u32(slot) == (3 if receiver == m.conn else 51)
                ids.append("T" if receiver == m.conn else "O")
        self.order = "".join(ids)
        self.frames = []
        self.acks = []
        self.suppressed = []
        self.scheduled = []
        self.paints = []
        self.active = None
        self.m = m
        self.arc = m.rq(obs + 24)
        self.cells = m.rq(self.arc + 32)
        assert self.mask() == b"\xff" * 600_000
        dig = m.pick(MGR + "destroy_obstacle") if path else 0x3F1B30
        returns = return_sites(m, dig) if path else [0x3F1C2F]
        tick = m.pick(MGR + "handle_tick_event") if path else 0x3F1D30
        tcp = (
            m.pick("::GraphwarClientConnectionHandler<std::net::tcp::TcpStream>>::tick")
            if path
            else 0x459F20
        )

        def enter(u, *_):
            assert self.active is None and u.reg_read(DI) == obs
            arg = m.rd(u.reg_read(SI), 16) + pack("<Q", u.reg_read(XMM0) & ((1 << 64) - 1))
            sp = u.reg_read(SP)
            ret = m.rq(sp)
            # Cross-check callback ownership against actual original return addresses.
            source = self.frames[-1]
            if not path:
                assert ret == {"O": 0x3F1DD5, "T": 0x3E43B6}[source]
            self.active = (sp, ret, arg, self.mask(), source)

        def leave(u, *_):
            sp, ret, arg, before, source = self.active
            assert u.reg_read(SP) == sp and m.rq(sp) == ret
            self.paints.append((m.u32(m.tick + 64), source, arg, before, self.mask()))
            self.active = None

        def remote(u, *_):
            p = u.reg_read(DI)
            if path and collect_incoming:
                m.incoming.append(m.rd(p, 72))
            # Inspect the decoded 24-byte circles, not Python re-parses of decimal text.
            if m.rq(p) == HIGH + 42:
                self.scheduled.append((m.u32(p + 32), m.rd(p + 8, 24)))
            if m.rq(p) == HIGH + 41:
                self.acks.append((m.u32(m.tick + 64), m.rd(p + 8, 24), pending(m, obs)))

        def visit(u, pc, *_):
            self.frames.append("O" if pc == tick else "T")

        for pc, fn in [
            (dig, enter),
            (tick, visit),
            (tcp, visit),
            (m.remote_pc, remote),
            *((p, leave) for p in returns),
        ]:
            m.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)
        if not path:
            assert 0x3E2F95 not in m.hook_funcs
            m.trace(0x3E2F95, lambda *_: self.suppressed.append(len(self.acks) - 1))
        m.uc.ctl_flush_tb()

    def mask(self):
        m = self.m
        assert m.rq(self.arc + 40) == 600_000 and m.u32(self.arc + 16) == 0
        assert m.rq(self.arc + 32) == self.cells
        return m.rd(self.cells, 600_000)


def packets(wire, delays):
    """Split only at original frame boundaries, even for the two-way tie."""
    plan = {3: b"".join(wire[:3])}
    due = []
    for t, data in enumerate(wire[3:], 4):
        while data:
            n = int.from_bytes(data[:2], "big") + 2
            part, data = data[:n], data[n:]
            (event,) = frames(part)
            arrival = t
            if DIG in event:
                arrival += delays[len(due)]
                due.append(t)
            plan[arrival] = plan.get(arrival, b"") + part
    assert len(due) == 2
    assert b"".join(plan[t] for t in sorted(plan)) == b"".join(wire)
    # The server has not ended the game. Only this final input is synthetic.
    plan[max(len(wire), max(plan)) + 1] = END
    return plan, due


def shape(data):
    return pack("<ddd", data["pos_x"], data["pos_y"], data["radius"])


def collision_site(m, path):
    if path and getattr(m, "_legacy", False):
        from history_recording_pair import arm_owner

        return m.one(arm_owner("GraphwarObstacleManager") + "::is_obstacle")
    else:
        return m.pick(MGR + "is_obstacle") if path else 0x3F15B0


def queries(m, path, obs, areas, mask):
    """Ask the guest about both centers and every pixel in their outer rings."""
    xy = m.alloc(16)
    hit = collision_site(m, path)
    values = {}
    for _, area in areas:
        x, y, r = unpack("<ddd", area)
        px, py = int(x * 1000 / 50 + 500), int(y * 1000 / 50 + 300)
        assert r == 0.5
        for dy in range(-10, 11):
            for dx in range(-11, 12):
                sq = dx * dx + dy * dy
                if sq and not 100 < sq <= 121:
                    continue
                i = (dy + py) * 1000 + dx + px
                assert 0 <= i < len(mask) and i not in values
                m.wr(xy, pack("<dd", (i % 1000 - 499.5) / 20, (i // 1000 - 299.5) / 20))
                values[i] = m.invoke(hit, obs, xy) & 255
                assert values[i] == (mask[i] != 255)
                if sq == 0:
                    assert not values[i]
    assert 0 in values.values() and 1 in values.values()
    return values


def verify(changes, due, delays, events):
    assert [t for t, _ in changes.scheduled] == due
    assert len(changes.acks) == len(due)
    assert len(set(raw for _, raw in changes.scheduled)) == 2
    expected = []
    skipped = []
    for i, ((t, raw), offset, (arrival, ack, queued)) in enumerate(
        zip(changes.scheduled, delays, changes.acks, strict=True)
    ):
        assert t + offset == arrival and ack == raw
        # The transport either sees this complete entry or runs after removal.
        found = ack in queued.get(t, [])
        assert found == (offset < 0 or (offset == 0 and changes.order == "TO"))
        expected.append((t, "O", raw))
        if found:
            skipped.append(i)
        else:
            expected.append((arrival, "T", raw))
    expected.sort(key=lambda entry: (entry[0], changes.order.index(entry[1])))
    assert [(t, src, raw) for t, src, raw, *_ in changes.paints] == expected
    assert [(t, area) for t, _, area in expected] == events
    return skipped


def recording(data, events, areas, starts, shooters):
    log = [json.loads(line) for line in gzip.decompress(data).splitlines()]
    assert log[-1]["event"] == frames(END)[0]
    assert not any(ASK in e["event"] for e in log)
    lines = [(e["tick"], shape(e["event"][DIG])) for e in log if DIG in e["event"]]
    assert lines == events
    explosions = [
        (d["start_tick"], pack("<dd", d["pos_x"], d["pos_y"]))
        for e in log
        if (d := e["event"].get("EffectInfo")) and d["effect_type"] == "ExplosionEffect"
    ]
    # Queue order 94, 91 differs from the activation order on the first two boards.
    centers = {owner: raw[:16] for owner, (_, raw) in zip((94, 91), areas, strict=True)}
    assert explosions == list(zip(starts, [centers[s] for s in shooters], strict=True))


def follow(path, seed, transcript, case, delays):
    wire, initial, server = transcript
    cells = order.CASES[case][2]
    plan, due = packets(wire, delays)
    assert due == {1: [100, 104], 3: [86, 172], 4: [180, 180]}[case]
    m, rec, saved, counts, obs = connect(path, seed)
    changes = Changes(m, obs, path)
    assert changes.order == ORDERS[seed]
    assert subscriber_maps(m)[0][0] == (seed + 4, 45678)
    events = []
    for t in range(3, max(plan) + 1):
        data = plan.get(t, b"")
        changes.frames.clear()
        row = m.step_wire(data, None) if path else m.step(data=data)
        assert row["tick"] == t and row["connected"] and row["id"] == 89
        assert list(map(tuple, row["remote"])) == list(map(tuple, frames(data)))
        assert not any(m.bufs.values())
        assert "".join(changes.frames) == changes.order and changes.active is None
        if t == 5:
            if cells:
                # The two test pixels replace the map immediately before firing,
                # as on the corresponding room side of shot_settlement_order.
                mask = bytearray([255]) * 600_000
                for x, y in cells:
                    mask[y * 1000 + x] = 0
                m.wr(changes.cells, bytes(mask))
            assert changes.mask() == initial
        if t >= 9:
            remaining = {}
            for at, raw in changes.scheduled:
                if at > t:
                    remaining.setdefault(at, []).append(raw)
            assert pending(m, obs) == remaining
        events.extend((t, shape(e[DIG])) for e in row["events"] if DIG in e)
    skipped = verify(changes, due, delays, events)
    if not path:
        assert skipped == changes.suppressed
    (data,) = saved
    assert counts == [len(gzip.decompress(data).splitlines())] and m.rq(rec + 16) == 0
    starts = {1: [104, 100], 3: [173, 87], 4: [181, 181]}[case]
    shooters = [e["FunctionActive"]["owner_id"] for e in frames(wire[8]) if "FunctionActive" in e]
    assert shooters == ([94, 91] if case == 4 else [91, 94])
    assert tuple(owner for owner, _ in order.CASES[case][3]) == (94, 91)
    recording(data, events, changes.scheduled, starts, shooters)
    current = initial
    edits = []
    for t, src, raw, before, after in changes.paints:
        assert current == before
        n = sum(a != b for a, b in zip(before, after, strict=True))
        i = next(i for i, (_, area) in enumerate(changes.scheduled) if area == raw)
        if cells:
            assert n == int(src == "O")
        else:
            assert n == {"O": (163, 184), "T": (22, 27)}[src][i]
        current = after
        edits.append(n)
    assert current == changes.mask()
    if len(skipped) == 2:
        for t, mask in server.items():
            assert [post for at, _, _, _, post in changes.paints if t == at][-1] == mask
    # For transport first, acknowledgements at the same tick are skipped.
    if cells or len(skipped) == 2:
        assert current == server[due[-1]]
    else:
        assert current != server[due[-1]]
    hits = {}
    if case == 1 and delays == (0, 0):
        hits = queries(m, path, obs, changes.scheduled, current)
        assert changes.mask() == current
    return data, changes.paints, changes.acks, edits, hits


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", action="append", type=Path, required=True)
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    if set(player_elf_machines(args.player).values()) != {62}:
        p.error("expected Linux x86-64 players")
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    for case in CASES:
        transcript = downstream(args.player[0], order.CASES[case])
        for path in args.player[1:]:
            assert downstream(path, order.CASES[case]) == transcript
        wire, initial, server = transcript
        print(
            "case",
            case,
            sha256(b"".join(wire)).hexdigest(),
            sha256(initial).hexdigest(),
            [(t, sha256(mask).hexdigest()) for t, mask in server.items()],
        )
        for delays in DELAYS:
            runs = []
            for seed in ORDERS:
                expected = follow(None, seed, transcript, case, delays)
                for path in args.player:
                    actual = follow(path, seed, transcript, case, delays)
                    assert actual == expected
                data, paints, _, edits, hits = expected
                runs.append(expected)
                print(
                    "out",
                    case,
                    delays,
                    seed,
                    [(t, src) for t, src, *_ in paints],
                    edits,
                    len(gzip.decompress(data).splitlines()),
                    sha256(data).hexdigest(),
                    len(hits),
                )
            if case == 1 and delays == (0, 0):
                a, b = runs
                double = a[1][-1][-1]
                single = b[1][-1][-1]
                delta = {i for i, (u, v) in enumerate(zip(single, double, strict=True)) if u != v}
                assert len(delta) == 49 and len(a[-1]) == 118 and a[-1] == b[-1]
                assert all(0 < single[i] < double[i] < 255 and a[-1][i] == 1 for i in delta)
                print("ring", len(delta), len(a[-1]), "queries unchanged")
    print(
        "PASS",
        len(CASES),
        "boards",
        len(DELAYS),
        "schedules",
        len(ORDERS),
        "orders",
        len(args.player),
        "players",
    )


if __name__ == "__main__":
    main()
