#!/usr/bin/env python3
"""Drive server broadcasts through a freshly constructed original client.

Reuse the dispatcher inputs, not the simulated manager returns. Capture the
queue and buffered events before subscribers run. The separate routing oracle
covers unknown tags, diagnostic arms and artificial clip inputs.
"""
import gc
import json
import struct

from unicorn.x86_const import (
    UC_X86_REG_RAX as AX, UC_X86_REG_RDI as DI, UC_X86_REG_RDX as DX,
    UC_X86_REG_RSP as SP,
)
from computer_player_oracle import ComputerPlayer
from linux_oracle import ROOT, fixture_mode, jsonl
from manager_sync_oracle import Sync, words
from remote_dispatch_oracle import HANDLER, X86_WK, RemoteDispatchOracle as Raw
from room_cycle_oracle import digest

OUT = ROOT / "fixtures/server_delivery.jsonl"


class GuardMatrix(Raw):
    """Withhold one dependency or borrow it first. Keep the dispatcher intact."""

    def trial(self, row, name, held):
        self._reset_case(row["setup"])
        raw = self._build_event_bytes(row["tag"], row["payload"])
        pc, = (k for k, v in X86_WK.items() if v == name)
        original = self.hook_funcs[pc]
        counter = self.mgr_rc[name] + 16
        if held is None:
            self.hook(pc, lambda _: 0)
        else:
            self.wq(counter, held & ((1 << 64)-1))
        try:
            self.call(HANDLER, [raw, self.eq_slot_ptr, self.wk_ptr], max_steps=100_000)
            assert held is not None and self.rq(counter) == held & ((1 << 64)-1)
            return "ok"
        except RuntimeError as error:
            outcomes = {"unexpected Option::unwrap panic": "missing",
                        "unexpected RefCell borrow panic": "read",
                        "unexpected RefCell borrow_mut panic": "write"}
            if str(error) not in outcomes:
                raise
            return outcomes[str(error)]
        finally:
            self.hook(pc, original)

    def probe(self, row):
        return {name: [self.trial(row, name, hold) for hold in (None, 1, -1)]
                for name in dict.fromkeys(row["modules_queried"])}


class Delivery(Sync):
    _write_rust_string = Raw._write_rust_string
    _write_rust_option_string = Raw._write_rust_option_string
    _build_event_bytes = Raw._build_event_bytes

    def __init__(self):
        super().__init__(77)
        self.step()
        self.gsm = self.managers[7]
        self.visits = []
        self.active = False
        self.word = self.points = self.raw = self.formula = None
        self.logs = []
        # Supply the same local entropy as computer_player_oracle.
        for addr, symbol in list(self.imports.items()):
            if symbol in ("pthread_atfork", "__cxa_thread_atexit_impl", "pthread_detach", "syscall"):
                del self.imports[addr]
                self.hook(addr, ComputerPlayer.getrandom.__get__(self) if symbol == "syscall" else lambda _: 0)
        self.trace(0x4790fe, self.random_name)
        self.hook(0x74b510, lambda uc: self.wr(uc.reg_read(DI), bytes(12)))
        self.hook(0x906630, self.output)
        for pc in X86_WK:
            self.trace(pc, self.lookup)
        self.trace(0x3c2530, self.calculate)
        self.trace(0x3e2d3b, self.before_clip)
        self.trace(0x456810, self.store_points)

    def random_name(self, uc, pc):
        assert self.word is None
        self.word = uc.reg_read(AX)

    def output(self, uc):
        assert b"graphwar_remote_event_handler.rs:465" in self.rd(uc.reg_read(DI), 64)
        self.logs.append(465)

    def locks(self):
        held = []
        for slot, module in enumerate(self.managers[1:], 1):
            n = self.rq(module - 8)
            if n:
                assert n in (1, 2**64-1)
                held.append(slot if n == 1 else -slot)
        return held

    def lookup(self, uc, pc):
        caller = self.rq(uc.reg_read(SP))
        if self.active and HANDLER <= caller < HANDLER + 0x30d9:
            self.visits.append([X86_WK[pc], self.locks()])

    def calculate(self, uc, pc):
        assert self.active and self.locks() == [-8]
        assert self.rq(uc.reg_read(SP)) == 0x3e2d3b
        self.visits.append(["calculate", self.locks()])

    def trajectory(self, v):
        cap, ptr, n = struct.unpack("<3Q", self.rd(v, 24))
        assert n <= cap and n < 20_000
        return [n, digest(self.rd(ptr, n*16) if n else b"")]

    def before_clip(self, uc, pc):
        assert self.active and self.locks() == [-8]
        self.raw = self.trajectory(uc.reg_read(SP)+16)

    def store_points(self, uc, pc):
        assert self.active and self.locks() == [-8]
        self.visits.append(["store", self.locks()])
        self.points = self.trajectory(uc.reg_read(DX))

    def submit(self, tag, payload):
        raw = self._build_event_bytes(tag, payload)
        self.invoke(HANDLER, raw, self.client, self.client+64, max_steps=10_000_000)
        assert self.rq(self.queue+16) == 0 and not self.locks()

    def prepare(self, tag, p, s, slot):
        self.wr(self.gsm+288, bytes([s.get("game_state", 1)]))
        self.wr(self.tick+64, words(s.get("current_tick", 100)))
        modes = [s.get(k, d) for k, d in (("time_mode", 1), ("axis_mode", 3), ("function_mode", 0))]
        self.wr(self.managers[15]+24, bytes(modes))
        if tag == 37 and s["get_team_return"] in (0, 1):
            self.submit(24, dict(entity_id=p["owner_id"], team=s["get_team_return"]))
        if slot:
            # A sloped graph passing through the initial point also exposes a
            # wrong direction or sampling mode when clipping discards everything.
            self.formula = "0"
            if tag == 37:
                x = -p["start_x"] if s["get_team_return"] == 1 else p["start_x"]
                offset = 0.5 if s.get("function_mode") == 1 else p["start_y"] - x/16
                self.formula = f"x/16+{offset}"
            self.submit(35, dict(owner_id=p["owner_id"], function="x/16", corrected_function=self.formula))
        if s.get("pending_fire"):
            ids = s["pending_fire"]
            mem = self.alloc(len(ids)*4)
            self.wr(mem, words(*ids))
            self.wr(self.gsm+72, struct.pack("<3Q", len(ids), mem, len(ids)))
        for sid in s.get("pending_deaths", []):
            self.submit(28, dict(entity_id=sid, tick=800))
        for x, y, r in s.get("queued_destructions", []):
            self.submit(42, dict(pos_x=x, pos_y=y, radius=r, tick=800))
        self.step()
        self.wr(self.queue+80, bytes([s.get("queue_buffering", 0)]))

    def trial(self, row, slot):
        tag, payload, setup = row["tag"], row["payload"], row["setup"]
        self.prepare(tag, payload, setup, slot)
        self.active = True
        self.submit(tag, payload)
        self.active = False
        queries = [k for k, _ in self.visits if k.startswith("Graphwar")]
        assert queries == row["modules_queried"], (row["label"], queries)
        a = self.queue+24
        cap, data, head, length, capacity, staged, count = struct.unpack("<7Q", self.rd(a, 56))
        assert length <= cap and count <= capacity
        events = [self.wire(self.rd(data+72*((head+i) % cap), 72)) for i in range(length)]
        buffer = [self.wire(self.rd(staged+72*i, 72)) for i in range(count)]
        first = self.rq(self.gsm+80)
        pending = [self.u32(first+4*i) for i in range(self.rq(self.gsm+88))]
        timer = None
        if tag == 49:
            arc = self.rq(self.managers[13]+24)
            timer = list(struct.unpack("<II", self.rd(arc+56, 8)))
            assert timer == [int(payload["time_mode"] != 5), payload["end_of_turn_tick"]]
        return dict(label=row["label"], slot=slot, formula=self.formula, raw=self.raw,
                    visits=self.visits, events=events,
                    buffer=buffer, word=self.word, log=self.logs, points=self.points,
                    tick=self.u32(self.tick+64), state=self.rd(self.gsm+288, 1)[0], pending=pending, timer=timer)


def cases():
    rows = list(map(json.loads, (ROOT / "fixtures/remote_dispatch_truth.jsonl").read_text().splitlines()))
    handled = [r for r in rows if not r["label"].startswith("default_")]
    assert len(handled) == 97 and len({r["tag"] for r in handled}) == 41
    # Test activation both with and without a previously announced function.
    probe = GuardMatrix()
    for row in handled:
        guards = probe.probe(row)
        slots = [True, False] if row["tag"] == 36 else [row["setup"].get("has_function", False)]
        for slot in slots:
            gc.collect()
            yield dict(Delivery().trial(row, slot), guards=guards if slot == slots[0] else {})


if __name__ == "__main__":
    write = fixture_mode(__doc__)
    jsonl(OUT, list(cases()), write)
