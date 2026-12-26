"""Observe both player lookups and the published requests during removal.

Retain repeated stores rather than inferring source-level borrows from the
number of counter changes. A split build is a separate negative control.
"""

import argparse
from pathlib import Path
import struct

from unicorn import UC_HOOK_CODE
from remote_server_lifetime import HIGH, SI, OriginalRoom, Room, Trace, duo


def compare(path, names, populated, separated, verbose):
    original = path is None
    m = OriginalRoom(78901) if original else Room(path, 78901)
    if original:
        names = [m.types[a][0] for _, a, _, _ in m.registry]
    trace = Trace(m, names)
    addr = trace.addr["Player"]
    entry = (
        0x475590
        if original
        else m.pick("::GraphwarGameStateManager>::request_remove_player")
    )
    send = 0x3D3530 if original else m.qadd
    hash_pc = 0x47DEC0 if original else m.pick("::hash::BuildHasher>::hash_one::<&u32>")
    active = False
    seen = []

    def observe(u, pc, *_):
        if active:
            what = m.rq(u.reg_read(SI)) - HIGH if pc == send else "hash"
            seen.append((what, trace.state()["Player"]))

    for pc in (send, hash_pc):
        m.uc.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)
    m.uc.ctl_flush_tb()
    if populated:
        for i, (accept, up) in zip((1, 2), duo(), strict=False):
            trace.step(i, accept, up)
    base = 7 if populated else 0
    cases = (91, 94, 999) if populated else (999,)
    for pid in cases:
        assert m.rq(addr + 0x48) == (2 if populated else 0)
        assert trace.state()["Player"] == (1, 4, 0)
        m.wr(addr + 16, struct.pack("<q", base))
        trace.active = active = True
        trace.ops = []
        seen.clear()
        (m.invoke_sparse if original else m.invoke)(entry, m.gsm, pid)
        trace.active = active = False
        assert trace.state()["Player"] == (1, 4, base)
        m.wr(addr + 16, bytes(8))
        expected = [("hash", (2, 4, base + 1))] if populated else []
        for tag in [72, 14] if pid == 91 else [14]:
            expected.append((tag, (2, 4, base)))
        assert seen == expected, (pid, seen)
        ops = [
            (pc, delta)
            for pc, k, f, delta in trace.ops
            if k == "Player" and f == "borrow"
        ]
        want = [1, -1, 1, -1] if separated else ([1, 0, -1] if populated else [1, -1])
        assert [d for _, d in ops] == want, (pid, ops, want)
        if original:
            assert [int(pc, 16) for pc, _ in ops] == (
                [0x4755E8, 0x4756AD, 0x47575A] if populated else [0x4755E8, 0x47569E]
            )
        if verbose:
            print("base", base, "player", pid, "writes", ops, "calls", seen)
    return names


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--player", type=Path, help="Expect the original counter writes.")
    p.add_argument(
        "--split", type=Path, help="Require separate owner and leader borrows."
    )
    p.add_argument("--trace", action="store_true")
    p.add_argument("--check", action="store_true", required=True)
    args = p.parse_args()
    if not __debug__ or not (args.player or args.split):
        p.error("supply a player ELF and run with assertions enabled")
    for populated in (True, False):
        names = compare(None, None, populated, False, args.trace)
        for path, split in [(args.player, False), (args.split, True)]:
            if path:
                compare(path, names, populated, split, args.trace)
    print(
        "4 removal paths checked per build, including a shared reader and an empty table"
    )


if __name__ == "__main__":
    main()
