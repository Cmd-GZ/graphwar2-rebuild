"""Observe a normal clock and an immediate skip on the very same saved rows.

Use a new offline backend for each path. FileAccess, wall time and the host
are substitutes. The event reader, replay controls and managers are guest code.
"""

import gc
from hashlib import sha256
import json
from struct import pack, unpack

from unicorn import UC_HOOK_CODE

from life_delivery_matrix import state
from player_machine import DI, SI, DX, XMM0
from replay_window_playback import Playback, Reader, T, TAGS


class Sample(Playback):
    def cursor(self):
        if not self.m.rq(self.backend):
            # No saved rows before the first checkpoint.
            assert not self.logs and self.lines[0]["tick"] == self.points[0]
            return None
        return super().cursor()

    def alive(self, u, *_):
        m = self.m
        assert u.reg_read(DI) == self.gsm and m.u32(self.gsm + 280) == 0
        self.decisions.append(("alive", *self.maps(), m.rq(self.queue + 48)))

    def finish_payload(self):
        """Check each stored stamp before a later row can overwrite or erase it."""
        pending = getattr(self, "pending_receipt", None)
        if pending is None:
            return
        self.pending_receipt = None
        n, label = pending
        batch = self.applied[n:]
        if label[0] not in ("life", "hole"):
            assert not batch
            return
        [(clock, actual)] = batch
        assert actual == label
        if label[0] == "life":
            live, stamps, delayed = state(self.m, self.life)
            assert live.get(label[1]) == 0 and not delayed
            assert stamps.get(label[1]) == clock

    def snapshot(self, op):
        self.finish_payload()
        row = super().snapshot(op)
        live, stamps, delayed = state(self.m, self.life)
        assert sorted(live.items()) == row["life"] and not delayed
        row["death"] = stamps
        return row

    def record(self, u, pc, *args):
        super().record(u, pc, *args)
        if args[-1] == "E":
            i = self.injected[-1][0]
            label = self.decoded[i][1]
            # Observe starts after the opening prefix has been dispatched.
            if hasattr(self, "applied"):
                self.finish_payload()
                self.pending_receipt = len(self.applied), label
            if label[0] == "hole":
                assert self.m.rd(u.reg_read(DI) + 8, 24) == pack("<QQQ", *label[1:])

    def observe(self):
        m = self.m
        obstacle = (
            m.manager("obstacle_manager") if self.rebuilt else m.registry[11][-1] + 24
        )
        self.applied = []

        def life(u, *_):
            assert u.reg_read(DI) == self.life and (u.reg_read(DX) & 0xFF) == 0
            self.applied.append(
                (m.u32(self.tick + 64), ["life", u.reg_read(SI) & 0xFFFFFFFF, False])
            )

        def carve(u, *_):
            assert u.reg_read(DI) == obstacle
            x, y = unpack("<QQ", m.rd(u.reg_read(SI), 16))
            radius = u.reg_read(XMM0) & ((1 << 64) - 1)
            self.applied.append((m.u32(self.tick + 64), ["hole", x, y, radius]))

        for fn, name, pc in (
            (life, "GraphwarLifeManager>::set_alive", 0x454B40),
            (carve, "GraphwarObstacleManager>::destroy_obstacle", 0x3F1B30),
        ):
            addr = m.pick("::" + name) if self.rebuilt else pc
            m.uc.hook_add(UC_HOOK_CODE, fn, begin=addr, end=addr)
        m.uc.ctl_flush_tb()


def verify(logs, applied, projection, seek):
    """Check each sampled boundary in the controlled two-checkpoint playback."""
    if not __debug__:
        raise RuntimeError("receipt playback requires assertions")
    rows = projection["decoded"]
    (prefix,) = (
        i for i, (_, x) in enumerate(rows) if x == ["state", "ExecutingResults"]
    )
    begin, end = rows[prefix][0], rows[-1][0]
    offset = rows[0][0] if prefix else 0
    first = sum(tick <= begin for tick, _ in rows)
    assert 0 < begin < end <= 1_000_000
    assert rows[-1][1] == ["state", "EndingGame"]
    assert len(logs) == 5 + (0 if seek else end - begin)
    assert all(type(t) is int for t, _ in rows)
    assert all(a[0] <= b[0] for a, b in zip(rows, rows[1:]))
    tags = dict(
        state=TAGS["GameStateInfo"],
        life=TAGS["LifeInfo"],
        remove=TAGS["EntityRemoved"],
        hole=TAGS["DestroyObstacle"],
    )
    for _, event in rows:
        kind = event[0]
        if kind in ("life", "remove"):
            assert type(event[1]) is int and 0 <= event[1] < 2**32
            assert len(event) == (2 if kind == "remove" else 3)
        if kind == "hole":
            assert len(event) == 4 and all(
                type(v) is int and 0 <= v < 2**64 for v in event[1:]
            )
    assert rows[-2][0] < end
    consumed = player_tick = 0
    live, death, expected, stamps = {}, {}, [], []
    removals = []

    def remove_pending():
        for key in removals:
            live.pop(key, None)
            death.pop(key, None)
        removals.clear()

    for k, row in enumerate(logs):
        opening = k == 0
        jump = seek and k == 2
        ending = k >= len(logs) - 2
        if opening:
            op, clock, tick, limit = "open", begin, begin, prefix
        elif k == 1:
            op, clock, tick, limit = "frame", begin, begin, first
        elif k == 2:
            op = "next" if jump else "toggle"
            clock = tick = end if jump else begin
            limit = len(rows) - 1 if jump else first
        elif ending:
            op, clock, tick, limit = "frame", end, end, len(rows)
        else:
            op, clock, tick = "frame", begin + k - 2, begin + k - 3
            limit = consumed
            while limit < len(rows) and rows[limit][0] <= tick:
                limit += 1
        for field in ("clock", "tick", "state", "elapsed", "base", "ns", "turn"):
            assert type(row[field]) is int, (op, field)
        for field in ("cursor", "frozen", "winner"):
            assert row[field] is None or type(row[field]) is int, (op, field)
        assert row["op"] == op and row["clock"] == clock and row["tick"] == tick
        assert row["cursor"] == (limit - 1 if limit else None)
        assert row["ranges"] == (
            [(0, begin)] if opening else [(first, end)] if jump else []
        )
        assert row["calls"] == (
            ["next", "I"]
            if opening or jump
            else ["P", "C"]
            if op == "frame"
            else ["toggle"]
        )
        assert row["frozen"] == (0 if seek or k < 2 else None)
        assert row["elapsed"] == (clock - offset) * T
        assert row["base"] == -(clock - offset if seek else begin - offset) * T
        assert row["ns"] == (0 if seek else (clock - begin) * (T + 1))
        assert row["queues"] == [
            1 if ending else first - prefix if k == 1 or op == "toggle" else 0,
            0,
        ]
        assert not row["team"] and row["turn"] == 0
        assert row["winner"] == (2 if ending else None)
        assert row["state"] == (
            int(rows[0][1] == ["state", "Setup"]) if opening else 6 if ending else 5
        )
        batch = []
        for i in range(consumed, limit):
            at, event = rows[i]
            kind = event[0]
            batch.append((i, tags[kind], player_tick))
            if opening or jump:
                player_tick = at
            if opening:
                assert at == begin - 1
                if kind == "life":
                    assert event[2] is True
                    live[event[1]] = 1
                else:
                    assert i == 0 and event == ["state", "Setup"]
            elif kind == "remove":
                removals.append(event[1])
            elif kind in {"life", "hole"}:
                when = rows[i - 1][0] if jump else at
                expected.append((when, event))
                if kind == "life":
                    assert event[2] is False
                    stamps.append(when)
                    live[event[1]] = 0
                    death[event[1]] = when
            else:
                assert i in (prefix, len(rows) - 1)
            if jump:
                remove_pending()
        if jump or tick < clock:
            remove_pending()
        assert row["events"] == batch
        consumed, player_tick = limit, tick
        pairs = sorted(live.items())
        assert row["life"] == pairs and row["death"] == death
        decision = [("alive", pairs, [], 1), ("result", 2)]
        assert row["decisions"] == (decision if k == len(logs) - 2 else [])
    assert applied == expected
    got = projection["seek" if seek else "step"]
    assert all(type(t) is int for t in got) and got == stamps


def play(path, source, blob, projection, seek):
    sample = Sample(path)
    rows = sample.decoded = projection["decoded"]
    (begin,) = [t for t, event in rows if event == ["state", "ExecutingResults"]]
    end = rows[-1][0]
    sample.load_expected(source, blob, len(rows), [begin, end], [end])
    sample.observe()
    sample.step("frame")
    if seek:
        sample.step("next")
    else:
        sample.step("toggle")
        for _ in range(end - begin):
            sample.step("frame", T + 1)
    sample.step("frame")
    sample.step("frame")
    verify(sample.logs, sample.applied, projection, seek)
    payload = json.dumps(
        (sample.logs, sample.applied), separators=(",", ":"), sort_keys=True
    )
    return len(sample.logs), sha256(payload.encode("ascii")).hexdigest()


def trial(path, windows):
    source = Reader(path)
    for index, packed, projection in windows:
        digests = []
        for seek in (False, True):
            gc.collect()
            try:
                digests.append(play(path, source, packed, projection, seek))
            except Exception as cause:
                raise RuntimeError(f"failed on save {index}, seek={seek}") from cause
        yield index, digests
