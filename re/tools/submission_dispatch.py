"""Play two adjacent server events up to the first failed module access.

Start from the real dispatcher. Substitute only module lookup. Use a missing
module or one shared game-state reader. Stop before the panic runtime.
"""

from argparse import ArgumentParser
from csv import DictReader
from pathlib import Path
import pending_fire_history as f
from opening_history import AND
from struct import unpack
from unicorn import UC_MEM_WRITE, arm64_const as arm
from itch_reference import require
from desktop_history_vm import EVENT, HIGH, LOOKUP, WEAK, Image, images
from pending_fire_history import Report, q, G, SP, END


class Dispatch(Report):
    def touch(self, u, mode, p, n, v, _):
        if p == EVENT + 8 and mode != UC_MEM_WRITE:
            require(n == self.width, "event payload width")
            self.mark("value")
        elif p == G - 8:
            require(n == 8 and mode != UC_MEM_WRITE, "exclusive on busy state")
            self.mark("check")
        elif G - 24 <= p < G + 96:
            raise ValueError(("game-state access before exclusive loan", p - G))

    def call(self, u, pc, n, _):
        dst = self.destination(u, pc, n)
        if not dst:
            return
        a = u.reg_read(self.args[0])
        if "get" not in self.trace:
            require(
                a == WEAK and (self.img.names is None or dst in self.img.names[LOOKUP]),
                ("lookup", hex(pc), hex(dst), hex(a)),
            )
            self.get = dst
            self.mark("get")
            u.reg_write(self.ret, 0 if self.absent else G - 24)
            u.reg_write(self.pc, pc + n)
        else:
            self.mark("stop")
            path, size, line, column = unpack("<QQII", u.mem_read(a, 24))
            if self.img.tag.startswith("m") and path >> 48 == 0x30:
                path -= 0x30000000000000
            self.loc = line, column
            self.fail = dst
            require(
                size == len(f.CLIENT_FILE) and u.mem_read(path, size) == f.CLIENT_FILE,
                ("bad path", hex(a), line, column),
            )
            u.emu_stop()

    def probe(self, tag, absent):
        u = self.u
        self.trace = {}
        self.absent = absent
        self.width = {30: 1, 33: 4}[tag]
        self.loc = None
        u.mem_write(EVENT, q(HIGH + tag) + bytes([2]) + bytes(63))
        u.mem_write(G - 24, q(2, 1, 1))
        u.reg_write(self.sp, SP if self.img.arm else SP - 8)
        if self.img.arm:
            u.reg_write(arm.UC_ARM64_REG_LR, END)
        else:
            u.mem_write(SP - 8, q(END))
        for reg, v in zip(self.args, (EVENT, 0, WEAK), strict=True):
            u.reg_write(reg, v)
        u.emu_start(self.entry, END, count=512)
        expected = (
            ("value", "get", "stop") if absent else ("value", "get", "check", "stop")
        )
        require(
            tuple(self.trace) == expected and self.loc, ("dispatch steps", self.trace)
        )
        require(
            u.mem_read(G - 24, 24) == q(2, 1, 1),
            "loan or ownership changed before panic",
        )
        return self.loc


TABLE = Path(__file__).resolve().parents[1] / "fixtures/submission_dispatch.tsv"
HEADER = "build arch entry lookup_target missing_target busy_target state_input state_lookup state_missing state_check state_busy fire_input fire_lookup fire_missing fire_check fire_busy state_missing_loc state_busy_loc fire_missing_loc fire_busy_loc".split()


def expected_locations(start):
    return ((start, 105), (start + 1, 23), (start + 7, 105), (start + 8, 23))


def check_locations(img, locations):
    line = 610 if isinstance(img, Image) and img.early else 612
    require(
        tuple(locations) == expected_locations(line), ("location", img.tag, locations)
    )


def verify(dispatch, locations=None):
    values = []
    addresses = []
    calls = set()
    targets = {True: set(), False: set()}
    for tag in (30, 33):
        for missing in (True, False):
            values.append(dispatch.probe(tag, missing))
            targets[missing].add(dispatch.fail)
            calls.add(dispatch.get)
            trace = dispatch.trace
            if missing:
                addresses.extend((trace["value"], trace["get"], trace["stop"]))
            else:
                require(
                    addresses[-3:-1] == [trace["value"], trace["get"]],
                    "different input or lookup",
                )
                addresses.extend((trace["check"], trace["stop"]))
    if locations is None:
        check_locations(dispatch.img, values)
    else:
        require(tuple(values) == locations, ("player source positions", values))
    [get] = calls
    [absent] = targets[True]
    [busy] = targets[False]
    require(absent != busy, "missing and conflicting calls share a target")
    return tuple([dispatch.entry, get, absent, busy] + addresses), tuple(values)


def originals():
    yield from images()
    yield f.loaded(AND, True)


def lines():
    with f.TABLE.open(encoding="ascii") as stream:
        known = {(r["build"], r["arch"]): r for r in DictReader(stream, delimiter="\t")}
    out = ["\t".join(HEADER)]
    for img in originals():
        sites, positions = verify(Dispatch(img))
        have = dict(zip(HEADER[2:16], map(hex, sites), strict=True))
        p = known.pop((img.tag, img.arch))
        for col, ref in (
            ("entry", "handler"),
            ("lookup_target", "lookup_target"),
            ("busy_target", "game_panic"),
            ("fire_input", "input"),
            ("fire_lookup", "lookup"),
            ("fire_check", "check"),
            ("fire_busy", "conflict_game"),
        ):
            require(have[col] == p[ref], ("different fire path", img.tag, col))
        row = [img.tag, img.arch, *have.values(), *(f"{a}:{b}" for a, b in positions)]
        require(len(row) == len(HEADER), "dispatch columns")
        out.append("\t".join(row))
    require(len(out) == 42 and not known, "41 dispatchers")
    return "\n".join(out) + "\n"


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.parse_args()
    require(
        lines() == TABLE.read_text(encoding="ascii"), "submission_dispatch.tsv differs"
    )
    print("41 server dispatchers, four source locations per slice. No panic runtime.")


if __name__ == "__main__":
    main()
