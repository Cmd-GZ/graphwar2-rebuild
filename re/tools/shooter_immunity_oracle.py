#!/usr/bin/env python3
"""Count Linux 2.0.60 shot-owner exclusions, from cmp to the actual JE successor.

Real room cases use the existing offline 22-module server driver with read-only
probes. Only the separate synthetic case changes sampler output in emulated RAM.
"""

import gc
import math
import struct

from unicorn.x86_const import UC_X86_REG_ECX, UC_X86_REG_EFLAGS, UC_X86_REG_R12D, UC_X86_REG_RSP

from evolutionator_oracle import Evolutionator
from linux_oracle import ROOT, fixture_mode, jsonl
from room_cycle_oracle import Room, words

OUT = ROOT / "fixtures/shooter_immunity_truth.jsonl"
CURVE = "20*(x+4)*(0.4-(x+4))"
# cmp site -> (target register, JE, skip successor, non-owner successor)
SITES = {
    0x3C4452: (UC_X86_REG_ECX, 0x3C4456, 0x3C4640, 0x3C445C),
    0x3C3E81: (UC_X86_REG_R12D, 0x3C3E86, 0x3C3E30, 0x3C3E88),
}


def intervals(raw, center):
    """Inclusive sample ranges inside the shooter's disc, independent of hit resolution."""
    cx, cy, radius = center
    spans = []
    for i, (x, y) in enumerate(struct.iter_unpack("<dd", raw)):
        if math.hypot(x - cx, y - cy) < radius:
            if spans and spans[-1][1] == i - 1:
                spans[-1][1] = i
            else:
                spans.append([i, i])
    return spans


class OwnerTrace:
    def __init__(self, vm, units):
        self.vm, self.units = vm, units
        self.paths = []
        self.next_pc = None
        vm.trace(0x3C3DCE, self.begin_path)
        for cmp_pc, (_, jump, skip, other) in SITES.items():
            for pc in (cmp_pc, jump, skip, other):
                vm.trace(pc, self.observe)

    def begin_path(self, uc, _):
        self.finish()
        sp = uc.reg_read(UC_X86_REG_RSP)
        vec = self.vm.rq(sp + 0x198)
        owner, length = self.vm.u32(vec + 24), self.vm.rq(vec + 16)
        assert owner == self.vm.u32(sp + 0x40) and length == self.vm.rq(sp + 8) < 100_000
        raw = self.vm.rd(self.vm.rq(vec + 8), length * 16) if length else b""
        if raw:
            assert struct.unpack_from("<dd", raw) == self.units[owner][:2]
        self.paths.append(
            dict(owner=owner, length=length, inside=intervals(raw, self.units[owner]), comparisons=[])
        )

    def observe(self, uc, pc):
        # The skip labels also serve as general loop tails. Only count a successor
        # immediately after a traced JE, never a visit to the label on its own.
        if self.next_pc is None:
            if pc not in SITES:
                return
            path = self.paths[-1]
            assert bool(path["length"]) == (pc == 0x3C4452)
            reg, jump, _, _ = SITES[pc]
            sp = uc.reg_read(UC_X86_REG_RSP)
            assert self.vm.u32(sp + 0x40) == path["owner"]
            self.site = pc
            self.target = uc.reg_read(reg)
            self.next_pc = jump
            return
        assert pc == self.next_pc
        _, jump, skip, other = SITES[self.site]
        if pc == jump:
            zf = bool(uc.reg_read(UC_X86_REG_EFLAGS) & 0x40)
            assert zf == (self.target == self.paths[-1]["owner"])
            self.next_pc = skip if zf else other
        else:
            self.paths[-1]["comparisons"].append([hex(self.site), self.target, hex(pc)])
            self.next_pc = None

    def finish(self):
        assert self.next_pc is None
        if self.paths:
            path = self.paths[-1]
            assert sorted(row[1] for row in path["comparisons"]) == sorted(self.units)
            assert [
                row[1] for row in path["comparisons"] if int(row[2], 16) == SITES[int(row[0], 16)][2]
            ] == [path["owner"]]


def room_case(name, target, text="0", *, wall=False, both=False, ode=False, seed=77, omit=False):
    g = Room(False, ode, False, 0.0, 0, omit_pos=omit, both=both, seed=seed)
    units = {74: target}
    if not omit:
        units[71] = (-4.0, 0.0, 0.5)
    for sid, (x, y, radius) in units.items():
        stream = g.step(26, struct.pack("<dddI", x, y, radius, sid))["stream"]
        assert stream == [dict(PosInfo=dict(entity_id=sid, pos_x=x, pos_y=y, radius=radius))]
    if wall:
        g.step(40, struct.pack("<ddd", -4.0, 0.0, 0.1))
    initial = g.snapshot_room()
    trace = OwnerTrace(g, units)
    if both:
        for cid, pid in ((11, 70), (12, 73)):
            g.client_request(cid, 34, g.string(text) + words(pid))
            g.client_request(cid, 32, words(pid))
        g.finish_cycle(12)
    else:
        g.turn_cycle(False, text)
    trace.finish()
    assert len(g.configs) == 1
    shots = next((s["after"]["shots"] for s in g.steps if s["after"]["shots"]), [])
    assert all(not s["after"]["shots"] or s["after"]["shots"] == shots for s in g.steps)
    assert [event[1:3] for event in shots if event[0] == "path"] == [
        [path["owner"], path["length"]] for path in trace.paths
    ]
    assert sorted(p["owner"] for p in trace.paths) == ([] if omit else [71, 74] if both else [71])
    events = [e for s in g.steps for e in s["stream"]]

    def pick(tag):
        return [e[tag] for e in events if tag in e]

    hits = [s[1:] for s in shots if s[0] == "hit"]
    scheduled = [[e["entity_id"], e["tick"]] for e in pick("LifeQueuedDeath")]
    deaths = [e["entity_id"] for e in pick("LifeInfo") if not e["alive"]]
    assert scheduled == [[target_id, 60 + index // 30] for target_id, index in hits]
    assert sorted(deaths) == sorted(t for t, _ in hits)
    blasts = [e for e in pick("EffectInfo") if e["effect_type"] == "ExplosionEffect"]
    digs = pick("DestroyObstacle")
    assert len(blasts) == len(trace.paths)
    if wall:
        assert [s[1:3] for s in shots if s[0] == "obstacle"] == [[71, 0]]
        assert digs == [dict(pos_x=-4.0, pos_y=0.0, radius=0.5)]
        assert pick("QueueDestroyObstacle") == [dict(**digs[0], tick=60)]
        assert [(b["pos_x"], b["pos_y"], b["start_tick"]) for b in blasts] == [(-4.0, 0.0, 60)]
        assert trace.paths[0]["length"] == 1
        if target[1] >= target[2]:
            (distance,) = struct.unpack("<Q", struct.pack("<d", target[1]))
            assert ["miss", 71, 74, distance] in shots and not hits
        else:
            assert hits == [[74, 0]]
    else:
        assert not digs
    if text == CURVE:
        assert trace.paths[0]["inside"] == [[0, 50], [133, 194]]
        assert hits == [[74, 0 if target[0] == -4.0 else 160]]
    if both:
        assert sorted(hits) == [[71, 801], [74, 801]]
    if omit:
        assert not shots
    return dict(
        name=name,
        mode="room",
        target=target,
        shooter=units.get(71),
        wall_x=-4.0 if wall else None,
        wall=0.1 if wall else 0.0,
        both=both,
        ode=ode,
        seed=seed,
        start=0,
        omit_pos=omit,
        paths=trace.paths,
        initial=initial,
        steps=g.steps,
    )


def synthetic_empty():
    """Force an empty Vec at the sampler return in a separate direct calculator call."""
    vm = Evolutionator()
    units = ((101, 0.0, 0.0, 0.5, 0), (102, 1.0, 0.0, 0.5, 1))
    trace = OwnerTrace(vm, {k: (x, y, r) for k, x, y, r, _ in units})
    lengths = []

    def empty(uc, _):
        slot = uc.reg_read(UC_X86_REG_RSP) + 0xC0
        lengths.append(vm.rq(slot))
        assert 0 < lengths[-1] <= vm.rq(slot - 16)
        vm.wq(slot, 0)

    vm.trace(0x3C30C7, empty)
    row = vm.run("forced_empty", units=units, simultaneous=True, step=0.01)
    trace.finish()
    assert len(lengths) == len(trace.paths) == 1 and trace.paths[0]["length"] == 0
    assert row["events"] == [
        ["miss", 101, 102, "7fefffffffffffff"],
        ["path", 101, 0, "cbf29ce484222325"],
    ]
    return dict(
        name="forced_empty", mode="synthetic", before=lengths[0], paths=trace.paths, shots=row["events"]
    )


def cases():
    same = (-4.0, 0.0, 0.5)
    for name, target, options in [
        ("coincident", same, dict(text=CURVE)),
        ("reentry", (-3.25, -0.25, 0.5), dict(text=CURVE)),
        ("wall_inside", (-4.0, 0.49, 0.5), dict(wall=True)),
        ("wall_tangent", (-4.0, 0.5, 0.5), dict(wall=True)),
        ("wall_small", (-4.0, 0.45, 0.4), dict(wall=True)),
        ("invalid", same, dict(text="x/")),
        ("blank", same, dict(text=None)),
        ("no_position", same, dict(omit=True)),
    ]:
        gc.collect()
        row = room_case(name, target, **options)
        if name == "wall_inside":
            other = room_case(name, target, seed=1, **options)
            pair = row["steps"][6]["stream"]
            alt = other["steps"][6]["stream"]
            assert len(pair) == 3 and pair[0] == {"Tick": {"current_tick": 60}}
            assert "DestroyObstacle" in pair[1] and "LifeInfo" in pair[2]
            assert alt == [pair[0], pair[2], pair[1]]
            other["steps"][6]["stream"] = pair
            assert other["initial"] == row["initial"] and other["steps"] == row["steps"]
            row["steps"][6]["alternate"] = alt
        yield row
    for name, ode in [("cross_normal", False), ("cross_ode", True)]:
        orders = set()
        for seed in (1, 77):
            gc.collect()
            row = room_case(name, (4.0, 0.0, 0.5), both=True, seed=seed, ode=ode)
            orders.add(tuple(row["initial"]["pending"]))
            yield row
        assert orders == {(71, 74), (74, 71)}
    gc.collect()
    yield synthetic_empty()


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O for room and comparison checks")
    write = fixture_mode(__doc__)
    records = list(cases())
    for mode in ("room", "synthetic"):
        paths = [p for r in records if r["mode"] == mode for p in r["paths"]]
        comparisons = [c for p in paths for c in p["comparisons"]]
        skips = sum(int(c[2], 16) == SITES[int(c[0], 16)][2] for c in comparisons)
        print(f"{mode}: paths={len(paths)} comparisons={len(comparisons)} skips={skips}")
    jsonl(OUT, records, write)
