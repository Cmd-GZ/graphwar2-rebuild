"""Trace admission and room name transfers in 2.0.45–60 game images.

Keep the real gate, Rc, clone and publication instructions. Simulate the
weak lookup, string allocation, deallocation and library copies.
"""

from argparse import ArgumentParser
from collections import Counter
from csv import DictReader
from itertools import product
from pathlib import Path

from unicorn import (
    arm64_const as arm,
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
)
from desktop_history_vm import (
    BASE,
    EVENT,
    WEAK,
    HIGH,
    MASK,
    LOOKUP,
    Image,
    source_groups,
)
from itch_reference import require
from pending_fire_history import ids, lookup
from pending_state_history import NAME, ADD, G, END, SP, q, rq
from removed_history import (
    ORIGINAL,
    GS,
    RC,
    MAIN,
    STAGE,
    VEC,
    OWNER,
    SoldierTrace,
    address_set,
    all_images,
    check_locations,
)

TABLE = Path(__file__).resolve().parents[1] / "fixtures/admission_history.tsv"
PM = b"src/graphwar_player_manager.rs"
NEW, OLD, COPY = [BASE + i * 4096 for i in (13, 14, 15)]
P, Q = RC["P"], RC["Q"]
TEXT = "K名\0é".encode()
FAILS = "wrong missing busy overflow full_loan lock phase state name setter".split()


def locations(early):
    d = -8 if early else 0
    name = (203 + int(early), 26)
    return [
        (1048 + d, 18),
        (1031 + d, 129),
        (1033 + d, 47),
        (74, 39),
        (1033 + d, 47),
        (1040 + d, 46),
        (1044 + d, 42),
        (256 + int(early), 26),
        name,
        name,
    ]


def entries(img):
    if img.names is None:
        # Several paths reference only the name notification line. The same
        # setter extent is visible in the five unstripped Linux releases.
        result = source_groups(
            img.tag,
            GS,
            dict(
                join=[
                    (203, 26),
                    (256, 26),
                    (1031, 129),
                    (1033, 47),
                    (1040, 46),
                    (1044, 42),
                    (1048, 18),
                ],
                set=[(203, 26)],
            ),
            sizes={"set": 174},
        )
    else:
        result = {
            k: lookup(img, NAME + (method,))
            for k, method in (
                ("join", "handle_new_connection_event"),
                ("set", "set_name"),
            )
        }
    if img.tag == "l60":
        require(result == dict(join=0x477140, set=0x478010), "Linux entries")
    if img.tag == "a60":
        require(result == dict(join=0x4AD3B4, set=0x4AE2D4), "Android entries")
    return result


class Admission(SoldierTrace):
    def __init__(self, img, row=None):
        super().__init__(img)
        self.entries = entries(img)
        self.early = getattr(img, "early", False)
        self.mac = isinstance(img, Image) and img.tag.startswith("m")
        self.reload = self.mac or self.early
        self.absent = MASK if self.mac and not self.early else HIGH
        self.early_copy = False
        self.by_ref = False
        self.enqueue = int(row["enqueue_target"], 16) if row else lookup(img, ADD)
        if img.names is not None:
            require(self.enqueue == lookup(img, ADD), "enqueue anchor")
        u = self.u
        u.mem_write(G + 216, q(Q, WEAK))
        for k, a in [
            ("id", EVENT + 8),
            ("lock", G + 286),
            ("phase", G + 288),
            ("count", P + 72),
            ("queue", G + 216),
        ]:
            u.hook_add(UC_HOOK_MEM_READ, self.read, k, begin=a, end=a)
        for k, a in [
            ("main", Q + 48),
            ("stage", Q + 72),
            ("push", VEC + 4),
            ("length", G + 40),
        ]:
            u.hook_add(UC_HOOK_MEM_WRITE, self.write, k, begin=a, end=a)
        u.hook_add(UC_HOOK_CODE, self.step)

    def read(self, u, t, p, n, v, k):
        if not self.setter:
            self.mark(k)
        if k == "count" and self.change:
            u.mem_write(G + 288, b"\x02")
            u.mem_write(EVENT + 8, ids((OWNER + 1,)))

    def write(self, u, t, p, n, v, k):
        if k == "push":
            require(v & MASK == self.target and n == 4, "pushed id")
        self.mark(k)

    def mod(self, u, t, p, n, v, k):
        if k == "Q" and v == 1 and self.stop == "name" and not self.reload:
            require(p == Q + 16 and rq(u, p) == 0, "simulated conflict")
            self.mark("conflict")
            return
        super().mod(u, t, p, n, v, k)
        if k == "Q" and not v and self.sent == [30]:
            self.released = True

    def step(self, u, p, n, _):
        if self.released:
            self.released = False
            require(rq(u, Q + 16) == 0, "state loan")
            if self.stop == "name":
                u.mem_write(Q + 16, q(1))
            elif self.change:
                u.mem_write(G, q(18, NEW, len(TEXT)))
        dst = self.called(p, n)
        if dst is None:
            return
        a, b, c = (u.reg_read(r) for r in self.args)

        def skip(value=0):
            u.reg_write(self.ret, value)
            u.reg_write(self.pc, p + n)

        if a == G + 224 and "get" not in self.trace:
            require(
                self.refs.setdefault("get", dst) == dst
                and (self.img.names is None or dst in self.img.names[LOOKUP]),
                "player lookup",
            )
            self.mark("get")
            if self.stop == "missing":
                skip()
            else:
                u.mem_write(P, q(2))
                skip(P)
        elif dst == self.enqueue:
            kind = rq(u, b) - HIGH
            require(
                kind in (6, 29, 30) and a == Q + 24 and rq(u, Q + 16) == MASK, "enqueue"
            )
            self.sent.append(kind)
            self.mark("send" + str(kind))
            if kind == 30 and self.stop == "name" and not self.reload:
                u.mem_write(Q + 16, q(0))
        elif dst in self.copies and c == 72:
            self.move(p, dst, a, b, c)
            skip(a)
        elif a == OLD and self.setter:
            require(
                b == 24
                and c == 1
                and u.mem_read(G, 24) == q(24, OLD, len(self.before)),
                "old string release",
            )
            self.mark("free")
            skip()
        elif (
            (a if self.img.arm else b) == G
            and (rq(u, Q + 16) == MASK or self.early_copy)
            and "clone" not in self.trace
        ):
            require(self.refs.setdefault("clone", dst) == dst, "clone")
            self.mark("clone")
        elif self.size and (a, b) == (self.size, 1) and "clone" in self.trace:
            require((rq(u, Q + 16) == MASK) != self.early_copy, "allocation loan")
            self.mark("alloc")
            skip(COPY)
        elif (a, b, c) == (COPY if self.size else 1, self.ptr, self.size):
            require((rq(u, Q + 16) == MASK) != self.early_copy, "copy loan")
            self.mark("copy")
            if c:
                u.mem_write(a, bytes(u.mem_read(b, c)))
            skip(a)
        elif self.stop:
            self.stop_at_panic(
                p,
                dst,
                PM if self.stop == "overflow" else GS,
                a,
                c,
                b,
                *([u.reg_read(arm.UC_ARM64_REG_X4)] if self.img.arm else []),
            )

    def run(
        self,
        phase=1,
        lock=False,
        count=9,
        stage=False,
        old=TEXT,
        spare=False,
        new=None,
        stop="",
        change=False,
    ):
        u = self.u
        self.stop, self.fault = stop, FAILS.index(stop) if stop else None
        self.sent, self.trace = [], []
        self.change, self.released = change, False
        self.setter = new is not None
        self.target = OWNER + int(change and self.by_ref)
        self.before = old
        allocated = old or spare
        current = TEXT if change else new if self.setter else old
        self.size = len(current)
        self.ptr = NEW if self.setter or change else OLD if old else 1
        self.loan = {"P": 7, "Q": 0}
        u.mem_write(OLD, old or b"\0")
        u.mem_write(NEW, (TEXT if new is None else new) or b"\0")
        u.mem_write(COPY, b"\xfe" * 24)
        u.mem_write(
            G, q(24 if allocated else 0, OLD if allocated else 1, len(old), 4, VEC, 1)
        )
        u.mem_write(VEC, ids((OWNER, 0)))
        u.mem_write(G + 286, bytes([lock, 0, phase]))
        prior = {"busy": MASK, "full_loan": HIGH - 1}.get(stop, 7)
        u.mem_write(P, q(1, 1, prior))
        u.mem_write(P + 72, q(count))
        conflict = stop in ("lock", "phase", "state", "setter")
        u.mem_write(Q, q(1, 1, conflict, 8, MAIN, 7, 0, 8, STAGE, 0, stage))
        for ptr in (MAIN, STAGE):
            u.mem_write(ptr, b"\xa5" * (8 * 72))
        if self.setter:
            u.mem_write(EVENT, q(18, NEW, len(new)))
        else:
            u.mem_write(EVENT, q(HIGH + (6 if stop == "wrong" else 5)) + ids((OWNER,)))
        self.invoke(self.entries["set" if self.setter else "join"])
        require(
            (u.reg_read(self.pc) == END and u.reg_read(self.sp) == SP)
            if not stop
            else (self.trace[-1] == "fail" and self.fault in self.notes),
            (self.img.tag, stop, self.trace),
        )
        if self.setter:
            require(u.mem_read(G, 24) == q(18, NEW, len(new)), "new string ownership")
        self.contents(stage, phase, lock, count, current)
        return self.trace

    def contents(self, stage, phase, lock, count, text):
        if self.stop:
            wanted = [30] if self.stop == "name" else []
        elif self.setter:
            wanted = [29]
        elif phase != 1 or lock:
            wanted = [6]
        else:
            wanted = [30, 29] if count < 10 else []
        u = self.u
        require(self.sent == wanted, "notification order")
        n = len(wanted)
        pushed = 29 in wanted and not self.setter
        require(
            rq(u, G + 40) == 1 + pushed
            and u.mem_read(VEC, 8) == ids((OWNER, self.target if pushed else 0)),
            "roster",
        )
        if not self.stop:
            require(rq(u, Q + 16) == 0 and u.mem_read(P, 24) == q(1, 1, 7), "loans")
        require(
            u.mem_read(Q + 24, 64)
            == q(8, MAIN, 7, 0 if stage else n, 8, STAGE, n if stage else 0, stage),
            "queue lengths",
        )
        require(
            u.mem_read(MAIN if stage else STAGE, 8 * 72) == b"\xa5" * (8 * 72),
            "other queue",
        )
        for i, kind in enumerate(wanted):
            p = STAGE + 72 * i if stage else MAIN + 72 * ((7 + i) % 8)
            require(rq(u, p) == HIGH + kind, "queue tag")
            if kind == 6:
                require(
                    rq(u, p + 8) == self.absent
                    and u.mem_read(p + 32, 4) == ids((OWNER,)),
                    ("reason and connection", hex(rq(u, p + 8))),
                )
            if kind == 30:
                require(
                    u.mem_read(p + 8, 1)
                    == bytes([2 if self.change and self.reload else 1]),
                    "state snapshot",
                )
            if kind == 29:
                require(
                    u.mem_read(p + 8, 24)
                    == q(len(text), COPY if text else 1, len(text))
                    and (not text or u.mem_read(COPY, len(text)) == text),
                    "cloned bytes",
                )


def faults():
    cases = [
        {},
        {},
        {},
        dict(count=1 << 32),
        {},
        dict(lock=True),
        dict(phase=5),
        {},
        {},
        dict(new=TEXT),
    ]
    for name, kw in zip(FAILS, cases, strict=True):
        yield dict(kw, stop=name)


def expected_trace(
    *,
    early,
    mac,
    arm,
    external=False,
    mode="candidate",
    phase=1,
    lock=False,
    count=9,
    stage=False,
    old=TEXT,
    spare=False,
    new=None,
    stop="",
    change=False,
):
    """Independent order oracle for normal calls and pre-panic observations."""
    again = early or mac
    preclone = mode == "preclone"
    ref = mode == "ref"
    release = mode == "release"
    put = (" move" if external else "") + (" stage" if stage else " main")

    def rename(seq, text):
        clone = " clone" + (" alloc copy" if text else " copy" if early else "")
        if preclone:
            seq += clone
        if stop:
            return seq + " fail"
        return seq + " +Q" + ("" if preclone else clone) + " send29" + put

    if new is not None:
        return (
            rename("free" if old or spare else "", new) + ("" if stop else " -Q")
        ).split()
    if stop == "wrong":
        return ["fail"]
    seq = "phase" if ref else "phase id" if arm and not mac else "id phase"
    if phase == 1:
        seq += " lock"
    if phase != 1 or lock:
        seq += " queue"
        if stop:
            return (seq + " fail").split()
        return (seq + (" id" if ref else "") + " +Q send6" + put + " -Q").split()
    seq += " get"
    if stop in ("missing", "busy", "full_loan"):
        return (seq + " fail").split()
    seq += " count +P" if arm and not mac else " +P count"
    if stop == "overflow":
        return (seq + " fail").split()
    seq += " -P"
    if count >= 10:
        return (seq + " dropP").split()
    if release:
        seq += " dropP"
    seq += " queue"
    if stop == "state":
        return (seq + " fail").split()
    if again:
        seq += " phase"
    seq += " +Q send30" + put
    seq += " conflict" if stop == "name" and not again else " -Q"
    if again:
        seq += " queue"
    seq = rename(seq, TEXT if change else old)
    if not stop:
        seq += (" id" if ref else "") + " -Q push length"
        if not release:
            seq += " dropP"
    return seq.split()


def cases():
    for phase, lock, count, stage in product(
        range(8), (False, True), (0, 9, 10, 0xFFFFFFFF), (False, True)
    ):
        key = "reject" if phase != 1 or lock else "full" if count >= 10 else "admit"
        yield key, dict(phase=phase, lock=lock, count=count, stage=stage)
    for new, kind, stage in product(
        (TEXT, b""), ("repeat", "distinct", "empty"), (False, True)
    ):
        old = new if kind == "repeat" else b"prior" if kind == "distinct" else b""
        yield (
            "set",
            dict(old=old, spare=kind == "repeat" and not old, new=new, stage=stage),
        )
    for stage in (False, True):
        yield "change", dict(change=True, old=b"o", stage=stage)
    for kw in faults():
        yield "fail", kw


TOTALS = dict(reject=120, full=4, admit=4, set=12, change=2, fail=10)


def check(p, expected, mode="candidate"):
    counts = Counter()
    for key, kw in cases():
        trace = p.run(**kw)
        wanted = expected_trace(
            early=p.early,
            mac=p.mac,
            arm=p.img.arm,
            external=p.mac and p.early and (p.img.arm or p.img.tag == "m50"),
            mode=mode,
            **kw,
        )
        require(trace == wanted, (p.img.tag, kw, trace, wanted))
        counts[key] += 1
    require(counts == TOTALS, "scenario counts")
    check_locations(p, expected)
    return counts


MARKS = "id phase lock get +P count -P queue +Q clone alloc copy free send6 send30 send29 main stage -Q push length dropP conflict move".split()


def scan():
    cols = [
        "build",
        "arch",
        "entry",
        "setter",
        "lookup_target",
        "clone_target",
        "enqueue_target",
        "reload",
        "reason_none",
        *MARKS,
        *("stop_" + f for f in FAILS),
        *("n_" + k for k in TOTALS),
    ]
    require(len(set(cols)) == len(cols), "duplicate column")
    lines = ["\t".join(cols)]
    with ORIGINAL.open(encoding="ascii") as f:
        records = list(DictReader(f, delimiter="\t"))
    rows = {(r["build"], r["arch"]): r for r in records}
    require(len(rows) == len(records) == 41, "image count")
    for img in all_images():
        p = Admission(img, rows.pop((img.tag, img.arch)))
        total = check(p, locations(p.early))
        out = [
            img.tag,
            img.arch,
            *(
                hex(v)
                for v in (
                    p.entries["join"],
                    p.entries["set"],
                    p.refs["get"],
                    p.refs["clone"],
                    p.enqueue,
                )
            ),
            str(int(p.reload)),
            hex(p.absent),
            *(address_set(p, k) for k in MARKS),
            *(hex(p.notes[i][0]) for i in range(len(FAILS))),
            *(str(total[k]) for k in TOTALS),
        ]
        require(len(out) == len(cols), "column count")
        lines.append("\t".join(out))
    require(not rows, "missing images")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true", required=True)
    cli.parse_args()
    require(
        scan() == TABLE.read_text(encoding="ascii"), "admission_history.tsv differs"
    )
    print(
        "41 images, each with 128 room admissions or refusals, 12 name writes, 2 timing controls and 10 pre-panic stops."
    )
