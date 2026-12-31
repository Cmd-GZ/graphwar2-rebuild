"""Exercise repeated player and effect IDs in the original dispatchers and player exports."""

from argparse import ArgumentParser
from collections import Counter
from itertools import chain, product
from pathlib import Path
from struct import pack, unpack_from
import gc
import re

from desktop_effect_history import (
    BASE,
    END,
    EVENT,
    HIGH,
    LOC,
    NAMES,
    RING,
    STRIDE,
    BUFFER,
    Trial,
    fields,
    q,
    signature,
)
from desktop_history_vm import HANDLER, Image, images, local_image
from itch_reference import require
from opening_history import AND
from pending_state_history import check_platform, check_producer
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

TABLE = (
    Path(__file__).resolve().parents[1] / "fixtures" / "effect_replacement_history.tsv"
)
PROFILES = ("arm96", "arm99", "linux96", "linux99", "win96")
TAGS = (13, 44, 56)
SITES = {
    13: ((36, 24), (66, 26), (74, 39), (91, 30), (120, 42), (124, 18)),
    44: ((64, 24), (87, 26), (103, 105), (104, 41)),
    56: ((35, 31), (57, 26), (67, 30), (77, 18)),
}
OLD = {
    13: SITES[13],
    44: ((96, 17), (150, 26), (115, 10), (116, 25)),
    56: ((49, 14), (73, 26), (105, 18), (96, 13)),
}
DIRECT = {"l45", "w45", "w47", "w48"}
ARG = BASE + 0x4000
CALLER = ARG + 0x100
OWNERS = [HANDLER[:2], *(v[:2] for v in NAMES.values())]


def machine(path, profile=""):
    android = not profile
    im = local_image(path, android, owners=OWNERS)
    if profile:
        require(profile in PROFILES, ("unsupported profile", profile))
        check_producer(profile, path.read_bytes())
        check_platform(im, profile, path)
    [pc] = im.names[HANDLER]
    tag = "a60" if android else ("w" if im.win else "a" if im.arm else "l") + "99"
    return Image(
        tag,
        im.arch,
        im.vm,
        im.names,
        pc,
        None,
        0x180000000 if im.win else 0,
        profile or "android",
    )


def locations(img):
    """Read only complete Location records pointing to one of the three filenames."""
    names = {f"src/{NAMES[k][0]}.rs".encode("ascii"): k for k in TAGS}
    size_pattern = re.compile(
        b"|".join(
            re.escape(pack("<Q", n)) for n in sorted({len(name) for name in names})
        )
    )
    found = {k: {} for k in TAGS}
    blocks = [(lo, hi + 1) for lo, hi, _ in img.vm.mem_regions()]
    step = 1 << 20
    for lo, hi in blocks:
        for a in range(lo, hi, step):
            start = max(a - 8, lo)
            raw = bytes(img.vm.mem_read(start, min(hi, a + step + 15) - start))
            for m in size_pattern.finditer(raw):
                i = m.start()
                if i < 8 or i + 16 > len(raw) or start + i >= a + step:
                    continue
                ptr, n, r, c = unpack_from("<QQII", raw, i - 8)
                if img.tag.startswith("m") and ptr >> 48 == 0x30:
                    ptr -= 0x30000000000000
                if not any(x <= ptr and ptr + n <= y for x, y in blocks):
                    continue
                key = bytes(img.vm.mem_read(ptr, n))
                if key in names:
                    result = found[names[key]]
                    require((r, c) not in result, ("duplicate", img.tag, r, c))
                    result[r, c] = start + i - 8
    return found


def check_sites(found, expected):
    for tag in TAGS:
        known = expected[tag]
        got = set(found[tag])
        # A few optimized constructors have no surviving borrow panic path.
        require(
            got in (set(known), set(known[1:])), ("locations", tag, sorted(got), known)
        )


class Replacements(Trial):
    """Keep the caller queue separate and exercise it before testing the managers."""

    def __init__(self, img, profile, old):
        self.profile = profile
        self.caller = CALLER if img.tag in DIRECT else ARG
        if img.tag.startswith("a"):
            self.first_key = (13, 44) if profile == "arm99" else TAGS
        if old:
            self.locations = {tag: (LOC[tag][0], *OLD[tag][1]) for tag in TAGS}
        super().__init__(img)
        self.accesses = []
        self.handles.append(
            self.u.hook_add(
                UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
                self.watch,
                begin=ARG,
                end=CALLER + 87,
            )
        )

    def payload_fields(self, t):
        if t != 44 or (not self.profile and self.img.tag != "a60"):
            return super().payload_fields(t)
        disc, x, y, key, tick, kind = fields(44, False)
        if not self.profile:
            require(self.abi == "stack", "Android coordinate handoff")
            return [disc, key, tick, x, y, kind]
        if self.img.arm:
            return [disc, x, y, kind, key, tick]
        return [disc, x, y, key, tick, kind]

    def watch(self, u, op, at, n, v, _):
        self.accesses.append((at, n, u.reg_read(self.pc)))

    def control(self):
        u = self.u
        self.t = 5
        self.after_jump = self.queued_read = self.busy = False
        self.case = None
        self.owner = self.panic = self.copied = self.queue = self.stage = None
        self.lookup = True
        self.reads = []
        self.writes = []
        u.mem_write(ARG, q(CALLER))
        u.mem_write(CALLER, q(3, 1, 0, 4, RING, 0, 0, 4, BUFFER, 0, 0))
        u.mem_write(EVENT, q(HIGH + 5, 123).ljust(72, b"z"))
        self.dispatch()
        require(u.reg_read(self.pc) == END and self.case, "connection control")
        require(u.mem_read(RING, 12) == pack("<QI", HIGH + 7, 123), "caller message")
        require(
            u.mem_read(CALLER, 88) == q(3, 1, 0, 4, RING, 0, 1, 4, BUFFER, 0, 0),
            "caller queue",
        )
        direct = self.caller == CALLER
        require(
            self.accesses
            and self.accesses[0][:2] == (CALLER + 16 if direct else ARG, 8),
            "caller argument",
        )
        pc = next(pc for a, n, pc in self.accesses if a == CALLER + 16 and n == 8)
        self.accesses.clear()
        # A held borrow here would prevent another NewConnection notification.
        # Neither the initial manager event nor its replacement may use that borrow.
        u.mem_write(CALLER, q(3, 1, 1, 4, ARG + 0x1000, 0, 0, 4, ARG + 0x2000, 0, 0))
        return self.case, pc

    def stores(self):
        return tuple(
            (a - self.bucket, n, pc)
            for a, n, v, pc in self.writes
            if self.bucket <= a < self.bucket + STRIDE[self.t]
        )

    def replay(self, tag, slots):
        normal = self.run(tag, replace=True)
        expected = signature(self)
        stores = self.stores()
        require(
            normal[-1] == ("slot" if self.img.early else "length"), "regular slot order"
        )
        staged = self.run(tag, staged=True, replace=True)
        require(
            staged[-1] == "slot"
            and signature(self) == expected
            and self.stores() == stores,
            "staged replacement",
        )
        for buffered in (False, True):
            failure = self.run(tag, staged=buffered, busy=True, replace=True)
            require(
                signature(self)[:-1] == expected[:-1]
                and not self.queue
                and not self.copied,
                "busy route",
            )
            require(self.stores() == (() if tag == 56 else stores), "busy map state")
            require(slots[self.panic[4:]] == self.panic[2], "queue location")
            if not buffered:
                first = failure
            else:
                require(failure == first, "busy route changed")
        require(not self.accesses, ("accessed caller queue", self.accesses))
        return expected, stores, first


def observe(img, profile="", old=False):
    def addr(pc):
        return f"{pc - img.base:x}"

    refs = locations(img)
    check_sites(refs, OLD if old else SITES)
    t = Replacements(img, profile, old)
    try:
        case, borrow = t.control()
        row = [
            img.tag,
            img.arch,
            addr(img.entry),
            "direct" if t.caller == CALLER else "indirect",
            addr(case),
            addr(borrow),
        ]
        for tag in TAGS:
            path, stores, fail = t.replay(tag, refs[tag])
            entry, reads, _, owner, abi, queue = path
            row.extend(
                [
                    ",".join(
                        f"{r}:{c}@{addr(p)}" for (r, c), p in sorted(refs[tag].items())
                    ),
                    addr(entry),
                    ",".join(f"{off}@{addr(pc)}" for off, n, pc in reads[1:]),
                    addr(owner[1]) if owner else "-",
                    abi,
                    addr(queue[1]) if queue else "-",
                    ",".join(f"{off}+{n}@{addr(pc)}" for off, n, pc in stores),
                    addr(fail[0]),
                ]
            )
    finally:
        t.close()
    return row


def history():
    rows = [
        "\t".join(
            ["build", "arch", "dispatch", "argument", "tag5", "caller_borrow"]
            + [
                f"{name}_{tag}"
                for tag in TAGS
                for name in (
                    "locations",
                    "case",
                    "reads",
                    "manager",
                    "xy",
                    "add_event",
                    "overwrite",
                    "busy",
                )
            ]
        )
    ]
    totals = Counter()
    seen = set()
    for img in chain(images(), [machine(AND)]):
        item = observe(img)
        seen.add(tuple(item[:2]))
        totals[item[3]] += 1
        row = "\t".join(item)
        for tag, data in zip(TAGS, item[6::8], strict=True):
            totals[tag] += data.count("@")
        rows.append(row)
        del img
        gc.collect()
    require(
        len(seen) == len(rows) - 1 == 41 and totals["direct"] == len(DIRECT),
        "incomplete captures",
    )
    return "\n".join(rows) + "\n", totals


def check_player(path, profile, kind):
    img = machine(path, profile)
    row = observe(img, profile, kind == "baseline")
    # The same source layout may produce fewer Location records when the
    # constructor's first borrow is folded away. Count each file explicitly.
    sizes = tuple(c.count("@") for c in row[6::8])
    expected = {
        "arm96": (6, 3, 4),
        "arm99": (6, 4, 4),
        "linux96": (6, 4, 3),
        "linux99": (6, 4, 4),
        "win96": (5, 3, 3),
    }
    require(sizes == expected[profile], ("constructor sites", profile, kind, sizes))
    print(
        profile,
        kind,
        sizes,
        "effect loads",
        row[16],
        "coords",
        row[18],
        "writes",
        row[20],
    )
    return sizes


def main():
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--export", type=Path, metavar="NEW_FILE")
    mode.add_argument("--players", type=Path, metavar="BUILD_ROOT")
    mode.add_argument(
        "--linux99",
        type=Path,
        action="append",
        help="also accept an individual Linux 1.99 player or video candidate",
    )
    ns = p.parse_args()
    if not __debug__:
        p.error("run without -O")
    if ns.linux99:
        for path in ns.linux99:
            check_player(path, "linux99", "candidate")
        return
    if ns.players:
        total = Counter()
        for profile, kind in product(PROFILES, ("baseline", "candidate")):
            path = (
                ns.players
                / profile
                / (kind + (".dll" if profile == "win96" else ".so"))
            )
            sizes = check_player(path, profile, kind)
            if kind == "candidate":
                total.update(dict(zip(TAGS, sizes, strict=True)))
        print("observed candidate locations", dict(total))
        return
    output, totals = history()
    if ns.export:
        with ns.export.open("x", encoding="ascii") as fh:
            fh.write(output)
    else:
        require(output == TABLE.read_text(encoding="ascii"), "replacement ledger")
    print(
        "41 images: 41 caller controls, 492 insert/replace pairs, 246 controlled borrow stops",
        dict(totals),
    )


if __name__ == "__main__":
    main()
