"""Pinned Linux machine-code runner shared by the manager and event probes.

The private upstream emulator supplies relocations, libc and allocation.
No game data or executable code is embedded in the text fixtures.
"""
import argparse
import hashlib
import json
import os
import struct
import subprocess
import sys
from pathlib import Path

from unicorn import UC_HOOK_CODE, UcError
from unicorn.x86_const import (
    UC_X86_REG_R8, UC_X86_REG_R9, UC_X86_REG_RAX, UC_X86_REG_RCX, UC_X86_REG_RDI,
    UC_X86_REG_RDX, UC_X86_REG_RIP, UC_X86_REG_RSI, UC_X86_REG_RSP,
)

ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = ROOT.parent


def _reference_dir():
    for key in ('GW2_REFERENCE_DIR', 'GW2_REFERENCE'):
        val = os.environ.get(key)
        if val and Path(val).is_dir():
            return Path(val).resolve()
    local = REPO_ROOT / '.reference'
    if local.is_dir():
        return local
    try:
        common = subprocess.check_output(
            ['git', '-C', str(REPO_ROOT), 'rev-parse', '--git-common-dir'],
            text=True, stderr=subprocess.DEVNULL,
        ).strip()
        cand = (REPO_ROOT / common).resolve().parent / '.reference'
        if cand.is_dir():
            return cand
    except (OSError, subprocess.CalledProcessError):
        pass
    return local


REF_DIR = _reference_dir()
sys.path.insert(0, str(REF_DIR / 'analysis-repo/analysis'))
import emu

emu.SO = str(REF_DIR / 'upstream/libgraphwarrust.so')
SHA256 = '9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187'


def _require(cond, msg=''):
    if not cond:
        raise AssertionError(msg)


class LinuxOracle(emu.Emu):
    def __init__(self):
        super().__init__()
        if hashlib.sha256(self.data).hexdigest() != SHA256:
            raise ValueError('Linux ELF does not match ' + SHA256)
        _require(self.rq(0x9bac98) == 0x3c2530)  # relocation control

    def bind_function_math(self):
        """Resolve the seven scalar imports used by the evaluator in this image.

        Python's exceptions replace e.g. exp(1000) with NaN in the upstream
        emulator. Keep the override local: other images may be testing another ABI.
        """
        import ctypes
        from eval_oracle import linux_math_symbol

        self._function_libm = ctypes.CDLL("libm.so.6")
        names = {"exp", "log", "log10", "sin", "cos", "tan", "pow"}
        resolved = set()
        for address, symbol in list(self.imports.items()):
            name = symbol.split("@")[0]
            if name not in names:
                continue
            arity = 2 if name == "pow" else 1
            native = linux_math_symbol(self._function_libm, name, arity)

            def run(_uc, call=native, count=arity):
                args = [self.xmm_get(i) for i in range(count)]
                self.xmm_set(0, call(*args))

            _require(address not in self.hook_funcs)
            del self.imports[address]
            self.hook(address, run)
            resolved.add(name)
        _require(resolved == names)

    def invoke(self, addr, *args, xmm=None, max_steps=1000000):
        # Upstream Emu.call returns *(u64*)rax even for void or integer results.
        try:
            self.call(addr, args, xmm=xmm, max_steps=max_steps)
        except UcError:
            if self.uc.reg_read(UC_X86_REG_RIP) != 0xdeadbeef:
                raise
        _require(self.uc.reg_read(UC_X86_REG_RIP) == 0xdeadbeef, hex(addr))
        return self.uc.reg_read(UC_X86_REG_RAX)

    def invoke_sparse(self, addr, *args, stack=None, timeout_us=30_000_000):
        """Call an integer-register entry with hooks at selected PCs only.

        For long path searches and AI loops. Use a wall-time bound to avoid
        Unicorn's per-instruction counter and check the actual return PC.
        """
        regs = (UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX,
                UC_X86_REG_RCX, UC_X86_REG_R8, UC_X86_REG_R9)
        _require(len(args) <= len(regs))
        uc = self.uc
        if stack is None:
            stack = (emu.STACK + emu.STACK_SZ - 0x1000) & -16
        self.wq(stack, 0xdeadbeef)
        uc.reg_write(UC_X86_REG_RSP, stack)
        for reg, value in zip(regs, args):
            uc.reg_write(reg, value)

        def dispatch(uc, pc, *_):
            for read in self.traces.get(pc, ()):
                read(uc, pc)
            if pc in self.imports:
                return self._do_import(pc)
            if pc in self.hook_funcs:
                sp = uc.reg_read(UC_X86_REG_RSP)
                ret = self.rq(sp)
                result = self.hook_funcs[pc](uc)
                uc.reg_write(UC_X86_REG_RSP, sp + 8)
                uc.reg_write(UC_X86_REG_RIP, ret)
                if result is not None:
                    uc.reg_write(UC_X86_REG_RAX, result)

        end = emu.TRAP + emu.TRAP_SZ
        _require(all(emu.TRAP <= p < end for p in self.imports))
        hooks = [uc.hook_add(UC_HOOK_CODE, dispatch, begin=emu.TRAP, end=end - 1)]
        try:
            for pc in self.traces.keys() | self.hook_funcs.keys():
                if not emu.TRAP <= pc < end:
                    hooks.append(uc.hook_add(UC_HOOK_CODE, dispatch, begin=pc, end=pc))
            # Discard translations made with a different set of probe sites.
            uc.ctl_flush_tb()
            uc.emu_start(addr, 0xdeadbeef, timeout=timeout_us)
            pc = uc.reg_read(UC_X86_REG_RIP)
            _require(pc == 0xdeadbeef, f'{addr:#x} stopped at {pc:#x}')
            return uc.reg_read(UC_X86_REG_RAX)
        finally:
            for h in hooks:
                uc.hook_del(h)
            uc.ctl_flush_tb()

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
        _require(self.rq(module) == count + 1)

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
        _require(self.u32(0x9c10c0) == 1)

    def buckets(self, table, stride):
        ctrl, mask = self.rq(table), self.rq(table + 8)
        _require(mask < 128)
        for i, byte in enumerate(self.rd(ctrl, mask + 1)):
            if byte < 128:
                yield ctrl - stride * (i + 1)

    def queued(self, staged=False):
        ptr = self.queue + (56 if staged else 24)
        cap, buf = self.rq(ptr), self.rq(ptr + 8)
        head = 0 if staged else self.rq(ptr + 16)
        length = self.rq(ptr + (16 if staged else 24))
        _require(length <= cap)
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
