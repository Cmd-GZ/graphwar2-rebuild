#!/usr/bin/env python3
"""Trace both original parsers at the two calls inside MathFunction::new.

Compare the matched fragments, FunctionToken::new returns, converter
input and final prefix vector. Only CONST has a defined f64 payload.
For fragments the regex cannot emit, call the token constructor directly.
Also compare recursive evaluation from selected cursors. For invalid
bracket tags stop at the panic call before entering the panic runtime.
"""

import struct

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import (UC_X86_REG_RIP, UC_X86_REG_RAX, UC_X86_REG_RDI, UC_X86_REG_RDX,
                               UC_X86_REG_RSI, UC_X86_REG_XMM0)

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle, MAGIC, a64c

WORDS = "x y y' + - * / ^ sqrt log ln exp abs sin cos tan 42 ( )".split()
FRAGMENTS = WORDS + [
    "", " ", "pi", "π", "n", "e", "ˆ", "−", "PI", "X", "x2", "sine", "sinx", ".",
    ".5", "2.", "-0", "+3", "1e-2", "1e309", "NaN", "-inf", "1.0000000000000002",
]
EXPRESSIONS = [
    "", "?!🙂", "()", ")(", "x", "-", "+", "*", "^", "sin", "x+", "+y", "--x",
    "x--y", "x++y", "x//y", "x^(+)", "x*()", "()x", "x+)3", "x)y+z", "x)(y",
    "x))sin(y", "(x+y)(x-y)", "2(x)y", "-x^2", "x^-y", "-2^3^2", "2^3^2",
    "sin-x", "sin cos -x^2", "sin(-x)", "2^sin-x^2", "x*sin-y", "sinx^2",
    "++-x", "(+)-(-)", "2/-3", "2/(-3)", "sqrt-1", "ln(exp(2))", "sin(cos(x))",
    "sin^2(x)", ")-x", "x+2)3", "1e-2", "5..2", ".3.4 5.", "πΠPiπn", "PIπExP(x)", "2ˆ3", "2^3", "x−y",
    "Y'y’Y''", "X\u0000*π +\nY'", "ＳＩＮ ３x 猫 y", "spinx", "sinπ", "abs-2^x",
    "0.00000000000000001", "9007199254740993", "1.0000000000000002",
]


# f(3, -2, 0.5), tag 17 = 2.0. Start indices include end and past end.
CURSORS = [
    ([], 0), ([0], 1), ([0], 2), ([0, 1, 2], 0), ([0, 1, 2], 1), ([0, 1, 2], 2),
    ([3, 6, 0, 1, 2], 0), ([3, 6, 0, 1, 2], 1), ([3, 6, 0, 1, 2], 2),
    ([4, 17, 0, 1], 0), ([5], 0), ([5, 5, 1], 0), ([7, 0, 1], 0),
    ([8, 0, 17], 0), ([9, 6, 17, 17], 0), ([13, 1], 0), ([14], 0), ([15], 0),
    ([6, 8, 14, 17, 0], 0), ([6, 0], 0), ([3, 6, 0, 1], 0), ([3, 18, 1], 0),
    ([18, 0], 0), ([19, 0], 0), ([0, 19], 0), ([0, 19], 1),
]

def token(tag, bits):
    assert 0 <= tag <= 20
    return f'17:{bits & (2**64-1):016x}' if tag == 17 else str(tag)


class Parser:
    def __init__(self, e):
        self.e = e
        self.arm = isinstance(e, AndroidOracle)
        if self.arm:
            self.pattern = e.rd(0x19dcb4, 77).decode()
            self.constructor = 0x3c0da0
            self.args = (a64c.UC_ARM64_REG_X0, a64c.UC_ARM64_REG_X1, a64c.UC_ARM64_REG_X2)
            self.result = (a64c.UC_ARM64_REG_X0, a64c.UC_ARM64_REG_D0)
            sites = (0x446ed8, 0x446edc, 0x4471b4)
        else:
            self.pattern = e.rd(0x1c4347, 77).decode()
            self.constructor = e.rq(0x9bac20)
            assert self.constructor == 0x47fd60
            self.args = (UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX)
            self.result = (UC_X86_REG_RAX, UC_X86_REG_XMM0)
            sites = (0x4eda69, 0x4eda6c, 0x4edd1f)
        for site, hook in zip(sites, (self.before_token, self.after_token, self.converter)):
            e.uc.hook_add(UC_HOOK_CODE, hook, begin=site, end=site)

    def before_token(self, uc, *_):
        p, n = map(uc.reg_read, self.args[:2])
        assert 0 < n <= self.length
        self.matched.append(self.e.rd(p, n).decode())

    def after_token(self, uc, *_):
        self.raw.append(token(*map(uc.reg_read, self.result)))

    def vector(self, v):
        cap, p, n = struct.unpack('<3Q', self.e.rd(v, 24))
        assert n <= cap and n < 4096
        return ' '.join(token(*struct.unpack('<QQ', self.e.rd(p + 16*i, 16))) for i in range(n))

    def converter(self, uc, *_):
        v, start, end = map(uc.reg_read, self.args)
        assert self.infix is None and start == 0 and end + 1 == self.e.rq(v + 16)
        assert self.vector(v + 24) == ''
        self.infix = self.vector(v)

    def string(self, s):
        data = s.encode()
        p = self.e.alloc(len(data) + 1)
        self.e.wr(p, data)
        return p, len(data)

    def fragment(self, s):
        self.e.invoke(self.constructor, *self.string(s))
        return token(*map(self.e.uc.reg_read, self.result))

    def parse(self, s):
        e = self.e
        p, self.length = self.string(s)
        text, out = e.alloc(24), e.alloc(24)
        e.wr(text, struct.pack('<3Q', self.length, p, self.length))
        e.wr(out, b'\xff' * 24)
        self.infix, self.matched, self.raw = None, [], []
        if self.arm:
            e.call(0x446c4c, (text,), sret=out, max_steps=30_000_000)
            assert e.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC
        else:
            e.invoke(0x4ed670, out, text, max_steps=30_000_000)
        assert len(self.matched) == len(self.raw) and '20' not in self.raw
        assert bool(self.raw) == (self.infix is not None)
        return dict(text=s, matched=self.matched, raw=' '.join(self.raw),
                    infix=self.infix or '', prefix=self.vector(out))


    def evaluate(self, tags, start):
        e = self.e
        v, cursor = e.alloc(24), e.alloc(8)
        n = len(tags)
        data = e.alloc(max(n, 1) * 16)
        e.wr(data, b''.join(struct.pack('<Qd', t, 2.0 if t == 17 else 0.0) for t in tags))
        e.wr(v, struct.pack('<3Q', n, data, n))
        e.wq(cursor, start)
        args = (3.0, -2.0, 0.5)
        panic = 0x445528 if self.arm else 0x4ebbda
        if self.arm:
            e.call(0x4452d4, (v, cursor), dregs=args, max_steps=100000, stop_at=panic)
            pc = e.uc.reg_read(a64c.UC_ARM64_REG_PC)
            assert pc in (MAGIC, panic)
        else:
            stop = e.uc.hook_add(UC_HOOK_CODE, lambda uc, *_: uc.emu_stop(), begin=panic, end=panic)
            try:
                e.call(0x4eb9d0, (v, cursor), xmm=args, max_steps=100000)
                pc = e.uc.reg_read(UC_X86_REG_RIP)
                assert pc in (0xdeadbeef, panic)
            finally:
                e.uc.hook_del(stop)
        bits = e.uc.reg_read(self.result[1]) & (2**64-1)
        return dict(tags=tags, start=start, end=e.rq(cursor),
                    result='panic' if pc == panic else f'{bits:016x}')


def rows():
    x, a = Parser(LinuxOracle()), Parser(AndroidOracle())
    # Complete 20-entry table and a second table truncated before the two brackets.
    expected = struct.pack('<20I', 2, 2, 2, 7, 7, 4, 6, 6, 4, 3, 3, 3, 3, 3, 3, 3, 3, 2, 1, 1)
    for vm, address in [(x.e, 0x1c4838), (a.e, 0x19e18c)]:
        assert vm.rd(address, 80) == expected
        assert vm.rd(address + 80, 72) == expected[:72]
        assert vm.rd(address + 152, 8) != expected[72:]
    assert x.pattern == a.pattern
    yield dict(pattern=x.pattern)
    for tags, start in CURSORS:
        left, right = x.evaluate(tags, start), a.evaluate(tags, start)
        assert left == right, (left, right)
        yield left
    for s in FRAGMENTS:
        left, right = x.fragment(s), a.fragment(s)
        assert left == right, (s, left, right)
        yield dict(fragment=s, token=left)
    # Run all ordered pairs of raw tags. Spaces prevent larger regex matches.
    for s in EXPRESSIONS + [' '.join(w + ' ' + nxt for nxt in WORDS) for w in WORDS]:
        left, right = x.parse(s), a.parse(s)
        assert left == right, (s, left, right)
        yield left


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(ROOT / 'fixtures/math_function_truth.jsonl', list(rows()), write)
