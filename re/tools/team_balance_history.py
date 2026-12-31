"""Run team selection within the actual new-player request.

The roster harness supplies lookups, draws and storage. Monitor every occupied
bucket under the read guard and follow the selected team into the event queue.
"""

from argparse import ArgumentParser
from desktop_history import releases
from hashlib import sha256
from itertools import product
from pathlib import Path
from struct import unpack

from unicorn import (
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    UC_MEM_READ,
    arm64_const as arm,
    x86_const as x,
)
from roster_history import Roster, DATA, T, NAME, COLOR, rq, check_one, U32
from desktop_history_vm import images, source_groups, local_image
from pending_fire_history import lookup
from pending_state_history import check_platform, check_producer
from ending_player import PROFILES
from opening_history import AND, extents
from itch_reference import require

TYPES = ("graphwar_team_manager", "GraphwarTeamManager")
PICK = TYPES + ("get_most_empty_team",)
ADD = TYPES + ("add_to_team",)
FILE = b"src/graphwar_team_manager.rs"
CTRL = DATA + 0x800
TABLE = Path(__file__).resolve().parents[1] / "fixtures/team_balance.tsv"


def load(path):
    return local_image(path, path == AND, owners=(NAME, COLOR[:2], TYPES))


def expected_reads(slots, arm):
    """The x86 SIMD read appears as two eight-byte hooks in Unicorn."""
    group = 8 if arm else 16
    n = 0 if not slots else (slots[-1] // group + 1) * group
    return [(i, 8) for i in range(0, n, 8)]


class Trace(Roster):
    def __init__(self, img):
        super().__init__(img)
        self.data_lock = DATA + 16
        self.flag = DATA + (24 if self.mac else 17 if self.img.win else 20)
        self.select = False
        self.sites = {}
        self.u.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, self.watch, begin=DATA, end=CTRL + 63
        )

    def known(self, kind, p):
        require(self.sites.setdefault(kind, p) == p, (kind, p, self.sites[kind]))

    def held(self):
        return self.locked if self.mac else self.u.mem_read(self.data_lock, 1)[0] == 1

    def mark(self, k):
        if k == "+T":
            require(not self.select and not self.held(), "initial read guard")
            self.select = True
            if self.poison:
                self.u.mem_write(self.flag, b"\x01")
            self.ordered = [
                j for j, c in enumerate(self.u.mem_read(CTRL, 32)) if c < 128
            ]
            self.teams = []
            self.moves = []
            self.reads = []
        if k == "-T":
            require(not self.held() and self.select, "read guard lifetime")
            self.select = False
        super().mark(k)

    def watch(self, u, kind, addr, n, v, _):
        if not self.select:
            return
        pc = u.reg_read(self.pc)
        if kind != UC_MEM_READ:
            require(addr == self.data_lock and not self.mac, "unexpected write")
            self.moves.append((n, v))
        elif addr == self.flag:
            self.known("poison", pc)
            require(n == 1 and self.held(), "guard flag")
            self.actions.append("flag")
        elif addr == self.team + 24:
            self.known("len", pc)
            require(n == 8 and self.held(), "length")
            self.actions.append("len")
        elif CTRL - 256 <= addr < CTRL:
            require(
                self.held() and n == 1 and (CTRL - addr) % 8 == 4,
                (hex(addr), n, "value"),
            )
            self.known("byte", pc)
            self.teams.append((CTRL - addr) // 8)
            self.actions.append("value")
        elif addr >= CTRL:
            require(self.held(), "control bytes")
            self.reads.append((addr - CTRL, n))
            self.actions.append("group")

    def step_mutex(self, u, p):
        if self.select and p in self.mutex:
            self.moves.append(self.mutex[p])
        return super().step_mutex(u, p)

    def step(self, u, p, n, _):
        dst = self.called(p, n)
        if dst is not None:
            a, b, c = (u.reg_read(r) for r in self.args)
            if self.select:
                if a == T + 24:
                    self.known("call", (p, dst))
                if self.poison and b == 43:
                    msg = bytes(u.mem_read(a, b))
                    require(msg == b"called `Result::unwrap()` on an `Err` value", msg)
                    loc = (
                        u.reg_read(arm.UC_ARM64_REG_X4)
                        if self.img.arm
                        else rq(u, u.reg_read(self.sp) + 32)
                        if self.img.win
                        else u.reg_read(x.UC_X86_REG_R8)
                    )
                    file, size, line, col = unpack("<QQII", u.mem_read(loc, 24))
                    require(
                        size == len(FILE) and bytes(u.mem_read(file, size)) == FILE,
                        "location",
                    )
                    self.known("panic", (p, line, col))
                    self.mark("fail")
                    u.emu_stop()
                    return
            elif a == T + 24 and self.trace[-1:] == [">T"]:
                self.known("add", (p, dst))
                require(self.assigned is None and not self.held(), "assignment")
                self.assigned = (b & U32, c & 255)
        super().step(u, p, n, _)

    def case(self, a, b, poison=False):
        self.poison = poison
        self.assigned = None
        self.actions = []
        kw = dict(teams={i + 10: int(i >= a) for i in range(a + b)})
        if self.counter is not None:
            kw["seed"] = 1
        width = 1 if self.img.win else 4
        lock = (
            ["_pthread_mutex_lock", "_pthread_mutex_unlock"]
            if self.mac
            else [(width, 1), (width, 0)]
        )
        if poison:
            # Leave the real panic call and stack unwinding unexecuted.
            # The fall-through guard also prevents a subsequent color lookup.
            self.trial("join", **kw, fault="getC")
            require(
                self.actions == ["flag"]
                and self.select
                and self.held()
                and self.assigned is None
                and self.moves == lock[:1],
                "poison",
            )
            self.select = False
            return
        check_one(self, "join", kw, bool((a + b) % 2))
        require(self.moves == lock, ("guard", self.moves))
        require(
            len(self.ordered) == a + b and self.teams == self.ordered,
            ("order", self.teams, self.ordered),
        )
        require(
            self.reads == expected_reads(self.ordered, self.img.arm),
            ("groups", self.reads, self.ordered),
        )
        require(self.assigned == (1, int(b < a)), ("assigned", self.assigned))
        require(self.actions[:2] == ["flag", "len"], self.actions)
        return bytes([a, b, self.assigned[1], *self.teams])


def measure(img, path=AND, location=(107, 37)):
    t = Trace(img)
    records = [t.case(a, b) for a, b in product(range(12), repeat=2)]
    t.case(3, 2, True)
    s = t.sites
    start = t.entry["join"]
    assign, add = s["add"]
    caller, pick = s.get("call", (0, 0))
    panic, line, col = s["panic"]
    require((line, col) == location, ("poison location", line, col))
    sizes = extents(img, path)
    if img.names:
        require(lookup(img, ADD) == add, "team assignment")
        require((lookup(img, PICK) if PICK in img.names else 0) == pick, "choice site")
    else:
        expected = source_groups(
            img.tag, FILE, dict(add=[(89, 41), (91, 26)], pick=[location])
        )
        require(
            (add, pick) == (expected["add"], expected["pick"]), "unnamed Linux entries"
        )
    root = pick or start
    require(
        all(
            root <= p < root + sizes[root]
            for p in (s["poison"], s["len"], s["byte"], panic)
        ),
        "selector extent",
    )
    require(
        start < assign < start + sizes[start] and (not pick or start < caller < assign),
        "caller extent",
    )
    return (
        img.tag,
        img.arch,
        hex(start),
        hex(caller),
        hex(pick),
        hex(s["poison"]),
        hex(s["len"]),
        hex(s["byte"]),
        hex(panic),
        hex(assign),
        hex(add),
        len(records),
        sum(len(r) - 3 for r in records),
        sha256(b"".join(records)).hexdigest(),
    )


HEADER = "build arch request call selector poison_load length team_byte fail assign_call assign trials values picks_sha256".split()
INLINE = {("a60", "arm64"), ("m56", "arm64"), ("w53a", "x86_64")}


def validate(rows):
    targets = (
        {(k, "x86_64") for k in releases()}
        | {(k, "arm64") for k in releases() if k.startswith("m") and k != "m45"}
        | {("a60", "arm64")}
    )
    require(
        len(rows) == len(targets) == 41 and {(x[0], x[1]) for x in rows} == targets,
        "builds",
    )
    for row in rows:
        require(len(row) == len(HEADER) and row[-3:-1] == (144, 1584), "trials")
        request, call, pick, poison, length, value, fail, assign, add = map(
            lambda v: int(v, 16), row[2:11]
        )
        require(0 < request < assign and add > 0 and add != pick, "assignment")
        if row[:2] in INLINE:
            require(call == pick == 0 and request < poison < assign, "inlined")
        else:
            require(request < call < assign and pick and pick != request, "callee")
        require((pick or request) < poison < length < value < fail, "selection")
        require(len(row[-1]) == 64 and row[-1] == rows[0][-1], "selection trace")


def table():
    rows = [measure(load(AND))]
    rows.extend(measure(img) for img in images(apple_atomics=True))
    validate(rows)
    return "".join("\t".join(map(str, row)) + "\n" for row in [HEADER, *rows])


def player(profile, path, old=False):
    require(profile in (*PROFILES, "linux99"), "profile")
    img = load(path)
    check_producer(profile, path.read_bytes())
    check_platform(img, profile, path)
    row = measure(img, path, (184, 47) if old else (107, 37))
    require(
        row[-1] == TABLE.read_text("ascii").splitlines()[1].split("\t")[-1],
        "player trace",
    )
    print(profile, path.name, *row[3:5], *row[-3:-1])
    return row


def variants(profile):
    yield "candidate"
    yield "baseline"
    yield "early"
    if profile == "linux96":
        yield from ("pairs", "conditional", "unsigned", "size")
    elif profile == "arm96":
        yield from (
            "unit7",
            "rlib200",
            "mixed",
            "only",
            "plain7",
            "only200",
            "grouped",
            "oldgrouped",
        )


def players(profile, root):
    require(profile in PROFILES, "profile")
    for kind in variants(profile):
        path = root / (kind + (".dll" if profile == "win96" else ".so"))
        row = player(profile, path, kind in ("baseline", "oldgrouped"))
        require(
            (row[4] == "0x0") == (kind in ("grouped", "oldgrouped", "plain7")),
            ("selector", kind, row[4]),
        )


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__, allow_abbrev=False)
    choice = cli.add_mutually_exclusive_group(required=True)
    choice.add_argument("--check", action="store_true")
    choice.add_argument("--dump", action="store_true")
    choice.add_argument("--player", nargs=2, metavar=("PROFILE", "FILE"))
    choice.add_argument("--players", nargs=2, metavar=("PROFILE", "DIRECTORY"))
    args = cli.parse_args()
    if not __debug__:
        cli.error("run without -O")
    if args.player:
        player(args.player[0], Path(args.player[1]))
    elif args.players:
        players(args.players[0], Path(args.players[1]))
    elif args.dump:
        print(table(), end="")
    else:
        require(
            TABLE.read_bytes() == table().encode("ascii"), "team_balance.tsv differs"
        )
        print("41 builds, 5904 joins, 64944 team loads and 41 poison stops")
