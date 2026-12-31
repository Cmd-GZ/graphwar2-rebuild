"""Run the Windows publisher with controlled module getters and mutex states.

Addresses in the table are RVAs. The callback performs all field loads, name
copy, turn query, locking and publication. Halt before panic, without unwinding.
"""

from pathlib import Path
from struct import pack, unpack, iter_unpack
from hashlib import sha256
import gc
import csv
import io
import argparse
import capstone as cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ
from unicorn import x86_const as X

from desktop_history import releases, release_path, RUST
from windows_machine import WindowsMachine
from windows_pe_check import load_dll

from pending_state_history import check_platform, check_producer
from types import SimpleNamespace

TABLE = Path(__file__).resolve().parents[1] / "fixtures/room_writer_win.tsv"
FILENAME = b"src/graphwar_game_server.rs"
LOCK_FILE = b"src/graphwar_turn_manager.rs"
METHOD = "20graphwar_game_server14GameServerData30subscribe_to_room_info_updates28_"
NEW = "20graphwar_game_server18GraphwarGameServer3new17h"
MASK = (1 << 64) - 1
ROLES = ("game", "players", "connection", "modes", "turn")
PROBES = [
    ("table.game", 264, 46),
    ("missing.game", 264, 96),
    ("busy.game", 265, 49),
    ("locked", 267, 45),
    ("table.players", 269, 42),
    ("missing.players", 269, 89),
    ("busy.players", 270, 55),
    ("table.connection", 272, 53),
    ("missing.connection", 272, 110),
    ("busy.connection", 273, 57),
    ("table.modes", 275, 40),
    ("missing.modes", 275, 85),
    ("busy.modes", 276, 42),
    ("table.turn", 280, 40),
    ("missing.turn", 280, 85),
    ("busy.turn", 281, 42),
    ("flag", 283, 66),
    ("info", 286, 50),
    ("parse", 290, 63),
]


def q(*v):
    return pack("<" + "Q" * len(v), *v)


class CloneCall(ValueError):
    """Writer calls the same String::clone as the reader."""


class Writer(WindowsMachine):
    def specimen(self):
        if self.player is not None:
            check_platform(SimpleNamespace(arm=False, win=True), "win96", self.player)
            check_producer("win96", self.player.read_bytes())
            return load_dll(self.player, expect_sha=False)
        r = releases()[self.tag]
        p = load_dll(release_path(r, RUST), expect_sha=False)
        assert p.sha256 == r["rust_sha256"]
        return p

    def sym(self, text):
        (p,) = [a for a, v in self.text.items() if any(text in n for n in v)]
        return p

    def allocator_site(self, kind):
        if kind not in self.alloc_sites:
            (p,) = [
                a
                for a, v in self.text.items()
                if any(
                    n == "__rust_" + kind or n.endswith("___rust_" + kind) for n in v
                )
            ]
            self.alloc_sites[kind] = p
        return self.alloc_sites[kind]

    def __init__(self, tag, player=None):
        self.player = player
        self.tag = tag
        self.early = player is None and int(tag[1:3]) < 53
        self.alloc_sites = {}
        super().__init__()
        self.B = self.pe.image_base
        self.entry = self.sym(METHOD)
        table, n = self.pe.data_dirs[3]
        self.ends = {
            self.B + a: self.B + b
            for a, b, c in iter_unpack("<III", self.pe.read(table, n))
        }
        self.ops = self.instructions(self.entry)
        self.calls = [z for z in self.ops if z.mnemonic == "call"]
        lookups = [i for i in self.calls if self.has(i, "10get_module17h")]
        assert len(lookups) == len(set(i.operands[0].imm for i in lookups)) == 5
        self.lookups = lookups
        self.busy = self.sym("4cell30panic_already_mutably_borrowed")
        self.absent = self.sym("6option13unwrap_failed")
        self.err = self.sym("6result13unwrap_failed")
        self.turn_get = self.sym("19GraphwarTurnManager13get_turn_mode17h")
        self.special = {
            pc: name
            for pc, name in (
                (self.busy, "borrow"),
                (self.absent, "option"),
                (self.err, "result"),
            )
        }
        self.active = False
        self.stop = None
        # The reader has a known out-of-line String clone. Use its actual
        # target in this image as a positive control for the writer.
        positive = self.sym("18GraphwarGameServer13get_game_info17h")

        def is_clone(i):
            return (
                i.mnemonic == "call"
                and i.operands[0].type == cs.CS_OP_IMM
                and any(
                    "String" in name and "clone" in name
                    for name in self.text.get(i.operands[0].imm, ())
                )
            )

        (self.yes,) = [i for i in self.instructions(positive) if is_clone(i)]
        clones = [i for i in self.ops if is_clone(i)]
        if clones:
            assert (
                len(clones) == 1
                and clones[0].operands[0].imm == self.yes.operands[0].imm
            )
            raise CloneCall(
                self.rv(clones[0].address), self.rv(self.yes.operands[0].imm)
            )
        # Observe direct calls before installing allocator and import replacements.
        self.direct = {}
        for key, check, fn in [
            (
                "alloc",
                lambda i: i.operands[0].imm == self.allocator_site("alloc"),
                self.allocate,
            ),
            (
                "free",
                lambda i: i.operands[0].imm == self.allocator_site("dealloc"),
                self.free_old,
            ),
            ("copy", lambda i: self.has(i, "memcpy"), self.copy),
            (
                "parse",
                lambda i: self.has(i, "8from_str17h")
                or self.has(i, "7FromStr8from_str"),
                self.parse,
            ),
            ("turn", lambda i: i.operands[0].imm == self.turn_get, self.get_turn),
        ]:
            (site,) = [
                i
                for i in self.calls
                if i.address
                <= next(j.address for j in self.ops if j.mnemonic == "xchg")
                and check(i)
            ]
            self.direct[key] = site.address
            self.watch(site.address, fn)
        self.allocs = self.memory_imports()
        self.obj = self.alloc(160)
        self.invoke(self.sym(NEW), self.obj, 1, 8341, 0)
        self.F, self.I = [
            self.rq(self.obj + p) for p in ((40, 32) if self.early else (80, 72))
        ]
        assert self.allocs[self.F] == (24, 8) and self.allocs[self.I] == (96, 8)
        self.seed = self.rd(self.I + 24, 72)
        assert self.seed[:24] == q(0, 1, 0)
        self.table = self.alloc(128)
        self.cells = {role: self.alloc(0x180) for role in ROLES}
        self.turn = self.alloc(0x100)
        self.capture = self.alloc(24)
        self.wr(self.capture, q(self.table, self.F, self.I))
        self.event = self.alloc(0x100)
        self.input = self.alloc(64)
        self.bad_addr = self.alloc(3)
        self.wr(self.bad_addr, b"bad")
        self.wq(self.I, 2)
        self.wq(self.F, 2)
        for i, role in zip(lookups, ROLES, strict=True):
            self.hook(i.operands[0].imm, lambda p, *_, k=role: self.fetch(k, p))
        for pc in self.special:
            self.watch(pc, self.halt)
        for p, n in [
            (self.F, 24),
            (self.I, 96),
            (self.turn, 0x100),
            (self.table, 128),
        ] + [(p, 0x180) for p in self.cells.values()]:
            self.uc.hook_add(UC_HOOK_MEM_WRITE, self.change, begin=p, end=p + n - 1)
            self.uc.hook_add(UC_HOOK_MEM_READ, self.read, begin=p, end=p + n - 1)
        self.locations = {}
        for i in self.ops:
            if i.mnemonic == "lea" and "rip" in i.op_str:
                p = i.address + i.size + i.disp
                path, n, source_line, col = unpack("<QQII", self.rd(p, 24))
                if n == len(FILENAME) and self.rd(path, n) == FILENAME:
                    self.locations[(source_line, col)] = p

    def instructions(self, pc):
        m = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        m.detail = True
        n = self.ends[pc] - pc
        ops = list(m.disasm(self.rd(pc, n), pc))
        assert ops[-1].address + ops[-1].size == pc + n
        return ops

    def has(self, i, part):
        return any(part in n for n in self.text.get(i.operands[0].imm, ()))

    def watch(self, pc, f):
        self.uc.hook_add(UC_HOOK_CODE, f, begin=pc, end=pc)

    def args(self):
        return [self.uc.reg_read(r) for r in self.ARGS]

    def rv(self, pc):
        return hex(pc - self.B)

    def pc(self):
        return self.uc.reg_read(X.UC_X86_REG_RIP)

    def lock_status(self):
        return tuple(
            self.rd(p, 1)[0]
            for p in (self.turn + 16, self.F + 16, self.I + 16, self.F + 18)
        )

    def borrows(self):
        return tuple(self.rq(a + 16) for a in [self.table, *self.cells.values()])

    def mark(self, token):
        self.events.append(token)
        self.traces.append(
            (token, self.rv(self.pc()), self.borrows(), self.lock_status())
        )

    def halt(self, u, pc, *_):
        assert self.active
        sp = u.reg_read(X.UC_X86_REG_RSP)
        site = self.rq(sp) - 5
        assert self.rd(site, 1) == b"\xe8"
        assert site + 5 + unpack("<i", self.rd(site + 1, 4))[0] == pc
        p = self.rq(sp + 40) if pc == self.err else self.args()[0]
        path, n, source_line, c = unpack("<QQII", self.rd(p, 24))
        assert 0 < n < 256
        file = self.rd(path, n)
        assert file in (FILENAME, LOCK_FILE), file
        if file == FILENAME:
            assert self.locations[source_line, c] == p
        self.stop = (
            self.special[pc],
            self.rv(site),
            self.rv(p),
            file.decode(),
            source_line,
            c,
        )
        u.emu_stop()

    def fetch(self, k, obj):
        assert self.active and obj == self.table + 24
        idx = ROLES.index(k)
        assert self.rq(self.table + 16) == self.shared + 1
        assert [self.rq(c) for c in self.cells.values()] == [2] * idx + [1] * (5 - idx)
        self.mark("get." + k)
        if self.test == "missing." + k:
            return 0
        cell = self.cells[k]
        self.wq(cell, 2)
        if idx < 4 and self.test == "table." + ROLES[idx + 1]:
            # Deliberately reset the previous counter *inside* the lookup stub.
            # The following dec then leaves the counter unavailable.
            self.wq(self.table + 16, 0)
        return cell

    def allocate(self, u, pc, *_):
        assert self.args()[:2] == [len(self.name), 1]
        assert self.borrows()[1] == self.shared + 1
        self.mark("alloc")

    def free_old(self, u, pc, *_):
        assert self.args()[:3] == [self.old, 29, 1]
        assert self.lock_status() == (0, 1, 1, 1)
        self.mark("free")

    def copy(self, u, pc, *_):
        dst, src, n = self.args()[:3]
        assert (
            src == self.input and n == len(self.name) and self.rd(src, n) == self.name
        )
        assert self.borrows()[1] == self.shared + 1
        assert self.allocs[dst] == (n, 1) if n else dst == 1
        self.mark("copy")
        if self.test == "locked":
            # A synthetic counter perturbation at memcpy, not a feasible interleaving.
            self.wq(self.cells["game"] + 16, 0)

    def parse(self, u, pc, *_):
        _, text, n, _ = self.args()
        assert (
            self.lock_status() == (0, 1, 1, 1) and n == 3 and self.rd(text, n) == b"::1"
        )
        self.mark("parse")
        if self.test == "parse":
            u.reg_write(X.UC_X86_REG_RDX, self.bad_addr)

    def get_turn(self, u, pc, *_):
        assert self.args()[0] == self.cells["turn"] + 24 and self.borrows() == (
            self.shared,
        ) * 5 + (self.shared + 1,)
        self.mark("getter")

    def change(self, u, kind, p, n, v, *_):
        if not self.active:
            return
        for k, c in [("table", self.table), *self.cells.items()]:
            if p == c + 16:
                assert n == 8
                self.mark(
                    k
                    + ("=" if self.rq(p) == v else "+" if v == self.shared + 1 else "-")
                )
                return
            if p == c:
                assert self.rq(c) == 2 and v == 1 and self.lock_status() == (0, 0, 0, 1)
                self.mark("drop." + k)
                return
        for k, lock in [("turn_lock", self.turn), ("F", self.F), ("I", self.I)]:
            if p == lock + 16:
                assert n == 1
                self.mark(k + ("+" if v == 1 else "-"))
                return
        if p == self.F + 18:
            assert v == 1 and self.lock_status()[:3] == (0, 1, 0)
            self.mark("dirty")
            return
        if self.I + 24 <= p < self.I + 96:
            assert self.lock_status() == (0, 1, 1, 1)
            self.stores.append((p - self.I - 24, n, self.pc()))
            self.mark(f"write{p - self.I - 24}.{n}")
            return
        raise AssertionError((hex(p), n, v))

    def read(self, u, kind, p, n, v, *_):
        if not self.active:
            return
        for k, c in [*self.cells.items(), ("turn_lock", self.turn)]:
            if c + 24 <= p < c + (256 if k == "turn_lock" else 384):
                self.reads.append((k, p - c, n))
                self.mark(f"{k}@{p - c}.{n}")
                return

    def drive(
        self,
        test,
        original="甲\0z".encode(),
        state=6,
        count=(1 << 32) + 7,
        port=41003,
        time=1,
        axis=2,
        fn=1,
        turn=1,
        locked=1,
        shared=0,
    ):
        self.shared = shared
        self.test = test
        self.name = original
        self.stop = None
        self.events = []
        self.reads = []
        self.stores = []
        self.traces = []
        self.old = self.alloc(29, 1)
        self.allocs[self.old] = 29, 1
        self.wr(self.old, b"previous")
        self.wr(self.I + 16, bytes([0, int(test == "info")]))
        self.wr(self.F + 16, bytes([0, int(test == "flag"), 0]))
        self.wr(self.I + 24, q(29, self.old, 8) + self.seed[24:])
        self.wr(self.turn, q(1, 1, 0))
        self.wr(self.turn + 17, bytes([test == "turn.poison"]))
        self.wr(self.turn + 112, bytes([turn]))
        self.wr(self.table, q(1, 1, MASK if test == "table.game" else shared))
        for k, c in self.cells.items():
            self.wr(c, q(1, 1, MASK if test == "busy." + k else shared))
        gs, players, connections, modes, t = self.cells.values()
        self.wr(self.input, original + b"!" * (64 - len(original)))
        self.wr(gs + 24, q(64, self.input, len(original)))
        self.wr(gs + 0x136, bytes([locked]))
        self.wr(gs + 0x138, bytes([state]))
        self.wq(players + 72, count)
        self.wr(connections + 152, pack("<H", port))
        self.wr(modes + 48, bytes([time, axis, fn]))
        self.wq(t + 48, self.turn)
        self.active = True
        self.wq(self.SP, self.END)
        for r, v in (
            (X.UC_X86_REG_RSP, self.SP),
            (X.UC_X86_REG_RCX, self.capture),
            (X.UC_X86_REG_RDX, self.event),
        ):
            self.uc.reg_write(r, v)
        self.uc.emu_start(self.entry, self.END, count=20000)
        self.active = False
        if test != "ok":
            assert self.stop, (self.tag, test, self.rv(self.pc()), self.events)
            return self.stop
        assert self.pc() == self.END and not self.stop
        assert self.borrows() == (self.shared,) * 6
        assert self.lock_status() == (0, 0, 0, 1)
        assert self.events[-7:] == ["I-", "F-"] + ["drop." + k for k in reversed(ROLES)]
        assert self.old not in self.allocs
        assert self.events.count("alloc") == bool(original)
        assert self.events.count("copy") == (bool(original) or self.early)
        s = self.rd(self.I + 24, 72)
        cap, p, n = unpack("<QQQ", s[:24])
        assert cap == n == len(original)
        assert self.rd(p, n) == original and p != self.input
        assert self.allocs[p] == (n, 1) if n else p == 1
        assert s[52:54] == pack("<H", port)
        assert s[56:66] == pack(
            "<I6B", count & 0xFFFFFFFF, fn, turn, locked, axis, time, state
        ), (
            s[56:66],
            time,
            axis,
            fn,
            turn,
            state,
        )
        assert all(self.rq(c) == 1 for c in self.cells.values())
        return s

    def code_identity(self):
        code = bytearray(self.rd(self.entry, self.ends[self.entry] - self.entry))
        holes = []
        for i in self.ops:
            if i.mnemonic == "call" and i.operands[0].type == cs.CS_OP_IMM:
                target = i.operands[0].imm
                k, w = i.imm_offset, i.imm_size
            elif any(
                o.type == cs.CS_OP_MEM and o.mem.base == cs.x86.X86_REG_RIP
                for o in i.operands
            ):
                target = i.address + i.size + i.disp
                k, w = i.disp_offset, i.disp_size
            else:
                continue
            assert not self.entry <= target < self.ends[self.entry] and w == 4
            index = i.address - self.entry + k
            code[index : index + w] = bytes(w)
            holes.append(index)
        return (bytes(code), tuple(holes))

    def exercise(self):
        yes = self.yes
        body = self.code_identity()
        assert len(self.locations) == 19
        direct = self.direct
        old = self.early
        extra = self.tag in ("w53b", "w54") or self.player is not None
        meta = dict(
            tag=self.tag,
            entry=self.rv(self.entry),
            size=len(body[0]),
            holes=len(body[1]),
            normalized=sha256(body[0]).hexdigest(),
            reader_clone=self.rv(yes.address),
            reader_callee=self.rv(yes.operands[0].imm),
            writer_alloc=self.rv(direct["alloc"]),
            writer_copy=self.rv(direct["copy"]),
            writer_get_turn=self.rv(direct["turn"]),
            writer_free=self.rv(direct["free"]),
            writer_parse=self.rv(direct["parse"]),
            lookup_calls=",".join(self.rv(i.address) for i in self.lookups),
            lookup_targets=",".join(self.rv(i.operands[0].imm) for i in self.lookups),
        )
        samples = []
        for case, args in [
            ("nul", {}),
            (
                "reserved_empty",
                dict(
                    original=b"",
                    state=0,
                    count=0,
                    port=0,
                    time=0,
                    axis=0,
                    fn=0,
                    turn=0,
                    locked=0,
                ),
            ),
            (
                "utf8",
                dict(
                    original="四人房".encode(),
                    state=1,
                    count=0xFFFFFFFF,
                    port=65535,
                    time=5,
                    axis=3,
                    fn=1,
                    turn=0,
                    locked=0,
                ),
            ),
            ("shared", dict(shared=3)),
        ]:
            result = self.drive("ok", **args)
            nonempty = case != "reserved_empty"
            expected = ["table+", "get.game", "table-", "game@312.1", "game+"]
            if old:
                expected += ["game@32.8", "game@40.8"]
            else:
                expected += ["game@40.8"] + (["game@32.8"] if nonempty else [])
            if nonempty:
                expected.append("alloc")
            if old or nonempty:
                expected.append("copy")
            expected += ["game-", "game@310.1"]
            if extra:
                expected.append("game=")
            expected += [
                "table+",
                "get.players",
                "table-",
                "players@72.4",
                "table+",
                "get.connection",
                "table-",
                "connection@152.2",
                "table+",
                "get.modes",
                "table-",
                "modes@48.1",
                "modes@49.1",
                "modes@50.1",
                "table+",
                "get.turn",
                "table-",
                "turn+",
                "getter",
                "turn@48.8",
                "turn_lock+",
                "turn_lock@112.1",
                "turn_lock-",
                "turn-",
                "F+",
                "dirty",
                "I+",
                "free",
                "write0.8",
                "write8.8",
                "write16.8",
                "write65.1",
                "write56.4",
                "parse",
                "write24.2",
                "write26.4",
                "write30.2",
                "write32.8",
                "write40.4",
                "write44.8",
                "write52.2",
                "write63.1",
                "write60.1",
                "write61.1",
                "write64.1",
                "write62.1",
                "I-",
                "F-",
                "drop.turn",
                "drop.modes",
                "drop.connection",
                "drop.players",
                "drop.game",
            ]
            assert self.events == expected, (self.tag, case, self.events, expected)
            # Keep all events above. Compare only written fields, excluding
            # the allocation address and padding, plus the actual UTF-8.
            projection = result[:8] + result[16:54] + result[56:66] + self.name
            assert len(projection) == 56 + len(self.name)

            def projection_borrow(token):
                change = {
                    "copy": 1,
                    "alloc": 1,
                    "getter": 5,
                    "turn@48.8": 5,
                    "turn_lock+": 5,
                    "turn_lock-": 5,
                    "turn_lock@112.1": 5,
                    "turn-": 5,
                    "game-": 1,
                    "game@32.8": 1,
                    "game@40.8": 1,
                }
                slot = (
                    0
                    if token.startswith("get.") or token == "table-"
                    else change.get(token)
                )
                return tuple(self.shared + int(j == slot) for j in range(6))

            for token, pc, b, locks in self.traces:
                assert b == projection_borrow(token), (self.tag, case, token, b)
            samples.append((case, projection))
            if case == "nul":
                pc = {t: x for t, x, _, _ in self.traces}
                meta.update(
                    state_read=pc["game@312.1"],
                    name_inc=pc["game+"],
                    name_restore=pc["game-"],
                    lock_read=pc["game@310.1"],
                    same_store=pc.get("game=", "-"),
                    count_read=pc["players@72.4"],
                    port_read=pc["connection@152.2"],
                    times_read=pc["modes@48.1"],
                    axis_read=pc["modes@49.1"],
                    func_read=pc["modes@50.1"],
                    turn_inc=pc["turn+"],
                    turn_restore=pc["turn-"],
                    F=pc["F+"],
                    I=pc["I+"],
                    I_release=pc["I-"],
                    F_release=pc["F-"],
                    drops=",".join(pc["drop." + k] for k in reversed(ROLES)),
                )
        faults = []
        for key, source_line, c in [*PROBES, ("turn.poison", 172, 26)]:
            line = source_line - 21 if old and key != "turn.poison" else source_line
            if self.player is not None:
                if key == "turn.poison":
                    line = 235
                if key == "missing.connection":
                    c = 113
            want = (
                "result"
                if key in ("turn.poison", "flag", "info", "parse")
                else ("option" if key.startswith("missing.") else "borrow")
            )
            stop = self.drive(key)
            assert stop[3] == (LOCK_FILE if key == "turn.poison" else FILENAME).decode()
            assert stop[0] == want and stop[-2:] == (line, c), (
                self.tag,
                key,
                stop,
                line,
                c,
            )
            if key in ("parse", "flag", "info"):
                assert self.events.count("F+") == 1
                assert self.events.count("I+") == int(key != "flag")
                assert len(self.stores) == (5 if key == "parse" else 0)
            else:
                assert "F+" not in self.events and not self.stores
            seen = len([event for event in self.events if event.startswith("get.")])
            obtained = seen - int(key.startswith("missing."))
            assert [self.rq(c) for c in self.cells.values()] == [2] * obtained + [1] * (
                5 - obtained
            )
            assert all("drop." + k not in self.events for k in ROLES)
            refs = "".join(str(self.rq(c)) for c in self.cells.values())
            injected = (
                "yes"
                if key == "locked" or (key.startswith("table.") and key != "table.game")
                else "no"
            )
            faults.append(
                dict(
                    tag=self.tag,
                    test=key,
                    forced_borrow=injected,
                    kind=stop[0],
                    site=stop[1],
                    slot=stop[2],
                    file=stop[3],
                    line=line,
                    col=c,
                    strong=refs,
                )
            )
        return body, meta, samples, faults


def render(rows):
    buf = io.StringIO()
    writer = csv.DictWriter(
        buf, fieldnames=list(rows[0]), delimiter="\t", lineterminator="\n"
    )
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue()


def main():
    if not __debug__:
        raise RuntimeError("script requires assertions")
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--write", action="store_true")
    local = parser.add_mutually_exclusive_group()
    local.add_argument("--player", type=Path)
    local.add_argument(
        "--players", type=Path, help="directory with candidate and four control builds"
    )
    args = parser.parse_args()
    if args.write and (args.player or args.players):
        parser.error("only originals may generate the fixture")
    windows = [k for k, row in releases().items() if row["os"] == "windows"]
    groups = {
        "w45": ["w45", "w47", "w48", "w50"],
        "w53a": ["w53a", "w57", "w60"],
        "w53b": ["w53b", "w54"],
        "w56": ["w56"],
    }
    assert len(windows) == 10 and set(windows) == {
        k for g in groups.values() for k in g
    }
    original = {}
    projections = None
    rows = []
    for tag in windows:
        v = Writer(tag)
        body, row, samples, stops = v.exercise()
        (cls,) = [k for k, g in groups.items() if tag in g]
        assert original.setdefault(cls, body) == body, tag
        if projections is None:
            projections = samples
        assert projections == samples, (tag, samples)
        assert len(stops) == 20 and len(samples) == 4
        row["stops_sha256"] = sha256(render(stops).encode()).hexdigest()
        rows.append(row)
        print(
            tag,
            row["size"],
            row["holes"],
            row["normalized"][:12],
            "returns",
            len(samples),
            "stops",
            len(stops),
        )
        del v
        gc.collect()
    assert len(set(original.values())) == 4
    actual = render(rows).encode()
    if args.write:
        TABLE.write_bytes(actual)
    elif TABLE.read_bytes() != actual:
        raise SystemExit(f"mismatch: {TABLE}")
    sample_body = None
    for variant in (
        ("candidate", "slice", "time_first")
        if args.players
        else ("candidate",)
        if args.player
        else ()
    ):
        v = Writer(variant, args.player or args.players / (variant + ".dll"))
        body, row, samples, stops = v.exercise()
        assert samples == projections and len(stops) == 20
        if sample_body is None:
            sample_body = body
        assert sample_body == body
        print(
            variant,
            row["entry"],
            row["size"],
            "repeated store",
            row["same_store"],
            "normalized matches",
            [tag for tag, other in original.items() if other == body],
            "4 returns, 20 stops",
            [
                (q["test"], q["line"], q["col"])
                for q in stops
                if q["test"] in ("turn.poison", "missing.connection")
            ],
        )

        del v
        gc.collect()
    if args.players:
        for variant in ("baseline", "clone"):
            try:
                Writer(variant, args.players / (variant + ".dll"))
            except CloneCall as stop:
                print(variant, "static clone", *stop.args)
            else:
                raise AssertionError(f"{variant}: expected call to reader clone")


if __name__ == "__main__":
    main()
