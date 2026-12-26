#!/usr/bin/env python3
"""Separate remote and locally generated Ash events in two Linux clients, without Godot or a socket."""

import argparse
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_MEM_WRITE

from game_client_oracle import Client, HIGH, SI, SP
from hashmap_order_static import ORIG_GETIT_FNS
from id_lifetime_analysis import require
from player_client_machine import PlayerRoom

SOLDIERS = ((230, 229), (231, 229), (233, 232), (234, 232))
PAIR = (233, 234)
SERVER, LOCAL = 0x3E2E32, 0x474318  # Return PCs after the two calls to add_event.


class SharedKeys(Client):
    """Use the actual TLS accessors instead of the separate per-helper stubs in older oracles."""

    def hook(self, pc, fn):
        if pc not in ORIG_GETIT_FNS:
            super().hook(pc, fn)


def observe(path, seed, *, override=None, split=False, wire=PAIR, skin="bot_3", owner=232):
    sources = []
    if path is None:
        m = SharedKeys(seed, None, False, trace_queue=False)
        soldier = m.registry[4][3] + 24
        call = m.invoke_sparse
        remote, pump = 0x3E2830, 0x3D3630
        call(pump, m.handler)
        m.delivered = []
        m.uc.hook_add(
            UC_HOOK_MEM_WRITE,
            lambda *args: PlayerRoom.dequeue(m, *args),
            begin=m.queue + 48,
            end=m.queue + 48,
        )

        def publish(uc, _):
            event = uc.reg_read(SI)
            if m.rq(event) == HIGH + 56:
                sources.append((m.rq(uc.reg_read(SP)), m.u32(event + 8)))

        m.trace(0x3D3530, publish)
    else:
        m = PlayerRoom(path, seed)
        soldier = m.manager("soldier_manager")
        call = m.invoke
        remote, pump = m.remote, m.pump

    table = soldier + 24
    require(m.rq(table + 24) == 0, "expected an empty soldier map")
    keys = unpack("<QQ", m.rd(table + 32, 16))
    require(keys == (seed + 35, 45678), f"unexpected soldier RandomState {keys}")
    if override is not None:
        # Change only k0, before the first insertion. Never rekey an occupied table.
        m.wr(table + 32, pack("<Q", override))

    def put(tag, data):
        event = m.alloc(72)
        m.wr(event, (pack("<Q", HIGH + tag) + data).ljust(72, b"\0"))
        call(remote, event, m.client, m.client + 64)

    for sid, uid in SOLDIERS:
        put(15, pack("<II", sid, uid))
    call(pump, m.handler)
    rows = [unpack("<II", m.rd(p, 8)) for p in Client.buckets(m, table, 8)]
    require(sorted(rows) == list(SOLDIERS), "wrong soldier roster")
    order = tuple(sid for sid, uid in rows if uid == owner)
    m.delivered.clear()
    for entity in (owner, *PAIR):
        data = skin.encode()
        ptr = m.alloc(len(data))
        m.wr(ptr, data)
        put(51, pack("<QQQI", len(data), ptr, len(data), entity))
    if split:
        call(pump, m.handler)
    for entity in wire:
        put(56, pack("<IB", entity, 3))
    call(pump, m.handler)

    # EffectType occupies one byte. Do not compare the following padding.
    effects = [unpack("<IB", x[8:13]) for x in m.delivered if x[:8] == pack("<Q", HIGH + 56)]
    local = [(LOCAL, sid) for sid in order if skin.startswith("bot_")]
    network = [(SERVER, sid) for sid in wire]
    expected = local + network if split else network + local
    if path is None:
        require(sources == expected, f"unexpected add_event sites {sources}, expected {expected}")
    require(
        effects == [(sid, 3) for _, sid in expected], f"unexpected dispatch {effects} for {expected}"
    )
    return rows, [sid for sid, _ in effects]


def check(player):
    cases = {
        "baseline": {},
        "next-seed": {"seed": 6},
        "soldier-only": {"override": 41},
        "reverse-wire": {"wire": PAIR[::-1]},
        "two-pumps": {"override": 41, "split": True},
        "no-wire": {"wire": (), "skin": "bot_"},
        "no-owner": {"owner": 999},
        "plain": {"skin": "yellow"},
    }
    observed = {}
    for name, params in cases.items():
        args = {"seed": 1, **params}
        rows, order = observed[name] = observe(None, **args)
        if player is not None:
            require(observe(player, **args) == observed[name], f"{name}: client mismatch")
        print(name, [sid for sid, _ in rows], order)
    require(observed["soldier-only"] == observed["next-seed"], "soldier-only change failed")
    require(observed["baseline"][1] != observed["soldier-only"][1], "no local order change")
    require(observed["two-pumps"][1] != observed["soldier-only"][1], "no pump order change")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--player", type=Path, help="unstripped Linux player-build library")
    if not __debug__:
        ap.error("the client oracle needs assertions")
    check(ap.parse_args().player)
