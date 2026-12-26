"""Run 2.0.60 offset and print samples in Unicorn. Compare the live player or a known prior inline build."""

import argparse
import hashlib
import struct
from pathlib import Path

from eval_oracle import linux_math_symbol
from function_token_oracle import AndroidOracle, LinuxOracle, Printer, offset_cases, offset_result
from player_machine import DI, DX, IP, SI, SP, Machine
from unicorn import UC_HOOK_CODE
from unicorn.arm64_const import (
    UC_ARM64_REG_X0,
    UC_ARM64_REG_X1,
    UC_ARM64_REG_X2,
    UC_ARM64_REG_X20,
)
from unicorn.x86_const import UC_X86_REG_R14, UC_X86_REG_XMM0 as X0, UC_X86_REG_XMM1 as X1

OLD = "186ddb093d88be0fa1ac870a6c3e26f2223ec3ac45ef459ccedfdef4eac9d870"


def raw(tags):
    return b"".join(struct.pack("<Qd", tag, i + 0.125) for i, tag in enumerate(tags))


def run(vm, inputs):
    e = vm.e
    regs = (UC_ARM64_REG_X0, UC_ARM64_REG_X1, UC_ARM64_REG_X2) if vm.arm else (DI, SI, DX)
    calls = (0x4451A0, 0x4451BC) if vm.arm else (0x4EB8C0, 0x4EB8D8)
    sym = e.imports[e.rq(0x8AFC48 if vm.arm else 0x9BAC30)]
    assert sym.split("@")[0] == "memmove", sym
    rows, moves = [], []

    def observe(u, pc, *_):
        dst, src, size = (u.reg_read(r) for r in regs)
        vec = u.reg_read(UC_ARM64_REG_X20 if vm.arm else UC_X86_REG_R14)
        base, n = e.rq(vec + 8), e.rq(vec + 16)
        assert (src - dst) == 16
        if pc == calls[0]:
            assert dst == base + 16 * (n - 1) and size == 0
        else:
            assert dst == base and size == (n - 1) * 16
        moves.append((calls.index(pc), size))

    for pc in calls:
        e.uc.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)
    for data in inputs:
        moves.clear()
        panic, after = offset_result(vm, data)
        n = len(data) // 16
        layers = (n - len(after) // 16) // 2
        assert after == data[16 * layers : 16 * (n - layers)]
        assert moves == [m for k in range(layers) for m in ((0, 0), (1, 16 * (n - 2 * k - 2)))]
        rows.append((panic, after, list(moves)))
    return rows


class Old(Machine):
    def host(self, u, name):
        if name == "memmove":
            assert u.reg_read(SI) - u.reg_read(DI) == 16
            self.moves.append((1, u.reg_read(DX)))
        return super().host(u, name)

    def run(self, tags):
        self.moves = []
        data = raw(tags)
        p = self.alloc(len(data) + 48)
        self.wr(p, data + b"\xa6" * 48)
        sp = self.STACK_BASE + self.STACK_SIZE - 0x4000
        self.wr(sp + 0x158, struct.pack("<3Q", len(tags) + 3, p, len(tags)))
        self.uc.reg_write(SP, sp)
        self.uc.reg_write(UC_X86_REG_R14, len(tags))
        self.uc.emu_start(0x4CA488, 0x4CA550, count=1000000)
        assert self.uc.reg_read(IP) == 0x4CA550
        cap, q, n = struct.unpack("<3Q", self.rd(sp + 0x158, 24))
        assert (
            (cap, q) == (len(tags) + 3, p)
            and n <= len(tags)
            and self.rd(p + len(data), 48) == b"\xa6" * 48
        )
        return self.rd(p, n * 16), self.moves


class BadToken(Exception):
    pass


class Player(Machine):
    def __init__(self, path):
        super().__init__(path)
        self.pc = self.pick("::MathFunction>::remove_offset")
        self.rounding.update(
            {
                name: linux_math_symbol(self.libm, name)
                for name in ("sin", "cos", "tan", "log", "log10", "exp")
            }
        )
        self.power = linux_math_symbol(self.libm, "pow", 2)

        def stopped(u, *_):
            template, location = u.reg_read(DI), u.reg_read(DX)
            assert self.rd(template + 1, 14) == b"Invalid token "
            assert self.rd(self.rq(location), self.rq(location + 8)) == b"src/math_function.rs"
            raise BadToken

        panic = self.one("core::panicking::panic_fmt")
        self.uc.hook_add(UC_HOOK_CODE, stopped, begin=panic, end=panic)

    def host(self, u, name):
        if name == "memmove":
            dst, src, size = (u.reg_read(r) for r in (DI, SI, DX))
            n = self.rq(self.vec + 16)
            assert src == dst + 16
            if size == 0:
                assert dst == self.data + (n - 1) * 16
                self.moves.append((0, 0))
            else:
                assert dst == self.data and size == (n - 1) * 16
                self.moves.append((1, size))
        if name == "pow":

            def get(reg):
                return struct.unpack("<d", (u.reg_read(reg) & ((1 << 64) - 1)).to_bytes(8, "little"))[0]

            out = self.power(get(X0), get(X1))
            u.reg_write(X0, int.from_bytes(struct.pack("<d", out), "little"))
            return
        return super().host(u, name)

    def run(self, data):
        self.moves = []
        self.data = p = self.alloc(len(data) + 48)
        self.vec = self.alloc(24)
        length = len(data) // 16
        pad = b"\xa6" * 48
        self.wr(p, data + pad)
        self.wr(self.vec, struct.pack("<3Q", length + 3, p, length))
        invalid = False
        try:
            self.invoke(self.pc, self.vec)
        except BadToken:
            invalid = True
        cap, q, n = struct.unpack("<3Q", self.rd(self.vec, 24))
        assert (cap, q) == (length + 3, p) and n <= length and self.rd(p + len(data), 48) == pad
        return invalid, self.rd(p, n * 16), self.moves


def main(path, player):
    old = None
    if path:
        if hashlib.sha256(path.read_bytes()).hexdigest() != OLD:
            raise ValueError("--previous requires the pinned b835bbe0 player")
        old = Old(path)
        assert old.pick("GraphwarFunctionEvolutionator>::calculate_functions_old") == 0x4CA0F0
    x, a = Printer(LinuxOracle()), Printer(AndroidOracle())
    cases = [
        [],
        [0],
        [3, 0, 17],
        [4, 3, 0, 17, 17],
        [4, 6, 0, 17, 17],
        [3, 0, 1],
        [3, 6, 0, 17],
        [3] * 16 + [0] + [17] * 16,
    ]
    constants = (-0.0, -5.25, 0.125, 3.0, 22.0)
    inputs = [
        b"".join(struct.pack("<Qd", tag, constants[i % 5]) for i, tag in enumerate(tags))
        for tags in offset_cases()
    ]
    inputs.extend(map(raw, cases))
    rows = run(x, inputs)
    assert rows == run(a, inputs)
    if player:
        live = Player(player)
        for i, (expected, data) in enumerate(zip(rows, inputs, strict=True)):
            actual = live.run(data)
            assert actual == expected, (i, actual, expected)
        print(f"Player: {len(inputs)} vectors, panic and memmove sequence matched")
    corpus = rows[: -len(cases)]
    stats = (
        len(corpus),
        sum(panic for panic, _, _ in corpus),
        sum(bool(m) for _, _, m in corpus),
        sum(len(m) for _, _, m in corpus),
    )
    assert stats == (109, 3, 33, 142)
    print("offset_cases Linux=Android (vectors / panic / changed / moves)", stats)
    count = 0
    for tags, (panic, after, moves) in zip(cases, rows[-len(cases) :], strict=True):
        assert not panic
        layers = len(moves) // 2
        if old:
            body, trace = old.run(tags)
            assert (body, trace) == (after, moves[1::2])
        print(
            "input",
            tags,
            "layers",
            layers,
            "Linux=Android",
            [v for _, v in moves],
            "old " + repr([v for _, v in trace]) if old else "",
        )
        count += layers
    assert count == 20
    seen = []
    for pc in (0x4EC160, 0x4ECC95, 0x4ECCAD, 0x4ED20A, 0x4ECCB3):
        x.e.uc.hook_add(UC_HOOK_CODE, lambda _, pc, *args: seen.append(hex(pc)), begin=pc, end=pc)
    for tags, text in (
        ([10], "log()"),
        ([10, 0], "log(x)"),
        ([14, 0], "sin(x)"),
        ([10, 10, 0], "log(log(x))"),
    ):
        seen.clear()
        frames, cursor, err = x.render(raw(tags), 0)
        assert (frames, cursor, err) == a.render(raw(tags), 0) and frames[-1][-1] == text and err is None
        assert seen.count("0x4eccb3") == tags.count(10)
        assert seen.count("0x4ed20a") == tags.count(10) - (tags[-1] == 10)
        print(text, seen)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--previous", type=Path)
    ap.add_argument("--player", type=Path)
    args = ap.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O, the token oracle uses assertions.")
    main(args.previous, args.player)
