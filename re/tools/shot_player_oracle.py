"""Execute the optimized Linux shot solver in Unicorn beside the four originals.

The caller supplies legal fixed-key tables using the original Linux bucket
function. The player's own table lookups, scoring contacts and sampling run
unaltered. Provide guest memory, TLS, fixed entropy and the host floor/ceil ABI.
"""

import ctypes
import hashlib
from itertools import product
import struct
import subprocess

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn.x86_const import (
    UC_X86_REG_RSI as SI,
    UC_X86_REG_RDI as DI,
    UC_X86_REG_RDX as DX,
    UC_X86_REG_RCX as CX,
    UC_X86_REG_RIP as IP,
    UC_X86_REG_RSP as SP,
    UC_X86_REG_XMM0 as XMM0,
)
from evolutionator_oracle import ScoringCases, Evolutionator, ZERO
from eval_oracle import linux_math_symbol
from linux_oracle import LinuxOracle, _require
from owner_drop_oracle import player_image
from scoring_inputs import HIGH
from v2_task_d12_calls import MiniEmu


def observe_locks(m, arcs, sample):
    """Record every uncontended acquisition and release, plus locks held at sampling."""
    trace = []
    hooks = []

    def transition(uc, access, addr, width, value, label):
        _require(width == 4 and value in (0, 1), (label, width, value))
        trace.append(label + ("+" if value else "-"))

    for index, arc in enumerate(arcs):
        hooks.append(
            m.uc.hook_add(
                UC_HOOK_MEM_WRITE, transition, user_data="MPLRFT"[index], begin=arc + 16, end=arc + 16
            )
        )

    def enter(uc, *_):
        held = "".join(k for k, p in zip("MPLRFT", arcs) if m.u32(p + 16))
        trace.append("sample:" + held)

    hooks.append(m.uc.hook_add(UC_HOOK_CODE, enter, begin=sample, end=sample))
    return trace, hooks


class Solver(ScoringCases, MiniEmu):
    HEAP_SIZE = 0x1000000
    FILL = 0xAA

    def __init__(self, path):
        image, symbols = player_image(path)
        MiniEmu.__init__(self, image)
        print("Linux player", hashlib.sha256(image.data).hexdigest())
        self.hash_source = Evolutionator()
        self.hash_key = self.hash_source.hash_key
        ctrl = self.alloc(32)
        self.wr(ctrl, b"\xff" * 32)
        self.empty = struct.pack("<QQQQ", ctrl, 0, 0, 0)
        self.ret = self.alloc(24)
        self.obj = self.alloc(96)

        def sites(name):
            pcs = sorted({pc for pc, n in symbols if n == name})
            _require(pcs, ("missing symbol", name))
            return pcs

        def one(name):
            [pc] = sites(name)
            return pc

        base = "gw2_rebuild::graphwar_shot_calculator::"
        calc = f"<{base}GraphwarShotCalculator>"
        self.solve = one(calc + "::calculate_shot_results")
        self.sample = one(calc + "::calculate_function")
        self.evaluate = one(
            "<gw2_rebuild::graphwar_function_evolutionator::GraphwarFunctionEvolutionator>::score_function"
        )
        self.drop_result = sites(f"core::ptr::drop_glue::<alloc::vec::Vec<{base}GraphwarShotResult>>")
        self.drop_state = one(
            "core::ptr::drop_glue::<(u32, gw2_rebuild::graphwar_function_manager::FunctionState)>"
        )
        self.blocks = {}
        self.frees = []
        self.iteration = 0

        def new(n, align):
            ptr = self.alloc(n, max(16, align))
            self.blocks[ptr] = (n, align)
            self.wr(ptr, bytes([self.FILL]) * n)
            return ptr

        def discard(ptr, n, align):
            _require(
                self.blocks.get(ptr) == (n, align),
                (
                    "deallocation layout",
                    hex(ptr),
                    hex(n),
                    align,
                    hex(self.rq(self.uc.reg_read(SP))),
                    self.blocks,
                ),
            )
            del self.blocks[ptr]
            self.frees.append(ptr)
            return 0

        def realloc(a, n, align, size):
            b = new(size, align)
            self.wr(b, self.rd(a, min(n, size)))
            discard(a, n, align)
            return b

        self.hooks[one("__rustc::__rust_alloc")] = lambda u: new(u.reg_read(DI), u.reg_read(SI))
        self.hooks[one("__rustc::__rust_dealloc")] = lambda u: discard(
            u.reg_read(DI), u.reg_read(SI), u.reg_read(DX)
        )
        self.hooks[one("__rustc::__rust_realloc")] = lambda u: realloc(
            *(u.reg_read(r) for r in (DI, SI, DX, CX))
        )
        self.tls = self.alloc(65536)
        self.libm = ctypes.CDLL("libm.so.6")
        self.rounding = {name: linux_math_symbol(self.libm, name) for name in ("floor", "ceil")}
        for line in subprocess.check_output(["readelf", "-rW", path], text=True).splitlines():
            cols = line.split()
            if len(cols) < 5 or cols[2] not in ("R_X86_64_JUMP_SLOT", "R_X86_64_GLOB_DAT"):
                continue
            name = cols[4].split("@")[0]
            addr = self.alloc(16)
            self.wr(addr, b"\xc3")
            self.wr(int(cols[0], 16), struct.pack("<Q", addr))
            self.hooks[addr] = lambda u, name=name: self.host(u, name)

    def host(self, u, name):
        a, b, n = (u.reg_read(r) for r in (DI, SI, DX))
        if name in ("memcpy", "memmove"):
            self.wr(a, self.rd(b, n))
            return a
        if name == "memset":
            self.wr(a, bytes([b & 255]) * n)
            return a
        if name in self.rounding:
            bits = u.reg_read(XMM0) & ((1 << 64) - 1)
            (value,) = struct.unpack("<d", struct.pack("<Q", bits))
            result = self.rounding[name](value)
            u.reg_write(XMM0, struct.unpack("<Q", struct.pack("<d", result))[0])
            return None
        if name == "__tls_get_addr":
            offset = self.rq(a + 8)
            _require(offset < 65536, ("TLS", offset))
            return self.tls + offset
        if name == "getrandom":
            _require(b <= 256, ("entropy", b))
            self.wr(a, bytes(range(b)))
            return b
        raise ValueError((name, hex(self.rq(u.reg_read(SP)))))

    def wr(self, a, b):
        if b:
            self.uc.mem_write(a, b)

    def rd(self, a, n):
        return bytes(self.uc.mem_read(a, n))

    def rq(self, a):
        return struct.unpack("<Q", self.rd(a, 8))[0]

    def u32(self, a):
        return struct.unpack("<I", self.rd(a, 4))[0]

    def invoke(self, pc, *args):
        if pc == self.hash_key:
            table, key = args
            h = self.hash_source
            loc = h.alloc(32)
            h.wr(loc, self.rd(table, 16) + self.rd(key, 4))
            return h.invoke(pc, loc, loc + 16)

        # Enter after the SysV call instruction's return address has been pushed.
        sp = self.STACK_BASE + self.STACK_SIZE - 0x2008
        self.wr(sp, struct.pack("<Q", self.RET_SENTINEL))
        self.uc.reg_write(SP, sp)
        for r, v in zip((DI, SI, DX, CX), args):
            self.uc.reg_write(r, v)
        self.uc.emu_start(pc, self.RET_SENTINEL, count=10_000_000)
        _require(self.uc.reg_read(IP) == self.RET_SENTINEL, ("guest did not return", hex(pc)))

    def score(self, formula, owner, step):
        self.uc.reg_write(XMM0, struct.unpack("<Q", struct.pack("<d", step))[0])
        self.invoke(self.evaluate, self.ret, self.obj, formula, owner)

    def check_score(self, board):
        inputs = {"zero": ZERO, "x+0.125": ((3, 0.0), (0, 0.0), (17, 0.125))}
        for owner, mode, through, name in product((101, 102), (0, 1), (False, True), inputs):
            params = board, owner, mode, through, inputs[name]
            expected = score_case(Evolutionator(), *params)
            actual = score_case(self, *params)
            _require(actual == expected, (owner, mode, through, name, actual, expected))
            print(
                "AI",
                owner,
                mode,
                through,
                name,
                actual[0].hex(),
                len(actual[1]),
                "lock and sample observations",
            )

    def exercise(self, board, flags):
        arcs = board(self, flags)
        trace, hooks = observe_locks(self, arcs, self.sample)
        try:
            self.invoke(self.solve, self.ret, self.obj + 24)
        finally:
            for hook in hooks:
                self.uc.hook_del(hook)
        _require(
            all(self.rq(p) == 4 and self.u32(p + 16) == 0 for p in arcs), "leaked lock or reference"
        )
        cap, base, count = struct.unpack("<QQQ", self.rd(self.ret, 24))
        _require(2 <= count <= cap < 1000, ("result vector", count, cap))
        paths = [
            struct.unpack("<QQQIB", self.rd(p, 29))
            for p in range(base, base + 32 * count, 32)
            if self.rq(p) < HIGH
        ]
        _require([row[3] for row in paths] == [101, 102], ("path owners", paths))
        allocations = {base: (cap * 32, 8)}
        for capacity, ptr, n, owner, _ in paths:
            _require(0 < n <= capacity and ptr not in allocations, ("invalid path buffer", owner))
            allocations[ptr] = (capacity * 16, 8)
        _require(allocations == self.blocks, ("live buffers", allocations, self.blocks))
        cells = self.rd(self.rq(arcs[0] + 32), 600000)
        return trace, paths, cells

    def reject_previous(self, board):
        trace, paths, _ = self.exercise(board, (0, 0, 1, 0))
        _require(
            [p[4] for p in paths] == [self.FILL] * 2,
            "previous build did not leave both directions untouched",
        )
        _require(trace.count("sample:") == 2, ("unexpected previous sample locks", trace))
        print(
            "previous player rejected: both directions untouched and neither sample holds its three locks"
        )

    def check(self, board, flags, reference, linux_trace):
        trace, paths, cells = self.exercise(board, flags)
        self.read_results(self.ret)
        records, events, points, mask = reference
        _require(trace == linux_trace, ("lock sequence", trace, linux_trace))
        _require(
            [(o, f, n) for _, _, n, o, f in paths] == [(o, f, n) for o, f, _, n in records],
            ("path", flags),
        )
        _require(self.events == events, ("result stream", flags, self.events, events))
        _require(cells == mask, ("mask", flags))
        _require([self.rd(ptr, n * 16) for _, ptr, n, _, _ in paths] == points, ("raw points", flags))
        wanted = [p[1] for p in paths] + [self.rq(self.ret + 8)]
        self.frees.clear()
        self.invoke(self.drop_result[self.iteration % len(self.drop_result)], self.ret)
        _require(self.frees == wanted and not self.blocks, ("drop order", self.frees, wanted))
        self.iteration += 1


def score_case(m, board, owner, mode, through, tags):
    """Compare AI scores, table contents and the lock trace through the whole call."""
    flags = (0, mode, int(not through), int(through))
    arcs = board(m, flags)
    _, positions, _, _, functions, teams = arcs
    m.wr(m.obj, struct.pack("<3Q", functions, teams, positions))
    m.wr(m.obj + 88, struct.pack("<IBB", 50, mode, through))
    formula = m.alloc(24)
    m.wr(formula, m.tokens(tags))
    # Different initial bytes expose any return field neither routine wrote.
    m.wr(m.ret, bytes([0xAA if isinstance(m, Solver) else 0x55]) * 24)
    # Register only the input token buffers that clear_functions will release.
    slots = list(LinuxOracle.buckets(m, functions + 24, 120))
    _require(len(slots) == 2, "expected two initial functions")
    if isinstance(m, Solver):
        for slot in slots:
            m.blocks[m.rq(slot + 16)] = (16, 8)
    trace, hooks = observe_locks(m, arcs, m.sample if isinstance(m, Solver) else 0x3C2530)
    try:
        m.score(formula, owner, 0.25)
    finally:
        for hook in hooks:
            m.uc.hook_del(hook)
    _require(all(m.rq(arc) == 4 and m.u32(arc + 16) == 0 for arc in arcs), "leaked lock or reference")
    _require(m.rd(m.obj + 24, 8) == struct.pack("<d", 0.25), "scorer step")
    [current] = LinuxOracle.buckets(m, functions + 24, 120)
    _require(m.u32(current) == owner, ("wrong formula owner", owner))
    _require(trace.count("sample:PFT") == 1, trace)
    marker = m.rq(current + 32)
    allowed = (HIGH, 2 * HIGH - 1) if isinstance(m, Solver) else (HIGH,)
    _require(
        marker in allowed and m.rq(current + 56) == m.rq(current + 80) == marker,
        ("stale function text or points", hex(marker)),
    )
    _require(m.u32(current + 104) == m.u32(current + 112) == 0, "unexpected tick")
    if isinstance(m, Solver) and not hasattr(m, "none_marker"):
        m.none_marker = marker
        print("Option capacity for None:", hex(marker))
    token = m.rq(current + 16)
    size = 16 * len(tags)
    _require(m.rq(current + 8) == m.rq(current + 24) == len(tags), "wrong token count")
    _require(
        token != m.rq(formula + 8) and m.rd(token, size) == m.rd(m.rq(formula + 8), size), "formula copy"
    )
    if isinstance(m, Solver):
        _require(marker == m.none_marker, "inconsistent None encoding")
        _require(m.blocks == {token: (size, 8)}, ("temporary buffers after score", m.blocks))
        # The retained copy belongs to the synthetic table, outside the call.
        m.frees.clear()
        m.invoke(m.drop_state, current)
        _require(m.frees == [token] and not m.blocks, "wrong formula destructor")
    return m.rd(m.ret, 24), trace
