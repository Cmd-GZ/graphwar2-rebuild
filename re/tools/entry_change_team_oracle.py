#!/usr/bin/env python3
"""Run the original Linux change-team callback (ELF RVA 0x4c5b50) in Unicorn.

Only add_event is intercepted, to record its input tag/payload; the callback's
branches and borrow bookkeeping execute original instructions. Panic entry is
observed before unwinding, so post-panic borrow words are not truth assertions.
--check compares the generated text fixture without writing it.
"""
import argparse
import hashlib
from pathlib import Path
import struct

from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RSP

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent
FIXTURE = ROOT / 'fixtures/entry_change_team_truth.tsv'
SHA256 = '9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187'


def original_code():
    data = (REPO_ROOT / '.reference/upstream/libgraphwarrust.so').read_bytes()
    assert hashlib.sha256(data).hexdigest() == SHA256, 'wrong original binary'
    phoff = struct.unpack_from('<Q', data, 32)[0]
    phsize, phnum = struct.unpack_from('<HH', data, 54)
    for i in range(phnum):
        typ, _, off, va, _, size, _, _ = struct.unpack_from('<II6Q', data, phoff + i * phsize)
        if typ == 1 and va <= 0x4c5b50 < va + size:
            start = off + 0x4c5b50 - va
            return data[start:start + 0xa9]
    raise AssertionError('callback segment not found')


def run(code, present, outer, inner, arg):
    uc = Uc(UC_ARCH_X86, UC_MODE_64)
    for addr, size in [(0x4c5000, 0x1000), (0x9ba000, 0x1000),
                       (0x10000000, 0x1000), (0x20000000, 0x10000)]:
        uc.mem_map(addr, size)
    uc.mem_write(0x4c5b50, code)
    push, panic, done = 0x10000000, 0x10000100, 0x10000200
    uc.mem_write(push, b'\xc3')
    def wq(addr, value):
        uc.mem_write(addr, struct.pack('<Q', value & ((1 << 64) - 1)))
    wq(0x9bac80, push)
    wq(0x9ba6d0, panic)
    capture, state, queue, stack = 0x20000000, 0x20001000, 0x20002000, 0x2000fff8
    wq(capture, state)
    uc.mem_write(capture + 8, struct.pack('<i', arg))
    wq(state + 0x10, outer)
    wq(state + 0x1f8, queue if present else 0)
    wq(queue + 0x10, inner)
    wq(stack, done)
    uc.reg_write(UC_X86_REG_RDI, capture)
    uc.reg_write(UC_X86_REG_RSP, stack)
    result = ['ok', '-', '-']
    finished = False
    def hook(uc, address, size, _):
        nonlocal finished
        if address == push:
            assert result[1] == "-", "callback pushed more than once"
            assert uc.reg_read(UC_X86_REG_RDI) == queue + 0x18
            ptr = uc.reg_read(UC_X86_REG_RSI)
            result[1:] = [f'{struct.unpack("<Q", uc.mem_read(ptr, 8))[0]:016x}',
                          str(struct.unpack('<i', uc.mem_read(ptr + 8, 4))[0])]
        elif address == panic:
            finished = True
            result[0] = 'panic'
            uc.emu_stop()
        elif address == done:
            finished = True
            uc.emu_stop()
    uc.hook_add(UC_HOOK_CODE, hook)
    uc.emu_start(0x4c5b50, done + 1, count=200)
    assert finished, 'original callback did not reach return or panic'
    post = [str(struct.unpack('<q', uc.mem_read(p + 0x10, 8))[0]) for p in (state, queue)]
    return result + (post if result[0] == 'ok' else ['-', '-'])


def render():
    code = original_code()
    lines = ['# Original Linux callback 0x4c5b50; sha256=' + SHA256,
             '# add_event records inputs; panic stops before unwind (no post-panic state claim).',
             'present\touter_borrow\tinner_borrow\targ\toutcome\ttag_word\tpayload\tpost_outer\tpost_inner']
    cases = [(p, 0, 0, a) for p in (0, 1) for a in (0, 7, -1, -2147483648, 2147483647)]
    cases += [(p, b, 0, 7) for p in (0, 1) for b in (1, -1)]
    cases += [(1, 0, b, 7) for b in (1, -1)]
    # No queue: inner borrow word must not be consulted.
    cases += [(0, 0, 1, 7), (0, 0, -1, 7)]
    for case in cases:
        lines.append('\t'.join(map(str, case)) + '\t' + '\t'.join(run(code, *case)))
    return '\n'.join(lines) + '\n'


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args()
    result = render()
    if args.check:
        assert FIXTURE.read_text() == result, 'original-machine-code fixture changed'
    else:
        FIXTURE.write_text(result)
    print('original change-team callback: 18 cases, ' + ('fixture matches' if args.check else 'fixture written'))
