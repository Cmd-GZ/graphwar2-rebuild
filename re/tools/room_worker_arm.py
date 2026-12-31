"""Replay synthetic room commands and clock samples through the ARM64 worker.

Use the captured channels from room_exit_arm. Stop on the first read of
running after the stop command; the exit harness covers the remaining path.
"""

from argparse import ArgumentParser
from pathlib import Path
import gc
import json
import struct

from unicorn import UC_HOOK_MEM_READ

from itch_reference import require
from pending_state_history import check_platform, check_producer
from desktop_history_vm import local_image
from room_exit_arm import AND, VM, S, M, q, signed, FILENAME

TABLE = Path(__file__).resolve().parents[1] / "fixtures/room_worker_arm.jsonl"

TICK = 16_666_666
SAMPLES = (
    ("empty", b"name_", (0, 0)),
    ("ascii", b"name_X", (0, 0)),
    ("utf8", "name_測試\0終".encode(), (0, 0)),
    ("nonprefix", b"naXe_ABC", (0, 0)),
    ("level_no_owner", b"level_3", (0, 0)),
    ("reset", b"reset_modes", (0, 0)),
    ("below", b"name_ABC", (TICK - 1, TICK - 1)),
    ("equal", b"name_ABC", (TICK, TICK)),
    ("cross", b"name_ABC", (TICK - 1, TICK + 1)),
    ("due", b"name_ABC", (TICK + 1,) * 3),
    ("two_ticks", b"name_ABC", (2 * TICK + 1,) * 4),
)


class Halt(Exception):
    """The next poll or the intercepted unwrap failure."""


class Inspect(VM):
    def __init__(self, path, times, command, swap=None):
        self.command = command
        self.payload = []
        self.swap = swap
        self.failure = None
        self.reads = []
        self.timer = None
        self.stopped = False
        self.actions = []
        self.times = iter([0, *times])
        self.samples = []
        self.now = 0
        super().__init__(path, "name_after", 0, 11, (b"stop", command))

    def wr(self, ptr, data):
        if data == self.command and getattr(self, "mode", None) == "prep":
            self.payload.append(ptr)
        return super().wr(ptr, data)

    def setup(self):
        super().setup()
        [self.p] = self.payload
        self.uc.hook_add(
            UC_HOOK_MEM_READ,
            self.read_command,
            begin=self.p,
            end=self.p + len(self.command) - 1,
        )
        if self.swap:
            # Only in a second run: change one valid ASCII byte between
            # the prefix checks. No ordinary input changes after delivery.
            self.hook(self.swap, lambda pc: self.wr(self.p, b"Z"))
        self.hook(self.sym("::GraphwarTickHandler::get_time_to_tick"), self.check_clock)
        self.hook(self.sym("::GraphwarTickHandler::tick"), self.do_tick)
        self.hook(
            self.pick(S, "::sleep")[0], lambda pc: self.action("delay", *self.args(2))
        )
        self.hook(self.pick(S, "::try_recv")[0], lambda pc: self.action("try_recv"))

    def read_command(self, u, op, p, n, v, *args):
        self.reads.append((self.reg("PC"), p - self.p, n))

    def action(self, name, *a):
        self.actions.append([name, signed(self.rq(self.timer - 8)), *a])

    def check_clock(self, pc):
        if self.timer is None:
            self.timer = self.reg("X0")
        assert self.timer == self.reg("X0")
        self.action("clock")

    def do_tick(self, pc):
        assert self.timer == self.reg("X0")
        self.action("tick")

    def _do_import(self, name):
        if name in ("clock_gettime", "clock_gettime64") and self.reg("X0") == 1:
            self.now = next(self.times, self.now)
            self.samples.append(self.now)
            self.wr(self.reg("X1"), q(1700000000, self.now))
            return 0
        if name in ("nanosleep", "clock_nanosleep"):
            ptr = self.reg("X0") if name == "nanosleep" else self.reg("X2")
            sec, ns = self.read(ptr, 2)
            self.action("sleep", sec, ns)
        if name in ("accept4", "accept") or (
            name == "syscall" and self.reg("X0") == 242
        ):
            assert self.reg("X1" if name == "syscall" else "X0") == 37
            self.action("accept")
            # No incoming connection. Return EAGAIN from the model listener.
            self.wr(super()._do_import("__errno"), struct.pack("<i", 11))
            return (1 << 64) - 1
        return super()._do_import(name)

    def on_publish(self, pc):
        self.action("publish", self.rq(self.reg("X1")) - M)

    def on_clear(self, pc):
        super().on_clear(pc)
        self.stopped = True
        self.action("stop")

    def on_running(self, pc):
        if self.timer is None:
            return
        self.action("poll")
        if self.stopped:
            cap, ptr, n = self.read(self.data_ptr, 3)
            assert (
                cap
                == n
                == len(self.command[5:] if self.command.startswith(b"name_") else b"")
            )
            self.action("name", self.rd(ptr, n).decode() if n else "")
            raise Halt

    def on_stop(self, pc):
        if self.mode != "worker":
            return super().on_stop(pc)
        ptr, n, r, c = struct.unpack("<QQII", self.rd(self.reg("X0"), 24))
        assert n < 100
        assert (
            self.swap
            and self.rd(ptr, n) == FILENAME
            and pc == self.sym("core::option::unwrap_failed")
        )
        self.failure = (r, c, self.reg("LR") - 4, pc)
        self.action("failed", r, c)
        raise Halt


def execute(path, times, cmd, swap=None):
    vm = Inspect(path, times, cmd, swap)
    try:
        vm.run()
    except Halt:
        pass
    else:
        raise AssertionError("worker failed to reach the next poll")
    assert vm.stopped
    if swap:
        require(vm.failure and vm.reads[-2][0] == swap, "missing second comparison")
    else:
        require(
            tuple(vm.samples) == (0, *times) and not vm.failure,
            "unexpected clock schedule",
        )
    result = (vm.actions, vm.reads, vm.failure)
    del vm
    gc.collect()
    return result


def row(path, case, mode):
    label, cmd, times = case
    events, reads, _ = execute(path, times, cmd)
    failure = None
    if label in ("empty", "ascii", "utf8") and mode != "baseline":
        require(
            [(i, n) for _, i, n in reads[-4:]] == [(0, 4), (4, 1)] * 2,
            "name prefix reads",
        )
        changed, repeated, (r, c, call, target) = execute(
            path, times, cmd, reads[-2][0]
        )
        require(
            repeated == reads and changed[:-1] == events[:4],
            "changed command before second read",
        )
        failure = {"line": r, "column": c, "call": hex(call), "target": hex(target)}
    return {
        "case": label,
        "message": cmd.decode(),
        "clock_ns": times,
        "operations": events,
        "reads": [[hex(pc), i, n] for pc, i, n in reads],
        "controlled": failure,
    }


def projection(record, mode):
    events = [list(op) for op in record["operations"]]
    reads = [r[1:] for r in record["reads"]]
    failure = record["controlled"]
    loc = (failure["line"], failure["column"]) if failure else None
    if mode == "baseline" and record["message"].startswith("name_"):
        reads = reads[:-2]
        loc = None
    if mode == "early":
        for op in events:
            if op[0] in ("delay", "sleep"):
                op[1] = 0
    # The separate timeout binding adds one source line in the early control.
    if mode == "early" and loc:
        loc = (393, 75)
    if mode == "prefix" and loc:
        loc = (502, 73)
    return events, reads, loc


def collect(path, mode, reference=None):
    records = [row(path, case, mode) for case in SAMPLES]
    if reference is not None:
        for a, b in zip(reference, records, strict=True):
            expected = projection(a, mode)
            got = projection(b, "candidate")
            require(got == expected, (mode, a["case"], expected, got))
    print(
        mode,
        len(records),
        "schedules",
        sum(bool(r["controlled"]) for r in records),
        "controlled checks",
        flush=True,
    )
    return records


def main():
    require(__debug__, "run without -O")
    parser = ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--write", action="store_true")
    action.add_argument("--check", action="store_true")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("--players", type=Path)
    inputs.add_argument("--player", type=Path)
    a = parser.parse_args()
    if a.write and (a.players or a.player):
        parser.error("use originals only for --write")
    records = collect(AND, "original")
    raw = "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in records).encode(
        "ascii"
    )
    if a.write:
        TABLE.write_bytes(raw)
    else:
        require(TABLE.read_bytes() == raw, "worker ARM64 ledger")
    paths = ()
    if a.players:
        paths = (
            (k, a.players / (k + ".so"))
            for k in ("baseline", "prefix", "early", "candidate")
        )
    elif a.player:
        paths = (("candidate", a.player),)
    for mode, path in paths:
        check_producer("arm96", path.read_bytes())
        check_platform(local_image(path, owners=()), "arm96", path)
        collect(path, mode, records)


if __name__ == "__main__":
    main()
