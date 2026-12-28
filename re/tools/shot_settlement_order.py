#!/usr/bin/env python3
"""Compare a simultaneous turn from the stored solver vector to delivery.

Use real inputs on the generated board first. The tie controls replace just the
guest mask and, optionally, exchange two installed Tick closures in memory.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
from types import SimpleNamespace

from unicorn import UC_HOOK_CODE

from evolutionator_oracle import ScoringCases
from linux_oracle import REF_DIR, SHA256, LinuxOracle, emu
from player_machine import DI, SI, player_elf_machines
from game_client_oracle import HIGH
from skin_effect_window import ACK, Link, shoot

LIFE, HOLE = 64, 65
SITES = {LIFE: (0x45DDA0, 0x454730), HOLE: (0x4009D0, 0x3F2460)}
# First hash word, formulae, optional mask cells, ordered stops, hits, path lengths.
TIED = ((179, 304), (737, 316))
DUEL = ("0.02x", "-0.02x")
CASES = (
    (77, ("0.02x", "0"), (), ((94, 950),), ((95, 3022),), (4426, 951)),
    (77, ("0.2x", "0"), (), ((94, 950), (91, 1071)), (), (1072, 951)),
    (123, DUEL, (), (), ((91, 3022), (94, 3022)), (3983, 4426)),
    (
        77,
        ("0.02x", "0"),
        ((755, 317), (559, 564)),
        ((94, 539), (91, 3119)),
        ((95, 3022),),
        (3120, 540),
    ),
    (
        123,
        DUEL,
        ((116, 303), (800, 318)),
        ((94, 3359), (91, 3359)),
        ((91, 3022), (94, 3022)),
        (3360, 3360),
    ),
    (38, DUEL, TIED, ((95, 3023), (91, 3023)), ((91, 3022), (95, 3022)), (3024, 3024)),
    (54, DUEL, TIED, ((95, 3023), (91, 3023)), ((91, 3022), (95, 3022)), (3024, 3024)),
)


def results(m):
    # This decoder reads only the active fields of each 32-byte variant.
    view = SimpleNamespace(rq=m.rq, rd=m.rd)
    ScoringCases.read_results(view, m.gsm + 48)
    paths = {}
    for i, ev in enumerate(view.events):
        if ev[0] == "path":
            buf = m.rq(m.rq(m.gsm + 56) + 32 * i + 8)
            assert ev[1] not in paths
            paths[ev[1]] = m.rd(buf, ev[2] * 16)
    return view.events, view.flips, paths


def tick_slots(m, life, obstacle, original):
    (bucket,) = [b for b in LinuxOracle.buckets(m, m.handler + 8, 56) if m.rq(b) == 0]
    slots = {}
    for b in LinuxOracle.buckets(m, bucket + 8, 24):
        key = m.u32(b)
        if key not in SITES:
            continue
        capture, table = unpack("<QQ", m.rd(b + 8, 16))
        size, align, once, body = unpack("<4Q", m.rd(table + 8, 32))
        assert (size, align) == (8, 8)
        assert m.rq(capture) + 24 == {LIFE: life, HOLE: obstacle}[key]
        if original:
            assert (once, body) == SITES[key]
        assert key not in slots
        slots[key] = b, capture, body
    assert set(slots) == set(SITES)
    return slots


class Room(Link):
    def __init__(self, path, seed, cells):
        super().__init__(seed, path)
        self.delivery = {}
        self.watch(self.a, self.a.managers[11], self.a.managers[12], cells)
        self.watch(
            self.b, self.b.manager("life_manager"), self.b.manager("obstacle_manager"), cells
        )
        assert tuple(self.delivery[self.a][0]) == tuple(self.delivery[self.b][0])
        self.snapshot = None

    def watch(self, m, life, obstacle, cells):
        slots = tick_slots(m, life, obstacle, m is self.a)
        visits = []
        self.delivery[m] = slots, visits
        for key, (_, capture, body) in slots.items():

            def visit(u, pc, size, data):
                expected, k = data
                assert u.reg_read(DI) == expected
                event = u.reg_read(SI)
                assert m.rq(event) == HIGH and m.u32(event + 8) == self.now
                visits.append((self.now, k))

            m.uc.hook_add(UC_HOOK_CODE, visit, (capture, key), begin=body, end=body)
        m.uc.ctl_flush_tb()
        if cells:
            mask = bytearray([255]) * 600_000
            for col, row in cells:
                mask[row * 1000 + col] = 0
            arc = m.rq(obstacle + 24)
            assert m.rq(arc + 40) == len(mask) and m.u32(arc + 16) == 0
            m.wr(m.rq(arc + 32), bytes(mask))

    def entry(self, uc, pc, width, m):
        super().entry(uc, pc, width, m)
        assert results(m) == self.snapshot

    def scheduled(self, swap):
        slots, _ = self.delivery[self.a]
        if swap:
            # Only swap the closure pairs, keeping keys, buckets and all deadlines.
            for m, (table, _) in self.delivery.items():
                a, b = (table[key][0] + 8 for key in SITES)
                left, right = m.rd(a, 16), m.rd(b, 16)
                m.wr(a, right)
                m.wr(b, left)
            return tuple(reversed(slots))
        return tuple(slots)


def timing(index):
    return 9 + 60 + index // 30


def point(x, y):
    return dict(pos_x=x, pos_y=y)


def check_batch(r, case, batch):
    _, _, _, stops, hits, lengths = case
    records, flips, paths = r.snapshot
    roster = [ev["TurnInfo"]["soldier_id"] for ev in r.opening if "TurnInfo" in ev]
    assert list(paths) == roster and flips == [i > 92 for i in roster]
    assert tuple(len(p) // 16 for p in paths.values()) == lengths
    expected_order = ["obstacle"] * len(stops) + ["hit"] * len(hits)
    expected_order += ["miss"] * (6 - len(hits)) + ["path"] * 2
    assert [record[0] for record in records] == expected_order
    for name, facts in (("obstacle", stops), ("hit", hits)):
        assert tuple((e[1], e[2]) for e in records if e[0] == name) == facts
    pos = {ev["PosInfo"]["entity_id"]: ev["PosInfo"] for ev in r.opening if "PosInfo" in ev}
    by_tick = {}

    def expect(t, key, event):
        by_tick.setdefault(t, {}).setdefault(key, []).append(event)

    published = []
    ident = 97
    for i, (owner, index) in enumerate(stops):
        last = paths[owner][-16:]
        assert len(paths[owner]) == (index + 1) * 16
        assert last == pack("<QQ", *(int(word, 16) for word in records[i][3:]))
        area = dict(point(*unpack("<dd", last)), radius=0.5)
        published.append({"QueueDestroyObstacle": dict(area, tick=timing(index))})
        expect(timing(index), HOLE, {"DestroyObstacle": area})
    for victim, index in hits:
        t = timing(index)
        center = point(pos[victim]["pos_x"], pos[victim]["pos_y"])
        published.append({"LifeQueuedDeath": dict(entity_id=victim, tick=t)})
        published.append(
            {"EffectInfo": dict(center, effect_id=ident, start_tick=t, effect_type="DeathEffect")}
        )
        ident += 1
        expect(t, LIFE, {"LifeInfo": dict(entity_id=victim, alive=False)})
    for owner, path in paths.items():
        published.append({"FunctionActive": dict(owner_id=owner, active_tick=timing(0))})
        end = point(*unpack("<dd", path[-16:]))
        published.append(
            {
                "EffectInfo": dict(
                    end,
                    effect_id=ident,
                    start_tick=timing(len(path) // 16),
                    effect_type="ExplosionEffect",
                )
            }
        )
        ident += 1
    published.append({"GameStateInfo": {"game_state": "ExecutingResults"}})
    assert batch == published, (batch, published)
    return by_tick


def run(path, case, swap=False):
    seed, (a, b), cells, stops, hits, lengths = case
    r = Room(path, seed, cells)
    r.step(shoot(90, a))
    r.step(shoot(93, b))
    r.snapshot = results(r.a)
    assert r.snapshot == results(r.b)
    assert r.step() == [] and r.a.waiting() == r.b.waiting() == [89]
    assert r.snapshot == results(r.a) == results(r.b)
    batch = r.step(ACK)
    assert len(r.execute) == 2 and r.a.rq(r.a.gsm + 64) == r.b.rq(r.b.gsm + 64) == 0
    by_tick = check_batch(r, case, batch)
    # A timer-sorted stream would put both deaths before the two later holes.
    if stops and hits and hits[0][1] // 30 < stops[0][1] // 30:
        changed = batch[2:6] + batch[:2] + batch[6:]
        assert len(stops) == len(hits) == 2 and changed != batch
        try:
            check_batch(r, case, changed)
        except AssertionError as error:
            assert error.args == ((changed, batch),)
        else:
            raise AssertionError("accepted reordered announcements")
    initial = tuple(r.delivery[r.a][0])
    if cells == TIED:
        assert initial == {38: (LIFE, HOLE), 54: (HOLE, LIFE)}[seed]
        assert set(by_tick) == {169} and set(by_tick[169]) == {LIFE, HOLE}
    order = r.scheduled(swap)
    for t in range(10, max(by_tick) + 2):
        due = by_tick.get(t, {})
        want = [event for key in order for event in due.get(key, ())]
        actual = r.step()
        assert actual == want, (t, actual, want)
    expected = [(t, k) for t in range(6, r.now + 1) for k in (initial if t <= 9 else order)]
    for _, visits in r.delivery.values():
        assert visits == expected, (len(visits), len(expected), visits[-4:])
    print(
        seed,
        a,
        b,
        cells or "generated",
        "stops",
        stops,
        "hits",
        hits,
        "paths",
        lengths,
        "callbacks",
        order,
        "through",
        r.now,
        "s2c",
        sha256(b"".join(r.wire)).hexdigest(),
    )
    return r.wire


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
    for path in args.player:
        tie = {}
        for case in CASES:
            wire = run(path, case)
            gc.collect()
            if case[2] == TIED:
                swapped = run(path, case, True)
                gc.collect()
                assert wire[:168] == swapped[:168] and wire[169:] == swapped[169:]
                assert wire[168] != swapped[168]
                tie[case[0]] = (wire[168], swapped[168])
        assert tie[38] == tie[54][::-1]
    print(
        "Three turns on generated boards, four on controlled masks and two callback reversals per player"
    )


if __name__ == "__main__":
    main()
