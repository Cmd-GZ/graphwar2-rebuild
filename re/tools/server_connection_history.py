"""Compare server connection source locations and the operations that reach them.

Use all 41 pinned images for static checks. For Linux, feed local values to
the constructor, callbacks and tick without opening any sockets. The strict
player comparison is separate from the 23-location historical control.
"""

from argparse import ArgumentParser
from collections import Counter
from itertools import chain
from pathlib import Path
from struct import unpack
import gc
import subprocess

from capstone.x86_const import X86_OP_MEM, X86_REG_RIP, X86_REG_RSP
from unicorn import UC_HOOK_CODE, UC_QUERY_TIMEOUT

from connection_callback_lifetime import Guest, Done, HIGH, MASK, q, w
from desktop_history_vm import images, source_locations, source_references
from effect_replacement_history import AND, PROFILES, machine
from itch_reference import require
from player_machine import AX, IP, SP
from server_accept_sites import FILE, LOC, LinuxElf, decode
from server_constructor_loans import Loans, constructor
from v3_gap_b6_backend_drop import resolve_x64_call

# Calls and borrows sorted by source location, not by arrival time.
KEYS = (
    "address",
    "socket.loan",
    "socket.mode",
    "subscriptions.loan",
    "peer.mode",
    "register.lookup",
    "register.loan",
    "remove.lookup",
    "remove.loan",
    "ban.lookup",
    "ban.read",
    "ban.write",
    "ban.kind",
    "clear.lookup",
    "clear.loan",
    "receive.clock",
    "receive.time",
    "expiry.clock",
    "expiry.time",
    "expiry.queue",
    "remove.kind",
    "unicast.kind",
    "unicast.queue",
    "broadcast.queue",
)


def coords(entries):
    return [tuple(map(int, s.split(":"))) for s in entries]


CURRENT = dict(zip(KEYS, coords(LOC), strict=True))
EARLY = dict(
    zip(
        KEYS[:5] + KEYS[15:],
        coords(
            """
49:59 67:28 67:76 69:28 190:42 214:99 215:41 247:105 248:41 259:38
272:18 282:18 292:38 306:38""".split()
        ),
        strict=True,
    )
)
# 950286b8 routed both expiry and unicast through queue_removal().
PREVIOUS = dict(
    zip(
        KEYS,
        coords(
            """
120:48 135:14 138:14 140:17 231:50 232:105 233:26 305:93 306:14
318:93 319:27 323:22 316:13 330:93 331:14 252:18 253:29 279:14
280:25 218:14 293:13 341:18 218:14 356:22""".split()
        ),
        strict=True,
    )
)


def verify_keys(found, expected):
    require(
        found.keys() == expected.keys(),
        ("operation keys", found.keys() ^ expected.keys()),
    )
    for k, p in found.items():
        require(p == expected[k], (k, p, expected[k]))


def verify_sites(img, expected):
    actual = source_locations(img, {FILE: 0})[0]
    require(
        actual.keys() == set(expected.values()),
        (img.tag, img.arch, "sites", actual.keys() ^ set(expected.values())),
    )


LATE_GROUPS = {
    0x4500C0: KEYS[:4],
    0x45B020: KEYS[4:7] + KEYS[15:20],
    0x45A7B0: KEYS[7:9] + ("remove.kind",),
    0x45AD30: KEYS[9:13],
    0x45A6B0: KEYS[13:15],
    0x45AAB0: KEYS[21:23],
    0x45A560: ("broadcast.queue",),
}
EARLY_GROUPS = {
    0x1B1710: KEYS[:4],
    0x1B23A0: ("peer.mode",) + KEYS[15:20],
    0x9C090: ("remove.kind",),
    0x9C0A0: ("unicast.kind",),
    0x1B2C50: ("unicast.queue",),
    0x1B2E00: ("broadcast.queue",),
}


def check_owners(tag, expected, ranges):
    hits, _ = source_references(tag, FILE)
    verify_groups(tag, expected, ranges, hits)


def verify_groups(tag, expected, ranges, hits):
    used = []
    by_value = {tuple(sorted(v)): p for p, v in hits.items()}
    require(len(by_value) == len(hits), (tag, "duplicate group"))
    for start, keys in ranges.items():
        points = [expected[k] for k in keys]
        found = by_value.get(tuple(sorted(points)))
        require(found is not None, (tag, "missing group", keys))
        if tag in ("l50", "l60"):
            require(found == start, (tag, hex(start), hex(found)))
        used.extend(keys)
    require(
        sorted(expected) == sorted(used) and len(hits) == len(ranges),
        (tag, "unaccounted location group"),
    )


def history():
    require(
        len(set(CURRENT.values())) == 24 and len(set(EARLY.values())) == 14,
        "location count",
    )
    linux_counts = Counter()
    totals = Counter()
    seen = set()
    for img in chain(images(), [machine(AND)]):
        key = img.tag, img.arch
        require(key not in seen, key)
        seen.add(key)
        expected = EARLY if img.early else CURRENT
        verify_sites(img, expected)
        if img.tag.startswith("l"):
            check_owners(img.tag, expected, EARLY_GROUPS if img.early else LATE_GROUPS)
            linux_counts[len(expected)] += 1
        totals[len(expected)] += 1
        del img
        gc.collect()
    require(linux_counts == {14: 5, 24: 6}, linux_counts)
    require(totals == {14: 16, 24: 25}, totals)
    print("Original locations: 16 early images x 14 and 25 later images x 24")


def code(guest):
    if guest.ref:
        elf = LinuxElf(guest.binary_file)
        return 0x4500C0, elf.disasm_fde, guest.rq(0x9BBCD8)

    [start] = {a for a, n in guest.symbols if constructor(n)}
    lines = subprocess.check_output(
        ["nm", "-n", "-S", str(guest.binary_file)], text=True
    )
    sizes = {
        int(f[0], 16): int(f[1], 16)
        for line in lines.splitlines()
        if len(f := line.split(None, 3)) == 4 and f[2] in ("t", "T")
    }

    def body(pc):
        return decode(guest.rd(pc, sizes[pc]), pc)

    return start, body, guest.one("<std::net::tcp::TcpListener>::local_addr")


class ServerSites(Guest):
    """Control only our room state and the results of the guest's I/O calls."""

    def __init__(self, path):
        super().__init__(path)
        self.capture_site = False
        start, body, self.local = code(self)
        self.ctor = body(start)
        self.references = {}
        for name, pc in self.pc.items():
            if name != "up":
                self.watch(name, body(pc))
        self.watch("new", self.ctor)
        removal = [
            a
            for a, n in self.symbols
            if n.endswith("::GraphwarServerConnectionHandler>::queue_removal")
        ]
        if removal:
            [addr] = removal
            self.watch("queue_removal", body(addr))

    def watch(self, name, instructions):
        for op in instructions:
            if op.mnemonic != "lea" or len(op.operands) != 2:
                continue
            operand = op.operands[1]
            if operand.type != X86_OP_MEM or operand.mem.base != X86_REG_RIP:
                continue
            p = op.address + op.size + operand.mem.disp
            if p not in self.relative_slots or self.rq(p + 8) != len(FILE):
                continue
            if self.rd(self.rq(p), len(FILE)) != FILE:
                continue
            point = unpack("<II", self.rd(p + 16, 8))
            self.references.setdefault(name, []).append(point)
            self.uc.hook_add(
                UC_HOOK_CODE,
                self.capture,
                user_data=point,
                begin=op.address,
                end=op.address,
            )

    def capture(self, u, pc, size, point):
        if self.capture_site:
            self.site = (FILE.decode(), *point)
            self.log.append("location")
            raise Done

    def address(self):
        # Resume immediately after local_addr with a synthetic Result.
        [i] = [
            i
            for i, op in enumerate(self.ctor)
            if op.mnemonic == "call"
            and (dst := resolve_x64_call(op, self.relative_slots))
            and dst[0] == self.local
        ]
        test, compare, branch = self.ctor[i + 1 : i + 4]
        field = test.operands[1]
        require(
            test.mnemonic == "movzx"
            and field.type == X86_OP_MEM
            and field.mem.base == X86_REG_RSP
            and field.size == 2
            and compare.mnemonic == "cmp"
            and compare.operands[1].imm == 2
            and branch.mnemonic == "je",
            "local result",
        )
        top = self.STACK_BASE + self.STACK_SIZE - 0x2000
        out = top + field.mem.disp
        after = branch.address + branch.size
        self.capture_site = True
        for flag in (0, 1, 2):
            self.uc.reg_write(SP, top)
            self.uc.reg_write(AX, out)
            self.wr(out, q(flag, (11 << 32) | 2 if flag == 2 else 0) + bytes(16))
            self.site = None
            self.log = []
            try:
                self.uc.emu_start(test.address, after, count=24, timeout=200_000)
            except Done:
                pass
            require(not self.uc.query(UC_QUERY_TIMEOUT), "address timeout")
            if flag != 2:
                require(
                    self.site is None and self.uc.reg_read(IP) == after, "valid address"
                )
        require(self.site is not None and self.log == ["location"], "address failure")
        return self.site[1:]

    def invoke(self, pc, *args, **kw):
        if self.active:
            # The fixture's last frame is at tick 20. Keep the clocks
            # independent of the observation time for the borrow tests.
            self.wr(self.server + 126, bytes([self.single]))
            self.wr(self.queue + 16, q(self.busy))
            self.time = self.alloc(160)
            self.wr(self.time, q(3, 1, MASK if self.clock_busy else 0))
            self.wr(self.time + 88, w(self.now))
            if self.wrong:
                # Supply a different, valid event directly to a typed callback.
                if pc == self.pc["ban"]:
                    self.wr(self.event, q(HIGH + 6, self.none, 0, 0) + w(7))
                else:
                    self.wr(self.event, q(HIGH + 72) + w(7, 7))
        return super().invoke(pc, *args, **kw)

    def clock(self, u):
        self.log.append("tick")
        return 0 if self.no_module else self.time

    def nonblock(self, u):
        result = super().nonblock(u)
        return (11 << 32) | 2 if self.io_error else result

    def exercise(
        self,
        method,
        *,
        wrong=False,
        io_error=False,
        busy=0,
        clock_busy=False,
        now=621,
        single=True,
        **kw,
    ):
        self.busy, self.clock_busy = busy, clock_busy
        self.now, self.single = now, single
        self.wrong, self.io_error = wrong, io_error
        self.capture_site = wrong or io_error
        return self.case(method, **kw)


def linux(path, expected):
    guest = ServerSites(path)
    obs = {"address": guest.address()}
    obs.update(zip(KEYS[1:4], Loans(path, False).check_all(), strict=True))
    traces = {}

    def event(key, method, last, **options):
        log, site = guest.exercise(method, **options)
        require(site and log[-1] == last, (key, log, site))
        traces[key] = log
        obs[key] = site[1:]
        owner = (
            "queue_removal"
            if expected is PREVIOUS and key in ("expiry.queue", "unicast.queue")
            else method
        )
        require(obs[key] in guest.references[owner], (key, owner, site))

    event("peer.mode", "tick", "location", accept_ok=True, io_error=True)
    event("register.lookup", "tick", "panic:unwrap", accept_ok=True, no_module=True)
    event("register.loan", "tick", "panic:exclusive", accept_ok=True, borrowed=1)
    for name in ("remove", "clear"):
        event(name + ".lookup", name, "panic:unwrap", no_module=True)
        event(name + ".loan", name, "panic:exclusive", borrowed=1)
    event("ban.lookup", "ban", "panic:unwrap", no_module=True)
    event("ban.read", "ban", "panic:shared", borrowed=-1)
    event("ban.write", "ban", "panic:exclusive", borrowed=1, pair=(7, 8))
    for name in ("ban", "remove", "unicast"):
        event(name + ".kind", name, "location", wrong=True)
    for phase, fill in (("receive", True), ("expiry", False)):
        event(phase + ".clock", "tick", "panic:unwrap", no_module=True, fill=fill)
        event(phase + ".time", "tick", "panic:shared", clock_busy=True, fill=fill)
    event("expiry.queue", "tick", "panic:exclusive", busy=1, fill=False)
    for name in ("unicast", "broadcast"):
        event(name + ".queue", name, "panic:exclusive", busy=1)
    verify_keys(obs, expected)
    require(
        set(obs.values()) == {p for group in guest.references.values() for p in group},
        "unexercised reference",
    )
    for key in KEYS[:4]:
        require(obs[key] in guest.references["new"], ("new", key))
    for mode, now, queued in (
        (True, 620, False),
        (True, 621, True),
        (False, 621, False),
    ):
        log, site = guest.exercise("tick", single=mode, now=now, fill=False)
        changes = ["borrow:Q", "queued", "release:Q"] if queued else []
        require(
            site is None and log == ["accept", "tick", *changes], (mode, now, log, site)
        )
    log, site = guest.exercise("remove", busy=1)
    require(
        site
        and site[1:] == obs["unicast.queue"]
        and log == ["hash:fd", "hash:fd", "write:new", "panic:exclusive"],
        ("notify", log, site),
    )
    print(
        f"Linux constructor and callbacks: {len(obs)} operations, {len(set(obs.values()))} distinct locations"
    )
    return traces


def players(root, truth, baseline=PREVIOUS):
    for profile in PROFILES:
        ext = "dll" if profile == "win96" else "so"
        for version, expected in (("baseline", baseline), ("candidate", CURRENT)):
            path = root / profile / f"{version}.{ext}"
            verify_sites(machine(path, profile), expected)
            print(profile, version, len(set(expected.values())))
            if profile == "linux99":
                require(
                    linux(path, expected) == truth, (profile, version, "event paths")
                )


def main():
    ap = ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    group = ap.add_mutually_exclusive_group()
    group.add_argument("--players", type=Path)
    group.add_argument("--matched-pair", type=Path, help="require current sites in both builds")
    args = ap.parse_args()
    history()
    truth = linux(None, CURRENT)
    if args.players is not None:
        players(args.players, truth)
    if args.matched_pair is not None:
        players(args.matched_pair, truth, CURRENT)


if __name__ == "__main__":
    main()
