"""Observe both retains and the nested death-effect path for EntityRemoved.

Feed the five module lookups, the two getters and temporary Vec storage.
Run the guest's owner iterator, effects table and queue. Skip the fire body and stop at panic.
"""

from itertools import product
from collections import Counter
from argparse import ArgumentParser
from csv import DictReader
from pathlib import Path
from struct import pack, unpack

import capstone as cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ
from unicorn import arm64_const as arm, x86_const as x
from desktop_history_vm import (
    BASE,
    EVENT,
    WEAK,
    HIGH,
    MASK,
    LOOKUP,
    Image,
    images,
    local_image,
    mac_copies,
    registers,
    source_groups,
    target,
)
from itch_reference import require
from opening_history import AND
from pending_fire_history import ids, lookup
from pending_state_history import NAME, ADD, G, END, SP, q, rq
from queue_publication import disassembler, rebase

REMOVE = NAME + ("handle_entity_removed_event",)
FIRE = NAME + ("fire_functions",)
LIFE = ("graphwar_life_manager", "GraphwarLifeManager", "get_alive")
POS = ("graphwar_plane_pos_manager", "GraphwarPlanePosManager", "get_position")
ORIGINAL = Path(__file__).resolve().parents[1] / "fixtures/submission_history.tsv"
TABLE = ORIGINAL.with_name("removed_history.tsv")
GS = b"src/graphwar_game_state_manager.rs"
FX = b"src/graphwar_effect_manager.rs"
COLUMNS = (119, 113, 117, 116, 113, 51, 54, 64, 61, 44)
# Soldier, Life, Effect, PlanePos, Tick. Q is the nested event queue.
KEYS = "SLEPT"
RC = {k: BASE + (i + 2) * 4096 for i, k in enumerate(KEYS + "Q")}
MAIN, STAGE, VEC, SEEN, LEFT = [BASE + i * 4096 for i in range(8, 13)]
OWNER = 0x80000009
TICK = 0xA0B00003
SOLDIERS = (22, 0x80000004, 33, 47, 55, 0xFFFFFFF0)


def xy(j):
    return pack("<dd", 0.5 + j, -7.25 - j)


def loaded(path):
    return local_image(path, path == AND, owners=(NAME, LIFE[:2], POS[:2], ADD[:2]))


def pins(early):
    start = 1056 if early else 1064
    return [(start + i, c) for i, c in enumerate(COLUMNS)] + [(start + 22, 18)]


def entry(img):
    if isinstance(img, Image) and img.tag.startswith("l"):
        sites = pins(img.early)
        pc = source_groups(img.tag, GS, {REMOVE: sites[:10] if img.early else sites})[
            REMOVE
        ]
        require(img.names is None or lookup(img, REMOVE) == pc, "remove symbol")
        return pc
    return lookup(img, REMOVE)


def init_map(u, k, seq):
    # Only iteration uses the soldier table. The guest hashes real effect IDs.
    ptr = RC[k] + 0x800
    data = bytearray([255] * 16)
    for j, ch in enumerate(seq):
        data[j] = 0
        u.mem_write(ptr - (1 + j) * 8, ids([SOLDIERS[j], OWNER + int(ch == "-")]))
    u.mem_write(ptr, bytes(data * 2))
    u.mem_write(RC[k] + 48, q(ptr, 15, 14 - len(seq), len(seq), 0, 0))


class Removed:
    def __init__(self, img, old=None):
        self.img = img
        u = self.u = img.vm
        rebase(img)
        self.copies = mac_copies(img)
        self.remove = entry(img)
        if old:
            self.fire, self.enqueue = (
                int(old[k], 16) for k in ("solve_target", "enqueue_target")
            )
            if img.names is not None:
                require(
                    self.fire == lookup(img, FIRE) and self.enqueue == lookup(img, ADD),
                    "event target",
                )
        else:
            self.fire, self.enqueue = (lookup(img, z) for z in (FIRE, ADD))
        self.pc, self.sp, self.ret, self.args = registers(img)
        self.md = disassembler(img)
        self.cache = {}
        self.notes = {}
        self.refs = {}
        self.events = {}
        self.counter = None
        self.touched = set()
        u.mem_map(BASE, 0x20000)
        u.mem_write(G + 224, q(WEAK))
        u.mem_write(RC["T"] + 88, ids([TICK]))
        u.mem_write(RC["E"] + 32, q(RC["Q"]))
        for k, address in RC.items():
            u.hook_add(UC_HOOK_MEM_WRITE, self.mod, k, begin=address, end=address + 23)
        for k, address in (
            ("tLoan", RC["T"] + 16),
            ("eLoan", RC["E"] + 16),
            ("tick", RC["T"] + 88),
            ("phase", G + 288),
            ("server", G + 284),
            ("owner", EVENT + 8),
        ):
            u.hook_add(UC_HOOK_MEM_READ, self.watch, k, begin=address, end=address)
        for k, address in (
            ("main", RC["Q"] + 48),
            ("staged", RC["Q"] + 72),
            ("seen", G + 160),
            ("left", G + 88),
        ):
            u.hook_add(UC_HOOK_MEM_WRITE, self.watch, k, begin=address, end=address)
        u.hook_add(UC_HOOK_MEM_WRITE, self.outside)
        u.hook_add(UC_HOOK_CODE, self.code)

    def mark(self, k):
        self.trace.append(k)
        self.events.setdefault(k, set()).add(self.u.reg_read(self.pc))

    def watch(self, u, t, p, n, v, k):
        # Distinguish the precondition read from the counter update on release.
        if k != "eLoan" or rq(u, p) != MASK or self.fault == 9:
            self.mark(k)

    def mod(self, u, t, p, n, v, k):
        prev = rq(u, p)
        v &= MASK
        require(n == 8 and p - RC[k] in (0, 16), "Rc write")
        if p == RC[k]:
            require(prev == 2 and v == 1, "drop")
            self.mark("drop" + k)
        else:
            before = self.loan[k]
            after = MASK if k in "EQ" else before + 1
            require(
                (prev, v) in ((before, after), (after, before)), ("loan", k, prev, v)
            )
            self.mark(("+" if prev == before else "-") + k)

    def outside(self, u, t, p, n, v, _):
        if BASE <= p < BASE + 0x20000:
            return
        if self.counter is None:
            self.counter = p
        old = unpack("<I", u.mem_read(p, 4))[0]
        require(
            self.counter == p
            and n == 4
            and (v & 0xFFFFFFFF) == ((old + 1) & 0xFFFFFFFF),
            ("unexpected guest store", hex(p), hex(v), hex(old)),
        )
        self.effects.append(old)
        self.mark("id")

    def vector(self, off):
        addr = SEEN if off == 144 else LEFT
        cap, ptr, n = unpack("<QQQ", self.u.mem_read(G + off, 24))
        require(cap == 8 and ptr == addr and n <= 8, "unexpected vector")
        return unpack("<" + "I" * n, self.u.mem_read(ptr, n * 4))

    def called(self, p, n):
        if p not in self.cache:
            op = next(self.md.disasm(self.u.mem_read(p, n), p))
            if op.mnemonic not in ("bl", "blr", "call"):
                self.cache[p] = (None, None)
            elif op.operands[0].type == cs.CS_OP_REG:
                key = op.reg_name(op.operands[0].reg).upper()
                mod, prefix = (
                    (arm, "UC_ARM64_REG_") if self.img.arm else (x, "UC_X86_REG_")
                )
                self.cache[p] = (None, getattr(mod, prefix + key))
            else:
                self.cache[p] = (target(self.u, op), None)
        d, r = self.cache[p]
        return self.u.reg_read(r) if r else d

    def code(self, u, p, n, _):
        dst = self.called(p, n)
        if dst is None:
            return
        a, b, c = (u.reg_read(r) for r in self.args)

        def skip(value=None):
            if value is not None:
                u.reg_write(self.ret, value)
            u.reg_write(self.pc, p + n)

        if a == G + 224 and self.fetched < 5:
            i = self.fetched
            k = KEYS[i]
            require(
                self.vector(144) == self.kept[0] and self.vector(72) == self.pending,
                "before lookup",
            )
            self.mark("get" + k)
            require(
                self.refs.setdefault(i, dst) == dst
                and (self.img.names is None or dst in self.img.names[LOOKUP]),
                ("lookup", i),
            )
            self.fetched += 1
            if self.fault == i:
                skip(0)
            else:
                u.mem_write(RC[k], q(2))
                skip(RC[k])
        elif a == 16 and b == 4 and not self.allocated:
            self.allocated = True
            self.mark("alloc")
            skip(VEC)
        elif a == RC["L"] + 24:
            j = SOLDIERS.index(b & 0xFFFFFFFF)
            self.mark("life")
            self.check_getter(dst, LIFE)
            self.asked.append(j)
            ch = self.seq[j]
            skip(2 if ch == "?" else int(ch in "AN"))
        elif (a if self.img.arm else b) == RC["P"] + 24 and (
            self.img.arm or SP - 2048 <= a < SP
        ):
            ptr = u.reg_read(arm.UC_ARM64_REG_X8) if self.img.arm else a
            j = SOLDIERS.index((b if self.img.arm else c) & 0xFFFFFFFF)
            self.mark("pos")
            self.check_getter(dst, POS)
            self.positioned.append(j)
            u.mem_write(ptr, q(int(self.seq[j] == "A")) + xy(j) + pack("<d", 9.5))
            skip(ptr if not self.img.arm else None)
        elif (a, b, c) == (VEC, 16, 4):
            require(
                self.allocated and rq(u, RC["S"] + 16) == self.loan["S"] + 1,
                "release while iterating",
            )
            self.mark("free")
            skip()
        elif dst == self.fire:
            require(
                a == G and self.vector(72) == () and self.vector(144) == self.kept[0],
                "fire inputs",
            )
            require(
                all(
                    rq(u, RC[k]) == 2 and rq(u, RC[k] + 16) == self.loan[k]
                    for k in KEYS
                ),
                "fire lifetime",
            )
            self.mark("fire")
            skip()
        elif dst == self.enqueue:
            require(a == RC["Q"] + 24, "queue")
            self.mark("queue")
        elif dst in self.copies:
            require(
                self.copies[dst] == "_memmove"
                and c == 72
                and MAIN <= a < STAGE + 576
                and SP - 2048 <= b <= SP - 72,
                ("copy", hex(p), a, b, c),
            )
            u.mem_write(a, bytes(u.mem_read(b, c)))
            self.mark("move")
            skip(a)
        elif self.fault is not None:
            for ptr in (c, a) if self.fault == 10 else (a,):
                if BASE <= ptr < BASE + 0x20000 or not any(
                    lo <= ptr <= hi - 23 for lo, hi, _ in u.mem_regions()
                ):
                    continue
                fname, size, line, col = unpack("<QQII", u.mem_read(ptr, 24))
                file = FX if self.fault == 11 else GS
                if size == len(file) and bytes(u.mem_read(fname, size)) == file:
                    self.mark("fail")
                    self.notes[self.fault] = (p, dst, line, col)
                    u.emu_stop()
                    return

    def check_getter(self, dst, key):
        require(
            self.refs.setdefault(key, dst) == dst
            and (self.img.names is None or dst == lookup(self.img, key)),
            ("getter", key),
        )

    def run(
        self,
        seq="A-xAN",
        server=True,
        phase=2,
        stage=False,
        prior=0,
        fault=None,
        removed=(OWNER, 0, OWNER),
        pending=(OWNER, OWNER),
    ):
        u = self.u
        self.seq = seq
        self.fault = fault
        if self.counter is not None:
            u.mem_write(self.counter, ids([0xFFFFFFFE]))
        self.trace = []
        self.fetched = 0
        self.allocated = False
        self.effects = []
        self.asked = []
        self.positioned = []
        self.pending = pending
        self.kept = [tuple(x for x in a if x != OWNER) for a in (removed, pending)]
        self.loan = {}
        for i, k in enumerate(KEYS + "Q"):
            self.loan[k] = prior if k not in "EQ" else 0
            busy = (5, 6, 9, 7, 8, 11)[i]
            u.mem_write(RC[k], q(1, 1, MASK if fault == busy else self.loan[k]))
        u.mem_write(EVENT, q(HIGH + (15 if fault == 10 else 14)) + ids([OWNER]))
        for off, ptr, buf in ((144, SEEN, removed), (72, LEFT, pending)):
            u.mem_write(G + off, q(8, ptr, len(buf)))
            u.mem_write(ptr, ids(buf))
        u.mem_write(G + 284, bytes([server]))
        u.mem_write(G + 288, bytes([phase]))
        init_map(u, "S", seq)
        init_map(u, "E", "")
        u.mem_write(RC["Q"] + 24, q(8, MAIN, 7, 0, 8, STAGE, 0, stage))
        u.reg_write(self.sp, SP if self.img.arm else SP - 8)
        if self.img.arm:
            u.reg_write(arm.UC_ARM64_REG_LR, END)
        else:
            u.mem_write(SP - 8, q(END))
        u.reg_write(self.args[0], G)
        u.reg_write(self.args[1], EVENT)
        u.emu_start(self.remove, END, count=50000)
        if fault is not None:
            require(self.trace[-1:] == ["fail"], "no panic")
        else:
            require(
                u.reg_read(self.pc) == END and u.reg_read(self.sp) == SP, "early stop"
            )
        return self.trace

    def contents(self, seq, stage, conflict=False):
        u = self.u
        live = [j for j, z in enumerate(seq) if z == "A"]
        require(len(self.effects) == len(live), "death count")
        if live:
            base = self.effects[0]
            require(base in (1, 0xFFFFFFFE), "counter seed")
            require(
                self.effects == [(base + j) & 0xFFFFFFFF for j in range(len(live))],
                "IDs",
            )
        require(
            self.asked == [j for j, z in enumerate(seq) if z != "-"], "owned soldiers"
        )
        require(
            self.positioned == [j for j, z in enumerate(seq) if z in "AN"],
            "living soldiers",
        )
        n = 0 if conflict else len(live)
        header = q(8, MAIN, 7, 0 if stage else n, 8, STAGE, n if stage else 0, stage)
        require(u.mem_read(RC["Q"] + 24, 64) == header, "queue fields")
        expected = {}
        for i, (j, eid) in enumerate(zip(live, self.effects, strict=True)):
            point = xy(j)
            tail = ids([TICK]) + bytes([1])
            expected[eid] = point + tail
            if not conflict:
                packet = q(HIGH + 44) + point + ids([eid]) + tail
                slot = STAGE + i * 72 if stage else MAIN + ((7 + i) % 8) * 72
                require(u.mem_read(slot, len(packet)) == packet, "queued death")
        ctrl = RC["E"] + 0x800
        require(
            rq(u, RC["E"] + 48) == ctrl and rq(u, RC["E"] + 72) == len(live),
            "effect length",
        )
        got = {}
        for i, byte in enumerate(u.mem_read(ctrl, 16)):
            if byte < 128:
                ptr = ctrl - 32 * (i + 1)
                eid = unpack("<I", u.mem_read(ptr, 4))[0]
                require(eid not in got, "duplicate")
                got[eid] = bytes(u.mem_read(ptr + 8, 21))
        require(got == expected, "stored deaths")

    def normal(self, case, mode):
        seq, removed, pending, server, phase, stage, prior = case
        actual = self.run(seq, server, phase, stage, prior, None, removed, pending)
        early = getattr(self.img, "early", False)
        wanted = order(case, early, mode)
        trace = [k for k in actual if k not in ("move", "queue")]
        require(trace == wanted, (self.img.tag, self.img.arch, case, trace, wanted))
        self.contents(seq, stage)
        require([self.vector(i) for i in (144, 72)] == self.kept, "final vectors")
        for k, r in RC.items():
            require(self.u.mem_read(r, 24) == q(1, 1, self.loan[k]), "restore handles")
        return Counter(actual)


def order(case, early, mode=""):
    require(mode in ("", "borrowed", "eager"), "mode")
    seq, removed, pending, server, phase, stage, _ = case
    selected = seq.replace("-", "")
    steps = [] if mode == "borrowed" and not removed else ["owner"]
    if early or OWNER in removed:
        steps.append("seen")
    steps.extend("get" + k for k in KEYS)
    if mode == "borrowed":
        steps.append("owner")
    steps.append("+S")
    if selected:
        steps.append("alloc")
    for ch in selected:
        steps.extend(("+L", "life"))
        if ch in "AN":
            steps.extend(("+P", "pos"))
            if ch == "A":
                steps.extend(
                    (
                        "tLoan",
                        "eLoan",
                        "tick",
                        "+E",
                        "id",
                        "+Q",
                        "staged" if stage else "main",
                        "-Q",
                        "-E",
                    )
                )
            steps.append("-P")
        steps.append("-L")
    if selected:
        steps.append("free")
    steps.append("-S")
    if OWNER in pending or (early and not pending):
        steps.append("left")
    empty = all(v == OWNER for v in pending)
    if empty or mode == "eager":
        steps.append("server")
        if server or mode == "eager":
            steps.append("phase")
            if empty and server and phase == 2:
                steps.append("fire")
    steps.extend("drop" + k for k in reversed(KEYS))
    return steps


def cases():
    # A = live and positioned, N = no position, x = dead, ? = absent life, - = other owner.
    vectors = ((), (0, 7), (OWNER, OWNER), (OWNER, 0, OWNER, 3, 3, 0xFFFFFFFF, OWNER))
    for host, phase, i in product((0, 1), range(8), range(4)):
        yield (
            "A-x?N",
            vectors[(phase + i) % 4],
            vectors[i],
            host,
            phase,
            i % 2,
            (phase % 2) * 2,
        )
    for seq, stage, prior in product(
        ("", "----", "x", "?", "N", "A", "A-AN", "AAAA"), (0, 1), (0, 2)
    ):
        yield (seq, vectors[3], vectors[2], 1, 2, stage, prior)


def fault_trace(i, mode=""):
    if i == 10:
        return ["fail"]
    trace = order(("A", (OWNER,), (OWNER,), True, 2, 0, 0), True, mode)
    label = [
        *("get" + k for k in KEYS),
        "getT",
        "alloc",
        "life",
        "tLoan",
        "eLoan",
        "",
        "id",
    ][i]
    return trace[: trace.index(label) + 1] + ["fail"]


def run_trials(p, mode=""):
    total = Counter()
    for case in cases():
        total.update(p.normal(case, mode))
        total["returns"] += 1
    for i in range(12):
        trace = p.run("A", fault=i)
        require(trace == fault_trace(i, mode), ("bad failure", p.img.tag, i, trace))
        if i == 11:
            p.contents("A", False, True)
    require(
        [total[k] for k in ("returns", "life", "pos", "main", "staged", "fire")]
        == [96, 300, 164, 46, 46, 34],
        "coverage",
    )
    require(total["owner"] == (176 if mode == "borrowed" else 96), "id reads")
    return total


def check_locations(p, expected):
    actual = [p.notes[i][2:] for i in range(12)]
    require(actual == expected, (p.img.tag, "diagnostic", actual, expected))


def address_set(p, k):
    return ",".join(hex(v) for v in sorted(p.events.get(k, ()))) or "-"


def measure(img, row):
    p = Removed(img, row)
    early = getattr(img, "early", False)
    total = run_trials(p)
    check_locations(p, pins(early) + [(87, 26)])
    moves = img.tag in ("m47", "m48", "m50") and (img.arm or img.tag == "m50")
    direct = img.tag not in ("w53b", "w54", "w56", "w57", "w60") and (
        img.tag != "m50" or img.arm
    )
    require(
        total["move"] == 92 * int(moves) and total["queue"] == 92 * int(direct),
        "call form",
    )
    calls = [p.refs[i] for i in range(5)]
    require(len(set(calls)) == 5, "module targets")
    return [
        img.tag,
        img.arch,
        *map(
            hex,
            (p.remove, p.fire, p.enqueue, p.counter, *calls, p.refs[LIFE], p.refs[POS]),
        ),
        *(address_set(p, k) for k in MARKS),
        *(hex(p.notes[i][0]) for i in range(12)),
        *(str(total[k]) for k in ("seen", "left", "queue", "move")),
    ]


MARKS = "owner seen +S life pos tLoan eLoan tick +E id +Q queue main staged free -S left server phase fire".split()


def scan():
    with ORIGINAL.open(encoding="ascii") as f:
        records = list(DictReader(f, delimiter="\t"))
    rows = {(r["build"], r["arch"]): r for r in records}
    require(len(rows) == len(records) == 41, "submission anchor set")
    header = [
        "build",
        "arch",
        "entry",
        "fire_target",
        "queue_target",
        "counter",
        *("lookup_" + k for k in KEYS),
        "life_target",
        "pos_target",
        *(k.replace("+", "take_").replace("-", "release_") for k in MARKS),
        *("failure_" + str(i) for i in range(12)),
        "removed_writes",
        "pending_writes",
        "queue_calls",
        "moves",
    ]
    lines = ["\t".join(header)]
    for img in all_images():
        fields = measure(img, rows.pop((img.tag, img.arch)))
        require(len(fields) == len(header), "field count")
        lines.append("\t".join(fields))
    require(not rows, "missing callback")
    return "\n".join(lines) + "\n"


def all_images():
    yield from images(apple_atomics=True)
    yield loaded(AND)


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--check", required=True, action="store_true")
    cli.parse_args()
    require(TABLE.read_text(encoding="ascii") == scan(), "removed_history.tsv differs")
    print("41 images, each with 96 returns, 92 deaths and 12 stops before panic.")
