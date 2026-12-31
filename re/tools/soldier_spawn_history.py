"""Observe the soldier cap, team borrow and the independent cosmetic copies.

Supply weak references, the two allocation services for the temporary owner
list, and a checked String::clone stand-in. Run the guest accessors, maps,
queue insertion and releases. Do not execute unwind handlers.
"""

from argparse import ArgumentParser
from csv import DictReader
from pathlib import Path
from hashlib import sha256
from struct import unpack
from soldier_count_history import (
    Count,
    S,
    T,
    H,
    E,
    Q,
    body,
    extents,
    AND,
    loaded,
    all_images,
    Image,
    OWNER,
    MAIN,
    STAGE,
    VEC,
    HIGH,
    MASK,
    BASE,
    GS,
    G,
    END,
    WEAK,
    LOOKUP,
    U32,
    BASIS,
    arm,
    DATA,
    LOCK,
    u32,
    init,
    contents,
    ids,
    q,
    rq,
    PROFILES,
    check_platform,
    check_producer,
)
from roster_history import hash_key
from itch_reference import require

TABLE = Path(__file__).resolve().parents[1] / "fixtures/soldier_spawn_history.tsv"
ROLES = {"S": S, "T": T, "G": H, "E": E}
TAGS = {51: 0, 53: 1, 55: 2}
CTRL = [BASE + 0x10400 + i * 0x500 for i in range(3)]
POOL = BASE + 0x12000
DEFAULT = (b"bot_gold", b"plain", b"crown")
NEW = 0x80003456
PINS = [
    (503, 111),
    (504, 105),
    (505, 113),
    (506, 122),
    (508, 28),
    (509, 50),
    (511, 44),
    (513, 30),
    (516, 54),
    (518, 34),
    (521, 49),
    (523, 34),
    (526, 49),
    (528, 34),
    (533, 43),
    (535, 43),
    (538, 39),
]
KEYS = (
    "getS",
    "getT",
    "getG",
    "getE",
    "count",
    "soldier",
    "team",
    "assign",
    "read0",
    "write0",
    "read1",
    "write1",
    "read2",
    "write2",
    "ash",
    "death",
    "none",
)


def style_obj(u, h, ctrl, index, text):
    obj = h + 48 + 48 * index
    init(u, obj, ctrl, {})
    if text is None:
        return 0
    hsh = hash_key(OWNER)
    i = hsh & 31
    address = POOL + 128 * index
    u.mem_write(address, text + b"!" * 8)
    u.mem_write(ctrl - (i + 1) * 32, q(OWNER, len(text) + 8, address, len(text)))
    u.mem_write(ctrl + i, bytes([hsh >> 57]))
    if i < 16:
        u.mem_write(ctrl + i + 32, bytes([hsh >> 57]))
    u.mem_write(obj + 16, q(27, 1))
    return address


def string(u, p):
    cap, addr, n = unpack("<3Q", u.mem_read(p, 24))
    require(n <= cap and n <= 96 and addr, ("header", cap, hex(addr), n))
    return addr, bytes(u.mem_read(addr, n)) if n else b""


def styles(u, ctrl):
    result = {}
    for i in range(32):
        if u.mem_read(ctrl + i, 1)[0] < 128:
            cell = ctrl - (i + 1) * 32
            result[u32(u, cell)] = string(u, cell + 8)
    return result


def clone_function(dest):
    # Two adjacent skin clones followed by the face and hat clones.
    [f] = [
        f
        for i, f in enumerate(dest[:18])
        if i >= 6 and dest.count(f) == 4 and dest[i : i + 2] == [f, f]
    ]
    return f


class Spawn(Count):
    def __init__(self, img, path):
        super().__init__(img)
        self.size = extents(img, path)[self.inc]
        calls, self.locs = body(img, self.inc, self.size)
        targets = [v for _, v in calls]
        self.cloner = clone_function(targets)
        self.shared = False
        self.lookup = targets[:4]
        require(len(set(self.lookup)) == 4 and targets[5] == self.free, "entry")
        if img.names is not None:
            require(set(self.lookup) <= set(img.names[LOOKUP]), "modules")

    def watch(self, *args):
        raise ValueError("unexpected room field")

    def mod(self, u, t, p, n, v, key):
        if key == "L":
            key = "G"
        before = rq(u, p)
        v &= MASK
        require(n == 8, "reference width")
        if key in ROLES and p == ROLES[key]:
            require((before, v) == (2, 1), "drop")
            self.mark("drop" + key)
            return
        require(p == ROLES.get(key, Q) + 16, ("loan", key, hex(p)))
        if key == "Q" and v == 0:
            self.packet(u)
        if self.inject == p:
            require(
                (before, v) == ((0, 1) if key == "T" else (MASK - 1, MASK)),
                "fault injection",
            )
            self.inject = 0
            self.mark("inject" + key)
            return
        if v == MASK:
            action = ">"
        elif before == MASK:
            action = "<"
        else:
            action = "+" if v > before else "-"
        require(
            (before, v) in ((0, MASK), (MASK, 0))
            if action in "<>"
            else abs(v - before) == 1,
            ("transition", key, before, v),
        )
        self.mark(action + key)
        if key == "G" and action == "+":
            self.attr += 1

    def packet(self, u):
        i = len(self.packets)
        require(rq(u, Q + (72 if self.stage else 48)) == i + 1, "length")
        p = STAGE + 72 * i if self.stage else MAIN + (31 + i) % 32 * 72
        tag = rq(u, p) - HIGH
        if tag in TAGS:
            j = TAGS[tag]
            ident = u32(u, p + 32)
            addr, data = string(u, p + 8)
            require(
                addr == self.ptrs[j][-1]
                and ident not in styles(u, CTRL[j])
                and rq(u, H + 16) == MASK,
                "appearance event",
            )
        else:
            ident = u32(u, p + 8)
            data = u32(u, p + 12) if tag == 15 else u.mem_read(p + 12, 1)[0]
            if tag == 15:
                require(
                    rq(u, S + 16) == MASK and contents(u, S + 0x800, 4)[ident] == OWNER,
                    "soldier event",
                )
            elif tag == 24:
                require(
                    rq(u, T + 16) == MASK
                    and contents(u, DATA + 0x800, 1)[ident] == self.team_id,
                    "team event",
                )
            else:
                require(
                    tag == 56
                    and rq(u, E + 16) == MASK
                    and ident not in contents(u, E + 0x800, 1),
                    "effect event",
                )
        require(ident == self.start, "identity")
        self.packets.append((tag, data))
        self.mark(str(tag))

    def clone(self, u, p):
        a, b, _ = (u.reg_read(r) for r in self.args)
        result, source = (
            (u.reg_read(arm.UC_ARM64_REG_X8), a) if self.img.arm else (a, b)
        )
        inside = self.inc <= p < self.inc + self.size
        j = self.attr
        require(0 <= j < 3, "attribute")
        series = self.ptrs[j]
        orig, text = string(u, source)
        require(
            series[-1] == orig and self.style[j] == text,
            ("clone source", series, orig, text),
        )
        ix = len(series)
        require(inside == (ix < (3 if j == 0 else 2)), ("clone site", p, ix))
        require(rq(u, Q + 16) == (0 if inside else MASK), "event clone")
        out = POOL + 128 * (3 * (j + 1) + ix) if text else 1
        if text:
            u.mem_write(out, text)
        u.mem_write(result, q(len(text), out, len(text)))
        series.append(out)
        self.mark("copy" + str(j) + "." + str(ix))
        if j == 0 and (
            (self.change == 0 and ix == 1) or (self.change in (1, 2) and ix == 2)
        ):
            require(text == b"bot_gold", "mutation")
            u.mem_write(series[self.change], b"new_")
            if self.change == 2:
                self.style[0] = b"new_gold"
        if not self.img.arm:
            u.reg_write(self.ret, result)

    def step(self, u, p, n, _):
        # Force a new conflict on return from the previous call, before the
        # caller restores its borrow count. Optimized code may reuse that value.
        if p == self.after:
            self.after = 0
            self.inject = (T if self.fault == "assign" else H) + 16
            require(rq(u, self.inject) == MASK, "exclusive")
            u.mem_write(self.inject, q(0 if self.fault == "assign" else MASK - 1))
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
        if self.inc <= p < self.inc + self.size and self.fault:
            if (
                a == T + 24
                and (b & U32) == OWNER
                and self.fault == "assign"
                and rq(u, T + 16) == MASK
            ):
                self.after = p + n
            if (
                a == H + 24
                and (b & U32) == self.start
                and self.fault == "read" + str(self.attr + 1)
            ):
                self.after = p + n
        if dst in self.lookup:
            role = "STGE"[self.lookup.index(dst)]
            addr = ROLES[role]
            require(a == G + 224 and rq(u, addr) == 1, "module")
            self.mark("get" + role)
            if self.fault == "get" + role:
                addr = 0
            else:
                u.mem_write(addr, q(2))
            u.reg_write(self.ret, addr)
        elif dst == self.cloner:
            self.clone(u, p)
        elif dst == self.free and a != VEC:
            require(
                a == self.ptrs[0][1] and b == len(self.style[0]) and c == 1,
                "retained string",
            )
            self.mark("release")
        else:
            return super().step(u, p, n, _)
        u.reg_write(self.pc, p + n)

    def run(
        self,
        have=4,
        side=1,
        style=DEFAULT,
        stage=False,
        phase=1,
        fault=None,
        change=None,
    ):
        self.trace = []
        self.heap = self.after = self.inject = 0
        self.packets = []
        self.locked = False
        self.start = self.next = NEW if self.cursor is not None else 1
        self.stage = stage
        self.attr = -1
        self.fault = fault
        self.change = change
        self.style = list(style)
        self.team_id = side
        self.notes.clear()
        u = self.u
        u.mem_write(BASE, bytes(0x14000))
        if self.cursor is not None:
            u.mem_write(self.cursor, ids([self.start]))
        u.mem_write(G + 216, q(Q, WEAK))
        u.mem_write(G + 284, bytes([1, 0, 0, 3, phase]))
        for ptr in ROLES.values():
            u.mem_write(ptr, q(1, 1, 0, ptr, Q, 0))
        if fault:
            if fault == "count":
                u.mem_write(S + 16, q(MASK))
            elif fault == "soldier":
                u.mem_write(S + 16, q(1))
            elif fault == "team":
                u.mem_write(T + 16, q(MASK))
            elif fault == "assign" and self.shared:
                u.mem_write(T + 16, q(1))
            elif fault.startswith("write"):
                u.mem_write(H + 16, q(1))
            elif fault == "read0":
                u.mem_write(H + 16, q(MASK))
            elif fault in ("none", "ash", "death"):
                u.mem_write(E + 16, q(1))
        u.mem_write(Q, q(6, 1, 0, 32, MAIN, 31, 0, 32, STAGE, 0, int(stage)))
        u.mem_write(T + 48, q(DATA))
        u.mem_write(DATA, q(2, 1, LOCK if self.mutex else 0, 0))
        self.ptrs = [
            [style_obj(u, H, ctrl, j, style[j])] for j, ctrl in enumerate(CTRL)
        ]
        init(u, self.team, DATA + 0x800, {OWNER: side} if side is not None else {})
        init(u, E + 48, E + 0x800, {})
        m = {BASIS + j: OWNER for j in range(have)}
        m.update({91: 24, 23: 7})
        init(u, S + 48, S + 0x800, m)
        before = u.mem_read(G, 296)
        self.invoke(self.inc, OWNER)
        require(before == u.mem_read(G, 296) and not self.locked, "state")
        if fault:
            require(self.trace[-1] == "fail", (fault, "missing failure", self.trace))
        else:
            require(
                u.reg_read(self.pc) == END and not self.heap and not rq(u, Q + 16),
                "return",
            )
            require(
                all(rq(u, x) == 1 and not rq(u, x + 16) for x in ROLES.values()),
                "references",
            )
            require(rq(u, Q + (48 if stage else 72)) == 0, "other queue")
            made = self.start != self.next
            if made:
                m[self.start] = OWNER
            require(contents(u, S + 0x800, 4) == m, "soldiers")
            teams = {OWNER: side} if side is not None else {}
            if made and side is not None:
                teams[self.start] = side
            require(contents(u, DATA + 0x800, 1) == teams, "teams")
            for j, ctrl in enumerate(CTRL):
                expected = {}
                if self.style[j] is not None:
                    old = b"new_gold" if j == 0 and change == 0 else style[j]
                    expected[OWNER] = (self.ptrs[j][0], old)
                    if made:
                        expected[self.start] = (self.ptrs[j][-2], self.style[j])
                require(
                    styles(u, ctrl) == expected,
                    ("style map", j, styles(u, ctrl), expected),
                )
            require(
                contents(u, E + 0x800, 1)
                == ({self.start: self.packets[-1][1]} if made else {}),
                "effects",
            )
        return " ".join(self.trace)


def anchors(mode):
    if mode == "baseline":
        return [
            (997, 93),
            (998, 98),
            (1001, 18),
            (1004, 18),
            (1005, 21),
            (1008, 27),
            (1009, 26),
            (1011, 19),
            (1013, 29),
            (1016, 22),
            (1018, 29),
            (1020, 22),
            (1022, 28),
            (1024, 22),
        ] + [(1034, 17)] * 3
    step = {"old": -8, "original": 0}.get(mode, 489)
    result = [
        (line + step + int(mode == "ref" and line >= 518), col) for line, col in PINS
    ]
    if mode == "merged":
        result[-3:] = [(1025, 35)] * 3
    return result


def trials():
    for phase in range(8):
        yield dict(phase=phase)
    for n in range(7):
        for side in (0, 1, None):
            yield dict(have=n, side=side)
    for mask in range(8):
        yield dict(
            style=tuple(t if (1 << i) & mask else None for i, t in enumerate(DEFAULT))
        )
    for skin in (
        b"",
        b"b",
        b"bot",
        b"bot_",
        b"bot_x",
        b"BOT_gold",
        b"robot_",
        b"bot\0gold",
        b"bot_\0",
        "兵".encode(),
    ):
        yield dict(style=(skin, b"", b""))
    for i in range(3):
        yield dict(change=i)


def conflict(fault):
    if fault.startswith("get"):
        return dict(have=5)
    if fault.startswith("write"):
        return dict(
            style=tuple(
                None if j < int(fault[-1]) else v for j, v in enumerate(DEFAULT)
            )
        )
    if fault == "death":
        return dict(style=(b"bot", None, None))
    if fault == "none":
        return dict(style=(None, None, None))
    return {}


def expect(mode, have=4, side=1, style=DEFAULT, change=None, **_):
    seq = ["getS", "getT", "getG", "getE", "+S"]
    if have:
        seq += ["alloc"] + ["grow"] * int(have > 4) + ["free"]
    seq += ["-S"]
    packets = []
    if have < (6 if mode == "loose" else 5):
        seq.extend(">S id >Q 15 <Q <S".split())
        seq += ["+T", "-T"] if mode == "shared" else [">T", "<T"]
        packets.append((15, OWNER))
        if side is not None:
            seq.extend(">T >Q 24 <Q <T".split())
            packets.append((24, side))
        for j, (text, tag) in enumerate(zip(style, TAGS, strict=True)):
            seq.append("+G")
            if text is None:
                seq.append("-G")
                continue
            seq.extend(["copy" + str(j) + ".1", "-G"])
            if not j and mode != "late":
                seq.append("copy0.2")
            seq.append(">G")
            if not j and mode == "late":
                seq.append("copy0.2")
            seq.extend(
                [">Q", "copy" + str(j) + (".2" if j else ".3"), str(tag), "<Q", "<G"]
            )
            packets.append((tag, b"new_gold" if not j and change == 2 else text))
        seq.extend(">E >Q 56 <Q <E".split())
        ash = bool(style[0] and style[0].startswith(b"bot_") and change != 1)
        packets.append((56, 3 if ash else 1))
        if style[0]:
            seq.append("release")
    seq.extend(["dropE", "dropG", "dropT", "dropS"])
    return " ".join(seq), packets


def measure(img, mode, path=AND):
    r = Spawn(img, path)
    r.shared = mode == "shared"
    pins = anchors(mode)
    require(
        set(pins) == {(line, col) for _, k, line, col in r.locs if k == "G"},
        ("locations", img.tag, mode, r.locs),
    )
    outcomes = []
    stops = []
    events = 0
    for stage in (False, True):
        for kw in trials():
            got = r.run(**kw, stage=stage)
            want, packets = expect(mode, **kw)
            require(
                got == want and r.packets == packets,
                ("return", img.tag, mode, stage, kw, got, r.packets, want, packets),
            )
            outcomes.append(got + " " + repr(r.packets))
            events += len(packets)
        for key, pin in zip(KEYS, pins, strict=True):
            got = r.run(**conflict(key), stage=stage, fault=key)
            require(
                not r.after and not r.inject and r.notes[key][2:] == pin,
                (img.tag, mode, key, pin, r.notes),
            )
            stops.append(got + " " + repr(r.packets))
    require(len(outcomes) == 100 and len(stops) == 34, "samples")

    def digest(rows):
        return sha256("\n".join(rows).encode()).hexdigest()

    return (
        hex(r.inc),
        r.size,
        hex(r.cloner),
        len(set(pins)),
        events,
        digest(outcomes),
        digest(stops),
    )


def table():
    cols = [
        "build",
        "arch",
        "entry",
        "extent",
        "clone",
        "locations",
        "packets",
        "trace_sha256",
        "stop_sha256",
    ]
    rows = ["\t".join(cols)]
    seen = set()
    common = set()
    for img in all_images():
        key = img.tag, img.arch
        require(key not in seen, "duplicate image")
        seen.add(key)
        mode = "old" if isinstance(img, Image) and img.early else "original"
        rec = measure(img, mode)
        require(rec[3:5] == (17, 494), "original paths")
        common.add(rec[-2:])
        rows.append("\t".join([*key, *map(str, rec)]))
    require(len(seen) == 41 and len(common) == 1, "original counts or ordering")
    return "\n".join(rows) + "\n"


def variants(profile):
    result = ["baseline", "candidate"]
    if profile == "arm96":
        result += [
            "borrow",
            "ref",
            "late",
            "merged",
            "shared",
            "loose",
            "unit7",
            "only",
            "grouped",
        ]
    return result


def compare(mode, rec, ref):
    require(
        rec[3] == (15 if mode in ("baseline", "merged") else 17), "GSM location count"
    )
    require(rec[4] == (528 if mode == "loose" else 494), "packet count")
    require(
        (rec[-2] == ref["trace_sha256"]) == (mode not in ("late", "loose", "shared")),
        (mode, "normal paths"),
    )
    require(
        (rec[-1] == ref["stop_sha256"]) == (mode not in ("late", "shared")),
        (mode, "failed paths"),
    )


def players(profile, folder):
    with TABLE.open(encoding="ascii") as f:
        [ref] = [r for r in DictReader(f, delimiter="\t") if r["build"] == "a60"]
    suffix = ".dll" if profile == "win96" else ".so"
    for mode in variants(profile):
        path = folder / (mode + suffix)
        img = loaded(path)
        check_platform(img, profile, path)
        check_producer(profile, path.read_bytes())
        rec = measure(img, mode, path)
        compare(mode, rec, ref)
        print(profile, mode, "bytes", rec[1], "positions", rec[3], "events", rec[4])


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--dump", action="store_true")
    group.add_argument("--players", nargs=2, metavar=("PROFILE", "FOLDER"))
    args = cli.parse_args()
    if args.dump:
        print(table(), end="")
    elif args.check:
        require(
            TABLE.read_text(encoding="ascii") == table(), "soldier_spawn_history.tsv"
        )
        print("41 images. Each matched 100 returns, 494 packets and 34 panic stops.")
    else:
        role, root = args.players
        require(role in PROFILES, "profile")
        players(role, Path(root))
