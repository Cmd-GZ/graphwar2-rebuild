#!/usr/bin/env python3
"""Compare original Linux 2.0.60 campaign shots with its standalone math path.

Each expression gets a fresh original server. Supply deterministic entropy,
clock and framed requests, including a scripted second player on shared turns.
No game client, network, player save files, or patched game state.
With --player, also check a local optimized build in a third emulator.
"""

import argparse
import gc
import struct
from pathlib import Path

from eval_oracle import linux_math_symbol
from player_machine import Machine, XMM0

from unicorn.x86_const import UC_X86_REG_RCX as CX, UC_X86_REG_RSP as SP

from campaign_open_oracle import Campaign, callbacks, DI, DX, SI, frame
from linux_oracle import LinuxOracle, _require as check

CASES = ("0", "x", "y", "y'", "sin(x)+0.125*y", "(X+π", "x/", "")
HUMAN = 90


def vec(g, ptr, stride=1):
    cap, start, count = struct.unpack("<3Q", g.rd(ptr, 24))
    check(count <= cap <= 65536, (cap, count))
    return g.rd(start, stride * count) if count else b""


def tokens(g, ptr):
    # Only the number variant has a defined f64 payload.
    return [
        (tag, bits if tag == 17 else None) for tag, bits in struct.iter_unpack("<QQ", vec(g, ptr, 16))
    ]


def standalone(g, text, mode, args, radius):
    """Invoke Linux routines in a separate emulator with no level or server."""
    value, raw = g.alloc(24), text.encode()
    buf = g.alloc(len(raw) + 1)
    g.wr(buf, raw)
    if mode:
        g.wr(value, struct.pack("<3Q", len(raw), buf, len(raw)))
    else:
        start = g.alloc(24)
        g.wr(start, struct.pack("<3d", *args[:2], radius))
        g.invoke_sparse(0x3C5C50, value, buf, len(raw), start, 0)
    corrected = vec(g, value).decode()
    tree, out = g.alloc(24), g.alloc(24)
    g.invoke_sparse(0x4ED670, tree, value)
    parsed = tokens(g, tree)
    for reg, x in enumerate(args):
        g.xmm_set(reg, x)
    g.invoke_sparse(0x3C2530, out, tree, 0, mode)
    return corrected, parsed, vec(g, out, 16)


class Player(Machine):
    """Run only the correction, parser and sampler from an optimized Linux build."""

    def __init__(self, library):
        super().__init__(library)
        graph = "<gw2_rebuild::graphwar_shot_calculator::GraphwarShotCalculator>"
        self.adjust = self.one(graph + "::calculate_corrected_function")
        self.parse = self.one("<gw2_rebuild::math_function::MathFunction>::new")
        self.sample = self.one(graph + "::calculate_function")
        self.rounding["sin"] = linux_math_symbol(self.libm, "sin")
        self.base = self.heap_ptr

    def evaluate(self, text, mode, args, radius):
        check(not self.blocks, self.blocks)
        self.frees.clear()
        self.heap_ptr = self.base
        string, tree, out = (self.alloc(24) for _ in range(3))
        raw = text.encode()
        if mode:
            buf = self.new(len(raw), 1) if raw else 1
            self.wr(buf, raw)
            self.wr(string, struct.pack("<3Q", len(raw), buf, len(raw)))
        else:
            buf, start = self.alloc(len(raw) + 1), self.alloc(24)
            self.wr(buf, raw)
            self.wr(start, struct.pack("<3d", *args[:2], radius))
            self.invoke(self.adjust, string, buf, len(raw), start, 0)
        corrected = vec(self, string).decode()
        self.invoke(self.parse, tree, string)
        parsed = tokens(self, tree)
        for i, x in enumerate(args):
            self.uc.reg_write(XMM0 + i, struct.unpack("<Q", struct.pack("<d", x))[0])
        self.invoke(self.sample, out, tree, 0, mode)
        points = vec(self, out, 16)
        for ptr in (out, tree):
            cap, data, _ = struct.unpack("<3Q", self.rd(ptr, 24))
            if cap:
                self.discard(data, cap * 16, 8)
        check(not self.blocks, self.blocks)
        check(self.heap_ptr < self.HEAP_BASE + self.HEAP_SIZE)
        return corrected, parsed, points


def requests(pid, text):
    return frame("FunctionUpdateRequest", player_id=pid, function=text) + frame(
        "FunctionFireRequest", player_id=pid
    )


class FirstTurn(Campaign):
    def process_events(self):
        self.invoke_sparse(0x3D3630, self.handler)

    def prepare_math(self, level):
        self.bind_function_math()
        if level in (9, 15, 18, 20):
            # At seed 77 these levels otherwise open with the CPU's turn.
            rng = self.invoke(self.rq(0x9BB290))
            for _ in range(2):
                self.invoke(0x47F700, rng + 16)


class Trial(FirstTurn):
    def begin(self, level):
        self.prepare_math(level)
        seen = []
        self.trace(callbacks()[level][0], lambda u, pc: seen.append(pc))
        self.dispatch(f"level_{level}")
        stream = self.step()["stream"]
        turns = {t["player_id"]: t["soldier_id"] for e in stream if (t := e.get("TurnInfo"))}
        modes = {e["FunctionModeInfo"]["function_mode"] for e in stream if "FunctionModeInfo" in e}
        mode = int(level >= 16)
        check(modes == {("NormalFunction", "DiffEqFunction")[mode]}, (level, modes))
        check(
            len(seen) == 1 and HUMAN in turns and len(turns) == 1 + int(level in (11, 14)),
            (level, seen, turns),
        )
        # Earlier candidate positions can occur before the accepted layout.
        pos = {p["entity_id"]: p for e in stream if (p := e.get("PosInfo"))}
        return turns, mode, pos

    def launch(self, level, text, direct, player):
        turns, mode, pos = self.begin(level)
        sid = turns[HUMAN]
        start = (pos[sid]["pos_x"], pos[sid]["pos_y"])
        radius = pos[sid]["radius"]
        positions = []
        self.trace(0x3C5C50, lambda u, _: positions.append(self.rd(u.reg_read(CX), 24)))
        parsed, sampled, returned, flags, seen = [], [], [], [], []

        def capture(u, pc):
            check(u.reg_read(DI) == self.gsm)
            if pc == 0x470EB0:
                seen.append(pc)
                return
            raw = self.rd(u.reg_read(DX), u.reg_read(CX)).decode() if pc == 0x475F50 else None
            seen.append((self.rd(self.gsm + 288, 1)[0], u.reg_read(SI) & 0xFFFFFFFF, raw))

        def parse(u, _):
            parsed.append((self.rq(u.reg_read(SP)), vec(self, u.reg_read(SI)).decode()))

        def sample(u, _):
            check(self.rq(u.reg_read(SP)) == 0x3C30C7)
            sampled.append(
                (
                    u.reg_read(DX) & 255,
                    u.reg_read(CX) & 255,
                    tuple(self.xmm_get(i) for i in range(3)),
                    tokens(self, u.reg_read(SI)),
                    u.reg_read(DI),
                )
            )

        for pc in (0x475F50, 0x4754C0, 0x470EB0):
            self.trace(pc, capture)
        self.trace(0x4ED670, parse)
        self.trace(0x3C2BC0, lambda u, _: flags.append(self.rd(u.reg_read(SI) + 56, 4)))
        self.trace(0x3C2530, sample)
        self.trace(0x3C30C7, lambda *_: returned.append(vec(self, sampled[-1][-1], 16)))
        submitted = {pid: text if pid == HUMAN else "x/" for pid in turns}
        packets = b"".join(requests(p, s) for p, s in submitted.items())
        response = self.step(3, receive=[(8, packets)])
        check(not response["closed"] and response["connections"] == [[89, 8]])
        check(response["dispatch"] == [[89, 34], [89, 32]] * len(turns))
        expected = [(2, p, s) for p, v in submitted.items() for s in (v, None)]
        check(seen == expected + [0x470EB0], seen)
        events = response["stream"]
        info = [f for e in events if (f := e.get("FunctionInfo")) and f["owner_id"] == sid]
        check(
            [row["function"] for row in info] == [text, text]
            and info[0]["corrected_function"] is None,
            info,
        )
        corrected = info[1]["corrected_function"]
        for event, key in (("FunctionFire", "soldier_id"), ("FunctionPoints", "owner_id")):
            check([e[event][key] for e in events if event in e].count(sid) == 1)
        check(flags == [bytes((1, mode, 1, 0))], flags)
        check(len(turns) == len(returned) == len(sampled))
        check(sorted(p[0] for p in sampled) == list(range(len(turns))))
        check(all(m == mode and a[2] == 0.01 for _, m, a, _, _ in sampled))
        prefix = [s for pc, s in parsed if pc == 0x3C6003]
        final = [s for pc, s in parsed if pc == 0x455F54]
        check(not prefix if mode else len(prefix) == len(turns) and text in prefix, parsed)
        check(len(final) == len(turns) and corrected in final, parsed)
        [(args, tree, points)] = [
            (a, t, p) for (flip, _, a, t, _), p in zip(sampled, returned, strict=True) if not flip
        ]
        check(args[:2] == start, (args, start))
        expected_positions = [
            struct.pack("<3d", pos[s]["pos_x"], pos[s]["pos_y"], pos[s]["radius"])
            for s in turns.values() if not mode
        ]
        check(sorted(positions) == sorted(expected_positions), (level, text, positions, expected_positions))
        # Fetch the radius separately. The third sampler argument is the step.
        reference = standalone(direct, text, mode, args, radius)
        check(
            (corrected, tree, points) == reference,
            (level, text, corrected, tree, len(points), reference[:2], len(reference[-1])),
        )

        if player is not None:
            rebuilt = player.evaluate(text, mode, args, radius)
            check(
                rebuilt == reference,
                (
                    "player",
                    level,
                    text,
                    rebuilt[:2],
                    len(rebuilt[2]),
                    reference[:2],
                    len(reference[2]),
                ),
            )

        if text == "x":
            # Resubmit identical frames after leaving WaitingForFunctions.
            seen.clear()
            count = len(parsed)
            late = self.step(4, receive=[(8, requests(HUMAN, text))])
            check(late["dispatch"] == [[89, 34], [89, 32]])
            check(seen == [(4, HUMAN, text), (4, HUMAN, None)], seen)
            check(late["stream"] == [{"Tick": {"current_tick": 4}}], late["stream"])
            check(len(parsed) == count and len(sampled) == len(turns))
        return args, corrected, points


def check_level(level, player):
    direct = LinuxOracle()
    direct.bind_function_math()
    shots = {}
    for value in CASES:
        try:
            shots[value] = Trial().launch(level, value, direct, player)
        except Exception:
            print("failed", level, repr(value))
            raise
        gc.collect()
    check(len({a for a, _, _ in shots.values()}) == 1)
    pts = {s: p for s, (_, _, p) in shots.items()}
    check(pts["0"] == pts[""] == pts["y'"] and (pts["0"] == pts["y"]) == (level < 16))
    check(pts["x"] != pts["0"] and len(pts["x/"]) == 16)
    counts = [len(p) // 16 for p in pts.values()]
    print(f"{level:2d}", shots["0"][0][:2], counts, shots["(X+π"][1])
    return sum(counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", type=Path, help="Compare with the optimized Linux player's math")
    args = parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O for upstream server assertions")
    print("level, origin, pre-collision point counts for", CASES, "and corrected '(X+π'")
    player = Player(args.player) if args.player else None
    count = sum(check_level(level, player) for level in range(21))
    check(count == 541935, count)
    if player is not None:
        print("Player correction strings, active token bits and all coordinates match")
    print(len(CASES) * 21, "shots matched standalone math,", count, "points, 21 late controls")


if __name__ == "__main__":
    main()
