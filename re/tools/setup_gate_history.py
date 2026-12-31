"""Check setup_and_start_game before either level generation or turn initialization.

Supply a weak lookup result per handle and two fixed callback boxes. Observe
guest occupancy scans, get_team, decisions and the lifetime across both calls.
"""

from argparse import ArgumentParser
from csv import DictReader
from functools import cache
from hashlib import sha256
from json import loads
from pathlib import Path
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ
from desktop_history_vm import (
    BASE,
    MASK,
    LOOKUP,
    WEAK,
    Image,
    source_groups,
    local_image,
    arm,
    x,
    images,
)
from itch_reference import require
from roster_history import TeamTrace, DATA, LOCK, init, u32
from revival_history import init_table
from removed_history import GS, RC, ORIGINAL
from pending_state_history import NAME, G, q, rq, END, check_platform, check_producer
from pending_fire_history import lookup
from opening_history import body, extents, AND
from ending_player import PROFILES

PINS = [(458, 105), (459, 111), (460, 109), (465, 43), (466, 32), (473, 41), (474, 32)]
SETUP = NAME + ("setup_and_start_game",)
TEAM = ("graphwar_team_manager", "GraphwarTeamManager")
GEN = ("graphwar_level_generator", "GraphwarLevelGenerator")
TABLE = Path(__file__).resolve().parents[1] / "fixtures/setup_gate_history.tsv"
M, S, T, Q = [RC[k] for k in "TSPQ"]
ROLES = {"M": M, "S": S, "T": T}
BUCKETS = (2, 6, 18, 29)
SS, TT, BOX, REM = [BASE + i * 4096 for i in (8, 9, 10, 11)]


def loaded(path):
    return local_image(path, path == AND, owners=(NAME, TEAM, GEN))


def entries():
    yield from images(apple_atomics=True)
    yield loaded(AND)


@cache
def anchors(name):
    with ORIGINAL.with_name(name + "_history.tsv").open(encoding="ascii") as f:
        return {(r["build"], r["arch"]): r for r in DictReader(f, delimiter="\t")}


def sites(img, path):
    # Unnamed Linux slices share both the opening and survival lookups.
    dbg = img.tag in ("l45", "m45", "w45")
    if img.names is not None:
        entry = lookup(img, SETUP)
    else:
        entry = source_groups(img.tag, GS, {SETUP: PINS})[SETUP]
    sizes = extents(img, path)
    calls, locs = body(img, entry, sizes[entry])
    weak = [t for _, t in calls[:3]]
    if img.names is not None:
        start = lookup(img, NAME + ("start_game",))
        get = lookup(img, TEAM + ("get_team",))
        require(set(weak) <= set(img.names[LOOKUP]), "weak calls")
        gen = next(
            t
            for _, t in calls
            if any(
                t in img.names.get(GEN + (k,), ())
                for k in ("generate_level", "generate_level_custom")
            )
        )
    else:
        key = (img.tag, img.arch)
        old = anchors("survival")[key]
        reset = anchors("opening")[key]
        start = int(reset["start"], 16)
        get = int(old["get_team"], 16)
        alive = int(reset["revive"], 16)
        more = body(img, alive, sizes[alive])[0]
        require(
            weak == [int(old["lookup_team"], 16), more[1][1], more[3][1]],
            "related lookups",
        )
        [at] = [i for i, (_, t) in enumerate(calls) if t == start]
        require(at in (9, 14), "start site")
        gen = calls[12 if at == 14 else 8][1]
    [at] = [i for i, (_, t) in enumerate(calls) if t == gen]
    custom = (
        at == 12
        and len(calls) > 15
        and calls[14][1] == start
        and calls[13][1] == calls[15][1]
    )
    require(
        len(set(weak)) == 3 and len(locs) == 7 and all(k == "G" for _, k, _, _ in locs),
        "shape",
    )
    if dbg:
        require(
            calls[3][1] == calls[5][1] and calls[4][1] == calls[6][1] == get,
            "debug calls",
        )
    if custom:
        require(
            calls[8][1] == calls[10][1] and calls[9][1] == calls[11][1],
            "callback boxes",
        )
    return entry, sizes[entry], weak, get, gen, start, custom, calls, locs, dbg


class Gate(TeamTrace):
    def __init__(self, img, path):
        super().__init__(img)
        (
            self.entry,
            self.size,
            self.weak,
            self.get,
            self.gen,
            self.start,
            self.custom,
            calls,
            self.location,
            dbg,
        ) = sites(img, path)
        self.debug = calls[3][1] if dbg else None
        self.boxes = {}
        if self.custom:
            self.boxes = {
                calls[i][1]: role
                for i, role in ((8, "shim"), (9, "alloc"), (13, "free"))
            }
        u = self.u
        u.hook_add(UC_HOOK_CODE, self.step)
        for addr, end in (
            (SS - 256, SS - 1),
            (TT - 128, TT - 1),
            (G + 144, G + 167),
            (G + 284, G + 288),
            (REM, REM + 15),
        ):
            u.hook_add(UC_HOOK_MEM_READ, self.read, begin=addr, end=end)
        u.hook_add(UC_HOOK_MEM_WRITE, self.ref, "W", begin=WEAK, end=WEAK + 23)

    def ref(self, u, t, p, n, v, k):
        count = v & MASK
        require(p == (WEAK + 8 if k == "W" else Q) and n == 8, "generator counter")
        d = count - rq(u, p)
        require(abs(d) == 1 and 4 <= count <= 6, "generator retain")
        self.mark(("+" if d > 0 else "-") + k)

    def mod(self, u, t, p, n, v, key):
        if key == "Q":
            return self.ref(u, t, p, n, v, "Q")
        role = {"T": "M", "S": "S", "P": "T"}[key]
        d = (v & MASK) - rq(u, p)
        require(abs(d) == 1 and n == 8, "handle width")
        if p == RC[key]:
            require(d == -1 and rq(u, p) == 2, "release")
            self.mark("drop" + role)
            return
        require(
            p == RC[key] + 16 and (v & MASK) == self.loan[role] + int(d > 0), "borrow"
        )
        self.mark(("+" if d > 0 else "-") + role)

    def read(self, u, t, p, n, v, _):
        if p == G + 160:
            require(n == 8, "length")
            self.mark("pending")
        else:
            require(
                n == 4
                and (
                    (SS - 256 <= p < SS and (SS - p) % 8 == 0)
                    or (TT - 128 <= p < TT and (TT - p) % 4 == 0)
                ),
                ("unexpected read", hex(p), n),
            )
            self.mark("id" + str(u32(u, p)))

    def skip(self, u, p, n, ret=0):
        u.reg_write(self.ret, ret)
        u.reg_write(self.pc, p + n)

    def step(self, u, p, n, _):
        if p == self.after_get:
            self.after_get = None
            val = u.reg_read(self.ret) & 255
            require(val == self.team_on_call, ("team", val, self.team_on_call))
            self.mark("team" + str(val))
        if self.step_mutex(u, p):
            return
        dst = self.called(p, n)
        if dst is None:
            return
        a, b, c = (u.reg_read(reg) for reg in self.args)
        if self.fault:
            self.stop_at_panic(p, dst, GS, a, b, c)
            if self.trace[-1:] == ["fail"]:
                return
        if dst in self.weak:
            role = "MST"[self.weak.index(dst)]
            require(a == G + 224 and rq(u, ROLES[role]) == 1, "lookup")
            self.mark("get" + role)
            ok = self.fault != "missing" + role
            if ok:
                u.mem_write(ROLES[role], q(2))
            self.skip(u, p, n, ROLES[role] if ok else 0)
        elif dst == self.get:
            i = b & 0xFFFFFFFF
            require(
                a == M + 24
                and rq(u, M + 16) == self.loan["M"] + 1
                and self.after_get is None,
                "team borrow",
            )
            self.mark("query" + str(i))
            self.team_on_call = self.teams.get(i, 2)
            self.after_get = p + n
        elif dst == self.gen:
            require((rq(u, a), rq(u, a + 8)) == (WEAK, Q), "generator")
            require(
                (rq(u, WEAK + 8), rq(u, Q)) == (5 + int(self.custom), 5),
                "generator handles",
            )
            if self.custom:
                box2 = u.reg_read(
                    arm.UC_ARM64_REG_X3 if self.img.arm else x.UC_X86_REG_RCX
                )
                require(
                    b == BOX
                    and box2 == BOX + 16
                    and rq(u, b) == a
                    and rq(u, rq(u, box2)) == WEAK,
                    "captures",
                )
            self.mark("terrain")
            self.skip(u, p, n)
        elif dst == self.start:
            require(a == G, "start root")
            self.mark("start")
            self.skip(u, p, n)
        elif dst == self.debug:
            self.mark("diagnostic")
            self.skip(u, p, n)
        elif dst in self.boxes:
            key = self.boxes[dst]
            if key == "alloc":
                require(a == b == 8 and self.allocs < 2, "box size")
                ret = BOX + self.allocs * 16
                self.allocs += 1
            else:
                require(key == "shim", "unexpected release with live owners")
                ret = 0
            self.skip(u, p, n, ret)

    def run(self, ss, ts, phase=1, pending=0, prior=0, fault=None):
        self.trace = []
        self.after_get = None
        self.locked = False
        self.allocs = 0
        self.fault = fault
        self.loan = dict.fromkeys(ROLES, prior)
        if fault and fault.startswith("busy"):
            self.loan[fault[-1]] = MASK
        self.teams = {
            10: 0,
            11: 1,
            **{
                i: t
                for seq, base in ((ss, 50), (ts, 100))
                for i, t in enumerate(seq, base)
                if t is not None
            },
        }
        u = self.u
        u.mem_write(BASE, bytes(0x12000))
        for k, rc in ROLES.items():
            u.mem_write(rc, q(1, 1, self.loan[k], rc, Q, WEAK))
        u.mem_write(M + 48, q(DATA))
        u.mem_write(DATA, q(2, 1, LOCK if self.mac else 0, 0))
        init(u, self.team, DATA + 0x800, self.teams)
        for rc, ctrl, width, seq, base in ((S, SS, 8, ss, 50), (T, TT, 4, ts, 100)):
            init_table(
                u, rc, ctrl, width, [(BUCKETS[i], base + i) for i in range(len(seq))]
            )
        u.mem_write(WEAK, q(3, 4, 0))
        u.mem_write(Q, q(4, 1, 0))
        u.mem_write(G + 216, q(Q, WEAK))
        u.mem_write(G + 284, bytes([1, 0, 0, 3, phase]))
        u.mem_write(G + 144, q(2, REM, pending))
        u.mem_write(REM, q(989))
        before = u.mem_read(G, 296)
        self.invoke(self.entry)
        require(
            before == u.mem_read(G, 296) and self.after_get is None and not self.locked,
            "state",
        )
        if self.trace[-1:] != ["fail"]:
            require(
                u.reg_read(self.pc) == END and rq(u, Q) == rq(u, WEAK + 8) == 4,
                "return",
            )
            require(
                all(
                    rq(u, ptr) == 1 and rq(u, ptr + 16) == self.loan[role]
                    for role, ptr in ROLES.items()
                ),
                "outer handles",
            )
            require(
                self.allocs == 2 * int(self.custom and "start" in self.trace),
                "callback lifetime",
            )
            if self.debug:
                require(
                    self.trace.count("diagnostic") == 2,
                    ("diagnostic count", self.trace),
                )
        else:
            require(fault is not None, "unplanned failure")
        return [s for s in self.trace if s != "diagnostic"]


def sites_for(mode):
    if mode == "baseline":
        return [
            (931, 98),
            (933, 93),
            (936, 18),
            (943, 29),
            (939, 39),
            (946, 28),
            (939, 39),
        ]
    delta = {"original": 0, "old": -8, "combined": 485, "scope": 490}.get(mode, 489)
    return [
        (
            line + delta + int(mode == "early" and i > 4),
            c + int(mode == "refs" and i in (3, 5)),
        )
        for i, (line, c) in enumerate(PINS)
    ]


def plan(ss, ts, mode, pending, custom, fault=None):
    want = []
    if mode == "first":
        want.append("pending")
        if pending:
            return want
    for key in "MST":
        want.append("get" + key)
        if fault == "missing" + key:
            return want + ["fail"]
    found = set()
    for key, seq, start in (("S", ss, 50), ("T", ts, 100)):
        if fault == "busy" + key:
            return want + ["fail"]
        want.append("+" + key)
        for idx, val in enumerate(seq, start):
            eager = mode in ("baseline", "refs")
            word = "id" + str(idx)
            if fault == "busyM":
                return want + ["fail"]
            if eager:
                want.append(word)
            want.append("+M")
            if not eager:
                want.append(word)
            want.extend(
                ["query" + str(idx), "team" + str(2 if val is None else val), "-M"]
            )
            if val is not None:
                found.add(val)
            if mode == "early" and len(found) == 2:
                break
        want.append("-" + key)
        if mode == "early" and len(found) == 2:
            break
    both = len(found) == 2
    if both and mode == "combined":
        want.append("pending")
    want.extend(("dropT", "dropS", "dropM"))
    if both:
        if mode not in ("first", "combined", "pending"):
            want.append("pending")
        if pending == 0 or mode == "pending":
            want += ["+W", "+Q"]
            want += ["+W", "terrain", "-W"] if custom else ["terrain"]
            want += ["-W", "-Q", "start"] if mode == "scope" else ["start", "-W", "-Q"]
    return want


@cache
def cases():
    rows = list(
        map(
            loads,
            ORIGINAL.with_name("start_conditions_truth.jsonl").read_text().splitlines(),
        )
    )
    scores = rows[:-1]
    require(len(scores) == 192 and "setters" in rows[-1], "case count")
    seen = set()
    for r in scores:
        row = (tuple(r["soldiers"]), tuple(r["targets"]), r["phase"], r["pending"])
        require(row not in seen, "duplicate input")
        seen.add(row)
        require(
            type(r["started"]) is bool
            and r["phase"] in range(8)
            and r["pending"] in (0, 1),
            "input",
        )
        require(all(v in (None, 0, 1) for v in row[0] + row[1]), "team input")
    require(len({(s, t) for s, t, _, _ in seen}) == 12, "rosters")
    return scores


def probes():
    for i, key in enumerate(
        ("missingM", "missingS", "missingT", "busyS", "busyM", "busyT", "busyM")
    ):
        yield key, i, [0] if i != 6 else [], [1]


def measure(img, mode, path=AND):
    g = Gate(img, path)
    pins = sites_for(mode)
    require(
        sorted(pins) == sorted((line, c) for _, _, line, c in g.location),
        ("source", mode, g.location),
    )
    records = []
    ok = reads = queries = edits = 0
    for row in cases():
        ss, ts = row["soldiers"], row["targets"]
        stage, pending = row["phase"], row["pending"]
        want = plan(ss, ts, mode, pending, g.custom)
        got = g.run(ss, ts, stage, pending)
        require(want == got, ("decision", img.tag, img.arch, mode, row, got, want))
        ok += "start" in got
        reads += got.count("pending")
        queries += sum(word.startswith("query") for word in got)
        edits += ("start" in got) != row["started"]
        records.append(" ".join(got))
    require(edits == (48 if mode == "pending" else 0), "decisions")
    for ss, ts in (([], []), ([0, 1], []), ([], [1, 0])):
        for pending in range(2):
            got = g.run(ss, ts, 6, pending, 2)
            require(got == plan(ss, ts, mode, pending, g.custom), "existing borrowers")
            records.append(" ".join(got))
    for fault, i, ss, ts in probes():
        g.notes.clear()
        got = g.run(ss, ts, 6, 0, 0, fault)
        require(
            got == plan(ss, ts, mode, 0, g.custom, fault),
            ("failure", img.tag, mode, fault, got),
        )
        require(
            g.notes[fault][2:] == pins[i],
            (img.tag, mode, fault, i, g.notes[fault], pins[i]),
        )
        records.append(" ".join(got))
    # Two soldiers suffice. Neither their teams nor the removal count
    # suppresses the target borrow, even if its set is empty.
    g.notes.clear()
    edge = g.run([0, 1], [], 1, 1, 0, "busyT")
    require(edge == plan([0, 1], [], mode, 1, g.custom, "busyT"), ("late borrow", edge))
    if mode in ("first", "early"):
        require(not g.notes, "unexpected panic")
    else:
        require(g.notes["busyT"][2:] == pins[5], "target after pair")
    records.append(" ".join(edge))
    return (
        hex(g.entry),
        g.size,
        hex(g.get),
        hex(g.gen),
        hex(g.start),
        int(g.custom),
        queries,
        reads,
        ok,
        edits,
        sha256("\n".join(records).encode()).hexdigest(),
    )


def scan():
    rows = [
        "build\tarch\tentry\textent\tget_team\tgenerator\tstart\tcustom\tqueries\tpending_reads\tstarts\tdecision_differences\ttrace_sha256"
    ]
    seen = set()
    digests = {}
    for img in entries():
        mode = "old" if isinstance(img, Image) and img.early else "original"
        rec = measure(img, mode)
        require(
            rec[5] == int(img.tag in ("l53a", "l57", "l60", "m57", "m60")),
            "callback variant",
        )
        require(rec[6:10] == (496, 96, 48, 0), "opening counts")
        require(digests.setdefault(rec[5], rec[-1]) == rec[-1], "trace")
        key = img.tag, img.arch
        require(key not in seen, "duplicate build")
        seen.add(key)
        rows.append("\t".join([*key, *map(str, rec)]))
    require(len(seen) == 41 and len(set(digests.values())) == 2, "image set")
    return "\n".join(rows) + "\n"


def variants(profile):
    out = ["baseline", "candidate"]
    if profile == "arm96":
        out += [
            "refs",
            "early",
            "first",
            "pending",
            "scope",
            "combined",
            "only",
            "unit7",
            "grouped",
        ]
    return out


STANDARD = ("candidate", "only", "unit7", "grouped")


def players(profile, folder):
    with TABLE.open(encoding="ascii") as f:
        refs = {
            r["build"]: r["trace_sha256"]
            for r in DictReader(f, delimiter="\t")
            if r["build"] in ("a60", "l60")
        }
    suffix = ".dll" if profile == "win96" else ".so"
    digests = {}
    for mode in variants(profile):
        path = folder / (mode + suffix)
        img = loaded(path)
        check_platform(img, profile, path)
        check_producer(profile, path.read_bytes())
        rec = measure(img, mode, path)
        ref = refs["l60" if mode == "only" else "a60"]
        require(
            rec[5] == int(mode == "only") and (rec[-1] == ref) == (mode in STANDARD),
            (mode, "trace"),
        )
        digests[mode] = rec[-1]
        print(
            profile,
            mode,
            "bytes",
            rec[1],
            "queries, pending reads, starts, changed",
            *rec[6:10],
        )
    if profile == "arm96":
        require(
            digests["refs"] == digests["baseline"] and len(set(digests.values())) == 8,
            "controls",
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
            "setup_gate_history.tsv differs",
        )
        print(
            "41 images, 192 decisions, 6 shared-borrow cases and 8 panic stops per image."
        )
