#!/usr/bin/env python3
"""Follow Linux and Android backend commands into a real guest client and queue.

Use an empty backend shell. Its client slot either stays empty or receives
a 22-module client initialized with events from the guest decoder. Use spare
capacity in the cached String, so the cloned size cannot be confused with it.
Stop at the panic entry on a busy queue. Do not infer unwind behavior.
"""

import argparse
import json
from pathlib import Path
from struct import pack, unpack
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as a, x86_const as x
from history_recording_pair import ArmRoom, LinuxRoom
from linux_oracle import _require as check
from player_machine import player_elf_machines

HIGH = 1 << 63
START = b"start_game"
FIRE = b"fire"


def remote(g, arm, tag, name, **fields):
    body = json.dumps({name: fields}, separators=(",", ":")).encode()
    buf, wire = g.alloc(72), g.alloc(len(body))
    g.wr(wire, body)
    if arm:
        g.call(g.decoder, (wire, len(body)), sret=buf, max_steps=1_000_000)
    else:
        g.invoke(g.decoder, buf, wire, len(body))
    check(g.rq(buf) == HIGH + tag, ("decode", name, g.rd(buf, 40).hex()))
    g.invoke(g.remote, buf, g.client, g.modules)
    g.invoke(g.pump, g.handler)
    check(g.rq(g.queue + 48) == g.rq(g.queue + 72) == 0, "undrained queue")


def sites(g, arm, path):
    if not path:
        if arm:
            return (
                0x406D3C,
                0x82FDA8,
                0x408A0C,
                0x409028,
                0x3D7A40,
                0x4D93F4,
                0x836C70,
            )
        check(
            [g.rq(p) for p in (0x9BA8F0, 0x9BC450, 0x9BAC80, 0x9BA5A0, 0x9BA6D0)]
            == [0x91E260, 0x516510, 0x3D3530, 0x528070, 0x9252F0],
            "Linux command slots",
        )
        return (0x514A10, 0x91E260, 0x516510, 0x516AD0, 0x3D3530, 0x528070, 0x9252F0)
    symbols = g.names if arm else g.symbols

    def lookup(*names):
        hits = {(p, n) for p, n in symbols if n in names}
        check(len(hits) == 1, ("symbol", names, hits))
        return hits.pop()[0]

    def method(module, owner, member):
        n = f"gw2_rebuild::graphwar_{module}::Graphwar{owner}"
        return lookup(f"<{n}>::{member}", f"{n}::{member}")

    return (
        method("backend", "Backend", "button_pressed"),
        lookup("<alloc::string::String as core::clone::Clone>::clone"),
        method("game_client", "GameClient", "fire_function"),
        method("game_client", "GameClient", "update_function"),
        method("event_queue", "EventQueue", "add_event"),
        lookup("__rustc::__rust_dealloc"),
        lookup("core::cell::panic_already_borrowed"),
    )


class Conflict(Exception):
    pass


class Commands:
    def __init__(self, arm, path):
        self.arm = arm
        self.g = g = (ArmRoom if arm else LinuxRoom)(path)
        self.source = path or ("Android" if arm else "Linux")
        self.regs = (
            (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1, a.UC_ARM64_REG_X2)
            if arm
            else (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX)
        )
        self.enabled = False
        self.seen = set()
        self.stops = set()
        self.summary = []
        self.button, clone, fire, update, add, free, panic = sites(g, arm, path)
        self.commands = 0
        self.changed = 0
        self.locations = set()
        print(
            self.source,
            *(hex(i) for i in (self.button, clone, fire, update, add, free, panic)),
        )
        for address, role in (
            (clone, "clone"),
            (fire, "fire"),
            (update, "update"),
            (add, "add"),
            (panic, "panic"),
        ):
            g.uc.hook_add(UC_HOOK_CODE, self.call, role, begin=address, end=address)
        if arm:
            g.uc.hook_add(UC_HOOK_CODE, self.call, "free", begin=free, end=free)
        else:
            drop = g.hooks[free]

            def release(u):
                self.call(u, free, 0, "free")
                return drop(u)

            g.hooks[free] = release
        self.obj = g.alloc(608)
        self.cached = self.obj + 0xE0
        self.client = self.obj + 0x1E0
        self.cmd = g.alloc(32)
        self.buf = g.alloc(512)
        g.uc.hook_add(UC_HOOK_MEM_READ, self.read, begin=self.obj, end=self.obj + 607)

    def begin(self, status, stage):
        g = self.g
        self.enabled = False
        g.open_client()
        if status in ("remote", "ready"):
            remote(g, self.arm, 5, "NewConnection", connection_id=18)
            remote(
                g,
                self.arm,
                13,
                "PlayerInfo",
                player_id=7,
                connection_id=18 if status == "ready" else 19,
            )
            remote(g, self.arm, 43, "TurnInfo", player_id=7, soldier_id=107)
        self.q = g.queue
        self.status = status
        self.stage = stage
        # The untouched backend fields are not used by this entry.
        g.wr(self.obj, bytes(608))
        if status != "absent":
            g.wr(self.client, g.rd(g.client, 72))
        if stage:
            g.wr(self.q + 80, b"\x01")
        check(
            g.rq(self.q + 16) == g.rq(self.q + 48) == g.rq(self.q + 72) == 0,
            "new client queue",
        )
        g.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.borrow, begin=self.q + 16, end=self.q + 23
        )

    def borrow(self, u, _op, p, n, v, _):
        if self.enabled:
            check((p, n) == (self.q + 16, 8), "borrow position")
            self.ops.append(("borrow", v))

    def read(self, u, _op, p, n, _v, _):
        if not self.enabled:
            return
        off = p - self.obj
        if off == 0x1E0:
            if not self.read_client:
                self.read_client = True
                self.ops.append(("client",))
                self.seen.add(
                    (
                        self.command,
                        "client",
                        u.reg_read(a.UC_ARM64_REG_PC if self.arm else x.UC_X86_REG_RIP),
                    )
                )
                if self.command == FIRE:
                    check(self.slot is not None, "clone before client read")
                    cap, ptr, size = unpack("<3Q", self.g.rd(self.slot, 24))
                    check(
                        (cap, size) == (len(self.data), len(self.data))
                        and ptr != self.buf,
                        "clone size and pointer",
                    )
                    check(self.g.rd(ptr, size) == self.data, "clone bytes")
                    check(size or ptr == 1, "empty clone pointer")
                    wanted = [(16, 8), (8, 8)] if size else [(16, 8)]
                    check(self.fields == wanted, ("source fields", self.fields))
                    self.locations.add((bool(size), tuple(self.fields)))
                    self.tmp = ptr
                    # A synthetic change between the clone and the Option guard.
                    if self.change:
                        check(self.data and self.tmp != self.buf, "empty perturbation")
                        self.g.wr(self.buf, b"!" * len(self.data))
                        self.changed += 1
            return
        if 0xE0 <= off < 0xF8:
            check(
                self.slot is not None and not self.read_client,
                "draft reads only in the clone",
            )
            self.fields.append((off - 0xE0, n))
            return
        if (
            self.client <= p < self.client + 72
            and self.read_client
            and self.command == FIRE
        ):
            return
        raise AssertionError(("unexpected backend read", self.command, off, n))

    def call(self, u, pc, _size, role):
        if not self.enabled:
            return
        g = self.g
        i, j, k = (u.reg_read(r) for r in self.regs)
        if role == "clone":
            dst, src = (u.reg_read(a.UC_ARM64_REG_X8), i) if self.arm else (i, j)
            if src == self.cached:
                check(self.slot is None, "duplicate draft clone")
                self.slot = dst
                self.ops.append(("clone",))
        elif role in ("fire", "update"):
            check(
                (i, j, k) == (self.client, self.tmp, len(self.data)),
                (role, hex(i), hex(j), k),
            )
            check(g.rd(j, k) == self.data, ("text", role))
            self.ops.append((role,))
        elif role == "add":
            check(
                i == self.q + 24 and g.rq(self.q + 16) == 2 * HIGH - 1,
                "add outside exclusive borrow",
            )
            self.ops.append(("add", g.rq(j) - HIGH))
        elif role == "free" and i == self.tmp:
            check(self.data and (j, k) == (len(self.data), 1), "free layout")
            self.ops.append(("free",))
        elif role == "panic":
            p, n, line, col = unpack("<QQII", g.rd(i, 24))
            check(0 < n <= 128, "panic source")
            raise Conflict(g.rd(p, n).decode(), line, col)

    def events(self, stage):
        g = self.g
        if stage:
            cap, p, n = unpack("<3Q", g.rd(self.q + 56, 24))
            h = 0
        else:
            cap, p, h, n = unpack("<4Q", g.rd(self.q + 24, 32))
        check(n <= cap and n <= 256, "queue capacity")

        def parse(at):
            tag = g.rq(at) - HIGH
            if tag == 31:
                return (tag,)
            if tag == 32:
                return (tag, g.u32(at + 8))
            check(tag == 34, ("unknown event", tag))
            size, ptr, length = unpack("<3Q", g.rd(at + 8, 24))
            check(
                length == size
                and length <= 512
                and (not length or ptr not in (self.tmp, self.buf)),
                "text copy",
            )
            return (tag, g.u32(at + 32), g.rd(ptr, length))

        return [parse(p + 72 * ((h + t) % cap)) for t in range(n)]

    def invoke(self, command, data, busy=False, change=False):
        self.change = change
        g = self.g
        self.commands += 1
        self.command = command
        self.data = data
        self.read_client = False
        self.tmp = self.slot = None
        self.ops = []
        self.fields = []
        g.wr(self.cmd, command.ljust(32, b"!"))
        g.wr(self.buf, data.ljust(512, b"?"))
        g.wr(self.cached, pack("<3Q", 512, self.buf, len(data)))
        prior = self.events(self.stage)
        original = g.rd(self.obj, 608)
        g.wr(self.q + 16, pack("<Q", int(busy)))
        self.enabled = True
        outcome = None
        try:
            g.invoke(self.button, self.obj, self.cmd, len(command))
        except Conflict as error:
            outcome = error.args
        finally:
            self.enabled = False
        check(
            g.rd(self.obj, 608) == original
            and g.rd(self.buf, len(data)) == (b"!" * len(data) if change else data),
            "changed backend",
        )
        check(g.rq(self.q + 16) == int(busy), "unreleased borrow")
        check(not self.events(not self.stage), "wrong buffer")
        now = self.events(self.stage)
        check(now[: len(prior)] == prior, "old events")
        if outcome:
            check(
                busy
                and (
                    command == START
                    and self.status != "absent"
                    or command == FIRE
                    and self.status == "ready"
                ),
                "unexpected panic",
            )
            check(outcome[0] == "src/graphwar_game_client.rs", outcome)
            self.stops.add((command, *outcome[1:]))
            if isinstance(self.source, str):
                check(
                    outcome[1:] == ((186, 26) if command == START else (179, 34)),
                    outcome,
                )
        else:
            check(
                not busy
                or (command != START or self.status == "absent")
                and (command != FIRE or self.status != "ready"),
                "missing panic",
            )
        self.summary.append(
            (
                self.status,
                self.stage,
                command,
                data,
                busy,
                list(self.ops),
                now[len(prior) :],
            )
        )
        validate(self.summary[-1])


def validate(row):
    status, stage, command, data, busy, ops, result = row
    expected = []
    actions = []
    if command in (START, FIRE):
        if command == FIRE:
            actions.append(("clone",))
        actions.append(("client",))
        if status != "absent":
            if command == START:
                if not busy:
                    expected = [(31,)]
            else:
                actions.extend([("fire",), ("update",)])
                if status == "ready" and not busy:
                    expected = [(34, 7, data), (32, 7)]
            for ev in expected:
                actions.extend([("borrow", -1), ("add", ev[0]), ("borrow", 0)])
        if command == FIRE and data and not (busy and status == "ready"):
            actions.append(("free",))
    check(
        ops == actions, ("call order", status, stage, command, data, busy, ops, actions)
    )
    check(
        result == expected,
        ("queue events", status, stage, command, data, busy, result, expected),
    )


INVALID = (
    b"",
    b"start",
    b"START_GAME",
    b"start_game\x00",
    b"start game",
    b"starT_game",
    b"start_gam",
    b"\x00",
    b"Fire",
    b"FIRE",
    b"fire ",
    b"fire\x00",
    b"fir",
    b"f\0re",
    "ππ".encode(),
    "πππππ".encode(),
)
DRAFTS = (b"", b"x", b"\x00", b"x\x00y", "π+x".encode(), b"f" * 257)


def run(arm, path):
    room = Commands(arm, path)
    for status in ("absent", "idle", "remote", "ready"):
        for staged in (False, True):
            room.begin(status, staged)
            for name in INVALID:
                room.invoke(name, b"q")
            room.invoke(START, b"x")
            for text in DRAFTS:
                room.invoke(FIRE, text)
            room.invoke(FIRE, "x+π".encode(), change=True)
            room.invoke(START, b"x", True)
            room.invoke(FIRE, b"z", True)
    room.begin("ready", False)
    # Preserve command length and replace every byte with each other ASCII byte.
    for valid in (FIRE, START):
        for i, byte in enumerate(valid):
            for b in range(128):
                if byte != b:
                    room.invoke(valid[:i] + bytes([b]) + valid[i + 1 :], b"f")
    check(room.commands == 1986 and room.changed == 8, "coverage")
    check(len(room.stops) == 2, "both conflicts")
    check(len(room.locations) == 2, "empty and nonempty clone reads")
    check(len(room.seen) == 2, "client guard sites")
    if not path:
        start, fire = (0x406DA8, 0x406E00) if arm else (0x514A50, 0x514AAC)
        check(
            room.seen == {(START, "client", start), (FIRE, "client", fire)},
            "guard sites",
        )
    ops = [op for row in room.summary for op in row[5]]
    tags = [evt[0] for row in room.summary for evt in row[6]]
    counts = tuple(ops.count((op,)) for op in ("clone", "fire", "update", "free"))
    check(counts == (64, 48, 48, 54), ("op counts", counts))
    check(
        (tags.count(31), tags.count(34), tags.count(32)) == (6, 14, 14), "queue count"
    )
    print(
        "checked",
        room.commands,
        "commands, clone/fire/update/free",
        counts,
        "guard reads",
        sorted(hex(v[2]) for v in room.seen),
        "stops",
        sorted(room.stops),
    )
    print("clone source words", sorted(room.locations))
    return room.summary


def negatives(trace):
    row = next(r for r in trace if r[:4] == ("ready", False, FIRE, b"x") and not r[4])
    ops, events = row[5:]
    absent = next(
        r for r in trace if r[:4] == ("absent", False, FIRE, b"x") and not r[4]
    )
    negatives = [
        (row[:5] + ([ops[1], ops[0], *ops[2:]], events), "call order"),
        (row[:5] + (ops[:-1], events), "call order"),
        (row[:5] + (ops[:3] + ops[4:], events), "call order"),
        (row[:5] + (ops, events[::-1]), "queue events"),
        (row[:5] + (ops, [(34, 7, b"!"), events[1]]), "queue events"),
        (row[:5] + (ops, [events[0], (32, 19)]), "queue events"),
        (row[:2] + (b"fire ",) + row[3:], "call order"),
        (absent[:5] + ([("client",)], []), "call order"),
    ]
    for bad, want in negatives:
        try:
            validate(bad)
        except AssertionError as error:
            check(error.args[0][0] == want, (want, error))
        else:
            raise AssertionError(("accepted", want, bad))
    print("rejected", len(negatives), "controls")


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--negative", action="store_true")
    ap.add_argument("--player", type=Path, action="append", required=True)
    args = ap.parse_args()
    if not __debug__:
        ap.error("do not disable oracle assertions")
    targets = player_elf_machines(args.player)
    truth = run(False, None)
    check(run(True, None) == truth, "reference ARM64")
    if args.negative:
        negatives(truth)
    for path, arch in targets.items():
        check(run(arch == 183, path) == truth, path)


if __name__ == "__main__":
    main()
