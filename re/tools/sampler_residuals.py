#!/usr/bin/env python3
"""Compare two frozen residual DiffEq shots on Linux x86-64 using Unicorn.

Replay the §314 planning protocol, then call each image's parser,
sampler and evaluator without feeding them a path or a recorded result.
Only the scalar math imports are bound to the selected libm. Requires the
two trusted input images, frozen replay corpus and a built prefire utility.
"""

import argparse
from bisect import bisect_right
from collections import Counter
import ctypes as ct
from dataclasses import dataclass
from itertools import zip_longest
from hashlib import sha256
import os
from pathlib import Path
from struct import Struct, pack, unpack

from capstone import CS_ARCH_X86, CS_MODE_64, CS_OP_IMM, CS_OP_MEM, CS_OP_REG, Cs
from capstone.x86 import X86_REG_RIP
from unicorn import UC_HOOK_CODE

from eval_oracle import linux_math_symbol
from linux_math_probe import inspect_image
from linux_oracle import REF_DIR, _require as check
from math_function_native import Math, STEAM_LIBM_SHA
from parser_boundaries import Side, q
from player_machine import DI, IP, SI, XMM0, Machine, player_elf_machines
import prefire_math as pm
from sampler_calls import X86, scan

U64 = (1 << 64) - 1
VEC = Struct("<3Q")
POINT = Struct("<2Q")
SLOPE = Struct("<II4Q")  # stage, import index, x, y, y', result
SCALAR = Struct("<cQQ")  # first letter, argument, result (all three are unary)
TRIAL = Struct("<II5Q?")  # point, import index, h, next y, dy, chord, abs(chord-step), pass
NAMES = {"exp", "sin", "cos"}


def word(value):
    return unpack("<Q", pack("<d", value))[0]


def number(bits):
    return unpack("<d", q(bits))[0]


def take(rows, layout, i):
    return layout.unpack_from(rows, i * layout.size)


def xmm(ins, index=0):
    op = ins.operands[index]
    check(op.type == CS_OP_REG, (ins.mnemonic, ins.op_str))
    return XMM0 + int(ins.reg_name(op.reg).removeprefix("xmm"))


def trial_sites(side, start, stop):
    # k4 returns before the h/6 accumulation and the tolerance comparison.
    # The original calls a chord helper, the player may inline the square root.
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    code = list(md.disasm(side.elf.read(start, stop - start), start))
    pos = next(i for i, ins in enumerate(code) if ins.mnemonic == "ucomisd")
    test, jump = code[pos : pos + 2]
    check(jump.mnemonic == "ja" and jump.operands[0].type == CS_OP_IMM, "tolerance branch")
    (divide,) = (i for i in code[:pos] if i.mnemonic == "divsd")
    delta, error = (i for i in code[:pos] if i.mnemonic == "subsd")
    op = divide.operands[1]
    check(op.type == CS_OP_MEM and op.mem.base == X86_REG_RIP, "division constant")
    check(side.elf.read(divide.address + divide.size + op.mem.disp, 8) == pack("<d", 6.0), "h/6")
    regs = {
        divide.address: xmm(divide),
        delta.address: xmm(delta),
        delta.address + delta.size: xmm(delta),
        error.address: xmm(error),
        test.address: xmm(test, 1),
    }
    check(len(regs) == 5 and list(regs) == sorted(regs), "trial instructions")
    return regs, xmm(test), jump.address + jump.size, jump.operands[0].imm


@dataclass(frozen=True)
class Shot:
    text: str
    x: float
    y: float


@dataclass
class Trace:
    tokens: tuple
    capacity: int
    points: bytes
    trials: bytearray
    slopes: bytearray
    calls: bytearray


class Sampler(Machine):
    def __init__(self, path, *, reference=False):
        super().__init__(path, reference=reference)
        tag = "linux" if reference else "player"
        image = Side(path, tag)
        target, slots, abi = inspect_image(path, original=reference)
        check(abi == "vec", "expected a Vec receiver")
        self.stubs = {self.rq(slot): name for slot, name in slots.items()}
        check(set(self.stubs.values()) == {f"{n}@GLIBC_2.2.5" for n in pm.IMPORTS}, "scalar import versions")
        self.parser = 0x4ED670 if reference else self.pick("::MathFunction>::new")
        start, stop, grow, sites, returns = scan(image, tag, target, False)
        self.entry = start
        if reference:
            check(set(sites) == set(X86), "original calls")
        else:
            check(start == self.pick("::GraphwarShotCalculator>::calculate_function"), "sampler entry")
            check(target == self.pick("::MathFunction>::evaluate_recursive"), "evaluator entry")
        self.stage = {site: k for k, site in enumerate(sorted(sites), 1)}
        self.returns = returns
        self.regs, self.tol, rejected, self.passed = trial_sites(image, sorted(returns)[3], stop)
        check_pc = max(self.regs)
        if reference:
            check(check_pc == 0x3C27EE and self.passed == 0x3C2840, "original tolerance branch")
        print(
            tag,
            "new, sample, eval, k1..4, tolerance, grow",
            *map(hex, (self.parser, start, target, *sorted(sites)[:4], check_pc, grow)),
        )
        for pc in sites:
            self.watch(pc, self.before)
        for pc in returns:
            self.watch(pc, self.after)
        for pc in self.regs:
            self.watch(pc, self.trial)
        for pc in (rejected, self.passed):
            self.watch(pc, self.branch)
        self.watch(grow, self.growth)
        self.running = False

    def watch(self, addr, func):
        self.uc.hook_add(UC_HOOK_CODE, func, begin=addr, end=addr)

    def host(self, u, name):
        if name not in pm.IMPORTS:
            return super().host(u, name)
        check(self.running and self.active and name in NAMES, name)
        check(self.stubs.get(u.reg_read(IP)) == f"{name}@GLIBC_2.2.5", "unexpected math import")
        arg = u.reg_read(XMM0) & U64
        result = word(self.scalar[name](number(arg)))
        self.trace.calls.extend(SCALAR.pack(name[0].encode(), arg, result))
        self.ncalls += 1
        u.reg_write(XMM0, result)

    def growth(self, u, pc, *_):
        if not self.running:
            return
        cap, buf, n = VEC.unpack(self.rd(u.reg_read(DI), VEC.size))
        check(cap == n == self.capacity and not self.active, ("old capacity", cap, n))
        if cap:
            check(self.blocks[buf] == (16 * cap, 8), ("old allocation", cap, n))
            self.old_buffers.append(buf)
        else:
            check(buf == 8, "empty pointer")
        self.capacity = max(cap * 2, 4)

    def before(self, u, pc, *_):
        stage = self.stage[pc]
        check(not self.active and stage in self.expected, ("order", pc, stage))
        self.active = stage
        self.cursor = u.reg_read(SI)
        check(u.reg_read(DI) == self.vec and self.rq(self.cursor) == 0, "receiver/cursor")
        self.args = tuple(u.reg_read(XMM0 + j) & U64 for j in range(3))
        check(self.args[-1] == 0, "y'")
        if stage == 1:
            self.outer += 1
        self.begin = self.ncalls

    def after(self, u, pc, *_):
        stage = self.stage[self.returns[pc]]
        check(self.active == stage and self.rq(self.cursor) == 6, "evaluator return")
        self.trace.slopes.extend(SLOPE.pack(stage, self.begin, *self.args, u.reg_read(XMM0) & U64))
        self.expected = (stage + 1,) if stage < 4 else ()
        self.active = 0

    def trial(self, u, pc, *_):
        check(not self.expected and not self.active, "trial order")
        self.values.append(u.reg_read(self.regs[pc]) & U64)
        if len(self.values) == 5:
            check(u.reg_read(self.tol) & U64 == word(0.001), "tolerance")

    def branch(self, u, pc, *_):
        passed = pc == self.passed
        check(len(self.values) == 5 and passed == (number(self.values[-1]) < 0.001), "branch")
        self.trace.trials.extend(TRIAL.pack(self.outer, self.ncalls, *self.values, passed))
        self.expected = (1,) if passed else (2,)
        self.values.clear()

    def sample(self, shot, libs):
        source, self.vec, out = (self.alloc(VEC.size) for _ in range(3))
        raw = shot.text.encode()
        p = self.new(len(raw), 1)
        self.wr(p, raw)
        self.wr(source, q(len(raw), p, len(raw)))
        self.invoke(self.parser, self.vec, source)
        cap, ptr, n = VEC.unpack(self.rd(self.vec, VEC.size))
        check(n == 6 <= cap and self.blocks[ptr] == (16 * cap, 8), "parsed token allocation")
        before = self.rd(ptr, n * 16)
        # Only the Const variant has a defined payload.
        tokens = tuple((tag, value if tag == 17 else None) for tag, value in POINT.iter_unpack(before))
        self.trace = Trace(tokens, 0, b"", bytearray(), bytearray(), bytearray())
        self.scalar = {name: linux_math_symbol(libs[name], name, 1) for name in NAMES}
        self.old_buffers = []
        self.capacity = self.ncalls = self.outer = self.active = 0
        self.expected = (1,)
        self.values = []
        self.running = True
        for j, value in enumerate((shot.x, shot.y, 0.01)):
            self.uc.reg_write(XMM0 + j, word(value))
        self.invoke(self.entry, out, self.vec, 1, 1, timeout_us=120_000_000)  # Team 2, DiffEq
        self.running = False
        check(
            self.rd(self.vec, VEC.size) == q(cap, ptr, n) and self.rd(ptr, n * 16) == before, "token mutation"
        )
        cap, ptr, n = VEC.unpack(self.rd(out, VEC.size))
        check(not self.active and not self.values and self.expected == (1,), "completion")
        check(n == self.outer and 0 < n <= cap == self.capacity, ("output length", n, self.outer, cap))
        check(self.blocks[ptr] == (16 * cap, 8), "point allocation")
        check(all(b in self.frees and b not in self.blocks for b in self.old_buffers), "growth leak")
        self.trace.capacity = cap
        self.trace.points = self.rd(ptr, n * 16)
        check(self.trace.points[:16] == pack("<dd", shot.x, shot.y), "start")
        return self.trace


def checked_prefix(binary, case, branch):
    inputs, _ = pm.plan(binary, case, branch)
    _, roster, owner, text, _, _ = inputs
    team, (x, y), _ = roster[owner]
    check(team == "Team2", "flip")
    # Only the uncorrected DiffEq input enters the direct sampler.
    return (case, branch), inputs, Shot(text, x, y)


def anchor(trace, room):
    # Independently exercise the original room, including its own choice of
    # sampler arguments. There is no historical endpoint in either invocation.
    _, points, calls, _, accepted, attempts, third = room
    check(trace.points == points, "original room points")
    records = bytearray()
    for name, (arg,), result in calls:
        check(name in NAMES, name)
        records.extend(SCALAR.pack(name[0].encode(), word(arg), word(result)))
    check(records == trace.calls, "original room math imports")
    stages = list(SLOPE.iter_unpack(trace.slopes))
    check({k for phase, k, *_ in stages if phase == 3} == third, "room k3 positions")
    for (x, y), (argx, argy) in zip(
        POINT.iter_unpack(points), ((i, j) for phase, _, i, j, *_ in stages if phase == 1), strict=True
    ):
        check(argx == (x ^ (1 << 63)) and argy == y, "k1 origin")
    kept = [0]
    for trial, (i, k, dx, dy) in zip(TRIAL.iter_unpack(trace.trials), attempts, strict=True):
        p, end, h, y, change, _, _, passed = trial
        check((p, end, h, change) == (i, k, word(dx), word(dy)), ("room trial", i, k))
        # The last trial passes the tolerance test but exits at the bounds.
        if passed and p < len(accepted):
            check(y == take(points, POINT, p)[1], ("room next y", p))
            kept.append(end)
    check(kept == accepted and p == len(accepted) and passed, "room acceptance sequence")


FIELDS = {"calls": SCALAR, "slopes": SLOPE, "trials": TRIAL, "points": POINT}


def first(layout, a, b):
    for i, (x, y) in enumerate(zip_longest(layout.iter_unpack(a), layout.iter_unpack(b))):
        if x != y:
            return i, x, y
    raise AssertionError("no differing row")


def differences(a, b):
    check(a.tokens == b.tokens and a.capacity == b.capacity, "tokens / final capacity")
    errors = {}
    for name, layout in FIELDS.items():
        x, y = getattr(a, name), getattr(b, name)
        if x != y:
            errors[name] = first(layout, x, y)
    return errors


def describe(label, t):
    totals = tuple(len(getattr(t, k)) // layout.size for k, layout in FIELDS.items())
    print(
        label,
        "imports slopes trials points",
        *totals,
        "capacity",
        t.capacity,
        "points SHA256",
        sha256(t.points).hexdigest(),
    )


def sensitivity(host, steam):
    idx, a, b = first(SCALAR, host.calls, steam.calls)
    check(a[:2] == b[:2] and a[0] == b"e", "first exp")
    k, u, v = first(SLOPE, host.slopes, steam.slopes)
    check(u[:-1] == v[:-1], "first slope arguments")
    trial, x, y = first(TRIAL, host.trials, steam.trials)
    check(x[:3] == y[:3], "first trial h")
    p, _, _ = first(POINT, host.points, steam.points)
    decision = next(
        (
            (i, r[0])
            for i, (r, s) in enumerate(zip(TRIAL.iter_unpack(host.trials), TRIAL.iter_unpack(steam.trials)))
            if r[-1] != s[-1]
        ),
        None,
    )
    print(
        "First exp, slope (index k import), trial, decision (trial point), point:",
        idx,
        (k, u[0], u[1]),
        trial,
        decision,
        p,
    )
    end = take(host.slopes, SLOPE, k + 1)[1]
    changed = [i for i in range(u[1], end) if take(host.calls, SCALAR, i) != take(steam.calls, SCALAR, i)]
    check(changed, "first differing slope imports")
    j = changed[0]
    print(
        "First differing slope results",
        number(u[-1]).hex(),
        number(v[-1]).hex(),
        "first changed import in slope",
        j,
        take(host.calls, SCALAR, j)[0].decode(),
    )


def swap(oracle, shot, base, alternate, base_lib, other_lib):
    # The intervention changes the binding, never the coordinates or the path.
    mixed = oracle.sample(shot, dict(base_lib, exp=other_lib["exp"]))
    # Same endpoints are insufficient. Require that the comparator catches
    # BOTH the baseline drift and the remaining internal-only differences.
    check(differences(base, mixed).keys() == FIELDS.keys(), "inert exp control")
    errors = differences(alternate, mixed)
    check(errors.keys() == {"calls", "slopes"}, ("exp control", errors))
    changes = Counter()
    for a, b in zip(SCALAR.iter_unpack(alternate.calls), SCALAR.iter_unpack(mixed.calls), strict=True):
        check(a[0] == b[0], "scalar order")
        if a != b:
            changes[a[0].decode()] += 1
    ends = [(k, passed) for _, k, *_, passed in TRIAL.iter_unpack(mixed.trials)]
    cuts = [k for k, _ in ends]
    indices = Counter()
    for a, b in zip(SLOPE.iter_unpack(alternate.slopes), SLOPE.iter_unpack(mixed.slopes), strict=True):
        check(a[:2] == b[:2], "slope order")
        if a != b:
            phase, k = a[:2]
            indices["args"] += a[2:-1] != b[2:-1]
            indices["results"] += a[-1] != b[-1]
            # k1 is reused across trials. Only k2-k4 belong to a single one.
            category = "k1" if phase == 1 else ("pass" if ends[bisect_right(cuts, k)][1] else "reject")
            indices[category] += 1
    print(
        "Same trials and points as target. Changed calls",
        dict(changes),
        "slope rows",
        dict(indices),
        "first call and slope",
        errors["calls"][0],
        errors["slopes"][0],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--player", type=Path, action="append", required=True)
    parser.add_argument("--libm231", type=Path, required=True)
    args = parser.parse_args()
    if (
        not __debug__
        or os.environ.get("LD_PRELOAD")
        or os.environ.get("GW2_SETTLE_ORDER", "sample") != "sample"
    ):
        parser.error("run without -O, LD_PRELOAD or GW2_SETTLE_ORDER")
    players = player_elf_machines(args.player)
    check(all(em == 62 for em in players.values()), "Linux x86-64 players required")
    binary = args.binary.resolve(strict=True)
    print("prefire SHA256", sha256(binary.read_bytes()).hexdigest())
    host = Path("/usr/lib/libm.so.6").resolve(strict=True)
    steam = args.libm231.resolve(strict=True)
    for path, digest in ((host, pm.HOST_SHA), (steam, STEAM_LIBM_SHA)):
        check(sha256(path.read_bytes()).hexdigest() == digest, ("libm", path))
        print("libm SHA256", digest)
    libraries = {
        "host": dict.fromkeys(pm.IMPORTS, ct.CDLL(str(host))),
        "sniper": dict.fromkeys(pm.IMPORTS, Math(libm231=steam).lib),
    }
    # Freeze all three input projections before attempting any comparison.
    selected = [checked_prefix(binary, c, b) for c, b in ((pm.CASE, 0), (pm.TWO, 0), (pm.TWO, 1))]
    oracle = Sampler(REF_DIR / "game/libgraphwarrust.so", reference=True)
    expected = {}
    for key, inputs, shot in selected:
        print("Original", key)
        rooms = {name: pm.send(lib, *inputs) for name, lib in libraries.items()}
        (pm.trace_diff if key[0] == pm.CASE else pm.trace_second)(rooms["host"], rooms["sniper"])
        for name, lib in libraries.items():
            result = oracle.sample(shot, lib)
            anchor(result, rooms[name])
            describe(name, result)
            expected[key, name] = result
        del rooms
        sensitivity(expected[key, "host"], expected[key, "sniper"])
        if args.negative:
            for src, dst in (("host", "sniper"), ("sniper", "host")):
                print("Exchange", src, "with", dst, "exp")
                swap(oracle, shot, expected[key, src], expected[key, dst], libraries[src], libraries[dst])
    for path in players:
        candidate = Sampler(path.resolve(strict=True))
        for key, _, shot in selected:
            print("Player", key)
            for name, lib in libraries.items():
                result = candidate.sample(shot, lib)
                errors = differences(expected[key, name], result)
                check(not errors, ("first differing row per field", errors))
                describe(name, result)
    print("Matched", len(players), "player(s) on 3 prefixes and 2 scalar bindings each")


if __name__ == "__main__":
    main()
