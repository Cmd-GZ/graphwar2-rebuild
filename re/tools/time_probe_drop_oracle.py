#!/usr/bin/env python3
"""Execute Linux drop_in_place<TimeProbe> (0x501d50) directly in Unicorn.

Exercises all three behavior branches (silent when `!always_print && dt <= 0.005`,
print when `dt > 0.005`, print when `always_print == true`), plus exact boundary
`dt == 0.005`, zero-capacity String dealloc skip, and 64-bit seconds conversion,
matching `src/time_probe.rs::<TimeProbe as Drop>::drop`.
"""
import hashlib
import struct

from unicorn.x86_const import (
    UC_X86_REG_RDI as DI, UC_X86_REG_RDX as DX, UC_X86_REG_RSI as SI,
)

from linux_oracle import LinuxOracle, REPO_ROOT, ROOT, SHA256, fixture_mode, jsonl

ENTRY = 0x501d50
ELAPSED_SLOT = 0x9bafe8
PRINT_SLOT = 0x9ba770
DEALLOC_SLOT = 0x9ba5a0
STRING_FMT_SHIM = 0x497500
F64_FMT_SLOT = 0x9bad00
FMT_WRITE = 0x924da0
TEMPLATE_ADDR = 0x1b7989
TEMPLATE_BYTES = b'\xc0\x05: dt:\xc0\x01\n\x00'
THRESHOLD_ADDR = 0x19fdc0
THRESHOLD_BYTES = bytes.fromhex('7b14ae47e17a743f')
NANOS_SCALE_ADDR = 0x19eff8
OUT = ROOT / 'fixtures/time_probe_drop_truth.jsonl'


class TimeProbeDropOracle(LinuxOracle):
    def __init__(self):
        super().__init__()
        game_so = REPO_ROOT / '.reference/game/libgraphwarrust.so'
        assert hashlib.sha256(game_so.read_bytes()).hexdigest() == SHA256
        assert self.rd(TEMPLATE_ADDR, len(TEMPLATE_BYTES)) == TEMPLATE_BYTES
        assert self.rd(THRESHOLD_ADDR, 8) == THRESHOLD_BYTES
        assert struct.unpack('<d', self.rd(NANOS_SCALE_ADDR, 8))[0] == 1e9
        self.f64_fmt = self.rq(F64_FMT_SLOT)

        self.visits = []
        self.elapsed_arg = (0, 0)
        self.active_probe = None
        self.printed = []
        self.deallocs = []
        self._fmt_out = bytearray()

        # Synthetic dyn core::fmt::Write vtable: [drop, size, align, write_str, write_char, write_fmt].
        self._write_str_stub = self.alloc(16)
        self._write_char_stub = self.alloc(16)
        self._unexpected_fmt_stub = self.alloc(16)
        self.wr(self._write_str_stub, b'\xc3' * 16)
        self.wr(self._write_char_stub, b'\xc3' * 16)
        self.wr(self._unexpected_fmt_stub, b'\xc3' * 16)
        self._fmt_vtable = self.alloc(48)
        self.wr(
            self._fmt_vtable,
            struct.pack(
                '<6Q',
                self._unexpected_fmt_stub,
                8,
                8,
                self._write_str_stub,
                self._write_char_stub,
                self._unexpected_fmt_stub,
            ),
        )
        self._fmt_writer = self.alloc(8)

        self.trace(ENTRY, lambda _uc, pc: self.visits.append(pc))
        self.hook(self.rq(ELAPSED_SLOT), self._elapsed)
        self.hook(self.rq(PRINT_SLOT), self._print)
        self.hook(self.rq(DEALLOC_SLOT), self._dealloc)
        self.hook(self._write_str_stub, self._fmt_write_str)
        self.hook(self._write_char_stub, self._fmt_write_char)
        self.hook(self._unexpected_fmt_stub, self._fmt_unexpected)

    def _fmt_write_str(self, uc):
        ptr = uc.reg_read(SI)
        length = uc.reg_read(DX)
        if length:
            self._fmt_out.extend(self.rd(ptr, length))
        return 0

    def _fmt_write_char(self, uc):
        self._fmt_out.extend(chr(uc.reg_read(SI) & 0xffffffff).encode('utf-8'))
        return 0

    def _fmt_unexpected(self, _uc):
        raise AssertionError('unexpected dyn core::fmt::Write vtable call')

    def _render_args(self, tmpl, str_ptr, str_fmt, dt_raw, dt_fmt):
        dt_slot = self.alloc(8)
        self.wr(dt_slot, dt_raw)
        args_slot = self.alloc(32)
        self.wr(args_slot, struct.pack('<4Q', str_ptr, str_fmt, dt_slot, dt_fmt))
        self._fmt_out.clear()
        rc = self.invoke(FMT_WRITE, self._fmt_writer, self._fmt_vtable, tmpl, args_slot)
        assert (rc & 0xff) == 0, f'core::fmt::write returned err {rc:#x}'
        return self._fmt_out.decode('utf-8')

    def _elapsed(self, uc):
        assert uc.reg_read(DI) == self.active_probe + 0x18
        secs, nanos = self.elapsed_arg
        uc.reg_write(DX, nanos)
        return secs

    def _print(self, uc):
        tmpl = uc.reg_read(DI)
        args = uc.reg_read(SI)
        assert tmpl == TEMPLATE_ADDR
        str_ptr, str_fmt, dt_ptr, dt_fmt = struct.unpack('<4Q', self.rd(args, 32))
        assert str_ptr == self.active_probe and str_fmt == STRING_FMT_SHIM
        assert dt_fmt == self.f64_fmt
        cap, buf, length = struct.unpack('<3Q', self.rd(str_ptr, 24))
        text = self.rd(buf, length).decode() if length else ''
        dt_raw = self.rd(dt_ptr, 8)
        dt = struct.unpack('<d', dt_raw)[0]
        self.printed.append(dict(
            tmpl=tmpl,
            str_ptr=str_ptr,
            str_fmt=str_fmt,
            dt_fmt=dt_fmt,
            name=text,
            cap=cap,
            dt=dt,
            dt_raw=dt_raw,
            dt_bits=dt_raw.hex(),
        ))

    def _dealloc(self, uc):
        ptr = uc.reg_read(DI)
        size = uc.reg_read(SI)
        align = uc.reg_read(DX)
        self.deallocs.append([ptr, size, align])

    def run_case(self, case_name, label, secs, nanos, always_print, zero_cap=False):
        self.printed.clear()
        self.deallocs.clear()
        raw = label.encode()
        if zero_cap:
            assert raw == b''
            cap, buf, length = 0, 1, 0
        else:
            cap = len(raw)
            buf = self.alloc(cap)
            self.wr(buf, raw)
            length = cap

        probe = self.alloc(0x30)
        self.wr(probe, struct.pack('<3Q2QB7x', cap, buf, length, 0, 0, int(always_print)))
        self.active_probe = probe
        self.elapsed_arg = (secs, nanos)

        before = self.visits.count(ENTRY)
        self.invoke(ENTRY, probe)
        assert self.visits.count(ENTRY) == before + 1

        if zero_cap:
            assert self.deallocs == []
        else:
            assert self.deallocs == [[buf, cap, 1]]

        expected_dt = float(secs) + float(nanos) / 1e9
        expected_print = always_print or expected_dt > 0.005
        assert bool(self.printed) == expected_print
        if expected_print:
            assert len(self.printed) == 1
            rec = self.printed[0]
            assert rec['dt_bits'] == struct.pack('<d', expected_dt).hex()
            rec['formatted'] = self._render_args(
                rec['tmpl'], rec['str_ptr'], rec['str_fmt'], rec['dt_raw'], rec['dt_fmt']
            )

        return dict(
            case=case_name,
            entry=hex(ENTRY),
            label=label,
            secs=secs,
            nanos=nanos,
            always_print=always_print,
            printed=bool(self.printed),
            output=self.printed[0]['formatted'] if self.printed else None,
            dt_bits=self.printed[0]['dt_bits'] if self.printed else None,
            deallocated=bool(self.deallocs),
        )


def rows():
    cases = (
        ('silent_zero', 'q', 0, 0, False, False),
        ('silent_below_threshold', 'q', 0, 4_999_999, False, False),
        ('silent_exact_boundary', 'q', 0, 5_000_000, False, False),
        ('print_above_threshold', 'q', 0, 5_000_001, False, False),
        ('print_physics_report', 'physics', 0, 250_000_000, False, False),
        ('print_always_zero', 'src/graphwar_function_input.rs:519', 0, 0, True, False),
        ('print_empty_zero_cap', '', 1, 5_000_000, False, True),
        ('print_large_u64_secs', 'long', 1 << 33, 500_000_000, False, False),
    )
    oracle = TimeProbeDropOracle()
    out = [oracle.run_case(*c) for c in cases]
    assert ENTRY in oracle.visits and oracle.visits.count(ENTRY) == len(cases)
    return out


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, rows(), write)
