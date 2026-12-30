"""Track per-draw thread handles and queue leases through scripted roster requests.

Runs Linux ELF code only, with roster_palette's in-memory connections and fixed
ThreadRng buffers. The negative controls edit captured transcripts only.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
from struct import unpack
from unittest.mock import patch

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from player_machine import DI, SI, DX, player_elf_machines
import roster_palette as roster
from team_choice import queued

if not __debug__:
    raise SystemExit("Requires assertions.")
MUT = (1 << 64) - 1


def watch(m, traces):
    original = isinstance(m, roster.room.Server)
    entry = 0x464D10 if original else m.pick("::GraphwarColorManager>::add_team_color")
    active = None
    records = []
    traces.append(records)

    def enter(u, *_):
        nonlocal active
        assert active is None
        mid = u.reg_read(DI)
        ident = u.reg_read(SI) & 0xFFFFFFFF
        team = u.reg_read(DX) & 255
        assert (mid, m.rq(mid - 8), m.rq(mid + 8)) == (m.paint, MUT, m.queue)
        assert not m.rq(m.queue + 16) and m.rq(m.pool) == 1
        active = mid, ident, team, m.rq(m.pool + 0x110), roster.colors(m), [], []

    def write(u, op, p, size, value, _):
        nonlocal active
        if active is None:
            return
        mid, ident, team, saved, before, ops, edits = active
        if p not in (m.pool, m.pool + 0x110, m.queue + 16, mid - 8):
            return
        assert m.rq(mid - 8) == MUT and size == 8
        value &= MUT
        if p in (m.pool, m.pool + 0x110):
            # The harness lends one thread handle at each call. The guest
            # performs the draw, stores its cursor and releases the handle.
            assert not m.rq(m.queue + 16) and m.rq(m.pool) == 2
            ops.append(("refs", value) if p == m.pool else ("cursor", value - saved))
        elif p == m.queue + 16:
            assert m.rq(m.pool) == 1 and roster.colors(m) == before
            ops.append(("queue", value))
            if not value:
                assert queued(m)[-1] == (61, ident)
                cap, base, head, n = unpack("<4Q", m.rd(m.queue + 24, 32))
                edits.append(tuple(m.rd(base + 72 * ((head + n - 1) % cap) + 12, 3)))
        else:
            assert value == 0 and not m.rq(m.queue + 16) and m.rq(m.pool) == 1
            [rgb] = edits
            assert roster.colors(m) == before | {ident: rgb}
            records.append((ident, team, saved, rgb, ops))
            active = None

    m.uc.hook_add(UC_HOOK_CODE, enter, begin=entry, end=entry)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, write)
    m.uc.ctl_flush_tb()


def check_ops(ops, fallback):
    expected = []
    for delta in (2, 3, 4, 5) if fallback else (2,):
        expected.extend([("cursor", delta), ("refs", 1)])
    expected.extend([("queue", MUT), ("queue", 0)])
    assert ops == expected, ops


def run(path, blue, negative):
    traces = []
    start = roster.start

    def linked(m, b):
        start(m, b)
        watch(m, traces)

    with patch.object(roster, "start", linked):
        roster.run(path, blue)
    a, b = traces
    assert len(a) == 18 and a == b
    assert [(a[i][0], a[i][2]) for i in (12, 14)] == [(109, 24), (112, 31)]
    for i, (_, _, _, _, ops) in enumerate(a):
        check_ops(ops, i in (12, 14))
    if negative:
        ops = a[14][-1]
        # Dropped middle release, queue acquired too soon, reused RGB handle.
        for trial in [
            ops[:3] + ops[4:],
            ops[:6] + [ops[8]] + ops[6:8] + [ops[9]],
            ops[:3] + [ops[4]] + ops[6:],
        ]:
            try:
                check_ops(trial, True)
            except AssertionError:
                continue
            raise AssertionError("transcript mutation passed")
    print(
        "matched 18 leases, 16 starts without fallback, 2 with RGB",
        sha256(str(a).encode()).hexdigest()[:20],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--player", type=Path, action="append", required=True)
    args = parser.parse_args()
    roster.emu.SO = str(roster.REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(roster.emu.SO).read_bytes()).hexdigest() == roster.SHA256
    assert set(player_elf_machines(args.player).values()) == {62}
    for path in args.player:
        digest = sha256(path.read_bytes()).digest()
        for blue in (108, 109):
            run(path, blue, args.negative)
            gc.collect()
        assert digest == sha256(path.read_bytes()).digest()


if __name__ == "__main__":
    main()
