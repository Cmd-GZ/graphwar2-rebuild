"""Check player ownership replay and removal on all the historical desktop libraries and Android."""

from soldier_table_history import (
    Trace as Rows,
    from_registration,
    artifact,
    ptr,
    erase_codes,
    TABLE as SOLDIERS,
)
from argparse import ArgumentParser
from csv import DictReader
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack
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
from removed_history import SoldierTrace, RC
from roster_history import hash_key
from unicorn import arm64_const as arm, x86_const as x
from ending_player import PROFILES

SRC = b"src/graphwar_player_manager.rs"
OWNER = ("graphwar_player_manager", "GraphwarPlayerManager")
SEND = OWNER + ("send_all_info_events",)
REMOVE = OWNER + ("handle_entity_removed_event",)
QUEUE = RC["Q"]
CTRL = BASE + 0xD000
FIFO = (BASE + 0x8000, BASE + 0xA000)
TABLE = Path(__file__).resolve().parents[1] / "fixtures/owner_table.tsv"
UNIT = 0x80000009
LAST = 2**32 - 1


def load(path):
    return local_image(path, path == AND, owners=(OWNER, ADD[:2]))


def roots(img, sizes):
    closure = False
    if isinstance(img, Image) and img.tag.startswith("l"):
        gates = {"send": [(91, 30)], "remove": [(120, 42)]}
        gates.setdefault("wrong" if img.early else "remove", []).append((124, 18))
        gates = source_groups(img.tag, SRC, gates)
        send, other = gates["send"], gates["remove"]
        if img.names:
            require(
                (send, other) == (lookup(img, SEND), lookup(img, REMOVE)),
                "Linux handlers",
            )
    elif isinstance(img, Image) and img.tag.startswith("m") and REMOVE not in img.names:
        require(SEND not in img.names, "inlined handlers")
        send, other = from_registration(img, sizes, OWNER)
        closure = True
    else:
        send, other = lookup(img, SEND), lookup(img, REMOVE)
    require(send != other and send in sizes and other in sizes, "player handlers")
    if img.names:
        add = lookup(img, ADD)
    else:
        with SOLDIERS.with_name("queue_publication.tsv").open(encoding="ascii") as f:
            [add] = [
                int(r["add"], 16)
                for r in DictReader(f, delimiter="\t")
                if (r["build"], r["arch"]) == (img.tag, img.arch)
            ]
    return send, other, add, closure


BUF = BASE + 0xB000


def u32(u, p):
    return int.from_bytes(u.mem_read(p, 4), "little")


def buckets(data):
    require(len(data) <= 56, "too many players")
    rows = {}
    for key, owner in data.items():
        i = hash_key(key) & 63
        while i in rows:
            i = (i + 1) & 63
        rows[i] = key, owner
    return dict(sorted(rows.items()))


class Trace(Rows):
    """Exercise the real table, collector and queue with a bounded vector allocator."""

    def __init__(self, img, path=AND, new=False):
        SoldierTrace.__init__(self, img)
        self.sizes = extents(img, path)
        self.sender, self.handler, self.add, self.closure = roots(img, self.sizes)
        sc, rc = [body(img, a, self.sizes[a])[0] for a in (self.sender, self.handler)]
        self.replay_at, enqueue = sc[0]
        require(enqueue == self.add, "send destination")
        [(self.disconnect_at, j)] = [
            (p, i) for i, (p, t) in enumerate(rc) if t == self.add
        ]
        short = j == 5 and rc[3][1] == rc[4][1]
        require(j in (2, 3) or short, ("inner calls", img.tag, j))
        self.hash_at, self.hasher = rc[0]
        self.erase = rc[1][1] if j != 2 else None
        self.collect_at, self.collect = rc[2 if short else j - 1]
        self.getter = (self.img.names or {}).get(
            OWNER + ("get_players_from_connection",), []
        )
        self.through_getter = self.collect in self.getter
        if isinstance(img, Image):
            require(self.through_getter == (img.tag == "w60"), "collector boundary")
        self.free = rc[3 if short else j + 1][1]
        require(
            len({self.add, self.free, self.collect, self.hasher}) == 4,
            "call identities",
        )
        self.fourth = (
            arm.UC_ARM64_REG_X3
            if img.arm
            else x.UC_X86_REG_R9
            if img.win
            else x.UC_X86_REG_RCX
        )
        self.none = (
            MASK
            if new
            or isinstance(img, Image)
            and img.tag.startswith("m")
            and not img.early
            else HIGH
        )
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
        elif ptr(63) <= p < CTRL and self.send:
            i = (CTRL - 1 - p) // 8
            require(i in self.rows, "empty bucket")
            self.visits.append((i, p - ptr(i), n))
            self.mark({(0, 8): "row", (0, 4): "key", (4, 4): "owner"}[p - ptr(i), n])
        elif p == QUEUE + 16 and not self.loan:
            require(n == 8, "queue guard")
            self.mark("check")
        elif p == G + 8:
            require(n == 8, "queue handle")
            self.mark("get")

    def packet(self, p):
        u = self.u
        if self.send:
            require(rq(u, p) == HIGH + 13, "PlayerInfo")
            return (13, u32(u, p + 8), u32(u, p + 12))
        require(
            (rq(u, p), rq(u, p + 8)) == (HIGH + 6, self.none),
            ("ConnectionRemoved", hex(rq(u, p)), hex(rq(u, p + 8))),
        )
        return 6, u32(u, p + 32)

    def step(self, u, p, n, _):
        if p == self.after:
            cap, buf, size = unpack("<QQQ", u.mem_read(self.out, 24))
            require(
                cap * 4 == self.heap and cap >= size and bool(cap) == bool(size),
                "result vector",
            )
            require(buf == (BUF if cap else 4), ("allocation", buf, cap))
            self.vector = [u32(u, buf + 4 * i) for i in range(size)]
            require(
                self.vector == self.siblings, ("siblings", self.vector, self.siblings)
            )
            self.mark("vector")
            if self.reserve:
                require(cap == 0, "reserve on nonempty")
                self.heap = 16
                u.mem_write(self.out, q(4, BUF, 0))
                self.mark("reserve")
        dst = self.called(p, n)
        if dst is None:
            return
        a, b, c = (u.reg_read(r) for r in self.args)

        def skip(value=0):
            u.reg_write(self.ret, value)
            u.reg_write(self.pc, p + n)

        if p == self.hash_at:
            require(
                dst == self.hasher and a == G + 56 and u32(u, b) == self.key,
                "hash input",
            )
            self.mark("hash")
        elif p == self.collect_at:
            require(
                dst == self.collect and rq(u, G + 48) == len(self.rows) - 1,
                "table after erase",
            )
            it = a if self.img.arm else b
            self.out = u.reg_read(arm.UC_ARM64_REG_X8) if self.img.arm else a
            if self.through_getter:
                require(not self.img.arm and b == G and c == self.owner, "getter input")
            else:
                require(
                    rq(u, it) == CTRL
                    and rq(u, it + 32) == len(self.rows) - 1
                    and u32(u, rq(u, it + 40)) == self.owner,
                    "collect input",
                )
            self.mark("collect")
            self.after = p + n
        elif dst == self.add:
            require(
                p == (self.replay_at if self.send else self.disconnect_at)
                and self.loan
                and a == QUEUE + 24,
                "publish",
            )
            self.calls.append(self.packet(b))
            self.mark("emit")
        elif a == 16 and b == 4:
            require(not self.heap and self.after, "alloc")
            self.heap = 16
            self.mark("alloc")
            skip(BUF)
        elif a == BUF and b == self.heap and c == 4:
            if dst == self.free:
                self.mark("free")
                self.heap = 0
                skip()
            else:
                require(
                    self.after and u.reg_read(self.fourth) == 2 * b <= 256, "resize"
                )
                self.mark("grow")
                self.heap *= 2
                skip(BUF)
        elif dst in self.copies:
            require(
                self.copies[dst] in ("_memmove", "_memcpy")
                and c == 72
                and FIFO[int(self.stage)] <= a < FIFO[int(self.stage)] + 72 * 64,
                "event copy",
            )
            u.mem_write(a, bytes(u.mem_read(b, c)))
            skip(a)
        elif self.fault:
            self.stop_at_panic(p, dst, SRC, a, b, c)
            if self.fault in self.notes:
                note = self.notes[self.fault]
                require(self.pins.setdefault(self.fault, note) == note, "failure site")

    def trial(
        self, stage, data, key=None, busy=0, inject=False, wrong=False, reserve=False
    ):
        self.reset = True
        self.send = send = key is None
        self.key = key
        self.rows = rows = buckets(data)
        self.owner = data.get(key)
        self.siblings = [k for k, v in rows.values() if v == self.owner and k != key]
        self.after = None
        self.vector = None
        self.reserve = reserve
        self.heap = 0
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
        u.mem_write(EVENT, q(HIGH + (5 if send or wrong else 14), key or 0))
        ctrl = bytearray([255] * 64)
        for j, (player, owner) in rows.items():
            ctrl[j] = hash_key(player) >> 57
            u.mem_write(ptr(j), pack("<II", player, owner))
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
            entries.append(self.packet(active + 72 * pos))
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
        require(not self.heap, "unreleased vector")
        for j, pair in rows.items():
            if ctrl[j] < 128:
                require(
                    tuple(unpack("<II", u.mem_read(ptr(j), 8))) == pair, "retained row"
                )
        return (
            tuple(self.trace),
            tuple(self.calls),
            tuple(self.vector or ()),
            tuple(self.erased),
        )


SINGLE = {UNIT: LAST}
MIXED = {
    0: 0,
    LAST: UNIT,
    7: 0,
    8: 0,
    31: 0,
    333: 0,
    23: 0,
    UNIT: 0,
    66: 0,
    43: 0,
    9: 0,
}
FULL = {i: 7 if i != 13 else UNIT for i in range(50)}


def cases():
    for busy in (0, 1, MASK):
        for data in ({}, SINGLE, MIXED, FULL):
            yield data, None, busy, False, False, False
        for data, key in [
            ({}, 0),
            (MIXED, 55),
            (MIXED, 0),
            (MIXED, LAST),
            (SINGLE, UNIT),
            ({0: 0}, 0),
            ({0: LAST, UNIT: LAST}, UNIT),
            (FULL, 13),
            (FULL, 24),
        ]:
            yield data, key, busy, False, False, False
        yield SINGLE, UNIT, busy, False, True, False
    yield MIXED, None, 0, True, False, False
    yield FULL, None, 0, True, False, False
    yield MIXED, LAST, 0, False, False, True


def expected(
    rows, key, busy, inject, wrong, reserve, *, closure=False, mode="original"
):
    """Reference the logical bucket order independently of the traced memory reads."""
    events = []
    vec = []
    tr = []
    removed = []
    failure = None
    if key is None:
        for i, pair in enumerate(rows.values()):
            if not i or closure:
                tr.append("get")
            tr.append("check")
            if busy or (i and inject):
                tr.append("fail")
                failure = "send"
                break
            tr.extend(("row + " if mode == "value" else "+ row ").split())
            tr.extend(["emit", "length", "-"])
            events.append((13, *pair))
    elif wrong:
        tr += ["tag", "fail"]
        failure = "bad"
    else:
        tr.extend("tag id hash".split() if mode != "key" else "tag hash id id".split())
        for i, (player, owner) in rows.items():
            if key != player:
                continue
            removed.append(i)
            tr += ["erase", "count", "collect"]
            vec = [k for k, v in rows.values() if k != key and v == owner]
            if vec:
                tr.append("alloc")
                cap = 4
                while cap < len(vec):
                    tr.append("grow")
                    cap *= 2
            tr.append("vector")
            if reserve:
                tr.append("reserve")
            if vec or (reserve and mode == "short"):
                tr.append("free")
            if not vec:
                tr += ["get", "check"]
                if busy:
                    tr.append("fail")
                    failure = "remove"
                else:
                    tr += ["+", "emit", "length", "-"]
                    events.append((6, owner))
                if reserve and mode != "short":
                    tr.append("free")
            break
    return failure, (tuple(tr), tuple(events), tuple(vec), tuple(removed))


def digest(data):
    return sha256(repr(data).encode("ascii")).hexdigest()


def exercise(t, mode):
    ok = fail = info = disconnected = 0
    full = []
    logic = []
    for stage in (False, True):
        for sample in cases():
            rows = buckets(sample[0])
            reason, want = expected(rows, *sample[1:], closure=t.closure, mode=mode)
            tr, events, vec, removed = t.trial(stage, *sample)
            r = (tr, events, vec, tuple(i for i, _ in removed))
            require(
                r == want and list(t.notes) == ([reason] if reason else []),
                (t.img.tag, stage, sample[1:], list(t.notes), r, want),
            )
            if reason:
                fail += 1
            else:
                ok += 1
            info += sum(e[0] == 13 for e in events)
            disconnected += sum(e[0] == 6 for e in events)
            full.append(r)
            logic.append((reason, *r[1:]))
    return ok, fail, info, disconnected, digest(logic), digest(full)


ORIGINAL = {"l60", "w60", "m60", "a60"}
COLUMNS = (
    "build arch send send_bytes remove remove_bytes form hasher erase collect collector dealloc add send_busy remove_busy wrong returns stops player_info disconnect logical_sha256 trace_sha256"
).split()


def verify_sites(t, mode):
    locations = [(91, 30), (120, 42), (124, 18)]
    if mode == "baseline":
        locations = [(88, 18), (107, 18), (99, 13)]
    elif mode == "inline":
        locations[1] = (118, 42)
    elif mode == "short":
        locations[1:] = [(119, 42), (123, 18)]
    sites = [t.pins[k] for k in ("send", "remove", "bad")]
    require([s[2:] for s in sites] == locations, (t.img.tag, mode, "locations", sites))
    require(sites[0][1] == sites[1][1] != sites[2][1], "failure destinations")
    return tuple(hex(s[0]) for s in sites)


def measure(img, path=AND, mode="original", new=False):
    trace = Trace(img, path, new)
    if isinstance(img, Image) or path == AND:
        require(trace.erase is not None, "original erase")
    result = exercise(trace, mode)
    require(result[:4] == (52, 38, 128, 10), "case inventory")
    return (
        hex(trace.sender),
        trace.sizes[trace.sender],
        hex(trace.handler),
        trace.sizes[trace.handler],
        "closure" if trace.closure else "method",
        hex(trace.hasher),
        hex(trace.erase) if trace.erase else "inline",
        hex(trace.collect),
        "getter" if trace.through_getter else "iterator",
        hex(trace.free),
        hex(trace.add),
        *verify_sites(trace, mode),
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
        name = result[4]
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
    require(set(groups) == {"method", "closure"}, "unexpected group")
    a, b = groups["method"], groups["closure"]
    require(a[0] == b[0] and a[1] != b[1], "closure effect")
    return "\n".join(rows) + "\n"


def variants(profile):
    require(profile in PROFILES, "platform")
    return ["baseline", "candidate"] + (
        ["units", "lower", "both", "inline", "alias", "paired", "key", "short", "value"]
        if profile == "arm96"
        else []
    )


def players(profile, folder):
    with TABLE.open(encoding="ascii") as f:
        [ref] = [r for r in DictReader(f, delimiter="\t") if r["build"] == "a60"]
    for mode in variants(profile):
        path = artifact(profile, folder, mode)
        img = load(path)
        check_producer(profile, path.read_bytes())
        check_platform(img, profile, path)
        result = measure(img, path, mode, profile == "arm99")
        require(result[-2] == ref["logical_sha256"], (mode, "events and bucket order"))
        require(
            (result[-1] == ref["trace_sha256"])
            == (mode not in {"key", "value", "short"}),
            (mode, "access order"),
        )
        print(
            profile,
            mode,
            "lengths",
            result[1:4:2],
            "calls",
            result[6:9],
            "trials",
            result[-6:-2],
            flush=True,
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
        require(table() == TABLE.read_text(encoding="ascii"), "owner_table.tsv differs")
        print("41 images, each with 52 returns, 38 expected stops and 138 events")
