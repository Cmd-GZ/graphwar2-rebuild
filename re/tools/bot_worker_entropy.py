#!/usr/bin/env python3
"""Compare the Linux bot's first seed, generation checks and actual answers.

Use --check --player <unstripped Linux release .so>. Only use --expect-eager
to reproduce the earlier eager-seeding defect. The two Unicorn guests use
separate name and worker TLS. No live network or game threads are needed.

The fixed-clock cases control the readings at each generation boundary. The
latency cases charge identical artificial costs for each generation's first
coarse score and either a seed request or a worker RNG handle acquisition.
The injected costs test sensitivity to call order. Real latency is unknown.
For empty vectors the probe stops after successful send, before Tick unwraps.
JSON timelines record event, simulated nanoseconds and ELF RVA. For RNG,
entropy and clock calls the RVA is the return address. For an inlined worker,
the worker event denotes entry into the Rust thread closure containing it.
"""

import argparse
from dataclasses import dataclass
import gc
from hashlib import sha256
import json
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_X86, CS_MODE_64

from computer_player_oracle import ComputerPlayer
from evolution_search_oracle import RETURNS, Search
from linux_oracle import LinuxOracle, SHA256, _require as check, emu
from owner_drop_oracle import player_image
from player_machine import BotLaunch, BotResultSend, TCP_HANDLER, module_getter, worker_entry
from player_machine import AX, DI, DX, Machine, SI, SP
from scoring_inputs import HIGH, ScoringInputs

LIMIT = 25_000_000_000
U64 = 2**64 - 1
X = ((0, 0.0),)
FOLD = ((3, 0.0), (17, 3.0), (17, 3.0))
REVERSED = bytes(reversed(range(32)))
BOT = "::GraphwarComputerPlayerManager>::"
AI = "::GraphwarFunctionEvolutionator>::"
JOIN = "<std::thread::lifecycle::JoinInner<()>>::join"
pack = struct.pack


@dataclass(frozen=True)
class Case:
    name: str
    mode: int
    level: int
    initial: tuple | None = None
    slots: int = 2
    per: int = 5
    parent: tuple | None = None
    thin: bool = False
    seed: bytes = REVERSED
    generation_ns: int | None = None
    seed_ns: int = 0
    lookup_ns: int = 0

    @property
    def schedule(self):
        return ((0,), (0, LIMIT + 1), (0, LIMIT, LIMIT + 1), (0, LIMIT + 1))[self.level]


def cases(eager=False):
    for level, key in enumerate(("zero", "expired", "exact")):
        yield Case("normal_empty_" + key, 0, level, slots=1, per=2)
        yield Case("normal_previous_" + key, 0, level, slots=1, per=1, parent=X)
        yield Case("diff_some_empty_" + key, 1, level, ())
        yield Case("diff_some_fold_" + key, 1, level, FOLD)
        yield Case("diff_none_" + key, 1, level)
    yield Case("normal_previous_mutate", 0, 2, slots=1, per=2, parent=X)
    yield Case(
        "normal_previous_fine_miss",
        0,
        2,
        slots=1,
        per=1,
        parent=((17, 0.0),),
        thin=True,
    )
    yield Case("diff_single_slot", 1, 2, X, slots=1)
    yield Case("diff_none_other_seed", 1, 0, seed=b":" * 32)
    yield Case("diff_some_other_seed", 1, 0, FOLD, seed=b":" * 32)
    yield Case("normal_ui_expired", 0, 3, slots=10)
    yield Case("diff_ui_expired", 1, 3, (), slots=10)
    for name, ns, delta in (
        ("boundary", 1, 0),
        ("free_seed", 0, 0),
        ("below", 1, -1),
        ("above", 1, 1),
    ):
        yield Case(
            name,
            1,
            3,
            FOLD,
            10,
            seed=b"\x03" * 32,
            generation_ns=LIMIT + delta,
            seed_ns=ns,
        )
    if not eager:
        # With this seed the original acquires 177 handles by the second
        # time check. Charge each lookup, including normal-sample retries.
        for name, delta in (("below", -5), ("exact", 0), ("above", 1)):
            yield Case(
                "lookup_" + name,
                1,
                3,
                FOLD,
                10,
                seed=b"\x03" * 32,
                generation_ns=LIMIT - 177 + delta,
                lookup_ns=1,
            )


class Symbols:
    pick = Machine.pick
    sites = Machine.sites
    one = Machine.one

    def __init__(self, path):
        self.path = path
        image, self.symbols = player_image(path)
        self.sha = sha256(image.data).hexdigest()

    def launcher(self):
        return BotLaunch(self)

    def sender(self, image):
        return BotResultSend(image, self)

    def worker_site(self, suffix):
        return worker_entry(self, suffix)

    def manager_site(self, key):
        name = "::GraphwarModuleContainer>::get_module_wk::<"
        matches = {
            pc
            for pc, n in self.symbols
            if name in n and n.endswith("::Graphwar" + key + ">")
        }
        check(len(matches) == 1, (key, matches))
        return matches.pop()

    def returns(self, guest, entry):
        end = min(pc for pc, _ in self.symbols if pc > entry)
        code = Cs(CS_ARCH_X86, CS_MODE_64).disasm_lite(
            guest.rd(entry, end - entry), entry
        )
        sites = [pc for pc, _, op, _ in code if op == "ret"]
        check(sites, ("missing ret", hex(entry)))
        return sites


class Trial:
    """The host supplies a fixed board, OS services, launch and join."""

    decode = Search.decode
    evaluation = Search.evaluation

    def site(self, original, suffix):
        if not self.sym:
            return original
        if original in (0x47A300, 0x51B440, 0x51D080):
            return self.sym.worker_site(suffix)
        return self.sym.pick(suffix)

    def module(self, original, key, rc, client=None):
        receiver = None

        def lookup(uc):
            if receiver is not None:
                check(uc.reg_read(DI) == receiver, "bot request module lookup")
            self.wq(rc, self.rq(rc) + 1)
            return rc

        if self.sym and client is not None:
            original, receiver = module_getter(self.sym, TCP_HANDLER, self.rq(client + 64), client)
        elif self.sym:
            original = self.sym.manager_site(key)
        self.hook(original, lookup)

    def getrandom(self, uc):
        check(uc.reg_read(DI) == 318)
        return self.entropy(uc, SI, DX)

    def entropy(self, uc, buffer, size):
        n = uc.reg_read(size)
        check(n in (0, 32), n)
        if n:
            if self.running:
                check(self.return_ptr is None, "seed during scoring")
                self.seed_after_scores = len(self.scores)
                self.elapsed += self.case.seed_ns
                self.mark("seed", self.rq(uc.reg_read(SP)))
                seed = self.case.seed
            else:
                self.name_seeds += 1
                seed = (
                    self.case.seed
                    if self.case.generation_ns is not None
                    else bytes(range(32))
                )
            self.wr(uc.reg_read(buffer), seed)
        return n

    def spawn(self, uc):
        p = self.launcher.job(self, uc) if self.sym else self.rq(uc.reg_read(SP) + 8)
        c = self.case
        check(self.job is None and self.rq(p + 32) == len(self.mask))
        check(self.rd(self.rq(p + 24), len(self.mask)) == self.mask)
        for i, key in enumerate(("PlanePos", "Life", "Turn", "Function", "Team")):
            check(self.rq(p + 64 + 8 * i) == self.arcs["Graphwar" + key + "Manager"])
        check(
            struct.unpack("<6IBB", self.rd(p + 104, 26))
            == (7, 101, c.level, c.slots, c.per, 5, c.mode, 0)
        )
        self.job = self.alloc(136)
        self.wr(self.job, self.rd(p, 136))
        if self.sym:
            check(self.rq(p) == 1, "bot list sender")
            self.channel = self.rq(p + 8)
        self.wr(uc.reg_read(DI), pack("<3Q", 7, 0, 0))
        return uc.reg_read(DI)

    def join(self, uc):
        self.joins.append(self.rq(uc.reg_read(DI)))
        return 0

    def individual(self, p):
        return [Search.decode(self, p), Search.evaluation(self, p + 24)]

    def event(self, addr):
        return self.rd(addr, 72)

    def drain(self):
        events = []
        for raw in self.queued():
            event = self.alloc(72)
            self.wr(event, raw)
            events.append(event)
        self.wq(self.queue + 48, 0)
        return events

    def dispatch(self):
        """Drive the level-3 request and parse the two '3+3' FunctionInfo strings."""
        client, conn, players, state = (
            self.alloc(72),
            self.rc(128),
            self.rc(128),
            self.rc(512),
        )
        tick, fm, mods, qslot = self.rc(128), self.rc(128), self.rc(96), self.alloc(8)
        self.wq(qslot, self.queue)
        self.wq(client, self.queue)
        self.wq(client + 64, mods)
        self.wq(fm + 32, self.queue)
        self.wq(fm + 48, self.arcs["GraphwarFunctionManager"])
        self.wr(tick + 88, pack("<I", 100))
        self.wr(state + 312, b"\1")
        self.wr(conn + 24, pack("<II", 1, 10))
        self.table(players + 48, [pack("<II", 224, 10), pack("<II", 225, 20)])
        self.module(0x46B180, "ClientConnectionHandler<std::net::tcp::TcpStream>", conn, client)
        for pc, key, rc in (
            (0x46D8C0, "PlayerManager", players),
            (0x46C7C0, "GameStateManager", state),
            (0x46C5A0, "ComputerPlayerManager", self.manager - 24),
            (0x46D040, "TickHandler", tick),
            (0x46E9C0, "FunctionManager", fm),
        ):
            self.module(pc, key, rc)

        def new_player(uc):
            check((uc.reg_read(DI), uc.reg_read(SI)) == (state + 24, 10))
            uc.reg_write(DX, 7)
            return 1

        soldiers = []

        def add_soldier(uc):
            check(uc.reg_read(DI) == state + 24)
            soldiers.append(uc.reg_read(SI) & 0xFFFFFFFF)

        self.hook(
            self.site(0x4739C0, "::GraphwarGameStateManager>::request_new_player"),
            new_player,
        )
        self.hook(
            self.site(0x474A10, "::GraphwarGameStateManager>::add_soldier_to_player"),
            add_soldier,
        )
        remote = "::GraphwarRemoteEventHandler>::"
        request = self.site(
            0x3DEE00, remote + "handle_client_remote_event::<std::net::tcp::TcpStream>"
        )
        broadcast = self.site(0x3E2830, remote + "handle_server_remote_event")
        self.invoke_sparse(
            self.site(0x516970, "::GraphwarGameClient>::request_add_bot"), client, 3
        )
        [req] = self.drain()
        check(self.rd(req, 16) == pack("<QII", HIGH + 9, 10, 3))
        self.invoke_sparse(request, 10, req, self.alloc(1024), qslot, mods)
        [added] = self.drain()
        check(
            self.rd(added, 20) == pack("<QIII", HIGH + 10, 10, 7, 3)
            and soldiers == [7, 7]
        )
        self.invoke_sparse(broadcast, added, qslot, mods)
        self.profile()
        expr = self.alloc(72)
        self.wr(
            expr,
            pack("<Q", HIGH + 35)
            + self.vector(3, b"3+3")
            + self.vector(3, b"3+3")
            + pack("<I", 101),
        )
        self.invoke_sparse(broadcast, expr, qslot, mods)
        [info] = self.drain()
        check(self.rq(info) == HIGH + 35 and self.u32(info + 56) == 101)
        [cell] = self.buckets(self.arcs["GraphwarFunctionManager"] + 24, 120)
        check(
            self.u32(cell) == 101
            and Search.decode(self, cell + 8)
            == [3, "4008000000000000", "4008000000000000"]
        )

    def profile(self):
        check([self.rq(p) - HIGH for p in self.drain()] == [59, 50, 52, 54, 66])

    def mark(self, name, pc):
        self.timeline.append((name, self.elapsed, hex(pc)))

    def clock(self, uc):
        check(uc.reg_read(DI) == 1)
        pc = self.rq(uc.reg_read(SP))
        if not self.in_search:
            self.mark("preclock", pc)
        else:
            if self.case.generation_ns is None:
                self.elapsed = self.case.schedule[len(self.times)]
            self.mark("clock" + str(len(self.times)), pc)
            self.times.append(self.elapsed)
            self.lookups_at_clock.append(self.lookups)
        seconds, ns = divmod(self.elapsed, 10**9)
        self.wr(uc.reg_read(SI), pack("<QQ", 123 + seconds, ns))
        return 0

    def rng_enter(self, uc, pc):
        if self.running and self.lookups == 0:
            self.mark("rng", self.rq(uc.reg_read(SP)))
        self.lookups += 1
        if self.running:
            self.elapsed += self.case.lookup_ns

    def rng_return(self, uc, pc):
        ptr = uc.reg_read(AX)
        if self.running:
            check(ptr != self.name_rng)
            if self.lookups == 1:
                check(self.rq(ptr + 0x110) == 64 and self.rq(ptr + 0x140) == 0)
                self.worker_rng = ptr
            check(self.worker_rng == ptr)
        else:
            self.name_rng = ptr

    def search(self, uc, pc):
        check(not self.in_search)
        self.in_search = True
        self.mark("search", pc)

    def score(self, uc, pc):
        check(len(self.times) >= 2 and self.return_ptr is None)
        self.return_ptr = uc.reg_read(DI)
        step = self.xmm_get(0)
        self.scores.append([step, Search.decode(self, uc.reg_read(DX))])
        if step == 0.5:
            # A generation is counted only if real scoring begins. Each
            # completed group must contain exactly the expected coarse scores.
            if len(self.groups) < len(self.times) - 1:
                check(len(self.groups) == len(self.times) - 2)
                self.groups.append(0)
                self.elapsed += self.case.generation_ns or 0
                self.mark("first_coarse", pc)
            self.groups[-1] += 1

    def scored(self, uc, pc):
        check(self.return_ptr is not None)
        self.scores[-1].append(Search.evaluation(self, self.return_ptr))
        self.return_ptr = None

    def send_result(self, uc, pc):
        check(self.sent is None)
        if self.sym:
            self.send.check_args(self, uc, self.channel)
        self.mark("send", pc)
        self.out = uc.reg_read(DI)
        Search.send_population(self, uc, pc)
        ptr = self.worker_rng
        self.words = (
            0 if not ptr else (self.rq(ptr + 0x140) - 4) * 16 + self.rq(ptr + 0x110)
        )

    def sent_result(self, uc, pc):
        if self.sym:
            self.send.check_result(self, self.out)
        else:
            check(self.rq(self.out) == HIGH)
        self.delivered = True

    def observe(self):
        rng = self.site(0x750180, "rand::rngs::thread::thread_rng")
        slow = self.site(
            0x74FC20,
            "::<rand::rngs::thread::THREAD_RNG_KEY::__rust_std_internal_init_fn>",
        )
        score = self.site(0x51A750, AI + "score_function")
        self.trace(rng, self.rng_enter)
        self.trace(slow, lambda _, pc: self.mark("init", pc) if self.running else None)
        self.trace(
            self.site(0x47A300, BOT + "computer_function_thread"),
            lambda _, pc: self.mark("worker", pc),
        )
        self.trace(self.site(0x51EB90, AI + "new"), lambda _, pc: self.mark("new", pc))
        mode = self.case.mode
        self.trace(
            self.site(
                (0x51B440, 0x51D080)[mode],
                AI + "calculate_functions" + ("_old" if mode else ""),
            ),
            self.search,
        )
        self.trace(score, self.score)
        if self.sym:
            self.send = self.sym.sender(self)
            self.trace(self.send.entry, self.send_result)
            self.trace(self.send.after, self.sent_result)
        else:
            self.trace(0x3F27D0, self.send_result)
            self.trace(0x47A43B, self.sent_result)
        for entry, refs, handler in (
            (rng, (0x7501A9,), self.rng_return),
            (score, RETURNS, self.scored),
        ):
            for pc in self.sym.returns(self, entry) if self.sym else refs:
                self.trace(pc, handler)

    def setup(self, case):
        self.case = case
        self.running = self.in_search = self.delivered = False
        self.job = self.return_ptr = self.sent = self.worker_rng = None
        self.name_seeds = self.elapsed = self.lookups = 0
        self.lookups_at_clock = []
        self.seed_after_scores = None
        self.timeline, self.joins, self.times, self.groups, self.scores = (
            [],
            [],
            [],
            [],
            [],
        )
        self.bind_function_math()
        Search.prepare(self, case.initial if case.generation_ns is None else None)
        self.observe()
        if case.generation_ns is not None:
            self.dispatch()
        else:
            self.invoke_sparse(
                self.site(0x478FC0, BOT + "add_computer_player"),
                self.manager,
                7,
                case.level,
                case.slots,
                case.per,
                5,
            )
            self.profile()
        if case.thin:
            self.table(
                self.arcs["GraphwarPlanePosManager"] + 24,
                [
                    pack("<I4xddd", 101, 0.0, 0.0, 0.45),
                    pack("<I4xddd", 102, 0.998046875, 0.0, 0.001),
                ],
            )
        event = self.alloc(72)
        self.wr(self.mode, bytes([case.mode]))
        self.wr(event, pack("<QII", HIGH + 43, 7, 101))
        self.invoke_sparse(
            self.site(0x479520, BOT + "handle_turn_info_event"), self.manager, event
        )
        check(self.job and self.name_seeds == 1 and self.rq(self.name_rng + 0x110) == 2)
        if case.parent is not None:
            self.wr(
                self.job + 40,
                self.vector(
                    1, self.tokens(case.parent) + pack("<ddII", 0.0, 1.0, 2, 3)
                ),
            )
        if case.thin:
            self.wr(self.rq(self.job + 24), b"\xff" * 600000)

    def execute(self):
        main_tls = self.rd(emu.TLS, 0x4000)
        self.wr(emu.TLS, bytes(0x4000))
        if self.sym:
            self.hash_keys()
        self.running, self.lookups = True, 0
        try:
            self.invoke_sparse(
                self.worker, self.job, stack=emu.STACK + emu.STACK_SZ - 0x1008
            )
        finally:
            self.wr(emu.TLS, main_tls)
            self.running = False
        check(
            self.rq(self.name_rng + 0x110) == 2 and self.rq(self.name_rng + 0x140) == 4
        )
        check(self.in_search and self.delivered and self.return_ptr is None)

    def receive(self):
        # Stop before Tick would unwrap the first element of an empty vector.
        if not self.sent:
            return None
        event = self.alloc(72)
        self.wr(event, pack("<QII", HIGH, 1, 0))
        self.invoke_sparse(
            self.site(0x4785F0, BOT + "handle_tick"), self.manager, event
        )
        update, fire = self.drain()
        check(
            self.rq(update) == HIGH + 34
            and self.rq(fire) == HIGH + 32
            and self.joins == [7]
        )
        text = self.rd(self.rq(update + 16), self.rq(update + 24)).decode()
        return [[34, self.u32(update + 32), text], [32, self.u32(fire + 8)]]

    def run(self, case):
        self.setup(case)
        self.execute()
        check(
            all(n == case.slots * (1 if case.mode else case.per) for n in self.groups),
            self.groups,
        )
        checks = [t - self.times[0] for t in self.times[1:]]
        check(len(self.groups) == sum(t <= LIMIT for t in checks))
        check(len(checks) == min(case.level, len(self.groups) + 1))
        check(bool(self.sent) == bool(case.mode or case.parent or self.groups))
        posted = self.receive()
        names = [name for name, _, _ in self.timeline]
        count = names.count("seed")
        check(
            count in (0, 1)
            and count == names.count("rng") == names.count("init") == bool(self.lookups)
        )
        phase = "none"
        if count:
            i = names.index("rng")
            check(names[i : i + 3] == ["rng", "init", "seed"])
            if i == 0:
                phase = "before_worker"
            elif i < names.index("clock0"):
                phase = "before_clock"
            elif self.seed_after_scores:
                phase = "after_score"
            else:
                phase = "before_score"
        return dict(
            timeline=self.timeline,
            seed_bytes=count * 32,
            lookups=self.lookups,
            lookups_at_clock=self.lookups_at_clock,
            phase=phase,
            words=self.words,
            seed_after_scores=self.seed_after_scores,
            checks_ns=checks,
            generations=len(self.groups),
            scored=len(self.scores),
            scores=self.scores,
            population=self.sent,
            posted=posted,
        )


class Original(Trial, ComputerPlayer):
    sym = None
    worker = 0x438780

    def __init__(self):
        super().__init__()
        self.row, self.callbacks, self.prints = {}, [], []
        check(self.rq(0x9BB290) == 0x750180)

    def publish(self, uc, pc):
        # The inherited callback only accepts a subset of tags. Read the actual
        # queue in drain() instead, including both remote-event dispatchers.
        pass


class Player(Trial, ScoringInputs, LinuxOracle):
    def __init__(self, sym):
        self.sym = sym
        previous = emu.SO
        try:
            emu.SO = str(sym.path)
            emu.Emu.__init__(self)
        finally:
            emu.SO = previous
        check(sha256(self.data).hexdigest() == sym.sha)
        self.launcher = sym.launcher()
        self.worker = self.launcher.thread
        self.hash_key = sym.pick("::BuildHasher>::hash_one::<&u32>")
        self.keys = sym.pick(
            "::RandomState>::new::KEYS::{K#0}::{closure#1}::__RUST_STD_INTERNAL_VAL"
        )
        check(0 < self.keys < 0x4000 - 17)
        self.hash_keys()
        empty = self.alloc(16)
        self.wr(empty, bytes([255]) * 16)
        self.empty = pack("<4Q", empty, 0, 0, 0)
        self.manager = self.rc(72) + 24
        self.queue = self.rc(64)
        self.wr(self.queue + 24, pack("<7Q", 0, 8, 0, 0, 0, 8, 0))
        self.wq(self.manager + 8, self.queue)
        self.wr(self.manager + 24, self.empty + pack("<QQ", 12345, 45678))
        self.hook(self.launcher.entry, self.spawn)
        self.arcs = {}
        self.mask = bytes(range(256)) * 2343 + bytes(range(192))
        for key, off in (
            ("Obstacle", 48),
            ("PlanePos", 40),
            ("Life", 40),
            ("Turn", 48),
            ("Function", 48),
            ("Team", 48),
            ("Mode", 0),
        ):
            rc = self.rc(64)
            self.module(None, key + "Manager", rc)
            if not off:
                self.mode = rc + 50
                continue
            arc = self.rc(128)
            self.wq(rc + off, arc)
            self.arcs["Graphwar" + key + "Manager"] = arc
            if key == "Obstacle":
                self.wr(arc + 24, self.vector(len(self.mask), self.mask))
        thread = self.rc(64)
        self.wq(thread + 16, 7)
        self.hook(sym.one("std::thread::current::current"), lambda _: thread)
        for pc in sym.sites(JOIN):
            self.hook(pc, self.join)
        hooks = {
            "syscall": self.getrandom,
            "getrandom": lambda uc: self.entropy(uc, DI, SI),
        }
        for pc, name in self.imports.copy().items():
            if name in hooks or name in (
                "__cxa_thread_atexit_impl",
                "pthread_atfork",
                "__register_atfork",
            ):
                del self.imports[pc]
                self.hook(pc, hooks.get(name, lambda _: 0))

    def hash_keys(self):
        self.wr(emu.TLS + self.keys, pack("<QQB", 12349, 45678, 1))

    def state(self, owner, tags):
        return (
            pack("<I4x", owner) + self.tokens(tags) + pack("<Q16x", U64) * 3 + bytes(16)
        )


def verify(c, original, player, eager):
    """Check the controls even when the caller expects the historical mismatch."""
    if c.mode and c.initial is None:
        phase = "before_clock"
    elif c.name == "normal_empty_exact":
        phase = "before_score"
    elif c.generation_ns is not None or c.name in (
        "diff_some_empty_exact",
        "diff_some_fold_exact",
        "normal_previous_mutate",
        "normal_previous_fine_miss",
    ):
        phase = "after_score"
    else:
        phase = "none"
    check(original["phase"] == phase and bool(original["words"]) == (phase != "none"))
    check(
        player["phase"] == ("before_worker" if eager else phase),
        (c.name, phase, player["phase"]),
    )
    if phase == "before_score":
        check(original["checks_ns"][0] == LIMIT)
    if phase == "after_score":
        check(original["seed_after_scores"] == (2 if c.thin else 1))
    if not eager:
        def events(r):
            return [(k, t) for k, t, _ in r["timeline"]]

        check(not any(k == "preclock" for k, _, _ in original["timeline"]))
        check(events(original) == events(player), "seed or clock order")
        check(original["seed_after_scores"] == player["seed_after_scores"])
        for key in ("seed_bytes", "words", "lookups", "lookups_at_clock"):
            check(
                original[key] == player[key], (c.name, key, original[key], player[key])
            )
    if c.generation_ns is None:
        check(original["checks_ns"] == player["checks_ns"] == list(c.schedule[1:]))
    else:
        for r, early in ((original, False), (player, eager)):
            charge = 0 if early else c.seed_ns
            checks = [0, c.generation_ns + charge + c.lookup_ns * 177]
            if checks[1] <= LIMIT:
                checks.append(2 * c.generation_ns + charge + c.lookup_ns * 332)
            check(r["checks_ns"] == checks)
            count = len(checks) - 1
            check(r["generations"] == count and r["scored"] == 11 * count)
            check(r["posted"] == [[34, 7, "6.00" if count == 1 else "-0.29"], [32, 7]])
            check(r["seed_after_scores"] == (0 if early else 1))
    if eager and c.name == "boundary":
        check(original["scores"] == player["scores"][:11])
        check(
            original["population"] != player["population"]
            and original["posted"] != player["posted"]
        )
    else:
        for key in ("generations", "scores", "population", "posted"):
            check(original[key] == player[key], (c.name, key))
        if eager:
            # The earlier u64 source could retain a spare high word.
            check(player["words"] - original["words"] in (0, original["words"] % 2))


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument("--player", type=Path, required=True)
    ap.add_argument(
        "--expect-eager",
        action="store_true",
        help="require the pre-fix mismatch and all negative controls",
    )
    ap.add_argument(
        "--json",
        type=Path,
        help="write full timelines, score bits, populations and queued events",
    )
    args = ap.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O for upstream oracle checks")
    symbols = Symbols(args.player)
    print(f"Linux reference {SHA256}\nLinux player {symbols.sha}")
    rows = {}
    for c in cases(args.expect_eager):
        gc.collect()
        try:
            o, p = Original().run(c), Player(symbols).run(c)
            verify(c, o, p, args.expect_eager)
        except Exception as exc:
            raise RuntimeError(f"failed {c.name}") from exc
        rows[c.name] = dict(
            inputs={**vars(c), "seed": c.seed.hex()}, original=o, player=p
        )
        line = (
            f"{c.name} seed={o['phase']}/{p['phase']} u32={o['words']}/{p['words']} "
            f"generations={o['generations']}/{p['generations']} scores={o['scored']}/{p['scored']}"
        )
        if c.generation_ns is not None:
            line += f" next_ns={o['checks_ns'][1]}/{p['checks_ns'][1]} posted={o['posted']}/{p['posted']}"
        print(line, flush=True)
    for key in ("original", "player"):
        pop = {name: r[key]["population"] for name, r in rows.items()}
        check(pop["diff_none_zero"] != pop["diff_none_other_seed"])
        check(pop["diff_some_fold_zero"] == pop["diff_some_other_seed"])
    fixed = [r for r in rows.values() if r["inputs"]["generation_ns"] is None]
    extra = sum(r["original"]["seed_bytes"] < r["player"]["seed_bytes"] for r in fixed)
    odd = sum(r["original"]["words"] != r["player"]["words"] for r in fixed)
    answers = sum(
        r["original"]["posted"] != r["player"]["posted"] for r in rows.values()
    )
    check(
        extra == (13 if args.expect_eager else 0)
        and odd == (8 if args.expect_eager else 0)
        and answers == int(args.expect_eager)
    )
    if args.json:
        result = dict(
            reference_sha256=SHA256,
            player_sha256=symbols.sha,
            expect_eager=args.expect_eager,
            cases=rows,
        )
        args.json.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(
        f"PASS {len(fixed)} fixed-clock cases (extra seeds={extra}, odd u32 cursor differences={odd}), "
        f"{len(rows) - len(fixed)} synthetic latency cases (changed answers={answers})"
    )


if __name__ == "__main__":
    main()
