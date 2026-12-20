#!/usr/bin/env python3
"""Check TimeProbe construction, drop copies and formatted output in the supplied ELFs.

The eight rows retain the representative Linux entry. Compare all other drop
copies with that output before checking or writing the original fixture.
"""
import argparse
import hashlib
import struct
import subprocess

from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RDX, UC_X86_REG_RIP, UC_X86_REG_RSP

import addr_probe as ap
import time_probe_sites as sites
from linux_oracle import LinuxOracle, REPO_ROOT, ROOT, SHA256, jsonl
from module_container_oracle import AndroidOracle, a64c
from plane_state_oracle import GodotCalls

OUT = ROOT / 'fixtures/time_probe_drop_truth.jsonl'
ANDROID_DROPS = (0x3eabcc, 0x458af8, 0x493518, 0x4d72f0)
CASES = (
    ('silent_zero', 'q', 0, 0, False),
    ('silent_below_threshold', 'q', 0, 4_999_999, False),
    ('silent_exact_boundary', 'q', 0, 5_000_000, False),
    ('print_above_threshold', 'q', 0, 5_000_001, False),
    ('print_physics_report', 'physics', 0, 250_000_000, False),
    ('print_always_zero', 'src/graphwar_function_input.rs:519', 0, 0, True),
    ('print_empty_zero_cap', '', 1, 5_000_000, False),
    ('print_large_u64_secs', 'long', 1 << 33, 500_000_000, False),
)


class TimeProbeDropOracle(GodotCalls):
    def __init__(self, vm):
        super().__init__(vm)
        self.visits = []
        if self.arm:
            self.template, self.string_fmt, self.f64_fmt = 0x1918de, 0x3eef28, 0x83e400
            self.fmt_write = 0x836750
            assert vm.rq(0x8aeee8) == self.f64_fmt
            assert vm.rd(0x179fa0, 8) == sites.THRESHOLD_BYTES
            for entry in ANDROID_DROPS:
                self.uc.hook_add(UC_HOOK_CODE, lambda _, pc, *_a: self.visits.append(pc),
                                 begin=entry, end=entry)
        else:
            self.template, self.string_fmt, self.f64_fmt = sites.TEMPLATE_ADDR, 0x497500, vm.rq(0x9bad00)
            self.fmt_write = 0x924da0
            assert struct.unpack('<d', vm.rd(0x19eff8, 8))[0] == 1e9
            for entry in sites.CALLERS:
                vm.trace(entry, lambda _, pc: self.visits.append(pc))
        assert vm.rd(self.template, len(sites.TEMPLATE_BYTES)) == sites.TEMPLATE_BYTES
        self.hook(None if self.arm else vm.rq(sites.ELAPSED_SLOT), 0x80b0e8, self.elapsed)
        self.hook(None if self.arm else vm.rq(sites.PRINT_SLOT), 0x81a7fc, self.report)
        self.hook(None if self.arm else vm.rq(sites.DEALLOC_SLOT), 0x4d93f4, self.dealloc)

        # Capture dyn fmt::Write calls from the image's real core::fmt::write.
        stubs = [vm.alloc(16) for _ in range(3)]
        for addr, fn in zip(stubs, (self.write_str, self.write_char, self.unexpected)):
            vm.wr(addr, b'\xc0\x03\x5f\xd6' if self.arm else b'\xc3')
            self.hook(addr, addr, fn)
        self.writer = vm.alloc(8)
        self.vtable = vm.alloc(48)
        vm.wr(self.vtable, struct.pack('<6Q', stubs[-1], 8, 8, *stubs))

    def write_str(self):
        assert self.arg(0) == self.writer
        if self.arg(2):
            self.output.extend(self.e.rd(self.arg(1), self.arg(2)))
        return 0

    def write_char(self):
        assert self.arg(0) == self.writer
        self.output.extend(chr(self.arg(1) & 0xffffffff).encode())
        return 0

    def unexpected(self):
        raise AssertionError('unexpected dyn core::fmt::Write vtable call')

    def elapsed(self):
        assert self.arg(0) == self.probe + 0x18
        self.events.append('elapsed')
        self.uc.reg_write(a64c.UC_ARM64_REG_X1 if self.arm else UC_X86_REG_RDX, self.nanos)
        return self.secs

    def report(self):
        self.events.append('report')
        assert self.arg(0) == self.template
        ptr, fmt, dt, f64 = struct.unpack('<4Q', self.e.rd(self.arg(1), 32))
        assert ptr == self.probe and fmt == self.string_fmt and f64 == self.f64_fmt
        assert self.e.rd(ptr, 24) == self.string
        self.dt_raw = self.e.rd(dt, 8)

    def dealloc(self):
        self.events.append('dealloc')
        assert tuple(self.arg(i) for i in range(3)) == (self.buf, self.size, 1)

    def render(self):
        # The sender may have returned and its stack frame may be reused.
        # Copy the observed arguments into fresh emulated storage.
        label, dt, args = self.e.alloc(24), self.e.alloc(8), self.e.alloc(32)
        self.e.wr(label, self.string)
        self.e.wr(dt, self.dt_raw)
        self.e.wr(args, struct.pack('<4Q', label, self.string_fmt, dt, self.f64_fmt))
        self.output = bytearray()
        rc = self.e.invoke(self.fmt_write, self.writer, self.vtable, self.template, args)
        assert rc & 0xff == 0, f'core::fmt::write returned {rc:#x}'
        return self.output.decode()

    def prepare(self, label, secs, nanos):
        self.events = []
        self.dt_raw = None
        self.secs, self.nanos = secs, nanos
        self.label = label.encode()
        self.size = len(self.label)
        self.probe = None

    def check(self, always):
        dt = float(self.secs) + float(self.nanos) / 1e9
        printed = always or dt > 0.005
        assert self.events == ['elapsed'] + ['report'] * printed + ['dealloc'] * bool(self.size)
        assert self.dt_raw == (struct.pack('<d', dt) if printed else None)
        return self.render() if printed else None

    def run_case(self, entry, name, label, secs, nanos, always):
        self.prepare(label, secs, nanos)
        self.buf = self.e.alloc(self.size) if self.size else 1
        if self.size:
            self.e.wr(self.buf, self.label)
        self.string = struct.pack('<3Q', self.size, self.buf, self.size)
        self.probe = self.e.alloc(0x30)
        self.e.wr(self.probe, self.string + struct.pack('<2QB7x', 0, 0, int(always)))
        self.visits.clear()
        self.e.invoke(entry, self.probe)
        assert self.visits == [entry]
        output = self.check(always)
        return dict(case=name, entry=hex(entry), label=label, secs=secs, nanos=nanos,
                    always_print=always, printed=output is not None, output=output,
                    dt_bits=self.dt_raw.hex() if self.dt_raw else None, deallocated=bool(self.size))

    def compare_copies(self, reference, entries):
        for entry in entries:
            actual = [self.run_case(entry, *case) for case in CASES]
            assert actual == [dict(row, entry=hex(entry)) for row in reference], hex(entry)


class ProcessOracle(TimeProbeDropOracle):
    """Run real early returns, stopping before Godot borrows in the other three."""

    EMPTY = (0x457790, 0x4588d0, 0x3dcbb0)

    # Grouping of regular drop calls differs between the two code generators.
    ANDROID = {
        0x457790: (0x3de310, 0x3de38c, 0x20),
        0x4588d0: (0x48a078, 0x48a100, 0x00),
        0x3dcbb0: (0x3e1ea0, 0x3e1f14, 0x50),
        0x4b4b60: (0x4bb508, 0x4bb580, 0x20),
        0x4e2f80: (0x43dbf4, 0x43dc60, 0x10),
        0x4fd4a0: (0x4547a0, 0x45480c, 0x20),
    }

    def __init__(self, vm):
        super().__init__(vm)
        self.sp = a64c.UC_ARM64_REG_SP if self.arm else UC_X86_REG_RSP
        self.hook(None if self.arm else vm.rq(sites.NOW_SLOT), 0x80b0e0, self.clock)
        for site, (ready, _, _) in sites.PROCESSES.items():
            if self.arm:
                ready = self.ANDROID[site][1]
                self.uc.hook_add(UC_HOOK_CODE, self.initialized, begin=ready, end=ready)
            else:
                self.e.trace(ready, self.initialized)

    def clock(self):
        self.clock_calls += 1
        # Poison the future probe to distinguish a real false write from
        # zero-filled stack memory. Only x86 pushes the return PC.
        base = self.uc.reg_read(self.sp) + (0 if self.arm else 8)
        self.e.wr(base + self.offset, b'\xa5' * 41)
        self.uc.reg_write(a64c.UC_ARM64_REG_X1 if self.arm else UC_X86_REG_RDX, 45396)
        return 472

    def initialized(self, uc, pc, *_):
        assert self.ready == pc and self.probe is None and self.clock_calls == 1
        self.probe = uc.reg_read(self.sp) + self.offset
        self.string = self.e.rd(self.probe, 24)
        cap, self.buf, size = struct.unpack('<3Q', self.string)
        assert cap == size == self.size and self.e.rd(self.buf, size) == self.label
        assert self.e.rd(self.probe + 24, 12) == struct.pack('<QI', 472, 45396)
        assert self.e.rd(self.probe + 40, 1) == b'\0'
        if not self.arm and self.site not in self.EMPTY:
            uc.emu_stop()

    def run(self, site, nanos):
        self.site, self.clock_calls = site, 0
        self.ready, self.offset, label = sites.PROCESSES[site]
        entry = site
        if self.arm:
            entry, self.ready, self.offset = self.ANDROID[site]
        self.prepare(label, 0, nanos)
        self.visits.clear()
        owner, body = self.e.alloc(0x720), self.e.alloc(0x540)
        if site == 0x457790:
            self.e.wr(owner + 0xb8, b'\xff' * 4)  # no socket
        elif site == 0x4588d0:
            self.e.wq(owner, body)
            self.e.wr(body, struct.pack('<2Q16xI', 1, 1, 1_000_000_000))  # no connection
        elif site == 0x3dcbb0:
            self.e.wq(body + 0x1e0, 0)  # no client
        else:
            if self.arm:
                self.e.call(entry, (owner, body), stop_at=self.ready)
            else:
                self.e.call(entry, (owner, body))
            assert self.uc.reg_read(a64c.UC_ARM64_REG_PC if self.arm else UC_X86_REG_RIP) == self.ready
            assert self.probe and not self.events and not self.visits
            return
        self.e.invoke(entry, owner, body)
        if self.arm:
            assert self.visits == ([] if site == 0x4588d0 else [0x3eabcc])
        else:
            assert self.visits == ([] if site in sites.INLINE else [0x45f530])
        assert self.check(False) == (label + ': dt:0.005000001\n' if nanos == 5_000_001 else None)

    def check_processes(self):
        for entry in sites.PROCESSES:
            for nanos in ((5_000_000, 5_000_001) if entry in self.EMPTY else (0,)):
                self.run(entry, nanos)
        print('Android' if self.arm else 'Linux', '4 drop copies x 8 cases, 6 constructors, 3 empty states x 2 durations')


def check_android(reference):
    vm = AndroidOracle()
    nm = subprocess.check_output(['nm', '-nSC', vm.so], text=True)
    symbols = {}
    for line in nm.splitlines():
        parts = line.split(maxsplit=3)
        if len(parts) == 4 and parts[2] in ('t', 'T'):
            symbols[int(parts[0], 16)] = (int(parts[1], 16), parts[3])
    name = 'core::ptr::drop_in_place<graphwarrust::time_probe::TimeProbe>'
    assert {pc: size for pc, (size, sym) in symbols.items() if sym == name} == dict.fromkeys(ANDROID_DROPS, 208)
    for pc, sym in ((0x80b0e8, '<std::time::Instant>::elapsed'), (0x81a7fc, 'std::io::stdio::_print'),
                    (0x4d93f4, '__rustc::__rust_dealloc'), (0x836750, 'core::fmt::write'),
                    (0x3eef28, '<alloc::string::String as core::fmt::Display>::fmt'),
                    (0x83e400, '<f64 as core::fmt::Display>::fmt')):
        assert symbols[pc][1] == sym
    for linux, (entry, _, _) in ProcessOracle.ANDROID.items():
        symbol = symbols[entry][1]
        module = sites.PROCESSES[linux][2].split('/')[1].split('.')[0]
        assert f'graphwarrust::{module}::' in symbol and symbol.endswith('::process')
    machine = ProcessOracle(vm)
    machine.compare_copies(reference, ANDROID_DROPS)
    machine.check_processes()


def rows():
    game_so = REPO_ROOT / '.reference/game/libgraphwarrust.so'
    assert hashlib.sha256(game_so.read_bytes()).hexdigest() == SHA256
    ctx = ap.Ctx(ap.SO_DEFAULT)
    assert hashlib.sha256(ctx.elf.data).hexdigest() == SHA256
    copies = sites.validate(ctx)
    vm = ProcessOracle(LinuxOracle())
    reference = [vm.run_case(sites.PRIMARY, *case) for case in CASES]
    vm.compare_copies(reference, copies)
    vm.check_processes()
    return reference


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    parser.add_argument('--android', action='store_true', help='also compare all Android drop copies')
    args = parser.parse_args()
    result = rows()
    if args.android:
        check_android(result)
    jsonl(OUT, result, args.write)
