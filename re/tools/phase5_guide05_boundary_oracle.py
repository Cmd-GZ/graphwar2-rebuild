#!/usr/bin/env python3
"""Phase 5 Experiment B: Guide Chapter 05 boundary function oracle against original Linux binary.

Executes pinned Linux x86-64 machine code from `.reference/upstream/libgraphwarrust.so`
(with genuine `libm.so.6` `GLIBC_2.2.5` symbols via `dlvsym`, avoiding Python `math`
domain-error distortion) across three stages:
1. `eval` — `MathFunction::new` (`0x4ed670`) + `MathFunction::evaluate_recursive` (`0x4eb9d0`)
   on boundary/singular expressions (`1/0`, `-1/0`, `0/0`, `sqrt(-1)`, `ln(0)`, `log(0)`,
   `tan(pi/2)`, `exp(1000)`, `x^0.5`, `atan(x)` parser trap, `sin^2(x)`, `1/(1+exp(-20*(x+5)))`).
2. `trajectory` — `calculate_corrected_function` (`0x3c5c50`, Normal mode) +
   `MathFunction::new` (`0x4ed670`) + `calculate_path` (`0x3c2530`, `step=0.01`)
   covering NaN/±inf duds, `1/x` vertical asymptotes (`1/x`, `0.001/x`, `1e-5/x`),
   discontinuity vs `atan` trap vs logistic sigmoid smooth replacement, `sqrt(x)` vs
   shifted `sqrt(x+1)` / `sqrt(x+26)`, `tan(x)` vs scaled `tan(0.05*x)`, huge-amplitude &
   steep-slope clipping, arc-length budget cap, board-edge clamping, and ODE boundary cases.
3. `settlement` — `GraphwarShotCalculator::calculate_shot_results` (`0x3c2bc0`, `step=0.01`)
   verifying self-hit immunity vs zero first-sample grace, 1-point NaN dud collision
   behavior, multi-target penetration, and simultaneous mutual kills.
"""
import ctypes
import hashlib
import math
import struct
import sys
from pathlib import Path

from unicorn.x86_const import UC_X86_REG_RIP, UC_X86_REG_RSP, UC_X86_REG_XMM0

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from eval_oracle import linux_math_symbol  # noqa: E402
from evolutionator_oracle import Evolutionator  # noqa: E402
from linux_oracle import LinuxOracle, ROOT, SHA256, emu, fixture_mode, jsonl  # noqa: E402

OUT = ROOT / 'fixtures/phase5_guide05_boundary_truth.jsonl'

ADDR_PARSE = 0x4ED670
ADDR_EVAL = 0x4EB9D0
ADDR_CORRECT = 0x3C5C50
ADDR_PATH = 0x3C2530


def patch_glibc_libm():
    """Replace upstream emu's Python-math shims with genuine libm.so.6@GLIBC_2.2.5."""
    libm = ctypes.CDLL('libm.so.6', use_errno=True)
    for name in ('sin', 'cos', 'tan', 'log10', 'log', 'exp', 'sqrt'):
        emu.MATH[name] = linux_math_symbol(libm, name, 1)
    libm_pow = linux_math_symbol(libm, 'pow', 2)
    if not getattr(emu.Emu._do_import, '_phase5_glibc_pow', False):
        orig_do_import = emu.Emu._do_import

        def _do_import(self, address):
            if self.imports[address].split('@')[0] == 'pow':
                a, b = self.xmm_get(0), self.xmm_get(1)
                self.xmm_set(0, libm_pow(ctypes.c_double(a), ctypes.c_double(b)))
                uc = self.uc
                sp = uc.reg_read(UC_X86_REG_RSP)
                ret = self.rq(sp)
                uc.reg_write(UC_X86_REG_RSP, sp + 8)
                uc.reg_write(UC_X86_REG_RIP, ret)
                return
            return orig_do_import(self, address)

        _do_import._phase5_glibc_pow = True
        emu.Emu._do_import = _do_import


def f64_bits(v: float) -> str:
    return f'{struct.unpack("<Q", struct.pack("<d", v))[0]:016x}'


def classify_f64(v: float) -> str:
    b = struct.unpack('<Q', struct.pack('<d', v))[0]
    if math.isnan(v):
        return '-qNaN' if (b >> 63) else '+qNaN'
    if math.isinf(v):
        return '-inf' if v < 0 else '+inf'
    return 'finite'


def fnv64(data: bytes) -> str:
    h = 0xcbf29ce484222325
    for byte in data:
        h = ((h ^ byte) * 0x100000001b3) & 0xffffffffffffffff
    return f'{h:016x}'


def fmt_token(tag: int, val: float) -> str:
    return f'17:{f64_bits(val)}' if tag == 17 else str(tag)


class BoundaryOracle(LinuxOracle):
    def __init__(self):
        patch_glibc_libm()
        super().__init__()

    def reset_heap(self):
        self.heap_ptr = emu.HEAP
        self.sizes.clear()

    def parse(self, text: str):
        raw = text.encode('utf-8')
        buf = self.alloc(max(len(raw), 1))
        if raw:
            self.wr(buf, raw)
        s = self.alloc(24)
        self.wr(s, struct.pack('<3Q', max(len(raw), 1), buf, len(raw)))
        out = self.alloc(24)
        self.wr(out, bytes(24))
        self.invoke(ADDR_PARSE, out, s, max_steps=30_000_000)
        cap, ptr, ln = struct.unpack('<3Q', self.rd(out, 24))
        assert ln <= cap < 4096
        toks = []
        for i in range(ln):
            tag, val = struct.unpack('<Qd', self.rd(ptr + 16 * i, 16))
            toks.append((tag, val))
        return toks

    def evaluate(self, toks, x: float, y: float = 0.0, dy: float = 0.0):
        n = len(toks)
        buf = self.alloc(max(16 * n, 16))
        if n:
            self.wr(buf, b''.join(struct.pack('<Qd', t, v) for t, v in toks))
        vec = self.alloc(24)
        self.wr(vec, struct.pack('<3Q', n, buf, n))
        idx = self.alloc(8)
        self.wq(idx, 0)
        self.invoke(ADDR_EVAL, vec, idx, xmm=[x, y, dy], max_steps=1_000_000)
        raw_bits = self.uc.reg_read(UC_X86_REG_XMM0) & 0xffffffffffffffff
        val = struct.unpack('<d', struct.pack('<Q', raw_bits))[0]
        return val, self.rq(idx)

    def correct_function(self, text: str, x0: float, y0: float, flip: int = 0) -> str:
        raw = text.encode('utf-8')
        tbuf = self.alloc(max(len(raw), 1))
        if raw:
            self.wr(tbuf, raw)
        pt = self.alloc(16)
        self.wr(pt, struct.pack('<dd', x0, y0))
        out = self.alloc(24)
        self.wr(out, bytes(24))
        self.invoke(ADDR_CORRECT, out, tbuf, len(raw), pt, flip, max_steps=30_000_000)
        cap, ptr, ln = struct.unpack('<3Q', self.rd(out, 24))
        assert ln <= cap < 4096
        return self.rd(ptr, ln).decode('utf-8') if ln else ''

    def invoke_fast(self, addr, *args, xmm=()):
        for i, val in enumerate(xmm):
            self.xmm_set(i, val)
        return self.invoke_sparse(addr, *args, timeout_us=30_000_000)

    def sample_path(self, toks, x0: float, y0: float, step: float, flip: int, mode: int):
        n = len(toks)
        buf = self.alloc(max(16 * n, 16))
        if n:
            self.wr(buf, b''.join(struct.pack('<Qd', t, v) for t, v in toks))
        vec = self.alloc(24)
        self.wr(vec, struct.pack('<3Q', n, buf, n))
        out = self.alloc(24)
        self.wr(out, bytes(24))
        self.invoke_fast(ADDR_PATH, out, vec, flip, mode, xmm=(x0, y0, step))
        cap, ptr, count = struct.unpack('<3Q', self.rd(out, 24))
        assert 1 <= count <= cap < 65536
        raw = self.rd(ptr, count * 16)
        pts = list(struct.iter_unpack('<dd', raw))
        return pts, raw


def run_eval_battery(oracle: BoundaryOracle):
    cases = [
        ('eval_div_1_0', '1/0', 0.0, 0.0, 0.0),
        ('eval_div_neg1_0', '-1/0', 0.0, 0.0, 0.0),
        ('eval_div_0_0', '0/0', 0.0, 0.0, 0.0),
        ('eval_inv_x_zero', '1/x', 0.0, 0.0, 0.0),
        ('eval_inv_x_negzero', '1/x', -0.0, 0.0, 0.0),
        ('eval_sqrt_neg1', 'sqrt(-1)', 0.0, 0.0, 0.0),
        ('eval_sqrt_x_neg10', 'sqrt(x)', -10.0, 0.0, 0.0),
        ('eval_sqrt_x_zero', 'sqrt(x)', 0.0, 0.0, 0.0),
        ('eval_ln_0', 'ln(0)', 0.0, 0.0, 0.0),
        ('eval_log_0', 'log(0)', 0.0, 0.0, 0.0),
        ('eval_ln_neg1', 'ln(-1)', 0.0, 0.0, 0.0),
        ('eval_pow_x_half_neg10', 'x^0.5', -10.0, 0.0, 0.0),
        ('eval_exp_1000', 'exp(1000)', 0.0, 0.0, 0.0),
        ('eval_tan_pi_half', 'tan(pi/2)', 0.0, 0.0, 0.0),
        ('eval_atan_trap_x1', 'atan(x)', 1.0, 0.0, 0.0),
        ('eval_atan_trap_scaled', 'atan(20*(x+5))', -4.9, 0.0, 0.0),
        ('eval_sigmoid_left', '2/(1+exp(-20*(x+5)))', -10.0, 0.0, 0.0),
        ('eval_sigmoid_mid', '2/(1+exp(-20*(x+5)))', -5.0, 0.0, 0.0),
        ('eval_sigmoid_right', '2/(1+exp(-20*(x+5)))', 0.0, 0.0, 0.0),
        ('eval_sin_pow2_trap', 'sin^2(x)', 1.0, 0.0, 0.0),
        ('eval_dy_zero_arg', "y'", 1.0, 2.0, 0.0),
        ('eval_dy_nonzero_arg', "y'", 1.0, 2.0, 3.5),
    ]
    rows = []
    for cid, expr, x, y, dy in cases:
        oracle.reset_heap()
        toks = oracle.parse(expr)
        val, end_cursor = oracle.evaluate(toks, x, y, dy)
        cls = classify_f64(val)
        rows.append({
            'kind': 'eval',
            'case': cid,
            'expr': expr,
            'args_bits': [f64_bits(x), f64_bits(y), f64_bits(dy)],
            'prefix': ' '.join(fmt_token(t, v) for t, v in toks),
            'token_count': len(toks),
            'end_cursor': end_cursor,
            'result_class': cls,
            'result_bits': f64_bits(val),
            'result_val': round(val, 12) if cls == 'finite' and abs(val) < 1e20 else None,
        })
    return rows


def run_trajectory_battery(oracle: BoundaryOracle):
    # (case_id, expr, mode, flip, x0, y0, step, apply_correction)
    cases = [
        # Cat 1: NaN / ±inf duds from typical Team1 shooter (-10, 0)
        ('traj_const_div_1_0', '1/0', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_const_div_0_0', '0/0', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_sqrt_neg1', 'sqrt(-1)', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_sqrt_x_neg10', 'sqrt(x)', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_ln_0', 'ln(0)', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_log_0', 'log(0)', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_ln_x_neg10', 'ln(x)', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_x_pow_half_neg10', 'x^0.5', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_exp_1000', 'exp(1000)', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_tan_pi_half_const', 'tan(pi/2)', 0, 0, -10.0, 0.0, 0.01, True),

        # Cat 2: Vertical asymptote 1/x jump vs clip
        ('traj_asymptote_1_over_x', '1/x', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_asymptote_narrow_1e3', '0.001/x', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_asymptote_ultra_1e5', '0.00001/x', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_asymptote_log_abs_x', 'ln(abs(x))', 0, 0, -10.0, 0.0, 0.01, True),

        # Cat 3: Step discontinuity vs atan parser trap vs smooth logistic sigmoid
        ('traj_step_abs_u_over_u', 'abs(x+5)/(x+5)', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_step_atan_trap', 'atan(20*(x+5))', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_step_sigmoid_20', '2/(1+exp(-20*(x+5)))', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_step_sigmoid_100', '2/(1+exp(-100*(x+5)))', 0, 0, -10.0, 0.0, 0.01, True),

        # Cat 4: sqrt(x) singularity at x=0 vs shifted sqrt
        ('traj_sqrt_at_zero', 'sqrt(x)', 0, 0, 0.0, 0.0, 0.01, True),
        ('traj_sqrt_shifted_x_plus_1', 'sqrt(x+1)', 0, 0, 0.0, 0.0, 0.01, True),
        ('traj_sqrt_shifted_x_plus_26', 'sqrt(x+26)', 0, 0, -10.0, 0.0, 0.01, True),

        # Cat 5: tan(x) pole vs scaled tan(0.05*x) avoiding poles
        ('traj_tan_at_zero', 'tan(x)', 0, 0, 0.0, 0.0, 0.01, True),
        ('traj_tan_scaled_safe', 'tan(0.05*x)', 0, 0, -10.0, 0.0, 0.01, True),

        # Cat 6: Huge amplitude, steep slope, arc-length cap, and board-boundary clamping
        ('traj_huge_amp_100sin', '100*sin(x)', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_steep_neg23_81x', '-23.81*x', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_steep_1e6x', '1000000*x', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_arc_cap_3sin50x', '3*sin(50*x)', 0, 0, -10.0, 0.0, 0.01, True),
        ('traj_bound_full_x_neg25', '0', 0, 0, -25.0, 0.0, 0.01, True),
        ('traj_bound_on_top_y15', '0', 0, 0, -10.0, 15.0, 0.01, True),
        ('traj_bound_over_top_y15_001', '0', 0, 0, -10.0, 15.001, 0.01, True),
        ('traj_bound_on_right_x25', '0', 0, 0, 25.0, 0.0, 0.01, True),
        ('traj_team2_flip_zero', '0', 0, 1, 10.0, 0.0, 0.01, True),

        # Cat 7: ODE mode (mode=1) boundaries (no c correction)
        ('traj_ode_div_1_0', '1/0', 1, 0, -10.0, 0.0, 0.01, False),
        ('traj_ode_sqrt_neg1', 'sqrt(-1)', 1, 0, -10.0, 0.0, 0.01, False),
        ('traj_ode_blowup_100y', '100*y', 1, 0, -10.0, 1.0, 0.01, False),
        ('traj_ode_decay_neg0_5y', '-0.5*y', 1, 0, -10.0, 10.0, 0.01, False),
        ('traj_ode_dy_zero', "y'", 1, 0, -10.0, 2.0, 0.01, False),
    ]
    rows = []
    for cid, expr, mode, flip, x0, y0, step, apply_corr in cases:
        oracle.reset_heap()
        corrected = oracle.correct_function(expr, x0, y0, flip) if apply_corr else expr
        toks = oracle.parse(corrected)
        pts, raw = oracle.sample_path(toks, x0, y0, step, flip, mode)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        rows.append({
            'kind': 'trajectory',
            'case': cid,
            'expr': expr,
            'corrected_expr': corrected,
            'mode': mode,
            'flip': flip,
            'start': [x0, y0],
            'step': step,
            'n_points': len(pts),
            'first_point': [round(pts[0][0], 6), round(pts[0][1], 6)],
            'last_point': [round(pts[-1][0], 6), round(pts[-1][1], 6)],
            'last_point_bits': [f64_bits(pts[-1][0]), f64_bits(pts[-1][1])],
            'x_range': [round(min(xs), 6), round(max(xs), 6)],
            'y_range': [round(min(ys), 6), round(max(ys), 6)],
            'points_fnv64': fnv64(raw),
        })
    return rows


def run_settlement_battery(oracle: BoundaryOracle):
    """Run original 0x3c2bc0 (calculate_shot_results) on self-immunity, first-sample, dud, and multi-hit cases."""
    patch_glibc_libm()

    def parse_tags(expr: str):
        oracle.reset_heap()
        return tuple(oracle.parse(expr))

    tags_zero = parse_tags('0')
    tags_sqrt_x = parse_tags('sqrt(x)')

    ev = Evolutionator()
    # Use sparse native-JIT execution for 0x3c2bc0 settlement (step=0.01 has ~3500 points).
    ev.calculate = lambda: ev.invoke_sparse(0x3c2bc0, ev.ret, ev.obj + 24, timeout_us=30_000_000)
    cases = [
        # 1. Self-hit immunity + ZERO first-sample grace + friendly fire + penetration:
        #    Shooter 101 (Team1) at (-10, 0) fires `0`.
        #    Enemy 102 (Team2) sits AT (-10, 0) (distance 0 from sample 0!).
        #    Teammate 103 (Team1) sits at (-9.9, 0) (distance 0.1 from shooter!).
        ('settle_self_immunity_and_index0_hit', dict(
            units=((101, -10.0, 0.0, 0.5, 0), (102, -10.0, 0.0, 0.5, 1), (103, -9.9, 0.0, 0.5, 0)),
            active=(101,), tags=tags_zero, step=0.01, simultaneous=True,
        )),
        # 2. 1-point NaN dud shot (`sqrt(x)` at x0=-10):
        #    Does a 1-point trajectory kill an overlapping enemy at (-10, 0) or produce 0 hits?
        ('settle_1pt_nan_dud_overlap', dict(
            units=((101, -10.0, 0.0, 0.5, 0), (102, -10.0, 0.0, 0.5, 1), (104, 10.0, 0.0, 0.5, 1)),
            active=(101,), tags=tags_sqrt_x, step=0.01, simultaneous=True,
        )),
        # 3. 1-point NaN dud shot with distant enemy only:
        ('settle_1pt_nan_dud_distant', dict(
            units=((101, -10.0, 0.0, 0.5, 0), (104, 10.0, 0.0, 0.5, 1)),
            active=(101,), tags=tags_sqrt_x, step=0.01, simultaneous=True,
        )),
        # 4. Multi-target penetration along horizontal line (3 aligned targets):
        ('settle_multi_penetration_3targets', dict(
            units=(
                (101, -10.0, 0.0, 0.5, 0),
                (102, 0.0, 0.0, 0.5, 1),
                (103, 5.0, 0.0, 0.5, 1),
                (104, 10.0, 0.0, 0.5, 1),
            ),
            active=(101,), tags=tags_zero, step=0.01, simultaneous=True,
        )),
        # 5. Simultaneous turn mutual kill (neither shooter is immune to opponent's shot):
        ('settle_simultaneous_mutual_kill', dict(
            units=((101, -4.0, 0.0, 0.5, 0), (102, 4.0, 0.0, 0.5, 1)),
            active=(101, 102), tags=tags_zero, step=0.01, simultaneous=True,
        )),
    ]
    rows = []
    for cid, kw in cases:
        ev.heap_ptr = emu.HEAP
        ev.sizes.clear()
        ev.obj = ev.alloc(96)
        ev.ret = ev.alloc(24)
        res = ev.run(cid, **kw)
        hits = [e for e in res['events'] if e[0] == 'hit']
        misses = [e for e in res['events'] if e[0] == 'miss']
        paths = [e for e in res['events'] if e[0] == 'path']
        rows.append({
            'kind': 'settlement',
            'case': cid,
            'binary_sha256': SHA256,
            'units': [list(u) for u in kw['units']],
            'active': list(kw['active']),
            'step': kw['step'],
            'paths': paths,
            'hits': hits,
            'misses': misses,
        })
    return rows


def collect():
    oracle = BoundaryOracle()
    rows = []
    rows.extend(run_eval_battery(oracle))
    rows.extend(run_trajectory_battery(oracle))
    rows.extend(run_settlement_battery(oracle))
    return rows


def main():
    write = fixture_mode(__doc__)
    rows = collect()
    jsonl(OUT, rows, write)


if __name__ == '__main__':
    main()
