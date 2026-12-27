#!/usr/bin/env python3
"""Execute the original add-bot request with disagreeing connection and local IDs."""
import argparse
from itertools import product
import struct

from linux_oracle import ROOT, LinuxOracle, jsonl
from macos_history import TARGET, load
from macos_module_check import Modules, specializations
from macos_symbols import images
from module_container_oracle import AndroidOracle, targets

OUT = ROOT / 'fixtures/add_bot_requests.jsonl'
SITES = (0x3b31bb, 0x3b3679, 0x3b397a, 0x3b3eb9, 0x3b40d9, 0x3b41f1)
CONNECTION = "GraphwarClientConnectionHandler"
LOCAL = "GraphwarLocalPlayerManager"
MAX = (1 << 32) - 1


def levels(elf):
    for pc in SITES:
        # lea rdi,[r15+0x1f8]; mov esi,level; call [rip+disp]
        assert elf.rd(pc - 12, 8) == bytes.fromhex("498dbff8010000be")
        assert elf.rd(pc, 2) == b"\xff\x15"
        slot = pc + 6 + struct.unpack("<i", elf.rd(pc + 2, 4))[0]
        assert slot == 0x9baaa0 and elf.rq(slot) == 0x516970
        yield elf.u32(pc - 4)


def run(e, adds, entry, values, *, serialize=False):
    modules = e.module_container()
    handlers = []
    for key in (CONNECTION, LOCAL):
        rc = e.rc(128)
        e.add_module(modules, adds[key], rc)
        handlers.append(rc)
    client = e.alloc(72)
    queue, data = e.rc(64), e.alloc(72 * 8)
    e.wq(client, queue)
    e.wq(client + 64, modules)
    packed = e.alloc(24)
    for (connected, connection_id), local, index in product(
        ((0, 18), (1, 0), (1, 18), (1, MAX)), (0, 1), range(len(values))
    ):
        level = values[index]
        e.wr(handlers[0] + 24, struct.pack("<II", connected, connection_id))
        # The local manager's ID follows Vec<u32> inside the Rc<RefCell<_>>.
        e.wr(handlers[1] + 24 + 24, struct.pack("<II", local, 42))
        # Exercise an occupied queue whose first record is the last slot.
        prefix = struct.pack("<Q", 2**63 + 31) + bytes(64)
        e.wr(data + 7 * 72, prefix)
        e.wr(queue + 24, struct.pack("<8Q", 8, data, 7, 1, 0, 8, 0, 0))
        e.invoke(entry, client, level)
        assert e.rd(data + 7 * 72, 72) == prefix and e.rq(queue + 40) == 7
        assert [e.rq(p + 16) for p in (modules, queue, *handlers)] == [0] * 4
        assert [e.rq(p) for p in (modules, queue, *handlers)] == [8, 8, 9, 9]
        n = e.rq(queue + 48) - 1
        assert n in (0, 1)
        record = e.rd(data, 16).hex() if n else None
        row = dict(connected=bool(connected), connection_id=connection_id, local=bool(local),
                   local_id=42, index=index if index < len(SITES) else None, level=level, record=record)
        if serialize and n:
            e.invoke(0x504500, packed, data)
            row["wire"] = e.rd(e.rq(packed + 8), e.rq(packed + 16)).decode()
        yield row


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--history', action='store_true')
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    args = ap.parse_args()
    elf = LinuxOracle()
    values = [*levels(elf), 0, MAX]
    slots = {arch: {name: add for name, _, add, *_ in targets(arch)} for arch in ("x86", "arm64")}
    rows = list(run(elf, slots["x86"], 0x516970, values, serialize=True))
    common = [{k: v for k, v in row.items() if k != "wire"} for row in rows]
    assert list(run(AndroidOracle(), slots["arm64"], 0x408e7c, values)) == common
    versions = load()[0] if args.history else {TARGET: images()}
    for version, slices in versions.items():
        for mach in slices.values():
            add = specializations(mach, "graphwar_module_container::GraphwarModuleContainer", "add_module")
            entry = mach.one("<graphwarrust::graphwar_game_client::GraphwarGameClient>::request_add_bot")
            assert list(run(Modules(mach), add, entry, values)) == common
        print(version, "both slices matched", len(rows), "client requests")
    jsonl(OUT, rows, args.write)


if __name__ == "__main__":
    main()
