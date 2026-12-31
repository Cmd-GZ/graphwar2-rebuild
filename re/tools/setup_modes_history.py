"""Exercise the four setup mode requests and the unconditional lock setter.

Provide weak-module responses and uncontended platform locks. Keep the
guest's temporary borrows, field accesses and queue implementation.
"""

from argparse import ArgumentParser
from itertools import product
from hashlib import sha256
from pathlib import Path
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ
from unicorn import arm64_const as arm, x86_const as x
from desktop_history_vm import BASE, WEAK, HIGH, LOOKUP, MASK, Image, source_groups
from itch_reference import require
from pending_fire_history import lookup
from pending_state_history import q, rq, END, G, NAME, check_platform, check_producer
from removed_history import GS, MAIN, STAGE, RC, loaded, all_images
from roster_history import TeamTrace, DATA, LOCK
from opening_history import extents, AND
from ending_player import PROFILES

TABLE = Path(__file__).resolve().parents[1] / "fixtures/setup_modes_history.tsv"
M, T, Q = [RC[k] for k in "ETQ"]
MM = b"src/graphwar_mode_manager.rs"
TM = b"src/graphwar_turn_manager.rs"
STEPS = dict(
    axis=(3, 0, 1, 2),
    function=(1, 0),
    turn=(1, 0),
    time=(1, 2, 3, 4, 5, 0),
    lock=(0, 1),
)
TAGS = dict(axis=45, function=46, turn=47, time=48, lock=69)


def locs(k, early=False):
    off = -8 if early else 0
    if k == "lock":
        return [(454 + off, 26)]
    base = 393 + 11 * list(STEPS).index(k) + off
    return [(base, 113), (base + 1, 99 if k == "function" else 91), (base + 2, 30)]


def methods(img):
    if img.names is None:
        return source_groups(img.tag, GS, {k: locs(k) for k in STEPS})
    names = {
        k: NAME + (("set_lock" if k == "lock" else "request_" + k + "_mode_change"),)
        for k in STEPS
    }
    return {
        k: lookup(img, v) for k, v in names.items() if k != "lock" or v in img.names
    }


class Modes(TeamTrace):
    def __init__(self, img):
        super().__init__(img)
        self.entries = methods(img)
        self.fields = dict(
            axis=M + 49,
            function=M + 50,
            time=M + 48,
            turn=DATA + (120 if self.mac else 112),
            lock=G + 286,
        )
        self.modules = {}
        self.poison = DATA + (24 if self.mac else 17 if self.img.win else 20)
        u = self.u
        u.hook_add(UC_HOOK_CODE, self.step)
        u.hook_add(UC_HOOK_MEM_READ, self.read, begin=G + 284, end=G + 288)
        u.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=G + 286, end=G + 286)
        for lo, hi in ((M + 48, M + 50), (self.fields["turn"], self.fields["turn"])):
            u.hook_add(UC_HOOK_MEM_READ, self.read, begin=lo, end=hi)
            u.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=lo, end=hi)
        for off in (48, 72):
            u.hook_add(
                UC_HOOK_MEM_WRITE, self.published, begin=Q + off, end=Q + off + 7
            )

    def published(self, u, t, p, n, v, _):
        require(
            n == 8
            and v == 1
            and p == Q + (72 if self.stage else 48)
            and rq(u, Q + 16) == MASK,
            "length",
        )
        self.mark("publish")

    def read(self, u, t, p, n, v, _):
        require(
            n == 1 and p in (self.fields[self.k], G + 288),
            ("field read", hex(p), self.k, n),
        )
        self.mark("phase" if p == G + 288 else "read")

    def write(self, u, t, p, n, v, _):
        require(
            n == 1 and p == self.fields[self.k] and v & 255 == self.want,
            ("write", self.k, hex(p), n, v),
        )
        self.mark("write")

    def mod(self, u, t, p, n, v, key):
        k = "M" if key == "E" else key
        old = rq(u, p)
        v &= MASK
        require(n == 8, "width")
        if p == RC[key]:
            require(old == 2 and v == 1, "release")
            self.mark("drop" + k)
            return
        require(p == RC[key] + 16, "borrow field")
        if key == "T" and self.fault in ("getter", "setter") and v in (1, MASK):
            # Poison just the requested lock acquisition, keeping the getter live
            # when exercising the setter. This does not simulate a racing thread.
            if (self.fault == "getter") == ("read" not in self.trace):
                u.mem_write(self.poison, b"\x01")
        if key == "Q" and v == 0:
            addr = STAGE if self.stage else MAIN + 7 * 72
            data = bytes(u.mem_read(addr, 9))
            require(
                data == q(HIGH + TAGS[self.k]) + bytes([self.want]),
                ("payload", self.k, data.hex()),
            )
            self.packet = data
        self.mark(
            {
                (0, 1): "+",
                (1, 0): "-",
                (0, 0): "=",
                (0, MASK): ">",
                (MASK, 0): "<",
                (2, 2): "=",
                (2, 3): "+",
                (3, 2): "-",
            }[(old, v)]
            + k
        )

    def step(self, u, p, n, _):
        if self.step_mutex(u, p):
            return
        dst = self.called(p, n)
        if dst is None:
            return
        a, b, c = (u.reg_read(r) for r in self.args)
        if self.fault in ("getter", "setter"):
            # A stale fifth argument can still name the getter at the setter call.
            msg = b"called `Result::unwrap()` on an `Err` value"
            if b == len(msg) and u.mem_read(self.poison, 1) == b"\x01":
                require(u.mem_read(a, b) == msg, "unwrap")
                addr = (
                    u.reg_read(arm.UC_ARM64_REG_X4)
                    if self.img.arm
                    else rq(u, u.reg_read(self.sp) + 32)
                    if self.img.win
                    else u.reg_read(x.UC_X86_REG_R8)
                )
                self.stop_at_panic(p, dst, TM, addr)
                require(self.trace[-1] == "fail", "turn panic location")
                self.failure = (TM, *self.notes[self.fault][2:])
                return
        elif self.fault:
            for file in (GS, MM, TM):
                self.stop_at_panic(p, dst, file, a, b, c)
                if self.trace[-1:] == ["fail"]:
                    self.failure = (file, *self.notes[self.fault][2:])
                    return
        if a == G + 224:
            ptr = T if self.k == "turn" else M
            require(
                self.modules.setdefault(ptr, dst) == dst
                and (self.img.names is None or dst in self.img.names[LOOKUP]),
                "lookup",
            )
            require(rq(u, ptr) == 1, "Rc")
            self.mark("get")
            if self.fault == "lookup":
                u.reg_write(self.ret, 0)
            else:
                u.mem_write(ptr, q(2))
                u.reg_write(self.ret, ptr)
            u.reg_write(self.pc, p + n)
        elif dst in self.copies:
            require(
                self.copies[dst] == "_memmove"
                and c == 72
                and a in (STAGE, MAIN + 7 * 72),
                "copy",
            )
            u.mem_write(a, bytes(u.mem_read(b, c)))
            u.reg_write(self.ret, a)
            u.reg_write(self.pc, p + n)

    def trial(self, k, initial, phase=1, server=1, lock=0, stage=False, fault=None):
        self.k = k
        self.trace = []
        self.failure = None
        self.fault = fault
        self.stage = stage
        self.locked = False
        self.packet = b""
        self.want = STEPS[k][initial]
        u = self.u
        u.mem_write(BASE, bytes(0x12000))
        u.mem_write(G + 216, q(Q, WEAK))
        u.mem_write(G + 284, bytes([server, 0, lock, 3, phase]))
        for p in (M, T):
            u.mem_write(p, q(1, 1, 0, p, Q, WEAK))
        u.mem_write(T + 48, q(DATA))
        u.mem_write(DATA, q(2, 1, LOCK if self.mac else 0, 0))
        u.mem_write(Q, q(4, 1, 0, 8, MAIN, 7, 0, 8, STAGE, 0, int(stage)))
        if k != "lock":
            u.mem_write(self.fields[k], bytes([initial]))
        if fault == "queue":
            u.mem_write(Q + 16, q(MASK))
        if fault in ("busy", "shared", "full"):
            u.mem_write(
                (T if k == "turn" else M) + 16,
                q(dict(busy=MASK, shared=2, full=HIGH - 1)[fault]),
            )
        self.invoke(self.entries[k], initial)
        if fault:
            require(self.failure is not None, ("no failure", self.trace))
        else:
            require(
                u.reg_read(self.pc) == END and not self.locked,
                ("no return", hex(u.reg_read(self.pc))),
            )


BASELINE = {
    "axis": [(886, 90), (887, 43), (888, 15)],
    "function": [(897, 90), (898, 32), (902, 15)],
    "turn": [(934, 98), (935, 32), (939, 15)],
    "time": [(948, 90), (949, 43), (950, 15)],
    "lock": [(957, 14)],
}
WRITE_FILES = dict(axis=MM, function=MM, turn=TM, time=MM)
QUEUES = dict(axis=79, function=97, turn=161, time=113)
OLD_QUEUES = dict(axis=125, function=135, turn=225, time=145)


def pins(k, mode):
    if mode == "baseline":
        g = BASELINE[k]
        writer = (OLD_QUEUES.get(k), 14)
    elif mode in ("original", "early"):
        g = locs(k, mode == "early")
        writer = (QUEUES.get(k), 26)
    else:
        if k == "lock":
            g = [(927 if mode == "same" else 926, 26)]
        else:
            g = [(line + 489, col) for line, col in locs(k)]
        m = {"axis": 123, "function": 141, "turn": 224, "time": 157}
        if mode == "after":
            m["axis"] -= 1
        writer = (m.get(k), 26)
    return [(GS, *loc) for loc in g] + (
        [] if k == "lock" else [(WRITE_FILES[k], *writer)]
    )


def expected(k, mode, phase, fault, unchanged):
    if k == "lock":
        start = ["read"] if mode == "same" else []
        if unchanged and start:
            return start
        return start + ["write"] + (["fail"] if fault else [">Q", "publish", "<Q"])
    trace = ["phase"]
    if phase != 1:
        return trace
    trace.append("get")
    if fault in ("lookup", "busy", "full") or (fault == "shared" and mode == "mut"):
        return trace + ["fail"]
    if k == "turn":
        if fault == "getter":
            return trace + [">T" if mode == "mut" else "+T", "fail"]
        trace += (">T read <T" if mode == "mut" else "+T read -T").split()
    elif k in ("axis", "time") and mode not in ("baseline", "mut"):
        trace.append("read")
        if mode != "lookup":
            trace.append("=M")
    if fault == "shared":
        return trace + ["fail"]
    if k != "turn" and "read" not in trace:
        trace.append("read")
    handle = "T" if k == "turn" else "M"
    trace.append(">" + handle)
    if fault == "setter":
        return trace + ["fail"]
    after = mode == "after" and k == "axis"
    if not after:
        trace.append("write")
    if fault == "queue":
        return trace + ["fail"]
    trace.append(">Q")
    if k == "turn":
        trace.append("read")
    trace.append("publish")
    if after:
        trace.append("write")
    return trace + ["<Q", "<" + handle, "drop" + handle]


def check_trial(r, k, mode, n, phase, server, lock, stage, fault=None):
    r.trial(k, n, phase, server, lock, stage, fault)
    u = r.u
    trace = expected(k, mode, phase, fault, n == lock)
    require(
        r.trace == trace,
        ("order", r.img.tag, r.img.arch, mode, k, n, phase, fault, r.trace, trace),
    )
    old = lock if k == "lock" else n
    want = r.want if "write" in trace else old
    require(u.mem_read(r.fields[k], 1) == bytes([want]), "final field")
    length = int("publish" in trace)
    require(
        rq(u, Q + (72 if stage else 48)) == length
        and rq(u, Q + (48 if stage else 72)) == 0,
        "queues",
    )
    require(bool(r.packet) == bool(length), "packet")
    if fault in ("getter", "setter"):
        original = mode in ("original", "early")
        site = (
            (172 if original else 232 if mode == "baseline" else 235, 26)
            if fault == "getter"
            else (159 if original else 222, 41)
        )
        require(r.failure == (TM, *site), (mode, fault, r.failure))
    elif fault:
        i = {
            "lookup": 0,
            "busy": 1,
            "full": 1,
            "shared": 1 if mode == "mut" else 2,
            "queue": -1,
        }[fault]
        require(
            r.failure == pins(k, mode)[i],
            (r.img.tag, mode, k, fault, r.failure, pins(k, mode)[i]),
        )
    else:
        require(
            all(rq(u, addr) == 1 and rq(u, addr + 16) == 0 for addr in (M, T))
            and rq(u, Q + 16) == 0,
            "lifetime",
        )
    return str(stage) + " " + " ".join(trace) + " " + r.packet.hex()


def examine(img, mode, path=AND):
    r = Modes(img)
    require(r.entries.keys() >= STEPS.keys() - {"lock"}, "missing mode")
    sizes = extents(img, path)
    out = {}
    for k, pc in r.entries.items():
        records = []
        sent = 0
        for n, phase, server, lock, stage in product(
            range(len(STEPS[k])), range(8), range(2), range(2), range(2)
        ):
            records.append(check_trial(r, k, mode, n, phase, server, lock, stage))
            sent += bool(r.packet)
        count = len(records)
        faults = (
            ["queue"] if k == "lock" else ["lookup", "busy", "full", "shared", "queue"]
        )
        if k == "turn":
            faults.extend(["getter", "setter"])
        for f, stage in product(faults, range(2)):
            records.append(check_trial(r, k, mode, 1, 1, 1, 0, stage, f))
        out[k] = (
            hex(pc),
            str(sizes[pc]),
            str(count),
            str(sent),
            str(len(records) - count),
            sha256("\n".join(records).encode()).hexdigest(),
        )
    require(len(set(r.modules.values())) == 2, "lookup roles")
    return out


DIFFERENCES = {
    "baseline": {"axis", "time"},
    "lookup": {"axis", "time"},
    "mut": {"axis", "time", "turn"},
    "after": {"axis"},
    "same": {"lock"},
}


def scan():
    rows = [
        "build\tarch\toperation\tentry\textent\treturns\tpackets\tstops\ttrace_sha256"
    ]
    locks = 0
    first = {}
    count = 0
    for img in all_images():
        mode = "early" if isinstance(img, Image) and img.early else "original"
        result = examine(img, mode)
        locks += "lock" in result
        count += 1
        for k, record in result.items():
            require(
                first.setdefault(k, record[2:]) == record[2:], ("trace", img.tag, k)
            )
            rows.append("\t".join([img.tag, img.arch, k, *record]))
    require(count == 41 and locks == 23 and len(rows) == 188, "method counts")
    return "\n".join(rows) + "\n"


def variants(profile):
    out = ["baseline", "candidate"]
    if profile == "arm96":
        out += ["lookup", "mut", "same", "after", "only", "unit7", "grouped"]
    return out


def players(profile, folder):
    reference = {}
    for row in TABLE.read_text(encoding="ascii").splitlines():
        tag, _, k, *fields = row.split("\t")
        if tag == "a60":
            reference[k] = fields[-1]
    require(reference.keys() == STEPS.keys(), "Android reference")
    suffix = ".dll" if profile == "win96" else ".so"
    for mode in variants(profile):
        path = folder / (mode + suffix)
        img = loaded(path)
        check_platform(img, profile, path)
        check_producer(profile, path.read_bytes())
        out = examine(img, mode, path)
        require(out.keys() == reference.keys(), (mode, "method set"))
        diff = {k for k, rec in out.items() if rec[-1] != reference[k]}
        require(diff == DIFFERENCES.get(mode, set()), (mode, "controls", diff))
        print(
            profile,
            mode,
            "lengths",
            [int(r[1]) for r in out.values()],
            "trace differences",
            sorted(diff),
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
            TABLE.read_text(encoding="ascii") == scan(),
            "setup_modes_history.tsv differs",
        )
        print("41 images, 164 mode requests and 23 lock entries matched.")
