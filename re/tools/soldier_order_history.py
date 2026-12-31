"""Replay table growth followed by a real removal request helper.

Use the binary's own insert, vector collection, pending list and event queue.
Substitute storage, host memory services and the weak module lookup. No packet
dispatch occurs here. See soldier_order_room for a full Android room.
"""

from argparse import ArgumentParser
from csv import DictReader
from hashlib import sha256
from pathlib import Path
from json import dumps
from unicorn import UC_HOOK_MEM_WRITE
from soldier_table_history import artifact, OWNER
from desktop_history_vm import local_image, images, LOOKUP, HIGH
from pending_state_history import ADD, NAME, check_platform, check_producer
from ending_player import PROFILES
from soldier_count_history import Count, S, Q, G, MAIN, SEEN, STAGE, VEC
from opening_history import body, extents, AND
from pending_fire_history import ids
from pending_state_history import q, rq, END, SP, MASK
from desktop_history_vm import BASE, WEAK
from roster_history import u32, contents
from itch_reference import require
from unicorn import UC_HOOK_MEM_READ, arm64_const as arm

ALLOC = BASE + 0x14000
EMPTY = BASE + 0x13000
TABLE = S + 48


OUTPUT = Path(__file__).resolve().parents[1] / "fixtures/soldier_order.tsv"
STATIC = (11, 12, 37, 38)
COUNTS = {11: 28, 12: 28, 37: 23, 38: 23}


def digest(data):
    return sha256(dumps(data, separators=(",", ":")).encode("ascii")).hexdigest()


def load(path):
    return local_image(path, path == AND, owners=(NAME, OWNER, ADD[:2], LOOKUP[:2]))


def history():
    yield load(AND)
    yield from images()


def owner_rows(length):
    return {100 + i: 100 - (length + 4) // 5 + i // 5 for i in range(length)}


class Growth(Count):
    def __init__(self, img, path):
        super().__init__(img)
        size = extents(img, path)
        add = body(img, self.inc, size[self.inc])[0]
        sub = body(img, self.dec, size[self.dec])[0]
        self.insert = add[6][1]
        self.lookup_target = sub[0][1]
        self.push = add[7][1]
        self.capacity = 8 if img.arm else 16
        require(sub[3][1] == self.push and add[0][1] == sub[0][1], "sibling calls")
        self.vector = sub[1][1]
        self.allocations = {}
        self.inc_call = add[6][0]
        self.heap = 0
        self.targets = {}
        self.u.hook_add(UC_HOOK_MEM_READ, self.vector_access, begin=VEC, end=VEC + 15)
        self.u.hook_add(UC_HOOK_MEM_WRITE, self.record, begin=SEEN, end=SEEN + 15)
        self.u.hook_add(UC_HOOK_MEM_WRITE, self.record, begin=G + 160, end=G + 167)
        self.u.hook_add(UC_HOOK_MEM_READ, self.read, begin=ALLOC, end=ALLOC + 0xFFF)

    def record(self, u, t, p, n, v, _):
        if self.inserting:
            return
        require(rq(u, S + 16) == 0 and rq(u, Q + 16) == 0, "pending guard")
        if p == SEEN:
            require(n == 4 and v & 0xFFFFFFFF == self.last, "pending field")
            self.mark("pending")
        else:
            require((p, n, v) == (G + 160, 8, 1), "pending length")
            self.mark("length")

    def vector_access(self, u, t, p, n, v, _):
        if self.inserting:
            return
        require(
            (p, n) == (VEC + 8, 4) and rq(u, S + 16) == 0, "read last after release"
        )
        require(bytes(u.mem_read(VEC, 12)) == ids(self.matched), "matching vector")
        self.mark("last")

    def read(self, u, t, p, n, v, _):
        if self.inserting:
            if p >= self.ctrl and self.ctrl and self.ctrl <= p < self.ctrl + 48:
                self.loads.append((u.reg_read(self.pc), p - self.ctrl, n))
            return
        if self.ctrl - 256 <= p < self.ctrl:
            require(rq(u, S + 16) == 1 and n == 4, "shared table read")
            index = (self.ctrl - 1 - p) // 8
            (self.owners if p % 8 else self.keys).append(index)

    def step(self, u, p, n, _):
        if not self.inserting:
            if p == self.vector:
                require(rq(u, S + 16) == 1, "collect")
                self.mark("collect")
            elif p == self.push:
                a, b = (u.reg_read(r) for r in self.args[:2])
                require(
                    a == Q + 24 and rq(u, Q + 16) == MASK and rq(u, G + 160) == 1,
                    "enqueue",
                )
                require(rq(u, b) == HIGH + 14 and u32(u, b + 8) == self.last, "event")
                self.mark("enqueue")
            return super().step(u, p, n, _)
        target = self.called(p, n)
        if target is None:
            return
        a, b, c = (u.reg_read(r) for r in self.args)

        def reply(service, value):
            require(
                self.targets.setdefault(service, target) == target,
                "stable allocator service",
            )
            u.reg_write(self.ret, value)
            u.reg_write(self.pc, p + n)

        w = self.capacity
        if b == w and a in [8 * cap + cap + w for cap in (4, 8, 16, 32)]:
            address = ALLOC + 512 * len(self.growth)
            self.growth.append((a - w) // 9)
            self.allocations[address] = (a, b)
            reply("alloc", address)
        elif a in self.allocations and self.allocations[a] == (b, c):
            del self.allocations[a]
            reply("free", 0)
        elif b & 255 == 255 and ALLOC <= a < ALLOC + 4096 and 0 < c <= 48:
            u.mem_write(a, bytes([255]) * c)
            reply("fill", a)

    def row(self, k, owner):
        u = self.u
        u.reg_write(self.sp, SP if self.img.arm else SP - 8)
        if self.img.arm:
            u.reg_write(arm.UC_ARM64_REG_LR, END)
        else:
            u.mem_write(SP - 8, q(END))
        for r, v in zip(self.args, (TABLE, k, owner)):
            u.reg_write(r, v)
        u.emu_start(self.insert, END, count=50000)
        require(
            u.reg_read(self.pc) == END and u.reg_read(self.sp) == SP, "insert return"
        )
        require(rq(u, TABLE + 24) == k - 99, "live rows")
        self.ctrl = rq(u, TABLE)

    def trial(self, seed):
        length = COUNTS[seed]
        u = self.u
        self.inserting = True
        self.growth = []
        self.allocations.clear()
        self.ctrl = 0
        self.prefix = []
        self.trace = []
        u.mem_write(BASE, bytes(0x16000))
        u.mem_write(EMPTY, bytes([255]) * 16)
        u.mem_write(TABLE, q(EMPTY, 0, 0, 0, seed, 22))
        rows = owner_rows(length)
        for k, owner in rows.items():
            self.loads = []
            self.row(k, owner)
            mask = rq(u, TABLE + 8)
            ptr = self.ctrl
            require(
                (ptr - 8 * (mask + 1)) in self.allocations and mask in (3, 7, 15, 31),
                "allocation",
            )
            entries = []
            for j, flag in enumerate(u.mem_read(ptr, mask + 1)):
                if flag >= 128:
                    continue
                a = ptr - 8 * (j + 1)
                soldier = u32(u, a)
                require(100 <= soldier <= k and rows[soldier] == u32(u, a + 4), "owner")
                entries.append([j, soldier])
            require(sorted(v for _, v in entries) == list(range(100, k + 1)), "prefix")
            self.prefix.append(entries)
        require(self.growth == [4, 8, 16, 32] and len(self.allocations) == 1, "growth")
        self.inserting = False
        ordered = contents(u, self.ctrl, 4)
        require(ordered == rows, "owners")
        self.matched = [k for k, v in ordered.items() if v == 99]
        require(len(self.matched) == 3, "owner count")
        self.last = self.matched[-1]
        before = bytes(u.mem_read(self.ctrl - 256, 288 + self.capacity))
        self.fault = None
        self.roles = iter("S")
        self.prior = 0
        self.packets = []
        self.owners = []
        self.keys = []
        self.stage = False
        self.arg = 99
        self.heap = 0
        self.locked = False
        u.mem_write(G + 144, q(16, SEEN, 0))
        u.mem_write(G + 216, q(Q, WEAK))
        u.mem_write(G + 284, bytes((1, 0, 0, 3, 1)))
        u.mem_write(S, q(1, 1, 0, S, Q, 0))
        u.mem_write(Q, q(4, 1, 0, 32, MAIN, 31, 0, 32, STAGE, 0, 0))
        self.invoke(self.dec, 99)
        require(
            u.reg_read(self.pc) == END and u.reg_read(self.sp) == SP, "remove return"
        )
        require(
            self.packets == [(14, ids([self.last]))] and u32(u, SEEN) == self.last,
            "event and pending",
        )
        require(
            self.owners == [b for b, _ in entries]
            and self.keys == [b for b, k in entries if rows[k] == 99],
            "scan",
        )
        require(
            self.trace
            == "getS +S collect alloc -S last pending length >Q enqueue 14 <Q free dropS1".split(),
            self.trace,
        )
        require(
            self.getters["S"] == self.lookup_target and rq(u, S) == 1 and not self.heap,
            "release",
        )
        require(
            bytes(u.mem_read(self.ctrl - 256, 288 + self.capacity)) == before,
            "table before dispatch",
        )
        return self.matched, self.keys, [(d, n) for _, d, n in self.loads]


def row_text(row):
    return ",".join(map(str, row))


def check_pair(rows):
    require(set(rows) == {"x86_64", "arm64"}, "architectures")
    for seed in STATIC:
        intel, arm_data = [rows[arch][seed] for arch in ("x86_64", "arm64")]
        require(intel[0] == arm_data[0], ("prefix", seed))
        require((intel[1] == arm_data[1]) == (seed in (12, 38)), ("buckets", seed))
        require((intel[2] == arm_data[2]) == (seed in (12, 38)), ("selection", seed))


def trial_rows(img, path):
    t = Growth(img, path)
    for seed in STATIC:
        selected, slots, reads = t.trial(seed)
        groups = [(pc, d) for pc, d, n in t.loads if n == 8]
        require(
            [n for _, n in reads] == [8] * len(groups) + [1],
            (img.tag, "control reads", reads),
        )
        raw = [d for _, d in groups]
        if not img.arm:
            require(
                len(raw) % 2 == 0
                and all(
                    a == b and x + 8 == y
                    for (a, x), (b, y) in zip(groups[::2], groups[1::2], strict=True)
                ),
                "Intel read split",
            )
        case = (digest(t.prefix[:-1]), digest(t.prefix[-1]), selected[-1])
        yield (
            seed,
            case,
            (
                hex(t.inc_call),
                hex(t.insert),
                hex(t.dec),
                hex(t.vector),
                hex(t.push),
                row_text((hex(pc) + "+" + str(j)) for pc, j in groups),
                t.loads[-1][1],
                row_text(slots),
                row_text(selected),
                selected[-1],
                *case[:2],
            ),
        )


HEADER = "build arch count seed_0 seed_1 insert_call insert remove collect queue control_reads last_bucket match_buckets vector removed prefix_sha256 final_sha256".split()


def table():
    output = ["\t".join(HEADER)]
    records = {}
    shapes = {}
    for img in history():
        k = img.tag, img.arch
        require(k not in records, "repeated binary")
        records[k] = True
        for seed, case, data in trial_rows(img, AND):
            require(
                shapes.setdefault(img.arch, {}).setdefault(seed, case) == case,
                ("inconsistent table", k, seed),
            )
            line = (*k, COUNTS[seed], seed, 22, *data)
            require(len(line) == len(HEADER), "width")
            output.append("\t".join(map(str, line)))
    require(len(records) == 41 and len(output) == 165, "inventory")
    check_pair(shapes)
    return "\n".join(output) + "\n"


def check_player(profile, path):
    require(profile in PROFILES, "profile")
    img = load(path)
    check_producer(profile, path.read_bytes())
    check_platform(img, profile, path)
    tag = "a60" if img.arm else "w60" if img.win else "l60"
    with OUTPUT.open(encoding="ascii") as f:
        refs = {
            int(r["seed_0"]): r
            for r in DictReader(f, delimiter="\t")
            if r["build"] == tag
        }
    result = []
    for seed, _, data in trial_rows(img, path):
        r = refs.pop(seed)
        expected = tuple(r[k] for k in HEADER[-6:])
        require(
            tuple(map(str, data[-6:])) == expected,
            ("player table", profile, path.name, seed, data[-6:], expected),
        )
        require(
            [v.split("+")[1] for v in data[5].split(",")]
            == [v.split("+")[1] for v in r["control_reads"].split(",")],
            "group reads",
        )
        result.append(data[-3])
    require(not refs, "unmeasured rows")
    print(profile, path.name, result, flush=True)


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    g = cli.add_mutually_exclusive_group(required=True)
    g.add_argument("--dump", action="store_true")
    g.add_argument("--check", action="store_true")
    g.add_argument("--players", nargs=2, metavar=("PROFILE", "FOLDER"))
    opt = cli.parse_args()
    if opt.players:
        profile, folder = opt.players
        for mode in ("baseline", "candidate", "units", "both"):
            check_player(profile, artifact(profile, Path(folder), mode))
    elif opt.dump:
        print(table(), end="")
    else:
        require(
            table() == OUTPUT.read_text(encoding="ascii"), "soldier_order.tsv differs"
        )
        print(
            "41 images, 164 guest-built tables, 4182 insertions and 164 pending removals"
        )
