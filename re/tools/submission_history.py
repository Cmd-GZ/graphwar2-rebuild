"""Exercise local fire requests through owner lookup, filtering and enqueue.

Substitute one module lookup, the solve call and system copies. Execute the
image's retain, key lookup and both notification paths. Stop at the conflict
call without entering the panic runtime. All pending IDs and owners are synthetic.
"""

from argparse import ArgumentParser
from csv import DictReader
from pathlib import Path
from json import loads
from struct import unpack
from collections import Counter
from dataclasses import dataclass
from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    UC_MEM_READ,
    arm64_const as arm,
)
from itch_reference import require
from desktop_history_vm import (
    BASE,
    HIGH,
    MASK,
    LOOKUP,
    Image,
    images,
    local_image,
    registers,
    mac_copies,
    source_groups,
    target,
)
from pending_state_history import ADD, NAME, Q, BUF, END, G, RC, MEM, SP, SRC, q, rq
from pending_fire_history import GAME_FILE, ids, fire, lookup
from opening_history import AND, anchor
from rotation_order import decoder, calls

ASK = NAME + ("request_fire_function",)
SOLVE = NAME + ("fire_functions",)
U32 = 2**32 - 1
OWNERS = {10: 1, 20: 2, 30: 1, 0: 0, U32: U32}
MIX = (20, 10, 30, 42, 10)
CTRL = BASE + 0x8000
CAP = 40
EXISTING = fire(888) + bytes(60)
FILL = bytes([0x75]) * 72

TABLE = Path(__file__).resolve().parents[1] / "fixtures/submission_history.tsv"


def originals():
    yield from images()
    yield local_image(AND, True, owners=(NAME, ADD[:2]))


def address(img):
    if not isinstance(img, Image) or not img.tag.startswith("l"):
        return lookup(img, ASK), None
    offset = 8 if img.early else 0
    expected = {
        ASK: [(655 - offset, 111)],
        "retain": [(658 - offset, 60), (660 - offset, 38)] * 2,
    }
    spots = source_groups(img.tag, GAME_FILE, expected)
    require(lookup(img, ASK) in (None, spots[ASK]), "request symbol")
    return spots[ASK], spots["retain"]


@dataclass(frozen=True)
class Case:
    roster: tuple = MIX
    who: int = 1
    phase: int = 2
    server: bool = True
    staged: bool = False
    shared: int = 0
    empty: bool = False
    busy: str = ""


def word(u, p):
    return unpack("<I", u.mem_read(p, 4))[0]


class Request:
    def __init__(self, img):
        self.img = img
        self.u = u = img.vm
        self.md = decoder(img)
        self.pc, self.sp, self.ret, self.args = registers(img)
        self.entry, retained = address(img)
        self.early = isinstance(img, Image) and img.early
        self.copies = mac_copies(img)

        def edges(pc):
            return list(calls(img, self.md.disasm(u.mem_read(pc, 384), pc)).items())

        (_, self.get), (_, self.inner), *_ = edges(self.entry)
        require(
            self.img.names is None or self.get in img.names[LOOKUP], "initial lookup"
        )
        require(retained in (None, self.inner), "filter target")
        # Most builds call retain and inline its predicate. Windows 2.0.60
        # instead outlines the predicate. Both enter a key lookup first.
        (_, self.hash) = edges(self.inner)[0]
        u.mem_map(BASE, 0x20000)
        self.seed()
        self.op = {}
        u.hook_add(UC_HOOK_CODE, self.call)
        for start, size in ((G, 296), (RC, 24), (Q, 88), (MEM, CAP * 4)):
            u.hook_add(
                UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
                self.touch,
                begin=start,
                end=start + size - 1,
            )

    def invoke(self, entry, a, b):
        u = self.u
        u.reg_write(self.sp, SP if self.img.arm else SP - 8)
        if self.img.arm:
            u.reg_write(arm.UC_ARM64_REG_LR, END)
        else:
            u.mem_write(SP - 8, q(END))
        u.reg_write(self.args[0], a)
        u.reg_write(self.args[1], b)
        u.emu_start(entry, END, count=80000)
        require(
            u.reg_read(self.pc) == END or getattr(self, "failure", None),
            "did not return",
        )

    def seed(self):
        u = self.u
        u.mem_write(RC + 80, q(12345, 67890))
        ctrl = bytearray([255] * 32)
        for soldier, owner in OWNERS.items():
            u.mem_write(MEM, ids([soldier]))
            self.invoke(self.hash, RC + 80, MEM)
            h = u.reg_read(self.ret)
            j = h & 31
            while ctrl[j] != 255:
                j = (j + 1) & 31
            ctrl[j] = h >> 57
            u.mem_write(CTRL - 8 * (j + 1), ids([soldier, owner]))
        self.ctrl = bytes(ctrl + ctrl[:16])

    def mark(self, kind, v=None):
        self.events.append((kind, v))
        self.sites.setdefault(kind, []).append(self.u.reg_read(self.pc))

    def touch(self, u, t, p, n, v, _):
        read = t == UC_MEM_READ
        if read and p in (G + 284, G + 288):
            require(n == 1, "state byte")
            self.mark("server" if p == G + 284 else "phase", u.mem_read(p, 1)[0])
        elif p == G + 88:
            require(n == 8, "length width")
            self.mark("len" if read else "write", rq(u, p) if read else v)
        elif read and p == RC + 16:
            require(n == 8, "read borrow width")
            self.counter.append(rq(u, p))
            self.sites.setdefault("counter", []).append(u.reg_read(self.pc))
        elif MEM <= p < MEM + 4 * CAP:
            require(
                n == 4 and not p % 4 and p < MEM + 4 * len(self.case.roster),
                "pending read",
            )
            self.mark(
                "read" if read else "move",
                ((p - MEM) // 4, word(u, p) if read else v & U32),
            )
        elif not read and p in (RC, RC + 16, Q + 16, Q + 48, Q + 72):
            require(n == 8, "counter width")
            self.mark(
                {
                    RC: "drop",
                    RC + 16: "loan",
                    Q + 16: "queue",
                    Q + 48: "fifo",
                    Q + 72: "staged",
                }[p],
                v & MASK,
            )

    def call(self, u, pc, n, _):
        if pc not in self.op:
            ins = next(self.md.disasm(u.mem_read(pc, n), pc))
            self.op[pc] = target(u, ins) if ins.mnemonic in ("bl", "call") else 0
        dst = self.op[pc]
        if not dst:
            return
        a, b, c = map(u.reg_read, self.args)
        if dst == self.get:
            require(a == G + 224 and rq(u, RC) == 1, "module lookup")
            self.mark("get")
            absent = self.case.busy == "missing"
            if not absent:
                u.mem_write(RC, q(2))
            u.reg_write(self.ret, 0 if absent else RC)
            u.reg_write(self.pc, pc + n)
        elif dst == self.inner:
            self.mark(
                "retain" if a == G + 72 else "closure", None if a == G + 72 else b & U32
            )
        elif dst == self.hash:
            require(
                a == RC + 80
                and rq(u, RC + 16) == self.case.shared + 1
                and rq(u, RC) == 2,
                "owner loan",
            )
            self.mark("owner", word(u, b))
        elif a == Q + 24:
            sid = word(u, b + 8)
            require(
                lookup(self.img, ADD) in (None, dst) and u.mem_read(b, 12) == fire(sid),
                "fire notice",
            )
            self.mark(
                "enqueue",
                (sid, rq(u, G + 88), rq(u, RC + 16), rq(u, Q + 16), rq(u, RC)),
            )
            require(getattr(self, "queue", dst) == dst, "multiple queue destinations")
            self.queue = dst
        elif a == G:
            require(
                lookup(self.img, SOLVE) in (None, dst) and self.case.server,
                "solve target",
            )
            self.mark(
                "solve", (rq(u, G + 88), rq(u, RC + 16), rq(u, Q + 16), rq(u, RC))
            )
            require(getattr(self, "solve", dst) == dst, "multiple solve destinations")
            self.solve = dst
            u.reg_write(self.pc, pc + n)
        elif dst in self.copies:
            require(
                c == 72
                and rq(u, b) == HIGH + 33
                and (BUF <= a < BUF + CAP * 72 or SRC <= a < SRC + CAP * 72),
                "queue copy",
            )
            u.mem_write(a, bytes(u.mem_read(b, c)))
            u.reg_write(self.ret, a)
            u.reg_write(self.pc, pc + n)
        elif SP - 1024 <= a < SP and rq(u, a) == RC:
            return
        elif self.case.busy:
            loc = anchor(self.img, a)
            require(
                loc and loc[0] == "G", ("conflict source", hex(pc), hex(dst), hex(a))
            )
            self.failure = loc[1:]
            self.mark("panic", self.failure)
            u.emu_stop()
        else:
            raise ValueError(("unexpected call", hex(pc), hex(dst), hex(a), hex(b)))

    def run(self, case):
        require(
            0 <= case.shared < 5 and case.busy in ("", "soldier", "queue", "missing"),
            "probe choices",
        )
        require(len(case.roster) < CAP, "insufficient queue space")
        self.case = case
        self.failure = None
        self.events = []
        self.counter = []
        self.sites = {}
        u = self.u
        u.mem_write(G + 72, q(CAP, MEM, len(case.roster)))
        u.mem_write(G + 216, q(Q, BASE + 0x200))
        u.mem_write(G + 284, bytes([case.server, 0, 0, 3, case.phase]))
        u.mem_write(MEM, ids(case.roster) + bytes(4 * (CAP - len(case.roster))))
        u.mem_write(
            Q,
            q(
                2,
                1,
                int(case.busy == "queue"),
                CAP,
                BUF,
                CAP - 1,
                1,
                CAP,
                SRC,
                0,
                int(case.staged),
            ),
        )
        u.mem_write(BUF, FILL * (CAP - 1) + EXISTING)
        u.mem_write(SRC, FILL * CAP)
        count = 0 if case.empty else len(OWNERS)
        u.mem_write(
            RC,
            q(
                1,
                1,
                MASK if case.busy == "soldier" else case.shared,
                0,
                Q,
                0,
                CTRL,
                31,
                28 - count,
                count,
                12345,
                67890,
            ),
        )
        u.mem_write(CTRL, self.ctrl if count else bytes([255]) * len(self.ctrl))
        self.invoke(self.entry, G, case.who)
        return self.events


def expected(
    c,
    early=False,
    outlined=False,
    locs=((655, 111), (658, 60), (660, 38)),
    release=False,
):
    ev = [("phase", c.phase)]
    if c.phase != 2:
        return ev, c.roster, []
    ev.append(("get", None))
    if c.busy == "missing":
        return ev + [("panic", locs[0])], None, []
    n = len(c.roster)
    if not outlined:
        ev.append(("retain", None))
    ev.append(("len", n))
    if early:
        ev.append(("write", 0))
    out = []
    sent = []
    for i, v in enumerate(c.roster):
        if c.busy != "soldier" or outlined:
            ev.append(("read", (i, v)))
        if outlined:
            ev.append(("closure", v))
        if c.busy == "soldier":
            return ev + [("panic", locs[1])], None, sent
        ev.append(("loan", c.shared + 1))
        if not c.empty:
            ev.append(("owner", v))
        fire_now = not c.empty and OWNERS.get(v) == c.who
        if release:
            ev.append(("loan", c.shared))
        if fire_now:
            if c.busy == "queue":
                return ev + [("panic", locs[2])], None, sent
            sent.append(v)
            ev.extend(
                (
                    ("queue", MASK),
                    (
                        "enqueue",
                        (v, 0 if early else n, c.shared + int(not release), MASK, 2),
                    ),
                    ("staged", len(sent)) if c.staged else ("fifo", len(sent) + 1),
                    ("queue", 0),
                )
            )
        if not release:
            ev.append(("loan", c.shared))
        if not fire_now:
            if i != len(out):
                ev.extend((("read", (i, v)), ("move", (len(out), v))))
            out.append(v)
    if early or sent:
        ev.append(("write", len(out)))
    if not outlined or (n and not sent):
        ev.append(("len", len(out)))
    if not out:
        ev.append(("server", int(c.server)))
        if c.server:
            ev.append(("solve", (0, c.shared, 0, 2)))
    ev.append(("drop", 1))
    return ev, tuple(out), sent


def conflicts(early):
    return tuple(
        (line - 8 * early, col) for line, col in ((655, 111), (658, 60), (660, 38))
    )


def mismatch(a, b):
    return next(
        ((j, x, y) for j, (x, y) in enumerate(zip(a, b)) if x != y), (len(a), len(b))
    )


def cases():
    table = (
        Path(__file__).resolve().parents[1] / "fixtures/function_request_truth.jsonl"
    )
    with table.open(encoding="utf-8") as stream:
        rows = loads(stream.readline())
    require(dict(rows["roster"]) == OWNERS and len(rows["fire"]) == 36, "source roster")
    for row in rows["fire"]:
        yield (
            Case(tuple(row["pending"]), row["player"], row["state"], row["server"]),
            row,
        )
    for extra in (
        Case(busy="missing"),
        Case(busy="soldier"),
        Case(busy="queue"),
        Case(staged=True, shared=2),
        Case(staged=True),
        Case(shared=2),
        Case(empty=True),
        Case((42, 10, 42, 10, 0, 0, 20), staged=True),
        Case((10, 30, 10), shared=2),
        Case((), shared=2),
    ):
        yield extra, None


def check_memory(r, case, kept, sent, release):
    u = r.u
    require(
        rq(u, G + 216) == Q and u.mem_read(G + 288, 1) == bytes([case.phase]),
        "phase or queue changed",
    )
    require(u.mem_read(G + 72, 16) == q(CAP, MEM), "pending storage")
    pending = rq(u, G + 88)
    if r.failure:
        actual = case.busy
        require(not sent, "failure after notice")
        if r.early and actual != "missing":
            # The old retain implementation writes zero before checking the owner.
            require(pending == 0, "unwound before stop")
        else:
            require(pending == len(case.roster), "length changed before stop")
        count = {"missing": 1, "soldier": 2, "queue": 2}[actual]
        shared = {"missing": 0, "soldier": MASK, "queue": int(not release)}[actual]
    else:
        count, shared = 1, case.shared
        require(
            pending == len(kept)
            and (not pending or u.mem_read(MEM, 4 * pending) == ids(kept)),
            "remaining IDs",
        )
    require(u.mem_read(RC, 24) == q(count, 1, shared), "soldier ownership")
    normal, staged = ([], sent) if case.staged else (sent, [])
    require(
        u.mem_read(Q, 88)
        == q(
            2,
            1,
            int(case.busy == "queue"),
            CAP,
            BUF,
            CAP - 1,
            len(normal) + 1,
            CAP,
            SRC,
            len(staged),
            int(case.staged),
        ),
        "queue metadata",
    )
    for p, group, end in ((BUF, normal, CAP - 1), (SRC, staged, CAP)):
        for i, sid in enumerate(group):
            require(u.mem_read(p + i * 72, 12) == fire(sid), "payload")
        require(
            u.mem_read(p + len(group) * 72, (end - len(group)) * 72)
            == FILL * (end - len(group)),
            "unused slots",
        )
    require(u.mem_read(BUF + (CAP - 1) * 72, 72) == EXISTING, "previous message")


def check_fixture(fixture, kept, sent, solve):
    # Old inputs include server state after solving. Stop here at its first call.
    require(list(kept) == fixture["kept"], "pending fixture")
    require(
        [
            x["FunctionFire"]["soldier_id"]
            for x in fixture["events"]
            if "FunctionFire" in x
        ]
        == sent,
        "notification fixture",
    )
    require(("calculate" in fixture["calls"]) == solve, "solve fixture")


def counter_reads(events, mode):
    """Read back a count on every drop, only after a call, or only after enqueue."""
    require(mode in ("always", "notified", "lookup", "cached"), "read mode")
    out = []
    owner = notice = False
    active = False
    for name, val in events:
        if name == "loan":
            if not active:
                out.append(val - 1)
                owner = notice = False
            elif (
                mode == "always"
                or (mode == "lookup" and owner)
                or (mode == "notified" and notice)
            ):
                out.append(val + 1)
            active = not active
        elif name == "owner":
            owner = True
        elif name == "enqueue":
            notice = True
    return out


def original_mode(img):
    if img.tag in ("l46", "l47", "l48") or (
        img.arch == "arm64" and img.tag in ("m47", "m48")
    ):
        return "notified"
    return "always" if getattr(img, "early", False) else "notified"


def verify(r, *, outlined=False, locs=None, release=False, reads=None):
    if reads is None:
        reads = original_mode(r.img)
    if locs is None:
        locs = conflicts(r.early)
    stats = Counter()
    sites = {}
    for j, (c, project) in enumerate(cases()):
        ev = r.run(c)
        e, kept, sent = expected(c, r.early, outlined, locs, release)
        require(ev == e, (r.img.tag, r.img.arch, j, mismatch(ev, e)))
        observed = [MASK] if c.busy == "soldier" else counter_reads(e, reads)
        require(r.counter == observed, (r.img.tag, r.img.arch, j, r.counter, observed))
        check_memory(r, c, kept, sent, release)
        solve = "solve" in r.sites
        if project is not None:
            check_fixture(project, kept, sent, solve)
        stats.update(
            {
                "trials": 1,
                "notices": len(sent),
                "solve": int(solve),
                "failure": int(bool(c.busy)),
            }
        )
        for k, pcs in r.sites.items():
            if k == "panic":
                k = c.busy + "-failure"
            sites.setdefault(k, set()).update(pcs)
    return sites, stats


COLUMNS = (
    "get",
    "retain",
    "closure",
    "counter",
    "owner",
    "read",
    "move",
    "len",
    "write",
    "enqueue",
    "fifo",
    "staged",
    "solve",
    "drop",
    "missing-failure",
    "soldier-failure",
    "queue-failure",
)
HEADER = (
    "build",
    "arch",
    "entry",
    "lookup_target",
    "inner_target",
    "key",
    "enqueue_target",
    "solve_target",
    "reread",
    *COLUMNS,
)
COUNTS = {"trials": 46, "notices": 124, "solve": 6, "failure": 3}


def row(img, known):
    req = Request(img)
    outer = img.tag == "w60"
    sites, tally = verify(req, outlined=outer)
    require(tally == COUNTS, "incomplete request run")
    require(req.queue == known[img.tag, img.arch], "different queue from remote report")
    if img.tag == "l60":
        require(
            (req.entry, req.inner, req.solve) == (0x4754C0, 0x3CAA20, 0x470EB0),
            "Linux anchors",
        )
    if img.tag == "a60":
        require(
            (req.entry, req.inner, req.solve) == (0x4AB6C8, 0x3BC2CC, 0x4A7160),
            "Android anchors",
        )
    require(
        set(sites)
        == (set(COLUMNS) - {"retain" if outer else "closure"})
        | {"phase", "server", "loan", "queue"},
        "incomplete coverage",
    )
    require(len(sites["enqueue"]) == (1 if outer else 2), "queue branch count")
    require(len(sites["write"]) == (2 if req.early else 1), "length stores")
    addrs = [req.entry, req.get, req.inner, req.hash, req.queue, req.solve]
    points = [",".join(map(hex, sorted(sites.get(k, ())))) or "-" for k in COLUMNS]
    return [img.tag, img.arch, *map(hex, addrs), original_mode(img), *points]


def lines():
    with TABLE.with_name("pending_fire_history.tsv").open(encoding="ascii") as stream:
        known = {
            (r["build"], r["arch"]): int(r["add_target"], 16)
            for r in DictReader(stream, delimiter="\t")
        }
    rows = [row(img, known) for img in originals()]
    require(
        len(rows) == len(known) == 41 and {tuple(r[:2]) for r in rows} == set(known),
        "41 request slices",
    )
    return "".join("\t".join(r) + "\n" for r in (HEADER, *rows))


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.parse_args()
    require(
        lines() == TABLE.read_text(encoding="ascii"), "submission_history.tsv differs"
    )
    print(
        "41 slices, 46 cases each. Solver calls and panic locations stop at the boundary."
    )


if __name__ == "__main__":
    main()
