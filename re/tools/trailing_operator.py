#!/usr/bin/env python3
"""Reparse ordinary shot corrections, including ambiguous trailing operators.

Feed the original Linux room output to the original recorder and to real
receive loops on Linux. Mock peers and transport, never opening a socket.
The additional Android comparison ends at sampling, with a shared libm.
"""

from pathlib import Path
import argparse
import gc
import json
from hashlib import sha256
from struct import pack, unpack, iter_unpack

from player_machine import Machine, XMM0
from eval_oracle import linux_math_symbol

MASK = (1 << 64) - 1
NAMES = (
    "MathFunction>::new",
    "MathFunction>::evaluate_recursive",
    "MathFunction>::to_string_recursive",
    "MathFunction>::remove_offset",
    "GraphwarShotCalculator>::calculate_corrected_function",
    "GraphwarShotCalculator>::calculate_function",
)
ORIGINAL = (0x4ED670, 0x4EB9D0, 0x4EC160, 0x4EB830, 0x3C5C50, 0x3C2530)
TEXT = (
    "-2^2",
    "2^-3",
    "2^2^3",
    "1-2-3",
    "sin cos 0",
    "abs-1",
    "1e-2",
    "expi",
    "sin2x",
    "2ˆ3",
    "x+1+2",
    "x+-1",
    "x-1",
    "1+x",
    "x*",
    "(x",
    "x)",
    "x+",
    "x-",
    "x-0",
    "x+0",
    "(x-)",
    "(x+)",
    "(x-",
    "x--",
    "(-x)^2",
    "-x^2",
    "sin-x^2",
)
SHOTS = ("x", "x+", "x-", "x-0", "x+0", "(x-)", "(x+)", "(x-", "x*")


def bits(x):
    return unpack("<Q", pack("<d", x))[0]


def val(n):
    return unpack("<d", pack("<Q", n))[0]


class Probe(Machine):
    def __init__(self, path=None):
        super().__init__(
            path or Path(".reference/game/libgraphwarrust.so"), reference=path is None
        )
        pcs = ORIGINAL if not path else tuple(self.pick("::" + n) for n in NAMES)
        print(" ".join(hex(pc) for pc in pcs))
        self.parse, self.eval, self.printer, self.strip, self.correct, self.sample = pcs
        self.rounding.update(
            {
                n: linux_math_symbol(self.libm, n)
                for n in ("sin", "cos", "tan", "exp", "log", "log10")
            }
        )
        self.power = linux_math_symbol(self.libm, "pow", 2)
        self.pos, self.tree, self.out, self.start = (self.alloc(24) for i in range(4))
        self.base = self.heap_ptr

    def host(self, u, name):
        if name == "pow":
            args = (val(u.reg_read(XMM0 + i) & MASK) for i in (0, 1))
            u.reg_write(XMM0, bits(self.power(*args)))
            return
        return super().host(u, name)

    def floats(self, *values):
        for index, value in enumerate(values):
            self.uc.reg_write(XMM0 + index, bits(value))

    def result(self, p, unit=1, release=True):
        c, addr, n = unpack("<3Q", self.rd(p, 24))
        assert 0 <= n <= c <= 65536
        if c:
            assert self.blocks[addr] == (unit * c, min(8, unit))
        data = self.rd(addr, n * unit) if n else b""
        if c and release:
            self.discard(addr, unit * c, min(8, unit))
        return data

    def begin(self, text):
        assert not self.blocks
        self.heap_ptr = self.base
        self.frees.clear()
        data = text.encode()
        p = self.new(len(data), 1)
        self.wr(p, data)
        self.wr(self.out, pack("<3Q", len(data), p, len(data)))
        self.invoke(self.parse, self.tree, self.out)

    def inspect(self, x):
        data = self.result(self.tree, 16, release=False)
        seq = tuple(
            (tag, num if tag == 17 else None) for tag, num in iter_unpack("<QQ", data)
        )
        self.wr(self.pos, bytes(8))
        self.floats(x, 0, 0)
        self.invoke(self.eval, self.tree, self.pos)
        value = self.uc.reg_read(XMM0) & MASK
        end = self.rq(self.pos)
        self.wr(self.pos, bytes(8))
        self.invoke(self.printer, self.out, self.tree, self.pos)
        text = self.result(self.out).decode()
        assert self.rq(self.pos) == end <= len(seq)
        assert self.result(self.tree, 16, False) == data
        return seq, value, text, end

    def expression(self, text):
        self.begin(text)
        before = self.inspect(2.0)
        self.invoke(self.strip, self.tree)
        after = self.inspect(2.0)
        self.result(self.tree, 16)
        assert not self.blocks
        return before, after

    def shot(self, text, x, y, flip):
        assert not self.blocks
        data = text.encode()
        p = self.alloc(len(data))
        self.wr(p, data)
        self.wr(self.start, pack("<3d", x, y, 0.0))
        self.invoke(self.correct, self.out, p, len(data), self.start, int(flip))
        corrected = self.result(self.out).decode()
        self.begin(corrected)
        detail = self.inspect(-x if flip else x)
        self.floats(x, y, 0.01)
        self.invoke(self.sample, self.out, self.tree, int(flip), 0)
        raw = self.result(self.out, 16)
        assert raw[:16] == pack("<2d", x, y)
        self.result(self.tree, 16)
        assert not self.blocks
        return corrected, detail, raw


def matrix():
    for text in SHOTS:
        for y in (-3.0, 7.0):
            for flip in (False, True):
                yield text, -2.0 if flip else 2.0, y, flip

    yield "x*", 2.0, 5.0, False


def verify_shots(rows, shots):
    assert [val(rows[t][0][1]) for t in TEXT[:4]] == [-4.0, 0.125, 64.0, -4.0]
    assert (
        rows["abs-1"][0][2] == "-1.00" and rows["sin cos 0"][0][2] == "sin(cos(0.00))"
    )
    assert rows["x-"] == rows["x-0"] == rows["(x-"] == rows["(x-)"]
    for (text, x, y, flip), (corrected, detail, data) in shots.items():
        points = len(data) // 16
        if text == "x*":
            assert points == 1 and val(detail[1]) == 2 * y
        elif text == "x-" and y < 0:
            assert corrected == "x- - 5.000" and detail[2] == "(x--5.00)"
            assert val(detail[1]) == 7 and points == 1
        else:
            control = shots["x", x, y, flip][2]
            assert val(detail[1]) == y and data == control
            assert points == (2400 if y < 0 else 1067)
    assert shots["x*", 2.0, 5.0, False][1][2] == "((x*5.00)+)"
    assert len(rows) == 28 and len(shots) == 37


def android(shots):
    from correction_parens import Arm

    arm = Arm()
    for args, (corrected, detail, raw) in shots.items():
        assert arm.corrected(*args) == corrected, args
        tokens, points = arm.sample(corrected, *args[1:])
        assert tokens == [[k, v if k == 17 else 0] for k, v in detail[0]], args
        assert points == raw, args
    print("Android: corrected text, parsed tokens, full paths", len(shots), flush=True)


def check_first_segment(shots):
    """Check why the first segment fails for a bare minus."""
    from sampler_oracle import Sampler, LinuxOracle, AndroidOracle

    class Traced(Sampler):
        def mid_result(self, u, *args):
            super().mid_result(u, *args)
            self.mid.append(u.reg_read(self.reg) & MASK)

    probes = Traced(LinuxOracle()), Traced(AndroidOracle())
    for text in ("x-", "x-0", "(x-"):
        for flip in (False, True):
            x = -2.0 if flip else 2.0
            corrected, _, path = shots[text, x, -3.0, flip]
            results = []
            for probe in probes:
                probe.mid = []
                out = probe.sample(corrected, 0, flip, x, -3.0, 0.01)
                assert probe.points == path
                results.append((out["calls"], bytes(probe.trace), probe.mid))
            assert results[0] == results[1]
            calls, trace, mid = results[0]
            if text == "x-":
                assert calls == [100, 0, 0, 0, 0, 0]
                xs = [a for a, _, _ in iter_unpack("<3d", trace)]
                ys = [val(v) for v in mid]
                assert len(xs) == len(ys) == 100
                assert all(
                    b == a + 5 and b - (-3) >= 10 for a, b in zip(xs, ys, strict=True)
                )
                assert xs[0] == 2.005 and xs[-1] == 2
                assert xs.index(2.0) == 44 and len(set(xs)) == 45
                print(
                    "Bisection",
                    flip,
                    calls,
                    xs.index(2.0) + 1,
                    len(set(xs)),
                    ys[0],
                    ys[-1],
                )
            else:
                assert calls == [4800, 2400, 0, 0, 0, 0] and len(mid) == calls[0]
                print("Control", text, flip, calls, len(path) // 16)


def manager_inputs(shots):
    """Observe the owned parser argument in both original FunctionManagers."""
    import unicorn as uc
    from unicorn.x86_const import UC_X86_REG_RSI, UC_X86_REG_RSP
    from function_data_oracle import ArmClient, Functions, HIGH, X86Client, a64c

    trials = [(None, None), ("", None), ("x-", None)]
    for corrected, detail, _ in shots.values():
        trials.append(
            (corrected, [[tag, value if tag == 17 else 0] for tag, value in detail[0]])
        )
    for machine in (X86Client, ArmClient):
        fm = Functions(machine())
        e = fm.e
        parser = 0x446C4C if fm.arm else 0x4ED670
        if not fm.arm:
            assert e.rq(0x9BACF8) == parser
        seen = []

        def parse(u, _, size, user):
            if fm.arm:
                arg = u.reg_read(a64c.UC_ARM64_REG_X0)
                after = u.reg_read(a64c.UC_ARM64_REG_LR)
            else:
                arg = u.reg_read(UC_X86_REG_RSI)
                after = e.rq(u.reg_read(UC_X86_REG_RSP))
            cap, buf, n = unpack("<3Q", e.rd(arg, 24))
            assert cap == n and n < 256 and buf
            seen.append((after, buf, e.rd(buf, n).decode() if n else ""))

        handle = e.uc.hook_add(uc.UC_HOOK_CODE, parse, begin=parser, end=parser)
        sites = {}
        tokens = []
        for corrected, expected in trials:
            value, length = fm.text(corrected)
            seen.clear()
            fm.call(0x455E30, 0x488A9C, fm.manager, 71, *fm.text("raw"), value, length)
            ((after, owned, actual),) = seen
            assert actual == (corrected or "")
            slot = fm.field(71)
            assert (
                slot is not None
                and e.rq(slot + 24) == 3
                and e.rd(e.rq(slot + 32), 3) == b"raw"
            )
            assert (e.rq(slot + 48) == HIGH) == (corrected is None)
            if corrected is not None:
                assert e.rq(slot + 64) == length
                if length:
                    stored = e.rq(slot + 56)
                    assert (
                        stored != value
                        and owned != value
                        and e.rd(stored, length) == corrected.encode()
                    )
            mode = "absent" if corrected is None else "present"
            assert sites.setdefault(mode, after) == after
            copy = fm.copies(71)
            if expected is not None:
                assert copy == expected, (corrected, copy, expected)
            tokens.append(copy)
        e.uc.hook_del(handle)
        assert tokens[0] == tokens[1] == []
        assert tokens[2] == [[4, 0], [0, 0], [17, 0]]
        print(
            machine.__name__,
            len(tokens),
            {k: hex(v) for k, v in sites.items()},
            tokens[:3],
            flush=True,
        )
        if fm.arm:
            assert sites == dict(absent=0x488B2C, present=0x488B78)
        else:
            assert sites == dict(absent=0x455EDE, present=0x455F54)
    gc.collect()


def room_packets(shots):
    from recording_endpoint_oracle import Destination, Source, frame, team
    from room_cycle_oracle import HIGH

    from recording_corpus import Native

    native = Native()
    packets = []
    rounded = []

    class Captured(Source):
        def results(self):
            entries = super().results()
            for i, row in enumerate(entries):
                if row[0] == "path":
                    p = self.rq(self.gsm + 56) + 32 * i
                    assert self.rq(p) < HIGH and self.u32(p + 24) == self.owner
                    self.captured.append(self.rd(self.rq(p + 8), self.rq(p + 16) * 16))
            return entries

    for (text, x, y, flip), (corrected, _, raw) in shots.items():
        room = Captured(flip, False, 0.0, 5.0, 100)
        room.owner = sid = 74 if flip else 71
        captured = room.captured = []
        length, _ = room.submit(12 if flip else 11, sid, x, y, text)
        assert length == len(raw) // 16 and captured and all(p == raw for p in captured)
        a, b, c = map(json.loads, room.packets)
        assert a["FunctionInfo"] == dict(
            owner_id=sid, function=text, corrected_function=corrected
        )
        last = unpack("<2d", raw[-16:])
        assert b["FunctionPoints"] == dict(
            owner_id=sid, start_x=x, start_y=y, end_x=last[0]
        )
        effect = c["EffectInfo"]
        assert effect["effect_type"] == "ExplosionEffect"
        assert pack("<2d", effect["pos_x"], effect["pos_y"]) == raw[-16:]
        assert effect["start_tick"] == 160 + length // 30
        print(
            "Linux room", sid, corrected, length, last, effect["start_tick"], flush=True
        )
        batch = [
            frame("SoldierInfo", soldier_id=sid, player_id=sid - 1),
            team(2 if flip else 1, sid),
            frame("FunctionModeInfo", function_mode="NormalFunction"),
        ]
        batch.extend(len(body).to_bytes(2, "big") + body for body in room.packets)
        del room
        gc.collect()
        client = Destination()
        remote, plain, _ = client.receive(
            [frame("GameStateInfo", game_state="Setup")] + batch
        )
        saved = [json.loads(line)["event"] for line in plain.splitlines()[-3:]]
        received = {"EffectInfo": dict(effect)}
        for coord in ("pos_x", "pos_y"):
            before = effect[coord]
            after = native.receive(before)
            if bits(before) != bits(after):
                rounded.append(
                    (text, y, flip, coord, hex(bits(before)), hex(bits(after)))
                )
            received["EffectInfo"][coord] = after
        assert saved == remote[-3:] == [a, b, received], ("recorded", text, saved)
        assert pack(
            "<2d", *(saved[-1]["EffectInfo"][k] for k in ("pos_x", "pos_y"))
        ) == pack("<2d", *(received["EffectInfo"][k] for k in ("pos_x", "pos_y")))
        packets.append((sid, batch))
        del client
        gc.collect()
    assert len(rounded) == 14 and {row[3:] for row in rounded} == {
        ("pos_y", "0x402dfc28f5c29098", "0x402dfc28f5c29097")
    }
    print(
        "Recorded coordinate changes",
        len(rounded),
        sorted(set((c[-3], c[-2], c[-1]) for c in rounded)),
    )
    return packets


def receive(path, shots, packets):
    from remote_client_lifetime import Trial

    client = Trial(path, 77)
    expected = []
    for ((text, x, y, flip), (corrected, _, raw)), (sid, batch) in zip(
        shots.items(), packets, strict=True
    ):
        client.pc, client.events, client.sizes = [], [], []
        client.step("receive", b"".join(batch))
        assert sum(item[0] == "dispatch" for item in client.ops) == len(batch)
        rows, history = client.snapshot()
        (row,) = [r for r in rows if r[0] == sid]
        expected.append((corrected.encode(), sid - 1, sid))
        assert history == tuple(expected), ("history", text, history[-1:])
        assert row[1:3] == (text.encode(), corrected.encode()), ("text", text, row[1:3])
        assert row[3] == raw and client.sizes == [len(raw) // 16], (
            "path",
            text,
            x,
            y,
            flip,
            client.sizes,
        )
    print(
        "Linux receiver",
        len(expected),
        "rows",
        sum(len(r[2]) // 16 for r in shots.values()),
        "points",
    )
    del client
    gc.collect()


def run(p=None):
    m = Probe(p)
    rows = {}
    for text in TEXT:
        pair = m.expression(text)
        rows[text] = pair
        if not p:
            print(
                text,
                *[(tuple(a[0] for a in s), val(v), t, e) for s, v, t, e in pair],
                flush=True,
            )
    shots = {}
    for case in matrix():
        corr, detail, raw = shots[case] = m.shot(*case)
        if not p:
            print(
                case,
                corr,
                val(detail[1]),
                detail[2],
                len(raw) // 16,
                sha256(raw).hexdigest()[:12],
                flush=True,
            )
    assert sum(len(row[2]) // 16 for row in shots.values()) == 50679
    return rows, shots


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Run without -O")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--player", type=Path, nargs="+", required=True, action="extend"
    )
    parser.add_argument("--check", action="store_true", required=True)
    args = parser.parse_args()
    if len({p.resolve(strict=True) for p in args.player}) != len(args.player):
        parser.error("supply each player path only once")
    ref = run()
    verify_shots(*ref)
    android(ref[1])
    check_first_segment(ref[1])
    manager_inputs(ref[1])
    packets = room_packets(ref[1])
    receive(None, ref[1], packets)
    for p in args.player:
        got = run(p)
        for a, b in zip(ref, got, strict=True):
            for k in a:
                assert a[k] == b[k], (k, str(a[k])[:180], str(b[k])[:180])
        receive(p, ref[1], packets)
        print("PASS", len(ref[0]), len(ref[1]), p)
