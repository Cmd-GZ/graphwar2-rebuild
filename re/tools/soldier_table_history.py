"""Exercise soldier-table broadcasts and cascade removals in archived builds.

The retain and queue bodies run in the guest. The input tables supply a
physical iteration order, not random hashes. No point lookup uses them.
"""

from argparse import ArgumentParser
from csv import DictReader
from hashlib import sha256
from pathlib import Path
from struct import pack
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ

from desktop_history_vm import (
    BASE,
    EVENT,
    HIGH,
    MASK,
    Image,
    images,
    local_image,
    source_groups,
)
from itch_reference import require
from opening_history import AND, body, extents
from pending_state_history import ADD, END, SP, G, q, rq, check_platform, check_producer
from pending_fire_history import lookup
from queue_publication import disassembler
from removed_history import SoldierTrace, RC
from ending_player import PROFILES

SRC = b"src/graphwar_soldier_manager.rs"
OWNER = ("graphwar_soldier_manager", "GraphwarSoldierManager")
SEND = OWNER + ("send_all_info_events",)
REMOVE = OWNER + ("handle_entity_removed_event",)
QUEUE = RC["Q"]
CTRL = BASE + 0xD000
FIFO = (BASE + 0x8000, BASE + 0xA000)
TABLE = Path(__file__).resolve().parents[1] / "fixtures/soldier_table.tsv"
UNIT = 0x80000009
LAST = 2**32 - 1


def load(path):
    return local_image(path, path == AND, owners=(OWNER, ADD[:2]))


def from_registration(img, sizes, owner=OWNER):
    # Late macOS builds inline these handlers into the two FnMut callbacks.
    new = lookup(img, owner + ("new",))
    register = lookup(
        img, ("graphwar_event_handler", "GraphwarEventHandler", "subscribe_to_event")
    )
    md = disassembler(img)
    result = []
    args = {}
    for op in md.disasm(img.vm.mem_read(new, sizes[new]), new):
        v = op.operands
        if img.arm:
            if op.mnemonic in ("adr", "adrp"):
                args[op.reg_name(v[0].reg)] = v[1].imm
            if (
                op.mnemonic == "add"
                and op.reg_name(v[0].reg) in ("x1", "x4")
                and op.reg_name(v[1].reg) in args
            ):
                args[op.reg_name(v[0].reg)] = args[op.reg_name(v[1].reg)] + v[2].imm
            if op.mnemonic != "bl" or v[0].imm != register:
                continue
            text, table = args["x1"], args["x4"]
        else:
            if op.mnemonic == "lea" and "rip" in op.op_str:
                args[op.reg_name(v[0].reg)] = op.address + op.size + op.disp
            if op.mnemonic != "call" or v[0].imm != register:
                continue
            text, table = args["rsi"], args["r8"]
        entry = rq(img.vm, table + 32)
        require(entry in sizes and img.vm.mem_read(table + 8, 16) == q(8, 8), "FnMut")
        result.append((bytes(img.vm.mem_read(text, 20)), entry))
        args.clear()
    require(
        [s for s, _ in result] == [b"new_connection_event", b"entity_removed_event"],
        "registration order",
    )
    return tuple(p for _, p in result)


def roots(img, sizes):
    late_apple = False
    if isinstance(img, Image) and img.tag.startswith("l"):
        shift = int(img.tag == "l45")
        gates = source_groups(
            img.tag,
            SRC,
            {
                "send": [(87 + shift, 30)],
                "remove": [(105 + shift, 18)],
                "retain": [(99 + shift, 42)],
            },
        )
        send = gates["send"]
        other = lookup(img, REMOVE) if img.names else gates["remove"]
        if img.names:
            require(send == lookup(img, SEND), "Linux sender")
        calls = body(img, other, sizes[other])[0]
        require(calls[0][1] == gates["retain"], "Linux retain")
        if img.early:
            require(calls[1][1] == gates["remove"], "early panic shim")
    elif isinstance(img, Image) and img.tag.startswith("m") and int(img.tag[1:3]) >= 56:
        require(SEND not in img.names and REMOVE not in img.names, "inlined handlers")
        send, other = from_registration(img, sizes)
        late_apple = True
    else:
        send, other = lookup(img, SEND), lookup(img, REMOVE)
    require(send != other and send in sizes and other in sizes, "soldier handlers")
    if img.names:
        add = lookup(img, ADD)
    else:
        with TABLE.with_name("queue_publication.tsv").open(encoding="ascii") as f:
            [add] = [
                int(r["add"], 16)
                for r in DictReader(f, delimiter="\t")
                if (r["build"], r["arch"]) == (img.tag, img.arch)
            ]
    return send, other, add, late_apple


def ptr(i):
    return CTRL - (i + 1) * 8


def packet(tag, key, owner=0):
    return q(HIGH + tag) + pack("<II", key, owner)[: 8 if tag == 15 else 4]


MIX = {1: (LAST, UNIT), 14: (89, 23), 16: (UNIT, 0), 48: (0, UNIT), 63: (3, UNIT)}
PREFIX = {2: (UNIT, 1), 5: (6, 2), 49: (8, UNIT), 50: (9, UNIT)}
DENSE = {j: (70 - j, UNIT if j % 2 == 0 else j) for j in range(12, 37)}
SELF = {15: (UNIT, UNIT)}
MANY = {3: (71, UNIT), 7: (UNIT, UNIT), 30: (91, UNIT), 63: (3, 1)}
KEY = {2: (UNIT, 11)}
ABSENT = {51: (5, 7)}


def cases():
    for send in (False, True):
        for rows in ({}, SELF, MIX, DENSE, MANY, KEY, ABSENT, PREFIX):
            yield send, rows, UNIT, 0, False, False
        for loan in (1, MASK):
            for rows in ({}, SELF, PREFIX, KEY, ABSENT):
                yield send, rows, UNIT, loan, False, False
        yield send, MANY, UNIT, 0, True, False
        for key in (0, LAST):
            yield send, {4: (key, key), 11: (33, key)}, key, 0, False, False
    for span in (7, 8, 15, 16):
        for start in (17, 60):
            run = {
                (start + j) % 64: (100 + j, UNIT if j == 3 else 12) for j in range(span)
            }
            yield False, run, UNIT, 0, False, False
    yield False, MIX, UNIT, 0, False, True


def erase_codes(rows, removed, width):
    # The vacancy must not end a probe through a fully occupied group.
    require(width in (8, 16), "group width")
    active = set(rows)
    for j in removed:
        require(j in active, "erase once")
        span = 1
        for direction in (-1, 1):
            for distance in range(1, width):
                if (j + distance * direction) % 64 not in active:
                    break
                span += 1
        if span < width:
            active.remove(j)
            yield j, 255
        else:
            yield j, 128


class Trace(SoldierTrace):
    """Run the registered callback or its named body with a real event queue."""

    def __init__(self, img, path=AND):
        super().__init__(img)
        self.sizes = extents(img, path)
        self.sender, self.handler, self.add, self.closure = roots(img, self.sizes)
        self.u.hook_add(UC_HOOK_CODE, self.step)
        self.u.hook_add(UC_HOOK_MEM_READ, self.read, begin=BASE, end=CTRL + 79)
        self.u.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=BASE, end=CTRL + 79)
        self.pins = {}

    def read(self, u, t, p, n, v, _):
        if p in (EVENT, EVENT + 8):
            require(
                n == (8 if p == EVENT else 4) and not self.send, ("event field", p, n)
            )
            self.mark("tag" if p == EVENT else "id")
        elif p == G + 48 and not self.send and "size" not in self.trace:
            require(n == 8, "table length")
            self.mark("size")
        elif ptr(63) <= p < CTRL:
            j = (CTRL - 1 - p) // 8
            require(j in self.rows, "empty bucket")
            k = {(0, 8): "row", (0, 4): "key", (4, 4): "owner"}[p - ptr(j), n]
            self.visits.append(j)
            self.mark(k)
        elif p == QUEUE + 16 and not self.loan:
            require(n == 8, "queue guard")
            self.mark("check")
        elif p == G + 8:
            require(n == 8, "queue handle")
            self.mark("get")

    def mod(self, u, t, p, n, v, k):
        if self.reset:
            return
        require(k == "Q" and p == QUEUE + 16 and n == 8, "RefCell guard")
        v &= MASK
        if not self.loan:
            require(rq(u, p) == 0 and v == MASK, "borrow")
            self.mark("+")
        else:
            require(
                (rq(u, p), v) == ((MASK - 1, MASK) if self.extra else (MASK, 0)),
                "release",
            )
            self.mark("-")
        self.loan = not self.loan

    def write(self, u, t, p, n, v, _):
        if self.reset:
            return
        if CTRL <= p < CTRL + 80:
            require(n == 1 and v & 255 in (128, 255), "control")
            if self.mirror is not None:
                require((p, v & 255) == self.mirror, "replicated control")
                self.mirror = None
                return
            j = p - CTRL
            require(j in self.rows, "deleted slot")
            self.erased.append((j, v & 255))
            self.mirror = (p + 64 if j < (8 if self.img.arm else 16) else p, v & 255)
            self.mark("erase")
        elif p == G + 48:
            require(n == 8 and v == len(self.rows) - len(self.erased), "count")
            self.mark("count")
        elif p in (QUEUE + 48, QUEUE + 72):
            require(
                p == QUEUE + (72 if self.stage else 48)
                and n == 8
                and v == len(self.calls)
                and self.loan,
                "push",
            )
            self.mark("length")
            if v == 1 and self.inject:
                u.mem_write(QUEUE + 16, q(MASK - 1))
                self.extra = True

    def step(self, u, p, n, _):
        dst = self.called(p, n)
        if dst is None:
            return
        x, y, z = (u.reg_read(r) for r in self.args)
        if dst == self.add:
            require(self.loan and x == QUEUE + 24, "queue receiver")
            self.calls.append(bytes(u.mem_read(y, 16 if self.send else 12)))
            self.mark("emit")
        elif dst in self.copies:
            require(
                self.copies[dst] in ("_memmove", "_memcpy")
                and z == 72
                and FIFO[int(self.stage)] <= x < FIFO[int(self.stage)] + 72 * 64,
                "event copy",
            )
            u.mem_write(x, bytes(u.mem_read(y, z)))
            u.reg_write(self.ret, x)
            u.reg_write(self.pc, p + n)
        elif self.fault:
            self.stop_at_panic(p, dst, SRC, x, y, z)
            if self.fault in self.notes:
                note = self.notes[self.fault]
                require(self.pins.setdefault(self.fault, note) == note, "failure site")

    def trial(self, stage, send, rows, key, busy, inject, wrong):
        self.stage, self.send, self.rows, self.inject = stage, send, rows, inject
        self.reset = True
        self.loan = self.extra = False
        self.calls = []
        self.trace = []
        self.erased = []
        self.mirror = None
        self.visits = []
        self.fault = (
            "bad"
            if wrong
            else ("send" if send else "remove")
            if busy or inject
            else None
        )
        self.notes.clear()
        u = self.u
        u.mem_write(BASE, bytes(0x10000))
        u.mem_write(G - 24, q(1, 4, 0 if self.closure else MASK, G - 24, QUEUE, MASK))
        u.mem_write(
            QUEUE, q(2, 1, busy, 64, FIFO[0], 63, 0, 64, FIFO[1], 0, int(stage))
        )
        u.mem_write(EVENT, packet(5 if send or wrong else 14, key))
        ctrl = bytearray([255] * 64)
        for j, (soldier, owner) in rows.items():
            ctrl[j] = (3 * j + 1) % 128
            u.mem_write(ptr(j), pack("<II", soldier, owner))
        width = 8 if self.img.arm else 16
        u.mem_write(CTRL, bytes(ctrl + ctrl[:width]))
        u.mem_write(G + 24, q(CTRL, 63, 56 - len(rows), len(rows), 11, 22))
        self.reset = False
        entry = self.sender if send else self.handler
        self.invoke(entry)
        active = FIFO[int(stage)]
        entries = []
        for i in range(len(self.calls)):
            pos = i if stage else (i + 63) % 64
            entries.append(bytes(u.mem_read(active + 72 * pos, 16 if send else 12)))
        require(self.mirror is None and entries == self.calls, "ring packets")
        for is_stage, p in enumerate((QUEUE + 48, QUEUE + 72)):
            require(
                rq(u, p) == (len(entries) if is_stage == stage else 0), "selected queue"
            )
        require(
            not self.loan and rq(u, QUEUE + 16) == (MASK if inject else busy),
            "final guard",
        )
        if self.notes:
            require(self.fault in self.notes, "stop")
        else:
            require(u.reg_read(self.pc) == END and u.reg_read(self.sp) == SP, "return")
            if self.closure:
                require(bytes(u.mem_read(G - 24, 24)) == q(1, 4, 0), "closure loans")
        for j, v in self.erased:
            ctrl[j] = v
        require(
            u.mem_read(CTRL, 64 + width) == bytes(ctrl + ctrl[:width]), "control mirror"
        )
        require(
            self.erased == list(erase_codes(rows, [j for j, _ in self.erased], width)),
            (self.img.tag, "erase codes", self.erased),
        )
        new_growth = 56 - len(rows) + sum(v == 255 for _, v in self.erased)
        require(
            (rq(u, G + 40), rq(u, G + 48))
            == (new_growth, len(rows) - len(self.erased)),
            "table counts",
        )
        return (
            tuple(self.trace),
            tuple(self.visits),
            tuple(self.calls),
            tuple(j for j, _ in self.erased),
        )


def expected(
    send,
    rows,
    key,
    busy,
    inject,
    wrong,
    *,
    closure=False,
    defer=False,
    copy=False,
    skip=False,
):
    trace = []
    visits = []
    packets = []
    removed = []
    if not send:
        trace.append("tag")
        if closure or (not wrong and not defer):
            trace.append("id")
        if wrong:
            return ("bad", (tuple([*trace, "fail"]), (), (), ()))
        trace.append("size")
        if defer and rows:
            trace.append("id")
    each = send and closure
    if rows and not each:
        trace.append("get")
    stop = None
    for j, (soldier, owner) in sorted(rows.items()):
        if not send:
            trace.extend(("key", "owner"))
            visits.extend((j, j))
        if send or (owner == key and not (skip and soldier == key)):
            if each:
                trace.append("get")
            trace.append("check")
            if busy or (inject and packets):
                trace.append("fail")
                stop = "send" if send else "remove"
                break
            if send and copy:
                trace.append("row")
            trace.append("+")
            if send:
                if not copy:
                    trace.append("row")
                visits.append(j)
            packets.append(packet(15 if send else 14, soldier, owner))
            trace.extend(("emit", "length", "-"))
        if not send and key in (soldier, owner):
            trace.extend(("erase", "count"))
            removed.append(j)
    return stop, (tuple(trace), tuple(visits), tuple(packets), tuple(removed))


def exercise(t, mode):
    counts = [0, 0, 0, 0, 0, 0]
    entries = []
    full = []
    for stage in (False, True):
        for i, test in enumerate(cases()):
            actual = t.trial(stage, *test)
            reason, want = expected(
                *test,
                closure=t.closure,
                defer=mode in DEFER,
                copy=mode == "copy",
                skip=mode == "skip",
            )
            require(
                actual == want and set(t.notes) == ({reason} if reason else set()),
                (
                    t.img.tag,
                    t.img.arch,
                    i,
                    stage,
                    actual[0][:18],
                    want[0][:18],
                    t.notes,
                ),
            )
            counts[int(bool(reason))] += 1
            counts[2 + int(test[0])] += len(t.calls)
            for j, v in t.erased:
                counts[4 + int(v == 255)] += 1
            row = stage, i, reason, *actual[1:]
            entries.append(row)
            full.append((row, actual[0]))
    require(set(t.pins) == {"send", "remove", "bad"}, "missing stops")

    def digest(values):
        return sha256(repr(values).encode("ascii")).hexdigest()

    return (*counts, digest(entries), digest(full))


DEFER = {"baseline", "candidate", "lower", "borrow"}
ORIGINAL = {"a60", "m60", "w60", "l60"}
COLUMNS = (
    "build arch sender sender_bytes handler handler_bytes retain retain_bytes queue_add dispatch send_stop remove_stop tag_stop returns stops removed_packets info_packets deleted empty logical_sha256 trace_sha256"
).split()


def verify_sites(t, mode):
    if mode == "baseline":
        positions = [(117, 18), (133, 22), (128, 13)]
    else:
        delta = int(t.img.tag in {"l45", "w45", "m45"}) if mode == "original" else 10
        positions = [(87 + delta, 30), (99 + delta, 42), (105 + delta, 18)]
    pins = [t.pins[key] for key in ("send", "remove", "bad")]
    require([p[2:] for p in pins] == positions, (t.img.tag, "location", pins))
    return pins


def check_roots(t, pins, mode):
    sender, remove, other = pins

    def calls(pc):
        return body(t.img, pc, t.sizes[pc])[0]

    def queue_calls(pc, pin):
        v = calls(pc)
        require(
            sum(dst == t.add for _, dst in v) == 1 and pin[:2] in v,
            (t.img.tag, hex(pc), "queue and source"),
        )

    queue_calls(t.sender, sender)
    v = calls(t.handler)
    if mode in DEFER:
        require(other[:2] in v, "dispatch")
        if mode == "borrow":
            md = disassembler(t.img)
            ops = md.disasm(t.u.mem_read(t.handler, t.sizes[t.handler]), t.handler)
            [retain] = [op.operands[0].imm for op in ops if op.mnemonic == "b"]
            queue_calls(retain, remove)
            return retain
        queue_calls(t.handler, remove)
        return None
    retain = v[0][1]
    require(
        retain in t.sizes and retain not in (t.add, t.handler, t.sender),
        "retain target",
    )
    queue_calls(retain, remove)
    if isinstance(t.img, Image) and t.img.early:
        require(len(v) == 2 and other[:2] in calls(v[1][1]), (t.img.tag, "panic shim"))
    else:
        require(other[:2] in v, "bad event")
    return retain


def measure(img, path=AND, mode="original"):
    t = Trace(img, path)
    result = exercise(t, mode)
    pins = verify_sites(t, mode)
    target = check_roots(t, pins, mode)
    if mode != "skip":
        require(
            result[:6] == (72, 30, 70, 92, *((38, 46) if img.arm else (30, 54))),
            ("counts", img.tag, result[:6]),
        )
    else:
        require(result[:6] == (76, 26, 62, 92, 38, 52), "skip control")
    return (
        hex(t.sender),
        t.sizes[t.sender],
        hex(t.handler),
        t.sizes[t.handler],
        hex(target) if target else "-",
        t.sizes[target] if target else 0,
        hex(t.add),
        "closure" if t.closure else "method",
        *(hex(p[0]) for p in pins),
        *result,
    )


def history():
    yield load(AND)
    yield from images()


def table():
    rows = ["\t".join(COLUMNS)]
    keys = set()
    groups = {}
    for img in history():
        k = (img.tag, img.arch)
        require(k not in keys, "duplicate")
        keys.add(k)
        result = measure(img)
        name = result[7]
        pair = result[-2:]
        require(groups.setdefault(name, pair) == pair, (k, "projection"))
        line = (*k, *result)
        require(len(line) == len(COLUMNS), "table width")
        rows.append("\t".join(map(str, line)))
    require(
        len(keys) == 41
        and {tag for tag, arch in keys if tag.endswith("60")} == ORIGINAL,
        "inventory",
    )
    a, b = groups["method"], groups["closure"]
    require(a[0] == b[0] and a[1] != b[1], "closure effect")
    return "\n".join(rows) + "\n"


def variants(profile):
    require(profile in PROFILES, "platform")
    return ["baseline", "candidate", "units", "both"] + (
        ["lower", "operands", "by_value", "aliases", "borrow", "copy", "skip"]
        if profile == "arm96"
        else []
    )


def artifact(profile, folder, mode):
    return folder / (mode + (".dll" if profile == "win96" else ".so"))


def players(profile, folder):
    with TABLE.open(encoding="ascii") as f:
        [ref] = [r for r in DictReader(f, delimiter="\t") if r["build"] == "a60"]
    for mode in variants(profile):
        path = artifact(profile, folder, mode)
        img = load(path)
        check_producer(profile, path.read_bytes())
        check_platform(img, profile, path)
        result = measure(img, path, mode)
        require(
            (result[-2] == ref["logical_sha256"]) == (mode != "skip"),
            (mode, "packets and visits"),
        )
        require(
            (result[-1] == ref["trace_sha256"])
            == (mode not in DEFER | {"copy", "skip"}),
            (mode, "reads and writes"),
        )
        print(
            profile, mode, "lengths", result[1:6:2], "trials", result[11:17], flush=True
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
            table() == TABLE.read_text(encoding="ascii"), "soldier_table.tsv differs"
        )
        print("41 images, each with 72 returns, 30 expected stops and 162 events")
