#!/usr/bin/env python3
"""Observe the save entry with two simulated file addresses and three I/O outcomes.

Compare legacy external file handles (--previous) and local ones (--player)
against the original for each requested architecture. Godot I/O is stubbed.
"""

from pathlib import Path
import argparse

from unicorn import (
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    UC_HOOK_CODE,
    UC_MEM_READ,
    UC_MEM_WRITE,
)
from unicorn.arm64_const import UC_ARM64_REG_X1 as X1, UC_ARM64_REG_PC as PC
from player_machine import SI, IP, player_elf_machines
from player_config_lifetime import Profile
from android_profile_pair import Session


def observe(vm, arm, expect):
    image, savelist = (vm.e, vm.saves) if arm else (vm.vm, vm.saves)
    assert len(savelist) == 1
    pc = savelist[0]
    uc = image.uc
    second = X1 if arm else SI
    place = PC if arm else IP
    hosts = [image.alloc(128), image.alloc(128)]

    def switch(u, *_):
        assert not enter
        enter.append(pc)
        u.reg_write(second, host)

    def touch(u, kind, addr, size, data, which):
        assert kind in (UC_MEM_READ, UC_MEM_WRITE)
        assert hosts[which] == host and enter == [pc]
        assert 0 <= addr - host <= 24 - size
        taps.append(
            (u.reg_read(place), "r" if kind == UC_MEM_READ else "w", addr - host, size)
        )

    uc.hook_add(UC_HOOK_CODE, switch, begin=pc, end=pc)
    for i, ptr in enumerate(hosts):
        uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, touch, i, begin=ptr, end=ptr + 127
        )
    before = dict(
        name="  蓝:测试  ",
        saved=["pink", "cat", "crown"],
        active=["red", "eyes", "toque"],
        counter=97,
        unlocked=False,
        muted=False,
    )
    traces = []
    for ok, store in [(False, False), (True, True), (True, False)]:
        runs = []
        for host in hosts:
            enter = []
            taps = []
            image.wr(host, bytes(128))
            if arm:
                vm.seed(before)
                after, events = vm.run("save", write_ok=ok, store_ok=store)
                assert before == after
            else:
                events = vm.run(initial=before, write_ok=ok, store_ok=store)
            assert [e for e in events if e[0] == "open"] == [("open", 2, ok)]
            assert bool([e for e in events if e[0] == "store"]) == ok
            assert enter == [pc] and bool(taps) == expect, (hex(pc), taps)
            if expect:
                assert taps[0][1:] == ("r", 0, 8)
                written = {i for _, k, off, size in taps if k == "w" for i in range(off, off + size)}
                assert written == set(range(24)), ("incomplete file slot", taps)
            runs.append((taps, events))
        assert runs[0] == runs[1], (hex(pc), runs)
        traces.append(events)
        print(
            "ARM64" if arm else "x64",
            hex(pc),
            ok,
            store,
            "x2",
            [(hex(i), *v) for i, *v in taps],
        )
    return traces


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    for role in ("player", "previous"):
        p.add_argument("--" + role, type=Path, nargs="+", action="extend", default=[])
    args = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    if not (args.player or args.previous):
        p.error("supply at least one --player or --previous library")
    images = player_elf_machines(args.previous, args.player)
    for arch, machine, init in (("Linux", 62, Profile), ("Android", 183, Session)):
        arm = machine == 183
        if machine not in images.values():
            print("SKIP", arch, "no comparison library")
            continue
        reference = observe(init(), arm, False)
        for role in ("previous", "player"):
            paths = [x for x in getattr(args, role) if images[x] == machine]
            if not paths:
                print("SKIP", arch, role)
            for path in paths:
                traces = observe(init(path), arm, role == "previous")
                assert traces == reference, path
                print("Matched", role, path)


if __name__ == "__main__":
    main()
