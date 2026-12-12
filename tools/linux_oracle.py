"""Pinned Linux machine-code runner shared by the manager and event probes.

The private upstream emulator supplies relocations, libc and allocation.
No game data or executable code is embedded in the text fixtures.
"""
import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

from unicorn import UcError
from unicorn.x86_const import UC_X86_REG_RAX, UC_X86_REG_RIP

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / '.reference/analysis-repo/analysis'))
import emu

emu.SO = str(ROOT / '.reference/upstream/libgraphwarrust.so')
SHA256 = '9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187'


class LinuxOracle(emu.Emu):
    def __init__(self):
        super().__init__()
        if not __debug__:
            raise RuntimeError('Oracle preconditions require Python assertions')
        if hashlib.sha256(self.data).hexdigest() != SHA256:
            raise ValueError('Linux ELF does not match ' + SHA256)
        assert self.rq(0x9bac98) == 0x3c2530  # relocation control

    def invoke(self, addr, *args):
        # Upstream Emu.call returns *(u64*)rax even for void or integer results.
        try:
            self.call(addr, args, max_steps=1000000)
        except UcError:
            if self.uc.reg_read(UC_X86_REG_RIP) != 0xdeadbeef:
                raise
        assert self.uc.reg_read(UC_X86_REG_RIP) == 0xdeadbeef, hex(addr)
        return self.uc.reg_read(UC_X86_REG_RAX)

    def rc(self, size):
        ptr = self.alloc(size + 24)
        self.wr(ptr, struct.pack('<QQQ', 8, 1, 0))
        return ptr

    def u32(self, addr):
        return struct.unpack('<I', self.rd(addr, 4))[0]


def fixture_mode(doc):
    parser = argparse.ArgumentParser(description=doc)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    return parser.parse_args().write


def jsonl(path, rows, write):
    raw = ''.join(json.dumps(row, ensure_ascii=False, separators=(',', ':'), allow_nan=False) + '\n'
                  for row in rows).encode()
    if write:
        path.write_bytes(raw)
    elif path.read_bytes() != raw:
        raise SystemExit(f'{path.name} differs from Linux ELF {SHA256}')
    print(f'{path.name}: {len(rows)} rows, sha256={hashlib.sha256(raw).hexdigest()}')
