"""Check the outer soldier-count request, helper calls and queue order in original builds.

Run the actual soldier and effect tables. Supply empty team and appearance maps,
weak lookups, temporary vector storage and host services. Don't dispatch the queue.
"""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    arm64_const as arm,
    x86_const as x,
)
from desktop_history_vm import Image, source_groups, WEAK, LOOKUP, HIGH, MASK, BASE
from pending_fire_history import lookup, ids
from pending_state_history import END, NAME, q, rq, G, check_platform, check_producer
from team_key_history import first_calls
from removed_history import all_images, loaded, OWNER, RC, MAIN, STAGE, GS, VEC, SEEN
from roster_arm import captures, check_method
from roster_history import TeamTrace, contents, init, u32, DATA, LOCK, U32
from opening_history import extents, body, AND
from itch_reference import require
from ending_player import PROFILES

METHODS = [
    "set_player_num_soldiers",
    "add_soldier_to_player",
    "remove_soldier_from_player",
]
S, T, H, E, Q = [RC[k] for k in "STLEQ"]
TABLE = Path(__file__).resolve().parents[1] / "fixtures/soldier_count_history.tsv"
START = 0xFFFFFFFD
BASIS = 0x85671201
TRACE = "4156e2032274ec1eaae15cba5cf560c9fa16bac2c2e3fac688f54444b5362d84"


def sites(img):
    if img.names is None:
        pc = source_groups(img.tag, GS, {"count": [(370, 119), (371, 60)]})["count"]
        calls = first_calls(img, pc, 5)
        return [pc, calls[3][1], calls[4][1]]
    return [lookup(img, NAME + (k,)) for k in METHODS]


class Count(TeamTrace):
    def __init__(self, img):
        super().__init__(img)
        self.pc0, self.inc, self.dec = sites(img)
        self.cursor = None
        self.getters = {}
        # The outer vector is freed before any helper runs.
        self.free = first_calls(img, self.pc0, 3)[2][1]
        self.fourth = (
            arm.UC_ARM64_REG_X3
            if img.arm
            else x.UC_X86_REG_R9
            if img.win
            else x.UC_X86_REG_RCX
        )
        u = self.u
        u.hook_add(UC_HOOK_CODE, self.step)
        u.hook_add(UC_HOOK_MEM_WRITE, self.changed)
        u.hook_add(UC_HOOK_MEM_READ, self.watch, begin=G + 284, end=G + 288)

    def watch(self, u, t, p, n, v, _):
        require(p == G + 288 and n == 1, ("phase", hex(p), n))
        self.mark("phase")

    def changed(self, u, t, p, n, v, _):
        if BASE <= p < BASE + 0x20000:
            return
        require(
            n == 4
            and rq(u, S + 16) == MASK
            and u32(u, p) == self.next
            and v & U32 == (self.next + 1) & U32
            and self.cursor in (None, p),
            ("counter", hex(p), n, v),
        )
        self.mark("id")
        self.cursor = p
        self.next = (self.next + 1) & U32

    def mod(self, u, t, p, n, v, k):
        prev = rq(u, p)
        v &= MASK
        require(n == 8, "counter width")
        if p == RC[k]:
            require(prev == v + 1 and v in (1, 2), "drop")
            self.mark("drop" + k + str(v))
            return
        require(p == RC[k] + 16, "loan")
        if k == "Q" and v == 0:
            i = len(self.packets)
            require(rq(u, Q + (72 if self.stage else 48)) == i + 1, "queue")
            addr = STAGE + i * 72 if self.stage else MAIN + (31 + i) % 32 * 72
            tag = rq(u, addr) - HIGH
            data = bytes(u.mem_read(addr + 8, {14: 4, 15: 8, 56: 5}[tag]))
            self.packets.append((tag, data))
            self.mark(str(tag))
        b = self.prior if k == "S" else 0
        self.mark(
            {
                (b, b + 1): "+" + k,
                (b + 1, b): "-" + k,
                (0, MASK): ">" + k,
                (MASK, 0): "<" + k,
            }[(prev, v)]
        )

    def step(self, u, p, n, _):
        if self.step_mutex(u, p):
            return
        dst = self.called(p, n)
        if dst is None:
            return
        a, b, c = (u.reg_read(r) for r in self.args)
        if self.fault:
            self.stop_at_panic(p, dst, GS, a, b, c)
            if self.trace[-1:] == ["fail"]:
                return

        def skip(v=0):
            u.reg_write(self.ret, v)
            u.reg_write(self.pc, p + n)

        if dst in (self.inc, self.dec):
            if self.limit and len(self.before) == self.limit:
                require(dst == self.inc and b & U32 == self.arg and a == G, "prefix")
                self.mark("stop")
                u.emu_stop()
                return
            self.mark("inc" if dst == self.inc else "dec")
            require(
                a == G
                and b & U32 == self.arg
                and not self.heap
                and rq(u, S + 16) == self.prior,
                "nested arguments",
            )
            self.roles = iter("STLE" if dst == self.inc else "S")
            self.before.append((rq(u, S), len(self.packets)))
        elif a == G + 224:
            k = next(self.roles)
            require(
                self.getters.setdefault(k, dst) == dst
                and (self.img.names is None or dst in self.img.names[LOOKUP]),
                ("module", k),
            )
            self.mark("get" + k)
            addr = RC[k]
            if self.fault == "lookup":
                skip()
                return
            u.mem_write(addr, q(rq(u, addr) + 1))
            skip(addr)
        elif a == 16 and b == 4:
            require(not self.heap, "alloc")
            self.mark("alloc")
            self.heap = a
            skip(VEC)
        elif a == VEC and b == self.heap and c == 4:
            new = u.reg_read(self.fourth)
            if dst == self.free:
                self.mark("free")
                self.heap = 0
                skip()
            else:
                require(new == 2 * b, ("resize", hex(dst), new, b))
                self.mark("grow")
                self.heap = new
                skip(VEC)
        elif dst in self.copies:
            require(
                self.copies[dst] == "_memmove"
                and c == 72
                and MAIN <= a < STAGE + 32 * 72,
                "copy",
            )
            u.mem_write(a, bytes(u.mem_read(b, c)))
            skip(a)

    def trial(
        self,
        have,
        want,
        phase=1,
        server=1,
        lock=0,
        stage=False,
        prior=0,
        arg=OWNER,
        limit=0,
        fault=None,
    ):
        self.trace = []
        self.limit = limit
        self.fault = fault
        self.before = []
        self.packets = []
        self.locked = False
        self.heap = 0
        self.prior = prior
        self.next = 1 if self.cursor is None else START
        self.start = self.next
        self.stage = stage
        self.arg = arg
        self.roles = iter("S")
        u = self.u
        u.mem_write(BASE, bytes(0x14000))
        u.mem_write(G + 144, q(16, SEEN, 0))
        u.mem_write(G + 216, q(Q, WEAK))
        u.mem_write(G + 284, bytes([server, 0, lock, 3, phase]))
        for ptr in (S, T, H, E):
            u.mem_write(ptr, q(1, 1, prior if ptr == S else 0, ptr, Q, 0))
        u.mem_write(Q, q(6, 1, 0, 32, MAIN, 31, 0, 32, STAGE, 0, int(stage)))
        u.mem_write(T + 48, q(DATA))
        u.mem_write(DATA, q(2, 1, LOCK if self.mutex else 0, 0))
        for i in range(3):
            init(u, H + 48 + 48 * i, H + 0x800 + 0x180 * i, {})
        init(u, self.team, DATA + 0x800, {})
        init(u, E + 48, E + 0x800, {})
        m = {BASIS + j: arg for j in range(have)}
        m[123] = arg ^ 11
        m[998] = arg ^ 5
        init(u, S + 48, S + 0x800, m)
        self.roster = contents(u, S + 0x800, 4)
        if fault == "busy":
            u.mem_write(S + 16, q(MASK))
        if self.cursor:
            u.mem_write(self.cursor, ids([self.next]))
        # Poison both unused upper halves.
        u.reg_write(self.args[2], want | 0xBAD70000 << 32)
        self.invoke(self.pc0, arg | 0xAADDCCCC << 32)
        if fault:
            require(
                self.trace == ["phase", "getS", "fail"], ("panic", fault, self.trace)
            )
        else:
            require(
                (u.reg_read(self.pc) == END) == (not limit)
                and not self.locked
                and not self.heap,
                ("return", hex(u.reg_read(self.pc)), self.heap),
            )
        return " ".join(self.trace)


def trials():
    # Start with a real addition to locate the counter before seeding it.
    for have in range(7):
        for want in [1, 0, 2, 3, 4, 5, 6, 7, 8]:
            yield dict(have=have, want=want)
    for phase in range(8):
        for h, w in [(0, 3), (4, 1)]:
            for lock in range(2):
                yield dict(
                    have=h,
                    want=w,
                    server=0,
                    phase=phase,
                    lock=lock,
                    arg=0 if h else U32,
                )
    for want in (0, 5, 8):
        yield dict(have=5, want=want, prior=3, lock=1)
    yield dict(have=5, want=U32, limit=8)


def expected(r, mode, have, want, phase=1, arg=OWNER, limit=0, **_):
    trace = ["phase"]
    before, events, seen = [], [], []
    effects = {}
    if phase != 1:
        return trace, before, events, seen, effects

    def owners(n, defer=False):
        trace.append("+S")
        if n:
            trace.append("alloc")
            if n > 4:
                trace.append("grow")
            if not defer:
                trace.append("free")
        trace.append("-S")

    def send(kind, data):
        events.append((kind, data))
        trace.extend([">Q", str(kind), "<Q"])

    short = mode == "short"
    held = 1 if short else 2
    release = "dropS" + str(held)
    trace.append("getS")
    owners(have)
    if short:
        trace.append("dropS1")
    if mode == "cap":
        want = min(5, want)
    for _ in range(limit or abs(want - have)):
        before.append((held, len(events)))
        if have > want:
            trace.extend(["dec", "getS"])
            owners(have, True)
            victim = [k for k, v in r.roster.items() if v == arg][-1]
            seen.append(victim)
            send(14, ids([victim]))
            trace.extend(["free", release])
            continue
        trace.extend("inc getS getT getL getE".split())
        count = have + len(effects)
        owners(count)
        if count < 5:
            index = (r.start + len(effects)) & U32
            effects[index] = 1
            trace.extend([">S", "id"])
            send(15, ids([index, arg]))
            trace.extend("<S >T <T +L -L +L -L +L -L >E".split())
            send(56, ids([index]) + b"\x01")
            trace.append("<E")
        trace.extend(["dropE1", "dropL1", "dropT1", release])
    if limit:
        trace.append("stop")
    elif not short:
        trace.append("dropS1")
    return trace, before, events, seen, effects


def check_one(r, kw, stage, mode=""):
    record = r.trial(**kw, stage=stage)
    trace, before, events, seen, effects = expected(r, mode, **kw)
    where = r.img.tag, kw, stage
    require(r.trace == trace, (where, r.trace, trace))
    require(
        (r.before, r.packets) == (before, events),
        (where, r.before, r.packets, before, events),
    )
    arg = kw.get("arg", OWNER)
    u = r.u
    require(
        contents(u, S + 0x800, 4) == r.roster | dict.fromkeys(effects, arg),
        "soldier map",
    )
    require(contents(u, E + 0x800, 1) == effects, "effect map")
    require(contents(u, DATA + 0x800, 1) == {}, "team map")
    require(
        rq(u, G + 160) == len(seen)
        and bytes(u.mem_read(SEEN, 4 * len(seen))) == ids(seen),
        ("pending", where),
    )
    require(
        rq(u, Q + (48 if stage else 72)) == 0
        and rq(u, Q + (72 if stage else 48)) == len(events),
        "queue lengths",
    )
    require(
        all(rq(u, p) == 1 and rq(u, p + 16) == 0 for p in (T, E, H)), "nested lifetime"
    )
    require(
        rq(u, S) == 1 + int(bool(kw.get("limit")) and mode != "short")
        and rq(u, S + 16) == kw.get("prior", 0),
        "soldier lifetime",
    )
    require(u32(u, r.cursor) == (r.start + len(effects)) & U32, "id count")
    return f"{int(stage)} {record} " + ",".join(
        f"{tag}:{data.hex()}" for tag, data in events
    )


def pins(mode):
    if mode == "baseline":
        return [(849, 93), (850, 29)]
    line = {"original": 370, "early": 362}.get(mode, 861)
    return [(line, 119), (line + 1, 60)]


def check_requests(r):
    # Each Windows leaf compares the phase, then jumps straight to the helper or returns.
    for action, destination in (("add", r.inc), ("remove", r.dec)):
        key = NAME + (f"request_{action}_soldier",)
        start = lookup(r.img, key)
        branch = (destination - start - 13).to_bytes(4, "little", signed=True)
        want = bytes.fromhex("80 b9 20 01 00 00 01 0f 84") + branch + b"\xc3"
        require(bytes(r.u.mem_read(start, 14)) == want, (r.img.tag, key, hex(start)))


def measure(img, mode, path=AND):
    r = Count(img)
    if img.win:
        check_requests(r)
    size = extents(img, path)[r.pc0]
    calls, locs = body(img, r.pc0, size)
    wanted = pins(mode)
    require(
        sorted((a, b) for _, k, a, b in locs if k == "G") == wanted,
        (img.tag, mode, "locations", locs),
    )
    counts = [0, 0]
    records = []
    for kw in trials():
        if mode == "cap":
            kw.pop("limit", None)
        for stage in (False, True):
            records.append(check_one(r, kw, stage, mode))
            counts["limit" in kw] += 1
    for i, f in enumerate(("lookup", "busy")):
        r.trial(0, 1, fault=f)
        p, dst, a, b = r.notes[f]
        require((p, dst) in calls and (a, b) == wanted[i], (img.tag, f, p, dst, a, b))
    require(len(set(r.getters.values())) == 4 and len(r.notes) == 2, "lookup sites")
    return [
        hex(r.pc0),
        str(size),
        hex(r.inc),
        hex(r.dec),
        *map(str, counts),
        str(len(r.notes)),
        sha256("\n".join(records).encode()).hexdigest(),
    ]


def scan():
    rows = [
        "build\tarch\tentry\textent\tincrement\tdecrement\treturns\tprefixes\tpanic_sites\ttrace_sha256"
    ]
    for img in all_images():
        mode = "early" if isinstance(img, Image) and img.early else "original"
        row = measure(img, mode)
        require(
            row[4:7] == ["196", "2", "2"] and row[-1] == TRACE,
            ("count trace", img.tag, img.arch, row),
        )
        rows.append("\t".join([img.tag, img.arch, *row]))
    require(len(rows) == 42, "image set")
    return "\n".join(rows) + "\n"


WORDS = {
    "baseline": 114,
    "candidate": 115,
    "range": 114,
    "elif": 114,
    "narrow": 114,
    "short": 105,
    "cap": 117,
    "unit7": 115,
    "only": 115,
    "grouped": 115,
}
NORMALIZED = "a6f6eedd13f523cf58b8e058f25d8c61467220372d79e558bff2693b590d97ea"


def capture(path):
    return captures(path, lambda img: {"count": sites(img)[0]})["count"]


def check_arm(ref, path, mode):
    sample = capture(path)
    size = len(sample[2])
    require(len(ref[2]) == 115 and size == WORDS[mode], ("instructions", mode, size))
    if size != 115:
        print(mode, "different length", size)
        return
    words, calls, locations, targets, identical, digest = check_method(
        ref, sample, pins("original"), pins(mode)
    )
    require(
        (words, calls, locations, targets, digest) == (115, 11, 2, 10, NORMALIZED),
        ("normalized", mode, digest),
    )
    print(mode, identical, "exact words,", words, "after checking addresses", digest)


def players(profile, folder):
    suffix = ".dll" if profile == "win96" else ".so"
    modes = ["baseline", "candidate"]
    if profile == "arm96":
        modes += ["range", "elif", "narrow", "short", "cap", "unit7", "only", "grouped"]
    ref = capture(AND) if profile == "arm96" else None
    for mode in modes:
        path = folder / (mode + suffix)
        if ref is not None:
            check_arm(ref, path, mode)
        image = loaded(path)
        check_platform(image, profile, path)
        check_producer(profile, path.read_bytes())
        row = measure(image, mode, path)
        require(
            (row[-1] != TRACE) == (mode in ("short", "cap")), ("control", mode, row)
        )
        print(profile, mode, *row[:7], row[-1][:12])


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
            TABLE.read_text(encoding="ascii") == scan(),
            "soldier_count_history.tsv differs",
        )
        print(
            "41 guests, each with 196 returns, 2 bounded prefixes and 2 stops before panic."
        )
