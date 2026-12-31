"""Trace room port polling and handoff in offline guest code.

Run the getters and (from .53) stop plus start through Builder::name.
Execute the guest Rust error and name formatters.
Model send/receive, join, channel disposal, allocator, selected copies, time and stdout.
The earlier lock path uses real uncontended atomics or stubbed pthread calls.
"""

from pathlib import Path
from struct import pack, unpack
from argparse import ArgumentParser
import gc
import re
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as arm, x86_const as x86
from desktop_history import releases, release_path, RUST
from desktop_history_vm import (
    Image,
    images,
    local_image,
    registers,
    call_resolver,
    BASE,
    MASK,
    HIGH,
)
from opening_history import AND, extents
from queue_publication import disassembler
from pending_fire_history import lookup
from pending_state_history import check_producer, check_platform
from itch_reference import require
from addr_probe import Ctx
from naming_android import Elf64

TYPE = ("graphwar_game_server", "GraphwarGameServer")
UNIT = b"src/graphwar_game_server.rs"
JOIN = b"Failed to join server thread."
DIED = b"Server thread died before reporting port."
BIND = b"Server failed to bind: "


def template(line):
    return b"\x01[\xc0$] " + UNIT + b":" + str(line).encode() + b" - \xc0\x01\n\x00"


def load(path):
    return local_image(path, path == AND, owners=(TYPE,))


def entries(img, n):
    if img.names is not None:
        return [
            lookup(img, TYPE + (method,))
            for method in ("get_server_port", "stop", "start")
        ]
    c = Ctx(release_path(releases()[img.tag], RUST))
    elf = Elf64(release_path(releases()[img.tag], RUST))
    text = elf.sec(".text")
    code = elf.read(text["addr"], text["size"])
    spawn = b"Failed to spawn game server thread"
    required = {template(line) for line in (164, 175, 176)} | {spawn}
    ro = elf.sec(".rodata")
    data = elf.read(ro["addr"], ro["size"])
    refs = {}
    for literal in required:
        require(data.count(literal) == 1, "log text")
        refs[ro["addr"] + data.index(literal)] = literal
    found = {}
    for m in re.finditer(rb"[\x48\x4c]\x8d[\x05\x0d\x15\x1d\x25\x2d\x35\x3d]", code):
        pc = text["addr"] + m.start()
        dest = pc + 7 + unpack("<i", code[m.end() : m.end() + 4])[0]
        if dest in refs:
            key = refs[dest]
            require(key not in found and img.vm.mem_read(dest, len(key)) == key, "LEA")
            found[key] = c.owner(pc)

    def owner(line):
        return found[template(line)]

    a, b, d = map(owner, (175, 176, 164))
    require(a == b and d != a and n[a] > 300 and n[d] > 200, "unique FDEs")
    return a, d, found[spawn]


ARC = BASE + 0xC000
OBJ = BASE + 0x1000
QUEUE = BASE + 0x2000
CMD = BASE + 0x3000
INFO = BASE + 0x3500
TEXT = BASE + 0x4000
PAYLOAD = BASE + 0x5000
VT = BASE + 0x6000
DROP = BASE + 0x7000
FINISH = BASE + 0x8000
TOP = BASE + 0x30000
MESSAGE = b"Address already in use"
HANDLE = (BASE + 0x9000, BASE + 0x9100, BASE + 0x9200)


def q(*args):
    return pack(f"<{len(args)}Q", *args)


def h(*args):
    return pack(f"<{len(args)}H", *args)


def check_literal(read, addr, text):
    ptr, n = unpack("<QQ", read(addr, 16))
    require(n == len(text) and read(ptr, n) == text, "print literal")


class Trace:
    def __init__(self, img, path=AND, mode="candidate", profile=None):
        self.img = img
        self.new_niche = (
            img.tag.startswith("m")
            if isinstance(img, Image)
            else profile in ("arm99", "linux99")
        )
        self.old = mode == "baseline"
        self.interpolated = mode == "interpolated"
        self.present = MASK if self.new_niche else HIGH
        self.none = MASK if self.new_niche else 3
        self.disconnect = MASK - 1 if self.new_niche else HIGH + 1
        self.get, self.stop, self.spawn = entries(img, extents(img, path))
        self.resume = None
        self.u = u = img.vm
        self.pc, self.sp, self.ret, self.args = registers(img)
        self.second = arm.UC_ARM64_REG_X1 if img.arm else x86.UC_X86_REG_RDX
        self.called = call_resolver(img, disassembler(img))
        self.r = u.reg_read
        self.w = u.reg_write
        self.wr = u.mem_write
        self.rd = lambda p, n: bytes(u.mem_read(p, n))
        self.rq = lambda p: unpack("<Q", u.mem_read(p, 8))[0]
        u.mem_map(BASE, 0x40000)
        u.hook_add(UC_HOOK_CODE, self.step)
        self.wr(VT, q(DROP, 1, 1))
        self.wr(INFO, MESSAGE)
        self.targets = {}
        self.sites = {}
        self.order = None
        self.trials = 0
        self.op = None
        for a, n in ((OBJ + 32, 16), (OBJ + 116, 2)):
            u.hook_add(UC_HOOK_MEM_WRITE, self.watch_start, begin=a, end=a + n - 1)

    def log(self, op, pc, dest):
        # Verify that each observed call site and its target stay stable across
        # different arguments. Allocations and frees share one target each.
        key = op + str(self.line) if op in ("print", "now", "alloc", "free") else op
        if op == "shim":
            key = "cmd_shim" if not self.log_entries else "shim" + str(self.line)
        require(self.sites.setdefault(key, pc) == pc, (key, hex(pc)))
        name = {
            "free_input": "free",
            "free_payload": "free",
            "allocate_cmd": "alloc",
        }.get(op, op)
        require(self.targets.setdefault(name, dest) == dest, (name, hex(dest)))
        self.log_entries.append(op)

    def watch_start(self, u, access, p, n, v, *_):
        if self.op != "start":
            return
        if p == OBJ + 116:
            key = "clear"
            assert n == 2 and v == 0
        elif p in (OBJ + 32, OBJ + 40):
            key = "rx" if p == OBJ + 32 else "channel"
            assert n == 8 and v == (1 if key == "rx" else self.channels[2])
        else:
            raise ValueError((hex(p), n, v))
        assert self.sites.setdefault(key, self.r(self.pc)) == self.r(self.pc)
        self.writes.append(key)

    def launch(self, port):
        self.op = "start"
        self.port = port
        self.line = 0
        self.log_entries = []
        self.writes = []
        self.channels = []
        self.capacity = 0
        self.wr(OBJ, bytes(128))
        for pos in (0, 16, 32):
            self.wr(OBJ + pos, q(self.none))
        self.wr(OBJ + 72, q(ARC, ARC + 256))
        for addr in (ARC, ARC + 256):
            self.wr(addr, q(1, 1))
        self.wr(OBJ + 112, h(port is not None, port or 0, 1, 1234))
        self.wr(TEXT, b"#" * 80)
        self.message = b"room-auto" if port is None else b"room-" + str(port).encode()
        if port is None:
            self.cap = 9
        elif self.old or self.interpolated:
            self.cap = 8 if len(self.message) <= 8 else 16
        else:
            self.cap = 10
        self.invoke_entry(self.spawn)
        assert self.log_entries[-1] == "name" and self.r(self.pc) == self.sites["name"]
        assert len(self.channels) == 3 and sorted(self.writes) == [
            "channel",
            "clear",
            "rx",
        ]
        order = ",".join(self.writes)
        require(self.order is None or self.order == order, "start store order")
        self.order = order
        assert self.rd(OBJ + 116, 2) == h(0)
        assert self.rd(OBJ + 32, 16) == q(1, self.channels[2])
        assert self.rq(ARC) == self.rq(ARC + 256) == 2

    def setup(self, pc, size, dest):
        a, b, c = map(self.r, self.args)
        x0, x1 = (a, b) if self.img.arm else (b, c)
        # Channel storage is synthetic. Stop at the call that takes the thread label.
        ret = 0
        if dest == self.targets["shim"]:
            pass
        elif dest == self.targets["alloc"]:
            if a == 512:
                assert b == 128
                ret = BASE + 0x10000 + len(self.channels) * 1024
                self.channels.append(ret)
            else:
                assert (a, b) == (9, 1) and self.port is None
                self.capacity = a
                ret = TEXT
        elif a in self.channels and c == 512:
            self.wr(a, self.rd(b, c))
            ret = a
        elif self.port is not None and not self.capacity:
            assert self.sites.setdefault("name_format", pc) == pc
            if self.old or self.interpolated:
                assert self.rd(x0, 3) == b"\xc0\xc0\0"
                check_literal(self.rd, self.rq(x1), b"room-")
                x1 += 16
            else:
                assert self.rd(x0, 8) == b"\5room-\xc0\0"
            assert self.rd(self.rq(x1), 2) == h(self.port)
            self.begin_format(
                pc + size, b"room-", self.message[5:], self.old or self.interpolated
            )
            return
        else:
            assert self.rd(x1, 24) == q(self.cap, TEXT, len(self.message))
            assert (
                self.capacity == self.cap
                and self.rd(TEXT, len(self.message)) == self.message
            )
            self.log("name", pc, dest)
            self.u.emu_stop()
            return
        self.w(self.ret, ret)
        self.w(self.pc, pc + size)

    def begin_format(self, resume, literal, suffix, interpolate):
        self.resume = resume
        self.parts = (literal, suffix)
        self.first = max(8, len(literal)) if interpolate else 2 * len(literal)
        self.grew = False
        self.capacity = 0

    def inner(self, pc, n):
        a, b, c = map(self.r, self.args)

        def done(value=0):
            self.w(self.ret, value)
            if self.img.arm:
                self.w(self.pc, self.r(arm.UC_ARM64_REG_LR))
            else:
                sp = self.r(self.sp)
                self.w(self.sp, sp + 8)
                self.w(self.pc, self.rq(sp))

        # Earlier literal messages identified the allocator entry points.
        if pc == self.targets["shim"]:
            return done()
        if pc == self.targets["alloc"]:
            assert (a, b) == (self.first, 1), (a, b)
            assert not self.capacity
            self.capacity = a
            return done(TEXT)
        prefix, suffix = self.parts
        probable_copy = (a, c) == (TEXT, len(prefix)) or (a, c) == (
            TEXT + len(prefix),
            len(suffix),
        )
        grow = self.first != self.cap and (a, b, c) == (TEXT, self.first, 1)
        if not (probable_copy or grow):
            return
        dest = self.called(pc, n)
        if dest is None:
            return
        if grow:
            d = self.r(
                arm.UC_ARM64_REG_X3
                if self.img.arm
                else x86.UC_X86_REG_R9
                if self.img.win
                else x86.UC_X86_REG_RCX
            )
            assert d == self.cap and self.capacity == self.first, (d, self.capacity)
            self.capacity = d
            # Model a successful in-place realloc, without changing the payload.
            self.grew = True
        else:
            payload = prefix if a == TEXT else suffix
            assert self.rd(b, c) == payload and self.capacity >= a + c - TEXT
            assert self.targets.setdefault("copy", dest) == dest
            self.wr(a, payload)
        self.w(self.ret, a)
        self.w(self.pc, pc + n)

    def step(self, u, pc, size, _):
        if self.resume is not None:
            if pc != self.resume:
                return self.inner(pc, size)
            assert (
                self.capacity == self.cap
                and self.rd(TEXT, len(self.message)) == self.message
            )
            assert self.grew == (self.first != self.cap)
            self.resume = None
        dest = self.called(pc, size)
        if dest is None:
            return
        if self.op == "start":
            return self.setup(pc, size, dest)
        a, b, c = map(self.r, self.args)
        x8 = self.r(arm.UC_ARM64_REG_X8) if self.img.arm else a
        x0, x1 = (a, b) if self.img.arm else (b, c)
        require(self.expected, (self.op, self.log_entries, hex(pc)))
        op = self.expected.pop(0)
        self.log(op, pc, dest)
        result = 0
        if op == "recv":
            assert self.rq(OBJ + 32) == self.none
            assert x0 == QUEUE or self.rd(x0, 16) == q(1, QUEUE)
            assert BASE + 0x10000 <= x8 < TOP
            self.wr(x8, self.raw)
            result = x8
        elif op == "release":
            assert (
                self.rq(OBJ + 32) == self.none and self.rd(OBJ + 116, 4) == self.cache
            )
            assert self.rd(a, 16) == q(1, QUEUE) or self.rq(a) == QUEUE
        elif op == "now":
            assert BASE + 0x10000 <= x8 < TOP
            self.slot = x8
            self.wr(x8, bytes(12))
            result = x8
        elif op == "shim":
            pass
        elif op in ("alloc", "allocate_cmd"):
            assert (a, b) == ((4, 1) if op == "allocate_cmd" else (self.cap, 1)), (a, b)
            result = CMD if op == "allocate_cmd" else TEXT
        elif op == "format":
            if self.interpolated:
                assert self.rd(x0, 3) == b"\xc0\xc0\0"
                check_literal(self.rd, self.rq(x1), BIND)
                x1 += 16
            else:
                assert self.rd(x0, 26) == b"\x17" + BIND + b"\xc0\0"
            assert self.rd(self.rq(x1), 24) == self.raw
            self.fmt = self.rq(x1 + 8)
            self.begin_format(pc + size, BIND, MESSAGE, self.interpolated)
            return
        elif op == "print":
            fmt = template(self.line)
            assert self.rq(b) == self.slot
            if self.old:
                if self.line == 175:
                    fmt = b"\x01[\xc0\x02] \xc0\x03 - \xc0\xc0\x01\n\0"
                    check_literal(self.rd, self.rq(b + 16), UNIT + b":175")
                    check_literal(self.rd, self.rq(b + 32), BIND)
                    assert self.rd(self.rq(b + 48), 24) == self.raw
                else:
                    check_literal(self.rd, self.rq(b + 16), self.message)
            else:
                assert self.rd(self.rq(b + 16), 24) == q(
                    self.cap, TEXT, len(self.message)
                )
                assert self.rd(TEXT, len(self.message)) == self.message
                if self.line == 175:
                    assert self.rq(b + 24) == self.fmt
            assert self.rd(a, len(fmt)) == fmt, (self.rd(a, len(fmt)), fmt)
            for name, pos in (("time_fmt", 8), ("str_fmt", 24)):
                table = self.rq(b + pos)
                assert (
                    self.targets.setdefault(name, table) == table
                    and self.rd(table, 1) != b"\0"
                )
        elif op in ("free", "free_input", "free_payload"):
            p, n = {
                "free": (TEXT, self.cap),
                "free_input": (INFO, len(MESSAGE)),
                "free_payload": (PAYLOAD, 1),
            }[op]
            assert (a, b, c) == (p, n, 1)
        elif op == "send":
            p = x1
            if self.new_niche and x0 == 1:
                assert x1 == QUEUE
                p = self.r(arm.UC_ARM64_REG_X2 if self.img.arm else x86.UC_X86_REG_RCX)
            else:
                assert x0 == OBJ
            assert self.rd(p, 24) == q(4, CMD, 4) and self.rd(CMD, 4) == b"stop"
            assert not self.rq(OBJ + 88)
            self.wr(x8, q(self.present, 0, 0))
            result = x8
        elif op == "join":
            assert self.rd(a, 24) == q(*HANDLE)
            assert not self.rq(OBJ + 88)
            result = PAYLOAD if self.line == 164 else 0
            self.w(self.second, VT)
        elif op == "drop":
            assert dest == DROP and a == PAYLOAD
        else:
            raise ValueError(op)
        self.w(self.ret, result)
        self.w(self.pc, pc + size)

    def invoke_entry(self, entry):
        self.trials += 1
        self.wr(TOP - 4096, b"\xcc" * 4096)
        self.w(self.args[0], OBJ)
        if self.img.arm:
            self.w(self.sp, TOP)
            self.w(arm.UC_ARM64_REG_LR, FINISH)
        else:
            self.w(self.sp, TOP - 8)
            self.wr(TOP - 8, q(FINISH))
        self.u.emu_start(entry, FINISH, count=16000)

    def invoke(self, op, line, expected):
        self.op = op
        self.line = line
        self.expected = expected.split()
        if self.old:
            self.expected = [
                op
                for k, op in enumerate(self.expected)
                if op not in ("alloc", "format", "free")
                and not (op == "shim" and k > 0)
            ]
        self.log_entries = []
        self.slot = None
        self.message = {164: JOIN, 175: BIND + MESSAGE, 176: DIED, 0: b""}[line]
        self.cap = 46 if line == 175 else len(self.message)
        self.wr(TEXT, b"#" * 100)
        self.invoke_entry(self.get if op == "get" else self.stop)
        assert self.r(self.pc) == FINISH and not self.expected, (
            op,
            line,
            self.expected,
        )
        return self.r(self.ret) & 65535, self.r(self.second) & 65535

    def read_case(self, line, port):
        self.wr(OBJ + 32, q(1, QUEUE))
        self.wr(OBJ + 116, h(0, 4321))
        self.cache = h(not line, 4321 if line else port)
        self.raw = {
            0: q(self.present, port, 0),
            175: q(len(MESSAGE), INFO, len(MESSAGE)),
            176: q(self.disconnect, 0, 0),
        }[line]
        events = {
            0: "",
            175: "now format print free free_input ",
            176: "now shim alloc print free ",
        }[line]
        a, b = self.invoke("get", line, "recv " + events + "release")
        assert a == (not line)
        assert self.rq(OBJ + 32) == self.none
        assert self.rd(OBJ + 116, 4) == h(not line, 4321 if line else port)
        if not line:
            assert b == port
        next_tag, next_port = self.invoke("get", 0, "")
        assert next_tag == a and (line or next_port == port)
        assert self.rd(OBJ + 116, 4) == self.cache

    def run(self):
        for ip in [0, 65535, 8341]:
            self.read_case(0, ip)
        for line in [176, 175]:
            self.read_case(line, 0)
        self.wr(OBJ + 32, q(1, QUEUE))
        self.wr(OBJ + 116, h(1, 0))
        assert self.invoke("get", 0, "") == (1, 0)
        for line in [164, 0]:
            self.wr(OBJ, q(1, QUEUE))
            self.wr(OBJ + 88, q(*HANDLE))
            self.invoke(
                "stop",
                line,
                "shim allocate_cmd send join"
                + (" now shim alloc print free drop free_payload" if line else ""),
            )
            assert self.rq(OBJ + 88) == 0
            self.invoke("stop", 0, "")
            assert self.rd(OBJ + 32, 16) == q(1, QUEUE) and self.rd(OBJ + 116, 4) == h(
                1, 0
            )
        for port in (None, 0, 1, 9, 10, 99, 100, 999, 1000, 9999, 10000, 65535):
            self.launch(port)
        return self.sites


class Polling(Trace):
    """Earlier builds read the address field in a shared GameInfo."""

    def __init__(self, img):
        super().__init__(img)
        self.mac = self.new_niche
        self.mx = INFO + 16
        self.poison = self.mx + (8 if self.mac else (1 if img.win else 4))
        self.family = INFO + (56 if self.mac else 48)
        self.wr(OBJ + 32, q(INFO))
        self.wr(INFO, q(1, 1))
        self.wr(self.mx, q(QUEUE if self.mac else 0))
        self.u.hook_add(
            UC_HOOK_MEM_READ, self.read, begin=self.family, end=self.family + 29
        )
        self.held = False

    def locked(self):
        return self.held if self.mac else bool(self.rd(self.mx, 1)[0])

    def read(self, u, _, p, size, *args):
        pc = self.r(self.pc)
        name = {self.family: "family", self.family + 6: "v4", self.family + 28: "v6"}[p]
        assert self.sites.setdefault(name, pc) == pc and self.locked() and size == 2
        self.observed.append(name)

    def seed(self):
        family, port = self.pending.pop(0)
        self.wr(self.family, h(family))
        self.wr(self.family + 6, h(60000 if family else port))
        self.wr(self.family + 28, h(port if family else 60001))

    def step(self, u, pc, size, _):
        dest = self.called(pc, size)
        if dest is None:
            return
        a, b, _ = map(self.r, self.args)
        if self.mac and a == QUEUE:
            op = "unlock" if self.held else "lock"
            self.held = not self.held
        elif a == 0:
            assert b == 100000000 and not self.locked()
            self.seed()
            op = "sleep"
        else:
            assert self.rd(self.poison, 1) == b"\1" and self.locked()
            op = "panic"
            ptr = (
                self.r(arm.UC_ARM64_REG_X4)
                if self.img.arm
                else self.rq(self.r(self.sp) + 32)
                if self.img.win
                else self.r(x86.UC_X86_REG_R8)
            )
            p, n, line, col = unpack("<QQII", self.rd(ptr, 24))
            if self.mac:
                p &= (1 << 36) - 1
            assert (n, line, col) == (len(UNIT), 149, 42) and self.rd(p, n) == UNIT
            u.emu_stop()
        self.observed.append(op)
        assert (
            self.sites.setdefault(op, pc) == pc
            and self.targets.setdefault(op, dest) == dest
        )
        if op != "panic":
            self.w(self.ret, 0)
            self.w(self.pc, pc + size)

    def poll(self, settings, poison=False):
        self.pending = list(settings)
        self.seed()
        self.wr(self.poison, bytes([poison]))
        self.observed = []
        self.invoke_entry(self.get)
        expect = []
        if poison:
            expect = (["lock"] if self.mac else []) + ["panic"]
        else:
            for i, (family, port) in enumerate(settings):
                if i:
                    expect.append("sleep")
                if self.mac:
                    expect.append("lock")
                expect += ["family", "v6" if family else "v4"]
                if self.mac:
                    expect.append("unlock")
            assert (
                self.r(self.pc) == FINISH
                and self.r(self.ret) & 65535 == settings[-1][1]
            )
        assert (
            self.observed == expect and not self.pending and self.locked() == poison
        ), (self.observed, expect)

    def run(self):
        self.poll([(0, 65535)])
        self.poll([(0, 7)])
        self.poll([(1, 8341)])
        self.poll([(0, 0), (1, 799)])
        self.poll([(1, 0), (1, 0), (0, 54321)])
        self.poll([(0, 222)], True)
        return self.sites


TABLE = Path(__file__).resolve().parents[1] / "fixtures/room_ports.tsv"
FIELDS = (
    "build arch style get stop family v4 v6 sleep panic recv now175 format print175 free175 "
    "free_input now176 alloc176 print176 free176 release send join now164 alloc164 print164 free164 "
    "drop free_payload start rx channel clear name_format name writes trials"
).split()
PROFILES = ("linux96", "arm96", "win96", "arm99")


def record(img):
    early = getattr(img, "early", False)
    vm = Polling(img) if early else Trace(img)
    sites = vm.run()
    assert vm.trials == (6 if early else 27)
    sites["get"] = vm.get
    if not early:
        sites.update(stop=vm.stop, start=vm.spawn)
    values = {name: hex(addr - getattr(img, "base", 0)) for name, addr in sites.items()}
    values.update(
        writes=vm.order or "-",
        build=img.tag,
        arch=img.arch,
        style="poll" if early else "channel",
        trials=str(vm.trials),
    )
    return tuple(values.get(name, "-") for name in FIELDS)


def validate(rows):
    builds = {(tag, "x86_64") for tag in releases()}
    builds.update(
        (tag, "arm64")
        for tag, r in releases().items()
        if r["os"] == "macos" and tag != "m45"
    )
    builds.add(("a60", "arm64"))
    require(
        len(rows) == len(builds) == 41 and {r[:2] for r in rows} == builds,
        "port history",
    )
    for row in rows:
        r = dict(zip(FIELDS, row, strict=True))
        poll = int(r["build"][1:3]) < 53
        require(
            r["style"] == ("poll" if poll else "channel")
            and r["trials"] == ("6" if poll else "27"),
            r["build"],
        )
        polling = {"family", "v4", "v6", "sleep", "panic"}
        for key in set(FIELDS) - {"build", "arch", "style", "writes", "trials"}:
            present = key == "get" or (key in polling) == poll
            require(
                (r[key].startswith("0x") and int(r[key], 16) > 0)
                if present
                else r[key] == "-",
                (r["build"], key),
            )
        if poll:
            require(r["writes"] == "-", "polling cache")
            continue
        android = r["build"] == "a60"
        require(
            r["writes"] == ("clear,rx,channel" if android else "rx,channel,clear"),
            "cache store order",
        )
        require(
            len({r[x] for x in ("print164", "print175", "print176")}) == 3, "log sites"
        )
        require(
            r["get"] != r["stop"] and r["now175"] != r["now176"], "distinct handlers"
        )


def original_table():
    rows = []
    for img in images(apple_atomics=True):
        rows.append(record(img))
        gc.collect()
    img = load(AND)
    rows.append(record(img))
    validate(rows)
    lines = ["\t".join(FIELDS), *["\t".join(row) for row in rows]]
    return ("\n".join(lines) + "\n").encode("ascii")


def player(profile, path, mode):
    require(profile in (*PROFILES, "linux99"), "unsupported profile")
    check_producer(profile, path.read_bytes())
    img = load(path)
    check_platform(img, profile, path)
    run = Trace(img, path, mode, profile)
    run.run()
    require(
        run.order == ("clear,rx,channel" if img.arm else "rx,channel,clear"),
        "player store order",
    )
    require(
        run.trials == 27 and (("format" in run.targets) == (mode != "baseline")),
        "player observations",
    )
    print(
        profile,
        mode,
        "calls",
        run.trials,
        "get",
        hex(run.get),
        "stop",
        hex(run.stop),
        run.order,
    )


def main():
    require(__debug__, "use python without -O")
    parser = ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true")
    group.add_argument("--dump", type=Path)
    group.add_argument(
        "--players", type=Path, help="root of the four room_reader_build.sh outputs"
    )
    group.add_argument("--player", nargs=2, metavar=("PROFILE", "FILE"))
    args = parser.parse_args()
    if args.player:
        key, f = args.player
        player(key, Path(f), "candidate")
    elif args.players:
        for profile in PROFILES:
            for mode in ("baseline", "candidate", "interpolated"):
                ext = ".dll" if profile == "win96" else ".so"
                player(profile, args.players / profile / (mode + ext), mode)
                gc.collect()
    elif args.dump:
        args.dump.write_bytes(original_table())
    else:
        require(TABLE.read_bytes() == original_table(), "port sites differ")
        print(
            "16 polling paths × (5 returns + 1 stop), 25 channel paths × (15 returns + 12 name boundaries)"
        )


if __name__ == "__main__":
    main()
