#!/usr/bin/env python3
"""Compare recorded and gzip-loaded replay prefixes through sampling and ring draws.

Use the guest file reader and player in the same client VM. Only FileAccess
and the other standard host boundaries are simulated. No user recordings.
"""

import argparse
import contextlib
import gc
import gzip
from hashlib import sha256
import io
import json
from pathlib import Path
from struct import pack, unpack
from unittest.mock import patch

from unicorn import UC_HOOK_CODE

from function_points_pair import clip, published
from function_replay_batches import c, f, probe, record
from function_replay_storage import Player, Save, compare_points, storage
from player_machine import DI, SI, DX, SP, player_elf_machines
from replay_corpus_pair import FILE, ARRAY, Reader, signature, TAGS


class Load:
    def __init__(self, path, ref, raw):
        self.path = path
        self.s = ref.s
        self.load = ref.load
        self.parse = ref.sites_run["parse"]
        self.raw = raw
        self.expected = ref.loaded
        if path and getattr(self.s, "legacy_196", False):
            # Reader already resolved the erased FileAccess and PackedElement calls.
            self.open_pc = self.s.read_open
            self.read_pc = self.s.read
            self.index_pc = self.s.read_index
        elif path:
            self.open_pc = ref.one(FILE + "open::<&alloc::string::String>")
            self.read_pc = ref.one(FILE + "get_buffer")
            self.index_pc = ref.one(ARRAY + "ffi_index_const")
        else:
            self.open_pc = self.s.open
            self.read_pc = ref.relative_slots[0x9BAF78]
            self.index_pc = ref.relative_slots[0x9BA960]

    read_open = Reader.read_open
    unref = storage.Recorder.unref
    destroy = storage.Recorder.destroy
    close = storage.Recorder.close
    check_file_ref = storage.Recorder.check_file_ref

    def get_buffer(self, u):
        assert self.rq(u.reg_read(SI)) == self.gdfile and u.reg_read(DX) == 10_000_000
        self.array = u.reg_read(DI)
        self.wr(self.array, bytes(16))
        self.log.append("read_buffer")
        return self.array

    def __call__(self, run):
        m, s = run.m, self.s
        self.rd, self.rq, self.wr = m.rd, m.rq, m.wr
        self.gdfile = m.alloc(32)
        self.log, self.tracked, self.parsed = [], {}, []
        self.reading = self.open_ok = True
        self.basename = str(storage.SECOND).encode()
        n = len(self.basename)
        name = m.new(n, 1) if self.path else m.alloc(n)
        self.wr(name, self.basename)
        reader, dest, filename = [m.alloc(24) for _ in range(3)]
        self.wr(filename, c.Q(n, name, n))
        self.wr(reader, c.Q(0, 8, 0))
        self.wr(dest, b"\xaa" * 24)
        self.packed_addr = m.alloc(len(self.raw))
        self.wr(self.packed_addr, self.raw)

        def stub(pc, fn):
            if hasattr(m, "hook_funcs"):
                assert pc not in m.hook_funcs, hex(pc)
                m.hook(pc, fn)
            else:
                assert pc not in m.hooks, hex(pc)
                m.hooks[pc] = fn
                m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)

        stub(self.open_pc, self.read_open)
        stub(self.read_pc, self.get_buffer)
        stub(self.index_pc, lambda _: self.packed_addr)
        stub(s.size, lambda _: len(self.raw))
        stub(s.empty, lambda _: 0)
        stub(s.rtti, lambda _: 0)
        if not self.path:
            stub(0x405D20, lambda _: 0)
        elif s.ref_rtti is not None:
            stub(s.ref_rtti, self.check_file_ref)
        stub(s.unref, self.unref)
        stub(s.destroy, self.destroy)
        stub(s.close, self.close)

        def parse(u, *_):
            p = u.reg_read(SI)
            self.parsed.append(self.rd(self.rq(p), self.rq(p + 8)))

        m.uc.hook_add(UC_HOOK_CODE, parse, begin=self.parse, end=self.parse)
        m.uc.ctl_flush_tb()
        run.call(self.load, dest, reader, filename)
        assert self.log == ["read_open", "read_buffer", "packed_drop", "file_unref"]
        assert self.rq(dest + 16) == len(self.expected) <= self.rq(dest)
        assert self.parsed == gzip.decompress(self.raw).split(b"\n")
        assert signature(m, dest) == self.expected
        return dest


class Trace:
    def __init__(self, path):
        self.path = path
        self.log = []
        self.inbound = []
        self.outbound = []
        self.points = {}
        self.returns = set()
        self.draws = []

    def __call__(self, r, consume):
        m = r.m
        render = m.render

        def draw(value):
            snap = render(value)
            self.draws.append((snap["order"], snap["arcs"]))
            return snap

        m.render = draw

        def vector(p):
            cap, b, n = unpack("<3Q", m.rd(p, 24))
            assert 0 <= n <= cap <= 32768
            return cap, b, m.rd(b, n * 16) if n else b""

        def visit(kind, data):
            self.log.append((kind, m.u32(m.tick + 64), *r.state(), data))

        def remote(u, *_):
            p = u.reg_read(DI)
            if m.rq(p) != f.HIGH + 37:
                return
            msg = m.rd(p + 8, 28)
            self.inbound.append(msg)
            self.start, _, self.stop, self.key = unpack("<dddI", msg)
            visit("remote", self.key)

        def sample(u, *_):
            visit("sample", self.key)
            self.flip = bool(u.reg_read(DX) & 1)
            self.rawptr = u.reg_read(DI)
            back = m.rq(u.reg_read(SP))
            if back not in self.returns:
                m.uc.hook_add(UC_HOOK_CODE, returned, begin=back, end=back)
                self.returns.add(back)

        def returned(u, *_):
            self.raw = vector(self.rawptr)
            visit("return", self.key)

        def writer(u, *_):
            key = u.reg_read(SI) & 0xFFFFFFFF
            assert key == self.key and key not in self.points
            self.arc = m.rq(u.reg_read(DI) + 24)
            kept = vector(u.reg_read(DX))
            assert self.raw[:2] == kept[:2]
            raw = self.raw[2]
            assert raw[:16] == self.inbound[-1][:16]
            assert clip(raw, self.start, self.stop, self.flip) == kept[-1]
            self.points[key] = (raw, kept[-1])
            visit("write", key)

        def callback(u, *_):
            msg = m.rd(u.reg_read(SI) + 8, 28)
            key = unpack("<I", msg[-4:])[0]
            self.outbound.append(msg)
            assert msg == published(key, self.points[key][1])
            visit("callback", key)

        sampler = (
            m.pick("::GraphwarShotCalculator>::calculate_function")
            if self.path
            else 0x3C2530
        )
        store = (
            m.pick("::GraphwarFunctionManager>::set_function_points")
            if self.path
            else 0x456810
        )

        def finish():
            cells = {m.u32(b): b for b in f.LinuxOracle.buckets(m, self.arc + 24, 120)}
            manager = m.managers[6] if self.path else m.registry[5][3] + 24
            positions = m.rq(manager + 16) + 24
            self.seeds = unpack("<2Q", m.rd(positions + 32, 16))
            self.ids = tuple(m.u32(b) for b in f.LinuxOracle.buckets(m, positions, 32))
            assert len(self.ids) == m.rq(positions + 24)
            assert list(self.points) == [94, 92]
            for key, (raw, kept) in self.points.items():
                assert vector(cells[key] + 80)[2] == kept
                assert m.u32(cells[key] + 112) == 0  # No active tick in this prefix.
            assert len(self.outbound) == 2 and self.draws
            for owner in (92, 94):
                assert [i[0] for i in self.log if i[-1] == owner] == [
                    "remote",
                    "sample",
                    "return",
                    "write",
                    "callback",
                ]

        self.finish = finish
        for pc, fn in (
            (r.remote, remote),
            (sampler, sample),
            (store, writer),
            (consume, callback),
        ):
            m.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)


def details(trace):
    return (
        trace.log,
        trace.inbound,
        trace.outbound,
        trace.points,
        trace.draws,
        trace.seeds,
        trace.ids,
    )


def check_one(data, path, cuts):
    ref = Player(path)
    ref.new_player = ref.pick("::GraphwarReplayPlayer>::new") if path else 0x3D6D70
    save = Save(ref.s)
    rows, values, raw = record(data, path, cuts, observe=save.observe)
    payload = save.save(raw)
    # A separate re-save supplies field expectations only. Each replay
    # calls load_game on the first gzip directly in its own client.
    summary = ref.run(str(storage.SECOND), payload, True)
    assert ref.loaded == [(TAGS[next(iter(ev))], t) for t, ev in values]
    compare_points(raw, ref.points, summary["inflated"], summary["plain"])
    loaded = [
        (item["tick"], item["event"])
        for item in map(json.loads, summary["plain"].splitlines())
    ]
    out = {}
    print("cuts", cuts, "gzip", len(payload), sha256(payload).hexdigest())
    for mode in ("normal", "seek", "same", "catchup"):
        baseline, test = Trace(path), Trace(path)
        with contextlib.redirect_stdout(io.StringIO()):
            a = probe(path, (rows, values, raw), mode, observe=baseline)
            baseline.finish()
            b = probe(
                path,
                (rows, loaded, None),
                mode,
                load=Load(path, ref, payload),
                observe=test,
            )
            test.finish()
        assert a == b and baseline.log == test.log
        assert baseline.draws == test.draws
        assert baseline.inbound == [blob[8:36] for blob in raw[-3:-1]]
        assert test.inbound == ref.points
        assert baseline.outbound == baseline.inbound
        assert test.outbound[1] == baseline.outbound[1]
        assert test.outbound[0][16:24] == pack("<Q", 0xBFEDE7F1219EB04C)
        full, old = baseline.points[94]
        fresh, new = test.points[94]
        assert full == fresh and len(full) == 3100 * 16
        assert old == full[: 535 * 16] and new == old[:-16]
        assert baseline.points[92] == test.points[92]
        whole, kept = test.points[92]
        assert whole == kept and len(whole) == 3983 * 16
        count = sum(len(arcs) for _, arcs in test.draws)
        assert count == sum(len(frame.rings) * 3 for frame in b[0].values())
        orders = {tuple(frame.rings) for frame in b[0].values() if frame.rings}
        assert len(orders) == 1
        order = orders.pop()
        assert sorted(order) == [92, 94]
        assert (baseline.seeds, baseline.ids) == (test.seeds, test.ids)
        assert order == tuple(k for k in test.ids if k in f.READY)
        print(
            mode,
            "order",
            order,
            "position map",
            test.seeds,
            test.ids,
            "handler",
            [(i[1], i[2], i[4]) for i in test.log if i[0] == "remote"],
            "tag37",
            b[2],
            "frames",
            len(test.draws),
            "arcs",
            count,
        )
        if mode == "normal":
            for k in (94, 92):
                print(
                    "points",
                    k,
                    "raw,memory,loaded",
                    *(
                        (len(item) // 16, sha256(item).hexdigest())
                        for item in (*baseline.points[k], test.points[k][1])
                    ),
                )
        # Frame.rings is a dict. Compare the raw draw order across actors as well.
        out[mode] = (order, b, details(baseline), details(test))
    return payload, out


def split_control(data, shared):
    """The old client model must fail only the drawing-order comparison."""
    with patch.object(c, "ReplayReference", c.Original):
        split = check_one(data, None, ())
    assert split[0] == shared[0]
    for name, (order, frames, memory, loaded) in split[1].items():
        current, same_frames, a, b = shared[1][name]
        assert order == (92, 94) and current == (94, 92)
        assert frames == same_frames
        for old, new in ((memory, a), (loaded, b)):
            assert old[:4] == new[:4] and old[4] != new[4]
            assert old[5:] == ((113, 45678), (91, 92, 94, 95))
            assert new[5:] == ((115, 45678), (94, 95, 91, 92))
        print("split control", name, order, current)


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", required=True)
    parser.add_argument(
        "--negative",
        action="store_true",
        help="also restore the split TLS model on the complete packet",
    )
    args = parser.parse_args()
    players = player_elf_machines(args.player)
    assert set(players.values()) == {62}
    f.emu.SO = str(storage.REF)
    assert sha256(storage.REF.read_bytes()).hexdigest() == f.SHA256
    data = f.server()
    for cuts in ((), (6,), (7,)):
        gc.collect()
        original = check_one(data, None, cuts)
        if not cuts and args.negative:
            split_control(data, original)
        for path in players:
            gc.collect()
            player = check_one(data, path, cuts)
            assert player[0] == original[0]
            for mode in ("normal", "seek", "same", "catchup"):
                assert original[1][mode] == player[1][mode], (cuts, mode)
    print(
        "3 partitions x 4 replay cadences x memory/gzip, original vs",
        len(players),
        "Linux builds",
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Assertions required")
    main()
