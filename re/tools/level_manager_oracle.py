#!/usr/bin/env python3
"""Compare GraphwarLevelManager construction and lookup in both 2.0.60 binaries.

Supply only the initialized TLS RandomState. Run the real insertion, hash,
allocation and lookup code. No game process, assets or network are needed.
"""
import struct
import zlib

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle, MAGIC, a64c
from plane_state_oracle import GodotCalls

OUT = ROOT / "fixtures/level_manager_truth.jsonl"
SEEDS = (0x1234, 0x5678)


def read_string(e, address):
    capacity, ptr, size = struct.unpack("<3Q", e.rd(address, 24))
    assert 0 < size <= capacity < 1024
    return bytes(e.rd(ptr, size))


def inspect(e):
    arm = isinstance(e, AndroidOracle)
    tls = e.alloc(24)
    e.wr(tls, struct.pack("<3Q", *SEEDS, 1))
    calls = GodotCalls(e)
    calls.hook(0x94ecd0, 0x4d4c10, lambda: tls)
    guard = b"\xa5" * 16
    base = e.alloc(80)
    e.wr(base, guard * 5)
    table = base + 16
    if arm:
        e.call(0x404760, sret=table, max_steps=1000000)
        assert e.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC
    else:
        assert e.invoke(0x4ad380, table) == table
    assert e.rd(base, 16) == e.rd(table + 48, 16) == guard
    assert struct.unpack("<3Q", e.rd(table + 24, 24)) == (21, *SEEDS)

    def lookup(key):
        ptr = e.alloc(len(key) + 1)
        e.wr(ptr, key + b"!")
        return e.invoke(0x3fc6d4 if arm else 0x4a51c0, table, ptr, len(key))

    records = {}
    for slot in e.buckets(table, 0x58):
        key = read_string(e, slot)
        value = lookup(key)
        assert key not in records and value == slot + 0x18, (key, hex(value), hex(slot))
        title, description = (read_string(e, value + i) for i in (0, 24))
        tag, limit, modes = struct.unpack("<3I", e.rd(value + 48, 12))
        assert tag in (0, 1)
        # None's payload and the four bytes of tail padding are not data.
        records[key] = (title, description, limit if tag else None, modes)
    assert set(records) == {f"level_{n}".encode() for n in range(21)}
    for miss in (b"", b"level_", b"Level_0", b"level_00", b"level_21", b"level_0\0"):
        assert lookup(miss) == 0, miss
    return records


def main():
    write = fixture_mode(__doc__)
    records = inspect(LinuxOracle())
    assert records == inspect(AndroidOracle())
    rows = []
    for i in range(len(records)):
        key = f"level_{i}"
        title, desc, limit, modes = records[key.encode()]
        rows.append(dict(key=key, title=title.decode(), description_len=len(desc),
                         description_crc32=zlib.crc32(desc), turn_limit=limit, mode_word=modes))
    jsonl(OUT, rows, write)


if __name__ == "__main__":
    main()
