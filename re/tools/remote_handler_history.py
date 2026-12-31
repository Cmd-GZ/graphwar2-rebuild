"""Verify the later lookups, borrows and per-file locations in pinned dispatchers."""

from argparse import ArgumentParser
from collections import Counter
import csv
import gc
from itertools import chain, groupby
from struct import pack

from ban_list_history import reference
from desktop_effect_history import Trial, CONTROL, BEFORE
from desktop_history_vm import BASE, EVENT, MANAGER, MASK, WEAK, images
from effect_replacement_history import AND, machine
from itch_reference import require
from remote_dispatch_vm import (
    CID,
    GUARDED,
    Q,
    REF,
    ROOT,
    SHARED,
    SP,
    Dispatch,
    normalized,
    routes,
)
from unicorn import UC_MEM_READ
from unicorn import arm64_const as arm
from unicorn import x86_const as x

TABLE = ROOT / "fixtures" / "remote_handler_history.tsv"

# Intervene after the first call only on paths with further borrow sites.
# A label describes a controlled stop, not an observed in-game conflict.
IDENTITY = {
    32: "state",
    34: "state",
    50: "graphics",
    52: "graphics",
    54: "graphics",
    59: "name",
    66: "rank",
}
COSTUMES = {50, 52, 54}
PID, OWNER = BEFORE[13]
NOTICE = BASE + 0x3800
SOLDIER = BASE + 0x4900


def beyond(early):
    yield "up", 4, "incompatible", "mutable", "queue"
    if not early:
        yield "up", 4, "listed", "mutable", "queue"
        yield "up", 4, "unlisted", "mutable", "queue"
    for tag in (8, 9):
        yield "up", tag, "add_first", "mutable", "state"
        yield "up", tag, "add_second", "mutable", "state"
    yield "up", 9, "added", "mutable", "queue"
    for tag, role in IDENTITY.items():
        yield "up", tag, "second", "unwrap", role
        yield "up", tag, "edit", "mutable", role
        if tag in COSTUMES:
            yield "up", tag, "third", "unwrap", "soldier"
            yield "up", tag, "list", "shared", "soldier"
            yield "up", tag, "apply", "mutable", "graphics"
    yield "down", 2, "tick", "mutable", "tick"
    yield "down", 6, "reason", "mutable", "state"
    yield "down", 27, "second", "unwrap", "tick"
    yield "down", 27, "now", "mutable", "tick"
    yield "down", 27, "set", "mutable", "life"
    yield "down", 37, "second", "unwrap", "team"
    yield "down", 37, "lookup_team", "shared", "team"
    yield "down", 37, "third", "unwrap", "mode"
    yield "down", 37, "lookup_mode", "shared", "mode"


def check_progress(tag, case, helpers, flags, early=False, direct=False):
    # Count only substituted calls. Read order is independent of whether
    # the compiler reloads a RefCell's flag when releasing a guard.
    expected = {
        "incompatible": (3 if early else 2, "Q"),
        "listed": (0, "AQ"),
        "unlisted": (0, "AQ"),
        "add_first": (1, "A"),
        "add_second": (2, "A"),
        "added": (3, "AQ"),
        "second": (int(tag == 37), "A"),
        "edit": (0, "AB"),
        "third": (2, "AB"),
        "list": (2, "ABC"),
        "apply": (3, "ABCB"),
        "tick": (0, "BA"),
        "reason": (4, "A"),
        "now": (0, "AB"),
        "set": (0, "ABA"),
        "lookup_team": (1, "AB"),
        "lookup_mode": (2, "ABC"),
    }[case]
    cells = {
        MANAGER: "A",
        MANAGER + 0x800: "B",
        MANAGER + 0x1000: "C",
        (REF if direct else Q): "Q",
    }
    observed = helpers, "".join(cells.get(cell, "?") for cell, _ in groupby(flags))
    require(observed == expected, ("intermediate steps", tag, case, observed, expected))


def owner_map(img):
    """Prepare a one-player map using this image's real PlayerInfo path."""
    t = Trial(img)
    try:
        if img.tag.startswith("a"):
            t.first_key = (13,)
        t.run(13)
        head = bytes(t.u.mem_read(MANAGER + 48, 48))
        slots = bytes(t.u.mem_read(CONTROL - 128, 160))
        require(slots.count(pack("<II", PID, OWNER)) == 1, "owner table")
        return head, slots
    finally:
        t.close()
        t.u.mem_unmap(BASE, 0x20000)


class Later(Dispatch):
    def __init__(self, img, maps):
        self.case = "entry"
        self.head, self.slots = owner_map(img)
        self.maps = maps
        super().__init__(img)

    def place(self):
        u = self.u
        if self.case == "entry":
            return super().place()
        self.helpers = []
        step = self.case
        # Independent RefCells. The manager's own notice queue, if used, is
        # distinct from the caller's already borrowed request queue.
        for j in range(3):
            u.mem_write(MANAGER + 0x800 * j, pack("<3Q", 2, 1, 0) + bytes(216))
        u.mem_write(BASE + 0x600, b"2.0")
        pc = super().place()
        if self.tag in IDENTITY:
            u.mem_write(MANAGER + 48, self.head)
            u.mem_write(CONTROL - 128, self.slots)
            u.reg_write(self.args[0], OWNER)
            off = 8 if self.tag == 32 else 16 if self.tag == 66 else 32
            u.mem_write(EVENT + off, pack("<I", PID))
            if self.tag in COSTUMES:
                u.mem_write(EVENT + 8, pack("<3Q", 0, 1, 0))
        elif self.tag == 4:
            if step == "incompatible":
                u.mem_write(BASE + 0x600, b"2.1")
            else:
                u.reg_write(self.args[0], 42 if step == "listed" else 41)
                for addr, data in self.maps:
                    u.mem_write(addr, data)
        elif self.tag in (8, 9):
            u.mem_write(MANAGER + 0x138, b"\1")
        elif self.tag == 6:
            u.mem_write(MANAGER + 240, pack("<Q", NOTICE))
            u.mem_write(
                NOTICE,
                pack("<11Q", 2, 1, 0, 3, NOTICE + 0x400, 0, 0, 3, NOTICE + 0x800, 0, 0),
            )
        elif self.tag == 37:
            u.mem_write(EVENT + 32, pack("<I", PID))
        if step == "set":
            u.mem_write(MANAGER + 16, pack("<Q", 1))
        elif step == "tick":
            u.mem_write(MANAGER + 16, pack("<Q", MASK))
        elif step in ("edit", "now", "lookup_team"):
            u.mem_write(MANAGER + 0x810, pack("<Q", MASK))
        elif step in ("list", "lookup_mode"):
            u.mem_write(MANAGER + 0x1010, pack("<Q", MASK))
        return pc

    def borrow(self, u, kind, p, n, v, _):
        if self.case == "entry":
            return super().borrow(u, kind, p, n, v, _)
        if kind == UC_MEM_READ and p in (
            MANAGER + 16,
            MANAGER + 0x810,
            MANAGER + 0x1010,
            REF + 16,
            Q + 16,
        ):
            self.flags.append(p - 16)

    def step(self, u, p, n, _):
        if self.case == "entry":
            return super().step(u, p, n, _)
        dest = self.called(p, n)
        if dest is None:
            return
        a, b, c = map(u.reg_read, self.args)
        if dest == self.lead or a == WEAK or a in self.loc:
            super().step(u, p, n, _)
            return
        count = len(self.lookups)
        tag = self.tag
        if tag == 4 and self.case != "incompatible":
            # Use both populated native maps, including the inlined Windows lookup.
            return
        if tag in IDENTITY and count == 1:
            # Resolve the owner using the map produced by this release.
            return
        index = len(self.helpers)
        self.helpers.append((p, dest))
        out = u.reg_read(arm.UC_ARM64_REG_X8) if self.img.arm else a

        def triple(*values):
            require(SP - 2048 <= out <= SP - 24, ("stack result", hex(p), hex(out)))
            u.mem_write(out, pack("<3Q", *values))
            return out

        value = 0
        if tag in (8, 9):
            require(
                index < 3
                and a == MANAGER + 24
                and (b & 0xFFFFFFFF) == (PID if index else CID),
                "new player inputs",
            )
            if index == 0:
                # Return Some(player). Hold one extra RefMut count across the
                # selected return, so dropping the original guard leaves it busy.
                u.reg_write(
                    arm.UC_ARM64_REG_X1 if self.img.arm else x.UC_X86_REG_RDX, PID
                )
                value = 1
            if self.case == ("add_first", "add_second", "added")[index] and index < 2:
                require(
                    bytes(u.mem_read(MANAGER + 16, 8)) == pack("<Q", MASK),
                    "first guard",
                )
                u.mem_write(MANAGER + 16, pack("<Q", MASK - 1))
        elif tag == 4:
            require(index < (3 if self.img.early else 2), "unexpected version calls")
        elif tag == 6:
            require(index < 4, "unexpected removal calls")
            if index == 0:
                require(a in (MANAGER + 24, NOTICE + 24), "state change or enqueue")
            if index == 2 and not self.img.early:
                value = triple(0, 1, 0)
            if index == 3:
                require(
                    bytes(u.mem_read(MANAGER + 16, 8)) == bytes(8), "release before log"
                )
                u.mem_write(MANAGER + 16, pack("<Q", MASK))
        elif tag == 37:
            require(index < 2 and count == index + 1, "function or team value")
            if index == 0:
                value = triple(3, BASE + 0x680, 3)
            # Team1 has discriminant zero.
        elif tag in COSTUMES:
            if index == 0 and count == 2:
                value = triple(0, 1, 0)
            elif index == 1 and count == 2:
                require(a == MANAGER + 0x818 and b & 0xFFFFFFFF == PID, "owner setter")
            else:
                require(index == 2 and count == 3, "soldier list")
                u.mem_write(SOLDIER, pack("<I", PID + 2))
                value = triple(1, SOLDIER, 1)
                u.mem_write(MANAGER + 0x810, pack("<Q", MASK))
        else:
            raise ValueError(
                (self.img.tag, tag, self.case, hex(p), "unexpected helper")
            )
        u.reg_write(self.result, value)
        u.reg_write(self.pc, p + n)

    def later(self, stops, gets, dests):
        lookup = {v: k for k, v in gets.items()}
        names = routes()
        for side, tag, case, mode, role in beyond(self.img.early):
            self.case = case
            missing = {"second": 2, "third": 3}.get(case, 0)
            lookups, (site, dest) = self.run(side, tag, missing)
            require(self.guard == (side == "up" and tag in GUARDED), "unexpected guard")
            require(dest == dests[mode], ("stop kind", side, tag, case))
            check_progress(
                tag,
                case,
                len(self.helpers),
                self.flags,
                self.img.early,
                self.img.tag in {"w56", "w57", "w60"},
            )
            event, first = names[side, tag]
            path = [lookup[x] for x in lookups]
            steps = [] if self.img.early and tag == 4 else [first]
            if tag in IDENTITY:
                steps.append(IDENTITY[tag])
            if tag in COSTUMES and case in {"third", "list", "apply"}:
                steps.append("soldier")
            if tag == 2:
                steps.append("state")
            if tag == 27:
                steps.append("tick")
            if tag == 37:
                steps.append("team")
                if case in {"third", "lookup_mode"}:
                    steps.append("mode")
            require(path == steps, (self.img.tag, tag, case, path, steps))
            key = side, tag, event, case, mode, role
            require(key not in stops, "duplicate stop")
            stops[key] = site


def check_route(side, tag, role, guard, missing, lookups, flags, early=False):
    name = "queue" if early and (side, tag) == ("up", 4) else role
    calls = [] if name == "queue" else [name]
    if (side, tag) == ("down", 2) and missing != 1:
        calls.append("state")
    require(len(lookups) == len(calls), (side, tag, missing, "lookups", lookups, calls))
    require(guard == (side == "up" and tag in GUARDED), (side, tag, "leader guard"))
    require(0 <= missing <= len(calls), ("missing lookup", side, tag, missing))
    if not calls:
        require(not missing and flags in ([REF], [Q]), (side, tag, "queue", flags))
    else:
        expect = [] if missing else [MANAGER + 0x800 * (len(calls) - 1)]
        require(flags == expect, (side, tag, "flags", flags, expect))
    return calls


def record(table, key, value):
    require(
        table.setdefault(key, value) == value, ("inconsistent", key, table[key], value)
    )


def trace(r):
    img = r.img
    stops = {}
    gets = {}
    dests = {}
    direct = set()
    for (side, tag), (event, role) in routes().items():
        queue = role == "queue" or (img.early and (side, tag) == ("up", 4))
        misses = () if queue else ((1, 2) if (side, tag) == ("down", 2) else (1,))
        for missing in (*misses, 0):
            lookups, (site, dest) = r.run(side, tag, missing)
            calls = check_route(
                side, tag, role, r.guard, missing, lookups, r.flags, img.early
            )
            if queue and r.flags == [REF]:
                direct.add((side, tag))
            for kind, pc in zip(calls, lookups, strict=True):
                record(gets, kind, pc)
            mode = (
                "unwrap"
                if missing
                else "shared"
                if (side, tag) in SHARED and not queue
                else "mutable"
            )
            record(dests, mode, dest)
            key = (side, tag, event, "entry", mode, "queue" if queue else calls[-1])
            require(key not in stops, ("repeated", key))
            stops[key] = site
    require(
        len(set(gets.values())) == len(gets) == 20 - int(img.early),
        ("lookup aliases", img.tag, gets),
    )
    require(
        len(set(dests.values())) == len(dests) == 3, ("panic aliases", img.tag, dests)
    )
    if img.tag == "l60":
        require(
            dests == {"unwrap": 0x925410, "shared": 0x925320, "mutable": 0x9252F0},
            "Linux control",
        )
        require(
            (r.up, img.entry, r.lead) == (0x3DEE00, 0x3E2830, 0x3E5910), "Linux entries"
        )
    return stops, gets, dests, direct


def check_initial(stops, sites, early):
    counts = Counter(k[4] for k in stops)
    require(
        counts
        == Counter(
            unwrap=63 - int(early), shared=4 - int(early), mutable=63 + int(early)
        ),
        ("stops", counts),
    )
    require(
        len(stops) == len(set(stops.values())) and set(stops.values()) <= set(sites),
        "missing or reused locations",
    )
    require(len(sites) == (167 if early else 171), ("incomplete locations", len(sites)))


def remaining(stops, sites, early):
    rest = sorted(set(sites) - set(stops.values()))
    require(
        len(stops) == len(set(stops.values())) == (167 if early else 170),
        "repeated stop",
    )
    require(
        set(stops.values()) <= set(sites) and rest == ([] if early else [(305, 23)]),
        ("unexercised locations", rest),
    )
    return rest


def group(early):
    """Load the pinned per-event observations for one release group."""
    stops = {}
    extra = []
    with TABLE.open(encoding="utf-8") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            value = r["through_50" if early else "from_53"]
            if value == "-":
                continue
            point = tuple(map(int, value.split(":")))
            if r["side"] == "file":
                extra.append(point)
                continue
            key = (
                r["side"],
                int(r["tag"]),
                r["event"],
                r["case"],
                r["stop"],
                r["manager"],
            )
            require(key not in stops, ("duplicate observation", key))
            stops[key] = point
    return stops, extra


def history():
    groups = {}
    seen = set()
    tables, _ = reference()
    count = Counter()
    for img in chain([machine(AND)], images(apple_atomics=True)):
        require((img.tag, img.arch) not in seen, ("repeated image", img.tag, img.arch))
        seen.add((img.tag, img.arch))
        r = Later(img, tables)
        try:
            stops, gets, dests, direct = trace(r)
            wanted = (
                {("up", 6), ("up", 70)} if img.tag in {"w56", "w57", "w60"} else set()
            )
            require(direct == wanted, ("request queue ABI", img.tag, direct))
            check_initial(stops, r.sites, img.early)
            r.later(stops, gets, dests)
            rest = remaining(stops, r.sites, img.early)
            sig = stops, rest
            record(groups, img.early, sig)
            count[img.early] += 1
            print(
                img.tag,
                img.arch,
                "locations",
                len(r.sites),
                "stops",
                len(stops),
                "entries",
                *(f"{x - img.base:x}" for x in (r.up, img.entry, r.lead)),
                "panic",
                *(f"{dests[k] - img.base:x}" for k in ("unwrap", "shared", "mutable")),
            )
        finally:
            r.close()
        del r, img
        gc.collect()
    require(count == Counter({False: 25, True: 16}), ("incomplete releases", count))
    print(
        "aggregate locations",
        sum((len(stops) + len(rest)) * count[k] for k, (stops, rest) in groups.items()),
        "controlled stops",
        sum(len(stops) * count[k] for k, (stops, _) in groups.items()),
    )
    return groups


def render(groups):
    lines = ["side\ttag\tevent\tcase\tstop\tmanager\tthrough_50\tfrom_53"]
    old, new = groups[True][0], groups[False][0]
    for key in sorted(old.keys() | new.keys(), key=lambda k: new.get(k, old.get(k))):
        pair = [normalized([g[key]]) if key in g else "-" for g in (old, new)]
        lines.append("\t".join(map(str, (*key, *pair))))
    lines.append(
        "file\t-\t-\t-\tother_locations\t-\t"
        + "\t".join(normalized(groups[b][1]) or "-" for b in (True, False))
    )
    return "\n".join(lines) + "\n"


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--write", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    data = render(history())
    if args.write:
        TABLE.write_text(data, encoding="utf-8")
    else:
        require(data == TABLE.read_text(encoding="utf-8"), "dispatcher location drift")
    print(
        "PASS: 41 images, 25 requests and 41 deliveries per image, plus the leader predicate"
    )


if __name__ == "__main__":
    main()
