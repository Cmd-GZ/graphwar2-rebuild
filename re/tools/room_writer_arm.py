"""Exercise the ARM64 room publisher with controlled module and mutex states.

O is the module container. G/P/C/M/T are state, players, connection, mode
and turn. U/F/I are the inner turn, update flag and room information mutexes.
The guest constructs and looks up modules, copies strings, locks and serializes.
A failed check stops at the panic entry. No unwinding is modeled.
"""

import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
from types import SimpleNamespace
from collections import defaultdict
import gc
import unicorn as uc
from unicorn import arm64_const as X
from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM

from module_container_oracle import AndroidOracle, targets
from crossarch_emu import A64, MAGIC
from pending_state_history import check_platform, check_producer
from room_writer_sites import TARGET, compare
from room_exit_arm import AND, DIGEST

TABLE = Path(__file__).resolve().parents[1] / "fixtures/room_writer_arm.tsv"
MGR = "GPCMT"
NAMES = [
    "GraphwarGameStateManager",
    "GraphwarPlayerManager",
    "GraphwarServerConnectionHandler",
    "GraphwarModeManager",
    "GraphwarTurnManager",
]


def q(*a):
    return struct.pack("<" + "Q" * len(a), *a)


def p(pc):
    return f"0x{pc:x}"


class Engine(AndroidOracle):
    def __init__(self, k, path):
        A64.__init__(self, so=path)
        self.k = k
        if k == "a60":
            assert hashlib.sha256(self.data).hexdigest() == DIGEST
        else:
            check_producer("arm96", self.data)
            check_platform(SimpleNamespace(arm=True, win=False), "arm96", path)
        self.crate = "graphwarrust" if k == "a60" else "gw2_rebuild"
        self.names = defaultdict(set)
        self.spans = {}
        for row in subprocess.check_output(
            ["nm", "-SC", "--defined-only", path], text=True
        ).splitlines():
            cols = row.split(maxsplit=3)
            if len(cols) == 4 and cols[2] in ("t", "T"):
                addr = int(cols[0], 16)
                self.names[addr].add(cols[3])
                self.spans[addr] = int(cols[1], 16)
        self.entry = self.sym(
            "::GameServerData::subscribe_to_room_info_updates::{{closure}}"
        )
        self.new = self.sym("::GraphwarGameServer::new")
        self.g_turn = self.sym("::GraphwarTurnManager::get_turn_mode")
        self.blame = {
            s: self.sym(s)
            for s in (
                "core::cell::panic_already_mutably_borrowed",
                "core::option::unwrap_failed",
                "core::result::unwrap_failed",
            )
        }
        self.calls = [
            (i.address, int(i.op_str[1:], 16))
            for i in self.dec(self.entry)
            if i.mnemonic == "bl"
        ]
        self.mod_calls = [
            (a, t)
            for a, t in self.calls
            if self.isa(t, "::GraphwarModuleContainer::get_module")
        ]
        assert len(self.mod_calls) == 5 and len(set(t for _, t in self.mod_calls)) == 5
        self.table = self.module_container()
        self.adds = {}
        for addr, ns in self.names.items():
            if any(s.endswith("::GraphwarModuleContainer::add_module") for s in ns):
                cell = self.rc(0x1000)
                self.add_module(self.table, addr, cell)
                self.adds[cell] = addr
        assert len(self.adds) == 25
        self.cells = {}
        vts = {
            self.rq(b + 16): self.rq(b + 24) for b in self.buckets(self.table + 24, 32)
        }
        assert len(vts) == 25
        for label, name, (site, get) in zip(MGR, NAMES, self.mod_calls, strict=True):
            obj = self.invoke(get, self.table + 24)
            assert self.rq(obj) == 10
            vt = vts[obj]
            drop, size, align, tid = struct.unpack("<4Q", self.rd(vt, 32))
            assert self.isa(drop, "::" + name + ">") or self.isa(
                drop, "::" + name + ">>"
            ), (name, self.names[drop])
            assert self.isa(tid, "type_id")
            self.wq(obj, 9)
            self.cells[label] = obj
            add = self.adds[obj]
            if k == "a60":
                (row,) = [r for r in targets("arm64") if r[0] == name]
                assert (add, get) == row[2:4] and size == row[1] + 8
            assert size > 0 and align == 8 and site > 0
        self.full = self.rd(self.table + 24, 48)
        self.subtables = {}
        for key in MGR:
            registry = self.module_container()
            for label, cell in self.cells.items():
                if label == key:
                    continue
                self.invoke(self.adds[cell], registry + 24, cell)
                assert self.rq(cell) == 9
            assert self.rq(registry + 48) == 4
            self.subtables[key] = self.rd(registry + 24, 48)
        self.server = self.alloc(128)
        self.call(self.new, (1, 8341, 0), sret=self.server)
        self.f = self.rq(self.server + 80)
        self.i = self.rq(self.server + 72)
        assert (self.sizes[self.f], self.sizes[self.i]) == (24, 96)
        assert self.rd(self.f, 22) == q(1, 1) + bytes(6)
        assert self.rd(self.i, 21) == q(1, 1) + bytes(5)
        self.capture = self.alloc(24)
        self.wr(self.capture, q(self.table, self.f, self.i))
        self.wq(self.f, 2)
        self.wq(self.i, 2)
        self.event = self.alloc(96)
        self.turn = self.alloc(224)
        self.wr(self.turn, q(2, 1))
        self.wq(self.cells["T"] + 48, self.turn)

    def dec(self, pc):
        return Cs(CS_ARCH_ARM64, CS_MODE_ARM).disasm(self.rd(pc, self.spans[pc]), pc)

    def sym(self, s):
        (a,) = [a for a, ns in self.names.items() if any(t.endswith(s) for t in ns)]
        return a

    def isa(self, pc, s):
        return any(t.endswith(s) for t in self.names[pc])

    def serialize(self):
        name = self.sym("::GameInfo>::serialize")
        buf = self.alloc(32)
        self.wr(buf, q(4096, self.alloc(4096), 0, buf))
        assert self.invoke(name, self.i + 24, buf + 24) == 0
        cap, data, length = struct.unpack("<QQQ", self.rd(buf, 24))
        assert cap == 4096 and 0 < length < 4096
        return self.rd(data, length)

    def loc(self, addr):
        fn, n, r, c = struct.unpack("<QQII", self.rd(addr, 24))
        assert 0 < n < 256 and self.rd(fn, n) in (
            b"src/graphwar_game_server.rs",
            b"src/graphwar_turn_manager.rs",
        )
        return self.rd(fn, n).decode(), f"{r}:{c}"

    def r(self, k):
        return self.uc.reg_read(getattr(X, "UC_ARM64_REG_" + k))

    def args(self, n):
        return [self.r("X" + str(i)) for i in range(n)]

    def status(self):
        return "".join(
            str(self.rd(a + 16, 1)[0]) for a in (self.turn, self.f, self.i)
        ) + str(self.rd(self.f + 21, 1)[0])

    def borrows(self):
        return ",".join(
            str(self.rq(a + 16)) for a in (self.table, *self.cells.values())
        )

    def strong(self):
        return ",".join(str(self.rq(a)) for a in self.cells.values())

    def event_at(self, what, pc=None, n=None):
        if pc is None:
            pc = self.r("PC")
        self.log.append(
            (
                what,
                p(pc),
                self.borrows(),
                self.strong(),
                self.status(),
                n if n is not None else "-",
            )
        )

    def hook(self):
        def code(addr, label):
            self.uc.hook_add(
                uc.UC_HOOK_CODE, self.signal, begin=addr, end=addr, user_data=label
            )

        for label, (site, target) in zip(MGR, self.mod_calls):
            code(target, "get" + label)
            code(site + 4, "ret" + label)
        self.parse = self.sym("IpAddr as core::str::traits::FromStr>::from_str")
        for tag, pc in [
            ("turn", self.g_turn),
            ("parse", self.parse),
            ("alloc", self.sym("::__rust_alloc")),
            ("dealloc", self.sym("::__rust_dealloc")),
        ]:
            code(pc, tag)
        for site, dest in self.calls:
            if self.isa(dest, "String as core::clone::Clone>::clone"):
                code(dest, "clone")
        for name, ptr, sz in [
            ("O", self.table, 24),
            ("U", self.turn, 180),
            ("I", self.i, 96),
            ("F", self.f, 24),
            ("V", self.event, 96),
        ] + [(tag, ptr, 340) for tag, ptr in self.cells.items()]:
            self.uc.hook_add(
                uc.UC_HOOK_MEM_WRITE | uc.UC_HOOK_MEM_READ,
                self.memory,
                begin=ptr,
                end=ptr + sz - 1,
                user_data=(name, ptr),
            )

    def signal(self, u, pc, size, tag):
        if not self.monitor:
            return
        a, b, c = self.args(3)
        site = self.r("X30") - 4
        if tag.startswith("get"):
            label = tag[3]
            assert a == self.table + 24 and self.rq(self.table + 16) == 1 + self.ob
            assert self.rq(self.cells[label]) == 9
            self.event_at(tag, site)
        elif tag.startswith("ret"):
            label = tag[3]
            assert self.cells[label] == a or (
                not a and self.trial == "missing-" + label
            )
            self.event_at(tag, pc)
            if (
                self.trial.startswith("next-")
                and MGR.index(self.trial[-1]) == MGR.index(label) + 1
            ):
                # Artificially disturb an outstanding borrow to reach the cold check.
                self.wq(self.table + 16, 0)
                self.event_at("inject-table", pc)
        elif tag == "turn":
            assert a == self.cells["T"] + 24
            self.event_at(tag, site)
        elif tag == "parse":
            self.in_parse = True
            assert b == 3 and self.rd(a, b) == b"::1"
            self.event_at(tag, site)
            if self.trial == "bad":
                u.reg_write(X.UC_ARM64_REG_X0, self.bad)
        elif tag == "clone":
            assert a == self.cells["G"] + 24
            self.event_at(tag, site)
        elif tag == "alloc":
            assert (a, b) == (len(self.payload), 1)
            self.event_at(tag, site, a)
        elif tag == "dealloc":
            assert (a, b, c) == (self.optr, self.capacity, 1)
            self.event_at(tag, site, b)
        else:
            assert False, tag

    def _do_import(self, name):
        if not getattr(self, "monitor", False):
            return super()._do_import(name)
        a, b, c = self.args(3)
        site = self.r("X30") - 4
        if name == "malloc":
            assert a == len(self.payload) and self.newptr == 1
            self.event_at(name, site, a)
            self.newptr = super()._do_import(name)
            self.saw_alloc = True
            return self.newptr
        if name == "free":
            assert a == self.optr and self.rd(a, self.capacity) == self.old
            self.event_at(name, site, self.capacity)
            self.saw_free = True
        elif name == "memcpy" and self.in_parse:
            assert b not in (self.sptr, self.optr, self.newptr)
            self.event_at("parsecopy", site, c)
        elif name == "memcpy":
            assert (a, b, c) == (self.newptr, self.sptr, len(self.payload))
            self.event_at("copy", site, c)
            if self.trial == "late-G":
                # Forced check only. No claim that copying can disturb a real RefCell.
                self.wq(self.cells["G"] + 16, 0)
                self.event_at("inject-G", site)
        elif name == "memcmp":
            self.event_at("compare", site, c)
        else:
            raise RuntimeError(name)
        return super()._do_import(name)

    def memory(self, u, op, addr, n, v, owner):
        if not self.monitor:
            return
        t, ptr = owner
        off = addr - ptr
        if t == "V":
            raise RuntimeError("event access")
        if op == uc.UC_MEM_READ:
            if t in ("F", "I", "U") and off < 24:
                return
            if t in MGR and off < 24:
                return
            if t == "O":
                return
            self.event_at("read" + t + str(off), n=n)
        else:
            if t == "I" and off >= 24:
                self.stores.append((off - 24, n))
                self.event_at("write" + str(off - 24), n=n)
            elif t in "FIU":
                assert off == 16 or (t == "F" and off == 21), (t, off, n)
                self.event_at("dirty" if off == 21 else t + ("+" if v else "-"), n=n)
            elif t in MGR + "O":
                assert n == 8
                if off == 16:
                    self.event_at("borrow" + t, n=v)
                elif off == 0:
                    self.event_at("rc" + t, n=v)
                else:
                    raise RuntimeError(t, off, n)
            else:
                raise RuntimeError(t, off, n)

    def string(self, content, capacity):
        assert capacity >= len(content)
        if not capacity:
            return 1
        x = self.alloc(capacity)
        self.wr(x, content + b"!" * (capacity - len(content)))
        return x

    def case(self, case, trial, dirty=0):
        self.trial = trial
        self.in_parse = False
        self.log = []
        self.stores = []
        self.saw_alloc = self.saw_free = False
        self.newptr = 1
        label, self.payload, cap, old, self.capacity, attrs = case
        state, count, port, clock, axis, fun, turn, locked = attrs
        self.sptr = self.string(self.payload, cap)
        self.optr = self.string(old, self.capacity)
        self.old = self.rd(self.optr, self.capacity) if self.capacity else b""
        self.bad = self.string(b"bad", 3)
        self.ob = 7 if trial == "shared" else 0
        self.wr(self.table, q(8, 1, self.ob))
        self.wr(
            self.f + 16,
            struct.pack("<IBB", 0, "F" in trial and trial in ("F", "FI"), dirty),
        )
        self.wr(
            self.i + 16, struct.pack("<IB", 0, "I" in trial and trial in ("I", "FI"))
        )
        self.wr(self.i + 24, q(self.capacity, self.optr, len(old)) + b"\xba" * 48)
        self.wr(self.turn + 16, struct.pack("<IB", 0, trial == "turn"))
        self.wr(self.turn + 112, bytes([turn]))
        ptr = self.cells
        for a in ptr.values():
            self.wr(a, q(9, 1, self.ob))
        self.wr(ptr["G"] + 24, q(cap, self.sptr, len(self.payload)))
        self.wr(ptr["G"] + 310, bytes([locked]))
        self.wr(ptr["G"] + 312, bytes([state]))
        self.wq(ptr["P"] + 72, count)
        self.wr(ptr["C"] + 148, struct.pack("<H", port))
        self.wr(ptr["M"] + 48, bytes([clock, axis, fun]))
        if trial.startswith(("busy-", "sat-")):
            self.wq(
                (self.table if trial[-1] == "O" else self.cells[trial[-1]]) + 16,
                (1 << (64 if trial.startswith("busy") else 63)) - 1,
            )
        # Swap in one valid registry assembled without the requested manager.
        if trial.startswith("missing-"):
            self.wr(self.table + 24, self.subtables[trial[-1]])
        else:
            self.wr(self.table + 24, self.full)
        stop = None
        if trial.startswith(("next-", "busy-", "late-", "sat-")):
            stop = "core::cell::panic_already_mutably_borrowed"
        elif trial.startswith("missing-"):
            stop = "core::option::unwrap_failed"
        elif trial in ("F", "I", "FI", "turn", "bad"):
            stop = "core::result::unwrap_failed"
        self.before = self.rd(self.i + 24, 72)
        self.monitor = True
        try:
            self.call(
                self.entry,
                (self.capture, self.event),
                max_steps=100000,
                stop_at=self.blame.get(stop),
            )
        finally:
            self.monitor = False
        self.filename = "-"
        self.location_ptr = "-"
        self.location = "-"
        self.called_at = "-"
        if stop:
            assert self.r("PC") == self.blame[stop]
            self.called_at = p(self.r("X30") - 4)
            x = self.r("X4" if "result" in stop else "X0")
            self.filename, self.location = self.loc(x)
            self.location_ptr = p(x)
            self.event_at(stop, self.r("X30") - 4)
        else:
            assert self.r("PC") == MAGIC
        self.after = self.rd(self.i + 24, 72)
        return self.log


CASES = [
    ("plain", b"local", 23, b"prior", 19, (1, 3, 8341, 1, 3, 0, 1, 0)),
    ("empty", b"", 0, b"", 0, (7, 0, 0, 0, 0, 0, 0, 1)),
    ("reserved", b"", 39, b"", 9, (3, 0x100000007, 65535, 5, 2, 1, 1, 1)),
    ("utf8", "房间\0名".encode(), 32, b"x", 1, (6, 17, 9001, 2, 1, 1, 0, 0)),
    ("long", b"R" * 137, 137, b"", 0, (5, 0xFFFFFFFF, 1, 3, 2, 1, 1, 1)),
]


FAILURES = ("turn", "bad", "F", "I", "FI")
SPECIALS = (
    ["busy-O", "sat-O"]
    + [f"{kind}-{k}" for kind in ("busy", "sat", "missing") for k in MGR]
    + ["late-G"]
    + ["next-" + k for k in MGR[1:]]
)
LOC_KEYS = (
    "busy-O",
    "missing-G",
    "busy-G",
    "late-G",
    "next-P",
    "missing-P",
    "busy-P",
    "next-C",
    "missing-C",
    "busy-C",
    "next-M",
    "missing-M",
    "busy-M",
    "next-T",
    "missing-T",
    "busy-T",
    "F",
    "I",
    "bad",
    "turn",
)
ORIG_LOCS = dict(
    zip(LOC_KEYS, [f"{r}:{c}" for r, c in (*TARGET, (172, 26))], strict=True)
)


def redundant(entry):
    tag, _, borrows, _, _, n = entry
    return tag == "borrowG" and int(borrows.split(",")[1]) == n


def check(e, case, trial, dirty):
    label, payload, cap, old, oldcap, attrs = case
    state, count, port, clock, axis, fun, turn, locked = attrs
    tags = [row[0] for row in e.log]
    initial = str(dirty)
    indices = [i for i, t in enumerate(tags) if t.startswith("get")]
    getters = "".join(tags[i][-1] for i in indices)
    key = trial.replace("sat-", "busy-")
    if key == "FI":
        key = "F"
    if key in LOC_KEYS:
        assert (
            e.filename
            == "src/graphwar_"
            + ("turn_manager" if trial == "turn" else "game_server")
            + ".rs"
        )
        if e.k == "a60":
            assert e.location == ORIG_LOCS[key], (key, e.location)
    else:
        assert e.location == "-"
    initial_borrow = [e.ob] * 6
    if trial.startswith(("busy-", "sat-")):
        initial_borrow[("O" + MGR).index(trial[-1])] = (
            1 << (64 if trial.startswith("busy-") else 63)
        ) - 1
    complete = trial in ("ok", "shared")
    if complete or trial in FAILURES:
        assert getters == MGR
        obtains = MGR
    elif trial.startswith("next-"):
        obtains = getters
        assert getters == MGR[: MGR.index(trial[-1])]
    elif trial.endswith("-O"):
        obtains = ""
        assert getters == ""
    elif trial.startswith("missing-"):
        obtains = MGR[: MGR.index(trial[-1])]
        assert getters == obtains + trial[-1]
    else:
        obtains = getters
        assert getters == MGR[: MGR.index(trial[-1]) + 1]
    assert [x[-1] for x in tags if x.startswith("ret")] == list(getters)
    changes = [(t[-1], n) for t, _, _, _, _, n in e.log if t.startswith("rc")]
    assert changes == [(t, 10) for t in obtains] + (
        [(t, 9) for t in MGR[::-1]] if complete else []
    )
    assert [e.rq(e.cells[t]) for t in MGR] == [
        9 + int(t in obtains and not complete) for t in MGR
    ]
    assert e.rq(e.f) == e.rq(e.i) == 2
    # Check that nobody uses the spare bytes or reads the caller's event.
    assert (
        e.rd(e.sptr, cap) == payload + b"!" * (cap - len(payload))
        if cap
        else e.sptr == 1
    )
    copy = bool(payload) and "G" in obtains and trial not in ("busy-G", "sat-G")
    if copy:
        assert e.saw_alloc and e.newptr not in (e.sptr, e.optr, 1)
        assert (
            e.sizes[e.newptr] == len(payload)
            and e.rd(e.newptr, len(payload)) == payload
        )
        during_copy = initial_borrow.copy()
        if trial == "next-P":
            during_copy[0] = (1 << 64) - 1
        for tag in ("malloc", "copy"):
            assert tags.count(tag) == 1
            _, _, borrows, refs, locks, _ = e.log[tags.index(tag)]
            assert borrows == ",".join(
                str(during_copy[i] + int(i == 1)) for i in range(6)
            )
            assert refs == "10,9,9,9,9" and locks == "000" + initial
    else:
        assert (
            "copy" not in tags
            and "malloc" not in tags
            and not e.saw_alloc
            and e.newptr == 1
        )
    writes = complete or trial == "bad"
    assert e.saw_free == (writes and bool(oldcap))
    for t, _, borrow, refs, locks, n in e.log:
        if t in ("turn", "U+", "U-", "readU112"):
            assert borrow == ",".join(str(e.ob + int(i == 5)) for i in range(6))
        if t.startswith("get"):
            assert borrow == ",".join(
                str(initial_borrow[i] + int(i == 0)) for i in range(6)
            )
        if t.startswith("borrow"):
            assert t in ("borrowO", "borrowG", "borrowT")
        if t == "F+":
            assert locks == "000" + initial
        if t == "dirty":
            assert locks == "010" + initial
        if t == "I+":
            assert locks == "0101"
        if t == "F-":
            assert locks == "0101"
        if t.startswith("write") or t in ("dealloc", "free", "parse", "I-"):
            assert locks == "0111" and refs == "10,10,10,10,10"
            assert borrow == ",".join([str(e.ob)] * 6)
    locks = [t for t in tags if t in ("U+", "U-", "F+", "dirty", "I+", "I-", "F-")]
    phases = ["U+", "U-", "F+", "dirty", "I+", "I-", "F-"]
    nlocks = (
        7 if complete else {"turn": 1, "F": 3, "FI": 3, "bad": 5, "I": 5}.get(trial, 0)
    )
    assert locks == phases[:nlocks]
    status = (
        "0001"
        if complete
        else {
            "turn": "100" + initial,
            "F": "010" + initial,
            "FI": "010" + initial,
            "bad": "0111",
            "I": "0111",
        }.get(trial, "000" + initial)
    )
    assert e.status() == status
    if complete or trial in FAILURES:
        assert e.rq(e.table + 16) == e.ob
        for typ, ptr in e.cells.items():
            assert e.rq(ptr + 16) == e.ob + int(typ == "T" and trial == "turn")
        assert [n for t, _, _, _, _, n in e.log if t == "borrowO"] == [
            e.ob + 1,
            e.ob,
        ] * 5
        for typ in "GT":
            expected = (
                [e.ob + 1] if typ == "T" and trial == "turn" else [e.ob + 1, e.ob]
            )
            assert [
                item[5]
                for item in e.log
                if item[0] == "borrow" + typ and not redundant(item)
            ] == expected
    # Keep every write in the raw trace. Compare count transitions separately.
    projection = e.after[:8] + e.after[16:54] + e.after[56:66]
    assert len(projection) == 56
    expected = bytearray(e.before)
    raw = b""
    changed = set()
    if writes:
        if oldcap:
            assert (
                tags.index("I+")
                < tags.index("free")
                < next(i for i, t in enumerate(tags) if t.startswith("write"))
            )
        changed = set(range(24)) | set(range(56, 60)) | {65}
        before_parse = {
            a + j
            for t, _, _, _, _, n in e.log[: tags.index("parse")]
            if t.startswith("write")
            for a in (int(t[5:]),)
            for j in range(n)
        }
        assert before_parse == changed
        expected[:24] = q(len(payload), e.newptr, len(payload))
        expected[56:60] = struct.pack("<I", count & 0xFFFFFFFF)
        expected[65] = state
    if complete:
        changed = set(range(54)) | set(range(56, 66))
        expected[24:54] = (
            bytes([1, 0])
            + bytes(2)
            + bytes(15)
            + bytes([1])
            + bytes(8)
            + struct.pack("<H", port)
        )
        expected[60:65] = bytes([fun, turn, locked, axis, clock])
        assert tags.index("F-") < tags.index("rcT", tags.index("F-"))
        raw = e.serialize()
        decoded = json.loads(raw)
        assert decoded["room_name"] == payload.decode()
        assert decoded["address"] == f"[::1]:{port}"
        assert decoded["current_player_count"] == (count & 0xFFFFFFFF)
        assert decoded["locked"] == bool(locked)
        assert len(decoded) == 9
    assert e.after == expected, (trial, e.after.hex(), expected.hex())
    assert {a + j for a, n in e.stores for j in range(n)} == changed
    semantic = [
        (t, borrows, refs, locks, n)
        for t, pc, borrows, refs, locks, n in e.log
        if not redundant((t, pc, borrows, refs, locks, n))
        and not t.startswith(("read", "write", "core::"))
        and t not in ("alloc", "dealloc", "clone", "parsecopy", "compare")
    ]
    return projection, raw, semantic


# Pin the old coordinates only for the separately built parent control.
OLD = "552:22 554:22 555:53 557:49 559:46 559:93 560:59 563:22 565:22 566:45 568:44 568:89 569:46 573:44 573:81 574:46 577:48 580:49 585:76".split()
CONTROLS = ("baseline", "clone", "slice", "time_first")
HEADER = (
    "case dirty trial file location projection_sha256 json_bytes json_sha256".replace(
        " ", "\t"
    )
)


def trials():
    for case in CASES:
        for dirty in (0, 1):
            extra = SPECIALS if case == CASES[0] and not dirty else ()
            for trial in ("ok", "shared", *FAILURES, *extra):
                yield case, dirty, trial


def check_profile(mode, physical, repeated):
    # Summarize the raw operations separately from the state comparison.
    original = mode == "a60"
    clone = mode in ("clone", "baseline")
    reads = (48, 49, 50) if mode in ("baseline", "time_first") else (49, 50, 48)
    writes = (
        (56, 0, 8, 16, 65)
        if original
        else ((65, 16, 0, 8, 56) if clone else (65, 0, 8, 16, 56))
    )
    wanted = (int(clone), reads, writes)
    if physical != [wanted] * 20:
        raise ValueError(
            ("clone, mode reads, pre-parse stores", mode, set(physical), wanted)
        )
    if repeated != (0 if original or clone else 86):
        raise ValueError(("redundant state borrow stores", mode, repeated))
    return wanted


def digest(data):
    return hashlib.sha256(data).hexdigest()


def run(mode, path, reference=None, strict=False, trace=False):
    e = Engine(mode, path)
    e.hook()
    values = {}
    rows = [HEADER]
    sites = {}
    physical = []
    repeats = 0
    for case, dirty, trial in trials():
        key = case[0], dirty, trial
        e.case(case, trial, dirty)
        val = check(e, case, trial, dirty)
        projection, raw, semantic = val
        assert key not in values
        values[key] = val
        if trace and key == ("plain", 0, "ok"):
            for row in e.log:
                print(mode, *row)
        if reference is not None:
            for name, x, y in zip(
                ("projected bytes", "guest JSON", "effective transitions"),
                val,
                reference[key],
                strict=True,
            ):
                assert x == y, (mode, key, name)
        label = "F" if trial == "FI" else trial.replace("sat-", "busy-")
        if label in LOC_KEYS:
            assert sites.setdefault(label, e.location) == e.location
        repeats += sum(map(redundant, e.log))
        if raw:
            physical.append(
                (
                    sum(t == "clone" for t, *_ in e.log),
                    tuple(int(t[5:]) for t, *_ in e.log if t.startswith("readM")),
                    tuple(
                        int(t[5:])
                        for t, *_ in e.log
                        if t.startswith("write") and int(t[5:]) in (0, 8, 16, 56, 65)
                    ),
                )
            )
        rows.append(
            "\t".join(
                map(
                    str,
                    (
                        *key,
                        e.filename,
                        e.location,
                        digest(projection),
                        len(raw),
                        digest(raw) if raw else "-",
                    ),
                )
            )
        )
    assert len(values) == 92 and sum(len(x[1]) for x in values.values()) == 4976
    assert sites.keys() == ORIG_LOCS.keys()
    profile = check_profile(mode, physical, repeats)
    print(
        mode,
        p(e.entry),
        e.spans[e.entry],
        "cases",
        len(values),
        "normal",
        len(physical),
        "profile",
        profile,
        "repeated stores",
        repeats,
        "turn",
        sites["turn"],
        flush=True,
    )
    coordinates = [sites[k] for k in LOC_KEYS[:-1]]
    if mode == "baseline":
        assert coordinates == OLD, (mode, coordinates)
    else:
        observed = [tuple(map(int, v.split(":"))) for v in coordinates]
        n = compare(observed, generic=mode != "a60" and not strict)
        print(mode, "publisher locations", f"{n}/19", *coordinates)
    if strict:
        assert sites == ORIG_LOCS
    return values, "\n".join(rows) + "\n"


def main():
    if not __debug__:
        raise SystemExit("run without -O")
    p = argparse.ArgumentParser(description=__doc__)
    op = p.add_mutually_exclusive_group(required=True)
    op.add_argument("--check", action="store_true")
    op.add_argument("--write", action="store_true")
    target = p.add_mutually_exclusive_group()
    target.add_argument(
        "--player", type=Path, help="candidate ARM64 player (rustc 1.96)"
    )
    target.add_argument(
        "--players", type=Path, help="directory with candidate and four control builds"
    )
    p.add_argument(
        "--strict", action="store_true", help="also require identical panic locations"
    )
    p.add_argument(
        "--trace",
        action="store_true",
        help="show the full first trace including idempotent writes",
    )
    a = p.parse_args()
    if a.write and (a.player or a.players):
        p.error("--write only accepts the original")
    ref, table = run("a60", AND, trace=a.trace)
    if a.write:
        TABLE.write_bytes(table.encode())
    elif TABLE.read_bytes() != table.encode():
        raise SystemExit(f"mismatch: {TABLE}")
    for mode in (
        ("candidate", *CONTROLS) if a.players else ("candidate",) if a.player else ()
    ):
        gc.collect()
        run(mode, a.player or a.players / (mode + ".so"), ref, a.strict, a.trace)


if __name__ == "__main__":
    main()
