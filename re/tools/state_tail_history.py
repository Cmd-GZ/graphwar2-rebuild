"""Execute points, skin and skip-vote callbacks on the 41 pinned images.

Hook module lookup and allocation, leave the soldier iterator, effect table,
scalar vote reads and event queue to guest code. Stop at setup or panic.
"""

from argparse import ArgumentParser
from collections import Counter
from csv import DictReader
from itertools import product
from pathlib import Path
from struct import pack, unpack

from unicorn import (
    UC_HOOK_CODE,
    UC_HOOK_MEM_READ,
    UC_HOOK_MEM_WRITE,
    UC_MEM_READ,
    arm64_const as arm,
)
from desktop_history_vm import BASE, EVENT, HIGH, LOOKUP, MASK, source_groups
from itch_reference import require
from pending_fire_history import ids, lookup
from pending_state_history import ADD, END, G, NAME, SP, q, rq
from removed_history import (
    GS,
    MAIN,
    ORIGINAL,
    OWNER,
    RC,
    SOLDIERS,
    STAGE,
    VEC,
    SoldierTrace,
    address_set,
    all_images,
    init_map,
    check_locations,
)
from state_tail_events import MEMBERS, REF

TABLE = Path(__file__).resolve().parents[1] / "fixtures/state_tail_history.tsv"
TAGS = dict(points=37, skin=51, chat=71)
EFFECT = b"src/graphwar_entity_effect_manager.rs"
LOCS = dict(
    points=[(1129, 46), (1135, 18)],
    skin=[(1147, 123), (1148, 134), (1149, 55), (1150, 47), (1154, 18)],
    chat=[(1187, 18)],
    setup=[
        (458, 105),
        (459, 111),
        (460, 109),
        (465, 43),
        (466, 32),
        (473, 41),
        (474, 32),
    ],
)
PENDING, TXT, GAME, PLAYERS, VOTES = (BASE + i * 4096 for i in range(11, 16))
Q = RC["Q"]
E = RC["E"] + 0x800
WRONG = (1, 6, 7)
FAILS = (
    "points_loan",
    "points_tag",
    "missing_soldiers",
    "missing_effects",
    "soldier_loan",
    "effect_loan",
    "skin_tag",
    "chat_tag",
    "effect_queue_loan",
)


def pins(early):
    return [(line - 16 * early, c) for k in TAGS for line, c in LOCS[k]] + [(57, 26)]


def entries(img):
    if img.names is None:
        sites = source_groups(img.tag, GS, LOCS)
    else:
        sites = {k: lookup(img, NAME + (func,)) for k, func in MEMBERS.items()}
    if img.tag == "l60":
        require(all(p == REF[k] for k, p in sites.items()), "reference entries")
    require(len(set(sites.values())) == 4, "tail entries")
    return sites


class Tail(SoldierTrace):
    by_ref = False

    def __init__(self, img, row=None):
        super().__init__(img)
        self.entries = entries(img)
        self.enqueue = int(row["enqueue_target"], 16) if row else lookup(img, ADD)
        if img.names is not None:
            require(self.enqueue == lookup(img, ADD), "queue target")
        self.early = getattr(img, "early", False)
        u = self.u
        self.count = Counter()
        for p, n in (
            (G, 296),
            (EVENT, 36),
            (TXT, 5),
            (GAME, 5),
            (PLAYERS, 160),
            (VOTES, 160),
            (Q + 48, 25),
            (E - 128, 128),
        ):
            u.hook_add(
                UC_HOOK_MEM_WRITE | UC_HOOK_MEM_READ, self.watch, begin=p, end=p + n - 1
            )
        u.hook_add(UC_HOOK_CODE, self.code)

    def watch(self, u, t, p, n, v, _):
        if t == UC_MEM_READ:
            key = {
                EVENT: "tag",
                EVENT + 24: "n",
                EVENT + 32: "owner",
                G + 284: "server",
                G + 288: "phase",
                G + 88: "size",
                G + 16: "game",
                TXT: "text",
                GAME: "prefix",
            }.get(p)
            if p == EVENT + 32:
                require(n == 4, "owner width")
            for start, what in ((PLAYERS, "player"), (VOTES, "vote")):
                if start <= p < start + 160:
                    require(n == 4 and (p - start) % 4 == 0, ("non-scalar", what, n))
                    self.scans.append((what, (p - start) // 4))
                    key = what
        else:
            key = {
                G + 88: "retain",
                G + 136: "new",
                Q + 48: "main",
                Q + 72: "staged",
            }.get(p)
            if E - 128 <= p < E and (E - p) % 8 == 0:
                require(
                    rq(u, Q + 16) == 0
                    and rq(u, RC["E"] + 16) == MASK
                    and rq(u, RC["S"] + 16) == self.loan["S"] + 1,
                    "insert lifetime",
                )
                key = "insert"
        if key:
            self.mark(key)

    def code(self, u, p, n, _):
        if p == self.entries["setup"]:
            require(
                u.reg_read(self.args[0]) == G and self.kind == "chat", "setup receiver"
            )
            if self.img.arm:
                require(
                    u.reg_read(arm.UC_ARM64_REG_LR) == END
                    and u.reg_read(self.sp) == SP,
                    "ARM tail",
                )
            else:
                require(
                    u.reg_read(self.sp) == SP - 8 and rq(u, SP - 8) == END, "x86 tail"
                )
            self.mark("setup")
            u.emu_stop()
            return
        dst = self.called(p, n)
        if dst is None:
            return
        a, b, c = (u.reg_read(r) for r in self.args)

        def skip(value=None):
            if value is not None:
                u.reg_write(self.ret, value)
            u.reg_write(self.pc, p + n)

        if a == G + 224 and self.fetched < 2:
            k = "SE"[self.fetched]
            require(
                self.refs.setdefault(k, dst) == dst
                and (self.img.names is None or dst in self.img.names[LOOKUP]),
                "lookup",
            )
            self.mark("get" + k)
            self.fetched += 1
            if self.fault == 1 + self.fetched:
                skip(0)
            else:
                u.mem_write(RC[k], q(2))
                skip(RC[k])
        elif (a, b) == (16, 4):
            self.mark("alloc")
            skip(VEC)
        elif (a, b, c) == (VEC, 16, 4):
            self.mark("free")
            skip()
        elif dst == self.enqueue:
            require(a == Q + 24 and rq(u, Q + 16) == MASK, "queue")
            self.mark("queue")
        elif dst in self.copies:
            self.move(p, dst, a, b, c)
            skip(a)
        elif self.fault is not None:
            self.stop_at_panic(
                p,
                dst,
                EFFECT if self.fault == 8 else GS,
                *((c, a) if self.fault in WRONG else (a,)),
            )

    def start(self, kind, fault, prior=0):
        self.kind, self.fault = kind, fault
        self.trace = []
        self.scans = []
        self.fetched = 0
        self.loan = {"S": prior, "E": 0, "Q": 0}
        for k in "SEQ":
            busy = self.fault in {"S": (4,), "E": (5,), "Q": (0, 8)}[k]
            self.u.mem_write(RC[k], q(1, 1, MASK if busy else self.loan[k]))
        self.u.mem_write(G + 216, q(Q))

    def run(self, want, phase, host, text=b"", stage=False, packets=()):
        u = self.u
        u.mem_write(TXT, text)
        u.mem_write(G + 284, bytes([host, 0, 0, 3, phase]))
        raw = (
            q(
                HIGH + TAGS[self.kind] + int(self.fault in WRONG),
                len(text),
                TXT,
                len(text),
            )
            + ids([OWNER])
            + bytes(36)
        )
        u.mem_write(EVENT, raw)

        def meta(size):
            return q(
                8, MAIN, 7, 0 if stage else size, 8, STAGE, size if stage else 0, stage
            )

        u.mem_write(Q + 24, meta(0))
        self.invoke(self.entries[self.kind])
        if self.fault in WRONG:
            want = ["fail"]
        if self.fault is not None:
            require("fail" in self.trace and self.fault in self.notes, "panic site")
            self.count["fault"] += 1
        else:
            if "setup" not in self.trace:
                require(
                    u.reg_read(self.pc) == END and u.reg_read(self.sp) == SP, "return"
                )
            self.count[self.kind] += 1
            require(
                all(
                    rq(u, RC[k]) == 1 and rq(u, RC[k] + 16) == self.loan[k]
                    for k in "SEQ"
                ),
                "restore",
            )
        require(
            u.mem_read(EVENT, 72) == raw
            and u.mem_read(Q + 24, 64) == meta(len(packets)),
            "queue metadata",
        )
        for j, pkt in enumerate(packets):
            ptr = STAGE + 72 * j if stage else MAIN + 72 * ((7 + j) % 8)
            require(u.mem_read(ptr, len(pkt)) == pkt, "packet")
        self.count.update(self.trace)
        actual = [z for z in self.trace if z not in ("queue", "move")]
        require(
            actual == ["tag"] + want,
            (self.img.tag, self.img.arch, self.kind, self.fault, actual, want),
        )

    def points(self, roster, phase, host, stage, fault=None):
        self.start("points", fault)
        self.u.mem_write(G + 72, q(8, PENDING, len(roster)))
        self.u.mem_write(PENDING, ids(roster))
        expected = roster
        want = ["phase"]
        packets = []
        if phase in (3, 4) and fault != 1:
            want += (
                ["owner", "size"]
                if self.early
                else (["size", "owner"] if roster else ["size"])
            )
            expected = tuple(i for i in roster if i != OWNER)
            if OWNER in roster or (not roster and self.early):
                want.append("retain")
            if not expected:
                if fault == 0:
                    want.append("fail")
                else:
                    want += ["+Q", "staged" if stage else "main", "-Q"]
                    packets = [q(HIGH + 38)]
        self.run(want, phase, host, stage=stage, packets=packets)
        require(
            self.u.mem_read(G + 72, 24) == q(8, PENDING, len(expected))
            and self.u.mem_read(PENDING, 4 * len(expected)) == ids(expected),
            "stable retain",
        )

    def skin(self, text, seq, host, stage, prior=0, fault=None):
        self.start("skin", fault, prior)
        init_map(self.u, "S", seq)
        init_map(self.u, "E", "")
        want = ["n"] + (["text"] if len(text) >= 4 else [])
        matched = []
        if text.startswith(b"bot_") and fault != 6:
            matched = [SOLDIERS[j] for j, ch in enumerate(seq) if ch != "-"]
            want += ["getS", "getE", "+S", "owner"]
            if matched:
                want.append("alloc")
                for _ in matched:
                    want += [
                        "+E",
                        "+Q",
                        "staged" if stage else "main",
                        "-Q",
                        "insert",
                        "-E",
                    ]
                want.append("free")
            want += ["-S", "dropE", "dropS"]
            if fault is not None:
                stop = {2: "getS", 3: "getE", 4: "getE", 5: "alloc", 8: "+E"}[fault]
                want = want[: want.index(stop) + 1] + ["fail"]
                matched = []
        packets = [q(HIGH + 56) + pack("<IB", sid, 3) for sid in matched]
        self.run(want, 2, host, text, stage, packets)
        effects = [
            unpack("<IB", self.u.mem_read(E - 8 * (i + 1), 5))
            for i, v in enumerate(self.u.mem_read(E, 16))
            if v < 128
        ]
        require(
            rq(self.u, RC["E"] + 72) == len(effects)
            and sorted(effects) == sorted((s, 3) for s in matched),
            "Ash table",
        )

    def chat(
        self,
        votes,
        players,
        text=b"-skip",
        phase=2,
        host=True,
        game=b"level",
        fault=None,
    ):
        self.start("chat", fault)
        self.u.mem_write(G, q(len(game), GAME, len(game), 40, PLAYERS, len(players)))
        self.u.mem_write(GAME, game)
        self.u.mem_write(PLAYERS, ids(players))
        self.u.mem_write(G + 120, q(40, VOTES, len(votes)))
        self.u.mem_write(VOTES, ids(votes))
        if fault is not None:
            head, scans, roster = [], [], votes
        else:
            head, scans, roster = vote_steps(
                votes,
                players,
                text,
                phase,
                host,
                game,
                by_ref=self.by_ref,
                early_arm=self.early and self.img.arm,
            )
        self.run(head, phase, host, text)
        require(scans == self.scans, ("read indices", scans, self.scans))
        require(
            self.u.mem_read(G + 120, 24) == q(40, VOTES, len(roster))
            and self.u.mem_read(VOTES, 4 * len(roster)) == ids(roster),
            "votes",
        )
        require(
            self.u.mem_read(G + 24, 24) == q(40, PLAYERS, len(players))
            and self.u.mem_read(PLAYERS, 4 * len(players)) == ids(players),
            "players",
        )


def vote_steps(
    votes, players, text, phase, host, game, *, by_ref=False, early_arm=False
):
    head = ["n"] + ["text"] * (len(text) == 5)
    roster = list(votes)
    scans = []

    def contains(who, which=None):
        for i, v in enumerate(roster):
            head.append("vote")
            scans.append(("vote", i))
            if by_ref and which is not None:
                head.append("player")
                scans.append(("player", which))
            if v == who:
                return True
        return False

    if text == b"-skip":
        head.append("server")
        if host:
            head.append("owner")
            if not contains(OWNER):
                roster.append(OWNER)
                head.append("new")
            for i, x in enumerate(players):
                if not by_ref:
                    head.append("player")
                    scans.append(("player", i))
                if not contains(x, i):
                    break
            else:
                head.append("phase")
                if phase == 2:
                    head.append("game")
                    if len(game) >= 5:
                        head.append("prefix")
                    if not game.startswith(b"Level"):
                        head.append("setup")
    elif len(text) == 5 and early_arm:
        head.append("server")
    return head, scans, roster


def check(p):
    for pending, phase, host, stage in product(
        ((), (OWNER,), (1, 2), (OWNER, OWNER), (1, OWNER, OWNER, 2, OWNER)),
        (2, 3, 4, 5),
        (False, True),
        (False, True),
    ):
        p.points(pending, phase, host, stage)
    for text, host, stage, prior in product(
        (b"", b"bot", b"Bot_", b"_bot_", b"bot_", b"bot_a", b"bot_\x00"),
        (False, True),
        (False, True),
        (0, 2),
    ):
        p.skin(text, "A-AA", host, stage, prior)
    for seq, stage in product(("", "---", "A", "AAAA"), (False, True)):
        p.skin(b"bot_", seq, True, stage)
    for text, host in product(
        (b"-skip", b"-Skip", b"-skiP", b"-skip ", b"", b"-ski"), (False, True)
    ):
        p.chat((), (OWNER,), text, host=host)
    for phase, game, votes in product(
        (1, 2, 3, 4), (b"", b"Leve", b"Level", b"Level 1", b"level"), ((), (OWNER,))
    ):
        p.chat(votes, (OWNER,), phase=phase, game=game)
    for n in (1, 10, 15, 16, 17, 32):
        pool = tuple(range(1, n + 1))
        for voters, players in (
            ((OWNER,) + pool[1:], (OWNER,)),
            (pool[:-1] + (OWNER,), (OWNER,)),
            (pool, (n, 1, OWNER)),
            (pool, (0, n, OWNER)),
            (pool, (1, n, 0, OWNER)),
            (pool, ()),
        ):
            p.chat(voters, players)
    for f in (0, 1):
        p.points((OWNER, OWNER), 4, False, False, f)
    for f in (2, 3, 4, 5, 6, 8):
        p.skin(b"bot_", "A-AA", True, True, fault=f)
    p.chat((), (), fault=7)
    total = p.count
    require(
        [total[k] for k in TAGS] == [80, 64, 88]
        and total["fault"] == total["fail"] == 9,
        "samples",
    )
    require(
        total["main"] == total["staged"] and total["main"] * 2 == total["insert"] + 24,
        "packet count",
    )
    return total


MARKS = "phase owner size retain getS getE +S alloc +E +Q queue main staged -Q insert -E free -S dropE dropS server player vote new game prefix setup".split()


def measure(img, row):
    p = Tail(img, row)
    total = check(p)
    check_locations(p, pins(p.early))
    require(
        p.refs["S"] == int(row["lookup_target"], 16) and p.refs["S"] != p.refs["E"],
        "module targets",
    )
    short = (img.tag, img.arch) in {("m50", "x86_64"), ("w60", "x86_64")}
    copies = img.tag in ("m47", "m48", "m50") and (img.tag == "m50" or img.arm)
    require(
        total["queue"] == (24 if short else 106) and total["move"] == 106 * copies,
        "queue entry or copy",
    )
    if img.tag == "l60":
        require(p.refs["E"] == REF["effects"], "effect target")
    return [
        img.tag,
        img.arch,
        *(hex(p.entries[k]) for k in (*TAGS, "setup")),
        hex(p.enqueue),
        hex(p.refs["S"]),
        hex(p.refs["E"]),
        *(address_set(p, k) for k in MARKS),
        *(hex(p.notes[i][0]) for i in range(len(FAILS))),
        *(str(total[k]) for k in COUNTS),
    ]


COUNTS = "retain insert vote player setup main staged queue move".split()


def scan():
    with ORIGINAL.open(encoding="ascii") as f:
        records = list(DictReader(f, delimiter="\t"))
    rows = {(r["build"], r["arch"]): r for r in records}
    require(len(rows) == len(records) == 41, "reference anchors")
    header = [
        "build",
        "arch",
        *TAGS,
        "setup_entry",
        "queue_target",
        "soldiers",
        "effects",
        *(k.replace("+", "take_").replace("-", "release_") for k in MARKS),
        *FAILS,
        *("n_" + k for k in COUNTS),
    ]
    lines = ["\t".join(header)]
    for img in all_images():
        fields = measure(img, rows.pop((img.tag, img.arch)))
        require(len(fields) == len(header), "columns")
        lines.append("\t".join(fields))
    require(not rows, "missing images")
    return "\n".join(lines) + "\n"


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true", required=True)
    cli.parse_args()
    require(
        TABLE.read_text(encoding="ascii") == scan(), "state_tail_history.tsv differs"
    )
    print("41 images, 80 points, 64 skins, 88 votes and nine stops each.")
