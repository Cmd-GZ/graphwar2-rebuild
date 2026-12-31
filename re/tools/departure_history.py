"""Check room departure and two bulk removal paths on pinned game images.

Supply module handles, Vec allocation and the 72-byte copy where necessary.
Let the guest walk the real iterators and queue. Do not run execute_results.
"""

from argparse import ArgumentParser
from collections import Counter
from csv import DictReader
from itertools import product
from pathlib import Path
from struct import unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ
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
    SEEN,
    LEFT,
    OWNER,
    SOLDIERS,
    SoldierTrace,
    address_set,
    all_images,
    check_locations,
)

TABLE = Path(__file__).resolve().parents[1] / "fixtures/departure_history.tsv"
METHODS = dict(
    leave="handle_connection_removed_event",
    all="remove_all_players",
    last="remove_soldier_from_player",
    execute="execute_results",
)
LEAD = [(1096, 117), (1097, 49)]
MATCH = [(494, 109), (495, 56), (554, 26)]
CLEAR = [(1111, 38), (1114, 18)]
ALL = [(485, 109), (486, 56), (554, 26)]
LAST = [(544, 111), (545, 40), (559, 26)]
GROUPS = dict(
    leave=LEAD + MATCH + CLEAR,
    all=ALL,
    last=LAST,
    execute=[
        (256, 26),
        (808, 105),
        (809, 41),
        (916, 105),
        (917, 41),
        (923, 113),
        (924, 26),
        (927, 113),
        (928, 28),
        (933, 105),
        (934, 41),
        (941, 113),
        (942, 26),
        (948, 105),
        (949, 41),
        (956, 105),
        (957, 22),
        (959, 108),
        (960, 39),
        (963, 126),
        (964, 113),
        (966, 53),
        (969, 32),
    ],
)
WAIT = BASE + 13 * 4096
VECTORS = {24: LEFT, 96: WAIT, 144: SEEN}
Q = RC["Q"]
OWNER_IDS = (OWNER + 1, OWNER, OWNER + 2, OWNER, OWNER)
SEED = (22, 17)
ROSTER = (OWNER, 9, OWNER, 0, OWNER)
SLOTS = (0, 2, 5, 9, 11, 15)


def locations(early):
    if not early:
        return LEAD + MATCH + CLEAR + ALL + LAST

    def old(ls):
        return [(line - 8, col) for line, col in ls]

    return old(MATCH) + [(1098, 18)] + old(ALL + LAST)


def entries(img):
    if img.names is None:
        found = source_groups(img.tag, GS, GROUPS)
    else:
        found = {k: lookup(img, NAME + (fn,)) for k, fn in METHODS.items()}
    require(len(set(found.values())) == 4, "removal entries")
    if img.tag == "l60":
        require(
            found
            == dict(leave=0x477540, all=0x4737A0, last=0x476830, execute=0x472470),
            "Linux anchors",
        )
    return found


def init_table(u, ptr, owners):
    ctrl = ptr + 0x800
    u.mem_write(ptr + 48, q(ctrl, 15, 14 - len(owners), len(owners), 0, 0))
    data = bytearray([255] * 16)
    for i, value in enumerate(owners):
        j = SLOTS[i]
        data[j] = 0
        u.mem_write(ctrl - (j + 1) * 8, ids((SOLDIERS[i], value)))
    u.mem_write(ctrl, bytes(data) * 2)


class Departure(SoldierTrace):
    def __init__(self, img, row=None):
        super().__init__(img)
        self.entries = entries(img)
        self.early = getattr(img, "early", False)
        self.mode = "normal"
        self.mac_arm = isinstance(img, Image) and img.tag.startswith("m") and img.arm
        self.enqueue = int(row["enqueue_target"], 16) if row else lookup(img, ADD)
        if img.names is not None:
            require(self.enqueue == lookup(img, ADD), "queue anchor")
        u = self.u
        u.mem_write(G + 216, q(Q, WEAK))
        for label, addr in (
            ("id", EVENT + 32),
            ("room", G + 40),
            ("waiting", G + 112),
            ("server", G + 284),
            ("phase", G + 288),
        ):
            u.hook_add(UC_HOOK_MEM_READ, self.watch, label, begin=addr, end=addr)
        for label, addr in (("push", G + 160), ("main", Q + 48), ("stage", Q + 72)):
            u.hook_add(UC_HOOK_MEM_WRITE, self.watch, label, begin=addr, end=addr)
        u.hook_add(UC_HOOK_MEM_READ, self.pick, begin=VEC, end=VEC + 23)
        ptr = RC["P"] + 0x800
        u.hook_add(UC_HOOK_MEM_READ, self.lead, begin=ptr - 128, end=ptr - 1)
        u.hook_add(UC_HOOK_CODE, self.step)

    def mark(self, label):
        super().mark(label)
        self.events.setdefault(self.kind + "_" + label, set()).add(
            self.u.reg_read(self.pc)
        )

    def vector(self, off):
        cap, ptr, n = unpack("<3Q", self.u.mem_read(G + off, 24))
        require(cap == 8 and ptr == VECTORS[off] and n <= 8, "vector")
        return unpack("<" + "I" * n, self.u.mem_read(ptr, 4 * n))

    def watch(self, u, t, p, n, v, k):
        self.mark(k)

    def pick(self, u, t, p, n, v, _):
        require(
            n == 4 and rq(u, self.manager + 16) == self.prior, "read after collecting"
        )
        self.picked.append((p - VEC) // 4)
        self.mark("pick")

    def lead(self, u, t, p, n, v, _):
        if self.which == "lead":
            require(n == 4 and (p & 7) == 4, "leader owners")
            self.scanned.append((RC["P"] + 0x800 - p - 4) // 8)
            self.mark("bucket")

    def mod(self, u, t, p, n, v, k):
        if k == "Q":
            return super().mod(u, t, p, n, v, k)
        prev = rq(u, p)
        if p == RC[k]:
            require(n == 8 and prev == v + 1 and v in (1, 2), "reference")
            leader = self.leader and k == "P" and v == 1
            self.mark("dropLead" if leader else "dropOwner")
        else:
            require(
                n == 8
                and p == RC[k] + 16
                and {v, prev} == {self.prior, self.prior + 1},
                "loan",
            )
            self.mark(("+" if v > prev else "-") + self.which)

    def step(self, u, p, n, _):
        require(p != self.entries["execute"], "execute body")
        dst = self.called(p, n)
        if dst is None:
            return
        a, b, c = (u.reg_read(r) for r in self.args)

        def skip(value=None):
            if value is not None:
                u.reg_write(self.ret, value)
            u.reg_write(self.pc, p + n)

        if a == G + 224 and self.fetched < 1 + self.leader:
            key = "soldiers" if self.kind == "last" else "players"
            require(
                self.refs.setdefault(key, dst) == dst
                and (self.img.names is None or dst in self.img.names[LOOKUP]),
                "module target",
            )
            first = self.leader and not self.fetched
            self.which = "lead" if first else "owner"
            self.fetched += 1
            self.mark("get" + self.which)
            if self.stop == self.which + "Missing":
                skip(0)
            else:
                rc = RC["P"] if first else self.manager
                u.mem_write(
                    rc,
                    q(
                        rq(u, rc) + 1,
                        1,
                        MASK if self.stop == self.which + "Busy" else self.prior,
                    ),
                )
                skip(rc)
        elif dst == self.entries["execute"]:
            require(
                a == G and self.vector(24) == self.left and self.vector(96) == (),
                "result inputs",
            )
            self.mark("execute")
            if self.stop == "clear":
                u.mem_write(Q + 16, q(MASK))
            skip()
        elif a in (16, 20, 24) and b == 4 and not self.allocated:
            self.allocated = a
            self.mark("alloc")
            skip(VEC)
        elif (a, b, c) == (VEC, self.allocated, 4):
            require(
                self.allocated and rq(u, self.manager + 16) == self.prior,
                "temporary vector lifetime",
            )
            self.mark("free")
            skip()
        elif dst == self.enqueue:
            require(a == Q + 24 and rq(u, Q + 16) == MASK, "enqueue")
            self.mark("enqueue")
        elif dst in self.copies:
            self.move(p, dst, a, b, c)
            skip(a)
        elif self.fault is not None:
            self.stop_at_panic(p, dst, GS, *((c, a) if self.stop == "wrong" else (a,)))

    def run(
        self,
        kind="leave",
        owners=OWNER_IDS,
        room=ROSTER,
        wait=(OWNER, OWNER),
        server=True,
        phase=4,
        stage=False,
        prior=0,
        second=None,
        stop="",
        fault=None,
    ):
        self.kind, self.stop, self.fault = kind, stop, fault
        self.prior = prior
        self.trace, self.scanned, self.picked = [], [], []
        self.fetched = 0
        self.allocated = False
        self.which = ""
        self.loan = {"Q": 0}
        self.leader = kind == "leave" and not self.early
        require(second is None or self.leader, "second manager")
        self.manager = RC["S" if kind == "last" else "L" if second is not None else "P"]
        u = self.u
        for k in "PSL":
            u.mem_write(RC[k], q(1, 1, prior))
        init_table(u, RC["P"], owners)
        if self.manager != RC["P"]:
            init_table(u, self.manager, owners if second is None else second)
        u.mem_write(
            EVENT, q(HIGH + (5 if stop == "wrong" else 6), HIGH, 0, 0) + ids((OWNER,))
        )
        u.mem_write(G + 284, bytes((server, 0, 0, 0, phase)))
        u.mem_write(
            Q,
            q(1, 1, MASK if stop == "queue" else 0, 8, MAIN, 7, 0, 8, STAGE, 0, stage),
        )
        for ptr in (MAIN, STAGE, VEC):
            u.mem_write(ptr, bytes([0xA5]) * (8 * 72 if ptr != VEC else 24))
        for off, seq in ((24, room), (96, wait), (144, SEED)):
            u.mem_write(G + off, q(8, VECTORS[off], len(seq)))
            if seq:
                u.mem_write(VECTORS[off], ids(seq))
        self.left = tuple(i for i in room if i != OWNER or kind != "leave")
        self.invoke(self.entries[kind], OWNER if kind == "last" else EVENT)
        require(
            (u.reg_read(self.pc) == END and u.reg_read(self.sp) == SP)
            if not stop
            else (self.trace[-1] == "fail" and fault in self.notes),
            (self.img.tag, self.trace, stop),
        )
        return list(self.trace)

    def check_queue(self, stage, removed, clear):
        packets = [q(HIGH + 14) + ids((v,)) for v in removed] + [q(HIGH + 73)] * clear
        n = len(packets)
        u = self.u
        require(
            u.mem_read(Q + 24, 64)
            == q(8, MAIN, 7, 0 if stage else n, 8, STAGE, n if stage else 0, stage),
            "queue length",
        )
        for i, packet in enumerate(packets):
            addr = STAGE + 72 * i if stage else MAIN + 72 * ((7 + i) % 8)
            require(u.mem_read(addr, len(packet)) == packet, "event order")
        require(
            u.mem_read(MAIN if stage else STAGE, 8 * 72) == bytes([0xA5]) * (8 * 72),
            "other queue",
        )

    def normal(
        self, kind, owners, room, wait, server, phase, stage, prior, second=None
    ):
        trace = self.run(kind, owners, room, wait, server, phase, stage, prior, second)
        source = owners if second is None else second
        chosen = [
            SOLDIERS[j] for j, o in enumerate(source) if o == OWNER or kind == "all"
        ]
        removed = chosen[-1:] if kind == "last" else chosen
        active = kind == "leave" and server and phase == 4
        remaining = tuple(i for i in wait if i != OWNER or not active)
        execute = active and not remaining
        clear = self.leader and min(owners, default=None) == OWNER
        require(
            self.vector(24) == self.left
            and self.vector(96) == remaining
            and self.vector(144) == SEED + tuple(removed),
            "residual lists",
        )
        require(
            all(self.u.mem_read(RC[k], 24) == q(1, 1, prior) for k in "PSL")
            and rq(self.u, Q + 16) == 0,
            "reference restore",
        )
        self.check_queue(stage, removed, clear)
        indexes = list(range(len(chosen)))
        if kind == "last":
            indexes = indexes[-1:]
        require(self.picked == indexes, "collection reads")
        expected_size = 4 * max(len(chosen), 4) if chosen else 0
        require(
            self.allocated == expected_size,
            (self.img.tag, kind, len(chosen), self.allocated),
        )
        leader_slots = self.owner_slots(owners) if self.leader else []
        require(self.scanned == leader_slots, "leader reads")
        events = self.prefix(kind, owners)
        events += ["getowner", "+owner"] + ["alloc"] * bool(chosen) + ["-owner"]
        put = ["+Q", "stage" if stage else "main", "-Q"]
        events += (["pick", "push"] + put) * len(removed)
        events += ["free"] * bool(chosen)
        delayed = self.leader and self.mode == "lifetime"
        if not delayed:
            events.append("dropOwner")
        if kind == "leave":
            events += ["room", "server"]
            if server or self.mac_arm:
                events.append("phase")
            if active:
                events.append("waiting")
            if execute:
                events.append("execute")
            if clear:
                events += put
            if delayed:
                events.append("dropOwner")
            if self.leader:
                events.append("dropLead")
        self.validate(events)
        return trace

    def owner_slots(self, owners):
        if self.mode != "minref":
            return list(SLOTS[: len(owners)])
        # The reference-valued min control compares two borrowed values,
        # retaining the earlier slot on a tie, then reads the final winner.
        if not owners:
            return []
        reads = []
        best = 0
        for j in range(1, len(owners)):
            reads.extend((SLOTS[best], SLOTS[j]))
            if owners[j] < owners[best]:
                best = j
        reads.append(SLOTS[best])
        return reads

    def prefix(self, kind, owners):
        if kind != "leave":
            return []
        if not self.leader:
            return ["id"]
        events = ["getlead", "+lead"] + ["bucket"] * len(self.owner_slots(owners))
        if self.mode == "message":
            return events + ["id", "-lead"]
        return ["id"] + events + ["-lead"]

    def validate(self, want):
        got = [v for v in self.trace if v not in ("enqueue", "move")]
        require(got == want, (self.img.tag, self.kind, self.stop, got, want))
        count = want.count("main") + want.count("stage")
        require(self.trace.count("enqueue") == count, "add_event calls")
        mac = self.img.tag
        uses_copy = mac in ("m47", "m48", "m50") and (self.img.arm or mac == "m50")
        require(self.trace.count("move") == count * uses_copy, "memmove calls")

    def failure(self, i, kind, stop):
        self.run(kind, stop=stop, fault=i)
        events = self.prefix(kind, OWNER_IDS)
        if stop == "wrong":
            events = []
        elif stop.startswith("lead"):
            events = events[: events.index("getlead") + 1]
        elif stop.startswith("owner"):
            events += ["getowner"]
        else:
            events += ["getowner", "+owner", "alloc", "-owner"]
            if stop == "queue":
                picked = SOLDIERS[{"leave": 1, "last": 4, "all": 0}[kind]]
                require(
                    self.vector(144) == SEED + (picked,),
                    "pending before failed enqueue",
                )
                self.check_queue(False, [], False)
                events += ["pick", "push"]
            else:
                require(stop == "clear", "unknown failure")
                self.check_queue(False, [SOLDIERS[j] for j in (1, 3, 4)], False)
                events += ["pick", "push", "+Q", "main", "-Q"] * 3 + ["free"]
                if self.mode != "lifetime":
                    events.append("dropOwner")
                events += ["room", "server", "phase", "waiting", "execute"]
        self.validate(events + ["fail"])


DATA = (
    (OWNER_IDS, ROSTER, (OWNER, OWNER)),
    ((0, OWNER, OWNER + 1, OWNER - 1), (), ()),
    (
        (OWNER, 0xFFFFFFFF, OWNER, OWNER, 0xFFFFFFFF, OWNER),
        (OWNER, OWNER),
        (OWNER, 1, OWNER, 0),
    ),
    ((1, 3, 5), (1, 2), (OWNER,)),
    ((), (), ()),
    ((OWNER,), (9, OWNER, 4), (1, OWNER)),
)


def trial_inputs(early):
    for owners, room, wait in DATA:
        for server, phase in product((False, True), range(8)):
            yield (
                "leave",
                owners,
                room,
                wait,
                server,
                phase,
                bool(phase & 1),
                int(server) * 3,
            )
        for kind, stage, prior in product(("all", "last"), (False, True), (0, 3)):
            yield (kind, owners, room, wait, False, 0, stage, prior)
    if not early:
        for first, second in ((OWNER_IDS, (0,)), ((0,), OWNER_IDS)):
            for stage in (False, True):
                yield ("leave", first, ROSTER, (OWNER,), True, 4, stage, 2, second)


def errors(early):
    base = ["ownerMissing", "ownerBusy", "queue"]
    leave = (
        base + ["wrong"]
        if early
        else ["leadMissing", "leadBusy"] + base + ["clear", "wrong"]
    )
    return [("leave", stop) for stop in leave] + [
        (kind, stop) for kind in ("all", "last") for stop in base
    ]


def samples():
    with ORIGINAL.open(encoding="ascii") as file:
        records = list(DictReader(file, delimiter="\t"))
    rows = {(r["build"], r["arch"]): r for r in records}
    require(len(rows) == len(records) == 41, "image count")
    for img in all_images():
        yield Departure(img, rows.pop((img.tag, img.arch)))
    require(not rows, "missing images")


def check(p, expected):
    total = Counter()
    for case in trial_inputs(p.early):
        total.update(p.normal(*case))
        total[case[0]] += 1
    for i, (kind, stop) in enumerate(errors(p.early)):
        p.failure(i, kind, stop)
    check_locations(p, expected)
    require(p.refs["players"] != p.refs["soldiers"], "distinct module lookups")
    counts = [total[k] for k in COUNTS]
    require(
        counts
        == (
            [96, 24, 24, 0, 236, 4, 118, 118]
            if p.early
            else [100, 24, 24, 548 if p.mode == "minref" else 316, 242, 8, 146, 146]
        ),
        (p.img.tag, counts),
    )
    return total


COUNTS = "leave all last bucket push execute main stage".split()
MARKS = "id getlead bucket getowner dropOwner room server phase waiting execute dropLead".split()
STEPS = "pick push +Q enqueue".split()
PREFIXES = tuple(
    k + "_" + s.replace("+", "take_") for k in ("leave", "all", "last") for s in STEPS
)
FAILS = tuple(k + "_" + s for k, s in errors(False))


def retain_entry(img):
    if img.tag not in ("m57", "m60"):
        return "-"
    from desktop_history import releases, release_path, RUST
    from desktop_methods import mac_inputs
    from macos_symbols import Mach
    from hashlib import sha256

    row = releases()[img.tag]
    blob = release_path(row, RUST).read_bytes()
    require(sha256(blob).hexdigest() == row["rust_sha256"], "Mac input")
    part = Mach(img.arch, mac_inputs(blob, img.tag)[img.arch])
    prefix = (
        "<alloc::vec::Vec<u32>>::retain::<<graphwarrust::" + "::".join(NAME) + ">::"
    )
    keys = {
        k[len(prefix) :]: v
        for k, v in part.names.items()
        if k.startswith(prefix)
        and any(fn in k for fn in (METHODS["leave"], "set_function_calculated"))
    }
    expected = {
        fn + "::{closure#" + str(i) + "}>"
        for fn, n in ((METHODS["leave"], 2), ("set_function_calculated", 1))
        for i in range(n)
    }
    require(set(keys) == expected, "retain closure names")
    (addr,) = set().union(*keys.values())
    return hex(addr)


def measure(p):
    total = check(p, locations(p.early))
    fails = {item: hex(p.notes[i][0]) for i, item in enumerate(errors(p.early))}
    return [
        p.img.tag,
        p.img.arch,
        *(hex(p.entries[k]) for k in METHODS),
        hex(p.enqueue),
        hex(p.refs["players"]),
        hex(p.refs["soldiers"]),
        retain_entry(p.img),
        *(address_set(p, k) for k in MARKS),
        *(address_set(p, k + "_" + s) for k in ("leave", "all", "last") for s in STEPS),
        *(fails.get(item, "-") for item in errors(False)),
        *(str(total[k]) for k in COUNTS),
    ]


def scan():
    names = [
        "build",
        "arch",
        *(k + "_entry" for k in METHODS),
        "enqueue",
        "players",
        "soldiers",
        "mac_retain",
        *MARKS,
        *PREFIXES,
        *("fail_" + f for f in FAILS),
        *("n_" + k for k in COUNTS),
    ]
    require(len(set(names)) == len(names), "duplicate column")
    lines = ["\t".join(names)]
    for p in samples():
        fields = measure(p)
        require(len(fields) == len(names), "column count")
        lines.append("\t".join(fields))
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--check", required=True, action="store_true")
    cli.parse_args()
    require(
        TABLE.read_text(encoding="ascii") == scan(), "departure_history.tsv differs"
    )
    print(
        "41 pinned slices. Per slice 96 or 100 departures, 24 clears, 24 soldier removals and 10 or 13 stops."
    )
