#!/usr/bin/env python3
"""Compare original x86-64 parsing and evaluation on the host CPU to Rust.

Unlike the emulator this executes the original SSE2 instructions and
uses the host's libm directly. No instruction hooks. Never load a different
build at these addresses. Input and output allocations use the image's
own allocator entry points.
"""

import argparse
import ctypes as ct
import hashlib
import platform
import struct
from pathlib import Path

import parse_matrix as matrix
from linux_oracle import REPO_ROOT, SHA256


STEAM_LIBM_SHA = '5461e535328078fb72f25f7ca2bf36bc71c415bbf573ccdfa289a7b796ddfdd3'


def isolated_image(path, libm):
    """Bind the original ELF to the pinned Steam Runtime libm in a private namespace."""
    libm = Path(libm).resolve(strict=True)
    if hashlib.sha256(libm.read_bytes()).hexdigest() != STEAM_LIBM_SHA:
        raise ValueError("expected the x86-64 Steam Runtime sniper libm-2.31.so")
    glibc = ct.CDLL(None)
    glibc.dlmopen.restype = ct.c_void_p
    glibc.dlmopen.argtypes = [ct.c_long, ct.c_char_p, ct.c_int]
    glibc.dlinfo.argtypes = [ct.c_void_p, ct.c_int, ct.c_void_p]
    glibc.dlerror.restype = ct.c_char_p
    # LM_ID_NEWLM = -1. Do not change Python's libm or the default receiver.
    handle = glibc.dlmopen(-1, bytes(libm), 2)  # RTLD_NOW
    namespace = ct.c_long()
    if not handle or glibc.dlinfo(handle, 1, ct.byref(namespace)) or not namespace.value:
        raise RuntimeError(glibc.dlerror() or "RTLD_DI_LMID failed")
    elf = glibc.dlmopen(namespace.value, bytes(path), 2)
    if not elf:
        raise RuntimeError(glibc.dlerror())
    return ct.CDLL(None, handle=elf)


class Math:
    def __init__(self, *, libm231=None, image=None):
        if platform.system() != 'Linux' or platform.machine() != 'x86_64':
            raise SystemExit('requires Linux x86-64')
        path = Path(image) if image is not None else REPO_ROOT / '.reference/upstream/libgraphwarrust.so'
        if hashlib.sha256(path.read_bytes()).hexdigest() != SHA256:
            raise SystemExit('unsupported libgraphwarrust.so')
        self.lib = ct.CDLL(str(path)) if libm231 is None else isolated_image(path, libm231)
        p, u, d = ct.c_void_p, ct.c_size_t, ct.c_double
        base = ct.cast(self.lib.gdext_rust_init, p).value - 0x4dc6e0
        self.base = base
        self.alloc = ct.CFUNCTYPE(p, u, u)(base + 0x528060)
        self.dealloc = ct.CFUNCTYPE(None, p, u, u)(base + 0x528070)
        self.new = ct.CFUNCTYPE(None, p, p)(base + 0x4ed670)
        self.evaluate = ct.CFUNCTYPE(d, p, p, d, d, d)(base + 0x4eb9d0)

    def evaluate_tokens(self, tokens, x, y=0., dy=0.):
        """Evaluate an existing prefix Vec on the host without parsing or formatting it.

        The Linux entry borrows the vector. Const values are raw u64 bit patterns.
        """
        data = b''.join(struct.pack('<QQ', tag, payload) for tag, payload in tokens)
        buf = ct.create_string_buffer(data)
        vec = (ct.c_size_t * 3)(len(tokens), ct.addressof(buf), len(tokens))
        pos = ct.c_size_t()
        result = self.evaluate(vec, ct.byref(pos), x, y, dy)
        assert pos.value == len(tokens)
        return result

    def parse_eval(self, text):
        data = text.encode()
        size = max(1, len(data))
        buf = self.alloc(size, 1)
        if not buf:
            raise MemoryError(size)
        ct.memmove(buf, data, len(data))
        vec = ct.c_size_t * 3
        out = vec()
        self.new(out, vec(size, buf, len(data)))  # consumes String
        cap, ptr, count = out
        if count > cap or count > 4 * len(data) + 1:
            raise RuntimeError('unexpected MathFunction layout')
        try:
            raw = ct.string_at(ptr, count * 16)
            tokens = [[tag, f'{bits:016x}' if tag == 17 else '0000000000000000']
                      for tag, bits in struct.iter_unpack('<QQ', raw)]
            values = []
            for xyz in matrix.XY:
                pos = ct.c_size_t()
                value = self.evaluate(out, ct.byref(pos), *xyz)
                values.append(struct.pack('>d', value).hex())
            return tokens, values
        finally:
            if cap:
                self.dealloc(ptr, cap * 16, 8)


def check(math, name, cases, truth=None):
    if not cases:
        raise SystemExit(f'{name}: empty input')
    work = Path(matrix.WORK)
    work.mkdir(parents=True, exist_ok=True)
    ours, _ = matrix.run_ours(cases, work / f'native-{name}.jsonl')
    emu_diff = []
    for case, rebuilt in zip(cases, ours, strict=True):
        i = case['id']
        tokens, values = math.parse_eval(case['text'])
        if rebuilt['tok'] != tokens or rebuilt['ev'] != values:
            raise SystemExit(f'{name} #{i} {case["text"]!r}: CPU {(tokens, values)} vs {rebuilt}')
        if truth is not None:
            if truth[i]['tok'] != [tuple(t) for t in tokens]:
                raise SystemExit(f'{name} #{i}: emulator token mismatch')
            for k, (e, h) in enumerate(zip(truth[i]['ev'], values, strict=True)):
                if e != h:
                    emu_diff.append((i, k, e, h))
    print(f'{name}: {len(cases)} token streams and {len(cases) * len(matrix.XY)} evaluations '
          'identical to x86-64 ELF on host CPU')
    if truth is not None:
        print('Unicorn vs CPU (case, argument, emulator, hardware):', emu_diff)
        if any((e, h) != ('7ff8000000000000', 'fff8000000000000') or
               (i, k) not in matrix.NAN_SIGN_SLOTS for i, k, e, h in emu_diff):
            raise SystemExit('unexpected emulator difference')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', required=True, action='store_true')
    parser.parse_args()
    matrix.setup_env()
    math = Math()
    check(math, 'matrix', matrix.load_matrix(), matrix.load_truth())
    cases = [dict(id=i, text=t) for i, t in enumerate(matrix.load_real_texts())]
    check(math, 'replays', cases)


if __name__ == '__main__':
    main()
