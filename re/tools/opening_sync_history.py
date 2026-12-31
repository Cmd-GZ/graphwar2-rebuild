"""Run the two synchronization notifications up to the call to set_all_alive.

Keep the guest ID counter, event construction and queue. Supply spare capacity,
a nonempty vote vector and a pending winner. Stop before dispatch or unwind.
"""

from argparse import ArgumentParser
from csv import DictReader
from hashlib import sha256
from pathlib import Path
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from desktop_history_vm import Image, BASE, WEAK, MASK, HIGH
from opening_history import (
    START,
    ALIVE,
    FIXED,
    TABLE as OPENING,
    AND,
    body,
    extents,
    verify_lines,
    ADD,
)
from pending_state_history import G, q, rq, check_platform, check_producer
from removed_history import SoldierTrace, RC, MAIN, STAGE, GS, loaded, all_images
from roster_history import u32, U32
from pending_fire_history import lookup, ids
from itch_reference import require
from ending_player import PROFILES
from soldier_count_history import sites as soldiers

Q = RC["Q"]
TABLE = Path(__file__).resolve().parents[1] / "fixtures/opening_sync.tsv"


def openings():
    with OPENING.open(encoding="ascii") as f:
        return {(r["build"], r["arch"]): r for r in DictReader(f, delimiter="\t")}


class Sync(SoldierTrace):
    def __init__(self, img, entry, revive):
        super().__init__(img)
        self.entry = entry
        self.revive = revive
        self.cursor = None
        self.u.hook_add(UC_HOOK_CODE, self.step)
        self.u.hook_add(UC_HOOK_MEM_WRITE, self.put)

    def put(self, u, t, p, n, v, _):
        if not BASE <= p < BASE + 0x20000:
            require(
                n == 4
                and self.cursor in (p, None)
                and u32(u, p) == self.next
                and v & U32 == (self.next + 1) & U32,
                ("counter", hex(p), n, v, self.next),
            )
            self.mark("id")
            self.cursor = p
            self.next = (self.next + 1) & U32
        elif p == G + 136:
            require(n == 8 and v == 0, "skip votes")
            self.mark("skip")
        elif p == G + 287:
            require(n == 1 and v & 255 == self.none, ("winner", v & 255, self.none))
            self.mark("winner")
        elif p == Q + (72 if self.stage else 48):
            require(
                n == 8 and v == len(self.packets) + 1 and rq(u, Q + 16) == MASK,
                "length",
            )
            self.packets.append(v)
            self.mark(str(v + 4))
            if v == 1 and self.fault == 2:
                # Leave an extra exclusive borrow for the caller to encounter.
                u.mem_write(Q + 16, q(MASK - 1))
                self.mark("busy")

    def mod(self, u, t, p, n, v, k):
        require(k == "Q" and p == Q + 16 and n == 8, "queue borrow")
        prev = rq(u, p)
        v &= MASK
        if self.fault == 2 and self.packets == [1]:
            require((prev, v) == (MASK - 1, MASK), "extra loan")
            self.mark("-")
            return
        require((prev, v) in ((0, MASK), (MASK, 0)), ("queue", prev, v))
        self.mark("+" if v else "-")

    def step(self, u, p, n, _):
        dst = self.called(p, n)
        if dst is None:
            return
        a, b, c = (u.reg_read(r) for r in self.args)
        if dst == self.revive:
            require(a == G and rq(u, Q + 16) == 0, "revive")
            self.mark("revive")
            u.emu_stop()
        elif self.fault and len(self.packets) == self.fault - 1:
            self.stop_at_panic(p, dst, GS, a, b, c)
        elif dst in self.copies:
            require(
                self.copies[dst] == "_memmove" and c == 72 and MAIN <= a < STAGE + 256,
                "packet move",
            )
            u.mem_write(a, bytes(u.mem_read(b, c)))
            u.reg_write(self.ret, a)
            u.reg_write(self.pc, p + n)

    def execute(self, stage=False, fault=0, seed=1, none=3):
        u = self.u
        self.notes.pop(fault, None)
        self.packets = []
        self.trace = []
        self.next = seed
        self.none = none
        self.stage = stage
        self.fault = fault
        u.mem_write(BASE, b"\0" * 0x13000)
        u.mem_write(G + 120, q(4, BASE + 0xD000, 3))
        u.mem_write(BASE + 0xD000, ids([42, 61, 55]))
        u.mem_write(G + 216, q(Q, WEAK))
        u.mem_write(G + 284, bytes([1, 0, 0, 1, 1]))
        u.mem_write(Q, q(1, 1, int(fault == 1), 4, MAIN, 3, 0, 4, STAGE, 0, int(stage)))
        if self.cursor is not None:
            u.mem_write(self.cursor, ids([seed]))
        self.invoke(self.entry)
        data = []
        for j in range(len(self.packets)):
            p = STAGE + j * 72 if stage else MAIN + ((j + 3) % 4) * 72
            kind = rq(u, p) - HIGH
            require(kind == 5 + j, ("event", kind, j))
            if j:
                require(
                    rq(u, p + 8) == (MASK if self.none == 255 else HIGH),
                    "empty disconnect reason",
                )
            data.append(u32(u, p + (32 if j else 8)))
        require(
            rq(u, Q + 48) == (0 if stage else len(data))
            and rq(u, Q + 72) == (len(data) if stage else 0),
            "queue length",
        )
        require(rq(u, Q + 16) == (0, 1, MASK)[fault], "queue loan")
        require(
            rq(u, G + 136) == (3 if fault else 0)
            and u.mem_read(G + 287, 1)[0] == (1 if fault else self.none),
            "reset",
        )
        return " ".join(self.trace), data


SEEDS = (1, 0, 0x80000000, U32 - 1, U32)


def expected(seed, mode, fault):
    late = mode in ("twice", "before")
    if fault == 1:
        return ("fail" if late else "id fail"), []
    prefix = "+ id" if late else "id +"
    if fault == 2:
        require(mode != "joined", "no second loan")
        return prefix + " 5 busy - fail", [seed]
    packets = [seed, (seed + int(mode == "twice")) & U32]
    if mode == "joined":
        publish = "5 6"
    elif mode == "twice":
        publish = "5 - + id 6"
    else:
        publish = "5 - + 6"
    return prefix + " " + publish + " - skip winner revive", packets


EXTRA = (
    "moved",
    "flat",
    "apart",
    "joined",
    "before",
    "twice",
    "outline",
    "both",
    "outer7",
    "outer",
    "joint",
    "vis",
)


def project(mode):
    require(
        mode in ("original", "early", "baseline", "candidate", *EXTRA),
        "unknown variant",
    )
    # Setter sites, then both loans, turn lookup, turn initialization and the clear loop.
    a, b = FIXED[START][:2], FIXED[START][2:]
    if mode in ("original", "early"):
        return [(line + (mode == "early"), c) for line, c in a] + [
            (line - 8 * (mode == "early"), c) for line, c in b
        ]
    if mode == "baseline":
        return [(724, 14), (406, 26), (374, 14), (379, 14), (394, 105), (395, 22)] + [
            (l0 + 461, c) for l0, c in b[4:]
        ]
    if mode == "moved":
        return [
            (688, 14),
            (370, 26),
            (1026, 14),
            (1031, 14),
            (1046, 105),
            (1047, 22),
        ] + [(l0 + 461, c) for l0, c in b[4:]]
    if mode == "flat":
        return (
            [(717, 14), (399, 26)]
            + [(l0 - 199, c) for l0, c in b[:4]]
            + [(l0 + 454, c) for l0, c in b[4:]]
        )
    start = [(line + 128, col) for line, col in a]
    delta = {"twice": -1, "before": 2, "joined": 3}.get(mode, 0)
    first = {"before": [(975, 42), (979, 26)], "joined": [(977, 46)]}.get(
        mode, [(line + 404 + delta, col) for line, col in b[:2]]
    )
    return (
        start
        + first
        + [(line + 404 + delta, col) for line, col in b[2:4]]
        + [(line + 405 + delta, col) for line, col in b[4:]]
    )


def measure(img, mode, path=AND, ref=None, new=False):
    original = ref is not None
    if original:
        pc = int(ref["start"], 16)
        revive = int(ref["revive"], 16)
        target = int(ref["add_target"], 16)
    else:
        pc, revive, target = (lookup(img, k) for k in (START, ALIVE, ADD))
    prior = soldiers(img)[2]
    r = Sync(img, pc, revive)
    size = extents(img, path)
    calls, locs = body(img, pc, size[pc])
    before = body(img, prior, size[prior])[1]
    after = body(img, target, size[target])[1]
    if original:
        check = verify_lines(START, mode == "early", locs)
        require(
            [hex(i) for i in check[2:6]]
            == [
                ref[k] for k in ("sync_add", "sync_remove", "turn_lookup", "turn_loan")
            ],
            "opening addresses",
        )
        require((int(ref["revive_call"], 16), revive) in calls, "revival")
    pins = project(mode)
    require(
        sorted(pins) == sorted((line, c) for _, k, line, c in locs if k == "G"),
        (mode, "game sites", locs),
    )
    left = max((line, c) for _, k, line, c in before if k == "G")
    right = min((line, c) for _, k, line, c in after if k == "G")
    sync_sites = [left, *pins[2:-4], right]
    deltas = [(line - left[0], col) for line, col in sync_sites]
    expected_gap = [(0, 26), (13, 26), (14, 26), (27, 105), (28, 22), (34, 109)]
    require(
        (deltas == expected_gap)
        == (
            original
            or mode
            in ("candidate", "outline", "both", "outer7", "outer", "joint", "vis")
        ),
        (img.tag, "start span", deltas),
    )
    normal = []
    stopped = []
    for stage in (False, True):
        for seed in SEEDS:
            for fault in range(2 if mode == "joined" else 3):
                got = r.execute(stage, fault, seed, 255 if new else 3)
                want = expected(seed, mode, fault)
                require(got == want, (img.tag, mode, seed, stage, fault, got, want))
                require(
                    r.cursor is not None and u32(r.u, r.cursor) == r.next,
                    "final counter",
                )
                if fault:
                    require(
                        fault in r.notes and r.notes[fault][2:] == pins[1 + fault],
                        ("panic", img.tag, mode, fault, r.notes),
                    )
                (stopped if fault else normal).append((stage, seed, fault, got, r.next))

    def digest(items):
        return sha256(repr(items).encode("ascii")).hexdigest()

    return (
        hex(pc),
        size[pc],
        hex(r.cursor),
        hex(r.notes[1][0]),
        hex(r.notes[2][0]) if 2 in r.notes else "-",
        len(normal),
        len(stopped),
        digest(normal),
        digest(stopped),
    )


def table():
    refs = openings()
    rows = [
        "build\tarch\tstart\tbytes\tcounter\tfirst_stop\tsecond_stop\tprefixes\tstops\tok_sha256\tstop_sha256"
    ]
    groups = set()
    for img in all_images():
        old = isinstance(img, Image) and img.early
        new = isinstance(img, Image) and img.tag.startswith("m") and not old
        key = img.tag, img.arch
        rec = measure(img, "early" if old else "original", ref=refs.pop(key), new=new)
        rows.append("\t".join([*key, *map(str, rec)]))
        groups.add(rec[-4:])
    require(len(rows) == 42 and not refs and len(groups) == 1, "41 original images")
    return "\n".join(rows) + "\n"


def variants(profile):
    current = ["baseline", "candidate"]
    if profile == "arm96":
        current += EXTRA
    return current


def players(profile, folder):
    require(profile in PROFILES, "profile")
    with TABLE.open(encoding="ascii") as f:
        [ref] = [r for r in DictReader(f, delimiter="\t") if r["build"] == "a60"]
    for mode in variants(profile):
        path = folder / (mode + (".dll" if profile == "win96" else ".so"))
        img = loaded(path)
        check_producer(profile, path.read_bytes())
        check_platform(img, profile, path)
        rec = measure(img, mode, path, new=profile == "arm99")
        for digest, key in zip(rec[-2:], ("ok_sha256", "stop_sha256"), strict=True):
            require(
                (digest == ref[key]) == (mode not in ("joined", "before", "twice")),
                (mode, key),
            )
        print(
            profile, mode, "bytes", rec[1], "prefixes", rec[5], "expected stops", rec[6]
        )


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    g = cli.add_mutually_exclusive_group(required=True)
    g.add_argument("--dump", action="store_true")
    g.add_argument("--check", action="store_true")
    g.add_argument("--players", nargs=2, metavar=("PROFILE", "DIRECTORY"))
    opt = cli.parse_args()
    if opt.players:
        players(opt.players[0], Path(opt.players[1]))
    elif opt.dump:
        print(table(), end="")
    else:
        require(
            table() == TABLE.read_text(encoding="ascii"), "opening_sync.tsv differs"
        )
        print("41 images, 10 prefixes and 20 busy stops each")
