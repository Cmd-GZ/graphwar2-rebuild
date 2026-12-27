#!/usr/bin/env python3
"""Check the life manager's typed ID collector and drive it over mixed live/dead tables.

The Mac names distinguish Map<Keys, closure> from Copied<Keys>. Run the
selected entry in each image. Linux and Android names are not inferred
from result order; a structurally different collector can return the same IDs.
"""

import argparse
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_IMM
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ
from unicorn.arm64_const import UC_ARM64_REG_LR

from itch_reference import REF, require
from linux_oracle import LinuxOracle
from macos_machine import MachMachine, mac_imports
from macos_symbols import Mach, slices
from manager_callbacks import seed_map
from manager_constructor_oracle import ArmClient
from player_machine import Machine, SP
from value_sites import COLLECT, SITES
from value_tables_oracle import sret

KEYS = "std::collections::hash::map::Keys<u32, bool>"
ITER = "core::iter::adapters::"
TRAIT = "<alloc::vec::Vec<u32> as alloc::vec::spec_from_iter_nested::SpecFromIterNested<u32, "
COUNTS = (0, 1, 2, 7, 15, 16, 17, 28)
KEYS_IN = (0, 0xFFFFFFFF, 0x80000000, *(i * 129 for i in range(1, 26)))


def names(crate, previous=False):
    owner = f"<{crate}::graphwar_life_manager::GraphwarLifeManager>::get_all_entities"
    adapter = f"map::Map<{KEYS}, {owner}::{{closure#0}}>"
    if previous:
        adapter = f"copied::Copied<{KEYS}>"
    return owner, f"{TRAIT}{ITER}{adapter}>>::from_iter"


def other_owners():
    # These three closures collect u32 keys from 8-byte buckets too. LLVM
    # can merge the resulting code even with distinct Keys value types.
    for module, ty, method in (
        ("turn", "Turn", "initialize_players_turns"),
        ("turn", "Turn", "initialize_soldiers_turns"),
        ("game_state", "GameState", "remove_all_players"),
    ):
        owner = (
            f"<gw2_rebuild::graphwar_{module}_manager::Graphwar{ty}Manager>::{method}"
        )
        keys = KEYS.replace("bool", "u32")
        yield (
            owner,
            f"{TRAIT}{ITER}map::Map<{keys}, {owner}::{{closure#0}}>>>::from_iter",
        )


def resolve(symbols, crate, previous=False, player=None):
    def one(name):
        sites = [pc for pc, n in symbols if n == name]
        require(len(sites) == 1, f"missing or ambiguous {name}: {sites}")
        return sites[0]

    owner, name = names(crate, previous)
    getter, target = one(owner), one(name)
    require([s for p, s in symbols if p == getter] == [owner], "alias at getter")
    aliases = [s for p, s in symbols if p == target]
    if aliases != [name]:
        require(
            player is not None and not previous and crate == "gw2_rebuild",
            f"alias at {target:#x}: {aliases}",
        )
        expected = dict(other_owners())
        require(
            sorted(aliases) == sorted([name, *expected.values()]), "collector alias set"
        )
        cs = Cs(CS_ARCH_X86, CS_MODE_64)
        cs.detail = True
        for method, instance in expected.items():
            entry = one(method)
            require(one(instance) == target, "alias target")
            end = min(pc for pc, _ in symbols if pc > entry)
            edges = [
                ins.address
                for ins in cs.disasm(player.rd(entry, end - entry), entry)
                if ins.mnemonic == "call"
                and ins.operands[0].type == X86_OP_IMM
                and ins.operands[0].imm == target
            ]
            require(len(edges) == 1, f"alias caller {method}: {edges}")
            print(f"{method}: {edges[0]:#x} -> {target:#x}")
    return getter, target


def check_call(vm, target, arm, uc, start, end):
    pc = uc.reg_read(UC_ARM64_REG_LR) - 4 if arm else vm.rq(uc.reg_read(SP)) - 5
    require(start < pc < end, f"unexpected call site {pc:#x}")
    if arm:
        (word,) = struct.unpack("<I", vm.rd(pc, 4))
        require(word == 0x94000000 | (((target - pc) >> 2) & 0x3FFFFFF), "expected BL")
    else:
        op, displacement = struct.unpack("<Bi", vm.rd(pc, 5))
        require(op == 0xE8 and pc + 5 + displacement == target, "expected CALL")
    return pc


def drive(linux, vm, getter, target, expected=None):
    android = isinstance(vm, ArmClient)
    mac = isinstance(vm, MachMachine)
    mutexes = {}
    if mac:
        mac_imports(vm, mutexes=mutexes)
    arc, receiver, out = vm.alloc(128), vm.alloc(72), vm.alloc(24)
    vm.wr(arc, struct.pack("<2Q112x", 1, 1))
    vm.wr(receiver, struct.pack("<16xQ48x", arc))
    table = arc + (32 if mac else 24)
    sites, reads = [], []

    def locked():
        if mac:
            return list(mutexes.values()) == [True]
        return vm.rd(arc + 16, 4) == b"\x01\0\0\0"

    def entered(uc, pc, *args):
        require(locked(), "collector entered without lock")
        site = check_call(vm, target, android or (mac and vm.arm), uc, getter, end)
        sites.append(site)

    def bucket(uc, access, addr, size, value, context):
        require(locked(), "read outside lock")
        require(
            size == 4 and addr in addresses, f"unexpected bucket read {addr:#x}/{size}"
        )
        reads.append(addr)

    if mac:
        end = getter + len(vm.image.span(getter))
    elif expected:
        end = expected + 5
    else:
        end = min(pc for pc, _ in vm.symbols if pc > getter)
    vm.uc.hook_add(UC_HOOK_CODE, entered, begin=target, end=target)
    results = []
    for n in COUNTS:
        for mask in (0, 1, 2):
            entries = {
                key: struct.pack("<I?3x", key, i % 2 if mask == 2 else mask)
                for i, key in enumerate(KEYS_IN[:n])
            }
            seed_map(linux, vm, table, 8, entries)
            # Fill the neighbouring death table with a distinct extra ID.
            seed_map(linux, vm, table + 48, 8, {31: struct.pack("<II", 31, 120)})
            ctrl = vm.rq(table)
            addresses = list(LinuxOracle.buckets(vm, table, 8))
            ordered = b"".join(vm.rd(p, 4) for p in addresses)
            reads.clear()
            vm.wr(out, b"\xaa" * 24)
            hook = vm.uc.hook_add(
                UC_HOOK_MEM_READ, bucket, begin=ctrl - 256, end=ctrl - 1
            )
            if android:
                # The Android specialization receives the inner Arc pointer in x1.
                vm.invoke(getter, out, arc)
            else:
                sret(vm, getter, out, receiver)
            vm.uc.hook_del(hook)
            require(
                not any(mutexes.values()) if mac else vm.rd(arc + 16, 4) == bytes(4),
                "unlock",
            )
            require(len(sites) == len(results) + 1, "expected one collector call")
            require(reads == addresses, f"key reads {n}/{mask}: {reads} != {addresses}")
            cap, data, length = struct.unpack("<QQQ", vm.rd(out, 24))
            require(
                length == n and cap >= length and len(ordered) == n * 4, "Vec shape"
            )
            require(not n or vm.rd(data, n * 4) == ordered, "bucket order")
            results.append(ordered)
    require(
        len(set(sites)) == 1 and (expected is None or sites[0] == expected),
        "collector site",
    )
    print(
        f"{getter:#x} -> {sites[0]:#x} -> {target:#x}: {len(results)} calls, "
        f"{sum(map(len, results)) // 4} ID reads"
    )
    return results


def controls(linux, path, player):
    crate = "gw2_rebuild"
    count = 0

    def reject(label, callback, marker):
        nonlocal count
        try:
            callback()
        except ValueError as e:
            if marker not in str(e):
                raise
            count += 1
            print(label, marker)
            return
        raise ValueError("accepted " + label)

    def symbol_cases():
        # Substitute just the collector name in the previous build.
        m = Machine(path)
        old = list(m.symbols)
        owner, generic = names(crate)
        copied = names(crate, True)[1]
        getter, target = resolve(old, crate, True)
        reject("old as corrected", lambda: resolve(old, crate), "missing or ambiguous")
        new = [(p, generic if n == copied else n) for p, n in old]
        require(resolve(new, crate) == (getter, target), "synthetic name control")
        reject(
            "corrected as old",
            lambda: resolve(new, crate, True),
            "missing or ambiguous",
        )
        for pos, change in [(0, (getter, owner)), (1, (target, generic))]:
            for label, variant, marker in [
                ("missing", [s for s in new if s != change], "missing or ambiguous"),
                ("duplicate", new + [change], "missing or ambiguous"),
                ("alias", new + [(change[0], change[1] + "__other")], "alias at"),
            ]:
                reject(f"{pos} {label}", lambda: resolve(variant, crate), marker)
        for oldstr, newstr in [
            ("closure#0", "closure#1"),
            ("bool", "u32"),
            ("Keys<", "Iter<"),
        ]:
            mutant = [
                (p, n.replace(oldstr, newstr) if n == generic else n) for p, n in new
            ]
            reject(newstr, lambda: resolve(mutant, crate), "missing or ambiguous")
        reject(
            "missing call",
            lambda: drive(linux, m, getter, target + 2),
            "expected one collector call",
        )
        reject(
            "wrong pc",
            lambda: drive(linux, Machine(path), getter, target, getter + 1),
            "unexpected call site",
        )

    def runtime_case(label, marker):
        m = Machine(path)
        getter, target = resolve(m.symbols, crate, True)
        calls = 0
        capture = m.invoke

        def run(site, out, manager):
            nonlocal calls
            calls += 1
            arc = m.rq(manager + 16)
            if label == "unlocked":

                def unlock(*args):
                    m.wr(arc + 16, bytes(4))

                m.uc.hook_add(UC_HOOK_CODE, unlock, begin=target, end=target)
            result = capture(site, out, manager)
            if label == "stale lock":
                m.wr(arc + 16, b"\x01")
            if label == "length":
                m.wr(out + 16, b"\x09")
            if label == "order" and calls == 7:
                data = m.rq(out + 8)
                m.wr(data, m.rd(data + 4, 4))
            return result

        m.invoke = run
        reject(label, lambda: drive(linux, m, getter, target), marker)

    symbol_cases()
    for name, error in [
        ("unlocked", "lock"),
        ("stale lock", "unlock"),
        ("length", "Vec shape"),
        ("order", "bucket order"),
    ]:
        runtime_case(name, error)
    m = Machine(player)
    getter, target = resolve(m.symbols, crate, player=m)
    bad = list(m.symbols) + [(target, names(crate, True)[1])]
    reject(
        "mixed collector aliases",
        lambda: resolve(bad, crate, player=m),
        "collector alias set",
    )
    if sum(pc == target for pc, _ in m.symbols) > 1:
        owner, _ = next(other_owners())
        begin = m.one(owner)
        end = min(pc for pc, _ in m.symbols if pc > begin)
        # Mask the caller body without changing its symbols.
        m.wr(begin, b"\x90" * (end - begin))
        reject(
            "missing alias edge",
            lambda: resolve(m.symbols, crate, player=m),
            "alias caller",
        )
    print("rejected", count)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    if args.negative and not (args.previous and args.player):
        parser.error("--negative requires both --previous and --player")
    linux = Machine(REF / "game/libgraphwarrust.so", reference=True)
    if args.negative:
        controls(linux, args.previous[0], args.player[0])
    [(site, getter)] = SITES[COLLECT].items()
    truth = drive(linux, linux, getter, COLLECT, site)
    print("Android arm64")
    require(drive(linux, ArmClient(), 0x496D0C, 0x3B381C, 0x496DA0) == truth, "Android")
    for arch, data in slices().items():
        image = Mach(arch, data, extra_crates=(b"",))
        symbols = [(pc, name) for name, starts in image.names.items() for pc in starts]
        print(f"Mac {arch} Map<Keys, closure>")
        addresses = resolve(symbols, "graphwarrust")
        require(drive(linux, MachMachine(image, lse=True), *addresses) == truth, arch)
    for old, paths in [(False, args.player), (True, args.previous)]:
        for path in paths:
            player = Machine(path)
            addresses = resolve(player.symbols, "gw2_rebuild", old, player)
            print("Copied<Keys>" if old else "Map<Keys, closure>")
            require(drive(linux, player, *addresses) == truth, str(path))


if __name__ == "__main__":
    main()
