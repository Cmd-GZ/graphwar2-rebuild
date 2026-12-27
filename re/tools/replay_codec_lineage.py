#!/usr/bin/env python3
"""Check 2.0.60 codec source paths and distinguish CRC update from combine.

Run the Linux guest and the Windows gzip portions on one in-memory JSONL line.
Use Android and both macOS images for static call-site checks only.
"""

import argparse
import gzip
from hashlib import sha256
import re
import struct
import zlib

from unicorn import UC_HOOK_CODE, x86_const as x86

from replay_corpus_pair import Reader
from android_grid import ORIGINAL, REF, symbols
from crossarch_emu import A64
from linux_oracle import _require as check
from v2_task_d12_calls import LinuxElf
from replay_storage_pair import REF as ELF
from macos_symbols import Mach, slices
from player_machine import DI, DX, SI, SP
from windows_machine import WindowsMachine


ROW = b'{"event":{"Tick":{"current_tick":5}},"tick":7}\n'
PARTS = [ROW[:32], ROW[32:], b""]
REGISTRY = {b"flate2-1.0.30", b"miniz_oxide-0.7.4", b"serde-1.0.204", b"serde_json-1.0.121"}
VERSION = rb"(?:crc32fast|flate2|miniz_oxide|ryu|serde|serde_derive|serde_json)-\d+\.\d+\.\d+"
PATH = rb"(registry/src/[^/\0]+/|/rust/deps/)(" + VERSION + rb")/src/"


def paths(name, data):
    # No match does not establish absence of a dependency.
    rows = re.findall(PATH, data)
    check(sorted(p for _, p in rows) == sorted(re.findall(VERSION, data)), name)
    expected = REGISTRY | ({b"crc32fast-1.4.2"} if name == "Windows" else set())
    check({p for root, p in rows if root.startswith(b"registry")} == expected, name)
    std = [p for root, p in rows if root == b"/rust/deps/"]
    check(std == ([b"miniz_oxide-0.8.9"] * 2 if name in ("Linux", "Android") else []), name)
    print(name, len(rows), "registry", *sorted(expected), "rust/deps", *sorted(set(std)))


def checked_slot(vm, slot, target):
    check(vm.relative_slots[slot] == vm.rq(slot) == target, hex(slot))


def linux():
    vm = Reader(None)
    image = LinuxElf(ELF)
    paths("Linux", image.data)
    operations = {
        0x508910: "flate2-1.0.30/src/gz/write.rs",
        0x744BE0: "miniz_oxide-0.7.4/src/deflate/stream.rs",
        0x744FA0: "miniz_oxide-0.7.4/src/inflate/stream.rs",
        0x7458C0: "miniz_oxide-0.7.4/src/inflate/core.rs",
    }
    for pc, path in operations.items():
        check(any(f.endswith("/" + path) for f, _, _ in image.fn_locations(pc)), path)
    checked_slot(vm, 0x9BAC98, 0x3C2530)
    checked_slot(vm, 0x9BB110, 0x73F6E0)
    checked_slot(vm, 0x9BE270, 0x749720)
    check(vm.rd(0x73F6E3, 6) == bytes.fromhex("ff2587eb2700"))
    seen, calls, states = [], [], []

    def hit(u, pc, *_):
        calls.append(pc)
        if pc in (0x73F6E0, 0x749720):
            p, n = u.reg_read(SI), u.reg_read(DX)
            check(n <= len(ROW))
            seen.append((pc, vm.rq(u.reg_read(SP)), u.reg_read(DI), vm.rd(p, n)))

        elif pc in (0x3E83A2, 0x508BFE):
            states.append(struct.unpack("<IQI", vm.rd(seen[-1][2] + 4, 16)))
        elif pc == 0x749750:
            # The scalar function gets a CRC value, not the Hasher receiver.
            previous = (b"", ROW[:32], ROW, b"")[len(states)]
            check(u.reg_read(DI) == zlib.crc32(previous))

    for pc in (*operations, 0x73F6E0, 0x749720, 0x749750, 0x3E83A2, 0x508BFE):
        vm.uc.hook_add(UC_HOOK_CODE, hit, begin=pc, end=pc)
    vm.uc.ctl_flush_tb()
    result = vm.run("tick", gzip.compress(ROW, mtime=0), True)
    check(result["plain"] == ROW)
    check([t[0] for t in seen] == [0x73F6E0, 0x749720] * 4)
    check([t[1:] for t in seen[::2]] == [t[1:] for t in seen[1::2]])
    check([t[1] for t in seen[::2]] == [0x3E83A2] * 3 + [0x508BFE])
    check([t[3] for t in seen[::2]] == PARTS + [ROW])
    check(states == [(zlib.crc32(part), len(part), len(part)) for part in (ROW[:32], ROW, ROW, ROW)])
    check(set(operations) <= set(calls) and calls.count(0x749750) == 4)
    return result["packed"]


def windows():
    vm = WindowsMachine()
    paths("Windows", vm.pe.data)
    vm.memory_imports()
    vm.method(("graphwar_game_recorder", "GraphwarGameRecorder"), "save_game", 0x18D320)
    vm.method(("graphwar_replay_reader", "GraphwarReplayReader"), "load_game", 0x18F690)
    for pc, name in ((0x180488720, "6update"), (0x180488760, "7combine")):
        check(any(n.startswith("_ZN9crc32fast6Hasher" + name + "17h") for n in vm.text[pc]))
    # The Location belongs to Hasher::combine, which this sample does not call.
    check(vm.rd(0x18048887E, 3) == bytes.fromhex("4c8d05"))
    loc = 0x180488885 + struct.unpack("<i", vm.rd(0x180488881, 4))[0]
    p, n, line, col = struct.unpack("<QQII", vm.rd(loc, 24))
    check((n, line, col) == (95, 8, 20))
    check(vm.rd(p, n).endswith(b"/crc32fast-1.4.2/src/combine.rs"))
    sp = vm.SP - 8
    uc = vm.uc
    updates, calls = [], []

    def hit(u, pc, *_):
        calls.append(pc)
        if pc == 0x180488720:
            ptr, size = (u.reg_read(k) for k in vm.ARGS[1:3])
            check(size <= len(ROW))
            updates.append(vm.rd(ptr, size))

    for pc in (0x180488720, 0x180488760, 0x180482970, 0x1804830B0):
        uc.hook_add(UC_HOOK_CODE, hit, begin=pc, end=pc)

    def block(start, end):
        uc.reg_write(x86.UC_X86_REG_RSP, sp)
        uc.emu_start(start, end, count=1_000_000)
        check(uc.reg_read(x86.UC_X86_REG_RIP) == end)
        check(uc.reg_read(x86.UC_X86_REG_RSP) == sp)

    ptr = vm.alloc(len(ROW))
    vm.wr(ptr, ROW)
    vm.wq(sp + 0x38, ptr)
    uc.reg_write(x86.UC_X86_REG_RBP, len(ROW))
    block(0x18018D7B8, 0x18018D92E)
    cap, ptr, size = struct.unpack("<3Q", vm.rd(sp + 0x98, 24))
    check(0 < size <= cap < 4096 and updates == [ROW])
    packed = vm.rd(ptr, size)
    check(gzip.decompress(packed) == ROW and 0x180482970 in calls)
    uc.reg_write(x86.UC_X86_REG_RSI, ptr)
    uc.reg_write(x86.UC_X86_REG_R14, size)
    block(0x18018F7EC, 0x18018F8A7)
    cap, ptr, size = struct.unpack("<3Q", vm.rd(sp + 0x68, 24))
    check(size == len(ROW) <= cap and vm.rd(ptr, size) == ROW)
    check(updates == [ROW] + PARTS and 0x1804830B0 in calls and 0x180488760 not in calls)
    return packed


def branch(read, arm, pc, target, tail=False):
    if arm:
        ins = struct.unpack("<I", read(pc, 4))[0]
        op = 0x14000000 if tail else 0x94000000
        delta = target - pc
        check(delta % 4 == 0 and -(1 << 27) <= delta < 1 << 27)
        check(ins == op | ((delta // 4) & 0x3FFFFFF), hex(pc))
    else:
        op, disp = struct.unpack("<Bi", read(pc, 5))
        check(op == (0xE9 if tail else 0xE8) and pc + 5 + disp == target, hex(pc))


def static_paths():
    # save, load -> append -> read, Crc::update -> Hasher::update
    cases = {
        "Android": (0x3D8714, 0x3DA4E4, 0x48D5A4, 0x48D6D8, 0x46EE84, 0x46F05C, 0x6B9344),
        "x86_64": (0x4D348, 0x92333, 0x3ECC0, 0x3EE0B, 0xD92A0, 0xD9404, 0x3C1CB8),
        "arm64": (0xF01A8, 0xBAE40, 0xE0E84, 0xE0FA4, 0x10E428, 0x10E5EC, 0x349E88),
    }
    mac = slices()
    for name, (save, load, append, via, decode, read_at, tail) in cases.items():
        if name == "Android":
            vm = A64(REF)
            check(sha256(vm.data).hexdigest() == ORIGINAL)
            paths(name, vm.data)
            text = symbols(vm)
            [crc] = [a for a, _, s in text if s == "flate2::crc::Crc::update"]
            [update] = [a for a, _, s in text if s == "crc32fast::Hasher::update"]
            read = vm.rd
        else:
            paths(name, mac[name])
            image = Mach(name, mac[name], extra_crates=(b"flate2", b"crc32fast"))
            crc = image.one("<flate2::crc::Crc>::update")
            update = image.one("<crc32fast::Hasher>::update")
            def read(a, n):
                return image.data[a:a+n]
        for pc, target in ((save, crc), (load, append), (via, decode), (read_at, crc)):
            branch(read, name != "x86_64", pc, target)
        branch(read, name != "x86_64", tail, update, True)
        print(name, "static CRC calls", hex(crc), "->", hex(update))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    check(__debug__, "run without -O")
    static_paths()
    a, b = linux(), windows()
    check(a == b and len(a) == 56)
    check(sha256(a).hexdigest() == "e1eaaf2d723416bd27fb79d1b4dc0d4059157ac4766c47510fe7dd05648a1ede")
    print("Linux and Windows: write 47, read 32+15+0, gzip identical", sha256(a).hexdigest())


if __name__ == "__main__":
    main()
