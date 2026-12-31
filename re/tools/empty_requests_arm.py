"""Trace empty upstream requests in the Android worker with simulated TCP peers.

Run the game thread from creation until the tick following the supplied input.
Use the real registry, handlers, event pump and serializers. Reuse Host's
simulated clock, port delivery, memory, randomness and host services. The
pending-fire scheduler matrix is a separate experiment.
"""

from argparse import ArgumentParser
from collections import Counter
import gc
from hashlib import sha256
from pathlib import Path
import re
from subprocess import check_output

from crossarch_emu import STACK, STACK_SZ
from opening_player import registry
from parser_boundaries import ANDROID
from pending_server import Host, HIGH, MUT, LR, PC, SP
from pending_state_history import check_producer
from player_machine import player_elf_machines
from remote_server_lifetime import repeated, solo, duo, LEADER, GUEST, frame, frames
from server_bind_android import OFFSETS
from server_empty_requests import REQUESTS, EXPECTED
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

# All three callers pass stack slots on this guest page.
PAGE = STACK + STACK_SZ - 0x3000
COUNTS = {repeated: (5, 28, 1424), solo: (23, 52, 2620), duo: (28, 236, 14304)}


class Empty(Host):
    def __init__(self, path, flow, previous):
        self.path = path
        self.previous = previous
        super().__init__(path, "simultaneous", "A")
        if self.reference:
            assert (
                sha256(self.data).hexdigest() == ANDROID
                and self.remote_site == 0x3E3AD0
            )
        else:
            check_producer("arm96" if self.port_high else "arm99", self.data)
        self.flow = flow
        self.script = list(flow())
        if flow is duo:
            # In this guest player 94 belongs to peer 90 and soldier 96 acts first.
            for idx in (5, 7):
                req = self.script[idx][1]
                req[GUEST] = req.pop(LEADER)
        self.end = len(self.script)
        self.fds = [i for i, _ in self.script[0][0]]
        self.exits = set()
        self.live = False
        self.rows = []
        self.states = []
        self.locations = set()
        self.drops = set()
        self.uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
            self.access,
            begin=PAGE,
            end=PAGE + 4095,
        )
        crate = "graphwarrust" if self.reference else "gw2_rebuild"
        names = check_output(["nm", "-C", "--defined-only", self.so], text=True)
        found = re.findall(
            r"^([0-9a-f]+) [Tt] core::ptr::drop_(?:glue|in_place)(?:::)?<"
            + crate
            + r"::graphwar_event::GraphwarEvent>(?: \(\.llvm\.\d+\))?$",
            names,
            re.M,
        )
        assert found
        for pc in {int(x, 16) for x in found}:
            self.uc.hook_add(UC_HOOK_CODE, self.drop, begin=pc, end=pc)
        self.uc.ctl_flush_tb()

    def _do_import(self, name):
        if name in ("shutdown", "close"):
            assert self.flow is solo and self.x(0) == LEADER
            return 0
        return super()._do_import(name)

    def supply(self):
        for fd, data in self.script[self.tick_count - 1][1].items():
            self.rx[fd] = data

    def handler_offset(self, split):
        assert split is None
        return OFFSETS["arm96" if self.port_high else "arm99"]["candidate"]

    def legacy_module_types(self, **kwargs):
        # Resolve the twenty server modules from their registered types.
        return super().legacy_module_types(count=20, **kwargs)

    def installed(self):
        super().installed()
        self.modules = self.handler + 56
        self.regs = {p - 24: name for p, name in registry(self, self.path).items()}
        assert (
            self.regs[self.g - 24] == "GameStateManager"
            and self.regs[self.t - 24] == "TurnManager"
        )
        self.regs.update({self.queue: "Queue", self.rq(self.modules): "Modules"})
        assert len(self.regs) == 22
        for r in self.regs:
            self.uc.hook_add(
                UC_HOOK_MEM_WRITE, self.write, user_data=r, begin=r, end=r + 23
            )
        self.uc.ctl_flush_tb()

    def memory(self, *args):
        # Host's pending-fire experiment examines different scenarios.
        pass

    def write(self, u, op, p, n, v, r):
        if self.live:
            assert n == 8 and p - r in (0, 8, 16)
            self.ops.append((self.regs[r], p - r, v & MUT))

    def access(self, u, op, p, n, v, _):
        if self.live and p < self.ptr + 72 and self.ptr < p + n:
            assert (op, p, n) == (UC_MEM_READ, self.ptr, 8)
            pc = u.reg_read(PC)
            if self.reference:
                assert pc == 0x3E3AF0
            self.locations.add(pc)
            self.events_read.append(("read", len(self.ops)))

    def drop(self, u, pc, n, _):
        if self.live and self.x(0) == self.ptr:
            self.drops.add(pc)
            self.events_read.append(("drop", len(self.ops)))

    def snapshot(self):
        k = self.tick_count
        wire = {fd: bytes(v) for fd, v in self.tx.items()}
        if self.flow is repeated and k == 3:
            before = self.states[-1][0][LEADER]
            assert wire[LEADER] == before + frame("TickReply", current_tick=3) * 2
        p, n = self.rq(self.g + 104), self.rq(self.g + 112)
        assert n <= 2
        waiting = sorted(self.u32(p + 4 * i) for i in range(n))
        if self.flow is duo and k >= 8:
            assert waiting == ([89, 90] if k < 10 else [90] if k == 10 else [])
        self.states.append((wire, self.ids(), waiting))

    def enter(self, u, pc, n, k):
        if pc == self.tick_site and self.tick_count:
            assert not self.live
            self.snapshot()
        if pc == self.remote_site:
            assert not self.live
            cid, ptr = self.x(0), self.x(1)
            tag = self.rq(ptr) - HIGH
            if tag in REQUESTS:
                assert PAGE <= ptr <= PAGE + 4096 - 72
                self.live = True
                self.ptr = ptr
                self.case = (cid, tag)
                self.events_read = []
                self.ops = []
                self.stack = u.reg_read(SP)
                self.ret = u.reg_read(LR)
                if self.ret not in self.exits:
                    self.exits.add(self.ret)
                    self.uc.hook_add(
                        UC_HOOK_CODE, self.exit, begin=self.ret, end=self.ret
                    )
        if (
            pc
            in (
                self.sub,
                self.bind,
                self.local,
                self.nonblock,
                self.port,
                self.tick_site,
                self.remote_site,
            )
            or self.tick_count == 0
            and pc in (self.push, self.state)
        ):
            super().enter(u, pc, n, k)

    def exit(self, u, pc, n, _):
        if not self.live:
            return
        assert pc == self.ret and u.reg_read(SP) == self.stack
        self.live = False
        count = len(self.ops)
        assert count
        expected = [("read", 0)]
        if self.previous:
            expected.extend([("drop", count), ("read", count)])
        assert self.events_read == expected, (self.case, self.events_read, expected)
        self.rows.append((self.case, self.ops))

    def finish(self):
        assert not self.live and len(self.states) == self.end
        assert [key for key, ops in self.rows] == EXPECTED[self.flow]
        assert len(self.locations) == 1 + int(self.previous)
        assert len(self.drops) == int(self.previous)
        if self.reference:
            assert self.exits == {0x48C9CC}
        counts = (
            len(self.calls),
            sum(len(frames(bytes(v))) for v in self.tx.values()),
            sum(map(len, self.tx.values())),
        )
        assert counts == COUNTS[self.flow], (counts, self.flow.__name__)
        print(
            self.flow.__name__,
            len(self.rows),
            "requests",
            counts,
            "reads",
            sorted(map(hex, self.locations)),
            "drops",
            sorted(map(hex, self.drops)),
            flush=True,
        )
        return self.calls, self.states, self.rows, self.enqueues, self.registrations


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--player", type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("require assertions")
    libs = player_elf_machines(args.previous, args.player)
    if set(libs.values()) != {183}:
        parser.error("supply at least one ARM64 ELF player")
    expected = {}
    for path in (None, *libs):
        old = path in args.previous
        total = Counter()
        for flow in EXPECTED:
            room = Empty(path, flow, old)
            trial = room.play()
            if path:
                assert trial == expected[flow], (path, flow.__name__)
            else:
                expected[flow] = trial
            total.update(tag for (_, tag), ops in room.rows)
            del room
            gc.collect()
        assert sum(total.values()) == 16 and set(total) == set(REQUESTS)
        print("matched", total, "trailing drops", 16 if old else 0)


if __name__ == "__main__":
    main()
