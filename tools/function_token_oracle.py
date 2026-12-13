#!/usr/bin/env python3
"""Exercise the supplied token evaluator, including its actual Debug formatter.

Stop before the panic runtime, read the location and format argument, and
hand that argument to the same image's String formatter. Only tags 18 and
19 naturally reach the error. Other tags are explicit formatter probes.
"""
import ctypes as ct
import struct

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import (
    UC_X86_REG_RDI, UC_X86_REG_RDX, UC_X86_REG_RIP, UC_X86_REG_RSI, UC_X86_REG_XMM0,
)

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from math_function_native import Math
from module_container_oracle import AndroidOracle, MAGIC, a64c


def bits(value):
    return struct.pack('>d', value).hex()


class Tokens:
    def __init__(self, machine):
        self.e = machine
        self.arm = isinstance(machine, AndroidOracle)
        if self.arm:
            self.pc, self.ret = a64c.UC_ARM64_REG_PC, MAGIC
            self.regs = (a64c.UC_ARM64_REG_X0, a64c.UC_ARM64_REG_X1, a64c.UC_ARM64_REG_X2)
            self.d0 = a64c.UC_ARM64_REG_D0
            self.entry = (0x44520c, 0x4452d4)
            self.panic = (0x4452d0, 0x445528)
            self.template, self.debug, self.location = 0x17c60a, 0x3c10fc, 0x8540a8
        else:
            self.pc, self.ret = UC_X86_REG_RIP, 0xdeadbeef
            self.regs = (UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX)
            self.d0 = UC_X86_REG_XMM0
            self.entry = (0x4eb920, 0x4eb9d0)
            self.panic = (0x4eb9c5, 0x4ebbda)
            self.template, self.debug, self.location = 0x1a24a2, 0x47ffb0, 0x95fe90
            assert machine.rq(0x9ba718) == 0x91ded0
        for pc in self.panic:
            machine.uc.hook_add(UC_HOOK_CODE, lambda uc, *_: uc.emu_stop(), begin=pc, end=pc)
        p, n, line, column = struct.unpack('<QQII', machine.rd(self.location, 24))
        assert (machine.rd(p, n), line, column) == (b'src/math_function.rs', 184, 24)

    def message(self, tok):
        e = self.e
        ptr, arguments, out = e.alloc(8), e.alloc(16), e.alloc(24)
        e.wq(ptr, tok)
        e.wr(arguments, struct.pack('<QQ', ptr, self.debug))
        if self.arm:
            e.call(0x82fa28, (self.template, arguments), sret=out, max_steps=300000)
            assert e.uc.reg_read(self.pc) == self.ret
        else:
            e.invoke(0x91ded0, out, self.template, arguments)
        cap, p, n = struct.unpack('<QQQ', e.rd(out, 24))
        assert 0 < n <= cap < 2048
        return e.rd(p, n).decode()

    def run(self, raw, values, recursive=False):
        e = self.e
        tok = e.alloc(16)
        e.wr(tok, raw)
        args = (tok,)
        if recursive:
            vec, cursor = e.alloc(24), e.alloc(8)
            e.wr(vec, struct.pack('<3Q', 1, tok, 1))
            e.wq(cursor, 0)
            args = (vec, cursor)
        if self.arm:
            e.call(self.entry[recursive], args, dregs=values, max_steps=300000)
        else:
            e.call(self.entry[recursive], args, xmm=values, max_steps=300000)
        pc = e.uc.reg_read(self.pc)
        assert e.rd(tok, 16) == raw
        if recursive:
            assert e.rq(cursor) == 1
        if pc == self.panic[recursive]:
            template, arg, location = [e.uc.reg_read(reg) for reg in self.regs]
            assert (template, e.rq(arg + 8), location) == (self.template, self.debug, self.location)
            assert e.rq(e.rq(arg)) == tok
            result = 'panic'
        else:
            assert pc == self.ret, hex(pc)
            result = f'{e.uc.reg_read(self.d0) & (2**64 - 1):016x}'
        return result, self.message(tok)


def cases():
    for a, b in ((2., 3.), (.125, -1.25), (-1., 2.), (0., 0.)):
        for tag in range(20 if a == 2. else 18):
            yield tag, -5.25, a, b
    for v in (-0., 0., 3., 1e-7, 1e24, float('nan'), float('inf'), -float('inf')):
        yield 17, v, 1., 2.


def rows():
    linux, android = Tokens(LinuxOracle()), Tokens(AndroidOracle())
    image = Math()
    native = ct.CFUNCTYPE(ct.c_double, ct.c_void_p, ct.c_double, ct.c_double)(image.base + 0x4eb920)
    for tag, payload, a, b in cases():
        raw = struct.pack('<Qd', tag, payload)
        x, text = linux.run(raw, (a, b))
        y, other = android.run(raw, (a, b))
        assert text == other, (tag, text, other)
        if tag >= 18:
            assert x == y == 'panic'
            for vm in (linux, android):
                assert vm.run(raw, (a, b, 0.), recursive=True) == ('panic', text)
            value = x
        else:
            # Use native Linux libm for the reference, including log(0).
            value = bits(native(ct.create_string_buffer(raw), a, b))
            if value != x:
                assert (tag, a) in {(10, 0.), (11, 0.)}
                assert (value, x) == ('fff0000000000000', '7ff8000000000000')
            if value != y:
                assert (tag, a) in {(7, 0.), (9, -1.), (11, -1.)}
                signs = ('fff8000000000000', '7ff8000000000000')
                assert (value, y) == (signs[::-1] if tag == 11 else signs)
        row = dict(tag=tag, payload=bits(payload), a=bits(a), b=bits(b), value=value, formatted=text)
        if x != value:
            row['linux_emu'] = x
        if y != value:
            row['android'] = y
        yield row


class Printer(Tokens):
    """Recursive String returns, including absent operands, in return order."""
    def __init__(self, machine):
        super().__init__(machine)
        if self.arm:
            self.print_entry, self.print_ret, self.print_error = 0x445a38, 0x446504, 0x446530
            self.print_loc = 0x8540c0
        else:
            self.print_entry, self.print_ret, self.print_error = 0x4ec160, 0x4ece6c, 0x4ece9b
            self.print_loc = 0x95fea8
        p, n, line, column = struct.unpack('<QQII', machine.rd(self.print_loc, 24))
        assert (machine.rd(p, n), line, column) == (b'src/math_function.rs', 285, 28)
        for pc in [self.print_entry, self.print_ret, self.print_error]:
            machine.uc.hook_add(UC_HOOK_CODE, self.observe, begin=pc, end=pc)

    def observe(self, uc, pc, *_):
        e = self.e
        if pc == self.print_entry:
            out, function, cursor = [uc.reg_read(reg) for reg in self.regs]
            assert (function, cursor) == (self.vec, self.cursor)
            self.stack.append((out, e.rq(cursor)))
        elif pc == self.print_ret:
            out, start = self.stack.pop()
            cap, p, n = struct.unpack('<QQQ', e.rd(out, 24))
            assert 0 <= n <= cap < 65536
            self.frames.append((start, e.rq(self.cursor), cap, e.rd(p, n).decode() if n else ''))
        else:
            template, arg, loc = [uc.reg_read(reg) for reg in self.regs]
            assert (template, e.rq(arg + 8), loc) == (self.template, self.debug, self.print_loc)
            self.bad = e.rq(e.rq(arg))
            assert self.bad == self.data + (e.rq(self.cursor) - 1) * 16
            uc.emu_stop()

    def render(self, raw, start):
        e = self.e
        self.frames, self.stack, self.bad = [], [], None
        n = len(raw) // 16
        self.data = e.alloc(max(len(raw), 16))
        if raw:
            e.wr(self.data, raw)
        self.vec, self.cursor, out = e.alloc(24), e.alloc(8), e.alloc(24)
        e.wr(self.vec, struct.pack('<QQQ', n, self.data, n))
        e.wq(self.cursor, start)
        e.wr(out, b'\xa5' * 24)
        # Both internal ABIs pass the result slot first. ARM64 uses x0 here.
        e.call(self.print_entry, (out, self.vec, self.cursor), max_steps=4000000)
        pc = e.uc.reg_read(self.pc)
        if pc == self.print_error:
            assert self.bad is not None
            return self.frames, e.rq(self.cursor), self.message(self.bad)
        assert pc == self.ret and not self.stack and self.frames
        assert self.frames[-1][0] == start
        return self.frames, e.rq(self.cursor), None


def text_cases():
    for i, line in enumerate((ROOT / 'fixtures/to_text.tsv').read_text().splitlines()):
        encoded, text = line.split('\t')
        pairs = (t.split(':') for t in encoded.split(';') if t != '-')
        raw = b''.join(struct.pack('<QQ', int(tag), int(v, 16)) for tag, v in pairs)
        yield dict(index=i), raw, 0, text
    for tags, start in [
        ([], 0), ([0], 1), ([1], 3), ([0, 1, 2], 1), ([4, 3, 17, 1, 0], 1),
        ([5], 0), ([14], 0), ([3], 0), ([3, 1], 0), ([3, 0, 17, 19], 0),
        ([18], 0), ([19], 0), ([3, 0, 18], 0), ([14, 19], 0), ([18, 0], 1),
        ([9] * 16 + [0], 0), ([3] * 12 + [17] * 13, 0),
    ]:
        raw = b''.join(struct.pack('<Qd', tag, 2.0) for tag in tags)
        yield dict(tags=tags), raw, start, None


def text_rows():
    x, a = Printer(LinuxOracle()), Printer(AndroidOracle())
    for case, raw, start, expected in text_cases():
        left, right = x.render(raw, start), a.render(raw, start)
        assert left == right, (case, left, right)
        frames, end, error = left
        if expected is not None:
            assert error is None and frames[-1][-1] == expected, (case, frames, expected)
        yield dict(**case, start=start, end=end, frames=frames, error=error)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(ROOT / 'fixtures/function_token_truth.jsonl', list(rows()), write)
    traces = list(text_rows())
    print('subtree returns', sum(len(row['frames']) for row in traces),
          'errors', sum(row['error'] is not None for row in traces))
    jsonl(ROOT / 'fixtures/function_string_truth.jsonl', traces, write)
