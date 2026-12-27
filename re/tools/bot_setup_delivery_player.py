#!/usr/bin/env python3
"""Hold one optimized Linux bot result across Setup in a real client and room.

The server consumes manual ticks and the client uses its live frame path.
The only scheduled worker is the first turn's actual Rust closure. The host
captures the launch, supplies a synthetic join handle, and intercepts join
or retirement of that handle. Rust performs both ends of the channel, the
search and all event and wire processing in two independent Unicorn guests.
The guests use no real network, background game threads, display or saves.
"""

import argparse
from dataclasses import dataclass
import gc
from hashlib import sha256
import json
from pathlib import Path
import struct

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_XMM1 as XMM1

import bot_setup_delivery as ref
from eval_oracle import linux_math_symbol
from game_client_oracle import HIGH, START
from linux_oracle import LinuxOracle, _require as check
from manager_sync_oracle import words
from player_machine import BotLaunch, BotResultPoll, BotResultSend, client_process_entry, worker_entry
from player_machine import AX, CX, DI, DX, IP, R8, R9, SI, SP, XMM0
from result_authority import FD, LEADER
from result_authority_player import BuiltPeer, BuiltRoom, TCP, subscriber_maps

PREVIOUS = "f9e617527a28ab9c86d7f9bc659fba16d96fbf26fa6a2336176e6b69be8a2b08"
U64 = (1 << 64) - 1
ROOT_FRAME = (
    "::GraphwarGameClient>::process_with::<gw2_rebuild::graphwar_root_node::"
    "process_root_client_frame::{closure#0}>"
)
JOIN = "<std::thread::lifecycle::JoinInner<()>>::join"
EARLY = ref.Case("ordinary", release=ref.FIRST)
CASES = (EARLY,) + tuple(
    c for c in ref.CASES if not (c.late_start or c.split or c.delay_ns or c.mixed)
)


def pack(*xs):
    return struct.pack(f"<{len(xs)}Q", *xs)


class Guest:
    now = START
    at = 0

    def extras(self):
        self.math = {
            n: linux_math_symbol(self.libm, n, 2 if n == "pow" else 1)
            for n in ("tan", "log10", "pow")
        }

    def host(self, u, name):
        if name == "clock_gettime":
            check(u.reg_read(DI) in (0, 1))
            self.wr(u.reg_read(SI), pack(*divmod(self.now, 10**9)))
            return 0
        if name == "gettid":
            return 31337
        if name == "malloc":
            # std::thread::current creates the Rust thread object for the worker.
            return self.new(u.reg_read(DI), 8)
        if name == "pthread_key_create":
            self.wr(u.reg_read(DI), words(1))
            return 0
        if name == "pthread_setspecific":
            return 0
        if name in ("tan", "log10", "pow"):
            regs = (XMM0, XMM1) if name == "pow" else (XMM0,)
            args = [struct.unpack("<d", pack(u.reg_read(r) & U64))[0] for r in regs]
            result = self.math[name](*args)
            u.reg_write(XMM0, struct.unpack("<Q", struct.pack("<d", result))[0])
            return None
        return super().host(u, name)

    def call(self, pc, *args):
        # Keep the existing sparse hooks. A per-call wall timer would start
        # thousands of short-lived Unicorn timeout threads over this trial.
        sp = self.STACK_BASE + self.STACK_SIZE - 0x2008
        self.wr(sp, pack(self.RET_SENTINEL))
        self.uc.reg_write(SP, sp)
        check(len(args) <= 6)
        for reg, x in zip((DI, SI, DX, CX, R8, R9), args):
            self.uc.reg_write(reg, x)
        self.uc.emu_start(pc, self.RET_SENTINEL)
        check(self.uc.reg_read(IP) == self.RET_SENTINEL, (self.at, hex(pc)))
        return self.uc.reg_read(AX)

    def trace(self, pc, fn):
        self.uc.hook_add(UC_HOOK_CODE, fn, begin=pc, end=pc)

    def stub(self, pc, fn):
        self.hooks[pc] = fn
        self.trace(pc, self._dispatch)

    def drained(self):
        check(
            not any(self.bufs.values())
            and self.rq(self.queue + 48) == self.rq(self.queue + 72) == 0
        )


class Room(Guest, BuiltRoom):
    def __init__(self, path):
        super().__init__(path, 78901)
        self.extras()
        self.gates = []
        remote = self.pick(
            f"::GraphwarRemoteEventHandler>::handle_client_remote_event::<{TCP}>"
        )
        self.trace(remote, self.dispatch)
        self.uc.ctl_flush_tb()
        check(subscriber_maps(self)[0][0] == (11, 78901))

    def dispatch(self, u, *_):
        cid, tag = u.reg_read(DI), self.rq(u.reg_read(SI)) - HIGH
        check(cid == 89)
        self.incoming.append([cid, tag])
        if self.at > ref.SETUP:
            self.gates.append((self.at, tag, ref.state(self), self.pending()))

    def pending(self):
        data, size = struct.unpack("<2Q", self.rd(self.gsm + 80, 16))
        check(size <= 2)
        return sorted(self.u32(data + 4 * i) for i in range(size))

    def frame(self, t, up):
        self.at = t
        self.accepted = [(LEADER, "127.0.0.1")] if t == 1 else []
        self.wr(self.tick + 64, words(t))
        self.call(self.qadd, self.queue + 24, self.event(0, words(t)))
        self.delivered.clear()
        self.writes.clear()
        self.incoming.clear()
        self.bufs[LEADER] = up
        self.call(self.pump, self.handler)
        self.drained()
        check(not self.accepted)
        return self.writes.get(LEADER, b"")


@dataclass(frozen=True)
class Job:
    at: int
    task: int
    channel: int
    handle: bytes


class Client(Guest, BuiltPeer):
    def __init__(self, path, previous):
        super().__init__(path, 77)
        self.extras()
        check(subscriber_maps(self)[0][0] == (81, 45678))
        self.bot = self.manager("computer_player_manager")
        self.jobs, self.joins, self.retires, self.turns = [], [], [], []
        self.searches, self.received, self.polls = [], [], []
        self.scores = 0
        self.trace(
            self.pick("::GraphwarFunctionEvolutionator>::score_function"), self.score
        )
        tick = self.pick("::GraphwarComputerPlayerManager>::handle_tick")
        self.mailbox = BotResultPoll(self, tick)
        self.trace(self.mailbox.call, self.poll)
        self.trace(self.mailbox.after, self.receive)
        self.launcher = BotLaunch(self)
        self.stub(self.launcher.entry, self.launch)
        self.stub(self.pick("::bot_workers::Registry>::retire"), self.retire)
        for pc in self.sites(JOIN):
            self.stub(pc, self.join)
        self.trace(self.launcher.turn, self.turn)
        self.trace(
            worker_entry(self, "::GraphwarFunctionEvolutionator>::calculate_functions"),
            self.calculate,
        )
        self.worker, self.send = self.launcher.thread, BotResultSend(self)
        self.worker_tls = self.alloc(65536)
        if previous:
            # Exercise the previously published root path, with is_replay=false.
            self.process = self.pick(ROOT_FRAME)
            key = self.alloc(16)
            self.wr(key, pack(0, 0))
            self.args = (self.alloc(12), self.client, key, key + 8)
            pump = self.pick("::graphwar_root_node::drain_root_client_events")
        else:
            self.process, receiver = client_process_entry(self)
            self.args = (self.client,) if receiver == DI else (self.alloc(12), self.client)
            check(not any(n.endswith(ROOT_FRAME) for _, n in self.symbols))
            pump = self.pump
        # Count calls on both builds, independently of the legacy return buffer.
        poll = self.pick("::GraphwarTickHandler>::get_time_to_tick")
        self.frame_order = [poll, self.next_tick, pump, poll]
        self.steps = []
        for pc in set(self.frame_order):
            self.trace(pc, lambda u, addr, *_: self.steps.append(addr))
        self.uc.ctl_flush_tb()

    def row(self):
        [row] = LinuxOracle.buckets(self, self.bot + 24, 120)
        check(self.u32(row) == 93)
        return row

    def turn(self, u, *_):
        event = u.reg_read(SI)
        check(u.reg_read(DI) == self.bot and self.rq(event) == HIGH + 43)
        if self.u32(event + 8) == 93:
            check(self.u32(event + 12) == 95)
            row = self.row()
            tag = self.rq(row + 8)
            check(tag in (1, self.send.idle), (self.at, tag))
            if tag == 1:
                check(self.rq(row + 16) == self.jobs[0].channel)
            self.turns.append((self.at, tag == self.send.idle))

    def launch(self, u):
        p = self.launcher.job(self, u)
        check(struct.unpack("<6I", self.rd(p + 104, 24)) == (93, 95, 1, 10, 5, 5))
        check(self.rq(p) == 1 and self.rq(p + 32) == 600000 and self.rq(p + 56) == 0)
        # Move the real Rust captures out of the launching stack frame.
        task = self.alloc(136)
        self.wr(task, self.rd(p, 136))
        refs = self.alloc(32)
        self.wr(refs, pack(2, 1, 2, 1))
        handle = pack(refs, refs + 16, 31337 + len(self.jobs))
        self.jobs.append(Job(self.at, task, self.rq(p + 8), handle))
        self.wr(u.reg_read(DI), handle)
        return u.reg_read(DI)

    def calculate(self, u, *_):
        # Launch has already verified both IDs in the captured TurnInfo.
        # Non-generic builds can overwrite the unused player ID before
        # its first read. Do not mistake that dead argument for a required ID.
        check(u.reg_read(CX) == 95)
        if u.reg_read(DX) != 93:
            pc = u.reg_read(IP)
            dis = Cs(CS_ARCH_X86, CS_MODE_64)
            dis.detail = True
            aliases = {"rdx", "edx", "dx", "dh", "dl"}
            for ins in dis.disasm(self.rd(pc, 128), pc):
                check(not ins.mnemonic.startswith(("call", "j", "ret")))
                reads, writes = ins.regs_access()
                check(aliases.isdisjoint(map(ins.reg_name, reads)), ins.mnemonic)
                if {"rdx", "edx"}.intersection(map(ins.reg_name, writes)):
                    break
            else:
                raise AssertionError("unverified player argument")
        if any(name.endswith("::computer_function_thread::<gw2_rebuild::graphwar_function_evolutionator::Words>")
               for _, name in self.symbols):
            check(struct.unpack("<4I", self.rd(u.reg_read(R9), 16)) == (1, 50, 5, 5))
        else:
            sp = u.reg_read(SP)
            check((u.reg_read(R8), u.reg_read(R9), self.u32(sp + 8)) == (1, 10, 5),
                  "generation, elite count and per-slot count")
            check(self.rq(self.rq(sp + 16) + 16) == 0, "unexpected previous population")
        self.searches.append(self.at)

    def score(self, u, *_):
        self.scores += 1

    def poll(self, u, *_):
        ch = self.jobs[-1].channel
        self.mailbox.check_args(self, u, self.row() + 8, ch)
        self.polls.append((self.at, ch))
        self.reply = u.reg_read(DI)

    def receive(self, u, *_):
        check(u.reg_read(AX) == self.reply, "bot try_recv result buffer")
        if self.rq(self.reply) != self.send.vec_niche:
            check(self.rd(self.reply, 24) == self.vector, "received a different Vec")
            self.received.append(self.at)

    def retire(self, u):
        check(self.rd(u.reg_read(SI), 24) == self.jobs[0].handle)
        self.retires.append(self.at)
        return 0

    def join(self, u):
        check(self.rd(u.reg_read(DI), 24) == self.jobs[0].handle)
        self.joins.append(self.at)
        return 0

    def receiver(self, alive):
        job = self.jobs[0]
        p = job.channel
        counts = self.rq(p + 0x180), self.rq(p + 0x188), self.rq(p + 0x80) & 1
        check(counts == (1, int(alive), int(not alive)), (self.at, counts))
        row = self.row()
        if alive:
            check(
                self.rd(row + 8, 40) == pack(1, p) + job.handle
                and self.u32(row + 48) == 95
            )
        else:
            check(self.rq(row + 8) == self.send.idle or self.rq(row + 16) != p)

    def work(self, *, resume=False, success=True):
        """Stop at the sender's first instruction. Verify the actual Result on return."""
        u = self.uc
        main = u.context_save()
        tls, self.tls = self.tls, self.worker_tls
        try:
            self.worker_step(resume, success)
        finally:
            u.context_restore(main)
            self.tls = tls

    def worker_step(self, resume, success):
        u, end = self.uc, self.RET_SENTINEL

        def execute(pc, stop):
            u.emu_start(pc, stop, timeout=30_000_000)
            check(u.reg_read(IP) == stop, (self.at, hex(pc), hex(u.reg_read(IP))))

        if not resume:
            self.receiver(True)
            sp = self.STACK_BASE + self.STACK_SIZE // 2 - 8
            u.reg_write(SP, sp)
            self.wr(sp, pack(end))
            u.reg_write(DI, self.jobs[0].task)
            execute(self.worker, self.send.entry)
            self.send.check_args(self, u, self.jobs[0].channel)
            self.saved = u.context_save()
            self.out = u.reg_read(DI)
            self.vector = self.rd(u.reg_read(DX), 24)
            self.cap, self.pop, n = struct.unpack("<3Q", self.vector)
            check(n == 10 and self.cap >= n and self.pop in self.blocks)
        else:
            self.receiver(success)
            u.context_restore(self.saved)
            check(self.rd(u.reg_read(DX), 24) == self.vector)
            execute(self.send.entry, self.send.after)
            self.send.check_result(self, self.out, None if success else self.vector)
            execute(self.send.after, end)
            check((self.pop in self.blocks) == success)

    def frame(self, t, down, cmd):
        self.at = t
        self.delivered.clear()
        self.writes.clear()
        self.bufs[FD] = down
        if cmd:
            raw = json.dumps(cmd, separators=(",", ":")).encode()
            p, event = self.alloc(len(raw)), self.alloc(72)
            self.wr(p, raw)
            self.call(self.decode, event, p, len(raw))
            self.call(self.qadd, self.queue + 24, event)
        self.now = START + (t + 2) * ref.TICK + 1
        self.steps.clear()
        self.call(self.process, *self.args)
        self.drained()
        check(self.steps == self.frame_order, (t, "client frame", self.steps))
        if len(self.args) > 1:
            check(
                struct.unpack("<3I", self.rd(self.args[0], 12)) == (2, 1, 1),
                (t, "FrameTicks"),
            )
        check(sum(int.from_bytes(e[:8], "little") == HIGH for e in self.delivered) == 1)
        return self.writes.get(FD, b"")


def run(path, case, previous, wire, trace):
    s, c = Room(path), Client(path, previous)
    early = case == EARLY
    last = 13 if early else ref.LAST
    closed = previous and not early
    receive = case.release + 1
    restart = 4168 if case.buffered else case.boot + 1 if case.boot else 0
    response = 4168 if case.buffered else receive + 1
    accepted = early or (not previous and case.boot and case.boot <= receive)
    fresh = bool(restart and (closed or receive <= restart))
    queue = c.writes[FD]
    digest = sha256()
    phase, pending = 1, []
    gates = []
    matches = 0
    for t in range(1, last + 1):
        if case.buffered and t == 4167:
            up = b""
        else:
            up, queue = queue, b""
        down = s.frame(t, up)
        for data in (up, down):
            digest.update(len(data).to_bytes(4, "little") + data)
        if t == ref.SETUP:
            check(
                digest.hexdigest() == ref.PREFIX[False], (case.name, digest.hexdigest())
            )
        if t in (ref.FIRST, restart):
            phase, pending = 2, [91, 95]
        elif t == 14:
            pending = [95]
        elif t in (3611, 3612, 3864, ref.SETUP):
            phase, pending = {3611: 4, 3612: 5, 3864: 6, ref.SETUP: 1}[t], []
        if t == response and accepted:
            pending = [91]
        actual = s.pending()
        check((ref.state(s), actual) == (phase, pending), (t, ref.state(s), actual))
        cmd = ref.BOOT if t == case.boot else ref.INPUTS.get(t)
        issued = c.frame(t, down, cmd)
        queue += issued
        clock = c.u32(c.tick + 64)
        check(
            ref.state(c) == phase and clock == (3 if t == 1 else t),
            (t, ref.state(c), clock),
        )
        if wire is not None and (not previous or t < receive):
            row = dict(
                t=t,
                up=up.hex(),
                down=down.hex(),
                room=ref.state(s),
                client=ref.state(c),
                client_tick=clock,
                dispatch=s.incoming,
                pending=actual,
                issued=issued.hex(),
            )
            check(
                wire[t - 1] == row,
                (t, [k for k, v in row.items() if wire[t - 1].get(k) != v]),
            )
            matches += 1
        if t == ref.FIRST:
            check(len(c.jobs) == 1)
            c.work()
        if t == ref.SETUP:
            c.receiver(not closed)
        if t == case.release:
            c.work(resume=True, success=not closed)
        if t == receive:
            check(c.pop not in c.blocks, "population survived delivery or failed send")
        if t == response and early:
            check(s.incoming == [[89, 34], [89, 34], [89, 32]])
            check(up.endswith(ref.REQUEST) and down.endswith(ref.REPLY))
        if t > ref.SETUP:
            req = ref.REQUEST if t == receive and not closed else b""
            check(issued == (ref.START_BYTES if cmd else b"") + req, (t, issued))
            tags = [31] if t == restart else []
            if t == response and not closed:
                tags = tags + [34, 32] if accepted else [34, 32] + tags
            check(s.incoming == [[89, k] for k in tags], (t, s.incoming))
            for tag in tags:
                if tag == 31 or not accepted:
                    gates.append((t, tag, 1, []))
                else:
                    gates.append((t, tag, 2, [91, 95]))
            reply = ref.REPLY if accepted and t == response else b""
            if t == restart:
                check(
                    down.count(ref.REPLY) == int(bool(reply))
                    and ref.WAITING + reply in down
                )
            else:
                check(down == reply, (t, down))
    if wire is not None:
        check(matches == (receive - 1 if previous else last), (case.name, matches))
    check(s.gates == gates, (case.name, s.gates))
    expected_turns = [(ref.FIRST, True)] + ([(restart, fresh)] if restart else [])
    check(c.turns == expected_turns, (case.name, c.turns))
    check([j.at for j in c.jobs] == [ref.FIRST] + ([restart] if fresh else []))
    check(c.searches == [ref.FIRST] and c.scores == 53, (c.searches, c.scores))
    check(c.retires == ([ref.SETUP] if closed else []), c.retires)
    check(c.received == c.joins == ([] if closed else [receive]), (c.received, c.joins))
    first_end = ref.SETUP if closed else receive
    polls = [(t, c.jobs[0].channel) for t in range(ref.FIRST + 1, first_end + 1)]
    if fresh:
        check(c.jobs[1].channel != c.jobs[0].channel)
        polls += [(t, c.jobs[1].channel) for t in range(restart + 1, last + 1)]
    check(
        c.polls == polls,
        (case.name, len(c.polls), c.polls[-6:], len(polls), polls[-6:]),
    )
    if not early:
        check(not queue)
        check(
            (digest.hexdigest() == ref.FULL[case.name]) == (not closed),
            (case.name, digest.hexdigest()),
        )
    if trace:
        print(
            f"  process={c.process:#x} worker={c.worker:#x} send={c.send.entry:#x} "
            f"after_send={c.send.after:#x} after_try_recv={c.mailbox.after:#x} Vec={c.pop:#x}"
        )
        print(
            "  (spawn, channel)",
            [(j.at, hex(j.channel)) for j in c.jobs],
            "turns (tick, idle)",
            c.turns,
            "polls",
            len(polls),
            "received",
            c.received,
        )
        print("  dispatch (tick, tag, state, pending)", s.gates)
        if matches:
            print("  exact original trace rows", matches)
    mode = "previous" if previous else "player"
    outcome = "SendError" if closed else "accepted" if accepted else "ignored"
    print(
        mode,
        case.name,
        "scores",
        c.scores,
        "release",
        case.release,
        "joins",
        c.joins,
        "retired",
        c.retires,
        "pending",
        pending,
        outcome,
        "through",
        last,
        "sha256",
        digest.hexdigest(),
    )
    return digest.digest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument(
        "--previous", type=Path, help="also run the pinned root cancellation path"
    )
    parser.add_argument(
        "--live-reference",
        action="store_true",
        help="also compare every delayed frame to a fresh Linux run",
    )
    parser.add_argument(
        "--case", choices=[case.name for case in CASES], help="limit to one schedule"
    )
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    check(__debug__, "run without -O")
    check(len(CASES) == 7 and LEADER == ref.LEADER and FD == ref.FD)
    if args.previous:
        check(sha256(args.previous.read_bytes()).hexdigest() == PREVIOUS)
    for case in CASES:
        if args.case and case.name != args.case:
            continue
        wire = None
        if args.live_reference and case != EARLY:
            wire = []
            ref.run(case, wire)
            check(len(wire) == ref.LAST)
            gc.collect()
        current = run(args.player, case, False, wire, args.trace)
        gc.collect()
        if args.previous:
            previous = run(args.previous, case, True, wire, args.trace)
            gc.collect()
            check((current == previous) == (case == EARLY), case.name)


if __name__ == "__main__":
    main()
