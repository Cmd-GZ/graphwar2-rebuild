"""Trace desktop game effects in Unicorn, from the dispatcher to a seeded map and queue."""

from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from struct import pack, unpack

import capstone as cs
from desktop_history_vm import (
    BASE,
    EVENT,
    HIGH,
    LOOKUP,
    MANAGER,
    MASK,
    WEAK,
    images,
    registers,
    mac_copies,
    target,
)
from itch_reference import require
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm
from unicorn import x86_const as x

QUEUE = BASE + 0x400
CONTROL = BASE + 0x1000
RING, BUFFER = BASE + 0x2000, BASE + 0x3000
SP = BASE + 0x1F000
END = BASE + 0x1F880
FORMAT = {44: "ddIIB", 56: "IB", 13: "II"}
STRIDE = {44: 32, 56: 8, 13: 8}
BEFORE = {
    44: (0.75, -1.5, 0x8271AC55, 0x74661389, 1),
    56: (0xDB752811, 1),
    13: (0x191A1111, 0x77110010),
}
AFTER = {
    44: (2.0, -6.0, 0x1732BEE1, 0x6E211245, 2),
    56: (0xCD133245, 2),
    13: (0x12451275, 0x3DF62732),
}


def q(*vals):
    return pack("<" + "Q" * len(vals), *vals)


REPLACEMENT = {
    13: (BEFORE[13][0], AFTER[13][1]),
    44: (-0.0, unpack("<d", q(0x4038FF82FDC84013))[0], BEFORE[44][2], *AFTER[44][3:]),
    56: (BEFORE[56][0], AFTER[56][1]),
}


def event(t, words):
    return pack("<Q" + FORMAT[t], HIGH + t, *words[t])


class Trial:
    """Reuse the original dispatcher. Replace only module lookup and imported slot copies."""

    caller = 0
    locations = None
    first_key = ()
    replace = False

    def __init__(self, img):
        self.img = img
        self.u = img.vm
        self.pc, self.sp, self.ret, self.args = registers(img)
        self.md = (
            cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
            if img.arm
            else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        )
        self.md.detail = True
        self.ops = {}
        self.add = None
        self.copies = mac_copies(img)
        self.u.mem_map(BASE, 0x20000)
        self.handles = [
            self.u.hook_add(UC_HOOK_CODE, self.step),
            self.u.hook_add(
                UC_HOOK_MEM_READ, self.read_queue, begin=QUEUE + 16, end=QUEUE + 23
            ),
            self.u.hook_add(UC_HOOK_MEM_READ, self.read, begin=EVENT, end=EVENT + 71),
            self.u.hook_add(
                UC_HOOK_MEM_WRITE, self.write, begin=MANAGER, end=BUFFER + 288
            ),
        ]

    def swap(self, stage):
        if self.stage == stage:
            require(not self.changed, stage)
            self.changed = True
            self.u.mem_write(EVENT + 8, event(self.t, AFTER)[8:])

    def step(self, u, pc, n, _):
        if pc == self.add:
            self.visits += 1
        if self.after_jump:
            self.after_jump = False
            self.case = pc
            self.swap("entry")
        if self.stage == "between" and not self.changed and self.reads:
            stop = 32 if self.id_first else 16
            if self.reads[-1][0] == stop and self.reads[-1][2] != pc:
                self.swap("between")
        if pc not in self.ops:
            self.ops[pc] = next(self.md.disasm(bytes(u.mem_read(pc, n)), pc))
        ins = self.ops[pc]
        if (
            ins.mnemonic in ("br", "jmp")
            and ins.operands[0].type == cs.CS_OP_REG
            and not self.case
        ):
            self.after_jump = True
        if ins.mnemonic not in ("call", "bl"):
            return
        dst = target(u, ins)
        a, b, c = map(u.reg_read, self.args)
        if not self.lookup:
            self.before = len(self.reads)
            self.lookup = (pc, dst)
            require(a == WEAK and dst, ("lookup", a, pc))
            if self.img.names:
                require(dst in self.img.names[LOOKUP], ("role", self.img.tag, dst))
            self.swap("lookup")
            u.reg_write(self.ret, MANAGER)
            u.reg_write(self.pc, pc + n)
            return
        if self.queued_read and self.busy:
            path, length, line, col = unpack("<QQII", u.mem_read(a, 24))
            require(length == LOC[self.t][0], "file length")
            if self.img.tag.startswith("m") and path >> 48 == 0x30:
                # Seven Mach-O slices store this prefix on a local file reference.
                path -= 0x30000000000000
            require(
                u.mem_read(path, length)
                == f"src/{NAMES[self.t][0]}.rs".encode("ascii"),
                "file",
            )
            self.panic = pc, dst, a, length, line, col
            u.emu_stop()
            return

        if a == MANAGER + 24:
            require(dst and not self.owner and not self.queue, ("repeat", pc))
            self.owner = (pc, dst)
            if self.t == 44:
                require(pack("<I", b & 0xFFFFFFFF) == self.expect[24:28], "id")
                if self.img.win and not SP - 1024 <= c < SP:
                    self.abi = "xmm"
                    require(
                        q(
                            *(
                                u.reg_read(i) & MASK
                                for i in (x.UC_X86_REG_XMM2, x.UC_X86_REG_XMM3)
                            )
                        )
                        == self.coord,
                        "coords",
                    )
                    if self.stage == "argument":
                        self.changed = True
                        for i, v in zip(
                            (x.UC_X86_REG_XMM2, x.UC_X86_REG_XMM3),
                            unpack("<QQ", self.repl),
                            strict=True,
                        ):
                            u.reg_write(i, v)
                else:
                    require(
                        SP - 1024 <= c < SP and u.mem_read(c, 16) == self.coord,
                        ("argument", hex(c)),
                    )
                    self.abi = "stack"
                    if self.stage == "argument":
                        self.changed = True
                        u.mem_write(c, self.repl)
        elif a == QUEUE + 24:
            require(
                not self.queue and u.mem_read(b, len(self.expect)) == self.expect,
                ("queue", hex(b)),
            )
            self.queue = (pc, dst)
        if dst in self.copies:
            require(
                not self.copied
                and c == 72
                and a in (RING, BUFFER)
                and SP - 4096 <= b < SP,
                ("memcpy", a, b, c),
            )
            self.writes.append((a, c, 0, pc))
            self.copied = (pc, self.copies[dst])
            u.mem_write(a, bytes(u.mem_read(b, c)))
            u.reg_write(self.ret, a)
            u.reg_write(self.pc, pc + n)

    def read_queue(self, u, op, p, n, value, _):
        require(p == QUEUE + 16 and n == 8, ("borrow", p, n))
        if not self.queued_read:
            self.at_read = len(self.writes)
        self.queued_read = True

    def read(self, u, op, p, n, value, _):
        self.reads.append((p - EVENT, n, u.reg_read(self.pc)))

    def write(self, u, op, p, n, value, _):
        self.writes.append((p, n, value, u.reg_read(self.pc)))

    def dispatch(self):
        u = self.u
        u.mem_write(SP - 8, q(END))
        u.reg_write(self.sp, SP if self.img.arm else SP - 8)
        if self.img.arm:
            u.reg_write(arm.UC_ARM64_REG_LR, END)
        for reg, v in zip(self.args, (EVENT, self.caller, WEAK), strict=True):
            u.reg_write(reg, v)
        u.emu_start(self.img.entry, END, count=12000)

    def payload_fields(self, t):
        if t == 44:
            require(self.id_first == (self.abi == "stack"), "manager ABI")
        return fields(t, t == 44 and self.id_first)

    def run(self, t, stage=None, staged=False, busy=False, *, replace=False):
        if replace:
            require(stage is None, "ambiguous payload")
            # Keep the populated map made by this same image, then drain the test queue.
            self.run(t)
            self.seed = bytes(self.u.mem_read(MANAGER + 48, 48))
            self.old = bytes(self.u.mem_read(CONTROL - 512, 544))
        self.replace = replace
        self.stage = stage
        self.visits = 0
        self.changed = False
        self.queued_read = False
        self.t = t
        self.busy = busy

        self.abi = "-"
        self.panic = self.owner = self.queue = self.copied = None
        self.lookup = None
        self.case = None
        self.after_jump = False
        self.reads = []

        self.writes = []
        u = self.u
        raw = initial = event(t, REPLACEMENT if replace else BEFORE)
        other = event(t, AFTER)
        # Build the payload expected after a single substitution at a selected boundary.
        if stage == "entry":
            raw = other
        if stage == "between":
            require(t == 44, "coordinate cut")
            raw = other[:24] + raw[24:] if self.id_first else raw[:24] + other[24:]
        self.repl = pack("<dd", 11.0, -23.0)
        self.coord = raw[8:24]
        if stage == "argument":
            raw = raw[:8] + self.repl + raw[24:]
        self.expect = raw
        u.mem_write(EVENT, initial.ljust(72, b"\xfc"))
        # Rebuild the Rc headers and both queue destinations for each dispatch.
        u.mem_write(
            MANAGER, q(2, 5, 0, MANAGER, QUEUE, WEAK, CONTROL, 15, 14, 0, 14, 38)
        )
        if replace:
            u.mem_write(MANAGER + 48, self.seed)
        else:
            u.mem_write(CONTROL - 512, b"\xaa" * 512 + b"\xff" * 32)
        u.mem_write(QUEUE, q(3, 1, int(busy), 4, RING, 0, 0, 4, BUFFER, 0, int(staged)))
        for b in (RING, BUFFER):
            u.mem_write(b, b"\x88" * 288)
        self.dispatch()

        require(self.case and self.lookup and self.queued_read, "incomplete")
        require(
            self.changed == (stage in ("lookup", "entry", "between", "argument")),
            "swap",
        )
        require(self.before == len(self.reads), "late input access")
        if t == 44 and stage is None and not busy:
            self.id_first = self.reads[1][0] == 24
        require(
            [x[:2] for x in self.reads] == self.payload_fields(t),
            ("fields", self.reads),
        )
        if self.img.names is not None:
            for site, name in ((self.owner, NAMES[t]), (self.queue, NAMES[0])):
                if site:
                    require(site[1] in self.img.names[name], (name, site))
        if self.add is None:
            require(t == 13 and self.queue and self.queue[1], "PlayerInfo control")
            self.add = self.queue[1]
        else:
            require(
                self.visits == int(bool(self.queue))
                and (not self.queue or self.add == self.queue[1]),
                "queue visits",
            )
        if replace:
            self.check_replacement(raw)
        else:
            self.check_map(raw, not busy or t != 56)
        if busy:
            require(
                [
                    (p - MANAGER, v & MASK)
                    for p, n, v, _ in self.writes
                    if p in (MANAGER + 16, MANAGER + 72, QUEUE + 16)
                ]
                == ([(16, MASK)] + ([(72, 1)] if not replace and t != 56 else [])),
                "manager and map before failure",
            )
            require(
                not any(
                    RING <= p < BUFFER + 288 or QUEUE <= p < QUEUE + 88
                    for p, n, v, _ in self.writes
                ),
                "write before queue available",
            )
            require(
                self.panic
                and self.panic[1]
                and self.panic[3:] == (self.locations or LOC)[t],
                ("location", self.panic),
            )
            require(u.mem_read(MANAGER, 24) == q(2, 5, MASK), "held manager")
            require(
                u.mem_read(QUEUE, 88)
                == q(3, 1, 1, 4, RING, 0, 0, 4, BUFFER, 0, int(staged)),
                "busy",
            )
            require(
                u.mem_read(RING, 288) == u.mem_read(BUFFER, 288) == b"\x88" * 288,
                "dirty slots",
            )
            return self.panic[:2]
        require(not self.panic and u.reg_read(self.pc) == END, "return")
        require(u.mem_read(MANAGER, 24) == q(1, 5, 0), "manager released")
        require(
            u.mem_read(QUEUE, 88)
            == q(
                3,
                1,
                0,
                4,
                RING,
                0,
                int(not staged),
                4,
                BUFFER,
                int(staged),
                int(staged),
            ),
            "queue",
        )
        active, idle = (BUFFER, RING) if staged else (RING, BUFFER)
        require(u.mem_read(active, len(raw)) == raw, "queued payload")
        require(
            u.mem_read(idle, 288) == b"\x88" * 288
            and u.mem_read(active + 72, 216) == b"\x88" * 216,
            "other slots",
        )
        return self.order(staged, active)

    def check_map(self, raw, filled):
        u = self.u
        t = self.t
        ids = [j for j, h in enumerate(u.mem_read(CONTROL, 16)) if h < 128]
        require(
            len(ids) == int(filled) and u.mem_read(MANAGER + 72, 8) == q(int(filled)),
            "map length",
        )
        if filled:
            self.bucket = p = CONTROL - (ids[0] + 1) * STRIDE[t]
            check_insert(self.writes, t, p, busy=self.busy)
            if t == 44:
                require(
                    u.mem_read(p, 4) == raw[24:28]
                    and u.mem_read(p + 8, 21) == raw[8:24] + raw[28:],
                    "effect tuple",
                )
            else:
                require(u.mem_read(p, len(raw) - 8) == raw[8:], "entry")
        else:
            require(
                u.mem_read(CONTROL - 512, 544) == b"\xaa" * 512 + b"\xff" * 32,
                "unexpected insertion",
            )

    def value_offset(self):
        if not self.replace:
            return 0
        return 8 if self.t == 44 else 4

    def check_replacement(self, raw):
        require(self.u.mem_read(MANAGER + 48, 48) == self.seed, "changed table")
        check_overwrite(self.writes, self.t, self.bucket, self.busy, self.at_read)
        expect = bytearray(self.old)
        if self.t != 56 or not self.busy:
            pos = self.bucket - (CONTROL - 512)
            if self.t == 44:
                expect[pos + 8 : pos + 29] = raw[8:24] + raw[28:]
                # Padding after the discriminant may be overwritten by a wide store.
                expect[pos + 29 : pos + 32] = self.u.mem_read(self.bucket + 29, 3)
            else:
                value = raw[12:]
                expect[pos + 4 : pos + 4 + len(value)] = value
        require(
            self.u.mem_read(CONTROL - 512, 544) == expect,
            "old/new value or adjacent bucket",
        )

    def order(self, staged, slot):
        length = QUEUE + (72 if staged else 48)
        markers = {
            MANAGER + 16: "M",
            MANAGER + 72: "L",
            QUEUE + 16: "Q",
            length: "n",
            self.bucket + self.value_offset(): "I",
        }
        seq = []
        seen = set()
        sites = {}
        for a, n, v, pc in self.writes:
            if a in markers:
                k = markers[a]
                if k in ("M", "Q"):
                    require((v & MASK) == (0 if k in sites else MASK), "borrow")
                sites[k] = pc
                seq.append(k)
            elif slot <= a < slot + 72:
                if not seen:
                    sites["s"] = pc
                    seq.append("s")
                span = set(range(a - slot, a - slot + n))
                require(seen.isdisjoint(span), "duplicate slot write")
                seen.update(span)
                if len(seen) == 72:
                    seq.append("e")
        require(seen == set(range(72)), "slot coverage")
        first = check_writes(
            self.t,
            staged,
            "".join(seq),
            edit="I" if self.replace else ("IL" if self.t in self.first_key else "LI"),
        )
        return sites["I"], sites["s"], sites["n"], "length" if first else "slot"

    def close(self):
        for h in self.handles:
            self.u.hook_del(h)


NAMES = {
    0: ("graphwar_event_queue", "GraphwarEventQueue", "add_event"),
    13: ("graphwar_player_manager", "GraphwarPlayerManager", "add_player"),
    44: ("graphwar_effect_manager", "GraphwarEffectManager", "add_effect"),
    56: (
        "graphwar_entity_effect_manager",
        "GraphwarEntityEffectManager",
        "set_entity_effect",
    ),
}
LOC = {13: (30, 66, 26), 44: (30, 87, 26), 56: (37, 57, 26)}


def fields(t, id_first):
    if t == 44:
        coords = [(8, 8), (16, 8)]
        meta = [(24, 4), (28, 4), (32, 1)]
        return [(0, 8)] + (meta + coords if id_first else coords + meta)
    return [(0, 8), (8, 4), (12, 4 if t == 13 else 1)]


def check_insert(writes, tag, bucket, *, busy):
    # Require the entire live tuple on the intended side of the queue borrow.
    wanted = (
        (set(range(4)) | set(range(8, 29)))
        if tag == 44
        else set(range(5 if tag == 56 else 8))
    )
    covered = set()
    phase = 0
    for a, n, _, _ in writes:
        if a == QUEUE + 16:
            phase += 1
        elif CONTROL - 512 <= a < CONTROL:
            require(
                phase == (2 if tag == 56 else 0)
                and bucket <= a
                and a + n <= bucket + STRIDE[tag],
                "insertion across queue boundary",
            )
            covered.update(range(a - bucket, a - bucket + n))
    require(phase == (0 if busy else 2) and wanted <= covered, "incomplete map entry")


def check_overwrite(writes, t, p, busy, at_read):
    # Check all stores, including unchanged bytes. Map header/key changes are forbidden.
    expected = {
        13: [(4, 4)],
        44: [(8, 8), (16, 8), (24, 8)],
        56: [] if busy else [(4, 1)],
    }[t]
    seen = []
    phase = 0
    for i, (a, n, v, pc) in enumerate(writes):
        if a == QUEUE + 16:
            phase += 1
        elif MANAGER + 48 <= a < MANAGER + 96 or CONTROL - 512 <= a < CONTROL + 32:
            require(
                (i < at_read and phase == 0)
                if t != 56
                else (i > at_read and phase == 2),
                "overwrite across queue boundary",
            )
            seen.append((a - p, n))
    require(
        phase == (0 if busy else 2)
        and (
            seen == expected
            or (t == 44 and seen == [(8, 8), (16, 8), (24, 4), (28, 1)])
        ),
        ("overwrite stores", t, seen),
    )


def check_writes(t, staged, sequence, *, edit="LI"):
    # Capital letters describe manager/queue borrow changes and map writes.
    # s..e is a full queue slot. An imported memory move counts as one copy.
    first = "nse" in sequence
    slot = "QnseQ" if first else "QsenQ"
    wanted = "M" + (slot + edit if t == 56 else edit + slot) + "M"
    require(
        sequence == wanted and not (first and staged), ("write sequence", t, sequence)
    )
    return first


TABLE = Path(__file__).resolve().parents[1] / "fixtures" / "desktop_effect_history.tsv"


def signature(t):
    return t.case, tuple(t.reads), t.lookup, t.owner, t.abi, t.queue


def route(t, tag):
    regular = t.run(tag)
    path = signature(t)
    move = t.copied
    staged = t.run(tag, staged=True)
    require(signature(t) == path and regular[0] == staged[0], "staged path")
    buffered_move = t.copied
    require((regular[-1] == "slot") == t.img.early, "ring order")
    require(staged[-1] == "slot", "buffer order")
    cuts = ["entry", "lookup"]
    if tag == 44:
        cuts.append("between")
        if t.owner:
            cuts.append("argument")
    for cut in cuts:
        require(
            t.run(tag, cut) == regular and signature(t) == path and t.copied == move,
            ("input change", cut),
        )
    failure = t.run(tag, busy=True)
    require(
        signature(t)[:-1] == path[:-1] and not t.queue and not t.copied, "conflict path"
    )
    return path, regular, staged, move, buffered_move, failure


def lines():
    count = Counter()
    yield "build\tarch\tentry\tevent\tcase\treads_offset_pc\tget_call_target\tmanager_call_target\tcoordinate_abi\tqueue_call_target\tinsert\tring_copy\tring_len\tring_first\tbuffer_copy\tbuffer_len\tring_import\tbuffer_import\tbusy_call_target"
    for img in images():
        t = Trial(img)
        cases = set()
        failures = set()

        def addr(pc):
            return f"{pc - img.base:x}"

        def fmt(pair):
            return "/".join(addr(p) for p in pair) if pair else "-"

        def imported(move):
            return addr(move[0]) + "/" + move[1] if move else "-"

        try:
            for tag in (13, 44, 56):
                path, r, s, move, staged_move, fail = route(t, tag)
                case, reads, get, owner, abi, queue = path
                cases.add(case)
                failures.add(fail[1])
                count[tag, "manager"] += int(bool(owner))
                count[tag, "queue"] += int(bool(queue))
                count[tag, "ring_move"] += int(bool(move))
                count[tag, "staged_move"] += int(bool(staged_move))
                if tag == 44:
                    count["position", abi] += 1
                yield "\t".join(
                    [
                        img.tag,
                        img.arch,
                        addr(img.entry),
                        str(tag),
                        addr(case),
                        "/".join(f"{off}@{addr(pc)}" for off, _, pc in reads),
                        fmt(get),
                        fmt(owner),
                        abi,
                        fmt(queue),
                        addr(r[0]),
                        addr(r[1]),
                        addr(r[2]),
                        r[3],
                        addr(s[1]),
                        addr(s[2]),
                        imported(move),
                        imported(staged_move),
                        fmt(fail),
                    ]
                )
            require(len(cases) == 3 and len(failures) == 1, img.tag)
        finally:
            t.close()
    expected = {
        ("position", "-"): 24,
        ("position", "xmm"): 3,
        ("position", "stack"): 13,
    }
    for tag, manager, queue in [(13, 8, 40), (44, 16, 34), (56, 10, 38)]:
        expected[tag, "manager"] = manager
        expected[tag, "queue"] = queue
        expected[tag, "ring_move"] = 4
        expected[tag, "staged_move"] = 4
    require(count == expected, count)


def main():
    p = ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", required=True, action="store_true")
    p.parse_args()
    if not __debug__:
        p.error("run without -O")
    require(
        "\n".join(lines()) + "\n" == TABLE.read_text(encoding="ascii"),
        "effect handoffs differ",
    )
    print(
        "40 desktop slices, 120 routes, 240 initial queue entries, 296 substitutions, 120 conflicts"
    )


if __name__ == "__main__":
    main()
