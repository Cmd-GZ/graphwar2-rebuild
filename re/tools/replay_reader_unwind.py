#!/usr/bin/env python3
"""Check load_game's return slot and injected cleanup at FileAccess unreference.

Run one in-memory GameNameInfo twice per Linux ELF. On the second pass, enter
the call site's LSDA cleanup directly and stop before calling _Unwind_Resume.
This does not exercise a real panic, Godot destruction or the caller's cleanup.
"""

import argparse
import gzip
import json
from pathlib import Path
import subprocess

from unicorn import UC_HOOK_CODE

from replay_corpus_pair import Reader, TAGS, UNWRITTEN, read_scope
from player_machine import AX, DI, DX, IP, SP
from replay_control_oracle import named, packed
from replay_storage_pair import REF, TAG, check, words
from v3_gap_b6_backend_drop import (
    Elf,
    GenericElf64,
    disasm_arm64,
    disasm_x64,
    parse_elf_eh_frame,
    parse_lsda,
    resolve_arm64_call,
    resolve_x64_call,
)

EVENT = named("hello")
RAW = packed([EVENT])
TEXT = gzip.decompress(RAW)
LOG = read_scope("gzip", RAW, TEXT)
BEFORE_UNREF = LOG[: LOG.index("file_unref")]
MARKER = 0xABBAF00D


def cleanup(read, fde, site, resume):
    start, end, lsda = fde
    check(lsda and start <= site.address < end, "missing LSDA or call outside load_game")
    rows = parse_lsda(read(lsda, 1024), start, lsda)
    [(lo, hi, pad, action)] = [r for r in rows if r[0] <= site.address < r[1]]
    check(
        site.address + site.size <= hi and start <= pad < end and action == 0,
        "unreference must have a cleanup-only landing pad",
    )
    print(
        f"load_game {start:#x}..{end:#x} unreference {site.address:#x} LSDA {lsda:#x} "
        f"range {lo:#x}..{hi:#x} pad {pad:#x} resume call {resume:#x}"
    )
    return pad


def normal_sites(sites, rows, calls, panic):
    normal = []
    for ins in sites:
        [(_, hi, pad, action)] = [row for row in rows if row[0] <= ins.address < row[1]]
        check(ins.address + ins.size <= hi, "truncated unreference call")
        if action == 0:
            normal.append(ins)
        else:
            check(
                action == 1 and any(i.address == pad and dest and dest[0] == panic for i, dest in calls),
                "unrecognized nested unreference landing pad",
            )
            print(f"nested unreference {ins.address:#x} panic_in_cleanup {pad:#x}")
    return normal


def linux_sites(vm, path):
    elf = Elf(path or REF)
    eh = elf.sec(".eh_frame")
    fde = parse_elf_eh_frame(elf.data, eh["offset"], eh["size"], eh["addr"])[vm.load]
    start, end, _ = fde
    if vm.ref:
        check(vm.relative_slots[0x9BAC98] == 0x3C2530, "Linux relocation control")
        resume = 0x94B340  # Statically linked libunwind in the SHA-checked original.
    else:
        # Follow the PLT jump to the named import in this build.
        relocs = subprocess.check_output(["readelf", "-rW", path], text=True)
        [slot] = [
            int(cols[0], 16)
            for cols in map(str.split, relocs.splitlines())
            if len(cols) >= 5
            and cols[2] == "R_X86_64_JUMP_SLOT"
            and cols[4].split("@")[0] == "_Unwind_Resume"
        ]
        plt = elf.sec(".plt")
        jumps = disasm_x64(elf.read(plt["addr"], plt["size"]), plt["addr"])
        [resume] = [
            i.address
            for i in jumps
            if i.mnemonic == "jmp" and resolve_x64_call(i, {slot: slot}) == (slot, slot)
        ]

    code = disasm_x64(vm.rd(start, end - start), start)
    calls = [(i, resolve_x64_call(i, vm.relative_slots)) for i in code if i.mnemonic == "call"]
    sites = [i for i, dest in calls if dest and dest[0] == vm.s.unref]
    if not vm.ref and len(sites) == 2:
        # An inlined destructor can repeat unreference while unwinding. It
        # must terminate on a second unwind, unlike the ordinary call.
        rows = parse_lsda(elf.read(fde[2], 1024), start, fde[2])
        sites = normal_sites(sites, rows, calls, vm.one("core::panicking::panic_in_cleanup"))
    [unref] = sites
    [stop] = [i.address for i, dest in calls if dest and dest[0] == resume]
    pad = cleanup(elf.read, fde, unref, stop)
    check(pad in {i.address for i in code}, "pad is not an instruction boundary")
    return unref.address, pad, stop


def android_sites(path):
    """Static only. The other unreference call is inside an unwind path."""
    elf = GenericElf64(path, "android_arm64")
    names = elf.symtab_names()

    def symbols(fragment):
        return {p for p, _, n in names if fragment in n}

    [load] = symbols("GraphwarReplayReader9load_game17h")
    fde = elf.fdes[load]
    start, end, _ = fde
    code = disasm_arm64(elf.read_va(start, end - start), start)
    calls = {i.address: resolve_arm64_call(i) for i in code if i.mnemonic == "bl"}
    site = next(i for i in code if i.address == 0x3DA548)
    check(calls[site.address] in symbols("RefCounted11unreference17h"))
    check(calls[0x3DA96C] in symbols("_Unwind_Resume"))
    pad = cleanup(elf.read_va, fde, site, 0x3DA96C)
    branch = next(i for i in code if i.address == pad + 4)
    check(branch.mnemonic == "b" and resolve_arm64_call(branch) == 0x3DA900)
    [free] = symbols("___rust_dealloc")
    check([calls[p] for p in (0x3DA910, 0x3DA950, 0x3DA964)] == [free] * 3)
    # Multiple codegen units contain copies. Verify the one actually called.
    drops = symbols("drop_in_place$LT$graphwarrust..graphwar_event..GraphwarEvent$GT$17h")
    check(calls[0x3DA92C] in drops, "Android event drop")
    print("Android arm64 static only: dealloc, event drop, dealloc, dealloc")


class BeforeResume(Exception):
    pass


def exercise(path, *, previous=False):
    vm = Reader(path)
    site, pad, stop = linux_sites(vm, path)
    hits = []
    inject = False

    def at_call(u, *_):
        check(vm.reading and vm.rq(u.reg_read(DI)) == vm.gdfile, "wrong file")
        check(vm.log == BEFORE_UNREF and vm.parsed == TEXT.split(b"\n"), vm.log)
        # Identify the two allocations by the active event's own fields.
        [vec] = [p for p, shape in vm.blocks.items() if shape == (4 * 80, 8)]
        check(vm.rq(vec) == TAG + TAGS["GameNameInfo"] and vm.u32(vec + 72) == 1)
        name = vm.rq(vec + 16)
        check(vm.rd(vec + 8, 24) == words(5, name, 5) and vm.rd(name, 5) == b"hello")
        owned = {name: (5, 1), vec: (320, 8)}
        tracked = {role: p for p, role in vm.tracked.items()}
        check(set(tracked) == {"filename", "path"})
        file, target = tracked["filename"], tracked["path"]
        # Machine tracks live blocks in allocation order, including reallocations.
        expected = {**vm.fixed, file: (3, 1), target: (30, 1), **owned}
        check(
            list(vm.blocks.items()) == list(expected.items()),
            "unexpected allocations or order at unreference",
        )
        check(
            vm.rd(vm.dest, 24) == (words(4, vec, 1) if previous else UNWRITTEN),
            "unexpected return slot at unreference",
        )
        if vm.ref:
            check(vm.rd(u.reg_read(SP) + 0x88, 24) == words(4, vec, 1), "Linux local Vec")
        hits.append((owned, target, name, vec, file, len(vm.frees)))
        if inject:
            vm.tracked.update({name: "name_payload", vec: "events"})
            u.reg_write(AX, MARKER)
            u.reg_write(DX, 0)  # cleanup selector
            u.reg_write(IP, pad)

    def at_resume(u, *_):
        check(inject and u.reg_read(DI) == MARKER, "wrong unwind exception")
        raise BeforeResume

    for pc, hook in [(site, at_call), (stop, at_resume)]:
        vm.uc.hook_add(UC_HOOK_CODE, hook, begin=pc, end=pc)
    vm.uc.ctl_flush_tb()
    normal = vm.run("123", RAW, True)
    check(len(hits) == 1 and vm.published == previous and normal["log"] == LOG)
    published = vm.published
    check(normal["inflated"] == TEXT and normal["capacity"] == 4)
    check(
        json.loads(normal["plain"]) == EVENT
        and gzip.decompress(normal["packed"]) == normal["plain"]
    )
    inject = True
    try:
        vm.run("123", RAW, True)
    except BeforeResume:
        check(len(hits) == 2)
    else:
        raise AssertionError("did not reach _Unwind_Resume")
    owned, target, name, vec, file, first = hits[-1]
    expected = [target, file] if previous else [target, name, vec, file]
    check(vm.frees[first:] == expected, ("cleanup order", vm.log))
    live = owned if previous else {}
    check(vm.blocks == {**vm.fixed, **live}, "unexpected allocations at resume")
    check(
        vm.rd(vm.dest, 24) == (words(4, vec, 1) if previous else UNWRITTEN),
        "return slot changed during cleanup",
    )
    check(vm.return_at_unref is None, "unreference stub ran during injection")
    print(
        "slot",
        "written" if published else "unwritten",
        "injected cleanup",
        vm.log[len(BEFORE_UNREF) :],
        "extra live",
        sorted(live.values()),
    )
    return normal


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path, help="require the pre-fix ownership difference")
    parser.add_argument("--player", type=Path, help="require the original ownership order")
    parser.add_argument(
        "--android", type=Path, help="also locate the original arm64 cleanup statically"
    )
    args = parser.parse_args()
    if not (args.previous or args.player):
        parser.error("provide --previous and/or --player with unstripped Linux player builds")
    check(__debug__, "do not use -O")
    original = exercise(None)
    if args.previous:
        check(exercise(args.previous, previous=True) == original, "previous normal round trip")
    if args.player:
        check(exercise(args.player) == original, "player normal round trip")
    if args.android:
        android_sites(args.android)
    print("PASS synthetic normal round trip and injected Linux cleanup")


if __name__ == "__main__":
    main()
