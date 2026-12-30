"""Probe color/position borrow and lock boundaries on unmodified Linux machine code."""

import argparse
from hashlib import sha256
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ

from color_selection import rng
from legacy_manager_sites import color_lookup, legacy_manager
from linux_oracle import LinuxOracle
from manager_callbacks import create_pair, handler_inputs, seed_map
from player_machine import DI, IP, R8, SI, SP, Machine, rustc_196

REF = Path(".reference/game/libgraphwarrust.so")
OLD_SHA = "55aa922cf96490af5397145777855e6ecc2947fe46e18ca6da8642c6d06f0d70"
C = "src/graphwar_color_manager.rs"
P = "src/graphwar_plane_pos_manager.rs"
TAG = 1 << 63
KEY = 0x12345678
BEFORE = pack("<IBBB", KEY, 21, 22, 23)
AFTER = pack("<IBBB", KEY, 41, 42, 43)
POS = pack("<QQQ", 0x8000000000000000, 0x400921FB54442D18, 0x3FEFFFFFFFFFFEFF)
REFERENCE = {
    "palette": (92, 26),
    "fallback": (92, 26),
    "remote": (114, 26),
    "colors": (124, 30),
    "set": (112, 26),
    "positions": (133, 34),
    "set_lock": (111, 26),
    "get_lock": (116, 26),
    "all_lock": (120, 26),
    "remove_lock": (142, 34),
}


class Probe(Machine):
    def wq(self, p, value):
        self.wr(p, pack("<Q", value))

    def __init__(self, path, kind):
        ref = kind == "reference"
        if kind == "old":
            assert sha256(path.read_bytes()).hexdigest() == OLD_SHA
        super().__init__(path, reference=ref)
        self.kind = kind
        self.legacy = kind == "new" and legacy_manager(
            self, "graphwar_color_manager::GraphwarColorManager"
        )
        self.legacy_returns = None
        self.results = {}
        self.read_order = {}
        self.reads = []
        self.run_trace = False

        def color(pc, fn):
            return pc if ref else self.method("graphwar_color_manager::GraphwarColorManager>::" + fn)

        def plane(pc, fn):
            return (
                pc
                if ref
                else self.method("graphwar_plane_pos_manager::GraphwarPlanePosManager>::" + fn)
            )

        self.color = color(0x465620, "new")
        self.local = color(0x464D10, "add_team_color")
        # Some rustc 1.96 players inline the color replay into subscription 5.
        self.inline_colors = (
            kind == "new"
            and not self.legacy
            and not any(n.endswith("GraphwarColorManager>::send_all_info_events") for _, n in self.symbols)
            and rustc_196(path)
        )
        if self.inline_colors:
            self.colors = self.method(
                "graphwar_color_manager::GraphwarColorManager>::subscribe_to_events_event_handler::{closure#0}"
            )
            self.colors_end = min(a for a, _ in self.symbols if a > self.colors)
        else:
            self.colors = color(0x465460, "send_all_info_events")
        self.plane = plane(0x3C6D30, "new")
        self.setter = plane(0x3C64C0, "set_position")
        self.getter = plane(0x3C62B0, "get_position")
        self.snapshot = plane(0x3C66A0, "get_all_positions")
        self.positions = plane(0x3C6A10, "send_all_info_events")
        self.remove = plane(0x3C6B40, "handle_entity_removed_event")
        self.remote = (
            0x3E2830
            if ref
            else self.method("GraphwarRemoteEventHandler>::handle_server_remote_event")
        )
        if not ref:
            self.push = self.method("GraphwarEventQueue>::add_event")
        if self.legacy:
            lookup, getter_end, push_end = color_lookup(self, self.remote, self.color, self.push)
            self.legacy_returns = (getter_end, push_end)
        else:
            lookup = (
                0x46DD00
                if ref
                else self.pick(
                    "get_module_wk::<gw2_rebuild::graphwar_color_manager::GraphwarColorManager>"
                )
            )
        tls = 0x750180 if ref else self.one("rand::rngs::thread::thread_rng")
        self.state = rng(self, tls, False)
        if ref:
            assert self.relative_slots[0x9BAC98] == 0x3C2530
            self.busy, self.poison, self.push = [
                self.relative_slots[x] for x in (0x9BA6D0, 0x9BA678, 0x9BAC80)
            ]
            assert (self.busy, self.poison, self.push) == (0x9252F0, 0x925430, 0x3D3530)
        else:
            self.busy = self.one("core::cell::panic_already_borrowed")
            self.poison = self.one("core::result::unwrap_failed")
        self.hooks[lookup] = self.lookup
        self.uc.hook_add(UC_HOOK_CODE, self._dispatch, begin=lookup, end=lookup)
        for pc in (self.busy, self.poison, self.push, self.getter, self.snapshot):
            self.uc.hook_add(UC_HOOK_CODE, self.on_code, begin=pc, end=pc)
        self.uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
            self.on_mem,
            begin=self.HEAP_BASE,
            end=self.HEAP_BASE + self.HEAP_SIZE - 1,
        )
        self.uc.ctl_flush_tb()

    def method(self, suffix):
        if self.legacy:
            suffix = suffix.replace(">::", "::")
        return self.pick(suffix)

    def lookup(self, u):
        assert self.case == "remote"
        if self.legacy_returns:
            assert self.rq(u.reg_read(SP)) == self.legacy_returns[0]
        self.wq(self.m - 24, self.rq(self.m - 24) + 1)
        return self.m - 24

    def on_mem(self, u, op, p, size, value, _):
        if not self.run_trace:
            return
        pc = u.reg_read(IP)
        if p == self.lock and op != UC_MEM_READ:
            self.note("lock" if value else "unlock", pc)
        elif p == self.q + 16:
            if self.inline_colors and self.case == "colors":
                assert self.colors <= pc < self.colors_end
                assert unpack("<QQQ", self.rd(self.m - 24, 24)) == (2, 5, (1 << 64) - 1)
            if op == UC_MEM_READ and not self.queue_seen:
                self.note("check", pc)
                self.queue_seen = True
            elif op != UC_MEM_READ:
                if not value and self.inline_push:
                    dest = self.rq(self.q + 32) + self.rq(self.q + 40) * 72
                    assert self.rq(self.q + 48) == 1
                    assert self.rd(dest, len(self.expected)) == self.expected
                self.note("borrow" if value else "release", pc)
        elif p == self.q + 80 and op == UC_MEM_READ and self.kind == "new":
            # Inlined add_event tests the queue mode after constructing the event.
            if not any(label == "push" for label, _ in self.events):
                owner, offset = {
                    "remote": ("GraphwarColorManager>::set_color", 8),
                    "colors": ("GraphwarColorManager>::send_all_info_events", 0),
                    "set": ("GraphwarPlanePosManager>::set_position", 0),
                    "positions": ("GraphwarPlanePosManager>::send_all_info_events", 16),
                }[self.case]
                start = self.method(owner)
                assert start <= pc < min(a for a, _ in self.symbols if a > start)
                assert size == 1 and self.rd(p, 1) == b"\0" and self.rq(self.q + 48) == 0
                assert self.rq(self.q + 16) == (1 << 64) - 1
                assert not self.lock or self.u32(self.lock) == 0
                assert self.table() == self.at_push
                assert self.rd(u.reg_read(SP) + offset, len(self.expected)) == self.expected
                self.inline_push = True
                self.note("push", pc)
        elif self.arg <= p < self.arg + self.width and op == UC_MEM_READ:
            self.reads.append((len(self.events), p - self.arg, size))
            self.note(f"read[{p - self.arg}+{size}]", pc)

    def note(self, label, pc):
        self.events.append((label, pc))

    def on_code(self, u, pc, *_):
        if not self.run_trace:
            return
        ret = self.rq(u.reg_read(SP))
        if pc in (self.getter, self.snapshot):
            self.note("get" if pc == self.getter else "snapshot", pc)
            if pc == self.getter and self.case == "get_lock":
                assert self.u32(self.lock) == 0
                self.wr(self.lock + 4, b"\x01")
            return
        if pc == self.push:
            if self.legacy_returns and self.case == "remote":
                assert ret == self.legacy_returns[1]
            assert u.reg_read(DI) == self.q + 24 and self.rq(self.q + 16) == (1 << 64) - 1
            assert not self.lock or self.u32(self.lock) == 0
            assert self.table() == self.at_push
            assert self.rd(u.reg_read(SI), len(self.expected)) == self.expected
            self.note("push", ret - 6 if self.rd(ret - 6, 2) == b"\xff\x15" else ret - 5)
            return
        # Stop on entry to the runtime helper. Each next case has a fresh manager.
        loc = u.reg_read(DI if pc == self.busy else R8)
        file, n, line, col = unpack("<QQII", self.rd(loc, 24))
        assert self.relative_slots[loc] == file and n < 100
        assert self.rd(file, n).decode() == self.src
        assert (pc == self.poison) == self.case.endswith("_lock")
        if pc == self.poison:
            assert self.u32(self.lock) == 1 and b"Err" in self.rd(u.reg_read(DI), u.reg_read(SI))
        else:
            assert not self.lock or self.u32(self.lock) == 0
        self.results[self.case] = (line, col)
        self.note(
            f"{line}:{col}({loc:#x})", ret - 6 if self.rd(ret - 6, 2) == b"\xff\x15" else ret - 5
        )
        u.reg_write(IP, self.RET_SENTINEL)

    def table(self):
        if self.src == C:
            return sorted(self.rd(p, 7) for p in LinuxOracle.buckets(self, self.m + 24, 8))
        return sorted(
            self.rd(p, 4) + self.rd(p + 8, 24) for p in LinuxOracle.buckets(self, self.lock + 8, 32)
        )

    def replay_subscription(self):
        """Recover the real FnMut and its Weak capture from this manager's handler."""
        handler, queue, container = handler_inputs(self)
        rc = self.invoke(self.color, handler, queue, container)
        assert unpack("<6Q", self.rd(rc, 48)) == (1, 4, 0, rc, queue, container)
        assert self.rq(handler + 32) == 2
        slots = sorted(
            (self.rq(entry), self.rq(sub + 8), self.rq(sub + 16))
            for entry in LinuxOracle.buckets(self, handler + 8, 56)
            for sub in LinuxOracle.buckets(self, entry + 8, 24)
        )
        (tag, capture, table), (other, _, _) = slots
        assert (tag, other) == (5, 14) and self.rq(capture) == rc
        callback = self.rq(table + 32)
        assert callback == self.colors == self.relative_slots[table + 32]
        event = self.alloc(72)
        self.wr(event, pack("<QI", TAG + 5, KEY).ljust(72, b"\0"))
        self.color_call = callback, capture, event
        return rc + 24, queue

    def setup(self, case, src, busy):
        self.case, self.src = case, src
        if self.inline_colors and case == "colors":
            self.m, self.q = self.replay_subscription()
        else:
            self.m, self.q = create_pair(self, self.color if src == C else self.plane)
        self.lock = 0 if src == C else self.rq(self.m + 16) + 16
        self.events = []
        self.reads = []
        self.queue_seen = False
        self.inline_push = False
        self.wq(self.q + 16, int(busy))
        self.expected = None

    def run(self, call, expected_table, sequence):
        self.run_trace = True
        self.invoke(*call)
        self.run_trace = False
        labels = [label for label, _ in self.events if not label.startswith("read[")]
        print(
            f"{self.case:12} {'safe' if self.expected else 'stop'}",
            " ".join(f"{label}@{pc:#x}" for label, pc in self.events),
        )
        if self.case in ("colors", "set", "set_lock"):
            index = {label: i for i, (label, _) in enumerate(self.events)}

            def observed(start, stop):
                return {
                    j
                    for i, off, size in self.reads
                    if start < i < stop
                    for j in range(off, off + size)
                }

            all_bytes = set(range(self.width))
            if self.case == "colors":
                if self.expected:
                    self.read_order["colors:bucket-after-borrow"] = (
                        observed(index["borrow"], index["push"]) == all_bytes
                        and not observed(-1, index["borrow"])
                    )
                    assert observed(index["check"], index["push"]) == all_bytes
                else:
                    assert not self.reads
            else:
                before = observed(-1, index["lock"])
                self.read_order[
                    self.case + (":safe" if self.expected else ":stop") + ":input-before-lock"
                ] = before == all_bytes
                if self.case == "set":
                    assert observed(index["lock"], index["unlock"]) == all_bytes
                    if self.kind == "old" and self.expected:
                        assert observed(index["check"], index["push"]) == all_bytes
        assert self.table() == expected_table, (self.case, self.table(), expected_table)
        assert self.rq(self.q + 48) == int(self.expected is not None)
        if self.expected is not None:
            dest = self.rq(self.q + 32) + self.rq(self.q + 40) * 72
            assert self.rd(dest, len(self.expected)) == self.expected
            assert (
                self.rq(self.q + 16) == 0 and self.rq(self.m - 8) == 0 and self.rq(self.m - 24) == 1
            )
            assert labels == sequence + ["check", "borrow", "push", "release"], labels
        else:
            assert self.rq(self.q + 16) == 1 and self.case in self.results
            assert labels[:-1] == sequence, labels

    def color_cases(self, linux):
        for case in ("palette", "fallback", "remote", "colors"):
            for busy in [True] if case in ("palette", "fallback") else [True, False]:
                self.setup(case, C, busy)
                seed_map(linux, self, self.m + 24, 8, {KEY: BEFORE + b"\0"})
                (self.arg,) = LinuxOracle.buckets(self, self.m + 24, 8)
                self.width = 7 if case == "colors" else 0
                if case == "fallback":
                    seed_map(linux, self, self.m + 72, 32, {})
                self.wq(self.state + 0x110, 0)
                self.wq(self.state + 0x158, 65536)
                if case == "remote":
                    e = self.alloc(72)
                    self.wr(e, pack("<Q", TAG + 61) + AFTER)
                    call = self.remote, e, self.m + 8, self.m + 16
                elif case == "colors":
                    call = self.color_call if self.inline_colors else (self.colors, self.m)
                else:
                    call = self.local, self.m, KEY, 0
                self.at_push = [BEFORE]
                if not busy:
                    self.expected = pack("<Q", TAG + 61) + (AFTER if case == "remote" else BEFORE)
                self.run(
                    call,
                    [AFTER if case == "remote" and not busy else BEFORE],
                    ["check"] if busy else [],
                )
                if self.inline_colors and case == "colors":
                    # On conflict the probe stops before unwinding the callback.
                    counts = (2, 5, (1 << 64) - 1) if busy else (1, 4, 0)
                    assert unpack("<QQQ", self.rd(self.m - 24, 24)) == counts
                assert self.rq(self.state + 0x110) == {"palette": 2, "fallback": 3}.get(case, 0)

    def position_cases(self):
        for case in ("set", "positions", "set_lock", "get_lock", "all_lock", "remove_lock"):
            for busy in [True] if case.endswith("_lock") else [True, False]:
                self.setup(case, P, False)
                self.arg, self.width = self.alloc(24), 24
                self.wr(self.arg, POS)
                row = pack("<I", KEY) + POS
                update = self.setter, self.m, KEY, self.arg
                if case not in ("set", "set_lock"):
                    self.invoke(*update)
                    self.wq(self.q + 48, 0)
                if case.endswith("_lock") and case != "get_lock":
                    self.wr(self.lock + 4, b"\x01")
                self.wq(self.q + 16, int(busy))
                if case in ("set", "set_lock"):
                    call = update
                    seq = ["lock"] if case == "set_lock" else ["lock", "unlock"]
                elif case == "remove_lock":
                    e = self.alloc(72)
                    self.wr(e, pack("<QI", TAG + 14, KEY))
                    call = self.remove, self.m, e
                    seq = ["lock"]
                else:
                    call = self.positions, self.m
                    seq = ["snapshot", "lock"]
                    if case != "all_lock":
                        seq += ["unlock", "get", "lock"]
                    if case == "positions":
                        seq += ["unlock"]
                self.at_push = [row]
                if not busy:
                    self.expected = pack("<Q", TAG + 26) + POS + pack("<I", KEY)
                elif not case.endswith("_lock"):
                    seq.append("check")
                self.run(call, [] if case == "set_lock" else [row], seq)

    def verify(self, linux):
        self.color_cases(linux)
        self.position_cases()
        out = self.results
        assert out.keys() == REFERENCE.keys()
        if self.kind == "reference":
            assert out == REFERENCE, out
        elif self.kind == "old":
            assert out == {
                k: (
                    (130, 26)
                    if k.endswith("_lock")
                    else (185, 26)
                    if k in ("set", "positions")
                    else (305, 14)
                )
                for k in REFERENCE
            }, out
        else:
            assert out["palette"] == out["fallback"]
            for keys in (
                ("palette", "remote", "colors"),
                ("set", "positions", "set_lock", "get_lock", "all_lock", "remove_lock"),
            ):
                assert len({out[k][0] for k in keys}) == len(keys), out
        print("Parameter read order vs reference:", self.read_order)
        if self.kind != "old":
            assert all(self.read_order.values()), self.read_order
        else:
            assert not any(self.read_order.values()), self.read_order
        print(self.kind, "PASS", out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument(
        "--player", type=Path, required=True, help="unstripped optimized Linux player"
    )
    parser.add_argument(
        "--previous", type=Path, help="also require merged reads in the pinned pre-fix build"
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    ref = Probe(REF, "reference")
    ref.verify(ref)
    if args.previous:
        Probe(args.previous, "old").verify(ref)
    Probe(args.player, "new").verify(ref)
