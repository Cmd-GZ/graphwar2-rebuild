"""Execute the supplied ARM64 room worker from captured Start arguments to return.

Run the real channels and event bus synchronously. Model time, entropy, the
listener and runtime imports. Optional player rows use the same fixed inputs.
"""

from argparse import ArgumentParser
from csv import DictReader
from functools import cache
import gc
from hashlib import sha256
import json
from pathlib import Path
import struct
import subprocess
from types import SimpleNamespace
from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
from unicorn import arm64_const as R
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE

from crossarch_emu import A64, STACK, STACK_SZ
from itch_reference import require
from opening_history import AND
from pending_state_history import check_platform, check_producer

TABLE = Path(__file__).resolve().parents[1] / "fixtures/room_exit_arm.tsv"
DIGEST = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
# Independent axes. Rendering identical text does not require an allocation.
# The same 120 bytes can be dropped in two different declaration orders.
VARIANTS = {
    "original": (True, False),
    "candidate": (True, False),
    "baseline": (False, True),
    "borrowed": (False, False),
    "earlyname": (True, True),
}


@cache
def symbols(path):
    syms = {}
    for row in subprocess.check_output(
        ["nm", "-SC", "--defined-only", path], text=True
    ).splitlines():
        v = row.split(maxsplit=3)
        if len(v) == 4 and v[2].lower() == "t":
            syms.setdefault(int(v[0], 16), []).append((v[3], int(v[1], 16)))
    return syms


TEXT = b"Game server thread stopping normally (self.running set to false)."
LINE = b"[2023-11-14 22:13:20 UTC] src/graphwar_game_server.rs:336 - " + TEXT + b"\n"
FILENAME = b"src/graphwar_game_server.rs"
KEYS = (101, 103, 105, 109, 107, 115, 117, 122, 123, 129)
REMOVED = 14
HOLD = {
    "O_busy": ("::panic_already_mutably_borrowed", 339, 47),
    "O_sat": ("::panic_already_mutably_borrowed", 339, 47),
    "absent": ("core::option::unwrap_failed", 339, 97),
    "G_read": ("::panic_already_borrowed", 340, 28),
    "G_write": ("::panic_already_borrowed", 340, 28),
}
CASES = [
    ("empty", 0, 11, (b"stop",)),
    ("name_after", 0, 11, (b"stop", b"name_ABC")),
    ("name_before", 0, 11, ("name_測試\0終".encode(), b"stop")),
    ("override", 0, 11, (b"name_First", b"stop", b"name_")),
    ("one", 1, 11, (b"stop", b"name_test")),
    ("ten", 10, 11, (b"stop", b"name_test")),
    ("tenAlt", 10, 73, (b"stop", b"name_test")),
    ("tenOther", 10, 149, (b"stop", b"name_test")),
    ("last", 0, 11, (b"name_Z", b"stop")),
    *((c, 0, 11, (b"stop", b"name_abc")) for c in HOLD),
]


class Cold(Exception):
    pass


def signed(v):
    return v if v < 1 << 63 else v - (1 << 64)


DEC = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
DEC.detail = True
S = "::graphwar_game_server::game_server_thread"
INSERT = "08017b6bcc5f074dbb9cb4849d5d500ec04dae22f2442cb71a3503b19da6ddf9"
MASK = (1 << 64) - 1
M = 1 << 63


def q(*args):
    return struct.pack("<" + "Q" * len(args), *args)


def sp(h):
    return "0x%x" % h


class VM(A64):
    def __init__(self, path, kind, players, rng, cmds):
        A64.__init__(self, so=path)
        self.orig = path == AND
        self.syms = symbols(path)
        self.calls_index = {}
        self.kind = kind
        self.num = players
        self.rng = rng
        self.cmds = cmds
        if self.orig:
            require(sha256(self.data).hexdigest() == DIGEST, "original Android digest")
        self.discover()
        self.mode = "prep"
        self.to_insert = list(KEYS[:players])
        assert self.insert and len(self.to_insert) == players
        self.publish_rows = []
        self.marks = []
        self.trace = []
        self.msg_ptr = None
        self.alloc_site = self.free_site = 0
        self.location = None
        self.iteration = []
        self.held = kind == "last"
        self.early_name = None
        self.writes = []
        self.closed = []

    def calls(self, suffix):
        if suffix in self.calls_index:
            return self.calls_index[suffix]
        result = []
        a = self.sym(suffix)
        n = self.syms[a][0][1]
        for i in DEC.disasm(self.rd(a, n), a):
            if i.mnemonic == "bl":
                t = i.operands[0].imm
                result.append(
                    (i.address, t, [name for name, n in self.syms.get(t, [])])
                )
        self.calls_index[suffix] = result
        return result

    def pick(self, caller, callee, after=0, before=1 << 64):
        hits = [
            (i, t)
            for i, t, s in self.calls(caller)
            if after < i < before and any(n.endswith(callee) for n in s)
        ]
        assert len(hits) == 1, (caller, callee, hits)
        return hits[0]

    def discover(self):
        self.spawn_call, self.spawn = self.pick(
            "::GraphwarGameServer::start", "::spawn_unchecked"
        )
        self.send_call, self.send = self.pick("::GraphwarGameServer::stop", "::send")
        self.worker = self.sym(S)
        self.utc, _ = self.pick(S, "::Utc::now")
        self.out, _ = self.pick(S, "::_print", after=self.utc)
        self.remove, _ = self.pick(S, "::remove_all_players", after=self.out)
        self.lookup, _ = self.pick(
            S, "::get_module", after=self.out, before=self.remove
        )
        self.process, _ = self.pick(S, "::process_events", after=self.remove)
        ins = list(
            DEC.disasm(self.rd(self.worker, self.utc - self.worker), self.worker)
        )
        # Scheduling can put an unrelated 64-bit load between the flag and
        # its test. Require the same register and keep the exit edge pinned.
        steps = []
        for i, read in enumerate(ins[:-1]):
            if read.mnemonic != "ldrb":
                continue
            reg = read.reg_name(read.operands[0].reg)
            test = ins[i + 1]
            if test.mnemonic == "ldr" and i + 2 < len(ins):
                dst = test.reg_name(test.operands[0].reg)
                if test.writeback or not dst.startswith("x") or dst[1:] == reg[1:]:
                    continue
                test = ins[i + 2]
            if (
                test.mnemonic == "tbz"
                and test.reg_name(test.operands[0].reg) == reg
                and test.operands[1].imm == 0
                and test.operands[2].imm in range(self.utc - 24, self.utc + 1, 4)
            ):
                steps.append(read)
        (read,) = steps
        self.read_running = read.address
        assert read.reg_name(read.operands[-1].mem.base) == "sp"
        self.data_offset = read.operands[-1].mem.disp - 112
        self.clear_running = [
            i.address
            for i in ins
            if i.mnemonic == "strb"
            and i.op_str == "wzr, " + read.op_str.split(", ", 1)[1]
        ]
        assert len(self.clear_running) == 1
        self.clear_running = self.clear_running[0]
        self.publish = self.sym(
            "::GameServerData::subscribe_to_room_info_updates::{{closure}}"
        )
        self.alloc_fn = self.sym("__rustc::__rust_alloc")
        self.dealloc_fn = self.sym("__rustc::__rust_dealloc")
        self.insert = 0
        for a, ls in self.syms.items():
            if any(
                name.endswith("hashbrown::map::HashMap<K,V,S,A>::insert") and n == 428
                for name, n in ls
            ):
                norm = b"".join(
                    bytes(i.bytes) if i.mnemonic != "bl" else bytes(4)
                    for i in DEC.disasm(self.rd(a, 428), a)
                )
                if sha256(norm).hexdigest() == INSERT:
                    assert not self.insert
                    self.insert = a
        if self.orig:
            assert self.pick("::GraphwarPlayerManager::add_player", "::insert") == (
                0x49CE40,
                self.insert,
            )
            assert self.lookup == 0x485728 and self.process == 0x48576C

    def sym(self, s):
        (a,) = [
            a for a, ls in self.syms.items() if any(name.endswith(s) for name, n in ls)
        ]
        return a

    def reg(self, k):
        reg = getattr(R, "UC_ARM64_REG_" + str(k))
        return self.uc.reg_read(reg)

    def args(self, n=3):
        return tuple(self.reg("X" + str(i)) for i in range(n))

    def read(self, a, n):
        return struct.unpack("<" + "Q" * n, self.rd(a, n * 8))

    def hook(self, pc, fn):
        self.uc.hook_add(UC_HOOK_CODE, lambda u, pc, *_: fn(pc), begin=pc, end=pc)

    def _do_import(self, name):
        x, y, z = self.args()
        if name in ("getrandom", "getentropy"):
            self.wr(x, bytes((i * 37 + self.rng) % 256 for i in range(y)))
            return y if name == "getrandom" else 0
        if name in ("clock_gettime", "clock_gettime64"):
            self.wr(y, q(1700000000, 0))
            return 0
        if name in ("nanosleep", "clock_nanosleep"):
            return 0
        if name == "socket":
            return 37
        if name in ("setsockopt", "bind", "listen", "ioctl", "fcntl"):
            assert x == 37, (name, x)
            return 0
        if name == "close":
            assert x == 37, (name, x)
            self.mark("fd_close", self.reg("LR") - 4)
            self.closed.append(x)
            return 0
        if name == "getsockname":
            assert x == 37 and int.from_bytes(self.rd(z, 4), "little") >= 28
            self.wr(y, bytes((10, 0, 0x23, 0x45)) + bytes(24))
            self.wr(z, bytes((28, 0, 0, 0)))
            return 0
        if name == "write":
            self.writes.append((x, self.rd(y, z)))
            return z
        if name == "writev":
            chunks = [self.rd(*self.read(y + i * 16, 2)) for i in range(z)]
            self.writes.append((x, b"".join(chunks)))
            return sum(map(len, chunks))
        try:
            return super()._do_import(name)
        except Exception:
            print("IMPORT", self.mode, hex(self.reg("LR")), name, x, y, z, flush=True)
            raise

    def on_clear(self, pc):
        self.data_ptr = self.reg("SP") + self.data_offset
        self.mark("stop", pc)
        assert self.rd(self.data_ptr + 112, 1) == bytes([1])

    def seed(self, pc):
        # Return to the worker's load after each optional test-only guest insert.
        if pc != self.read_running:
            return False
        if getattr(self, "saved_ctx", None) is not None:
            self.uc.context_restore(self.saved_ctx)
            self.saved_ctx = None
        if len(self.to_insert) == 0:
            return False
        key = self.to_insert.pop(0)
        assert self.rq(self.players + 72) == self.num - len(self.to_insert) - 1
        self.saved_ctx = self.uc.context_save()
        self.uc.reg_write(R.UC_ARM64_REG_LR, pc)
        self.uc.reg_write(R.UC_ARM64_REG_X0, self.players + 48)
        self.uc.reg_write(R.UC_ARM64_REG_X1, key)
        self.uc.reg_write(R.UC_ARM64_REG_X2, 900 + key % 2)
        self.uc.reg_write(R.UC_ARM64_REG_PC, self.insert)
        return True

    def mark(self, event, pc, details="-"):
        self.marks.append(event)
        self.trace.append((event, pc, details))

    def snapshot(self, event, pc):
        values = (
            self.rq(self.modules + 16),
            self.rq(self.state),
            signed(self.rq(self.state + 16)),
            self.rq(self.queue + 48),
            self.rq(self.players + 72),
            self.rq(self.state + 184),
        )
        self.mark(event, pc, ",".join(map(str, values)))
        return values

    def on_running(self, pc):
        if self.seed(pc):
            return
        d = self.data_ptr
        assert self.rd(d + 112, 1) == bytes([0])
        (
            self.cap,
            self.buf,
            self.length,
            self.queue,
            queue2,
            self.handler,
            self.mask,
            _,
            _,
            _,
            _,
            self.modules,
            room,
            state,
        ) = self.read(d, 14)
        assert self.queue == queue2 and self.info == room and self.flag == state
        self.map_memory = self.handler - (self.mask + 1) * 56
        assert self.sizes[self.map_memory] == (self.mask + 1) * 57 + 8
        self.objects = {}
        table = self.modules + 24
        ctrl, mask, _, count = self.read(table, 4)
        for index, byte in enumerate(self.rd(ctrl, mask + 1)):
            if byte >= 128:
                continue
            entry = ctrl - 32 * (index + 1)
            ptr, vt = self.read(entry + 16, 2)
            destructor = self.rq(vt)
            self.objects[ptr] = "|".join(n for n, _ in self.syms[destructor])
        assert len(self.objects) == count == 20
        assert "::GraphwarGameStateManager>" in self.objects[self.state]
        assert "::GraphwarPlayerManager>" in self.objects[self.players]
        self.tags = {
            self.modules: "modules",
            self.queue: "queue",
            self.players: "players",
            self.state: "state",
            self.info: "I",
            self.flag: "F",
            self.port + 0x180: "port_tx",
            self.inbound + 0x188: "inbound",
            self.outbound + 0x180: "outbound",
            self.modules + 16: "modules.borrow",
            self.state + 16: "state.borrow",
        }
        self.tags_free = {
            self.map_memory: "table",
            self.buf: "name",
            self.info: "I.free",
            self.flag: "F.free",
            self.queue: "queue.free",
            self.state: "state.free",
            self.modules: "modules.free",
            self.players: "players.free",
        }
        assert self.rq(self.players + 72) == self.num
        ctrl, mask, _, _ = self.read(self.players + 48, 4)
        self.iteration = [
            int.from_bytes(self.rd(ctrl - (i + 1) * 8, 4), "little")
            for i, b in enumerate(self.rd(ctrl, mask + 1))
            if b < 128
        ]
        assert sorted(self.iteration) == sorted(KEYS[: self.num])
        self.pending = len(self.cmds)
        expected_name = next(
            (s[5:] for s in self.cmds[::-1] if s.startswith(b"name_")), b""
        )
        assert self.cap == self.length == len(expected_name) and (
            not self.length or self.rd(self.buf, self.length) == expected_name
        )
        self.expected_name = expected_name
        assert self.rq(self.modules) == 10 and self.rq(self.queue) == 21
        assert self.rq(self.info) == self.rq(self.flag) == 11 - int(self.held)
        assert self.snapshot("running_false", pc) == (
            0,
            1,
            0,
            self.pending,
            self.num,
            0,
        )
        if self.kind == "O_busy":
            self.wq(self.modules + 16, MASK)
        if self.kind == "O_sat":
            self.wq(self.modules + 16, M - 1)
        if self.kind == "absent":
            empty = self.alloc(32)
            self.wr(empty, b"\xff" * 32)
            self.wr(self.modules + 24, q(empty, 0, 0, 0))
        if self.kind == "G_read":
            self.wq(self.state + 16, 1)
        if self.kind == "G_write":
            self.wq(self.state + 16, MASK)
        self.mode = "end"

    def on_write(self, uc, access, addr, size, value, *rest):
        if self.mode != "end" or addr not in self.tags or size != 8:
            return
        old = signed(self.rq(addr))
        new = signed(value & MASK)
        tag = self.tags[addr]
        if tag not in ("modules.borrow", "state.borrow") and self.phase == "dropping":
            assert old == new + 1
        self.mark(f"{tag}:{old}>{new}", self.reg("PC"))

    def on_free(self, pc):
        if self.mode != "end":
            return
        ptr, n, align = self.args()
        site = self.reg("LR") - 4
        if ptr == self.msg_ptr:
            assert (n, align, self.rd(ptr, n)) == (65, 1, TEXT)
            self.free_site = site
            self.mark("msg_free", site, n)
        elif ptr in self.tags_free:
            tag = self.tags_free[ptr]
            assert n == self.sizes[ptr], (tag, n, self.sizes[ptr])
            if tag == "name":
                assert n == self.cap and self.rd(ptr, n) == self.expected_name
            if tag == "I.free":
                assert n == 96
            if tag == "F.free":
                assert n == 24
            self.mark(tag, site, n)

    def on_alloc(self, pc):
        if self.mode != "end":
            return
        n, align = self.args(2)
        site = self.reg("LR") - 4
        if self.utc < site < self.out:
            assert (n, align) == (65, 1)
            self.alloc_site = site
            self.mark("msg_alloc", site, n)

    def on_print(self, pc):
        assert self.mode == "end"
        _, pair = self.args(2)
        _, _, arg, msgdisplay = self.read(pair, 4)
        suffix = "|".join(n for n, _ in self.syms[msgdisplay])
        display = "alloc::string::String" if self.alloc_site else "&T"
        assert f"<{display} as core::fmt::Display>::fmt" in suffix.split("|"), suffix
        if self.alloc_site:
            cap, self.msg_ptr, n = self.read(arg, 3)
            assert (cap, n) == (65, 65)
            assert self.rd(self.msg_ptr, n) == TEXT
        else:
            ptr, n = self.read(arg, 2)
            assert self.rd(ptr, n) == TEXT
        self.mark("print", pc, suffix)

    def on_publish(self, pc):
        x, y = self.args(2)
        assert self.read(x, 3) == (self.modules, self.flag, self.info)
        tag = self.rq(y) - M
        entity = int.from_bytes(self.rd(y + 8, 4), "little") if tag == REMOVED else 0
        assert self.rq(self.state) == 2 and self.rq(self.state + 16) == 0
        self.publish_rows.append((tag, entity, self.rq(self.players + 72)))
        self.mark("publish", pc, ",".join(map(str, self.publish_rows[-1])))

    def on_lookup(self, pc):
        assert self.reg("X0") == self.modules + 24 and self.rq(self.modules + 16) == 1
        self.snapshot("lookup", pc)

    def on_remove(self, pc):
        assert self.reg("X0") == self.state + 24
        assert self.snapshot("remove", pc) == (0, 2, -1, self.pending, self.num, 0)

    def on_removed(self, pc):
        assert self.snapshot("removed", pc) == (
            0,
            2,
            -1,
            self.pending + self.num,
            self.num,
            self.num,
        )

    def on_pump(self, pc):
        assert self.reg("X0") == self.data_ptr + 32
        assert self.snapshot("pump", pc) == (
            0,
            2,
            0,
            self.pending + self.num,
            self.num,
            self.num,
        )

    def on_pumped(self, pc):
        assert self.snapshot("pumped", pc) == (0, 2, 0, 0, 0, 0)
        self.phase = "dropping"

    def on_stop(self, pc):
        assert self.kind in HOLD
        ptr, n, r, c = struct.unpack("<QQII", self.rd(self.reg("X0"), 24))
        assert n == len(FILENAME) and self.rd(ptr, n) == FILENAME
        suffix, er, ec = HOLD[self.kind]
        assert self.sym(suffix) == pc
        if self.orig:
            assert (r, c) == (er, ec)
        self.location = r, c
        self.mark("location", self.reg("LR") - 4, f"{r}:{c}")
        raise Cold

    def setup(self):
        self.phase = "worker"
        self.hook(
            self.pick(S, "::GraphwarPlayerManager::new")[0] + 4,
            lambda pc: setattr(self, "players", self.reg("X0")),
        )
        self.hook(
            self.pick(S, "::GraphwarGameStateManager::new")[0] + 4,
            lambda pc: setattr(self, "state", self.reg("X0")),
        )
        self.hook(self.clear_running, self.on_clear)
        self.hook(self.read_running, self.on_running)
        self.hook(self.utc, lambda pc: self.mark("utc", pc))
        self.hook(self.out, self.on_print)
        self.hook(self.lookup, self.on_lookup)
        self.hook(self.remove, self.on_remove)
        self.hook(self.remove + 4, self.on_removed)
        self.hook(self.process, self.on_pump)
        self.hook(self.process + 4, self.on_pumped)
        self.hook(self.publish, self.on_publish)
        self.hook(self.dealloc_fn, self.on_free)
        self.hook(self.alloc_fn, self.on_alloc)
        for suffix in set(v[0] for v in HOLD.values()):
            self.hook(self.sym(suffix), self.on_stop)
        self.uc.hook_add(UC_HOOK_MEM_WRITE, self.on_write)

    def run(self):
        s = self.alloc(128)
        self.call(self.sym("::GraphwarGameServer::new"), (0, 0, 0), sret=s)
        self.call(self.sym("::GraphwarGameServer::start"), (s,), stop_at=self.spawn)
        capture = self.alloc(72)
        self.wr(capture, self.rd(self.reg("X5"), 72))
        values = self.read(capture, 8)
        self.info = self.rq(s + 72)
        self.flag = self.rq(s + 80)
        assert (self.sizes[self.info], self.sizes[self.flag]) == (96, 24)
        assert values == (
            1,
            self.rq(s + 40),
            1,
            self.rq(s + 8),
            1,
            self.rq(s + 24),
            self.info,
            self.flag,
        )
        assert self.rq(self.info) == self.rq(self.flag) == 2
        if self.held:
            # Controlled final-owner variant. The worker is the only owner of both references.
            self.wq(self.info, 1)
            self.wq(self.flag, 1)
        for cmd in self.cmds:
            tx = self.alloc(24)
            ret = self.alloc(24)
            payload = self.alloc(len(cmd))
            self.wr(payload, cmd)
            self.wr(tx, q(len(cmd), payload, len(cmd)))
            self.call(self.send, (s, tx), sret=ret)
            assert self.rq(ret) == M
        self.port, self.inbound, self.outbound = values[1:6:2]
        self.setup()
        self.mode = "worker"
        self.wr(STACK + STACK_SZ - 0x2000, q(0, 0, 0))
        try:
            self.call(
                self.worker, values if self.orig else (capture,), max_steps=3000000
            )
        except Cold:
            assert self.location and self.kind in HOLD
        else:
            assert not self.location and self.kind not in HOLD
        self.mode = "after"
        assert self.writes == [(1, LINE)]
        self.owns_message = bool(self.alloc_site)
        initial = (
            ["stop", "running_false", "utc", "print"]
            if not self.owns_message
            else ["stop", "running_false", "utc", "msg_alloc", "print", "msg_free"]
        )
        assert self.marks[: len(initial)] == initial, (
            self.marks[: len(initial)],
            initial,
        )
        assert bool(self.alloc_site) == bool(self.free_site) == self.owns_message
        self.wire = b""
        if self.location:
            assert not self.closed and self.marks[-1] == "location"
            assert ("lookup" in self.marks) == (not self.kind.startswith("O_"))
            return
        assert self.closed == [37]
        assert [r[0] for r in self.publish_rows] == [30] + [29] * (self.pending - 1) + [
            14
        ] * self.num
        assert [r[1] for r in self.publish_rows if r[0] == 14] == self.iteration
        assert self.rq(self.info) == self.rq(self.flag) == 1 - int(self.held)
        if not self.held:
            assert (
                self.call(self.sym("::GraphwarGameServer::get_server_port"), (s,)) == 1
                and self.reg("X1") == 9029
            )
            buf = self.alloc(32)
            self.wr(buf, q(4096, self.alloc(4096), 0, buf))
            assert not self.call(
                self.sym("::GameInfo>::serialize"), (self.info + 24, buf + 24)
            )
            self.wire = self.rd(*self.read(buf + 8, 2))
            wire = json.loads(self.wire)
            assert wire["address"] == "[::1]:9029"
            assert wire["room_name"] == (
                self.expected_name.decode() if len(self.cmds) > 1 else "Graphwar Game"
            ), wire
            assert wire["current_player_count"] in (0, int(self.num > 0))
        self.validate()

    def validate(self):
        marks = self.marks
        assert marks[marks.index("remove") - 1] == "state.borrow:0>-1"
        assert marks[marks.index("removed") + 1] == "state.borrow:-1>0"
        dropping = marks[marks.index("pumped") + 1 :]
        order = ["state:2>1", "outbound:1>0", "inbound:1>0"]
        if self.length:
            self.early_name = dropping.index("name") < dropping.index("queue:21>20")
        if self.early_name and self.length:
            order += ["name"]
        order += ["queue:21>20", "queue:20>19"]
        for n in range(10, 1, -1):
            v = n - int(self.held)
            order += [f"modules:{n}>{n - 1}", f"F:{v + 1}>{v}", f"I:{v + 1}>{v}"]
        order += ["table", "modules:1>0"]
        assert dropping[: len(order)] == order, (dropping[: len(order)], order)
        end = ["modules.free"]
        if not self.early_name and self.length:
            end += ["name"]
        end += (
            ["I:1>0", "I.free", "F:1>0", "F.free"] if self.held else ["I:2>1", "F:2>1"]
        ) + ["port_tx:1>0"]
        assert dropping[-len(end) :] == end, dropping[-len(end) :]
        rest = dropping[len(order) : -len(end)]
        assert sorted(rest) == sorted(
            [
                "queue.free",
                "players.free",
                "state.free",
                "fd_close",
                "players:1>0",
                "state:1>0",
            ]
            + [f"queue:{i}>{i - 1}" for i in range(1, 20)]
        ), rest
        assert rest[-1] == "queue.free"
        assert "modules.borrow:0>1" in marks and "modules.borrow:1>0" in marks


def snapshot_row(v):
    return (
        v.kind,
        v.num,
        v.rng,
        ("%d:%d" % v.location) if v.location else "-",
        ",".join(map(str, v.iteration)) or "-",
        ",".join("/".join(map(str, r)) for r in v.publish_rows) or "-",
        sha256(v.wire).hexdigest() if v.wire else "-",
        len(v.wire),
        json.loads(v.wire)["current_player_count"] if v.wire else "-",
        v.marks[-1],
    )


def compact(rows):
    fields = "case players entropy_offset stop bucket_ids publications wire_sha256 bytes advertised_count last".split()
    return "".join("\t".join(map(str, r)) + "\n" for r in [fields, *rows]).encode(
        "ascii"
    )


def check_drop_sites(trace):
    # Compare the live, populated table to a separate three-path run of drop glue.
    with TABLE.with_name("room_exit_drops.tsv").open(encoding="ascii") as f:
        [row] = [
            r
            for r in DictReader(f, delimiter="\t")
            if r["build"] == "a60" and r["arch"] == "arm64"
        ]
    names = "queue:21>20 queue:20>19 table modules:1>0 name I:2>1 F:2>1".split()
    got = [(event, pc) for event, pc, _ in trace if event in names]
    sites = (
        int(row[key], 16)
        for key in "queue handler table modules name info flag".split()
    )
    require(got == list(zip(names, sites, strict=True)), ("ARM live destructor", got))


def replay(path, mode, reference=None, strict=False, trace_case=None):
    if reference is not None:
        check_producer("arm96", path.read_bytes())
        check_platform(SimpleNamespace(arm=True, win=False), "arm96", path)
    results = {}
    labels = set()
    observed = set()
    rows = []
    for case in CASES:
        v = VM(path, *case)
        v.run()
        if v.orig and v.kind == "name_after":
            check_drop_sites(v.trace)
        if v.kind == trace_case:
            for event, pc, details in v.trace:
                print(mode, v.kind, hex(pc), event, details, sep="\t")
        result = (v.writes, v.closed, v.iteration, v.publish_rows, v.wire, v.marks[-1])
        if reference is not None:
            other, loc = reference[v.kind]
            require(result == other, (mode, v.kind, "order or content"))
            if strict:
                require(v.location == loc, (mode, v.kind, v.location, loc))
        results[v.kind] = (result, v.location)
        rows.append(snapshot_row(v))
        if v.location:
            labels.add(v.location)
        if v.wire:
            observed.add(json.loads(v.wire)["current_player_count"])
        assert_profile(mode, v.owns_message, v.early_name)
        del v
        gc.collect()
    require(
        len(results) == len(CASES) and len(labels) == 3 and observed == {0, 1},
        (mode, "missing cases"),
    )
    print(
        mode,
        len(CASES) - len(HOLD),
        "returns",
        len(HOLD),
        "failure stops",
        sum(bool(row[4]) for row, _ in results.values()),
        "wire samples",
        sum(len(row[4]) for row, _ in results.values()),
        "bytes",
        sorted(labels),
        flush=True,
    )
    return results, compact(rows)


def assert_profile(mode, owned, early):
    expected_owned, expected_early = VARIANTS[mode]
    require(owned == expected_owned, (mode, "message ownership"))
    if early is not None:
        require(early == expected_early, (mode, "name lifetime"))


def main():
    require(__debug__, "run without -O")
    p = ArgumentParser(description=__doc__)
    mode = p.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--write", action="store_true")
    players = p.add_mutually_exclusive_group()
    players.add_argument("--player", type=Path)
    players.add_argument("--players", type=Path)
    p.add_argument("--strict-locations", action="store_true")
    p.add_argument("--trace-case", choices=[case[0] for case in CASES])
    a = p.parse_args()
    if a.write and (a.player or a.players):
        p.error("only originals may update the table")
    if a.strict_locations and not a.player:
        p.error("--strict-locations needs --player")
    expected, raw = replay(AND, "original", trace_case=a.trace_case)
    if a.write:
        TABLE.write_bytes(raw)
    else:
        require(TABLE.read_bytes() == raw, "ARM worker exit")
    if a.player:
        replay(a.player, "candidate", expected, a.strict_locations, a.trace_case)
    if a.players:
        for name in ("baseline", "borrowed", "earlyname", "candidate"):
            replay(a.players / (name + ".so"), name, expected, trace_case=a.trace_case)


if __name__ == "__main__":
    main()
