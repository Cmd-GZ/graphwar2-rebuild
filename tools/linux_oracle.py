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
from unicorn.x86_const import UC_X86_REG_RAX, UC_X86_REG_RIP, UC_X86_REG_RDX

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

    def invoke(self, addr, *args, xmm=None, max_steps=1000000):
        # Upstream Emu.call returns *(u64*)rax even for void or integer results.
        try:
            self.call(addr, args, xmm=xmm, max_steps=max_steps)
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

    def module_container(self):
        """Empty Rc<RefCell<GraphwarModuleContainer>> with known hash seeds."""
        rc = self.rc(48)
        self.wr(rc + 24, self.rd(0x953228, 32))
        self.wr(rc + 56, struct.pack('<QQ', 12345, 67890))
        return rc

    def add_module(self, container, add, module):
        """Clone an Rc for add_module, which consumes one strong reference."""
        count = self.rq(module)
        self.wq(module, count + 1)
        self.invoke(add, container + 24, module)
        assert self.rq(module) == count + 1

    def singleton_ids(self, rc, key, owner=None):
        """Set a one-entry soldier map or target set at manager +24."""
        width = 8 if owner is not None else 4
        data = self.alloc(4)
        self.wr(data, struct.pack('<I', key))
        h = self.invoke(0x47dec0, rc + 0x50, data)
        index = h & 15
        ctrl = self.alloc(width * 16 + 32) + width * 16
        group = bytearray([255] * 16)
        group[index] = h >> 57
        self.wr(ctrl, group * 2)
        self.wr(ctrl - (index + 1) * width, struct.pack('<II', key, owner or 0)[:width])
        self.wr(rc + 0x30, struct.pack('<QQQQ', ctrl, 15, 13, 1))

    def init_event_bus(self, random_state=(12345, 45678)):
        """Empty real 72-byte event deque, subscriber map and fixed hasher seeds."""
        self.queue = self.rc(0x40)
        self.wr(self.queue + 24, struct.pack('<7Q', 0, 8, 0, 0, 0, 8, 0))
        state = self.alloc(16)
        self.wr(state, struct.pack('<QQ', 1234, 5678))
        self.hook(0x45e360, lambda _: state)

        def random_keys(uc):
            uc.reg_write(UC_X86_REG_RDX, random_state[1])
            return random_state[0]

        self.hook(self.rq(0x9ba798), random_keys)
        self.handler = self.alloc(56)
        self.wq(self.handler, self.queue)
        self.wr(self.handler + 8, self.rd(0x953228, 32))  # empty RawTable
        self.wr(self.handler + 40, struct.pack('<QQ', 123456, 123457))
        assert self.u32(0x9c10c0) == 1

    def buckets(self, table, stride):
        ctrl, mask = self.rq(table), self.rq(table + 8)
        assert mask < 128
        for i, byte in enumerate(self.rd(ctrl, mask + 1)):
            if byte < 128:
                yield ctrl - stride * (i + 1)

    def queued(self, staged=False):
        ptr = self.queue + (56 if staged else 24)
        cap, buf = self.rq(ptr), self.rq(ptr + 8)
        head = 0 if staged else self.rq(ptr + 16)
        length = self.rq(ptr + (16 if staged else 24))
        assert length <= cap
        return [self.event(buf + ((head + i) % cap) * 72) for i in range(length)]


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
