#!/usr/bin/env python3
"""Save the synthetic prefix from function_replay_batches, then load that gzip.

Manually invoke the installed recorder after normal guest processing stops.
Godot FileAccess and wall time are simulated. No user files or network.
"""

import argparse
from collections import Counter
import gc
import gzip
from hashlib import sha256
import json
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE

import replay_storage_pair as storage
from replay_corpus_pair import Reader, read_scope, signature, TAGS
from replay_player_oracle import tables
from player_machine import DI, SI, DX, player_elf_machines
from function_replay_batches import f, record


class Save:
    """Reuse the reader's resolved sites on a live, registered recorder."""

    def __init__(self, s):
        self.s = s
        self.calls = Counter()
        self.log = []

    def observe(self, m, rec):
        self.m = m
        self.rec = rec
        assert m.rq(rec - 8) == 0 and m.rq(rec - 24) == 1

        def visit(u, pc, _, label):
            self.calls[label] += 1
            if label == "save":
                assert u.reg_read(DI) == rec and m.rq(rec - 8) == f.MASK
            if label == "line":
                assert u.reg_read(storage.AX) == 0

        for name, pc in (
            ("save", self.s.save),
            ("line", self.s.serde_return),
            ("finish", self.s.finish),
        ):
            m.uc.hook_add(UC_HOOK_CODE, visit, name, begin=pc, end=pc)
        m.uc.ctl_flush_tb()

    mkdir = storage.Recorder.mkdir
    open = storage.Recorder.open
    empty_pack = storage.Recorder.empty_pack
    unref = storage.Recorder.unref
    close = storage.Recorder.close
    destroy = storage.Recorder.destroy
    check_file_ref = storage.Recorder.check_file_ref
    fault = None

    def resize(self, u):
        self.packed_size = u.reg_read(SI)
        assert 0 < self.packed_size < 100000
        self.packed_addr = self.m.alloc(self.packed_size)
        self.log.append("resize")
        return 0

    def store(self, u):
        assert self.rq(u.reg_read(DI)) == self.gdfile
        self.array = u.reg_read(SI)
        self.payload = self.rd(self.packed_addr, self.packed_size)
        self.log.append("store")
        return 1

    def now(self, u):
        self.log.append("now")
        u.reg_write(DX, 123456789)
        return storage.SECOND

    def save(self, raw, *, phase=4):
        m, rec, s = self.m, self.rec, self.s
        self.wr, self.rq, self.rd = m.wr, m.rq, m.rd
        assert s.owned and not self.calls and m.rq(rec - 8) == 0
        cap, ptr, n = unpack("<3Q", m.rd(rec, 24))
        assert n == len(raw) == {4: 105, 2: 116}[phase]
        assert m.rd(rec + 48, 1) == bytes([phase])
        assert all(m.rd(ptr + i * 80, 80) == blob for i, blob in enumerate(raw))
        self.gdfile = m.alloc(32)

        def stub(pc, fn):
            if hasattr(m, "hook_funcs"):
                assert pc not in m.hook_funcs, hex(pc)
                m.hook(pc, fn)
            else:
                assert pc not in m.hooks, hex(pc)
                m.hooks[pc] = fn
                m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)

        stub(s.now, self.now)
        stub(s.mkdir, self.mkdir)
        stub(s.open, self.open)
        stub(s.rtti, lambda _: 0)
        if hasattr(m, "hook_funcs"):
            stub(0x405D20, lambda _: 0)
        elif s.ref_rtti is not None:
            stub(s.ref_rtti, self.check_file_ref)
        stub(s.unref, self.unref)
        stub(s.default, self.empty_pack)
        stub(s.resize, self.resize)
        stub(s.index, lambda _: self.packed_addr)
        stub(s.size, lambda _: self.packed_size)
        stub(s.empty, lambda _: int(self.packed_size == 0))
        stub(s.store, self.store)
        stub(s.destroy, self.destroy)
        stub(s.close, self.close)
        m.uc.ctl_flush_tb()

        m.wr(rec - 8, storage.words(f.MASK))
        m.invoke(s.save, rec)
        assert m.rq(rec - 8) == f.MASK
        m.wr(rec - 8, storage.words(0))
        assert self.log == [
            *storage.OPEN,
            "resize",
            "store",
            "packed_drop",
            "close",
            "file_unref",
        ]
        assert self.calls == Counter(save=1, line=n, finish=1), self.calls
        assert m.rd(rec, 24) == storage.words(cap, ptr, 0) and m.rd(
            rec + 48, 1
        ) == bytes([phase])
        return self.payload


class Player(Reader):
    """Move the decoded Vec into the real constructor before checking a second save."""

    def step(self, op):
        assert op == "save"
        p = self.alloc(96)
        before = self.rd(self.body, 24)
        self.invoke(self.new_player, p, self.body)
        assert self.rd(p + 16, 24) == before
        assert self.rq(p) == 0 and self.u32(p + 88) == 0
        self.tables = tables(self, p)
        self.loaded = signature(self, p + 16)
        base = self.rq(p + 24)
        self.points = [
            self.rd(base + i * 80 + 8, 28)
            for i, (tag, _) in enumerate(self.loaded)
            if tag == 37
        ]
        # Recover the vector for the normal Reader.run save and cleanup checks.
        self.wr(self.body, self.rd(p + 16, 24))
        self.wr(p + 16, storage.words(0, 8, 0))
        for off in (40, 64):
            cap, ptr, count = unpack("<3Q", self.rd(p + off, 24))
            assert 0 < count <= cap
            self.discard(ptr, cap * 4, 4)
        return super().step(op)


def compare_points(raw, loaded, original, rewritten):
    # The first endpoint moves inward by one f64 step on the file read.
    live = [b[8:36] for b in raw[102:104]]
    assert [unpack("<I", b[24:])[0] for b in live] == [94, 92]
    assert live[0][16:24] == pack("<Q", 0xBFEE34BDEE6B7D19)
    expected = live[0][:16] + pack("<Q", 0xBFEE34BDEE6B7D18) + live[0][24:]
    assert loaded == [expected, live[1]]
    old, new = b'"end_x":-0.9439382225645289', b'"end_x":-0.9439382225645288'
    assert original.count(old) == 1 and old in original.splitlines()[102]
    assert rewritten == original.replace(old, new)


def check_one(data, path, cuts):
    r = Player(path)
    r.new_player = r.pick("::GraphwarReplayPlayer>::new") if path else 0x3D6D70
    save = Save(r.s)
    _, values, raw = record(data, path, cuts, observe=save.observe)
    payload = save.save(raw)
    text = gzip.decompress(payload)
    assert text.endswith(b"\n")
    rows = [json.loads(x) for x in text.splitlines()]
    assert rows == [dict(tick=t, event=ev) for t, ev in values]
    last = values[-1][0]
    summary = r.run(str(storage.SECOND), payload, True)
    assert summary["inflated"] == text
    assert summary["parsed"] == text.split(b"\n")
    assert summary["visits"] == Counter(
        load=1,
        inflate=1,
        lines=1,
        parse=106,
        serialized=105,
        save=1,
        encoder_ready=1,
        finish=1,
    )
    assert summary["log"] == read_scope("gzip", payload, text)
    tags = [(TAGS[next(iter(ev))], t) for t, ev in values]
    assert tags == summary["tags"] == r.loaded
    assert r.tables == dict(checkpoints=[last], clips=[4, last])
    compare_points(raw, r.points, text, summary["plain"])
    assert len(text) == 8941
    assert len(payload) == {(): 1664, (6,): 1668, (7,): 1667}[cuts]
    assert len(summary["packed"]) == len(payload) - 1
    loaded = r.points
    repeat = r.run(str(storage.SECOND), summary["packed"], True)
    assert repeat["plain"] == summary["plain"] and repeat["packed"] == summary["packed"]
    assert r.points == loaded and r.tables == dict(checkpoints=[last], clips=[4, last])
    assert repeat["tags"] == tags and repeat["visits"] == summary["visits"]
    print("sites", *(hex(pc) for pc in (r.s.save, r.s.store, r.load, r.new_player)))
    print(
        "case",
        cuts,
        "input",
        len(text),
        len(payload),
        sha256(payload).hexdigest(),
        "last",
        tags[-8:],
        "tables",
        r.tables,
    )
    print(
        "resave",
        len(summary["plain"]),
        len(summary["packed"]),
        sha256(summary["packed"]).hexdigest(),
        "stable",
    )
    return payload, summary, r.tables


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", required=True)
    players = player_elf_machines(parser.parse_args().player)
    assert set(players.values()) == {62}
    f.emu.SO = str(storage.REF)
    assert sha256(storage.REF.read_bytes()).hexdigest() == f.SHA256
    data = f.server()
    for cuts in ((), (6,), (7,)):
        gc.collect()
        ref = check_one(data, None, cuts)
        for path in players:
            gc.collect()
            got = check_one(data, path, cuts)
            assert got == ref
    print(
        "matched 3 live saves, loads and checkpoint pairs on", len(players), "players"
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    main()
