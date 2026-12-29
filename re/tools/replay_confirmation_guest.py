#!/usr/bin/env python3
"""Run joint death/crater schedules through Linux TCP clients and recorders.

All inputs are synthetic confirmations derived *after* inspection of the tape.
The outer start/end frames request setup and a save, even on excerpts. There
is no historical room, process timing, engine, socket or file I/O here.
"""

import argparse
from collections import Counter, defaultdict
from dataclasses import replace
import gc
import gzip
from hashlib import sha256
import json
import os
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_EFLAGS, UC_X86_REG_EBP
from bot_setup_delivery import install as persistent
import life_delivery_matrix as matrix
from player_machine import DI, SI, DX, SP, XMM0, player_elf_machines
import replay_confirmation_order as model
from replay_hole_delivery import pending
from result_authority import frames
from result_authority_player import subscriber_maps
from room_recorder_pair import files
from server_connection_oracle import frame

OUT = Path(__file__).resolve().parents[1] / "fixtures/replay_confirmation_guest.json"
SEED = {order: seed for seed, order in matrix.ORDERS.items()}
EXEC = frame("GameStateInfo", game_state="ExecutingResults")


def packet(slot, queue):
    if slot.kind == "L":
        if queue:
            return frame("LifeQueuedDeath", entity_id=slot.key, tick=slot.due)
        return frame("LifeInfo", entity_id=slot.key, alive=False)
    x, y = unpack("<dd", pack("<QQ", *slot.key))
    if queue:
        return frame("QueueDestroyObstacle", pos_x=x, pos_y=y, radius=0.5, tick=slot.due)
    return frame("DestroyObstacle", pos_x=x, pos_y=y, radius=0.5)


def packets(w, order, fresh, codec=None):
    send = packet if codec is None else codec.packet
    # A synthetic TickReply in setup sets the local counter. No resynchronizing
    # or skipping any step from execution through the cut or the end envelope.
    data = defaultdict(bytes)
    before = w.start - 1
    if fresh:
        data[before] += frame("NewConnection", connection_id=90)
    data[before] += matrix.START + frame("TickReply", current_tick=before)
    for s in w.slots:
        if s.kind == "L":
            data[before] += frame("LifeInfo", entity_id=s.key, alive=True)
        data[w.start] += send(s, True)
    data[w.start] += EXEC
    for t, entity in w.removals:
        data[t] += frame("EntityRemoved", entity_id=entity)
    arrivals = model.schedule(w, order)
    assert arrivals is not None
    for t, slot in arrivals:
        data[t] += send(slot, False)
    assert not ({t for t, _ in w.removals} & {t for t, _ in arrivals})
    # A controlled save after the observation interval, never within it.
    assert not any(s.due == w.end + 1 for s in w.slots)
    data[w.end + 1] += matrix.END
    assert min(data) == before and max(data) == w.end + 1
    return data


class Taps:
    def __init__(self, m, path, life, obs):
        self.order, self.calls, self.silent = [], [], []
        dispatch = {
            "L": ("::GraphwarLifeManager>::handle_tick_event", 0x454020),
            "O": ("::GraphwarObstacleManager>::handle_tick_event", 0x3F1D30),
            "T": ("::GraphwarClientConnectionHandler<std::net::tcp::TcpStream>>::tick", 0x459F20),
        }

        def hook(pc, fn):
            if not path:
                assert pc not in m.hook_funcs
            m.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)

        for mark, (symbol, addr) in dispatch.items():
            hook(m.pick(symbol) if path else addr, lambda *_, tag=mark: self.order.append(tag))

        def commit(u, kind, key):
            owner = self.order[-1]
            assert owner == kind or owner == "T"
            if not path:
                assert (
                    m.rq(u.reg_read(SP))
                    == {
                        ("L", "L"): 0x4540AF,
                        ("L", "T"): 0x3E443A,
                        ("O", "O"): 0x3F1DD5,
                        ("O", "T"): 0x3E43B6,
                    }[kind, owner]
                )
            self.calls.append((m.u32(m.tick + 64), kind, key, owner))

        def toggle(u, *_):
            assert u.reg_read(DI) == life
            if not (u.reg_read(DX) & 255):
                commit(u, "L", u.reg_read(SI) & 0xFFFFFFFF)

        def carve(u, *_):
            assert u.reg_read(DI) == obs
            assert u.reg_read(XMM0) & ((1 << 64) - 1) == 0x3FE0000000000000
            commit(u, "O", unpack("<QQ", m.rd(u.reg_read(SI), 16)))

        hook(m.pick("::GraphwarLifeManager>::set_alive") if path else 0x454B40, toggle)
        hook(m.pick("::GraphwarObstacleManager>::destroy_obstacle") if path else 0x3F1B30, carve)
        if not path:

            def ignored(u, *_):
                if u.reg_read(UC_X86_REG_EFLAGS) & 0x40:
                    self.silent.append((m.u32(m.tick + 64), "L", u.reg_read(UC_X86_REG_EBP)))

            hook(0x3E39A4, ignored)
            hook(0x3E2F95, lambda *_: self.silent.append((m.u32(m.tick + 64), "O", None)))
        m.uc.ctl_flush_tb()


def excerpt(data):
    keep = []
    for raw in gzip.decompress(data).splitlines(keepends=True):
        row = json.loads(raw)
        ((kind, value),) = row["event"].items()
        assert kind not in {"LifeQueuedDeath", "QueueDestroyObstacle"}
        if kind == "DestroyObstacle" or (kind == "LifeInfo" and not value["alive"]):
            keep.append(raw)
    return keep


def batches(games):
    groups = defaultdict(list)
    for group in games.values():
        groups[model.choose(group)].extend(group)
    for order, items in groups.items():
        # Reuse the machine until a pending cut, or reset for heap capacity.
        batch = []
        for w in items:
            batch.append(w)
            if len(batch) == 20 or w.cut:
                yield order, batch
                batch = []
        if batch:
            yield order, batch


def run(path, order, batch, totals, wires, checks, codec=None, capture=None):
    gc.collect()
    m, rec, life = matrix.connect(path, SEED[order])
    obs = m.managers[12] if path else m.registry[11][3] + 24
    saved, counts = files(m, path, rec)
    taps = Taps(m, path, life, obs)
    if not path:
        # Reuse the pinned ELF hooks over long runs.
        persistent(m)
        m.invoke_sparse = m.invoke
    before = subscriber_maps(m)[0]
    assert before[0] == (SEED[order] + 4, 45678)
    for index, w in enumerate(batch):
        plan = packets(w, order, index == 0, codec)
        taps.calls.clear()
        taps.silent.clear()
        seen = []
        for t in range(w.start - 1, w.end + 2):
            packet = plan.get(t, b"")
            wires.update(pack("<II", t, len(packet)) + packet)
            taps.order.clear()
            row = m.step_wire(packet, None) if path else m.step(data=packet)
            assert row["tick"] == t and row["connected"] and row["id"] == 90
            assert row["game"] == (1 if t < w.start else 5 if t <= w.end else 6)
            if codec is None:
                assert row["remote"] == frames(packet)
            else:
                codec.check_remote(packet, row["remote"])
            assert "".join(taps.order) == order
            for event in row["events"]:
                ((kind, value),) = event.items()
                if kind == "DestroyObstacle" or (kind == "LifeInfo" and not value["alive"]):
                    seen.append((t, *model.project(kind, value)))
            assert m.rq(rec - 8) == 0
            totals["ticks"] += 1
        assert len(saved) == index + 1 == len(counts)
        assert seen == w.stream
        assert excerpt(saved[-1]) == w.raw
        previous = set()
        wanted = []
        for t, k, key in seen:
            source = "T" if (k, key) in previous else k
            previous.add((k, key))
            wanted.append((t, k, key, source))
        assert taps.calls == wanted
        if not path:
            ignored = [
                (t, s.kind, s.key if s.kind == "L" else None)
                for t, s in model.schedule(w, order)
                if len(s.times) == 1
            ]
            assert taps.silent == ignored
        alive, stamp, deaths = matrix.state(m, life)
        holes = pending(m, obs)
        for s in w.slots:
            if s.kind != "L":
                continue
            # A removal can cancel a pending death or erase an existing stamp.
            # A later remote confirmation may insert the key again.
            gone = any(eid == s.key and (not s.times or t >= s.times[-1]) for t, eid in w.removals)
            assert alive.get(s.key) == (None if gone else int(not s.times))
            assert stamp.get(s.key) == (s.times[-1] if s.times and not gone else None)
        assert sorted((t, eid) for t, ids in deaths.items() for eid in ids) == sorted(
            (s.due, s.key) for s in w.slots if s.kind == "L" and s.due > w.end
        )
        assert sorted((t, unpack("<QQ", p[:16])) for t, ps in holes.items() for p in ps) == sorted(
            (s.due, s.key) for s in w.slots if s.kind == "O" and s.due > w.end
        )
        totals.update(windows=1, rows=len(seen), calls=len(taps.calls), gzips=1)
        totals.update(source + ">" + kind for _, kind, _, source in wanted)
        frame = pack("<I", len(saved[-1])) + saved[-1]
        checks.update(frame)
        if capture is not None:
            capture.extend(frame)
    assert before == subscriber_maps(m)[0]


def revised(w, pattern, order):
    """Alter only the same-tick multiplicity, keeping the original row bytes."""
    assert not w.cut and not w.removals
    original = dict(zip(w.stream, w.raw, strict=True))
    slots, ranked = [], []
    for i, s in enumerate(w.slots):
        times = pattern(s)
        slots.append(replace(s, times=times))
        for j, t in enumerate(times):
            ranked.append((t, order.index("T" if j else s.kind), s.due, i, s.kind, s.key))
    stream = [(t, k, key) for t, _, _, _, k, key in sorted(ranked)]
    assert stream != w.stream
    alt = replace(w, slots=slots, stream=stream, raw=[original[v] for v in stream])
    model.validate(alt)
    return alt


def controls(games, path):
    closed = [w for g in games.values() for w in g if w.stream and not w.cut and not w.removals]
    totals = Counter()
    wires, checks = sha256(), sha256()

    def check_one(w, order):
        run(path, order, [w], totals, wires, checks)
        return packets(w, order, True)

    # One late A and the due B share a Tick. The recording orders A before B.
    # Keep every input byte and its time; reverse the L/T priority.
    (cross,) = [w for w in closed if all(o.index("T") < o.index("L") for o in model.feasible(w))]
    assert len(cross.slots) == 27 and all(s.kind == "L" for s in cross.slots)
    flip = revised(cross, lambda s: (s.due, s.times[-1]), "LTO")
    assert check_one(cross, "TLO") == check_one(flip, "LTO")
    assert len(cross.stream) == 42 and len(flip.stream) == 54
    earlier, due = sorted(cross.slots, key=lambda s: s.due)[7:9]
    assert earlier.times == (due.due - 2, due.due) and due.times == (due.due,)
    a, b = earlier.key, due.key
    assert [[i for t, _, i in w.stream if t == due.due] for w in (cross, flip)] == [
        [a, b],
        [b, a, b],
    ]

    # A silent first confirmation and a visible same-tick second confirmation.
    # First shift the one preceding frame, then change only the Tick order.
    for tag, local_first, tcp_first in (("L", "LTO", "TLO"), ("O", "OTL", "TOL")):
        pair = min(
            (
                w
                for w in closed
                if len(w.slots) == 2
                and all(s.kind == tag for s in w.slots)
                and not model.feasible(w, early=False)
            ),
            key=lambda w: w.end - w.start,
        )
        left, right = sorted(pair.slots, key=lambda s: s.due)
        assert left.times == (left.due,) and right.times == (right.due, right.due)
        both = revised(pair, lambda s: (s.due, s.due), local_first)
        neither = revised(pair, lambda s: (s.due,), tcp_first)
        first = check_one(pair, local_first)
        second = check_one(both, local_first)
        assert second == check_one(neither, tcp_first)
        assert first.pop(left.due - 1) == second.pop(left.due) == packet(left, False)
        assert first == second
    return dict(counts=totals, input_sha256=wires.hexdigest(), saves_sha256=checks.hexdigest())


def verify(games, path):
    totals = Counter()
    wires, checks = sha256(), sha256()
    for order, batch in batches(games):
        run(path, order, batch, totals, wires, checks)
        print("checked", totals["windows"], "windows", totals["ticks"], "ticks", flush=True)
    result = dict(counts=totals, input_sha256=wires.hexdigest(), saves_sha256=checks.hexdigest())
    result["controls"] = controls(games, path)
    print(json.dumps(result, sort_keys=True), flush=True)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--snapshot", type=Path, required=True)
    p.add_argument("--joined", type=Path, required=True)
    p.add_argument("--player", type=Path, action="append", required=True)
    p.add_argument("--check", action="store_true", required=True)
    args = p.parse_args()
    if not __debug__ or os.environ.get("LD_PRELOAD"):
        p.error("run with assertions and unset LD_PRELOAD")
    assert set(player_elf_machines(args.player).values()) == {62}
    games = model.load(args.snapshot, args.joined)
    assert model.analyze(games) == json.loads(model.OUT.read_bytes())
    reference = verify(games, None)
    assert reference == json.loads(OUT.read_bytes())
    for player in args.player:
        assert reference == verify(games, player)
    print("PASS", len(args.player), "players")


if __name__ == "__main__":
    main()
