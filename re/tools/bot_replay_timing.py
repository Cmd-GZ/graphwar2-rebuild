#!/usr/bin/env python3
"""Run identical wire bytes through disconnected Linux client images with scripted socket reads.

Vary only the delivery cut, the empty Tick subscription map's k0, and the empty soldier
map's k0. Observe the actual recorder buffer. There is no Godot, disk or scheduling test.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from unicorn.x86_const import UC_X86_REG_EFLAGS, UC_X86_REG_EBP

from game_client_oracle import HIGH, SI, SP, DI, DX
from linux_oracle import emu, LinuxOracle, _require as check
from module_registration import start_recorder
from player_machine import IP
from replay_ash_order import LOCAL, SERVER, SOLDIERS, PAIR
from result_authority_player import BuiltPeer, OriginalPeer, subscriber_maps, frames
from server_connection_oracle import frame

VICTIMS = (230, 231)
DUE = 5
WIRE_SHA = "73fae95711eb64dcc91f60a77eecf909f2015b143090622650a25e6c2cefb22a"
KEY = 45678
TICK_SUBS = {5: [60, 3, 37, 50, 51, 54], 6: [50, 37, 54, 60, 51, 3]}
SOLDIER_KEYS = {36: PAIR, 41: PAIR[::-1]}
REMOTE, TIMER = 0x3E443A, 0x4540AF  # return PCs at set_alive


def add_watch(m, k0):
    """Locate the first Tick subscriber before it hashes its ID, never rekey a live map."""
    original = isinstance(m, OriginalPeer)
    subscribe = 0x3D38F0 if original else m.pick("::GraphwarEventHandler>::subscribe_to_event")
    counter = 0x9C10C0 if original else m.pick("::GraphwarIdMaker>::get_unique_id::CURRENT_ID")
    first = []
    m.tick_keys = []

    def on_subscribe(u, pc, n, unused):
        if m.u32(counter) == 3:
            check(m.rd(u.reg_read(SI), u.reg_read(DX)) == b"tick_event")
            first.append(u.reg_read(DI))

    def on_id(u, op, p, n, v, unused):
        if v != 4:
            return
        check((p, n, m.u32(counter)) == (counter, 4, 3))
        if original:
            check(u.reg_read(IP) == 0x3D4E15)
        (handler,) = first
        (slot,) = (p for p in LinuxOracle.buckets(m, handler + 8, 56) if m.rq(p) == 0)
        check((m.rq(slot + 32), m.rq(slot + 40), m.rq(slot + 48)) == (0, 5, KEY))
        m.tick_keys.append(k0)
        if k0 != 5:
            m.wr(slot + 40, pack("<Q", k0))

    m.uc.hook_add(UC_HOOK_CODE, on_subscribe, begin=subscribe, end=subscribe)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, on_id, begin=counter, end=counter + 3)


class Original(OriginalPeer):
    def __init__(self, tick_key):
        self.tick_key = tick_key
        super().__init__(1)

    def invoke(self, entry, *args, **kwargs):
        if entry == 0x517690:
            add_watch(self, self.tick_key)
        return super().invoke(entry, *args, **kwargs)


class Built(BuiltPeer):
    def __init__(self, path, tick_key):
        self.tick_key = tick_key
        super().__init__(path, 1)

    def invoke(self, entry, *args):
        if not hasattr(self, "modules"):
            add_watch(self, self.tick_key)
        return super().invoke(entry, *args)


def register(m, soldier_key):
    c = m.rq(m.client + 64)

    def pointers():
        return {m.rq(p + 16) for p in LinuxOracle.buckets(m, c + 24, 32)}

    check(m.tick_keys == [m.tick_key])
    before = pointers()
    check(len(before) == 22 and m.u32(m.tick + 64) == 2)
    if isinstance(m, OriginalPeer):
        # The recorder registration slice in game_recorder_oracle, after handshake here.
        stack = (emu.STACK + emu.STACK_SZ - 0x1000) & -16
        m.wr(stack + 0x48, m.rd(m.client, 72))
        m.hook(0x515661, lambda _: 0)
        m.invoke_sparse(0x515611, stack=stack)
        m.wr(m.client, m.rd(stack + 0x48, 72))
        life = m.registry[10][3] + 24
        soldier = m.registry[4][3] + 24
    else:
        start_recorder(m)
        life = m.managers[11]
        soldier = m.manager("soldier_manager")

        def observe(u, pc, n, unused):
            check(m.u32(m.stream + 16) == 1 and m.rq(m.conn - 8) == (1 << 64) - 1)
            m.incoming.append(m.rd(u.reg_read(DI), 72))

        m.uc.hook_add(UC_HOOK_CODE, observe, begin=m.remote, end=m.remote)
        m.uc.ctl_flush_tb()

    (m.rec,) = pointers() - before
    check(len(pointers()) == 23 and m.rq(m.rec + 40) == 0 and m.rq(m.rec + 48) == m.rec)
    sub = subscriber_maps(m)
    check(sum(len(ids) for _, ids in sub.values()) == 101)
    check(sub[0] == ((m.tick_key, KEY), TICK_SUBS[m.tick_key]), sub[0])
    receivers = {
        m.u32(row): m.rq(m.rq(row + 8)) + 24
        for entry in LinuxOracle.buckets(m, m.handler + 8, 56)
        if m.rq(entry) == 0
        for row in LinuxOracle.buckets(m, entry + 8, 24)
    }
    check(receivers[3] == m.conn and receivers[50] == life)
    m.soldiers = soldier + 24
    check(unpack("<QQQ", m.rd(m.soldiers + 24, 24)) == (0, 36, KEY))
    if soldier_key != 36:
        m.wr(m.soldiers + 32, pack("<Q", soldier_key))
    return sub


def watch(m):
    calls, ash, suppressed = [], [], []

    def equal(u, pc):
        # cmp dword ptr [r11+r15], ebp / je 0x3e435e
        if u.reg_read(UC_X86_REG_EFLAGS) & 0x40:
            suppressed.append((m.u32(m.tick + 64), u.reg_read(UC_X86_REG_EBP)))

    def life(u, pc):
        calls.append((m.u32(m.tick + 64), m.rq(u.reg_read(SP)), u.reg_read(SI)))

    def put(u, pc):
        p = u.reg_read(SI)
        if m.rq(p) == HIGH + 56:
            ash.append((m.u32(m.tick + 64), m.rq(u.reg_read(SP)), m.u32(p + 8)))

    m.trace(0x3E39A4, equal)
    m.trace(0x454B40, life)
    m.trace(0x3D3530, put)
    return calls, ash, suppressed


def batches(when):
    """Same concatenated bytes for all keys and delivery cuts, including the death order."""
    data = {t: b"" for t in range(3, 7)}
    data[3] = frame("NewConnection", connection_id=92) + frame("GameStateInfo", game_state="Setup")
    for sid, uid in SOLDIERS:
        data[3] += frame("SoldierInfo", soldier_id=sid, player_id=uid)
    for sid in VICTIMS:
        data[3] += frame("LifeInfo", entity_id=sid, alive=True)
    for sid in VICTIMS:
        data[3] += frame("LifeQueuedDeath", entity_id=sid, tick=DUE)
    for sid in (232, *PAIR):
        data[4] += frame("SkinGraphicsInfo", entity_id=sid, graphics_str="bot_3")
    for sid in PAIR:
        data[4] += frame("EntityEffectInfo", entity_id=sid, effect_type="AshEffect")
    for sid, tick in zip(VICTIMS, when, strict=True):
        data[tick] += frame("LifeInfo", entity_id=sid, alive=False)
    return data


def record(m):
    base = m.rq(m.rec + 32)
    count = m.rq(m.rec + 40)
    check(count <= m.rq(m.rec + 24) and m.rq(m.rec + 16) == 0)
    rows = []
    for i in range(count):
        p = base + 80 * i
        tag = m.rq(p) - HIGH
        if tag in (27, 56):
            rows.append((m.u32(p + 72), tag, *unpack("<IB", m.rd(p + 8, 5))))
    return rows


def run(path, tk, sk, when):
    original = path is None
    m = Original(tk) if original else Built(path, tk)
    sub = register(m, sk)
    if original:
        sources = watch(m)
    transcript = []
    for tick, data in batches(when).items():
        row = m.step(data=data) if original else m.step_wire(data, None)
        if original:
            check(not row["closed"] and not row["pending"] and row["socket"])
        check(row["tick"] == tick and row["remote"] == frames(data), row["remote"])
        transcript.append((row["events"], row["writes"], record(m)))
    roster = tuple(unpack("<II", m.rd(p, 8)) for p in LinuxOracle.buckets(m, m.soldiers, 8))
    check(sorted(roster) == list(SOLDIERS))
    check(tuple(sid for sid, uid in roster if uid == 232) == SOLDIER_KEYS[sk])
    if original:
        return (sub, transcript), sources
    return sub, transcript


def expected(tk, sk, when):
    ids = TICK_SUBS[tk]
    timer_first = ids.index(50) < ids.index(3)
    calls = [(3, REMOTE, sid) for sid in VICTIMS] + [(DUE, TIMER, sid) for sid in VICTIMS]
    suppressed = []
    for sid, tick in zip(VICTIMS, when, strict=True):
        if tick > DUE or (tick == DUE and timer_first):
            calls.append((tick, REMOTE, sid))
        else:
            suppressed.append((tick, sid))
    ash = [(4, SERVER, sid) for sid in PAIR] + [(4, LOCAL, sid) for sid in SOLDIER_KEYS[sk]]
    rows = (
        [(3, 27, sid, 1) for sid in VICTIMS]
        + [(t, 56, sid, 3) for t, _, sid in ash]
        + [(t, 27, sid, 0) for t, _, sid in calls[2:]]
    )
    return (calls, ash, suppressed), rows


def validate(tk, sk, when, sources, saved):
    sites, rows = expected(tk, sk, when)
    check(sources == sites, ("origin", sources, sites))
    check(saved == rows, ("recorder", saved, rows))


def negatives(tk, sk, when, sources, saved):
    # First pair on the wire, second pair from skin handling. Equal IDs do not
    # imply the two pairs have the same origin.
    calls, ash, skipped = sources
    swapped = [*saved[:4], saved[5], saved[4], *saved[6:]]
    late = [*saved[:-1], (6, *saved[-1][1:])]
    for changed, record in (
        ((calls, list(reversed(ash)), skipped), saved),
        ((calls[:-1], ash, skipped), saved),
        ((calls, ash, []), saved),
        (sources, saved[:-1]),
        (sources, swapped),
        (sources, late),
    ):
        try:
            validate(tk, sk, when, changed, record)
        except AssertionError:
            continue
        raise AssertionError("accepted modified notification trace")
    print("PASS 6 rejected trace edits")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", action="append", type=Path, default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("upstream client checks need assertions")
    fixed = b"".join(batches((5, 5)).values())
    check(sha256(fixed).hexdigest() == WIRE_SHA)
    baseline = None
    for tk, sk, when in (
        (5, 36, (5, 5)),
        (6, 36, (5, 5)),
        (5, 41, (5, 5)),
        (6, 41, (5, 5)),
        (5, 36, (4, 5)),
        (6, 36, (4, 5)),
        (5, 36, (5, 6)),
        (6, 36, (5, 6)),
        (6, 36, (4, 4)),
        (5, 36, (6, 6)),
    ):
        check(b"".join(batches(when).values()) == fixed)
        ref, seen = run(None, tk, sk, when)
        rows = ref[1][-1][-1]
        validate(tk, sk, when, seen, rows)
        if (tk, sk, when) == (6, 36, (4, 5)):
            negatives(tk, sk, when, seen, rows)
        others = {tag: entry for tag, entry in ref[0].items() if tag != 0}
        if baseline is None:
            baseline = others
        check(others == baseline, "other subscriptions changed")
        for path in args.player:
            check(run(path, tk, sk, when) == ref, (tk, sk, when, path.name))
            gc.collect()
        print(
            "Tick/soldier k0",
            tk,
            sk,
            "receipt",
            when,
            "Ash",
            [r[2] for r in rows if r[1] == 56],
            "death",
            [(r[0], r[2]) for r in rows if r[1] == 27 and not r[3]],
        )
        gc.collect()
    print("PASS 10 schedules, 1 wire stream", len(fixed), "bytes,", len(args.player), "paired players")


if __name__ == "__main__":
    main()
