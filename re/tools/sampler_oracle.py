#!/usr/bin/env python3
"""Run the Linux and Android samplers. Observe each call to the evaluator
from the sampler itself, excluding recursion inside the token tree.
"""
import math
import os
import struct
from collections import Counter

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_XMM0

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from module_container_oracle import AndroidOracle, MAGIC, a64c

OUT = ROOT / 'fixtures/sampler_truth.jsonl'
X86 = (0x3c2990, 0x3c2a1c, 0x3c262f, 0x3c26f0, 0x3c2734, 0x3c276f)
ARM = (0x3b5618, 0x3b5664, 0x3b5430, 0x3b54a4, 0x3b54cc, 0x3b54f0)


def bits(x):
    return struct.pack('>d', x).hex()


def digest(data):
    h = 0xcbf29ce484222325
    for byte in data:
        h = ((h ^ byte) * 0x100000001b3) & (2**64 - 1)
    return f'{h:016x}'


class Sampler:
    def __init__(self, machine):
        self.e = machine
        self.arm = isinstance(machine, AndroidOracle)
        self.sites = ARM if self.arm else X86
        self.reg = a64c.UC_ARM64_REG_D0 if self.arm else UC_X86_REG_XMM0
        for pc in self.sites:
            machine.uc.hook_add(UC_HOOK_CODE, self.arguments, begin=pc, end=pc)
        result = 0x3b561c if self.arm else 0x3c2995
        machine.uc.hook_add(UC_HOOK_CODE, self.mid_result, begin=result, end=result)
        compare = 0x3b567c if self.arm else 0x3c2a43
        machine.uc.hook_add(UC_HOOK_CODE, self.compare, begin=compare, end=compare)
        self.parsed = {}

    def mid_result(self, uc, *_):
        if self.calls[self.sites[0]] == 1:
            raw = uc.reg_read(self.reg) & (2**64 - 1)
            self.first_nan = math.isnan(struct.unpack('<d', struct.pack('<Q', raw))[0])

    def compare(self, uc, *_):
        # x86 ucomisd xmm1,xmm0 / AArch64 fcmp d0,d13. The half chord
        # is the low double in register 0 for both builds.
        self.comparisons += 1
        raw = uc.reg_read(self.reg) & (2**64 - 1)
        if math.isnan(struct.unpack('<d', struct.pack('<Q', raw))[0]):
            self.unordered += 1

    def arguments(self, uc, pc, *_):
        self.calls[pc] += 1
        raw = [uc.reg_read(self.reg + i) & (2**64 - 1) for i in range(3)]
        assert raw[2] == 0
        self.trace.extend(struct.pack('<3Q', *raw))

    def parse(self, text):
        if text in self.parsed:
            return self.parsed[text]
        e = self.e
        raw = text.encode()
        v, s, p = e.alloc(24), e.alloc(24), e.alloc(1 + len(raw))
        e.wr(p, raw)
        e.wr(s, struct.pack('<3Q', len(raw), p, len(raw)))
        if self.arm:
            e.call(0x446c4c, [s], sret=v, max_steps=30_000_000)
            assert e.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC
        else:
            e.invoke(0x4ed670, v, s, max_steps=30_000_000)
        assert 0 <= e.rq(v + 16) <= e.rq(v) < 1024
        self.parsed[text] = v
        return v

    def sample(self, text, mode, flip, x, y, step):
        self.trace, self.calls = bytearray(), Counter()
        self.comparisons = self.unordered = 0
        self.first_nan = False
        e = self.e
        v, out = self.parse(text), e.alloc(24)
        args = [x, y, step]
        if self.arm:
            e.call(0x3b5374, [v, flip, mode], args, sret=out, max_steps=12_000_000)
            assert e.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC
        else:
            e.invoke(0x3c2530, out, v, flip, mode, xmm=args, max_steps=12_000_000)
        cap, ptr, n = struct.unpack('<3Q', e.rd(out, 24))
        assert 1 <= n <= cap < 65536
        calls = [self.calls[pc] for pc in self.sites]
        assert (calls[:2] == [0, 0]) == bool(mode)
        assert calls[3] == calls[4] == calls[5]
        assert calls[1] == self.comparisons
        assert self.unordered == int(text in ('ln(x)', 'sqrt(x-0.003)'))
        if text == 'sqrt(0.004-x)':
            assert self.first_nan and n > 1
        self.points = e.rd(ptr, n * 16)
        return dict(text=text, flip=flip, mode=mode, args=list(map(bits, args)), calls=calls,
                    capacity=cap, size=n, first_nan=self.first_nan, half_nan=self.unordered,
                    trace=digest(self.trace), points=digest(self.points))


def cases():
    for text, x, y, step in [
        ('0', 24.94, 0., .01), ('0', 24., 0., .5), ('0', 25., 0., .01),
        ('x-24', 24., 0., .25), ('x*y', 24.25, 0., .5),
        ('1', 24.95, 1., .01), ('x+y', 1., 14.9, .125),
        ("y'", 24.9, 0., .01), ('', 24.9, 0., .01), ('', 24.9, -1., .01),
        ('0', 1., 15., .25), ('-1', 1., -15., .25),
        ('0', 24.999, 0., .001), ('0', 24.999, 0., .0009),
        ('0', 1., 0., -.25), ('0', 1., 0., -0.),
        ('0', 1., 0., 222.), ('0', 1., 0., float('inf')),
        ('0', 1., 0., float('nan')),
    ]:
        for mode in (0, 1):
            for flip in (False, True):
                yield text, mode, flip, -x if flip else x, y, step
    # For the first Normal attempt, the full chord fits the tolerance
    # but the second chord is longer. Trace a retry from a shorter interval.
    for flip in (False, True):
        yield '(x-24.999)*(x-25.0035)*3464', 0, flip, -24.999 if flip else 24.999, 0., .01
        yield 'sqrt(0.004-x)', 0, flip, -0. if flip else 0., 0.04841, .01
        yield 'sqrt(x-0.003)', 0, flip, -0. if flip else 0., 0.036061, .01
        yield 'ln(x)', 0, flip, 24.99 if flip else -24.99, 0., 49.99
        yield 'sin(x)', 0, flip, 24.99 if flip else -24.99, 0., 49.99
        yield '0', 0, flip, 1., 0., 0.
        yield 'x+y', 1, flip, -24.97 if flip else 24.97, 0.2, .1


def collect():
    x, a = Sampler(LinuxOracle()), Sampler(AndroidOracle())
    raw = bytearray()
    rows = []
    for case in cases():
        left, right = x.sample(*case), a.sample(*case)
        assert x.points == a.points
        raw.extend(x.trace)
        raw.extend(x.points)
        if x.trace != a.trace:
            # ODE 0 * infinity. The hardware targets generate opposite NaN
            # signs. Keep the two raw fingerprints; don't erase either sign.
            assert case[1] == 1 and case[-1] == float('inf')
            assert len(x.trace) == len(a.trace)
            sign_pairs = Counter((a_bits[0], b_bits[0]) for a_bits, b_bits in zip(
                struct.iter_unpack('<Q', x.trace), struct.iter_unpack('<Q', a.trace)) if a_bits != b_bits)
            assert sign_pairs == {(0xfff8000000000000, 0x7ff8000000000000): 300}
            left['android_trace'] = right['trace']
            right['android_trace'], right['trace'] = right['trace'], left['trace']
        assert left == right, (case, left, right)
        rows.append(left)
    if dest := os.environ.get('GW2_SAMPLER_BYTES'):
        with open(dest, 'wb') as f:
            f.write(raw)
    print('bytes', len(raw), 'points', sum(r['size'] for r in rows),
          'calls', [sum(r['calls'][i] for r in rows) for i in range(6)],
          'NaN sign cases', sum('android_trace' in r for r in rows))
    return rows


def correction_rows():
    from denom_drawers_truth import v2_cases, v3_cases

    x, arm = LinuxOracle(), AndroidOracle()
    assert x.rq(0x9bacf0) == 0x3c5f70

    def call(e, raw, point, flip):
        text, start = e.alloc(1 + len(raw)), e.alloc(24)
        e.wr(text, raw)
        e.wr(start, point)
        android = e is arm
        output = []
        for addr in ([0x3b79a8, 0x3b7c70] if android else [0x3c5c50, 0x3c5f70]):
            result = e.alloc(24)
            args = (text, len(raw), start, flip)
            if android:
                e.call(addr, args, sret=result, max_steps=30_000_000)
                assert e.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC
            else:
                e.invoke(addr, result, *args, max_steps=30_000_000)
            cap, p, n = struct.unpack('<3Q', e.rd(result, 24))
            assert 0 <= n <= cap < 4096
            output.append([cap, e.rd(p, n).decode()])
        assert e.rd(text, len(raw)) == raw and e.rd(start, 24) == point
        return output

    for case, text, px, py, flag in v2_cases() + v3_cases() + [
        ('extend', 'x' + ' ' * 79, 1.0, 0.0, 0),
        ('repeat', '(' * 18 + 'x', 1.0, 1.0, 1),
        ('unicode', 'π🙂(x)', 1.0, 2.0, 0),
        ('unicode-close', '(((猫(x', 1.0, 2.0, 1),
        ('mixed', '))(((x + 7)(', -1.0, -12.345, 0),
        ('round', '(((x', 1.25, 1.3125, 0),
    ]:
        args = (text.encode(), struct.pack('<3d', px, py, 0.0), flag)
        left, right = call(x, *args), call(arm, *args)
        # V2-14 and V2-15 pass raw register contents outside the bool ABI.
        # Never construct an invalid Rust bool. Keep the ELF observations.
        if flag not in (0, 1):
            assert left == call(x, args[0], args[1], bool(flag & 255))
            assert right == call(arm, args[0], args[1], bool(flag))
        if flag == 0x100:
            assert left != right
        else:
            assert left == right, (case, left, right)
        yield dict(case=case, text=text, start=[bits(px), bits(py)], flag=flag,
                   corrected=left[0], offset=left[1], android=right if flag == 0x100 else None)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, collect(), write)
    jsonl(OUT.with_name("correction_string_truth.jsonl"), list(correction_rows()), write)
