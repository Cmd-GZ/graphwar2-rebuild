"""Match the client constructor, worker and tick against release source locations.

The history pass reads all 41 images. The Linux pass runs local guest code
up to a source-location load or a normal return. Thread results, subscriptions,
module lookup and socket operations are supplied in memory.
"""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
import gc
from itertools import chain
from pathlib import Path
import re
from struct import pack, unpack_from

from unicorn import UC_HOOK_CODE
from addr_probe import Ctx
from client_connection_oracle import JOIN
from connection_callback_lifetime import ORIGINAL
from desktop_history_vm import images, source_locations, source_references
from effect_replacement_history import AND, PROFILES, machine
from itch_reference import require
from player_machine import AX, CX, DI, DX, R8, SI, SP, Machine
from room_lookup_oracle import socket
from server_accept_sites import LinuxElf, decode
from server_connection_oracle import AGAIN
from setup_guard_paths import direct

MODULE = "graphwar_client_connection_handler"
FILE = f"src/{MODULE}.rs".encode()
MASK = (1 << 64) - 1
ROLES = {
    "new": ("subscribe",),
    "connect": ("start",),
    "worker": ("nonblocking", "stream", "connected", "failed"),
    "disconnect": ("tell", "close", "reset"),
    "get_connection_state": ("state",),
    "tick": ("queue", "manager", "borrow", "join", "join"),
    "handle_connected_to_server": ("kind",),
    "forward_event": ("forward",),
}
KEYS = tuple(dict.fromkeys(chain.from_iterable(ROLES.values())))
ENTRY = dict(
    zip(
        ROLES,
        (
            0x4599F0,
            0x45A340,
            0x438880,
            0x4592D0,
            0x459840,
            0x459F20,
            0x459950,
            0x459690,
        ),
        strict=True,
    )
)
LEAS = {
    "subscribe": 0x459E89,
    "start": 0x45A49F,
    "nonblocking": 0x438AE2,
    "stream": 0x438B3C,
    "connected": 0x438B9A,
    "failed": 0x438AB6,
    "tell": 0x45959E,
    "close": 0x4594CC,
    "reset": 0x459538,
    "state": 0x4598E3,
    "queue": 0x45A216,
    "manager": 0x45A223,
    "borrow": 0x45A230,
    "join.connected": 0x45A257,
    "join.failed": 0x45A288,
    "kind": 0x459974,
    "forward": 0x4597BD,
}


def positions(text):
    return dict(
        zip(KEYS, (tuple(map(int, s.split(":"))) for s in text.split()), strict=True)
    )


CURRENT = positions("""
65:28 124:39 135:61 136:40 137:46 140:46 150:71 156:33
157:39 161:39 190:34 198:119 199:31 206:32 249:18 255:67""")
# The player before the connection state check and read loop were separated.
BASE = positions("""
180:14 213:28 221:50 222:36 223:35 226:35 235:54 239:29
240:28 245:28 257:26 267:26 268:29 331:27 296:13 303:44""")


def check_groups(expected, hits):
    require(len(set(expected.values())) == len(KEYS) == 16, "overlapping locations")
    require(len(hits) == len(ROLES), "missing or extra function")
    owners = {}
    for role, keys in ROLES.items():
        want = Counter(expected[k] for k in keys)
        candidates = [p for p, points in hits.items() if Counter(points) == want]
        require(
            len(candidates) == 1 and candidates[0] is not None, (role, want, candidates)
        )
        owners[role] = candidates[0]
    require(len(set(owners.values())) == len(ROLES), "ambiguous owners")
    return owners


def sites(img, expected):
    found = source_locations(img, {FILE: 0})[0]
    require(
        found.keys() == set(expected.values()),
        (img.tag, img.arch, "file locations", sorted(found)),
    )
    return found


def history():
    seen = set()
    count = Counter()
    for img in chain(images(), [machine(AND)]):
        key = img.tag, img.arch
        require(key not in seen, key)
        seen.add(key)
        sites(img, CURRENT)
        if img.tag.startswith("l"):
            owners = check_groups(CURRENT, source_references(img.tag, FILE)[0])
            if img.tag == "l60":
                require(owners == ENTRY, owners)
            count["linux"] += 1
        count["early" if img.early else "late"] += 1
        del img
        gc.collect()
    require(count == {"linux": 11, "early": 16, "late": 25}, count)
    print("41 images, 16 source locations each, 11 Linux releases with 8 groups")


class Elf(Ctx):
    rip_target = LinuxElf.rip_target

    def body(self, entry):
        lo, hi = self.fde_extent(entry)
        require(lo == entry, ("function start", entry))
        return decode(self.read(lo, hi - lo), lo)

    def locations(self, expected):
        loc = {
            p: unpack_from("<II", self.read(p + 16, 8))
            for p, t in self.rel.items()
            if self.read(t, len(FILE)) == FILE
            and self.read(p + 8, 8) == pack("<Q", len(FILE))
        }
        require(
            Counter(loc.values()) == Counter(expected.values()), "Linux file locations"
        )
        sec = self.elf.sec(".text")
        code = self.read(sec["addr"], sec["size"])
        refs = defaultdict(dict)
        for match in re.finditer(
            rb"[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]", code
        ):
            pc = sec["addr"] + match.start()
            dest = pc + 7 + unpack_from("<i", code, match.end())[0]
            if dest in loc:
                start = self.owner(pc)
                require(
                    start
                    and any(
                        i.address == pc
                        and i.mnemonic == "lea"
                        and self.rip_target(i) == dest
                        for i in self.body(start)
                    ),
                    ("location instruction", hex(pc)),
                )
                refs[start][pc] = loc[dest]
        owners = check_groups(expected, {p: r.values() for p, r in refs.items()})
        return owners, {p: value for r in refs.values() for p, value in r.items()}


def callbacks():
    table = Path(__file__).resolve().parents[1] / "fixtures/manager_callbacks.tsv"
    with table.open(encoding="utf-8") as f:
        rows = [r for r in csv.DictReader(f, delimiter="\t") if r["module"] == MODULE]
    names = [r["consumer"].split(",") for r in rows]
    require([len(g) for g in names] == [1, 1, 24], "client callbacks")
    return [
        (name, int(r["linux_body"], 16))
        for r, group in zip(rows, names, strict=True)
        for name in group
    ]


class Reached(Exception):
    pass


def check_callbacks(rows, reference):
    pinned = callbacks()
    require([k for k, _ in rows] == [k for k, _ in pinned], "subscription order")
    first, tick, forward, *rest = (p for _, p in rows)
    require(
        first
        and tick
        and forward
        and len({first, tick, forward}) == 3
        and set(rest) == {forward},
        "callback sharing",
    )
    if reference:
        require(rows == pinned, "callback targets")


class Probe(Machine):
    def __init__(self, path, expected, *, profile=None):
        self.original = path == ORIGINAL
        super().__init__(path, reference=self.original)
        elf = Elf(path)
        self.expected = expected
        self.entries, self.pcs = elf.locations(expected)
        self.seen = set()
        if self.original:
            require(
                elf.rel[0x9BAC98] == 0x3C2530
                and (0x3C30C1, 0x3C2530) in direct(elf.body(0x3C2BC0), elf),
                "GOT control",
            )
            require(self.entries == ENTRY, "release entries")
            subscribe = self.rq(0x9BAC88)
        else:
            for name, entry in self.entries.items():
                if name != "worker":
                    targets = tuple(
                        "::GraphwarClientConnectionHandler" + s + "::" + name
                        for s in ("<S>", "<std::net::tcp::TcpStream>>")
                    )
                    if profile:
                        targets = targets[0 if profile == "linux96" else 1]
                    require(self.pick(targets) == entry, (name, hex(entry)))
            subscribe = self.pick(
                (
                    "::GraphwarEventHandler::subscribe_to_event",
                    "::GraphwarEventHandler>::subscribe_to_event",
                )
            )
        code = elf.body(self.entries["tick"])
        edges = list(direct(code, elf))
        getter, join, factory, enqueue, again, lookup = [p for _, p in edges[:6]]
        require(
            getter == self.entries["get_connection_state"]
            and join == again
            and len({getter, join, factory, enqueue, lookup}) == 5,
            "tick callees",
        )
        self.ret_pc = {
            state: next(i.address + i.size for i in code if i.address == edges[j][0])
            for state, j in ((2, 1), (3, 4))
        }
        if self.original:
            require(
                (join, factory, enqueue, lookup)
                == (0x43AA80, 0x504430, 0x3D3530, 0x46C7C0),
                "release tick",
            )
            require(self.ret_pc == {2: 0x459F83, 3: 0x459FF3}, "release joins")
        connect, _, nonblock, *_ = [
            p for _, p in direct(elf.body(self.entries["worker"]), elf)
        ]
        if self.original:
            require(
                (connect, nonblock) == (self.rq(0x9BAFD0), self.rq(0x9BAFD8)),
                "release worker",
            )
        after = next(
            i.address + i.size
            for i in elf.body(self.entries["new"])
            if i.mnemonic == "call"
        )
        for target, hook in (
            (subscribe, self.subscribe),
            (join, self.join),
            (lookup, self.lookup),
            (connect, self.connect),
            (nonblock, self.nonblock),
        ):
            self.hooks[target] = hook
            self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=target, end=target)
        self.uc.hook_add(UC_HOOK_CODE, self.after_new, begin=after, end=after)
        self.uc.hook_add(UC_HOOK_CODE, self.at_factory, begin=factory, end=factory)
        for pc in self.pcs:
            self.uc.hook_add(UC_HOOK_CODE, self.hit, begin=pc, end=pc)
        self.uc.ctl_flush_tb()
        self.base = self.alloc(112)
        self.state = self.alloc(32)
        self.stream = self.alloc(32)
        self.event = self.alloc(72)
        self.worker = self.alloc(48)
        self.manager = self.alloc(320)
        self.addr = self.alloc(32)
        self.wr(self.addr, socket("::1", 1234))
        self.handler = self.alloc(128)
        self.queue = self.alloc(96)
        self.modules = self.alloc(80)

    def hit(self, u, pc, n, _):
        self.stopped = pc
        raise Reached

    def run_case(self, key, role, *args):
        self.stopped = None
        try:
            value = self.invoke(self.entries[role], *args)
        except Reached:
            pc = self.stopped
            if key == "factory":
                require(pc == "factory", "request factory")
                return
            require(
                key
                and pc in self.pcs
                and self.pcs[pc] == self.expected[key.split(".")[0]],
                (key, pc),
            )
            require(not self.original or LEAS[key] == pc, (key, hex(pc)))
            self.seen.add(pc)
            return
        require(key is None, ("unexpected normal return", key))
        return value

    def after_new(self, u, pc, n, _):
        self.rc = u.reg_read(AX)
        require(self.rd(self.rc, 24) == pack("<QQQ", 1, 2, 0), "initial handler")
        require(
            self.rq(self.rc + 64) == self.rc
            and self.rq(self.rc + 80) == self.queue
            and self.rq(self.rc + 88) == self.modules,
            "owner slots",
        )
        require(self.rd(self.rc + 32, 32) == self.rd(self.addr, 32), "address")
        self.wr(self.rc + 16, pack("<Q", self.loan))

    def subscribe(self, u):
        require(
            u.reg_read(DI) == self.handler and self.rq(u.reg_read(CX)) == self.rc,
            "callback receiver",
        )
        require(
            self.rq(self.rc + 16) == MASK
            and self.rq(self.rc + 8) == 3 + len(self.regs),
            "handler borrow and weak count",
        )
        name = self.rd(u.reg_read(SI), u.reg_read(DX)).decode()
        self.regs.append((name, self.rq(u.reg_read(R8) + 32)))
        return 0

    def constructor(self, loan):
        self.loan = loan
        self.regs = []
        result = self.run_case(
            "subscribe" if loan else None,
            "new",
            self.handler,
            self.queue,
            self.modules,
            self.addr,
        )
        if loan:
            require(
                not self.regs and self.rq(self.rc + 16) == loan,
                "must stop before subscription",
            )
        else:
            check_callbacks(self.regs, self.original)
            require(
                result == self.rc
                and self.rq(self.rc + 16) == 0
                and self.rq(self.rc + 8) == 28,
                "constructor result",
            )

    def join(self, u):
        require(
            self.rd(u.reg_read(DI), 24) == JOIN
            and self.rq(u.reg_read(SP)) == self.ret_pc[self.status],
            "join arguments",
        )
        require(
            self.rq(self.base + 80) == 0 and self.rd(self.base + 104, 1) == b"\1",
            "join latch and take",
        )
        self.calls.append("join")
        return int(self.mode in ("join.connected", "join.failed"))

    def lookup(self, u):
        require(u.reg_read(DI) == self.base + 64, "module lookup")
        self.calls.append("lookup")
        return 0 if self.mode == "manager" else self.manager

    def at_factory(self, u, pc, n, _):
        require(self.rq(self.queue + 16) == MASK, "request without queue borrow")
        self.calls.append("factory")
        self.stopped = "factory"
        raise Reached

    def tick(self, state, mode, latched=False):
        self.status = state
        self.mode = mode
        self.calls = []
        self.wr(self.base, bytes(112))
        self.wr(self.base + 48, pack("<4Q", self.stream, self.queue, 0, self.state))
        self.wr(self.base + 80, JOIN + bytes([latched]))
        self.wr(self.state, pack("<QQIBB10x", 1, 1, 0, 0, state))
        self.wr(self.stream, pack("<QQIIQ", 1, 1, 0, 0, 0xFFFFFFFF))
        self.wr(self.queue, pack("<QQQ72x", 2, 1, int(mode != "factory")))
        self.wr(self.manager, pack("<QQQ296x", 2, 1, 1))
        self.run_case(mode, "tick", self.base)
        if mode is None:
            require(
                not self.calls
                and self.rd(self.base + 80, 25) == JOIN + bytes([latched]),
                "premature join",
            )
        else:
            expected = ["join"]
            if mode in ("manager", "borrow"):
                expected.append("lookup")
            if mode == "factory":
                expected.append("factory")
            require(self.calls == expected, (mode, self.calls))

    def connect(self, u):
        require(
            (u.reg_read(SI), u.reg_read(DX), u.reg_read(CX)) == (self.worker, 30, 0),
            "timeout",
        )
        target = u.reg_read(DI)
        self.wr(
            target,
            pack("<QQ", 1, AGAIN) if self.mode == "failed" else pack("<IIQ", 0, 42, 0),
        )
        self.calls.append("connect")
        return target

    def nonblock(self, u):
        require((self.u32(u.reg_read(DI)), u.reg_read(SI)) == (42, 1), "nonblocking")
        self.calls.append("nonblocking")
        return AGAIN if self.mode == "nonblocking" else 0

    def other(self, role, key):
        self.mode = key
        self.calls = []
        self.wr(self.event, pack("<Q64x", (1 << 63) + 1))
        self.wr(self.worker, pack("<32xQQ", self.stream, self.state))
        self.wr(
            self.base,
            pack("<II40xQ16xQ32x", int(key == "tell"), 91, self.stream, self.state),
        )
        state_error = key in ("start", "connected", "failed", "reset", "state")
        stream_error = key in ("stream", "tell", "close", "forward")
        self.wr(self.state, pack("<QQIBB10x", 2, 1, 0, int(state_error), 0))
        self.wr(self.stream, pack("<QQIB3xI4x", 2, 1, 0, int(stream_error), 0xFFFFFFFF))
        self.run_case(
            key, role, self.worker if role == "worker" else self.base, self.event
        )
        expected = ["connect"] if role == "worker" else []
        if role == "worker" and key != "failed":
            expected.append("nonblocking")
        require(self.calls == expected, (key, self.calls))
        if key == "connected":
            require(
                self.u32(self.stream + 24) == 42 and self.u32(self.stream + 16) == 0,
                "stream publication",
            )

    def check(self):
        for loan in (1, MASK, 0):
            self.constructor(loan)
        for state in range(4):
            self.tick(state, None, latched=state >= 2)
        for state, keys in [
            (2, ("join.connected", "queue", "factory")),
            (3, ("join.failed", "manager", "borrow")),
        ]:
            for key in keys:
                self.tick(state, key)
        for role, keys in ROLES.items():
            if role not in ("new", "tick"):
                for key in keys:
                    self.other(role, key)
        require(self.seen == self.pcs.keys(), "missing site")
        print("8 groups, 17 distinct uses, 26 subscriptions and tick controls")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument(
        "--players", type=Path, help="Directory of all six matched player pairs"
    )
    args = parser.parse_args()
    history()
    Probe(ORIGINAL, CURRENT).check()
    if not args.players:
        print("No player builds requested")
        return
    for profile in (*PROFILES, "linux96v0"):
        for kind, expected in (("baseline", BASE), ("candidate", CURRENT)):
            ext = "dll" if profile == "win96" else "so"
            path = args.players / profile / f"{kind}.{ext}"
            sites(machine(path, profile.removesuffix("v0")), expected)
            if profile.startswith("linux"):
                Probe(path, expected, profile=profile).check()
            gc.collect()
            print(profile, kind, "16 locations")
    print("Six matched player pairs, including three Linux execution pairs")


if __name__ == "__main__":
    main()
