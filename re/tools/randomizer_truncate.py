"""Compare prefix completion, RNG use and final truncation in supplied images.

An unchanged final length can still be stored twice. Observe the length of the
incoming Vec separately from the three words copied into the output slot.
"""

import argparse
import hashlib
from itertools import product
from pathlib import Path
from struct import pack, unpack
import re
from subprocess import check_output

from unicorn import (
    UC_HOOK_MEM_WRITE,
    UC_HOOK_MEM_READ,
    arm64_const as a,
    x86_const as x,
)
from guest_random import attach
from linux_oracle import LinuxOracle, _require as check
from module_container_oracle import AndroidOracle
from crossarch_emu import A64, MAGIC
from macos_machine import MachMachine, mac_imports
from macos_symbols import images
from windows_machine import WindowsMachine
from randomizer_rng import SITES, THREAD
from region_buckets import CONSTANT, VALUE
from normal_lifetime import Library
from player_machine import player_elf_machines


# In each original the push and the shared suffix store have distinct addresses.
STORES = {
    "Linux": (0x4EE19E, 0x4EE2FF),
    "Android": (0x447458, 0x447554),
    "windows": (0x18002F648, 0x18002F776),
    "macos-x86_64": (0x9B71D, 0x9B86A),
    "macos-arm64": (0xC3224, 0xC3324),
}


def check_writes(label, role, name, n, missing, final, writes):
    expected = list(range(n + 1, n + missing + 1))
    # An empty vector appends its first leaf, but has no final truncation store.
    truncate = not missing or (role != "previous" and n > 0)
    if truncate:
        expected.append(final)
    check([value for _, value in writes] == expected, (label, name, writes, expected))
    if role == "original":
        push, end = STORES[label]
        check(
            [pc for pc, _ in writes] == [push] * missing + [end] * int(truncate),
            (label, name, "store sites", writes),
        )


def entry(vm, arm, lib):
    if not lib:
        sites = SITES["android" if arm else "linux"]
        return sites[0], sites[-1]
    if not arm:
        return vm.methods[0], vm.getter
    names = check_output(["nm", "-nC", "--defined-only", lib], text=True)

    def lookup(pattern):
        hits = [
            int(m[1], 16)
            for m in re.finditer(r"^([0-9a-f]+) [tT] " + pattern + r"$", names, re.M)
        ]
        check(len(hits) == 1, (pattern, hits))
        return hits[0]

    return lookup(
        r"(?:<gw2_rebuild::math_function::FunctionRandomizer>|gw2_rebuild::math_function::FunctionRandomizer)::adjust_tokens"
    ), lookup(re.escape(THREAD))


def make_vm(lib, arm):
    if lib:
        vm = A64(lib) if arm else Library(lib)
        check(vm.data == lib.read_bytes(), lib)
    else:
        vm = AndroidOracle() if arm else LinuxOracle()
    return vm


def run(label, lib, arm, role, *, mac=None):
    if mac is not None:
        vm = MachMachine(mac)
        storage = mac_imports(vm)
        pc, getter = SITES[mac.arch][0], SITES[mac.arch][-1]
        check(
            pc
            == mac.one(
                "<graphwarrust::math_function::FunctionRandomizer>::adjust_tokens"
            ),
            label,
        )
        image = mac.data
    elif not lib and label == "windows":
        vm = WindowsMachine()
        storage = vm.memory_imports()
        pc = vm.method(
            ("math_function", "FunctionRandomizer"), "adjust_tokens", 0x2F580
        )
        getter = vm.pe.image_base + 0x4AFC20
        image = vm.pe.data
    else:
        vm = make_vm(lib, arm)
        pc, getter = entry(vm, arm, lib)
        storage = vm.sizes
        image = vm.data

    def layout_of(n):
        return (16 * n, 8) if isinstance(vm, WindowsMachine) else 16 * n

    ip = a.UC_ARM64_REG_PC if arm else x.UC_X86_REG_RIP
    rng, _ = attach(vm, getter, arm, bytes(32))
    src, dst = vm.alloc(24), vm.alloc(24)
    writes = []
    reads = []

    def write(uc, op, addr, size, value, data):
        check((addr, size) == (src + 16, 8), (addr, size))
        writes.append((uc.reg_read(ip), value))

    def read(uc, op, addr, size, value, data):
        check(
            (addr - ptr) % 16 == 0 and size in (1, 2, 4, 8),
            ("token read", addr - ptr, size),
        )
        reads.append((uc.reg_read(ip), (addr - ptr) // 16))

    vm.uc.hook_add(UC_HOOK_MEM_WRITE, write, begin=src + 16, end=src + 23)

    print(label, hashlib.sha256(image).hexdigest(), hex(pc))
    tests = [
        ("empty", [], [], 1),
        ("whole", [0], [0], 0),
        ("extra", [0, 3, 14], [0], 0),
        ("compound", [3, 0, 1, 0], [3, 0, 1], 0),
        ("unary", [14], [14], 1),
        ("left", [3, 0], [3, 0], 1),
        ("plus", [3], [3], 2),
        ("many", [3, 3, 14], [3, 3, 14], 3),
        ("both", [3, 14, 3, 0], [3, 14, 3, 0], 2),
        ("exact", [3, 0, 1], [3, 0, 1], 0),
        ("nested", [14, 3, 0, 14], [14, 3, 0, 14], 1),
        ("deep", [3] * 5, [3] * 5, 6),
    ]
    cases = changed = grew = 0
    for mode, selector, case, layout in product(
        (0, 1), (0, 24, 25, 41, 42, 49), tests, ("exact", "one-spare", "roomy")
    ):
        name, tokens, keep, missing = case
        n = len(tokens)
        initial = {"exact": n, "one-spare": n + 1, "roomy": 16}[layout]
        ptr = vm.alloc(initial * 16) if initial else 8
        if initial:
            storage[ptr] = layout_of(initial)
            vm.wr(
                ptr,
                b"".join(pack("<2Q", t, 0) for t in tokens).ljust(
                    initial * 16, b"\x00"
                ),
            )
            hook = vm.uc.hook_add(
                UC_HOOK_MEM_READ,
                read,
                begin=ptr,
                end=ptr + initial * 16 - 1,
            )
        vm.wr(src, pack("<3Q", initial, ptr, n))
        vm.wr(dst, b"\xcc" * 24)
        payload = (
            pack("<IQ", selector, CONSTANT) if selector < 25 else pack("<I", selector)
        )
        vm.wr(rng + 16, (payload * missing).ljust(256, b"\xa5"))
        vm.wq(rng + 0x110, 0)
        reads.clear()
        writes.clear()
        if lib and arm:
            vm.call(pc, (mode, src), sret=dst, max_steps=100000)
            check(vm.uc.reg_read(ip) == MAGIC, "Android did not return")
        else:
            vm.invoke(pc, dst, mode, src)
        if initial:
            vm.uc.hook_del(hook)
        tag = 17 if selector < 25 else (mode if selector >= 42 else 0)
        want = keep + [tag] * missing
        cap, out, length = unpack("<3Q", vm.rd(dst, 24))
        capacity = initial
        while capacity < len(want):
            capacity = max(4, capacity * 2)
        check(
            (cap, length) == (capacity, len(want)),
            (label, name, initial, cap, length, capacity, len(want)),
        )
        check(
            (out != ptr) == (initial != capacity) and storage[out] == layout_of(cap),
            (label, name, ptr, out, cap),
        )
        cases += 1
        grew += int(initial != capacity)
        changed += int(n > 0 and missing > 0)
        check(
            vm.rq(rng) == 2 and vm.rq(rng + 0x110) == missing * len(payload) // 4,
            (label, name, "rng"),
        )
        check(
            [vm.rq(out + 16 * i) for i in range(length)] == want,
            (label, name, "tags"),
        )
        if tag == 17:
            check(
                all(vm.rq(out + 16 * i + 8) == VALUE for i in range(n, length)),
                (label, name, "const"),
            )
        check(
            [i for _, i in reads] == list(range(len(keep))),
            (label, name, reads),
        )
        if mode == 1 and selector == 42 and layout == "exact":
            print(
                name,
                ",".join(hex(k) + ":" + str(v) for k, v in writes),
                "length",
                length,
            )
        check_writes(label, role, name, n, missing, len(want), writes)
    check((cases, changed, grew) == (432, 252, 144), (label, cases, changed, grew))
    print(
        label, "PASS", cases, "nonempty incomplete", changed, "growth", grew, flush=True
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--previous", type=Path, action="append", default=[])
    p.add_argument("--player", type=Path, action="append", default=[])
    args = p.parse_args()
    check(__debug__, "assertions disabled")
    run("Linux", None, False, "original")
    run("Android", None, True, "original")
    run("windows", None, False, "original")
    macs = images()
    check(
        {m.arch for m in macs.values()} == {"x86_64", "arm64"} and len(macs) == 2,
        "macOS images",
    )
    for m in macs.values():
        run("macos-" + m.arch, None, m.arch == "arm64", "original", mac=m)
    for path, machine in player_elf_machines(args.previous, args.player).items():
        run(
            str(path),
            path,
            machine == 183,
            "player" if path in args.player else "previous",
        )
