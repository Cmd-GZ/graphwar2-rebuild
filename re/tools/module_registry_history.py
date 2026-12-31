"""Execute each retained weak registry lookup, stopping before panic machinery.

Synthetic handles with no sockets, user data or host client. On the five
2.0.60 images and optional players, use actual registration, replacement,
weak and strong lookup, alias and wrong dynamic type. No final release of
synthetic payloads. The empty map uses an aligned sentinel and zero items.
Watch actual owner and borrow-word writes,
early returns, call boundaries and error locations in each mapped image.
"""

import gc
from hashlib import sha256
from itertools import chain
from argparse import ArgumentParser
from collections import Counter
from pathlib import Path
from struct import pack, unpack
import subprocess

from module_container_oracle import targets
import capstone as cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_WRITE
from unicorn.arm64_const import UC_ARM64_REG_LR
from desktop_history_vm import (
    BASE,
    LOOKUP,
    MASK,
    Image,
    call_resolver,
    images,
    local_image,
    registers,
    source_locations,
    source_references,
)
from opening_history import AND
from pending_state_history import check_platform, check_producer
from itch_reference import require

FILE = b"src/graphwar_module_container.rs"
GET = LOOKUP[:2] + ("get_module",)
STRONG = BASE + 0x200
HANDLE = BASE + 0x100
SENTINEL = BASE + 0x300
STACK = BASE + 0x2000
END = BASE + 0x3000
MAX = MASK // 2
PROFILES = ("linux96", "linux96v0", "linux99", "arm96", "arm99", "win96")
RELEASE = (30, 28)
OLD = (46, 26)
# kind, weak target, strong references, outstanding borrows
CASES = (
    ("unset", MASK, 1, MASK),
    ("expired", STRONG, 0, MASK),
    ("empty", STRONG, 1, 0),
    ("shared", STRONG, 1, 2),
    ("last", STRONG, 1, MAX - 1),
    ("exclusive", STRONG, 1, MASK),
    ("saturated", STRONG, 1, MAX),
)


def q(*words):
    return pack("<" + len(words) * "Q", *words)


def weak_entries(img, check_site):
    named = img.names[LOOKUP] if img.names is not None else None
    if isinstance(img, Image) and img.tag.startswith("l"):
        hits, lengths = source_references(img.tag, FILE)
        require(hits.keys() <= lengths.keys(), img.tag)
        require(all(rows == [check_site] for rows in hits.values()), img.tag)
        require(named is None or set(named) == set(hits), img.tag)
        named = hits.keys()
    early = isinstance(img, Image) and img.early
    require(len(set(named)) == len(named) == 20 - early, (img.tag, named))
    return sorted(named)


def check_writes(actual, strong, borrow, expired, context):
    expected = [] if expired else [(0, strong + 1)]
    if not expired and borrow < MAX:
        expected += [(16, borrow + 1), (16, borrow), (0, strong)]
    require(actual == expected, context)


class Weak:
    def __init__(self, img, site):
        self.img = img
        self.vm = u = img.vm
        self.pc, self.sp, self.ret, self.args = registers(img)
        locs = source_locations(img, {FILE: 0})[0]
        require(set(locs) == {site}, (img.tag, "borrow location", locs))
        self.location = locs[site]
        self.entries = weak_entries(img, site)
        md = (
            cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
            if img.arm
            else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        )
        md.detail = True
        self.resolve = call_resolver(img, md)
        u.mem_map(BASE, 0x4000)
        u.mem_write(SENTINEL, b"\xff" * 16)
        u.hook_add(UC_HOOK_CODE, self.code)
        u.hook_add(
            UC_HOOK_MEM_WRITE | UC_HOOK_MEM_READ,
            self.access,
            begin=STRONG,
            end=STRONG + 71,
        )

    def code(self, u, p, n, _):
        dest = self.resolve(p, n)
        if dest is None:
            return
        self.calls.append((p, dest, u.reg_read(self.args[0])))
        if self.calls[-1][2] == self.location:
            u.emu_stop()

    def access(self, u, op, p, n, v, _):
        if op == UC_MEM_WRITE:
            require(n == 8, ("unexpected write", p, n))
            self.writes.append((p - STRONG, v & MASK))
        else:
            self.reads.add(p - STRONG)

    def run(self, entry, kind, weak, strong, borrow):
        u = self.vm
        u.mem_write(HANDLE, q(weak))
        u.mem_write(STRONG, q(strong, 2, borrow, SENTINEL, 0, 0, 0, 123, 456))
        u.reg_write(self.args[0], HANDLE)
        if self.img.arm:
            u.reg_write(self.sp, STACK)
            u.reg_write(UC_ARM64_REG_LR, END)
        else:
            u.reg_write(self.sp, STACK - 8)
            u.mem_write(STACK - 8, q(END))
        self.calls, self.writes, self.reads = [], [], set()
        u.emu_start(entry, END, count=400)
        expired = weak == MASK or strong == 0
        busy = not expired and borrow >= MAX
        context = (
            self.img.tag,
            self.img.arch,
            kind,
            hex(entry),
            self.calls,
            self.writes,
            self.reads,
        )
        if busy:
            require(len(self.calls) == 1 and self.calls[0][2] == self.location, context)
            require(u.reg_read(self.pc) == self.calls[0][0], context)
        else:
            require(u.reg_read(self.pc) == END and u.reg_read(self.ret) == 0, context)
            if not expired:
                require(48 in self.reads, context)
            require(len(self.calls) <= 1, context)
            if self.calls:
                p, d, arg = self.calls[0]
                require(not expired and arg == STRONG + 24, context)
                if self.img.names is not None and GET in self.img.names:
                    require(d in self.img.names[GET], context)
        check_writes(self.writes, strong, borrow, expired, context)
        if expired:
            require(self.reads == (set() if weak == MASK else {0}), context)
        elif busy:
            require(self.reads == {0, 16}, context)
        return tuple((src, dest) for src, dest, _ in self.calls)

    def measure(self):
        outlined = {}
        panics = {}
        for entry in self.entries:
            calls = [self.run(entry, *case) for case in CASES]
            require(calls[2] == calls[3] == calls[4], (entry, calls))
            require(calls[5] == calls[6], (entry, calls))
            if calls[2]:
                (outlined[entry],) = calls[2]
            (panics[entry],) = calls[5]
        require(len(set(x[1] for x in panics.values())) == 1, panics)
        return len(panics), outlined, next(iter(panics.items()))


ADD = LOOKUP[:2] + ("add_module",)
CTRL, VALUES = BASE + 0x5000, BASE + 0x6000


def symbols(img, path):
    if img.tag == "l60":
        rows = list(targets("x86"))
        return {
            name: {r[i] for r in rows if r[i]}
            for i, name in enumerate([ADD, GET, LOOKUP], 2)
        }
    if not path or ADD in img.names:
        return img.names
    result = {}
    text = subprocess.check_output(["nm", "-nC", "--defined-only", path], text=True)
    for name in [ADD, GET, LOOKUP]:
        owner = "::".join(("gw2_rebuild", *name[:2]))
        prefix = f"<{owner}>::{name[-1]}::<gw2_rebuild::"
        result[name] = {
            int(s.split()[0], 16)
            for s in text.splitlines()
            if s.split(maxsplit=2)[-1].startswith(prefix)
        }
    return result


class Live(Weak):
    def __init__(self, img, site, path=None):
        self.enabled = False
        super().__init__(img, site)
        self.nodes = symbols(img, path)

    def enable(self):
        """Prepare a separate preallocated map after the empty-table calls."""
        self.enabled = True
        img = self.img
        self.vm.mem_map(BASE + 0x4000, 0xC000)
        self.vm.mem_write(STRONG, q(1, 2, MASK, CTRL, 63, 56, 0, 123, 456))
        self.vm.mem_write(HANDLE, q(STRONG))
        self.vm.mem_write(CTRL, b"\xff" * 80)
        self.vm.hook_add(
            UC_HOOK_MEM_WRITE, self.payload, begin=VALUES, end=VALUES + 512 * 50 - 1
        )
        for i in range(50):
            self.vm.mem_write(VALUES + 512 * i, q(2, 1, MASK))
        self.vm.ctl_flush_tb()
        require(
            [len(self.nodes[k]) for k in [ADD, GET, LOOKUP]] == [25, 23, 20], img.tag
        )
        require(set(self.entries) == set(self.nodes[LOOKUP]), img.tag)

    def code(self, u, p, n, _):
        if not self.enabled:
            return super().code(u, p, n, _)
        if p in self.nodes[GET]:
            require(u.reg_read(self.args[0]) == STRONG + 24, "shared container payload")
            self.calls.append(p)

    def payload(self, u, op, p, n, v, _):
        require(n == 8 and (p - VALUES) % 512 == 0, "unexpected payload access")
        self.events.append(("rc", p, v & MASK))

    def access(self, u, op, p, n, v, _):
        if not self.enabled:
            return super().access(u, op, p, n, v, _)
        if op == UC_MEM_WRITE and p < STRONG + 24:
            require(n == 8, "word size")
            self.events.append(("registry", p - STRONG, v & MASK))

    def call(self, pc, *args):
        u = self.vm
        for i, arg in enumerate(args):
            u.reg_write(self.args[i], arg)
        if self.img.arm:
            u.reg_write(self.sp, STACK)
            u.reg_write(UC_ARM64_REG_LR, END)
        else:
            u.reg_write(self.sp, STACK - 8)
            u.mem_write(STACK - 8, q(END))
        self.events, self.calls = [], []
        u.emu_start(pc, END, count=2000)
        require(
            u.reg_read(self.pc) == END,
            (self.img.tag, hex(pc), hex(u.reg_read(self.pc)), self.events, self.calls),
        )
        return u.reg_read(self.ret)

    def word(self, p):
        return unpack("<Q", self.vm.mem_read(p, 8))[0]

    def install(self):
        """Supply a caller-owned Rc, then replace its target and re-register the alias."""
        for i, entry in enumerate(sorted(self.nodes[ADD])):
            prev = VALUES + 1024 * i
            curr = prev + 512
            for new, old in [(prev, None), (curr, prev), (curr, curr)]:
                if old == curr:
                    self.vm.mem_write(curr, q(3))
                self.call(entry, STRONG + 24, new)
                expect = [("rc", new, 4 if old == curr else 3)]
                if old:
                    expect.append(("rc", old, 3 if old == curr else 1))
                expect.append(("rc", new, 2))
                require(
                    self.events == expect,
                    (self.img.tag, "add", i, hex(entry), self.events, expect),
                )
                require(self.word(STRONG + 48) == i + 1, ("count", i))
        self.vm.mem_write(STRONG + 16, q(2))
        self.slots = {
            self.word(CTRL - (i + 1) * 32 + 16): CTRL - (i + 1) * 32 + 24
            for i, flag in enumerate(bytes(self.vm.mem_read(CTRL, 64)))
            if flag < 128
        }
        require(
            set(self.slots) == {VALUES + 1024 * i + 512 for i in range(25)}, self.slots
        )
        self.vtables = {ptr: self.word(slot) for ptr, slot in self.slots.items()}
        require(len(set(self.vtables.values())) == 25, "table count")

    def query(self):
        """Match the entered strong query to the handle, not just to any lookup."""
        found = {}
        for method in [GET, LOOKUP]:
            weak = method == LOOKUP
            found[method] = {}
            prefix = [("registry", 0, 2), ("registry", 16, 3)] if weak else []
            suffix = [("registry", 16, 2), ("registry", 0, 1)] if weak else []
            for pc in sorted(self.nodes[method]):
                arg = HANDLE if weak else STRONG + 24
                v = self.call(pc, arg)
                expect = prefix + [("rc", v, 3)] + suffix
                require(
                    v in self.slots and self.events == expect,
                    (self.img.tag, hex(pc), hex(v), self.events, self.calls),
                )
                require(self.word(v + 16) == MASK, ("payload borrowed", v))
                self.vm.mem_write(v, q(2))
                called = self.calls if weak else []
                found[method][v] = (pc, tuple(called))
                right = self.vtables[v]
                wrong = next(p for p in self.vtables.values() if p != right)
                self.vm.mem_write(self.slots[v], q(wrong))
                missed = self.call(pc, arg)
                expect = prefix + [("rc", v, 3), ("rc", v, 2)] + suffix
                require(
                    missed == 0
                    and self.events == expect
                    and (not weak or self.calls == called),
                    (
                        self.img.tag,
                        "wrong",
                        hex(pc),
                        hex(missed),
                        self.events,
                        self.calls,
                    ),
                )
                self.vm.mem_write(self.slots[v], q(right))
        require(
            len(found[GET]) == 23
            and len(found[LOOKUP]) == 20
            and len(found[GET].keys() | found[LOOKUP].keys()) == 25,
            found,
        )
        for ptr, (pc, calls) in found[LOOKUP].items():
            if calls:
                require(
                    ptr in found[GET] and calls == (found[GET][ptr][0],),
                    (ptr, pc, calls),
                )
        return {pc: calls[0] for pc, calls in found[LOOKUP].values() if calls}


def trial(img, label, old=False, path=None):
    site = OLD if old else RELEASE
    live = img.tag in ("m60", "w60", "l60", "a60") or path is not None
    m = Live(img, site, path) if live else Weak(img, site)
    n, called, (entry, (source, dest)) = m.measure()
    require(len(called) == (18 if old else 0), (label, "outlined lookups", len(called)))
    if live:
        m.enable()
        m.install()
        edges = m.query()
        require(
            edges == {pc: b for pc, (a, b) in called.items()},
            (label, "strong/weak edges"),
        )
        print(
            label,
            img.arch,
            "25 initial + replacement + alias, 23 strong and 20 weak hit + mismatch",
        )
    print(
        label,
        img.arch,
        n,
        "queries",
        n * len(CASES),
        "cases",
        len(called),
        "calls",
        "at",
        hex(entry),
        hex(source),
        hex(dest),
        site,
        "first",
        [hex(v) for v in next(iter(called.values()), ())],
    )
    return n, len(called)


def reference_images(owner):
    seen = set()
    for img in chain(images(), [local_image(AND, True, owners=(owner,))]):
        key = img.tag, img.arch
        require(key not in seen, ("duplicate reference", key))
        seen.add(key)
        yield img
        del img
        gc.collect()
    require(len(seen) == 41, ("incomplete reference set", seen))


def check_symbols(profile, symbols):
    prefix = "_R" if profile in ("linux96v0", "linux99", "arm99") else "_ZN"
    names = [
        s.split()[-1]
        for s in symbols.splitlines()
        if "23GraphwarModuleContainer13get_module_wk" in s
    ]
    require(
        len(set(names)) == len(names) == 20
        and all(n.startswith(prefix) for n in names),
        ("weak lookup symbols", profile, len(names)),
    )


def player_images(root, role, owner):
    seen = set()
    for profile in PROFILES:
        path = root / profile / (role + (".dll" if profile == "win96" else ".so"))
        data = path.read_bytes()
        check_producer(profile, data)
        raw = subprocess.check_output(["nm", "--defined-only", path], text=True)
        check_symbols(profile, raw)
        digest = sha256(data).digest()
        require(digest not in seen, ("duplicate player", profile, role))
        seen.add(digest)
        del data
        img = local_image(path, owners=(owner,))
        check_platform(img, profile, path)
        img.tag = profile
        yield img, path
        del img
        gc.collect()


def players(root, role, old):
    for img, path in player_images(root, role, LOOKUP[:2]):
        trial(img, img.tag, old, path)


def check_reference(summary):
    require(summary == Counter({(20, 0): 25, (19, 0): 16}), summary)
    require(sum(n * count for (n, _), count in summary.items()) == 804, "query total")


def negative():
    img = local_image(AND, True, owners=(LOOKUP[:2],))
    try:
        Weak(img, OLD)
    except ValueError as exc:
        require(exc.args[0][1] == "borrow location", exc.args)
    else:
        raise AssertionError("accepted misplaced weak borrow")
    probe = Weak(img, RELEASE)
    pc = probe.entries[0]
    # Alter only one recorded word per run, retaining the original guest execution.
    for index in range(4):
        probe.run(pc, *CASES[3])
        bad = list(probe.writes)
        dst, value = bad[index]
        bad[index] = dst, value + 1
        try:
            check_writes(bad, 1, 2, False, "contrast")
        except ValueError as exc:
            require(exc.args == ("contrast",), exc.args)
        else:
            raise AssertionError(("accepted changed ownership", index))
    print("Rejected wrong registry location and four changed owner/borrow writes")


def main():
    require(__debug__, "run without -O")
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--players", type=Path)
    opts = parser.parse_args()
    summary = Counter()
    for img in reference_images(LOOKUP[:2]):
        summary[trial(img, img.tag)] += 1
    check_reference(summary)
    print("Reference counts", summary)
    if opts.players:
        players(opts.players, "baseline", True)
        players(opts.players, "candidate", False)
    else:
        print("Player cases NOT RUN")
    if opts.negative:
        negative()
    else:
        print("Negative controls NOT RUN")


if __name__ == "__main__":
    main()
