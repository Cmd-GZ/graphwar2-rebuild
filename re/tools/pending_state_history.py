"""Observe the state notification and the two pending roster assignments in Unicorn.

Execute the actual event enqueue. At the write that releases the queue loan,
optionally change only the phase byte in the emulated state object. This is a
selector experiment. Reachability by game callers is a separate question.
Stand in for module lookup, roster production and freeing the old allocation.
"""

from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

import re

import capstone as cs
from desktop_history_vm import (
    BASE,
    HIGH,
    LOOKUP,
    MASK,
    WEAK,
    Image,
    images,
    local_image,
    mac_copies,
    registers,
    source_groups,
    target,
)
from itch_reference import REF, require
from naming_android import Elf64
from win_names import PE
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm

NAME = ("graphwar_game_state_manager", "GraphwarGameStateManager")
STATE = NAME + ("set_state",)
INFO = NAME + ("send_game_state_info",)
TM = ("graphwar_turn_manager", "GraphwarTurnManager", "get_current_turn_soldiers")
ADD = ("graphwar_event_queue", "GraphwarEventQueue", "add_event")
TABLE = Path(__file__).resolve().parents[1] / "fixtures" / "pending_state_history.tsv"


def state_pc(img):
    value = None
    if isinstance(img, Image) and img.tag.startswith("l"):
        extra = int(img.early)
        locs = [
            (k + extra, j)
            for k, j in [(256, 26), (230, 113), (223, 113), (231, 54), (224, 54)]
        ]
        value = source_groups(
            img.tag, b"src/graphwar_game_state_manager.rs", {STATE: locs}
        )[STATE]
    if img.names is not None:
        (p,) = img.names[STATE]
        require(value in (None, p), "state symbol")
        value = p
    return value


def player(path, android=False):
    return local_image(path, android, owners=(NAME, TM[:2], ADD[:2]))


# Synthetic state, FIFO, module reference and disjoint old/new roster buffers.
Q = BASE + 0x2000
G = BASE + 0x1000
BUF = BASE + 0x3000
RC = BASE + 0x4000
MEM = BASE + 0x5000
SRC = BASE + 0x6000
SP = BASE + 0x1E000
END = BASE + 0x1F000


def q(*a):
    return pack("<" + "Q" * len(a), *a)


def rq(u, p):
    return unpack("<Q", u.mem_read(p, 8))[0]


class Transition:
    """Record actual storage operations. Instructions writing two words share a PC."""

    def __init__(self, img):
        self.img = img
        self.u = img.vm
        self.entry = state_pc(img)
        self.pc, self.sp, self.ret, self.regs = registers(img)
        self.copies = mac_copies(img)
        self.md = (
            cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
            if img.arm
            else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        )
        self.md.detail = True
        self.u.mem_map(BASE, 0x20000)
        self.u.hook_add(UC_HOOK_CODE, self.code)
        self.u.hook_add(UC_HOOK_MEM_WRITE, self.signal, begin=G + 288, end=G + 288)
        self.u.hook_add(UC_HOOK_MEM_WRITE, self.signal, begin=Q + 16, end=Q + 23)
        self.u.hook_add(UC_HOOK_MEM_WRITE, self.put, begin=G + 72, end=G + 95)
        self.u.hook_add(UC_HOOK_MEM_WRITE, self.put, begin=RC, end=RC + 23)
        self.u.hook_add(UC_HOOK_MEM_READ, self.read, begin=G + 288, end=G + 288)
        self.cache = {}

    # Intervene after the append, when the original releases the queue borrow.
    def signal(self, u, op, p, n, v, _):
        if p == G + 288:
            require(
                not self.signal_trace and n == 1 and v == self.value[-1],
                "initial state",
            )
        elif (v & MASK) == MASK:
            require(len(self.signal_trace) == 1 and n == 8, "event queue acquisition")
        else:
            require(
                len(self.signal_trace) == 2 and n == 8 and not v, "event queue release"
            )
            self.queued(True)
            self.sent = True
            if self.change:
                u.mem_write(G + 288, bytes([self.change]))
        self.signal_trace.append(u.reg_read(self.pc))

    def symbol(self, key, dst):
        if self.img.names is not None:
            require(dst in self.img.names[key], (key, hex(dst)))

    def read(self, u, op, p, n, v, _):
        if self.sent:
            self.reads.append(u.reg_read(self.pc))

    def put(self, u, op, p, n, v, _):
        pc = u.reg_read(self.pc)
        require(len(self.signal_trace) == 3 and self.sent, "access before notification")
        if p in (RC, RC + 16):
            item = "D" if p == RC else ("B" if v == self.previous + 1 else "R")
            require(
                n == 8
                and v == (1 if item == "D" else self.previous + int(item == "B")),
                ("borrow", p, n, v),
            )
        else:
            require(p in (G + 72, G + 80, G + 88) and n in (4, 8, 16), ("write", p, n))
            item = "CPL"[(p - G - 72) // 8]
        self.order.append((item, pc, n, v & MASK))

    # Some players outline the notification (S), enqueue (Q), or both.
    def code(self, u, p, n, _):
        if p not in self.cache:
            op = next(self.md.disasm(u.mem_read(p, n), p))
            self.cache[p] = target(u, op) if op.mnemonic in ("call", "bl") else 0
            if op.mnemonic == "blr":
                self.cache[p] = op.op_str
        dst = self.cache[p]
        if isinstance(dst, str):
            dst = u.reg_read(getattr(arm, "UC_ARM64_REG_" + dst.upper()))
        if not dst:
            return
        a, b, c = (u.reg_read(r) for r in self.regs)
        if dst in self.copies:
            require(c == 72 and a == BUF, "queue copy")
            u.mem_write(a, bytes(u.mem_read(b, c)))
            u.reg_write(self.ret, a)
        elif a == Q:
            self.symbol(INFO, dst)
            require(
                not self.sent and not self.calls and len(self.signal_trace) == 1, "info"
            )
            require((b & 255) == self.value[-1], "info state")
            self.calls.append(("notify", p, dst))
            return
        elif a == Q + 24:
            self.symbol(ADD, dst)
            require(
                not self.sent
                and [c[0] for c in self.calls] in ([], ["notify"])
                and rq(u, Q + 16) == MASK,
                "queue",
            )
            require(u.mem_read(b, 9) == self.value, "outgoing state")
            self.calls.append(("push", p, dst))
            return
        elif a in (G + 224, WEAK):
            require(
                self.sent and len(self.signal_trace) == 3 and len(self.calls) in (1, 2),
                "lookup order",
            )
            self.symbol(LOOKUP, dst)
            self.by_value = a == WEAK
            self.queued(False)
            require(rq(u, RC) == 1 and rq(u, RC + 16) == self.previous, "lookup")
            self.calls.append(("get", p, dst))
            u.mem_write(RC, q(2))
            u.reg_write(self.ret, RC)
        elif (a if self.img.arm else b) == RC + 24:
            self.symbol(TM, dst)
            self.held()
            self.calls.append(("turn", p, dst))
            vec = u.reg_read(arm.UC_ARM64_REG_X8) if self.img.arm else a
            require(SP - 1024 <= vec < SP - 16, ("result address", hex(vec)))
            u.mem_write(vec, self.new)
            u.reg_write(self.ret, vec)
        elif a == MEM:
            self.held(ready_to_free=True)
            require((b, c) == (32, 4), ("dealloc", b, c))
            self.calls.append(("free", p, dst))
        else:
            require(
                SP - 1024 <= a < SP
                and rq(u, a) == RC
                and rq(u, RC) == 2
                and rq(u, RC + 16) == self.previous,
                ("drop", hex(a), hex(dst)),
            )
            self.calls.append(("drop", p, dst))
            return
        u.reg_write(self.pc, p + n)

    def queued(self, busy):
        u = self.u
        require(u.mem_read(BUF, 9) == self.value, "state event")
        require(u.mem_read(BUF + 72, 72) == self.older, "prior event")
        require(
            u.mem_read(Q + 16, 40) == q(MASK if busy else 0, 2, BUF, 1, 2),
            "queue fields",
        )

    def held(self, ready_to_free=False):
        u = self.u
        require(
            rq(u, RC) == 2 and self.order and self.order[0][0] == "B",
            "missing strong or shared loan",
        )
        already_released = any(key == "R" for key, *_ in self.order)
        if ready_to_free:
            self.free_held = not already_released
        require(ready_to_free or not already_released, "early release")
        require(
            rq(u, RC + 16) == self.previous + int(not already_released), "shared loan"
        )
        require(u.mem_read(G + 72, 24) == self.old, "old vector released early")

    def run(self, phase, change, previous=0, empty=False):
        u = self.u
        self.previous = previous
        self.change = change
        self.sent = False
        self.value = q(HIGH + 30) + bytes([phase])
        self.older = q(HIGH + 30) + b"\1" + bytes(63)
        self.old = q(0, 4, 0) if empty else q(8, MEM, 5)
        self.new = q(4, SRC, 1)
        self.signal_trace = []
        self.free_held = None
        self.by_value = None
        self.reads = []
        self.calls = []
        self.order = []
        u.reg_write(self.sp, SP if self.img.arm else SP - 8)
        if self.img.arm:
            u.reg_write(arm.UC_ARM64_REG_LR, END)
        else:
            u.mem_write(SP - 8, q(END))
        for r, value in zip(self.regs, (G, phase, 0), strict=True):
            u.reg_write(r, value)
        u.mem_write(G + 72, self.old)
        u.mem_write(G + 216, q(Q, WEAK))
        u.mem_write(G + 288, b"\1")
        u.mem_write(Q, q(2, 1, 0, 2, BUF, 1, 1, 0, 8, 0, 0))
        u.mem_write(RC, q(1, 1, previous))
        u.mem_write(BUF, bytes([204]) * 72 + self.older)
        u.mem_write(MEM, pack("<5I", 100, 101, 102, 103, 104))
        u.mem_write(SRC, pack("<I", 777))
        u.emu_start(self.entry, END, count=3000)
        require(
            u.reg_read(self.pc) == END and self.sent and len(self.signal_trace) == 3,
            "return",
        )
        self.queued(False)
        require(u.mem_read(G + 288, 1)[0] == (change or phase), "state")
        require(u.mem_read(RC, 24) == q(1, 1, previous), "release")
        result = bytes(u.mem_read(G + 72, 24))
        require(result in (self.old, self.new), "vector result")
        return result == self.new


def snapshot(tr, active, empty):
    require(
        [key for key, *_ in tr.calls][:1] in (["notify"], ["push"]),
        "missing notification",
    )
    notes = [c for c in tr.calls if c[0] in ("notify", "push")]
    require(
        [c[0] for c in notes] in (["push"], ["notify"], ["notify", "push"]),
        "notification paths",
    )
    after = tr.calls[len(notes) :]
    signal, _, unlock = tr.signal_trace
    require(len(tr.reads) <= 1, "selector reads")
    read = tr.reads[0] if tr.reads else 0
    if not active:
        require(
            not tr.order and not after and tr.by_value is None and tr.free_held is None,
            "untouched roster",
        )
        return (signal, tuple(notes), unlock, read), None
    keys = [k for k, pc, dst in after]
    expected = ["get", "turn"] + ([] if empty else ["free"])
    require(keys in (expected, expected + ["drop"]), ("replacement", keys))
    require(tr.by_value is not None, "module convention")
    if not empty:
        require(tr.free_held is not None, "old storage")
    else:
        require(tr.free_held is None, "freed empty storage")
    trace = "".join(key for key, *_ in tr.order)
    require(
        len(trace) == 6
        and trace[0] == "B"
        and trace[-1] == "D"
        and sorted(trace[1:-1]) == sorted("CPLR"),
        ("writes", trace),
    )
    words = dict(zip("CPL", unpack("<3Q", tr.new), strict=True))
    for key, pc, size, value in tr.order:
        if key in words:
            require(
                size == 8 and value == words[key], ("stored word", key, size, value)
            )
    addresses = tuple((k, p) for k, p, _, _ in tr.order)
    return (signal, tuple(notes), unlock, read), (
        tuple(c for c in after if c[0] != "free"),
        tr.by_value,
        addresses,
    )


def expect_paths(observed, base, early, phase, change):
    selected = change if change and early else phase
    require(observed == base[selected], ("selection", phase, change, selected))


def measure(img):
    tr = Transition(img)
    base = {}
    modes = {}
    for phase in (2, 3, 4):
        active = tr.run(phase, 0)
        require(active == (phase != 3), "ordinary branch")
        base[phase] = snapshot(tr, active, False)
        if active:
            modes[phase] = (
                tr.free_held,
                tuple(c[1:] for c in tr.calls if c[0] == "free"),
            )
    require(
        len({v[0] for v in base.values()}) == 1 and modes[2][0] == modes[4][0],
        "shared phase processing",
    )
    early = bool(base[2][0][-1])
    for phase in (2, 3, 4):
        active = tr.run(phase, 0, 2, True)
        expect_paths(snapshot(tr, active, True), base, early, phase, 0)
    for phase, change in ((2, 3), (3, 2), (3, 4), (4, 3), (4, 2), (2, 4)):
        active = tr.run(phase, change, 2)
        expect_paths(snapshot(tr, active, False), base, early, phase, change)
        if active:
            require(
                (tr.free_held, tuple(c[1:] for c in tr.calls if c[0] == "free"))
                == modes[change if early else phase],
                "free loan",
            )
    (signal, notes, unlock, read), a = base[2]
    _, b = base[4]
    calls, by_value, seq = a
    other, other_value, different = b
    require(
        tuple(v[-1] for v in calls) == tuple(v[-1] for v in other)
        and by_value == other_value,
        "two roster operations",
    )
    joined = seq[1:] == different[1:] and modes[2] == modes[4]
    require([k for k, _ in seq] == [k for k, _ in different], "replacement order")
    order = "".join(k for k, _ in seq[1:])
    pair = tuple(
        i
        for i, (lhs, rhs) in enumerate(
            zip(
                (calls[0][1], seq[0][1], calls[1][1]),
                (other[0][1], different[0][1], other[1][1]),
                strict=True,
            )
        )
        if lhs != rhs
    )
    require(len(pair) in (0, 3), ("partially shared path", pair))
    fields = dict(seq)
    labels = tuple(k for k, pc, dst in notes)
    mode = "".join("Q" if k == "push" else "S" for k in labels)
    held, ((free, allocator),) = modes[2]
    result = (
        "reload" if read else "input",
        "two" if pair else "one",
        mode,
        "value" if by_value else "reference",
        order,
        ("held" if held else "released"),
        ("joined" if joined else "separate"),
    )
    addrs = (
        tr.entry,
        signal,
        notes[0][1],
        notes[0][2],
        unlock,
        read,
        calls[0][1],
        seq[0][1],
        calls[1][1],
        other[0][1],
        different[0][1],
        other[1][1],
        calls[0][-1],
        calls[1][-1],
        free,
        allocator,
        *(fields[k] for k in "CPLRD"),
    )
    return result, addrs


def original_signature(tag, arch):
    """Expected from independent call sites and memory operations, not player code."""
    if tag.startswith("m"):
        order = "CPLRD" if arch == "arm64" else "LPCRD"
    else:
        order = "CPRLD" if tag == "a60" else "LCPRD"
    return (
        "reload" if int(tag[1:3]) < 53 else "input",
        "two",
        "Q",
        "reference",
        order,
        "held",
        "joined",
    )


def original_row(img):
    sig, pcs = measure(img)
    require(sig == original_signature(img.tag, img.arch), (img.tag, img.arch, sig))
    return "\t".join((img.tag, img.arch, *sig, *(hex(p) if p else "-" for p in pcs)))


HEADER = (
    "build arch selector paths notify weak order free tail "
    "set_state store emit_call emit_target queue_release read "
    "lookup2 borrow2 query2 lookup4 borrow4 query4 "
    "lookup_target turn_target free_call free_target cap ptr length release decrement"
)


def originals():
    seen = set()
    yield "\t".join(HEADER.split())
    for img in images():
        key = (img.tag, img.arch)
        require(key not in seen, ("duplicate", key))
        seen.add(key)
        yield original_row(img)
    require(
        Counter(k[0] for k, a in seen) == {"l": 11, "w": 10, "m": 19},
        "desktop releases",
    )
    require(len({k for k, a in seen}) == 31, "desktop packages")
    yield original_row(player(REF / "steam/android-2.0.60/libgraphwarrust.so", True))


PROFILES = ("linux96", "win96", "arm96", "arm96c", "linux99", "arm99", "arm99b")
CASES = (
    "argument",
    "field",
    "argument-outlined",
    "field-outlined",
    "delayed",
    "held",
    "combined",
    "argument-single",
    "field-single",
)


def state_body(path, entry):
    if path.suffix == ".dll":
        image = PE(path)
        start = entry - image.image_base
        (end,) = [hi for lo, hi in image.pdata_funcs() if lo == start]
        width = end - start
    else:
        image = Elf64(path)
        (width,) = {
            s["size"] for s in image.symtab() if s["type"] == 2 and s["value"] == entry
        }
    require(0 < width < 16384, "extent")
    raw = image.read(entry, width)
    require(len(raw) == width, "short function")
    return raw


def variant_signature(profile, name):
    require(profile in PROFILES and name in CASES, "unknown build role")
    store = "CPRLD" if profile in ("arm96", "arm96c") else "LCPRD"
    if name.endswith("-single"):
        return ("input", "two", "S", "value", "LCPRD", "held", "joined")
    if name == "delayed":
        return ("input", "two", "Q", "reference", "RLCPD", "released", "separate")
    paths = "one" if name == "combined" else "two"
    queue = "SQ" if name.endswith("-outlined") else "Q"
    return ("input", paths, queue, "reference", store, "held", "joined")


def check_variant(profile, key, sig):
    require(sig == variant_signature(profile, key), (profile, key, sig))


def compare_bodies(bodies):
    require(
        set(bodies) == set(CASES) and all(bodies.values()),
        "incomplete set_state comparison",
    )
    for suffix in ("", "-outlined", "-single"):
        require(
            bodies["argument" + suffix] == bodies["field" + suffix],
            ("selector bytes", suffix),
        )
    require(bodies["held"] == bodies["argument"], "explicit loan")
    for key in ("combined", "delayed"):
        require(bodies[key] != bodies["argument"], ("indistinguishable control", key))


def check_producer(profile, data):
    # Every player has standard library file locations, including PE without .comment.
    rev = (
        b"ac68faa20c58cbccd01ee7208bf3b6e93a7d7f96"
        if "96" in profile
        else b"58cf8f9c35b355199727627d07ae34a4e2846d67"
    )
    require(
        set(re.findall(rb"rustc[/\\]([0-9a-f]{40})[/\\]", data)) == {rev},
        ("rustc", profile),
    )


def check_platform(img, profile, path):
    require(
        img.arm == profile.startswith("arm") and img.win == (profile == "win96"),
        "platform",
    )
    if img.arm:
        from pending_boundaries import image

        _, _, identity = image(path)
        rust = "1.96.0" if profile.startswith("arm96") else "1.99.1"
        ndk = (
            ("r27-beta2", "11902837")
            if profile in ("arm96", "arm99b")
            else ("r27c", "12479018")
        )
        require(identity == (29, rust, *ndk), ("Android build", identity))


def check_matrix(profile, folder):
    require(profile in PROFILES, "profile")
    ext = ".dll" if profile == "win96" else ".so"
    paths = {key: folder / (key + ext) for key in CASES}
    require(all(p.is_file() for p in paths.values()), "missing player")
    require(
        (folder / "source" / "Cargo.toml").is_file()
        and not (folder / "source/re").exists(),
        "standalone player tree",
    )
    bodies = {}
    hashes = {}
    for key, path in paths.items():
        data = path.read_bytes()
        check_producer(profile, data)
        img = player(path)
        check_platform(img, profile, path)
        sig, pcs = measure(img)
        check_variant(profile, key, sig)
        require(pcs[-5] == pcs[-4], (key, "capacity and pointer instruction"))
        raw = state_body(path, pcs[0])
        bodies[key] = raw
        hashes[key] = sha256(data).hexdigest()
        print(
            hashes[key],
            key,
            *sig,
            hex(pcs[0]),
            len(raw),
            sha256(raw).hexdigest(),
            flush=True,
        )
    compare_bodies(bodies)
    print(
        "Whole libraries equal for",
        *(
            key
            for key in CASES
            if key.startswith("field")
            and hashes[key] == hashes[key.replace("field", "argument")]
        ),
    )


def main():
    parser = ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument(
        "--check",
        action="store_true",
        help="Check the 40 desktop slices and Android 2.0.60.",
    )
    group.add_argument(
        "--matrix",
        nargs=2,
        metavar=("PROFILE", "DIR"),
        help="Check nine local player libraries.",
    )
    args = parser.parse_args()
    if args.matrix:
        profile, folder = args.matrix
        check_matrix(profile, Path(folder))
        return
    entries = list(originals())
    require(
        len(entries) == 42
        and "\n".join(entries) + "\n" == TABLE.read_text(encoding="ascii"),
        "pending_state_history.tsv differs",
    )
    print("40 desktop slices + Android: 6 ordinary and 6 phase substitutions per image")


if __name__ == "__main__":
    main()
