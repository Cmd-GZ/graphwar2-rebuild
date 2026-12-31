#!/usr/bin/env python3
"""Stop the x86-64 Linux writer at init_video, unwrap or bounds failure.

No real media, files or system libraries are involved. Cases derived from
the constructor use the observed header fields only. Synthetic probes also
exercise words with both sign bits set without allocating a real image.
"""

from argparse import ArgumentParser
from pathlib import Path
from struct import pack, unpack
from unicorn import UC_HOOK_CODE
from player_machine import DI, SI, DX, CX, IP, SP, R8, R9, Machine, player_elf_machines
from video_writer_constructor import (
    Probe,
    REFERENCE,
    SOURCE,
    UNWRAP,
    exercise,
    check,
)
from name_bridge import Elf
from desktop_history_vm import images, source_locations
from effect_replacement_history import machine, AND
from win_names import PE, find_locations

HI = 1 << 31
SYNTHETIC = (
    (36, 24),
    (0, 0),
    (HI - 1, HI - 1),
    (HI, 0),
    (0, HI),
    (HI, HI),
    (HI + 1, HI - 1),
    (HI - 1, HI + 1),
    (0xFFFFFFFF, 0xFFFFFFFF),
    (0xFFFFFFFE, 0xFFFFFFFE),
)


def history():
    groups = [0, 0]
    seen = set()
    for image in images():
        key = image.tag, image.arch
        check(key not in seen, "duplicate image")
        seen.add(key)
        delta = int(image.early)
        sites = source_locations(image, {SOURCE: 1})[1]
        expected = {
            (line - delta, col)
            for line, col in ((61, 37), (125, 41), (154, 56), (154, 93))
        }
        check(set(sites) == expected, (key, sites))
        groups[delta] += 1
    check(groups == [24, 16], "desktop builds")
    check(
        set(source_locations(machine(AND), {SOURCE: 1})[1])
        == {(61, 37), (125, 41), (154, 56), (154, 93)},
        "Android",
    )
    print("41 original images, 4 source locations each")


def plain(path):
    if path.suffix == ".dll":
        pe = PE(path)
        base = {a for ty, a in pe.relocs() if ty == 10}
        tbl = {a: v for a, v in find_locations(pe, False).items() if a in base}
    else:
        tbl = Elf(str(path)).locations()
    names = {name for name, _, _ in tbl.values()}
    check("src/graphwar_root_node.rs" in names, "positive source control")
    check(
        SOURCE.decode() not in names and SOURCE not in path.read_bytes(),
        ("unexpected video writer in plain build", path),
    )


def slots(path):
    return {
        (line, col): p
        for p, (name, line, col) in Elf(str(path or REFERENCE)).locations().items()
        if name == SOURCE.decode()
    }


class Factory(Probe):
    def unwrap(self, u, *args):
        p, n, line, col = unpack("<QQII", self.rd(u.reg_read(R8), 24))
        check(n == len(SOURCE) and self.rd(p, n) == SOURCE, "constructor path")
        self.factory = (line, col)
        return super().unwrap(u, *args)


class Screen(Machine):
    def __init__(self, path):
        self.ref = path is None
        super().__init__(path or REFERENCE, reference=self.ref)
        self.obj = self.alloc(0x1500)
        self.path = self.alloc(24)
        self.wr(self.path, pack("<3Q", 0, 1, 0))
        self.provisional = self.alloc(0x1220)
        if self.ref:
            check(self.rq(0x9BAC98) == 0x3C2530, "reference slot")
            self.write, self.add, init = 0x4F0610, 0x4F0E20, 0x461470
            unwrap, bounds = self.rq(0x9BA678), self.rq(0x9BAC40)
            check(unwrap == 0x925430, "unwrap reference")
        else:
            self.write = self.pick("::GraphwarVideoWriter>::write_video")
            self.add = self.pick("::GraphwarVideoWriter>::add_frame")
            init = self.pick(">::init_video")
            unwrap = self.one("core::result::unwrap_failed")
            bounds = self.one("core::panicking::panic_bounds_check")
        for pc, stop in (
            (init, self.init),
            (unwrap, self.unwrap),
            (bounds, self.bounds),
        ):
            self.uc.hook_add(UC_HOOK_CODE, stop, begin=pc, end=pc)
        self.slots = slots(path)

    def host(self, u, name):
        check(
            name == "malloc" and u.reg_read(DI) == 0x1220, ("unexpected import", name)
        )
        self.calls.append("malloc")
        return self.provisional

    def halt(self, u, event):
        self.calls.append(event)
        u.reg_write(IP, self.RET_SENTINEL)
        u.emu_stop()

    def location(self, slot):
        p, n, line, col = unpack("<QQII", self.rd(slot, 24))
        check(n == len(SOURCE) and self.rd(p, n) == SOURCE, "wrong file")
        check(self.slots[line, col] == slot, "unlisted location")
        return (line, col)

    def init(self, u, *_):
        w, h, flag, label, length = (u.reg_read(r) for r in (SI, DX, CX, R8, R9))
        check(
            flag == 0 and length == 13 and self.rd(label, length) == b"Graphwar Clip",
            "track",
        )
        self.halt(u, ("init", w, h))

    def unwrap(self, u, *_):
        check(
            u.reg_read(SI) == len(UNWRAP)
            and self.rd(u.reg_read(DI), len(UNWRAP)) == UNWRAP,
            "unwrap",
        )
        loc = self.location(u.reg_read(R8))
        if self.ref:
            check(
                self.rq(u.reg_read(SP)) == 0x4F0AEF and loc in ((154, 56), (154, 93)),
                "unexpected unwrap site",
            )
        self.halt(u, ("unwrap", loc))

    def bounds(self, u, *_):
        idx, size = u.reg_read(DI), u.reg_read(SI)
        self.halt(u, ("index", idx, size, self.location(u.reg_read(DX))))

    def measure(self, w, h, raw=(7, 9)):
        self.calls = []
        self.wr(self.obj + 0x14E8, pack("<4I", *raw, w, h))
        self.invoke(self.write, self.obj, self.path)
        check(len(self.calls) == 2 and self.calls[0] == "malloc", self.calls)
        return self.calls[1]

    def index(self):
        self.calls = []
        self.wr(self.obj + 0x14E8, pack("<4I", 1, 1, 2, 2))
        self.invoke(self.add, self.obj, self.path, 4)
        check(len(self.calls) == 1 and self.calls[0][:3] == ("index", 0, 0), self.calls)
        return self.calls[0][3]


def expected(w, h, signs):
    if signs and w >= HI:
        return ("unwrap", signs[0])
    if signs and h >= HI:
        return ("unwrap", signs[1])
    return ("init", w, h)


def run(path=None, previous=False, truth=None):
    check(not previous or path, "previous library missing")
    starts = exercise(path, reference=truth)
    m = Screen(path)
    index = m.index()
    factory = Factory(path)
    check(factory.run(36, 32, 0, fail=True) == "unwrap", "factory failure")
    ctor = factory.factory
    check(ctor < index, ("unrelated source positions", ctor, index))
    if m.ref:
        check(
            index == (125, 41) and ctor == (61, 37),
            ("reference source positions", ctor, index),
        )
    if previous:
        checks = ()
    elif m.ref:
        checks = ((154, 56), (154, 93))
    else:
        checks = tuple(sorted(set(m.slots) - {index, ctor}))
        check(len(checks) == 2 and index < checks[0] < checks[1], checks)
    check(set(m.slots) == {index, ctor, *checks}, ("source words", m.slots))
    print(
        f"write={m.write:#x}, frame={m.add:#x}, "
        f"ctor={ctor}, pixel={index}, dimensions={checks}"
    )
    rejected = 0
    for _, _, head in starts.values():
        _, _, _, x, y, w, h, _ = head
        actual = m.measure(w, h, (x, y))
        check(actual == expected(w, h, checks), (x, y, w, h, actual))
        rejected += actual[0] == "unwrap"
    check(rejected == (0 if previous else 12), ("rejections", rejected))
    extra = []
    for w, h in SYNTHETIC:
        actual = m.measure(w, h)
        check(actual == expected(w, h, checks), (w, h, actual))
        extra.append(actual)
    if checks:
        check(extra[3] == extra[5] != extra[4], "width precedence")
    print(
        f"constructor headers: {len(starts)} -> {rejected} unwrap, "
        f"{len(starts) - rejected} init; synthetic: {len(extra)} -> "
        f"{sum(v[0] == 'unwrap' for v in extra)} unwrap"
    )
    return starts


def main():
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--previous", action="append", type=Path, default=[])
    p.add_argument("--player", action="append", type=Path, default=[])
    p.add_argument("--pairs", type=Path, help="all six plain profiles and video99")
    a = p.parse_args()
    if a.pairs:
        for variant, group in (("baseline", a.previous), ("candidate", a.player)):
            for role in ("linux99", "linux96v0", "linux96", "arm96", "arm99", "win96"):
                plain(
                    a.pairs / role / (variant + (".dll" if role == "win96" else ".so"))
                )
            group.append(a.pairs / "video99" / (variant + ".so"))
        print("12 plain builds checked separately")
    history()
    check(__debug__, "run without -O")
    if any(cpu != 62 for cpu in player_elf_machines(a.player, a.previous).values()):
        p.error("expected x86-64 Linux ELF")
    original = run()
    for prev, paths in ((True, a.previous), (False, a.player)):
        for path in paths:
            run(path, prev, original)


if __name__ == "__main__":
    main()
