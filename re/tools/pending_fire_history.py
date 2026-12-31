"""Follow a FunctionFire from server dispatch through pending removal to the client FIFO.

Only the first module lookup and imported system copies are substituted. A
preexisting loan stops at the call carrying the original panic location. Never
invoke the panic runtime. The reservations below keep the queue allocation-free.
"""

from argparse import ArgumentParser
from hashlib import sha256
from collections import Counter
from pathlib import Path
from struct import pack, unpack

import capstone as cs
from pending_state_history import (
    PROFILES,
    TM,
    check_platform,
    check_producer,
    measure,
    variant_signature,
    ADD,
    BUF,
    END,
    G,
    MEM,
    NAME,
    Q,
    SP,
    SRC,
    q,
    rq,
)
from desktop_history_vm import (
    BASE,
    EVENT,
    HANDLER,
    HIGH,
    LOOKUP,
    MASK,
    WEAK,
    Image,
    images,
    local_image,
    mac_copies,
    registers,
    target,
)
from itch_reference import REF, require
from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    UC_MEM_WRITE,
    arm64_const as arm,
)

REPORT = NAME + ("report_fired_function",)
TABLE = Path(__file__).resolve().parents[1] / "fixtures" / "pending_fire_history.tsv"
CLIENT_FILE = b"src/graphwar_remote_event_handler.rs"
GAME_FILE = b"src/graphwar_game_state_manager.rs"
ROSTER = (230, 7, 230, 9, 230)


def fire(who):
    return q(HIGH + 33) + pack("<I", who)


def ids(values):
    return pack("<" + "I" * len(values), *values)


def historical(img):
    return isinstance(img, Image) or img.tag == "a60"


def lookup(img, key):
    if img.names is None:
        return None
    (pc,) = img.names[key]
    return pc


def manager_conflict(busy, early):
    if busy == "game":
        return CLIENT_FILE, (618 if early else 620), 23
    require(busy == "queue", "unexpected loan")
    return GAME_FILE, (669 if early else 677), 26


class Report:
    def __init__(self, img):
        self.img = img
        self.u = u = img.vm
        self.pc, self.sp, self.ret, self.args = registers(img)
        self.entry = img.entry if isinstance(img, Image) else lookup(img, HANDLER)
        self.copies = mac_copies(img)
        self.md = (
            cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
            if img.arm
            else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        )
        self.md.detail = True
        self.ops = {}
        u.mem_map(BASE, 0x20000)
        u.hook_add(UC_HOOK_CODE, self.call)
        for start, end in (
            (EVENT, EVENT + 71),
            (G - 24, G + 96),
            (Q, Q + 87),
            (MEM, MEM + 31),
        ):
            u.hook_add(
                UC_HOOK_MEM_WRITE | UC_HOOK_MEM_READ, self.touch, begin=start, end=end
            )

    def mark(self, k):
        p = self.u.reg_read(self.pc)
        require(k not in self.trace, ("repeated", k, hex(p)))
        self.trace[k] = p

    def touch(self, u, op, p, n, v, _):
        write = op == UC_MEM_WRITE
        if EVENT <= p < EVENT + 72:
            if p == EVENT + 8 and not write:
                require(n == 4, "soldier width")
                self.mark("I")
            return
        if G - 24 <= p <= G + 96:
            if p == G - 8:
                require(n == 8, "game borrow")
                if not write:
                    self.mark("c" if "X" not in self.trace else "u")
                else:
                    require(v & MASK in (0, MASK), "game loan")
                    self.mark("X" if v else "U")
            elif p == G + 88:
                require(n == 8, "roster length")
                if not write:
                    self.mark("L")
                else:
                    require(v == len(self.remaining), "remaining")
                    self.mark("N")
            elif p == G - 24:
                if write:
                    require(v == 1 and n == 8, "last decrement")
                    self.mark("D")
                else:
                    self.mark("d")
            else:
                require(not write, ("unexpected state write", p - G, n))
            return
        if MEM <= p < MEM + 32:
            require(
                "L" in self.trace
                and (self.direct or "X" in self.trace)
                and "B" not in self.trace,
                "roster before loan or after queue",
            )
            return
        if p == Q + 16:
            require(n == 8, "queue borrow")
            if write:
                require(v & MASK in (0, MASK), "queue loan")
                self.mark("B" if v else "E")
            else:
                self.mark("b" if "B" not in self.trace else "e")
                if "B" not in self.trace:
                    self.check_roster()
        elif p in (Q + 48, Q + 72) and write:
            require(
                n == 8 and (p, v) == ((Q + 72, 1) if self.staged else (Q + 48, 2)),
                "queue counter",
            )
            self.mark("A")
        else:
            require(not write, ("unexpected queue write", p - Q, n))

    def check_roster(self):
        u = self.u
        require(u.mem_read(G + 72, 24) == q(8, MEM, len(self.remaining)), "vector")
        require(
            u.mem_read(MEM, len(self.remaining) * 4) == ids(self.remaining),
            "survivor order",
        )

    def panic(self, u, pc, dst, loc):
        addr, size, line, col = unpack("<QQII", u.mem_read(loc, 24))
        if self.img.tag.startswith("m") and addr >> 48 == 0x30:
            addr -= 0x30000000000000
        expected = manager_conflict(
            self.busy, isinstance(self.img, Image) and self.img.early
        )
        require(
            size == len(expected[0]) and u.mem_read(addr, size) == expected[0],
            "panic path",
        )
        if historical(self.img):
            require((line, col) == expected[1:], ("panic location", line, col))
        self.failure = (pc, dst, line, col)
        self.mark("!")
        u.emu_stop()

    def destination(self, u, pc, n):
        if pc not in self.ops:
            op = next(self.md.disasm(u.mem_read(pc, n), pc))
            self.ops[pc] = (
                target(u, op)
                if op.mnemonic in ("call", "bl")
                else op.op_str
                if op.mnemonic == "blr"
                else 0
            )
        dst = self.ops[pc]
        if isinstance(dst, str):
            return u.reg_read(getattr(arm, "UC_ARM64_REG_" + dst.upper()))
        return dst

    def call(self, u, pc, n, _):
        dst = self.destination(u, pc, n)
        if not dst:
            return
        a, b, c = map(u.reg_read, self.args)
        if not self.direct and "g" not in self.trace:
            require(
                a == WEAK and (self.img.names is None or dst in self.img.names[LOOKUP]),
                "lookup",
            )
            self.mark("g")
            self.get = dst
            if self.swap:
                u.mem_write(EVENT + 8, pack("<I", 7))
            u.reg_write(self.ret, G - 24)
            u.reg_write(self.pc, pc + n)
        elif (self.busy == "game" and "c" in self.trace) or (
            self.busy == "queue" and "b" in self.trace
        ):
            self.panic(u, pc, dst, a)
        elif a == G:
            require(
                lookup(self.img, REPORT) in (None, dst) and b & 0xFFFFFFFF == self.who,
                "report method",
            )
            self.mark("R")
            self.report = dst
        elif a == Q + 24:
            require(
                lookup(self.img, ADD) in (None, dst)
                and u.mem_read(b, 12) == fire(self.who),
                "add event",
            )
            self.mark("Q")
            self.add = dst
        elif dst in self.copies:
            require(
                c == 72
                and a == (SRC if self.staged else BUF)
                and u.mem_read(b, 12) == fire(self.who),
                "system copy",
            )
            u.mem_write(a, bytes(u.mem_read(b, c)))
            u.reg_write(self.ret, a)
            u.reg_write(self.pc, pc + n)
        else:
            require(
                "U" in self.trace and SP - 1024 <= a < SP and rq(u, a) == G - 24,
                ("unexpected call", hex(pc), hex(dst), hex(a)),
            )

    def run(
        self,
        roster=ROSTER,
        who=230,
        *,
        staged=False,
        busy=None,
        swap=False,
        direct=False,
    ):
        u = self.u
        self.trace = {}
        self.direct = direct
        require(not direct or (busy != "game" and not swap), "invalid direct case")
        self.failure = None
        self.get = self.report = self.add = 0
        self.swap, self.busy, self.staged, self.who = swap, busy, staged, who
        self.remaining = (
            roster if busy == "game" else tuple(s for s in roster if s != who)
        )
        old = fire(900) + bytes(60)
        blank = b"\xcc" * 72
        u.mem_write(G - 24, q(2, 1, MASK if direct else int(busy == "game")))
        u.mem_write(G + 216, q(Q, WEAK))
        u.mem_write(G + 72, q(8, MEM, len(roster)))
        u.mem_write(MEM, ids(roster).ljust(32, b"\xdd"))
        u.mem_write(G + 288, b"\2")
        u.mem_write(
            Q, q(2, 1, int(busy == "queue"), 2, BUF, 1, 1, 2, SRC, 0, int(staged))
        )
        u.mem_write(BUF, blank + old)
        u.mem_write(SRC, blank * 2)
        u.mem_write(EVENT, fire(who) + bytes(60))
        u.reg_write(self.sp, SP if self.img.arm else SP - 8)
        if self.img.arm:
            u.reg_write(arm.UC_ARM64_REG_LR, END)
        else:
            u.mem_write(SP - 8, q(END))
        args = (G, who, 0) if direct else (EVENT, 0, WEAK)
        entry = lookup(self.img, REPORT) if direct else self.entry
        for r, v in zip(self.args, args, strict=True):
            u.reg_write(r, v)
        u.emu_start(entry, END, count=6000)
        require((self.failure is not None) == bool(busy), "expected loan result")
        if not busy:
            require(u.reg_read(self.pc) == END, "no return")
        self.check_roster()
        require(
            u.mem_read(G - 24, 24)
            == q(
                2 if busy or direct else 1,
                1,
                1 if busy == "game" else MASK if busy == "queue" or direct else 0,
            ),
            "manager count",
        )
        fifo = not busy and not staged
        staged_write = not busy and staged
        require(
            u.mem_read(Q, 88)
            == q(
                2,
                1,
                int(busy == "queue"),
                2,
                BUF,
                1,
                1 + fifo,
                2,
                SRC,
                int(staged_write),
                int(staged),
            ),
            "queue header",
        )
        require(
            u.mem_read(BUF + 72, 72) == old and u.mem_read(SRC + 72, 72) == blank,
            "prior event",
        )
        for p, changed in ((BUF, fifo), (SRC, staged_write)):
            expected = fire(who) if changed else blank
            require(u.mem_read(p, len(expected)) == expected, "payload")
        return "".join(self.trace)


def expected(kind, *, busy=None, no_write=False, preload_drop=None):
    # Loading the roster and reading the strong count can move independently.
    if preload_drop is None:
        preload_drop = kind == "preload"
    if busy == "game":
        return "Igc!"
    order = {"report": "XRL", "inline": "XL", "preload": "LX"}[kind]
    prefix = "Igc" + order + ("" if no_write else "N") + "b"
    return prefix + ("!" if busy else "BQAeE" + ("udUD" if preload_drop else "uUdD"))


def verify(r, kind, early, *, preload_drop=None):
    # Vary the queue and roster separately. Check no-op writes as well as final bytes.
    def case(**opts):
        t = r.run(**opts)
        touched = opts.get("who", 230) in opts.get("roster", ROSTER)
        require(
            t
            == expected(
                kind,
                busy=opts.get("busy"),
                no_write=not touched and not early,
                preload_drop=preload_drop,
            ),
            (r.img.tag, opts, t),
        )
        return t

    case()
    sites = r.trace.copy()
    get, report, add = r.get, r.report, r.add
    miss = staged_at = None
    for opts in (
        {"swap": True},
        {"staged": True},
        {"roster": ()},
        {"roster": (7, 9, 7)},
        {"roster": (230, 230)},
        {"roster": (0xFFFFFFFF, 0, 1), "who": 0xFFFFFFFF},
    ):
        case(**opts)
        require((r.get, r.report, r.add) == (get, report, add), "different dispatch")
        missed = opts.get("who", 230) not in opts.get("roster", ROSTER)
        if missed:
            require(miss in (None, r.trace["b"]), "empty and absent")
            miss = r.trace["b"]
        if opts.get("staged"):
            staged_at = r.trace["A"]
        changed = {k for k, p in r.trace.items() if p != sites[k]}
        alternate = not early and (opts.get("staged") or missed)
        require(
            changed == ({"b" if missed else "A"} if alternate else set()),
            ("site changes", opts, changed),
        )

    failures = []
    for b in ("game", "queue"):
        case(busy=b)
        require(
            r.get == get and all(sites[k] == p for k, p in r.trace.items() if k != "!"),
            ("conflict", b),
        )
        failures.extend(r.failure)
    require(miss and staged_at, "coverage")
    # The no-hit path may have its own queue check. The conflict still goes
    # to the same panic location without acquiring the queue.
    case(roster=(7, 9), busy="queue")
    require(
        r.trace["b"] == miss and tuple(failures[-4:]) == r.failure, "absent ID conflict"
    )
    return (
        (
            r.entry,
            sites["I"],
            sites["g"],
            get,
            sites["c"],
            sites["X"],
            sites.get("R", 0),
            report,
            sites["L"],
            sites["N"],
            sites["b"],
            sites["Q"],
            add,
            sites["A"],
            sites["E"],
            sites["U"],
            sites["D"],
            miss,
            staged_at,
        ),
        tuple(failures),
    )


def detached(r, entry, early, normal, fail):
    # Run the named body independently even when the dispatcher has inlined it.
    queue = normal[12]
    names = ["L", "N", "b", "Q", "A", "E"]
    for opts in (
        {},
        {"roster": ()},
        {"roster": (9, 7)},
        {"staged": True},
        {"busy": "queue"},
    ):
        trace = r.run(direct=True, **opts)
        miss = "roster" in opts
        body = "L" + ("" if miss and not early else "N") + "b"
        require(trace == body + ("!" if r.busy else "BQAeE"), ("direct", trace))
        require(r.add == (0 if r.busy else queue), "queue target")
        if not opts:
            saved = dict(r.trace)
        if r.busy:
            require(r.failure[1:] == fail[-3:], "direct queue conflict")
    equal = saved["L"] == normal[8]
    require(equal == (normal[7] == entry), "dispatch vs named body")
    if equal:
        require(
            [saved[k] for k in names] == [normal[i] for i in (8, 9, 10, 11, 13, 14)],
            "observed method sites",
        )
    return entry, saved["L"], saved["Q"]


def original_route(tag):
    # In these slices the dispatcher calls the reporting method before enqueue.
    return (
        "report" if tag in ("a60", "l53a", "l56", "m53a", "m53b", "m54") else "inline"
    )


def row(img):
    k = original_route(img.tag)
    early = isinstance(img, Image) and img.early
    r = Report(img)
    pcs, fail = verify(r, k, early)
    game, target1, l1, c1, queue, target2, l2, c2 = fail
    named = (0, 0, 0)
    if img.names is not None:
        visible = img.win or k == "report"
        require(bool(img.names.get(REPORT)) == visible, ("named method", img.tag))
        if visible:
            named = detached(r, lookup(img, REPORT), early, pcs, fail)
    return "\t".join(
        (
            img.tag,
            img.arch,
            k,
            "store" if early else "skip",
            *(
                hex(p) if p else "-"
                for p in (*pcs, game, target1, queue, target2, *named)
            ),
            f"{l1}:{c1}",
            f"{l2}:{c2}",
        )
    )


HEADER = (
    "build arch path no_match_length handler input lookup lookup_target check acquire "
    "report_call report_target first_length update_length check_queue add_call add_target "
    "queue_length release_queue release_game decrement no_match_check staged_length conflict_game game_panic "
    "conflict_queue queue_panic named_report named_length named_add_call handler_location manager_location"
)


def original_lines():
    seen = set()
    yield "\t".join(HEADER.split())
    for img in images():
        key = img.tag, img.arch
        require(key not in seen, ("duplicate", key))
        seen.add(key)
        yield row(img)
    require(
        Counter(k[0] for k, _ in seen) == {"l": 11, "w": 10, "m": 19}
        and len({k for k, _ in seen}) == 31,
        "desktop packages",
    )
    from pending_boundaries import methods, relevant

    path = REF / "steam/android-2.0.60/libgraphwarrust.so"
    android = loaded(path, True)
    symbols, style = methods(path)
    sizes = relevant(symbols)
    require(
        style == "legacy"
        and tuple(len(sizes[k]) for k in "HQRS") == (11116, 276, 236, 652),
        "original dispatch, queue, report and state extents",
    )
    yield row(android)


def loaded(path, android=False, crate="gw2_rebuild"):
    return local_image(
        path, android, owners=(NAME, ADD[:2], TM[:2], HANDLER[:2]), player_crate=crate
    )


def check_layout(path, video, crate, kind):
    # Isolate crate spelling and Cargo outputs at the target API/NDK/rustc.
    from pending_boundaries import methods, relevant

    data = path.read_bytes()
    check_producer("arm96", data)
    require((b"\0WelsCreateSVCEncoder\0" in data) == video, "video library")
    syms, style = methods(path)
    r = relevant(syms)
    require(style == "legacy" and "R" not in r, "expected inline report")
    widths = tuple(len(r[k]) for k in "HQS")
    require(
        widths == ((11216 if kind == "both" else 11124), 284, 612),
        ("crate type", widths),
    )
    img = loaded(path, crate=crate)
    check_platform(img, "arm96", path)
    verify(Report(img), "preload", False)
    require(
        measure(loaded(path, crate=crate))[0] == variant_signature("arm96", "argument"),
        "state writes",
    )
    print(sha256(data).hexdigest(), path.name, *widths, "preload")


def check_directory(flavor, folder):
    require(flavor in ("plain", "video"), "flavor")
    require(
        (folder / "source/Cargo.toml").is_file()
        and not (folder / "source/re").exists(),
        "standalone export",
    )
    cases = [
        (folder / f"{name}-{kind}.so", name, kind)
        for name in ("gw2_rebuild", "graphwarrust")
        for kind in ("both", "cdylib")
    ]
    require(all(path.is_file() for path, _, _ in cases), "missing Android product")
    for path, name, kind in cases:
        check_layout(path, flavor == "video", name, kind)


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check",
        action="store_true",
        help="Execute 40 desktop slices and the Android release.",
    )
    mode.add_argument(
        "--layout",
        nargs=2,
        metavar=("FLAVOR", "DIR"),
        help="Check a plain or video Android build directory.",
    )
    mode.add_argument(
        "--players",
        type=Path,
        metavar="DIR",
        help="Exercise the seven ordinary argument builds from pending_state_build.sh.",
    )
    args = parser.parse_args()
    if args.layout:
        flavor, directory = args.layout
        check_directory(flavor, Path(directory))
    elif args.players:
        for profile in PROFILES:
            folder = args.players / profile
            library = folder / ("argument.dll" if profile == "win96" else "argument.so")
            check_producer(profile, library.read_bytes())
            img = loaded(library)
            check_platform(img, profile, library)
            kind = "report" if img.win else ("preload" if img.arm else "inline")
            sites, _ = verify(Report(img), kind, False)
            print(profile, kind, *(hex(p) for p in sites[5:9]))
    else:
        lines = list(original_lines())
        require(
            len(lines) == 42
            and "\n".join(lines) + "\n" == TABLE.read_text(encoding="ascii"),
            "pending_fire_history.tsv differs",
        )
        print("41 slices x 10 dispatches. 17 named bodies x 5 direct calls.")


if __name__ == "__main__":
    main()
