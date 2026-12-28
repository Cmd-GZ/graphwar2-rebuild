#!/usr/bin/env python3
"""Observe shared guest TLS and identify affected historical client samples.

Keep the archived split-storage data intact. Exercise both models on the
same original, then compare the constructor to Linux player libraries.
"""

import argparse
from collections import Counter
import gc
import json
from pathlib import Path
from struct import unpack
from unittest.mock import patch

from unicorn import UC_HOOK_MEM_WRITE

import entity_ring_oracle
import game_client_oracle
import manager_sync_oracle
import ring_replay_cadence as c
from game_client_oracle import ClientRuntime
from linux_oracle import LinuxOracle, ROOT, jsonl
from player_client_machine import PLAYER_CLIENT_CTOR
from player_machine import DI, IP, SP, player_elf_machines


class MeasuredReference(c.Original):
    def invoke(self, pc, *args, **kwargs):
        if pc != 0x517690:
            return super().invoke(pc, *args, **kwargs)
        for f in (0x3E6260, 0x47B5B0, 0x45E360):
            del self.hook_funcs[f]
        tls = self.alloc(65536)

        def resolve(u):
            base = u.reg_read(DI)
            off = self.rq(base + 8)
            assert off < 65536
            if base == 0x9BA778:
                self.uses.append((self.rq(u.reg_read(SP)), self.rq(tls + off)))
            return tls + off

        self.uses = []
        self.hook(0x94ECD0, resolve)
        off = self.rq(0x9BA780)
        assert off == 0x1E0
        writes = []

        def mark(u, op, p, n, v, data):
            assert n == 8
            writes.append((u.reg_read(IP), v))

        self.uc.hook_add(UC_HOOK_MEM_WRITE, mark, begin=tls + off, end=tls + off)
        ret = self.invoke_sparse(pc, *args)
        self.marks = writes
        return ret


def markers(m):
    maps = {}

    def mark(p, name):
        k0, k1 = unpack("<2Q", m.rd(p + 32, 16))
        assert name not in maps
        maps[name] = k0, k1

    mark(m.client + 16, "handler")
    mark(m.rq(m.client + 64) + 24, "modules")
    for b in LinuxOracle.buckets(m, m.client + 16, 56):
        tag = m.rq(b)
        group = sorted(
            (m.u32(p), m.rq(m.rq(p + 8))) for p in LinuxOracle.buckets(m, b + 8, 24)
        )
        mark(b + 8, "sub:%d id:%d" % (tag, group[0][0]))
        if tag == 5:
            for i, (_, rc) in enumerate(group):
                if i < 2:
                    mark(rc + 24 + 24, "module#%d" % (4 + i))
                if i == 2:
                    mark(m.rq(rc + 24 + 16) + 24, "module#6")
    return maps


class Observed(c.Player):
    def invoke(self, pc, *args, **kwargs):
        if hasattr(self, "seed") and not hasattr(self, "marks"):
            assert pc == self.pick(PLAYER_CLIENT_CTOR)
            self.marks = []
            [off] = [
                a
                for a, n in self.symbols
                if "::new::KEYS::" in n and n.endswith("__RUST_STD_INTERNAL_VAL")
            ]
            assert off < 65536

            def watch(u, op, p, n, v, data):
                assert n == 8
                self.marks.append((u.reg_read(IP), v))

            k = self.uc.hook_add(
                UC_HOOK_MEM_WRITE, watch, begin=self.tls + off, end=self.tls + off
            )
            ret = super().invoke(pc, *args, **kwargs)
            self.uc.hook_del(k)
            return ret
        return super().invoke(pc, *args, **kwargs)


def sites(seq):
    # 39 new tables through the creation of the position table, including
    # five temporary subscriber maps constructed even on an occupied entry.
    assert [v for _, v in seq[:40]] == list(range(77, 117))
    seq = [pc for pc, _ in seq[1:40]]
    a, b, c, d, e = seq[0], seq[1], seq[2], seq[32], seq[38]
    assert len({a, b, c, d, e}) == 5
    assert seq == [a, b] + [c] * 30 + [d, c, c, d, c, c, e]
    print("first 39", " ".join(hex(pc) for pc in (a, b, c, d, e)))
    return a, b, c, d, e


def constructors(images):
    old = markers(c.Original())
    assert len(old) == 40
    assert old["handler"] == (77, 78901) and old["modules"] == (78, 78901)
    assert old["sub:7 id:1"] == (77, 45678)
    assert old["module#6"] == (113, 45678)
    ref = MeasuredReference()
    fields = markers(ref)
    assert len(fields) == 40 and fields == markers(c.ReplayReference())
    assert fields["handler"] == (77, 45678) and fields["modules"] == (78, 45678)
    assert fields["sub:7 id:1"] == (79, 45678)
    assert fields["module#6"] == (115, 45678)
    writes, uses = ref.marks, ref.uses
    assert sites(writes) == (0x517794, 0x5177C7, 0x3D4D3A, 0x522906, 0x5232AC)
    assert [pc for pc, _ in uses[:3]] == [0x3E6274, 0x47B5C4, 0x3D4D22]
    # Check that the first three actual guest returns all refer to the same TLS area.
    for (pc, k), getter in zip(uses[:3], [0x3E6260, 0x47B5B0, None]):
        desc = pc - 8 + unpack("<i", ref.rd(pc - 12, 4))[0]
        assert desc == 0x9BA778
        if getter is not None:
            assert pc == getter + 20
        print("TLS", hex(pc), hex(desc), k)
    for path in images:
        player = Observed(path)
        sites(player.marks)
        current = markers(player)
        print(path.name, len(current), "live client tables")
        assert current == fields and current != old
    print(
        "PASS shared guest storage, 39 construction writes and 40 surviving-table checks, negative split control"
    )


def encoded(x):
    return json.dumps(x, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def run_model(module, *, direct):
    # Keep the same simulated time, entropy and event inputs in all three runs.
    original = ClientRuntime.__init__

    def setup(vm, *args, **kw):
        original(vm, *args, **kw)
        if direct:
            # Exercise the upstream emulator's own TLS resolver as a second control.
            for pc in (0x3E6260, 0x47B5B0, 0x45E360):
                del vm.hook_funcs[pc]
        else:
            c.unified_tls(vm)

    with patch.object(ClientRuntime, "__init__", setup):
        return list(module.rows())


def historical(name, module):
    old = list(module.rows())
    jsonl(ROOT / "fixtures" / f"{name}_truth.jsonl", old, False)
    gc.collect()
    new = run_model(module, direct=False)
    gc.collect()
    assert encoded(new) == encoded(run_model(module, direct=True))
    cases = []
    changes = Counter()
    for row, (a, b) in enumerate(zip(old, new, strict=True), 1):
        assert a.keys() == b.keys()
        changed = {key for key in a if encoded(a[key]) != encoded(b[key])}
        if not changed:
            continue
        cases.append(row)
        if name == "game_client":
            assert a["op"] == "connected" and changed == {"emits"}
            assert a["emits"] == b["emits"][::-1] and [v[0] for v in b["emits"]] == [
                1,
                8,
            ]
        elif name == "entity_ring":
            assert a["mode"] == "SimultaneousTurns" and a["step"] == row - 1
            assert changed == ({"arcs"} if row == 2 else {"arcs", "order"})
            assert Counter(map(encoded, a["arcs"])) == Counter(map(encoded, b["arcs"]))
            if row != 2:
                assert (a["order"], b["order"]) == ("aaaaaappp", "aaapppaaa")
        else:
            assert name == "manager_sync"
            assert changed <= {"stream", "effects", "removal_order"}
            for key in changed:
                same = Counter(map(encoded, a[key])) == Counter(map(encoded, b[key]))
                changes[key, same] += 1
                if not same:
                    assert (key == "stream" and row in (183, 245)) or (
                        key == "effects" and (183 <= row <= 186 or 245 <= row <= 248)
                    )
    if name == "game_client":
        assert len(old) == 134 and cases == [109, 117, 121]
    elif name == "entity_ring":
        assert len(old) == 30 and cases == [i for i in range(1, 16) if i != 11]
    else:
        assert len(old) == 248 and Counter(
            (row - 1) // 62 for row in cases
        ) == dict.fromkeys(range(4), 10)
        assert changes == {
            ("stream", True): 21,
            ("stream", False): 2,
            ("removal_order", True): 20,
            ("effects", False): 8,
        }
        for data, ls in ((old, (77, 123)), (new, (77, 12345))):
            for i, seed in enumerate((1, 77, 123, 12345)):
                assert data[62 * i]["seed"] == seed
                event = data[62 * i + 58]
                assert event["event"] == {"EntityRemoved": {"entity_id": 20}}
                seq = event["removal_order"]
                state_first = seq.index(7) < seq.index(5)
                assert state_first == (seed in ls)
                assert event["effects"] == ([70] if state_first else [])
                effects = [
                    r["EffectInfo"] for r in event["stream"] if "EffectInfo" in r
                ]
                assert [e["effect_id"] for e in effects] == event["effects"]
                assert all(e["effect_type"] == "DeathEffect" for e in effects)
    print(name, len(cases), "rows differ", changes)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", action="append", type=Path, required=True)
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    images = player_elf_machines(args.player)
    if set(images.values()) != {62}:
        parser.error("supply Linux x86-64 ELF files")
    constructors(images)
    for name, module in (
        ("game_client", game_client_oracle),
        ("entity_ring", entity_ring_oracle),
        ("manager_sync", manager_sync_oracle),
    ):
        gc.collect()
        historical(name, module)


if __name__ == "__main__":
    main()
