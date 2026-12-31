"""Trace player creation, team switches and removal on archived releases.

Supply the weak lookups, two-entry palettes, a zero draw, the temporary
allocation and host services. Exercise the guest hash tables, queue and IDs.
"""

from argparse import ArgumentParser
from hashlib import sha256
from functools import cache
from pathlib import Path
from desktop_history_vm import mac_stubs, WEAK, local_image
from opening_history import AND, extents, body
from linux_oracle import LinuxOracle
from queue_publication import disassembler
from team_key_history import first_calls, REF, COLOR, REFERENCE, binaries
from pending_state_history import check_platform, check_producer
from ending_player import PROFILES
from removed_history import (
    MAIN,
    STAGE,
    BASE,
    GS,
    SoldierTrace,
    RC,
    OWNER,
    VEC,
    q,
    rq,
    G,
    NAME,
    END,
    HIGH,
    MASK,
    LOOKUP,
)
from desktop_history_vm import Image, source_groups
from pending_fire_history import lookup, ids
from itch_reference import require
from struct import unpack
from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    arm64_const as arm,
    x86_const as x86,
)

NAMES = dict(
    join="request_new_player",
    change="request_change_team",
    remove="request_remove_player",
)
LOCS = dict(
    join=[
        (282, 117),
        (284, 35),
        (285, 56),
        (287, 117),
        (288, 56),
        (289, 34),
        (291, 119),
        (292, 35),
    ],
    change=REF,
    remove=[(334, 117), (335, 59), (340, 42), (554, 26)],
)


def entries(img):
    if img.names is None:
        return source_groups(img.tag, GS, LOCS)
    return {
        k: lookup(img, NAME + (n,))
        for k, n in NAMES.items()
        if k != "remove" or not getattr(img, "early", False)
    }


P, T, C, S, Q = [RC[k] for k in "PTESQ"]
HANDLES = dict(P=P, T=T, C=C, S=S)
DATA, LOCK, PAL, POOL, RNG = [BASE + 4096 * i for i in range(13, 18)]
U32 = (1 << 32) - 1
HUES = [b"\x0a\x1a\x2a", b"\x09\x04\x08"]
TABLE = Path(__file__).resolve().parents[1] / "fixtures/roster_history.tsv"


def u32(u, p):
    return unpack("<I", u.mem_read(p, 4))[0]


@cache
def sample():
    m = LinuxOracle()
    a = m.alloc(16)
    key = m.alloc(4)
    m.wr(a, q(11, 22))
    return m, a, key


@cache
def hash_key(k):
    m, a, key = sample()
    m.wr(key, ids([k]))
    return m.invoke(0x47DEC0, a, key)


def init(u, obj, ctrl, data, colors=False):
    width = 32 if colors else 8
    tags = bytearray([255] * 32)
    require(len(data) <= 28, "table too big")
    for key, v in data.items():
        h = REFERENCE[key] if colors else hash_key(key)
        i = h & 31
        while tags[i] != 255:
            i = (i + 1) & 31
        tags[i] = h >> 57
        bucket = q(key, *v) if colors else ids([key, v])
        u.mem_write(ctrl - (i + 1) * width, bucket)
    u.mem_write(ctrl, bytes(tags + tags[:16]))
    u.mem_write(obj, q(ctrl, 31, 28 - len(data), len(data), 11, 22))


def contents(u, ctrl, width):
    result = {}
    for i, c in enumerate(u.mem_read(ctrl, 32)):
        if c < 128:
            p = ctrl - 8 * (i + 1)
            key = u32(u, p)
            require(key not in result, "duplicate entry")
            result[key] = int.from_bytes(u.mem_read(p + 4, width), "little")
    return result


def draw_site(img, change):
    paint = first_calls(img, change, 5)[4][1]
    if img.names is not None:
        require(lookup(img, COLOR) == paint, "paint call")
    pc, dst, n = first_calls(img, paint, 2)[1]
    after = next(disassembler(img).disasm(img.vm.mem_read(pc + n, 16), pc + n))
    return pc, dst, after.mnemonic in ("cbz", "test")


class TeamTrace(SoldierTrace):
    def __init__(self, img):
        super().__init__(img)
        self.mutex = mac_stubs(img, {"_pthread_mutex_lock", "_pthread_mutex_unlock"})
        self.mac = bool(self.mutex)
        self.team = DATA + (32 if self.mac else 24)

    def step_mutex(self, u, p):
        if p in self.mutex:
            require(
                u.reg_read(self.args[0]) == LOCK
                and self.locked == (self.mutex[p] == "_pthread_mutex_unlock"),
                "mutex",
            )
            self.locked = not self.locked
            u.reg_write(self.ret, 0)
            if self.img.arm:
                u.reg_write(self.pc, u.reg_read(arm.UC_ARM64_REG_LR))
            else:
                sp = u.reg_read(self.sp)
                u.reg_write(self.sp, sp + 8)
                u.reg_write(self.pc, rq(u, sp))
            return True
        return False


class Roster(TeamTrace):
    def __init__(self, img):
        super().__init__(img)
        self.entry = entries(img)
        self.rng, self.random, self.direct_draw = draw_site(img, self.entry["change"])
        self.getters = {}
        self.loan = {"Q": 0}
        self.counter = None
        self.u.hook_add(UC_HOOK_CODE, self.step)
        self.u.hook_add(UC_HOOK_MEM_WRITE, self.increment)
        self.u.hook_add(UC_HOOK_MEM_READ, self.read, begin=G + 288, end=G + 288)
        self.u.hook_add(UC_HOOK_MEM_WRITE, self.paint, begin=C + 0x700, end=C + 0x7FF)

    def increment(self, u, t, p, n, v, _):
        # Ignore the fixture's stack, module and queue storage.
        if BASE <= p < BASE + 0x20000:
            return
        require(
            self.op == "join"
            and n == 4
            and rq(u, P + 16) == MASK
            and u32(u, p) == self.seed
            and v & U32 == (self.seed + 1) & U32
            and self.counter in (None, p),
            ("counter", hex(p), n, hex(v & MASK)),
        )
        self.counter = p
        self.mark("id")

    def read(self, u, t, p, n, v, _):
        self.mark("phase")

    def paint(self, u, t, p, n, v, _):
        self.mark("paint")

    def mod(self, u, t, p, n, v, k):
        prev = rq(u, p)
        v &= MASK
        if k == "E":
            k = "C"
        if k == "Q":
            if v == 0:
                stage = self.stage
                i = rq(u, Q + (72 if stage else 48)) - 1
                require(i == len(self.packets), "queue length")
                slot = STAGE + 72 * i if stage else MAIN + 72 * ((7 + i) % 8)
                tag = rq(u, slot) - HIGH
                payload = bytes(
                    u.mem_read(slot + 8, {13: 8, 24: 5, 61: 7, 72: 8, 14: 4}[tag])
                )
                self.packets.append((tag, payload))
                self.mark(str(tag))
            return super().mod(u, t, p, n, v, k)
        require(n == 8, "Rc size")
        if p == HANDLES[k]:
            require(prev == 2 and v == 1, "Rc release")
            self.mark("drop" + k)
        else:
            require(p == HANDLES[k] + 16, "borrow slot")
            b = 7 if k == self.shared else 0
            self.mark(
                {
                    (b, b + 1): "+" + k,
                    (b + 1, b): "-" + k,
                    (0, MASK): ">" + k,
                    (MASK, 0): "<" + k,
                    (b + 1, b + 1): "=" + k,
                }[(prev, v)]
            )

    def step(self, u, p, n, _):
        if self.step_mutex(u, p):
            return
        dst = self.called(p, n)
        if dst is None:
            return
        a, b, c = (u.reg_read(r) for r in self.args)

        def skip(value=0):
            u.reg_write(self.ret, value)
            u.reg_write(self.pc, p + n)

        if self.fault:
            self.stop_at_panic(p, dst, GS, a, b, c)
            if self.trace[-1:] == ["fail"]:
                return
        if a == G + 224:
            k = next(self.roles)
            require(
                self.getters.setdefault(k, dst) == dst
                and (self.img.names is None or dst in self.img.names[LOOKUP]),
                ("lookup", k),
            )
            addr = HANDLES[k]
            require(rq(u, addr) == 1, "initial Rc")
            self.mark("get" + k)
            if self.fault == "get" + k:
                skip()
                return
            u.mem_write(addr, q(2))
            skip(addr)
        elif p == self.rng:
            require(dst == self.random and rq(u, C + 16) == MASK, "RNG")
            self.mark("draw")
            u.mem_write(RNG, q(3, 1, 0) + bytes(0x168))
            skip(0 if self.direct_draw else RNG)
        elif a == 16 and b == 4:
            require(self.op == "change" and not self.allocated, "allocation")
            self.allocated = True
            self.mark("alloc")
            skip(VEC)
        elif a == VEC and b == 16 and c == 4:
            require(self.allocated, "free")
            self.allocated = False
            self.mark("free")
            skip()
        elif dst in self.copies:
            self.move(p, dst, a, b, c)
            skip(a)

    def trial(
        self,
        op,
        phase=1,
        players=None,
        teams=None,
        soldiers=None,
        arg=OWNER,
        stage=False,
        seed=None,
        lock=1,
        server=1,
        fault=None,
        shared=None,
    ):
        self.trace = []
        self.fault = fault
        self.shared = shared
        self.packets = []
        self.op = op
        self.seed = 1 if seed is None else seed
        self.stage = stage
        self.locked = False
        self.allocated = False
        self.roles = iter(dict(join="PTC", change="TCS", remove="P")[op])
        u = self.u
        u.mem_write(BASE, bytes(0x12000))
        u.mem_write(G + 144, q(4, VEC + 0x800, 0))
        u.mem_write(G + 216, q(Q, WEAK))
        u.mem_write(G + 284, bytes([server, 0, lock, 3, phase]))
        for addr in HANDLES.values():
            u.mem_write(addr, q(1, 1, 0, addr, Q, 0))
        u.mem_write(Q, q(6, 1, 0, 8, MAIN, 7, 0, 8, STAGE, 0, int(stage)))
        u.mem_write(T + 48, q(DATA))
        u.mem_write(DATA, q(2, 1, LOCK if self.mac else 0, 0))
        u.mem_write(PAL, b"".join(color + b"\xfe\xdc\xf0" for color in HUES))
        init(u, C + 96, POOL + 0x800, {j: (2, PAL + 6 * j, 2) for j in (0, 1)}, True)
        init(u, C + 48, C + 0x800, {})
        init(u, P + 48, P + 0x800, players or {})
        init(u, self.team, DATA + 0x800, teams or {})
        init(u, S + 48, S + 0x800, soldiers or {})
        if self.counter is not None:
            u.mem_write(self.counter, ids([self.seed]))
        else:
            require(seed is None, "need initial id")
        if shared:
            u.mem_write(HANDLES[shared] + 16, q(7))
        elif fault and not fault.startswith("get"):
            ptr = Q if fault == "Q" else HANDLES[fault]
            u.mem_write(ptr + 16, q(MASK))
        self.order = list(contents(u, S + 0x800, 4))
        self.invoke(self.entry[op], arg)
        if fault:
            require(self.trace[-1:] == ["fail"], ("missing panic", op, fault))
        else:
            require(
                u.reg_read(self.pc) == END and not self.locked and not self.allocated,
                "return",
            )
        # Some Apple targets call memmove for the queue write.
        return [x for x in self.trace if x != "move"]


def trials(op):
    if op == "join":
        yield {}
    for phase in range(8):
        if phase != 1:
            yield dict(phase=phase, players={OWNER: 2, 101: 1}, teams={OWNER: 0})
    if op == "join":
        for n in (0, 1, 9, 10, 11):
            for a, b in ((0, 0), (1, 0), (1, 1), (1, 2)):
                yield dict(
                    players={j + 21: 7 for j in range(n)},
                    teams={j + 20: int(j >= a) for j in range(a + b)},
                    arg=n,
                    seed=OWNER,
                    server=b % 2,
                    lock=a,
                )
        for seed in (0, OWNER, U32):
            yield dict(players={seed: 3}, teams={seed: 1}, arg=U32, seed=seed)
    if op == "change":
        yield {}
        yield dict(teams={12: 1}, soldiers={7: OWNER})
        for side in (0, 1):
            for n in range(5):
                team = {OWNER: side, 42: side, 19: 1 - side}
                yield dict(
                    teams=team,
                    soldiers={42: 7, **{j: OWNER for j in (19, 0, U32, 8)[:n]}},
                    server=n % 2,
                    lock=side,
                )
    if op == "remove":
        for players in (
            {},
            {42: 3},
            {OWNER: 20},
            {OWNER: 4, 9: 4},
            {OWNER: 2, 7: 3},
            {OWNER: 20, 7: 3, 9: 40},
            {OWNER: U32, 21: 0},
        ):
            for held in (None, "P"):
                yield dict(
                    players=players,
                    lock=len(players) % 2,
                    server=int(bool(players)),
                    shared=held,
                )


def expect(
    op,
    order,
    players=None,
    teams=None,
    soldiers=None,
    arg=OWNER,
    phase=1,
    seed=1,
    mode="",
    **_,
):
    p, t, s = dict(players or {}), dict(teams or {}), dict(soldiers or {})
    colors, removed, packets = {}, [], []
    marks = ["phase"]
    assigned = None

    def send(tag, data):
        packets.append((tag, data))
        marks.extend(("+Q", str(tag), "-Q"))

    def team(player, side):
        marks.append(">T")
        t[player] = side
        send(24, ids([player]) + bytes([side]))
        marks.append("<T")

    def color(player, side):
        marks.extend(["getC", ">C", "draw"])
        colors[player] = int.from_bytes(HUES[side], "little")
        send(61, ids([player]) + HUES[side])
        marks.extend(["paint", "<C"])

    if phase == 1 and op == "join":
        marks.extend(["getP", "+P", "-P"])
        if len(p) < (11 if mode == "full" else 10):
            assigned = seed
            p[seed] = arg
            marks.extend([">P", "id"])
            send(13, ids([seed, arg]))
            marks.extend(["<P", "getT", "+T", "-T"])
            side = int(2 * sum(t.values()) < len(t))
            team(seed, side)
            color(seed, side)
            marks.extend(["dropC", "dropT"])
        marks.append("dropP")
    if phase == 1 and op == "change":
        marks.extend(["getT", "+T", "-T"] if mode == "read" else ["getT", ">T", "<T"])
        if arg in t:
            side = 1 - t[arg]
            team(arg, side)
            color(arg, side)
            marks.extend(["getS", "+S"])
            owned = [i for i in order if s[i] == arg]
            if owned:
                marks.append("alloc")
            if mode == "short":
                marks.append("-S")
            for i in owned:
                team(i, side)
            if owned:
                marks.append("free")
            if mode != "short":
                marks.append("-S")
            marks.extend(["dropS", "dropC"])
        marks.append("dropT")
    if phase == 1 and op == "remove":
        marks.extend(["getP", "+P"])
        if p and mode != "single":
            marks.append("=P")
        marks.append("-P")
        if arg in p and p[arg] != min(p.values()):
            send(72, ids([p[arg], min(p.values())]))
        removed.append(arg)
        send(14, ids([arg]))
        marks.append("dropP")
    return (
        marks,
        packets,
        p,
        t,
        s,
        colors,
        removed,
        assigned,
        (seed + int(assigned is not None)) & U32,
    )


def check_one(r, op, kw, stage, mode=""):
    got = r.trial(op, stage=stage, **kw)
    trace, packets, p, t, s, c, removed, assigned, next_id = expect(
        op, r.order, mode=mode, **kw
    )
    u = r.u
    require(got == trace, (op, kw, got, trace))
    require(packets == r.packets, ("packets", op, kw, r.packets, packets))
    require(
        rq(u, Q + 48) == len(packets) * int(not stage)
        and rq(u, Q + 72) == len(packets) * int(stage),
        "queue lengths",
    )
    for tbl, ptr, ctrl, width in [
        (p, P + 48, P + 0x800, 4),
        (s, S + 48, S + 0x800, 4),
        (t, r.team, DATA + 0x800, 1),
        (c, C + 48, C + 0x800, 3),
    ]:
        require(
            rq(u, ptr + 24) == len(tbl) and contents(u, ctrl, width) == tbl,
            (op, kw, hex(ptr), contents(u, ctrl, width), tbl),
        )
    for role, ptr in HANDLES.items():
        require(
            rq(u, ptr) == 1 and rq(u, ptr + 16) == (7 if role == r.shared else 0),
            "module release",
        )
    require(
        rq(u, G + 160) == len(removed)
        and bytes(u.mem_read(VEC + 0x800, 4 * len(removed))) == ids(removed),
        "removed",
    )
    require(r.counter and u32(u, r.counter) == next_id, "cursor")
    if op == "join":
        value = arm.UC_ARM64_REG_X1 if r.img.arm else x86.UC_X86_REG_RDX
        require(
            u.reg_read(r.ret) & U32 == int(assigned is not None)
            and (assigned is None or u.reg_read(value) & U32 == assigned),
            ("option", op, kw),
        )
    return (
        " ".join(got)
        + " "
        + ",".join(str(tag) + ":" + data.hex() for tag, data in r.packets)
    )


def faults(mode):
    yield "join", "P", 2, dict(shared="P")
    yield "join", "T", 5, dict(shared="T")
    yield "change", "T", 2 if mode == "read" else 1, dict(shared="T", teams={OWNER: 0})
    for k, i in [("getP", 0), ("P", 1), ("getT", 3), ("T", 4), ("getC", 6), ("C", 7)]:
        yield "join", k, i, {}
    for k, i in [("getT", 0), ("T", 1), ("getC", 3), ("C", 4), ("getS", 5), ("S", 6)]:
        yield "change", k, i, dict(teams={OWNER: 0})
    for k, i in [("getP", 0), ("P", 1), ("Q", 2), ("Q", 3)]:
        yield "remove", k, i, dict(players={OWNER: 80, 47: 10} if i < 3 else {})


def pins(op, mode):
    if mode == "baseline":
        return {
            "join": [
                (773, 18),
                (774, 20),
                (777, 26),
                (778, 98),
                (779, 26),
                (780, 15),
                (783, 18),
                (784, 16),
            ],
            "change": [
                (793, 98),
                (794, 32),
                (798, 15),
                (801, 18),
                (802, 16),
                (804, 93),
                (805, 28),
                (806, 19),
            ],
            "remove": [(817, 18), (819, 29), (824, 22), (1031, 26)],
        }[op]
    if mode == "short" and op == "change":
        return pins(op, "candidate")[:-2] + [(809, 52), (811, 38)]
    if op == "remove" and mode in ("short", "alias", "single"):
        return {
            "short": [(822, 117), (823, 59), (828, 42), (1039, 26)],
            "alias": [(821, 117), (823, 59), (828, 42), (1039, 26)],
            "single": [(821, 117), (823, 50), (829, 42), (1040, 26)],
        }[mode]
    if mode in ("original", "early"):
        return [(a + int(mode == "early"), b) for a, b in LOCS[op]]
    # The final removal enqueue is in a different function.
    return [(a + (484 if a == 554 else 487), b) for a, b in LOCS[op]]


def measure(r, op, size, mode):
    pc = r.entry[op]
    calls, locations = body(r.img, pc, size)
    observed = sorted((a, b) for _, key, a, b in locations if key == "G")
    wanted = pins(op, mode)
    require(observed == wanted, ("locations", r.img.tag, op, mode, observed, wanted))
    records = []
    for kw in trials(op):
        for stage in (False, True):
            records.append(check_one(r, op, kw, stage, mode))
    n = 0
    for k, slot, i, kw in faults(mode):
        if k != op:
            continue
        trace = r.trial(op, fault=slot, **kw)
        p, dst, a, b = r.notes[slot]
        require(
            (p, dst) in calls and (a, b) == wanted[i],
            (r.img.tag, op, slot, (a, b), wanted[i]),
        )
        normal = expect(op, r.order, mode=mode, **kw)[0]
        cut = normal.index("+Q") if slot == "Q" else normal.index("get" + slot[-1]) + 1
        if kw.get("shared"):
            cut = normal.index(">" + slot)
        require(trace == normal[:cut] + ["fail"], (op, slot, trace))
        require(rq(r.u, G + 160) == int(op == "remove" and i == 3), "removal order")
        n += 1
    return (
        hex(pc),
        str(size),
        str(len(records)),
        str(n),
        sha256("\n".join(records).encode()).hexdigest(),
    )


def examine(img, mode, path=AND):
    sizes = extents(img, path)
    r = Roster(img)
    results = {}
    for op, pc in r.entry.items():
        results[op] = measure(r, op, sizes[pc], mode)
    require(len(set(r.getters.values())) == 4, "lookup roles")
    return results


def scan():
    rows = ["build\tarch\top\tentry\textent\treturns\tstops\ttrace_sha256"]
    count = 0
    for img in binaries():
        mode = "early" if isinstance(img, Image) and img.early else "original"
        results = examine(img, mode)
        for op, values in results.items():
            rows.append("\t".join((img.tag, img.arch, op, *values)))
        count += 1
    require(count == 41 and len(rows) == 108, "image or method set")
    return "\n".join(rows) + "\n"


def players(profile, folder):
    suffix = ".dll" if profile == "win96" else ".so"
    variants = ["baseline", "candidate"]
    if profile == "arm96":
        variants += [
            "alias",
            "single",
            "short",
            "read",
            "full",
            "unit7",
            "only",
            "grouped",
        ]
    reference = {}
    for line in TABLE.read_text(encoding="ascii").splitlines():
        fields = line.split("\t")
        if fields[0] == "a60":
            reference[fields[2]] = fields[-1]
    require(reference.keys() == NAMES.keys(), "missing reference")
    for mode in variants:
        path = folder / (mode + suffix)
        img = local_image(path, False, owners=(NAME, COLOR[:2]))
        check_platform(img, profile, path)
        check_producer(profile, path.read_bytes())
        results = examine(img, mode, path)
        changed = {op for op, record in results.items() if record[-1] != reference[op]}
        require(
            changed
            == {
                "read": {"change"},
                "full": {"join"},
                "single": {"remove"},
                "short": {"change"},
            }.get(mode, set()),
            ("control", mode, changed),
        )
        print(
            profile,
            mode,
            *["/".join([f[0], f[1], f[-1][:12]]) for f in results.values()],
        )


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    g = cli.add_mutually_exclusive_group(required=True)
    g.add_argument("--check", action="store_true")
    g.add_argument("--dump", action="store_true")
    g.add_argument("--players", nargs=2, metavar=("PROFILE", "FOLDER"))
    opt = cli.parse_args()
    if opt.players:
        kind = opt.players[0]
        require(kind in PROFILES, "profile")
        players(kind, Path(opt.players[1]))
    elif opt.dump:
        print(scan(), end="")
    else:
        require(
            TABLE.read_text(encoding="ascii") == scan(), "roster_history.tsv differs"
        )
        print("41 joins, 41 team switches and 25 removal bodies matched.")
