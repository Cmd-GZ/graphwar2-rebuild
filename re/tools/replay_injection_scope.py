#!/usr/bin/env python3
"""Check replay-player ownership using both Linux clients and their real queues.

Construct each client's 22-module registry and a player over synthetic
GameStateInfo records. Keep time fixed. Trap panics before unwinding, and stop
a frame immediately before the game client starts processing it. No engine,
recording, transport or user data. Paired calls need an unstripped release
player with compatible guest ABI. The default video-enabled build retains the
first checkpoint and the inlined root single-step path. Without video,
compare only injection with the arguments seen in the original single step.
Excludes media encoding.
"""

import argparse
import gc
import hashlib
import struct
from dataclasses import dataclass
from pathlib import Path

from capstone.x86_const import X86_OP_IMM, X86_OP_MEM
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, x86_const
from unicorn.x86_const import UC_X86_REG_RBX as BX

from game_client_oracle import HIGH, START
from linux_oracle import _require as check
from player_client_machine import PlayerRoom
from history_recording_pair import arm_owner, REGISTRY
from room_recorder_pair import RecorderSymbols
from player_machine import AX, DI, SI, DX, CX, IP
from state_callbacks_oracle import Probe as Client

PRIOR = "27cf0da27e616a5a8fc26364a813a0fda835f7b69ab0586b037fd31a4b996af9"
MASK, U32 = (1 << 64) - 1, (1 << 32) - 1
PLAYER = "src/graphwar_replay_player.rs"
CLIENT = "src/graphwar_game_client.rs"
MISSING = ("unwrap", CLIENT, 152, 49)
BORROW = ("exclusive", CLIENT, 140, 22)
CLOCK = ("exclusive", PLAYER, 217, 38)


@dataclass(frozen=True)
class Case:
    name: str
    edges: str
    rows: tuple = ()
    until: int = 0
    op: str = "inject"
    clock: int = 0
    index: int = 0
    paused: bool = False
    busy: str = ""
    panic: tuple | None = None


# T,S = first extra clock/state Rc, t,s = release back to the registry.
# I = interval injection, D = remote dispatch, C = clock counter write,
# P = player tick write, Y = clock base write, Z = freeze, ! = panic entry.
# A nested temporary Rc is deliberately not another first/last transition.
# We separately record both Rc counts at I, D, C and panic entry.
# Input pairs are (file tick, state byte) for GameStateInfo events.
DATA = ((0, 1), (2, 5), (3, 2), (5, 5), (7, 6))
SETUP = ((1, 1),)
WAIT = ((1, 2),)
TESTS = (
    Case("empty", "ITSPYst"),
    Case("empty-catch-up", "ITSCCCPYst", until=3),
    Case("future", "ITSCPYst", SETUP, 1),
    Case("setup", "ITSDCPCPYst", SETUP, 2),
    Case("paused", "ITSDCPCPYZst", SETUP, 2, paused=True),
    Case("play", "ITSDCPDCCPDCPDCCPCPYst", DATA, 6),
    Case("single", "ITSDPCPYZst", DATA, 3, "step", 2, 1, True),
    Case("rewind", "TCISDCPDCCPDCPCCPYsZt", DATA, op="previous", clock=7, index=4),
    Case("next", "ITSDPDCPCCPYstTZt", DATA, op="next", clock=2, index=1),
    Case("next-last", "TZt", DATA, op="next", clock=7, index=4),
    Case("next-paused", "Tt", DATA, op="next", clock=7, index=4, paused=True),
    Case("first", "TCISDCPCCPYsZt", DATA, op="first", clock=7, index=4),
    Case("first-empty", "TCISPYsZt", op="first", clock=7),
    Case("rewind-empty", "TZt", op="previous", clock=7),
    Case("rewind-paused", "Tt", op="previous", clock=7, paused=True),
    Case("frame", "TDSsDSsPt", DATA, op="process", clock=2),
    Case("frame-empty", "TPt", op="process", clock=2),
    Case("wrap", "ITSPYst", op="step", clock=U32),
    Case("state-busy-empty", "ITSPYst", busy="write-state"),
    Case("clock-busy-empty", "ITS!", busy="tick-w", panic=("shared", PLAYER, 234, 28)),
    Case("clock-reader-empty", "ITSP!", busy="tick-r", panic=("exclusive", PLAYER, 239, 22)),
    Case("missing-state", "IT!", busy="state", panic=MISSING),
    Case("missing-state-and-clock-writer", "IT!", busy="state-tick-w", panic=MISSING),
    Case("missing", "I!", SETUP, 2, busy="empty-registry", panic=MISSING),
    Case("registry-writer", "I!", SETUP, 2, busy="registry", panic=("shared", CLIENT, 152, 22)),
    Case("inner-tick-reader", "ITSD!", WAIT, 2, busy="tick-r", panic=BORROW),
    Case("inner-tick-writer", "ITSD!", WAIT, 2, busy="tick-w", panic=("shared", PLAYER, 223, 44)),
    Case("tail-tick-reader", "ITS!", until=2, busy="tick-r", panic=BORROW),
    Case("clock-reader", "ITSD!", SETUP, 2, busy="tick-r", panic=CLOCK),
    Case("clock-writer", "ITSD!", SETUP, 2, busy="tick-w", panic=CLOCK),
)


def clock_cases():
    """Cover all non-injecting clock queries and conflicting navigation borrows."""
    for op in ("next", "previous", "first", "process", "pause", "toggle_pause", "is_paused"):
        for paused in (False, True):
            for busy in ("", "tick-r", "tick-w"):
                if not busy and op in ("next", "previous", "first", "process"):
                    continue  # normal calls covered above
                label = f"{op}-{'paused' if paused else 'running'}-{busy or 'free'}"
                panic = None
                if op == "first":
                    # Even with an empty checkpoint table the clock must be set.
                    panic = ("exclusive", PLAYER, 151, 22)
                elif op == "toggle_pause":
                    if busy:
                        panic = ("exclusive", PLAYER, 244, 22)
                    edges = "TYZt" if paused else "TZt"
                elif op in ("process", "is_paused"):
                    if busy == "tick-w":
                        pos = (78, 40) if op == "process" else (256, 35)
                        panic = ("shared", PLAYER, *pos)
                    edges = "TPt" if op == "process" else "Tt"
                else:
                    line = {"previous": 166, "next": 181, "pause": 249}[op]
                    if busy == "tick-w":
                        panic = ("shared", PLAYER, line, 25)
                    elif busy == "tick-r" and not paused:
                        panic = ("exclusive", PLAYER, line + 1, 26)
                    edges = "Tt" if paused else "TZt"
                yield Case(
                    label,
                    "T!" if panic else edges,
                    op=op,
                    clock=2,
                    paused=paused,
                    busy=busy,
                    panic=panic,
                )


CONTROLS = tuple(clock_cases())


# Only the video build keeps the caller. Check both Option gates and
# release-mode overflow without ever traversing a missing object.
STEP_GATES = (
    Case("no-client", "", op="step", busy="no-client"),
    Case("no-replay", "", op="step", busy="no-replay"),
    Case("neither", "", op="step", busy="neither"),
    Case("cursor-wrap", "ITSCPYst", op="step", busy="max-cursor"),
)


class Stopped(Exception):
    pass


def pack(*args):
    return struct.pack(f"<{len(args)}Q", *args)


def writeq(m, a, v):
    m.wr(a, pack(v & MASK))


class ReplayRoom(RecorderSymbols, PlayerRoom):
    """Keep PlayerRoom's offline host for both mangling schemes."""


def legacy_getters(m, registry, clock, game, *, weak_at=None):
    """Identify erased get_module<T> by the Rc returned for this client's registry."""
    check(m.rq(registry + 16) == 0 and clock != game, "registry or modules")
    wanted = {clock: ("T", "GraphwarTickHandler"), game: ("S", "GraphwarGameStateManager")}
    result = {}
    method, receiver = "::get_module", registry + 24
    if weak_at is not None:
        check(m.rq(weak_at) == registry, "weak registry")
        method, receiver = "::get_module_wk", weak_at
    for pc in m.sites(REGISTRY + method):
        rc = m.invoke(pc, receiver)
        check(m.rq(registry + 16) == 0, "unbalanced registry")
        if not rc:
            continue
        check(rc in m.owners and m.rq(rc) == 2, "unexpected client clone")
        m.wr(rc, pack(1))
        if rc in wanted:
            label, owner = wanted[rc]
            check(m.owners[rc] == owner, "wrong replay module owner")
            check(label not in result.values() and pc not in result, "duplicate replay getter")
            result[pc] = label
    check(sorted(result.values()) == ["S", "T"], "missing replay getter")
    return result


class Run:
    def __init__(self, path: Path | None, data: Case, *, video=False, seed=77):
        self.inline_step = video and data.op == "step"
        self.player = bool(path)
        self.data = data
        m = self.m = ReplayRoom(path, seed) if path else Client(seed)
        self.modules = m.rq(m.client + 64)
        check(m.rq(self.modules + 48) == 22, "registry size")
        self.h = m.managers[1] - 24
        self.s = m.managers[7] - 24
        self.q = m.rq(m.client)
        self.weak = m.rq(self.modules + 8)
        check(m.rq(self.h) == m.rq(self.s) == 1, "manager Rc")
        check(m.rq(self.h + 16) == m.rq(self.s + 16) == 0)
        self.unset = m.u32(self.h + 64)
        check(self.unset in ((10**9, U32) if path else (10**9,)))
        # The two occupied fields of a synthetic Linux backend stand in for
        # self.replay at +0 and self.client at +0x1e0. Move the client inline.
        block = m.alloc(632)
        m.wr(block, pack(2, 1, 0))
        self.obj = block + 24
        m.wr(self.obj, bytes(608))
        self.client = self.obj + 0x1E0
        m.wr(self.client, m.rd(m.client, 72))
        m.client = self.client
        m.handler = self.client + 8
        self.wrap = self.adapter = m.alloc(16)
        m.wr(self.adapter, pack(self.client, 0))
        self.make_player()
        self.trace = []
        self.edges = []
        self.injections = []
        self.backend_borrows = []
        self.dispatches = []
        self.changes = []
        self.lookups = []
        self.panic = None
        self.attach(path)
        self.inject_fault()

    def make_player(self):
        data, m = self.data, self.m
        n = len(data.rows)
        buf = m.alloc(max(80 * n, 16))
        for i, (tick, state) in enumerate(data.rows):
            m.wr(buf + i * 80, struct.pack("<QQ56xII", HIGH + 30, state, tick, 0))
        incoming = m.alloc(24)
        m.wr(incoming, pack(n, buf, n))
        if self.player:
            m.invoke(m.pick("::GraphwarReplayPlayer>::new"), self.obj, incoming)
        else:
            m.invoke_sparse(0x3D6D70, self.obj, incoming)
        check(m.rq(self.obj) == 0 and m.u32(self.obj + 88) == 0)
        check(m.rd(self.obj + 16, 24) == pack(n, buf, n))
        if data.rows == DATA:
            check(m.rq(self.obj + 56) == 3)
            check(m.rd(m.rq(self.obj + 48), 12) == struct.pack("<III", 2, 5, 7))
        if data.index:
            m.wr(self.obj, pack(1, data.index - 1))
        m.wr(self.obj + 88, struct.pack("<I", data.clock))
        m.wr(self.h + 88, struct.pack("<I", data.clock))
        if data.paused:
            m.wr(self.h + 56, m.rd(self.h + 24, 12))
            if data.op == "toggle_pause":
                # A running base two seconds in the past and a non-integral pause.
                for offset, age in ((24, 2_000_000_000), (56, 1_337_000_012)):
                    m.wr(self.h + offset, struct.pack("<QI", *divmod(START - age, 10**9)))

    def attach(self, path):
        m = self.m
        self.process_boundary = None
        self.direct_player = False
        if not path:
            self.entry = {
                "inject": 0x3D61A0,
                "next": 0x3D68B0,
                "previous": 0x3D6BB0,
                "first": 0x3D6A40,
                "process": 0x3D7380,
                "step": 0x3A69B4,
                "toggle_pause": 0x3D6080,
                "pause": 0x3D7270,
                "is_paused": 0x3D7630,
            }
            self.wrap = self.client
            if self.data.op == "step":
                # Enter after command selection. Leave before any engine work.
                root = m.alloc(0x1800)
                writeq(m, root + 0x1668, self.obj - 24)
                m.uc.reg_write(BX, root)
                m.hook(0x3A6A16, lambda u: 0)
            remote = 0x3E2830
            self.own = {0x46AA50: "T", 0x46BE70: "S"}
            self.traps = {
                m.rq(0x9BA878): "shared",
                m.rq(0x9BA6D0): "exclusive",
                m.rq(0x9BA870): "unwrap",
            }
        else:
            remote = m.remote
            self.player_sites()
        watch = {
            self.obj - 8: "backend",
            self.h: "t",
            self.s: "s",
            self.h + 16: "bt",
            self.s + 16: "bs",
            self.h + 24: "Y",
            # Observe the discriminant word. The seconds of None can be untouched.
            self.h + 64: "Z",
            self.modules + 16: "bm",
            self.h + 88: "clock",
            self.obj + 88: "tick",
            self.q + 48: "q",
        }
        for loc, label in watch.items():
            m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=loc, end=loc, user_data=label)
        for pc, f in [(self.entry["inject"], self.inject), (remote, self.dispatch)]:
            m.uc.hook_add(UC_HOOK_CODE, f, begin=pc, end=pc)
        for pc in self.own:
            m.uc.hook_add(UC_HOOK_CODE, self.lookup, begin=pc, end=pc)
        for pc in self.traps:
            m.uc.hook_add(UC_HOOK_CODE, self.stop, begin=pc, end=pc)
        m.uc.ctl_flush_tb()

    def player_sites(self):
        m = self.m

        def methods(owner, name):
            if m.legacy:
                path = arm_owner(owner) + "::" + name
                return [(pc, n) for pc, n in m.symbols if n == path]
            key = "::" + owner + ">::" + name
            return [
                (pc, s)
                for pc, s in m.symbols
                if s.startswith("<gw2_rebuild::")
                and (s.endswith(key) or key + "::<" in s)
                and not s.endswith("}")
            ]

        self.own = legacy_getters(m, self.modules, self.h, self.s) if m.legacy else {
            m.pick(
                "::GraphwarModuleContainer>::get_module::<gw2_rebuild::graphwar_tick_handler::GraphwarTickHandler>"
            ): "T",
            m.pick(
                "::GraphwarModuleContainer>::get_module::<gw2_rebuild::graphwar_game_state_manager::GraphwarGameStateManager>"
            ): "S",
        }
        [(e, s)] = methods("GraphwarReplayPlayer", "inject_events")
        self.entry = {"inject": e, "step": e}
        if m.legacy or s.endswith((">::inject_events", "::graphwar_game_client::GraphwarGameClient>")):
            self.wrap = self.client
        else:
            check(s.endswith("::graphwar_root_node::RootReplayTarget>"), s)
        mode = self.data.op
        if self.inline_step:
            self.find_step(e)
        if mode not in self.entry:
            method = (
                mode
                if mode in ("process", "toggle_pause", "pause", "is_paused")
                else "go_to_" + mode + "_checkpoint"
            )
            # With the adapter gone the optimizer may keep a standalone player method.
            direct = methods("GraphwarReplayPlayer", method)
            if direct:
                [(self.entry[mode], _)] = direct
                self.direct_player = True
            else:
                call = method.replace("_checkpoint", "_replay_checkpoint")
                [(self.entry[mode], _)] = methods("GraphwarBackend", call)
                if mode == "process":
                    [boundary] = [
                        p
                        for p, n in methods("GraphwarGameClient", "process_with")
                        if "process_root_client_frame" in n
                    ]
                    self.process_boundary = False
                    m.uc.hook_add(UC_HOOK_CODE, self.stop_process, begin=boundary, end=boundary)
        self.traps = {
            m.one("core::cell::panic_already_mutably_borrowed"): "shared",
            m.one("core::cell::panic_already_borrowed"): "exclusive",
            m.one("core::option::unwrap_failed"): "unwrap",
        }

    def find_step(self, target):
        """Bracket the unique injection call between the two backend borrow writes."""
        from capstone import CS_ARCH_X86, CS_MODE_64, Cs

        m = self.m
        [start] = {
            pc
            for pc, name in m.symbols
            if "::GraphwarRootNode as " in name and name.endswith("::INode>::process")
        }
        cs = Cs(CS_ARCH_X86, CS_MODE_64)
        cs.detail = True

        def body(pc):
            end = min(p for p, _ in m.symbols if p > pc)
            return list(cs.disasm(m.rd(pc, end - pc), pc))

        def callee(i):
            if i.mnemonic != "call":
                return None
            [op] = i.operands
            if op.type == X86_OP_IMM:
                return op.imm
            if op.type == X86_OP_MEM and i.reg_name(op.mem.base) == "rip":
                return m.relative_slots.get(i.address + i.size + op.mem.disp)
            return None

        def store(i):
            if i.mnemonic != "mov":
                return None
            dst, src = i.operands
            if dst.type == X86_OP_MEM and dst.size == 8 and dst.mem.disp == 16 and not dst.mem.index:
                return i.reg_name(dst.mem.base), src

        # process may leave the root's video capture helper out of line.
        root = "gw2_rebuild::graphwar_root_node::GraphwarRootNode"
        frame = f"<{root}>::capture_video_frame::<{root}>"
        process = body(start)
        helpers = {p for p, name in m.symbols if name == frame} & {callee(i) for i in process}
        [(code, call)] = [
            (block, j)
            for block in [process, *(body(p) for p in helpers)]
            for j, i in enumerate(block)
            if callee(i) == target
        ]
        [(begin, base)] = [
            (i.address, w[0])
            for i in code[max(0, call - 24) : call]
            if (w := store(i))
            if w[1].type == X86_OP_IMM and w[1].imm & MASK == MASK
        ]
        [self.step_end] = [
            i.address + i.size for i in code[call + 1 : call + 6] if (w := store(i)) and w[0] == base
        ]
        self.entry["step"] = begin
        m.uc.reg_write(getattr(x86_const, "UC_X86_REG_" + base.upper()), self.obj - 24)

    def inject_fault(self):
        data, m = self.data, self.m
        if data.busy in ("no-client", "neither"):
            writeq(m, self.client, 0)
        if data.busy in ("no-replay", "neither"):
            writeq(m, self.obj, 2)
        if data.busy == "max-cursor":
            m.wr(self.obj, pack(1, MASK))
        if data.busy == "empty-registry":
            empty = m.alloc(32)
            m.wr(empty, b"\xff" * 32)
            m.wr(self.modules + 24, pack(empty, 0, 0, 0))
        elif data.busy == "registry":
            writeq(m, self.modules + 16, -1)
        elif data.busy == "tick-r":
            writeq(m, self.h + 16, 1)
        if data.busy == "write-state":
            writeq(m, self.s + 16, -1)
        if data.busy.startswith("state"):
            self.omit_state()
        if data.busy.endswith("tick-w"):
            writeq(m, self.h + 16, -1)

    def omit_state(self):
        # Hide just the state manager with a deleted bucket and mirrored control.
        # Keep its allocation live. Do not call any mutating map operation.
        m = self.m
        ctrl = m.rq(self.modules + 24)
        cap = m.rq(self.modules + 32) + 1
        check(cap == 32)
        [i] = [
            i
            for i, b in enumerate(m.rd(ctrl, cap))
            if b < 128 and m.rq(ctrl - (i + 1) * 32 + 16) == self.s
        ]
        m.wr(ctrl + i, b"\xfe")
        if i < 16:
            m.wr(ctrl + cap + i, b"\xfe")
        writeq(m, self.modules + 48, 21)
        check(sum(b < 128 for b in m.rd(ctrl, cap)) == 21)

    def stop_process(self, u, pc, *_):
        check(u.reg_read(SI) == self.client)
        self.process_boundary = True
        raise Stopped()

    def lookup(self, u, pc, *_):
        m = self.m
        check(u.reg_read(DI) == self.modules + 24, "lookup receiver")
        check(m.rq(self.modules + 16) == 1, "unheld registry")
        label = self.own[pc]
        self.lookups.append(label)
        self.trace.append("get:" + label)

    def snapshot(self):
        m = self.m
        return (
            m.rq(self.h),
            m.rq(self.s),
            m.rq(self.modules + 16),
            m.rq(self.h + 16),
            m.rq(self.s + 16),
        )

    def write(self, u, kind, loc, width, value, label):
        self.trace.append(f"{label}={value}")
        if label == "backend":
            self.backend_borrows.append(value & MASK)
        if label in ("t", "s"):
            prior = self.m.rq(loc)
            check(abs(prior - value) == 1, (label, prior, value))
            if prior == 1 or value == 1:
                self.edges.append(label.upper() if value > prior else label)
        if label in ("Y", "Z"):
            self.edges.append(label)
        if label == "tick":
            self.edges.append("P")
        if label == "clock":
            self.edges.append("C")
            self.changes.append((value, self.snapshot()[:3]))

    def inject(self, u, pc, *_):
        a, b, c, d = [u.reg_read(i) for i in (DI, SI, DX, CX)]
        check(
            a == self.obj
            and (d == self.client if self.wrap == self.client else self.m.rq(d) == self.client)
        )
        if self.data.op == "step" and (not self.player or self.inline_step):
            check(self.m.rq(self.obj - 8) == MASK, "backend not held")
        self.edges.append("I")
        self.injections.append((b, c & U32, self.snapshot()))
        self.trace.append(f"I({b},{c & U32})")

    def dispatch(self, u, pc, *_):
        m = self.m
        check(u.reg_read(SI) == self.client and m.rq(u.reg_read(DX)) == self.modules, "remote")
        e = u.reg_read(DI)
        check(m.rq(e) == HIGH + 30)
        pos = m.rq(self.obj + 8)
        check(m.rq(self.obj) == 1 and pos < len(self.data.rows))
        check(m.rd(e + 8, 1)[0] == self.data.rows[pos][1])
        check(m.rq(self.modules + 8) == self.weak + 1, "temporary weak reference")
        self.edges.append("D")
        self.dispatches.append((pos, self.snapshot()))
        self.trace.append(f"D({pos})")

    def stop(self, u, pc, *_):
        m = self.m
        p = u.reg_read(DI)
        ptr, n, line, col = struct.unpack("<QQII", m.rd(p, 24))
        self.panic = self.traps[pc], m.rd(ptr, n).decode(), line, col, self.snapshot()
        self.edges.append("!")
        self.trace.append(f"!{self.traps[pc]}")
        raise Stopped()

    def run(self):
        m = self.m
        d = self.data
        entry = self.entry[d.op]
        if self.inline_step:
            args = ()
        elif d.op == "inject" or (self.player and d.op == "step"):
            args = (self.obj, d.index, d.until, self.wrap)
        elif not self.player or self.direct_player:
            args = (self.obj, self.wrap)
        elif d.op == "process":
            args = (self.obj, self.adapter, self.adapter, self.adapter)
        else:
            args = (self.obj, self.adapter)
        before = m.rd(self.obj, 608) if not d.edges else None
        m.delivered.clear()
        try:
            if self.inline_step:
                # Enter in the middle of the caller with a call-aligned stack.
                m.uc.reg_write(x86_const.UC_X86_REG_RSP, m.STACK_BASE + m.STACK_SIZE - 0x2010)
                m.uc.emu_start(entry, self.step_end, timeout=30_000_000)
                check(m.uc.reg_read(IP) == self.step_end, "incomplete single step")
            else:
                (m.invoke if self.player else m.invoke_sparse)(entry, *args)
        except Stopped:
            pass
        except Exception:
            print("error at", hex(m.uc.reg_read(IP)), self.trace[-24:])
            raise
        if self.process_boundary is not None and not self.panic:
            check(self.process_boundary)
        if d.op == "step" and (not self.player or self.inline_step):
            check(self.backend_borrows == [MASK, 0], self.backend_borrows)
            check(m.rq(self.obj - 8) == 0)
            if before is not None:
                check(m.rd(self.obj, 608) == before, "changed backend without a step")
        if d.op == "is_paused" and not self.panic:
            check((m.uc.reg_read(AX) & 0xFF) == int(d.paused), d.name)
        if not self.panic:
            check(m.rq(self.modules + 8) == self.weak, "leaked weak reference")

        def time_at(p):
            sec, nsec = struct.unpack("<QI", m.rd(p, 12))
            return None if nsec == self.unset else sec * 10**9 + nsec

        return dict(
            times=(time_at(self.h + 24) - START, time_at(self.h + 40), time_at(self.h + 56)),
            edges="".join(self.edges),
            result=(
                m.rq(self.obj + 8) if m.rq(self.obj) == 1 else None,
                m.u32(self.obj + 88),
                m.u32(self.h + 88),
                m.rd(self.s + 312, 1)[0],
                m.u32(self.h + 64) != self.unset,
                m.rq(self.q + 48),
                m.rq(self.q + 72),
                [struct.unpack_from("<Q", x)[0] - HIGH for x in m.delivered],
            ),
            panic=self.panic,
            injections=self.injections,
            dispatches=self.dispatches,
            changes=self.changes,
            lookups="".join(self.lookups),
            # With no events, also compare the clock borrow transitions.
            borrows=[e for e in self.trace if e.startswith("bt=")] if d in CONTROLS else [],
            trace=" ".join(self.trace),
            end=self.snapshot(),
        )


def verify(t, x):
    name = t.name
    check(x["edges"] == t.edges, (name, x["edges"]))
    if t.op == "inject" and t.busy not in ("registry", "empty-registry"):
        check(x["lookups"].startswith("TS"), (name, x["lookups"]))
    check((x["panic"] and x["panic"][:4]) == t.panic, (name, x["panic"]))
    if not x["panic"]:
        check(x["end"][:4] == (1, 1, 0, int(t.busy == "tick-r")), (name, x["end"]))
        check(x["end"][4] == (MASK if t.busy == "write-state" else 0))
        if t.op == "toggle_pause" and t.paused:
            check(x["times"] == (-662_999_988, 0, None), (name, x["times"]))
        else:
            check(x["times"][0] == -x["times"][1])
    for pos, refs in x["dispatches"]:
        expected = (2, 1) if t.op == "process" else ((3, 2) if t.op in ("previous", "first") else (2, 2))
        check(refs[:3] == (*expected, 0), (name, pos, refs))
    if t.op == "step":
        expected = [(t.index, (t.clock + 1) & U32)] if t.edges else []
        check([(start, end) for start, end, _ in x["injections"]] == expected)
    if t.op in ("previous", "first"):
        check(all(r[:2] == (2, 1) for _, _, r in x["injections"]))
    if name in ("inner-tick-reader", "tail-tick-reader"):
        check(x["panic"][-1] == (3, 2, 0, 1, 0))
    if name == "setup":
        check(x["result"] == (0, 2, 2, 1, False, 0, 0, [30, 0]))
        check(x["changes"] == [(1, (2, 2, 0)), (2, (3, 2, 0))])
    if name == "frame":
        check(x["result"] == (1, 2, 2, 5, False, 2, 0, []))


def run(path, tests, trace, *, video=False):
    cases = {}
    for t in tests:
        instance = Run(path, t, video=video)
        x = instance.run()
        if not path:
            verify(t, x)
        if trace:
            print(t.name, x)
        else:
            print(t.name, x["edges"], x["result"][:7], (x["panic"] or ())[:4])
        cases[t.name] = x
        del instance
        gc.collect()
    return cases


def compare(original, cases, old):
    changed = []
    boundaries = []
    final = []
    for name, actual in cases.items():
        ref = original[name]
        if actual["result"] != ref["result"] or actual["times"] != ref["times"]:
            final.append(name)

        def site(x):
            p = x["panic"]
            return p and p[:2]

        if site(actual) != site(ref):
            boundaries.append(name)
        diffs = [
            k
            for k in (
                "result",
                "times",
                "edges",
                "dispatches",
                "injections",
                "changes",
                "end",
                "borrows",
            )
            if ref[k] != actual[k]
        ]
        if site(actual) != site(ref) or ((actual["panic"] or ())[-1:] != (ref["panic"] or ())[-1:]):
            diffs.append("panic")
        if diffs:
            changed.append(name)
            if not old:
                for k in diffs:
                    print(name, k, ref[k], "vs", actual[k])
    print("final fields differ", len(final), final)
    print("panic entry class or file differs", len(boundaries), boundaries)
    print("all checks combined", len(changed), "differences out of", len(cases), "cases")
    controls = {"next-paused", "rewind-paused"}
    check(changed == ([k for k in cases if k not in controls] if old else []), changed)
    if old:
        check(final == ["missing", "registry-writer"], final)
        check(
            boundaries
            == [
                "missing-state",
                "missing-state-and-clock-writer",
                "missing",
                "registry-writer",
                "inner-tick-reader",
            ],
            boundaries,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--previous", type=Path, help="Pinned old Linux player for negative controls")
    parser.add_argument(
        "--player", type=Path, help="Unstripped release player with compatible guest ABI"
    )
    parser.add_argument(
        "--video", type=Path, help="Video-enabled release player, including the first checkpoint"
    )
    parser.add_argument("--trace", action="store_true", help="Include all watched Rc and RefCell writes")
    parser.add_argument(
        "--injection-only",
        action="store_true",
        help="Limit paired runs to injection and single-step arguments",
    )
    opts = parser.parse_args()
    if opts.injection_only and opts.video:
        parser.error("--video must also exercise navigation")
    if not __debug__:
        raise SystemExit("Run without -O for upstream machine checks")
    check(len({t.name for t in TESTS}) == len(TESTS) == 30)
    all_tests = TESTS + CONTROLS + STEP_GATES
    check(len({t.name for t in all_tests}) == len(all_tests) == 68)
    ref = run(None, all_tests, opts.trace)
    print(
        "Linux replay owner scopes",
        len(ref),
        "cases including",
        sum(t.panic is not None for t in all_tests),
        "controlled panic entries",
    )
    paired = [
        t
        for t in TESTS
        if t.op
        in (
            ("step", "inject")
            if opts.injection_only
            else ("step", "inject", "next", "previous", "process")
        )
    ]
    for path, old in ((opts.previous, True), (opts.player, False)):
        if path:
            if old:
                check(
                    hashlib.sha256(path.read_bytes()).hexdigest() == PRIOR,
                    "unknown negative-control build",
                )
            selection = (
                paired
                if old or opts.injection_only
                else paired + [t for t in CONTROLS if t.op not in ("first", "pause")]
            )
            compare(ref, run(path, selection, opts.trace), old)
    if opts.video:
        compare(ref, run(opts.video, all_tests, opts.trace, video=True), False)


if __name__ == "__main__":
    main()
