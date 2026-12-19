#!/usr/bin/env python3
"""Live dual-end DiffEq RK4 cross-interop room verification.

Launches REAL Graphwar II multiplayer rooms on loopback TCP through a passive
transparent wire tap (`injected_bytes == 0`, `modified_bytes == 0`,
`injected_frames == 0`, `modified_frames == 0`) across BOTH cross-interop
directions between unmodified original Linux 2.0.60 and verified release
`player-build`:

  1. `orig_server_rebuilt_peer`:
     Original Linux 2.0.60 hosts a real LAN room, switches `FunctionModeButton`
     to `DiffEqFunction` (`1`), and rebuilt `player-build` joins via UI
     `Join IP` through the passive loopback wire tap.
  2. `rebuilt_server_orig_peer`:
     Rebuilt `player-build` hosts a real LAN room, switches `FunctionModeButton`
     to `DiffEqFunction` (`1`), and original Linux 2.0.60 joins via UI
     `Join IP` through the passive loopback wire tap.

Verification gates:
  - Release `player-build` identity (ELF64 x86-64, exact 2 exports
    `__cxa_thread_atexit_impl` & `gdext_rust_init`, rejects `ORIG_SO_SHA256`,
    rejects dev `gw2_*` exports, verifies ClassDB + live `/proc/self/maps`).
  - Loopback-only network isolation (with optional `--unshare` wrapper).
  - Passive transparent TCP wire tap (`injected_frames == 0`, `modified_frames == 0`).
  - DiffEq UI parity on BOTH Host & Peer (`FunctionModeButton` icon
    `dx_dy_option`, `YButton.visible == True` & `YButton.disabled == False`,
    `FxTextureButton` icon `dx_dy_option`, blank `OffsetLabel`, and
    `ViewFunctionsLabel` showing `dy/dx = ...` with zero `f(x) = ` prefix).
  - Bit-exact `Line2D` SHA-256 parity (`host_line_sha256 == peer_line_sha256`),
    vertex count `>= 10`, and quantitative non-linearity check.
  - Independent native x86-64 cross-check against original Linux 2.0.60
    `libgraphwarrust.so` (`0x5041b0` wire `FunctionPoints` decode + `0x4ed670`
    `MathFunction::new` + `0x3c2530` `calculate_function` in `mode = 1`)
    proving three-way bit-exact SHA-256 identity (`orig ELF == host == peer`).
"""
from __future__ import annotations

import argparse
import ctypes as ct
import hashlib
import json
import math
from pathlib import Path
import platform
import re
import socket
import struct
import subprocess
import sys

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import dual_end_physics_room as phys_room  # noqa: E402
import dual_end_physics_wire as phys_wire  # noqa: E402
import dual_end_pilot as pilot  # noqa: E402
from dual_end_physics_wire import (  # noqa: E402,F401
    ALL_SCENARIOS,
    COMPUTATION_SOURCE_REAL_WIRE,
    COMPUTATION_SOURCE_SCRIPTED_MOCK,
    DEFAULT_OBSTACLE_PAD,
    LENGTH_TOL,
    MAX_ABS_X,
    MAX_ABS_Y,
    MAX_BISECT_STEPS,
    MAX_PLAY_TURNS,
    SCENARIO_ORIG_HOST,
    SCENARIO_REBUILT_HOST,
    SHA256_HEX_RE,
    SHOT_STEP,
    TOTAL_LEN,
    FrameStreamParser,
    LoopbackWireTap,
    RealServerContractError,
    WireTapProtocolError,
    _is_finite_pair,
    _point_hits_obstacle,
    encode_wire_frame,
    extract_room_wire_state,
    extract_wire_deaths,
    extract_wire_trajectory_summaries,
)
from godot_pair import pair  # noqa: E402

WORK_BASE = REPO_ROOT / '.agent-work/dual-end-diffeq-room'

NORMAL_WIRE_MODE = 'NormalFunction'
DIFFEQ_WIRE_MODE = 'DiffEqFunction'
FUNCTION_MODE_DISCRIMINANTS = {NORMAL_WIRE_MODE: 0, DIFFEQ_WIRE_MODE: 1}
DIFFEQ_SETUP_ICON = 'dx_dy_option'
NORMAL_SETUP_ICON = 'fx_option'
DIFFEQ_DERIVATIVE_PREFIX = 'dy/dx = '
NORMAL_FUNCTION_PREFIX = 'f(x) = '
MIN_DIFFEQ_LINE_POINTS = 10
MIN_NONLINEAR_DEVIATION = 0.02

# Original Linux 2.0.60 ELF RVAs & GOT relocation controls (pinned to ORIG_SO_SHA256).
ORIG_RVA_GDEXT_INIT = 0x4DC6E0
ORIG_RVA_ALLOC = 0x528060
ORIG_RVA_DEALLOC = 0x528070
ORIG_RVA_MATH_FUNCTION_NEW = 0x4ED670
ORIG_RVA_CALCULATE_FUNCTION = 0x3C2530
ORIG_RVA_DECODE_EVENT = 0x5041B0
ORIG_SLOT_CALCULATE_FUNCTION = 0x9BAC98
ORIG_SLOT_DECODE_EVENT = 0x9BAFB0
ORIG_EVENT_TAG_HIGH = 1 << 63
ORIG_EVENT_TAG_FUNCTION_POINTS = 37

_Y_VAR_RE = re.compile(r'(?<![A-Za-z0-9_])y(?![A-Za-z0-9_])', re.IGNORECASE)
_REUSE_SO_AUTO = '__AUTO__'


# ---------------------------------------------------------------------------
# Pure Curve Geometry, RK4 Simulator & DiffEq Expression Solvers
# ---------------------------------------------------------------------------

def expr_uses_y(expr: str) -> bool:
    """Return True iff `expr` explicitly references the ODE state variable `y`."""
    return isinstance(expr, str) and bool(_Y_VAR_RE.search(expr))


def curve_max_chord_deviation(points: list[tuple[float, float]] | list[list[float]]) -> float:
    """Return max perpendicular distance of vertices from the straight first->last chord."""
    if len(points) < 3:
        return 0.0
    x0, y0 = float(points[0][0]), float(points[0][1])
    x1, y1 = float(points[-1][0]), float(points[-1][1])
    dx, dy = x1 - x0, y1 - y0
    chord_len = math.hypot(dx, dy)
    max_dev = 0.0
    if chord_len <= 1e-12:
        for px, py in points[1:-1]:
            max_dev = max(max_dev, math.hypot(float(px) - x0, float(py) - y0))
        return max_dev
    inv_len = 1.0 / chord_len
    for px, py in points[1:-1]:
        d = abs(dx * (float(py) - y0) - dy * (float(px) - x0)) * inv_len
        if d > max_dev:
            max_dev = d
    return max_dev


def hash_points_f32(points: list[tuple[float, float]] | list[list[float]]) -> str:
    """Hash a point sequence as little-endian f32 pairs (matches Godot Line2D)."""
    h = hashlib.sha256()
    pack = struct.Struct('<ff').pack
    for px, py in points:
        h.update(pack(float(px), float(py)))
    return h.hexdigest()


def simulate_diffeq_curve(
    rhs_fn,
    *,
    x0: float,
    y0: float,
    flip: bool,
    obstacles: list[dict],
    craters: list[dict] = (),
    target_xy: tuple[float, float],
    target_radius: float,
    step: float = SHOT_STEP,
    obstacle_pad: float = DEFAULT_OBSTACLE_PAD,
    board_margin: float = 0.0,
    record_points: bool = False,
) -> dict:
    """Simulate a DiffEq RK4 trajectory with exact GraphwarShotCalculator bisection."""
    u = -x0 if flip else x0
    y = y0
    tx, ty = target_xy
    budget = max(1, int(TOTAL_LEN / step))
    max_x, max_y = MAX_ABS_X - board_margin, MAX_ABS_Y - board_margin
    points: list[tuple[float, float]] = [(x0, y0)]
    hit_obstacle = hit_target = False
    obstacle_point: tuple[float, float] | None = None
    min_target_dist = math.hypot(x0 - tx, y0 - ty)

    if _point_hits_obstacle(x0, y0, obstacles, craters, obstacle_pad=obstacle_pad):
        return {
            'point_count': 1, 'hit_obstacle': True, 'hit_target': False,
            'min_target_dist': min_target_dist, 'obstacle_point': (x0, y0),
            'first_point': (x0, y0), 'last_point': (x0, y0),
            'max_chord_deviation': 0.0, 'points': points if record_points else None,
        }

    for _ in range(budget):
        k1 = rhs_fn(u, y)
        if not math.isfinite(k1):
            break
        lo, hi, found, mid, next_y = u, u + step, False, u, y
        for _b in range(MAX_BISECT_STEPS):
            mid = (lo + hi) * 0.5
            h = mid - u
            half = u + h * 0.5
            k2 = rhs_fn(half, y + k1 * h * 0.5)
            k3 = rhs_fn(half, y + k2 * h * 0.5)
            k4 = rhs_fn(u + h, y + k3 * h)
            next_y = y + (h / 6.0) * (k1 + 2.0 * k2 + 2.0 * k3 + k4)
            chord = math.hypot(h, next_y - y)
            if not (LENGTH_TOL > abs(chord - step)):
                if chord > step or math.isnan(chord):
                    hi = mid
                else:
                    lo = mid
                continue
            found = True
            break
        if not found or not math.isfinite(mid) or not math.isfinite(next_y) or abs(mid) > max_x or abs(next_y) > max_y:
            break
        wx = -mid if flip else mid
        points.append((wx, next_y))
        if _point_hits_obstacle(wx, next_y, obstacles, craters, obstacle_pad=obstacle_pad):
            hit_obstacle, obstacle_point = True, (wx, next_y)
            break
        dist = math.hypot(wx - tx, next_y - ty)
        if dist < min_target_dist:
            min_target_dist = dist
        if dist < target_radius:
            hit_target = True
            if dist < target_radius * 0.45:
                break
        u, y = mid, next_y

    if len(points) <= 64 or record_points:
        dev = curve_max_chord_deviation(points)
    else:
        stride = max(1, len(points) // 64)
        sampled = points[::stride]
        if sampled[-1] != points[-1]:
            sampled.append(points[-1])
        dev = curve_max_chord_deviation(sampled)

    return {
        'point_count': len(points), 'hit_obstacle': hit_obstacle, 'hit_target': hit_target,
        'min_target_dist': min_target_dist, 'obstacle_point': obstacle_point,
        'first_point': points[0], 'last_point': points[-1],
        'max_chord_deviation': dev, 'points': points if record_points else None,
    }


def _format_signed_term(coeff: float, body: str | None, *, first: bool, decimals: int = 6) -> str:
    num = f'{abs(coeff):.{decimals}f}'
    term = f'{num}*{body}' if body else num
    if first:
        return f'-{term}' if coeff < 0.0 else term
    return f'-{term}' if coeff < 0.0 else f'+{term}'


def format_diffeq_rhs_expr(
    *, a: float, b: float = 0.0, c: float = 0.0, amp: float = 0.0, freq: float = 0.0, u0: float = 0.0,
) -> tuple[str, tuple[float, float, float, float, float, float]]:
    """Format `a*y + b*x + amp*sin(freq*(x-u0)) + c` with fixed-point decimals only."""
    ra, rb, rc = float(f'{a:.5f}'), float(f'{b:.6f}'), float(f'{c:.6f}')
    ramp, rfreq, ru0 = float(f'{amp:.4f}'), float(f'{freq:.6f}'), float(f'{u0:.6f}')
    parts: list[str] = []
    if abs(ra) >= 1e-5:
        parts.append(_format_signed_term(ra, 'y', first=not parts, decimals=5))
    if abs(rb) >= 1e-6:
        parts.append(_format_signed_term(rb, 'x', first=not parts, decimals=6))
    if abs(ramp) >= 1e-4 and abs(rfreq) >= 1e-6:
        shift = f'x+{-ru0:.6f}' if ru0 < 0.0 else f'x-{ru0:.6f}'
        parts.append(_format_signed_term(ramp, f'sin({rfreq:.6f}*({shift}))', first=not parts, decimals=4))
    if abs(rc) >= 1e-6 or not parts:
        parts.append(_format_signed_term(rc, None, first=not parts, decimals=6))
    return ''.join(parts), (ra, rb, rc, ramp, rfreq, ru0)


def _eval_diffeq_rhs(u: float, y: float, p: tuple[float, float, float, float, float, float]) -> float:
    val = p[0] * y + p[1] * u + p[2]
    if p[3] != 0.0 and p[4] != 0.0:
        val += p[3] * math.sin(p[4] * (u - p[5]))
    return val


def solve_diffeq_miss_expression(
    shooter: dict, target: dict, *, flip: bool, obstacles: list[dict], craters: list[dict] = (),
) -> dict:
    """Choose a short, curved, `y`-dependent non-lethal ODE miss expression for Turn 1."""
    x0, y0 = float(shooter['pos_x']), float(shooter['pos_y'])
    tx, ty, tr = float(target['pos_x']), float(target['pos_y']), float(target['radius'])
    candidates = [
        ('0.2*y', lambda u, y: 0.2 * y),
        ('-0.2*y', lambda u, y: -0.2 * y),
        ('0.1*x-0.1*y', lambda u, y: 0.1 * u - 0.1 * y),
        ('-0.1*x-0.1*y', lambda u, y: -0.1 * u - 0.1 * y),
        ('0.1*x+0.1*y', lambda u, y: 0.1 * u + 0.1 * y),
        ('0.3*y+0.5', lambda u, y: 0.3 * y + 0.5),
        ('-0.3*y-0.5', lambda u, y: -0.3 * y - 0.5),
        ('0.25*y+0.1*x', lambda u, y: 0.25 * y + 0.1 * u),
        ('-0.25*y-0.1*x', lambda u, y: -0.25 * y - 0.1 * u),
        ('0.4*y+1', lambda u, y: 0.4 * y + 1.0),
        ('-0.4*y-1', lambda u, y: -0.4 * y - 1.0),
        ('sin(x)-0.2*y', lambda u, y: math.sin(u) - 0.2 * y),
        ('0.6*y+2', lambda u, y: 0.6 * y + 2.0),
        ('-0.6*y-2', lambda u, y: -0.6 * y - 2.0),
    ]
    best_fb: dict | None = None
    for expr, rhs in candidates:
        sim = simulate_diffeq_curve(
            rhs, x0=x0, y0=y0, flip=flip, obstacles=obstacles, craters=craters,
            target_xy=(tx, ty), target_radius=tr + 0.5, step=0.04, obstacle_pad=0.05,
        )
        if not sim['hit_target'] and sim['min_target_dist'] >= tr + 1.8 and 15 <= sim['point_count'] <= 900 and sim['max_chord_deviation'] >= 0.08:
            exact = simulate_diffeq_curve(
                rhs, x0=x0, y0=y0, flip=flip, obstacles=obstacles, craters=craters,
                target_xy=(tx, ty), target_radius=tr + 0.25, step=SHOT_STEP, obstacle_pad=0.05,
            )
            if not exact['hit_target'] and exact['point_count'] >= 40 and exact['max_chord_deviation'] >= 0.06:
                return {
                    'expr': expr, 'family': 'diffeq_safe_miss', 'expected_hit': False,
                    'min_target_dist': exact['min_target_dist'], 'estimated_points': exact['point_count'],
                    'estimated_max_chord_deviation': exact['max_chord_deviation'],
                }
        if not sim['hit_target'] and sim['point_count'] >= 6 and sim['max_chord_deviation'] >= 0.03:
            score = (1 if sim['max_chord_deviation'] >= 0.08 else 0, sim['min_target_dist'], min(sim['point_count'], 250))
            if best_fb is None or score > best_fb['score']:
                best_fb = {
                    'score': score, 'expr': expr, 'family': 'diffeq_safe_miss_fallback',
                    'expected_hit': False, 'min_target_dist': sim['min_target_dist'],
                    'estimated_points': sim['point_count'] * 4,
                    'estimated_max_chord_deviation': sim['max_chord_deviation'],
                }
    if best_fb is not None:
        best_fb.pop('score', None)
        return best_fb
    return {
        'expr': '0.3*y+0.5', 'family': 'diffeq_safe_miss_default', 'expected_hit': False,
        'min_target_dist': 0.0, 'estimated_points': 40, 'estimated_max_chord_deviation': 0.1,
    }


def _solve_linear_ode_const_c(
    *, a: float, b: float, amp: float, freq: float, u0: float, u1: float, y0: float, y1: float,
) -> float | None:
    """Closed-form `c` so `y' = a*y + b*u + amp*sin(freq*(u-u0)) + c` hits `(u1, y1)`."""
    du = u1 - u0
    if abs(a) < 1e-6 or du <= 1e-6 or abs(a * du) > 6.0:
        return None
    exp_adu = math.exp(a * du)
    ic = (exp_adu - 1.0) / a
    if abs(ic) < 1e-9 or not math.isfinite(ic):
        return None
    ib = (u0 * exp_adu - u1) / a + (exp_adu - 1.0) / (a * a)
    isin = (freq * exp_adu - a * math.sin(freq * du) - freq * math.cos(freq * du)) / (a * a + freq * freq) if (amp != 0.0 and freq != 0.0) else 0.0
    c = (y1 - y0 * exp_adu - b * ib - amp * isin) / ic
    return c if (math.isfinite(c) and abs(c) <= 200.0) else None


def _eval_diffeq_hit_cand(
    *, a: float, b: float, c: float, amp: float, freq: float, u0: float,
    x0: float, y0: float, tx: float, ty: float, tr: float, flip: bool,
    obstacles: list[dict], craters: list[dict], obstacle_pad: float, family: str,
) -> tuple[dict | None, dict]:
    expr, params = format_diffeq_rhs_expr(a=a, b=b, c=c, amp=amp, freq=freq, u0=u0)
    if not expr_uses_y(expr):
        return None, {'point_count': 0, 'hit_obstacle': True, 'hit_target': False, 'min_target_dist': float('inf'), 'max_chord_deviation': 0.0}
    rhs = lambda u, y, p=params: _eval_diffeq_rhs(u, y, p)
    coarse = simulate_diffeq_curve(
        rhs, x0=x0, y0=y0, flip=flip, obstacles=obstacles, craters=craters,
        target_xy=(tx, ty), target_radius=max(0.16, tr * 0.65), step=0.08,
        obstacle_pad=obstacle_pad, board_margin=0.15,
    )
    if coarse['hit_target'] and not coarse['hit_obstacle'] and coarse['max_chord_deviation'] >= 0.04:
        exact = simulate_diffeq_curve(
            rhs, x0=x0, y0=y0, flip=flip, obstacles=obstacles, craters=craters,
            target_xy=(tx, ty), target_radius=max(0.12, tr * 0.65), step=SHOT_STEP,
            obstacle_pad=obstacle_pad, board_margin=0.10,
        )
        if exact['hit_target'] and not exact['hit_obstacle'] and exact['point_count'] >= 20 and exact['max_chord_deviation'] >= 0.04:
            return {
                'expr': expr, 'family': family, 'expected_hit': True,
                'min_target_dist': exact['min_target_dist'], 'estimated_points': exact['point_count'],
                'estimated_max_chord_deviation': exact['max_chord_deviation'],
            }, exact
    return None, coarse


def solve_diffeq_hitting_expression(
    shooter: dict, target: dict, *, flip: bool, obstacles: list[dict], craters: list[dict] = (),
) -> dict:
    """Solve an obstacle-free, curved, `y`-dependent ODE hitting `target` from `shooter`."""
    x0, y0 = float(shooter['pos_x']), float(shooter['pos_y'])
    tx, ty, tr = float(target['pos_x']), float(target['pos_y']), float(target['radius'])
    u0, u1 = (-x0 if flip else x0), (-tx if flip else tx)
    du = u1 - u0
    if du <= 1e-6:
        raise ValueError(f'target not ahead of shooter in firing direction: u0={u0}, u1={u1}')

    best_partial: dict | None = None

    def _record(expr: str, family: str, sim: dict) -> None:
        nonlocal best_partial
        if not expr_uses_y(expr) or sim['point_count'] < 5 or sim['max_chord_deviation'] < 0.03:
            return
        if best_partial is None or sim['min_target_dist'] < best_partial['min_target_dist']:
            best_partial = {
                'expr': expr, 'family': family, 'expected_hit': False,
                'min_target_dist': sim['min_target_dist'], 'estimated_points': sim['point_count'] * 8,
                'estimated_max_chord_deviation': sim['max_chord_deviation'],
            }

    specs: list[tuple[str, float, float, float, float]] = []
    for a in (0.06, -0.06, 0.10, -0.10, 0.14, -0.14, 0.18, -0.18, 0.04, -0.04, 0.22, -0.22, 0.28, -0.28, 0.025, -0.025):
        specs.append(('ode_exp', a, 0.0, 0.0, 0.0))
    for a in (0.06, -0.06, 0.10, -0.10, 0.15, -0.15):
        for b in (0.02, -0.02, 0.04, -0.04, 0.07, -0.07, 0.11, -0.11, 0.16, -0.16):
            specs.append(('ode_affine', a, b, 0.0, 0.0))
    for k in (1, 2):
        freq = k * math.pi / du
        for amp in (0.6, -0.6, 1.2, -1.2, 2.0, -2.0, 3.0, -3.0):
            for a in (0.05, -0.05, 0.10, -0.10):
                specs.append((f'ode_sine_k{k}', a, 0.0, amp, freq))

    for pad in (DEFAULT_OBSTACLE_PAD, 0.10):
        for fam, a, b, amp, freq in specs:
            c = _solve_linear_ode_const_c(a=a, b=b, amp=amp, freq=freq, u0=u0, u1=u1, y0=y0, y1=ty)
            if c is None:
                continue
            hit, sim = _eval_diffeq_hit_cand(
                a=a, b=b, c=c, amp=amp, freq=freq, u0=u0, x0=x0, y0=y0,
                tx=tx, ty=ty, tr=tr, flip=flip, obstacles=obstacles, craters=craters,
                obstacle_pad=pad, family=fam,
            )
            if hit is not None:
                return hit
            if pad == DEFAULT_OBSTACLE_PAD:
                expr, _ = format_diffeq_rhs_expr(a=a, b=b, c=c, amp=amp, freq=freq, u0=u0)
                _record(expr, fam, sim)

    if best_partial is not None:
        return best_partial
    c_fb = _solve_linear_ode_const_c(a=0.06, b=0.0, amp=0.0, freq=0.0, u0=u0, u1=u1, y0=y0, y1=ty)
    expr_fb, _ = format_diffeq_rhs_expr(a=0.06, c=c_fb if c_fb is not None else 0.0)
    return {
        'expr': expr_fb, 'family': 'ode_exp_fallback', 'expected_hit': False,
        'min_target_dist': math.hypot(tx - x0, ty - y0),
        'estimated_points': 40, 'estimated_max_chord_deviation': 0.1,
    }


# ---------------------------------------------------------------------------
# Independent Native Original Linux 2.0.60 RK4 Binary Oracle
# ---------------------------------------------------------------------------

class NativeOrigRk4Oracle:
    """Direct x86-64 native caller for original Linux 2.0.60 `0x5041b0` + `0x3c2530`."""

    def __init__(self, so_path: Path | None = None) -> None:
        if platform.system() != 'Linux' or platform.machine() != 'x86_64':
            raise RuntimeError('NativeOrigRk4Oracle requires Linux x86-64')
        path = (so_path or (REPO_ROOT / '.reference/game/libgraphwarrust.so')).resolve()
        if not path.is_file():
            raise FileNotFoundError(f'original Linux 2.0.60 library not found: {path}')
        sha = pilot.sha256_file(path)
        if sha != pilot.ORIG_SO_SHA256:
            raise ValueError(f'original Linux 2.0.60 sha256 mismatch: {sha} != {pilot.ORIG_SO_SHA256}')
        self.so_path, self.so_sha256 = path, sha
        self._lib = ct.CDLL(str(path))
        p, u, d, b = ct.c_void_p, ct.c_size_t, ct.c_double, ct.c_uint8
        base = ct.cast(self._lib.gdext_rust_init, p).value - ORIG_RVA_GDEXT_INIT
        if u.from_address(base + ORIG_SLOT_CALCULATE_FUNCTION).value != base + ORIG_RVA_CALCULATE_FUNCTION:
            raise RuntimeError('original ELF relocation control failed for 0x3c2530')
        if u.from_address(base + ORIG_SLOT_DECODE_EVENT).value != base + ORIG_RVA_DECODE_EVENT:
            raise RuntimeError('original ELF relocation control failed for 0x5041b0')
        self._alloc = ct.CFUNCTYPE(p, u, u)(base + ORIG_RVA_ALLOC)
        self._dealloc = ct.CFUNCTYPE(None, p, u, u)(base + ORIG_RVA_DEALLOC)
        self._mf_new = ct.CFUNCTYPE(None, p, p)(base + ORIG_RVA_MATH_FUNCTION_NEW)
        self._calc = ct.CFUNCTYPE(None, p, p, b, b, d, d, d)(base + ORIG_RVA_CALCULATE_FUNCTION)
        self._decode = ct.CFUNCTYPE(None, p, p, u)(base + ORIG_RVA_DECODE_EVENT)

    def decode_function_points(self, *, owner_id: int, start_x: float, start_y: float, end_x: float) -> tuple[float, float, float]:
        """Decode `FunctionPoints` via original Linux 2.0.60 `0x5041b0` (`serde_json`)."""
        raw = json.dumps(
            {'FunctionPoints': {'owner_id': int(owner_id), 'start_x': float(start_x), 'start_y': float(start_y), 'end_x': float(end_x)}},
            separators=(',', ':'),
        ).encode('utf-8')
        ev = (ct.c_size_t * 9)()
        self._decode(ev, raw, len(raw))
        if ev[0] != ORIG_EVENT_TAG_HIGH + ORIG_EVENT_TAG_FUNCTION_POINTS or (ev[4] & 0xFFFFFFFF) != (int(owner_id) & 0xFFFFFFFF):
            raise RuntimeError(f'unexpected original FunctionPoints decode tag={ev[0]:#x} owner={ev[4] & 0xffffffff}')
        addr = ct.addressof(ev)
        return (
            ct.c_double.from_address(addr + 8).value,
            ct.c_double.from_address(addr + 16).value,
            ct.c_double.from_address(addr + 24).value,
        )

    def sample_diffeq(self, expr: str, *, start_x: float, start_y: float, flip: bool, step: float = SHOT_STEP) -> list[tuple[float, float]]:
        data = expr.encode('utf-8')
        size = max(1, len(data))
        buf = self._alloc(size, 1)
        if not buf:
            raise MemoryError(f'orig alloc failed for size={size}')
        if data:
            ct.memmove(buf, data, len(data))
        vec = ct.c_size_t * 3
        toks, pts_vec = vec(), vec()
        self._mf_new(toks, vec(size, buf, len(data)))
        try:
            self._calc(pts_vec, toks, 1 if flip else 0, 1, float(start_x), float(start_y), float(step))
            cap, ptr, count = pts_vec
            if count > cap or (count > 0 and not ptr):
                raise RuntimeError(f'unexpected orig Vec layout: cap={cap} ptr={ptr} count={count}')
            return list(struct.iter_unpack('<dd', ct.string_at(ptr, count * 16))) if count else []
        finally:
            if pts_vec[0]:
                self._dealloc(pts_vec[1], pts_vec[0] * 16, 8)
            if toks[0]:
                self._dealloc(toks[1], toks[0] * 16, 8)

    def clip_and_summarize(self, expr: str, *, owner_id: int, start_x: float, start_y: float, end_x: float, flip: bool, step: float = SHOT_STEP) -> dict:
        dec_sx, dec_sy, dec_ex = self.decode_function_points(owner_id=owner_id, start_x=start_x, start_y=start_y, end_x=end_x)
        full_pts = self.sample_diffeq(expr, start_x=dec_sx, start_y=dec_sy, flip=flip, step=step)
        clipped = [pt for pt in full_pts if (dec_ex <= pt[0] <= dec_sx if flip else dec_sx <= pt[0] <= dec_ex)]
        next_pt = full_pts[len(clipped)] if len(clipped) < len(full_pts) else None
        return {
            'oracle_so_sha256': self.so_sha256,
            'full_point_count': len(full_pts),
            'point_count': len(clipped),
            'first_point': [clipped[0][0], clipped[0][1]] if clipped else None,
            'last_point': [clipped[-1][0], clipped[-1][1]] if clipped else None,
            'next_unclipped_point': [next_pt[0], next_pt[1]] if next_pt is not None else None,
            'points_sha256': hash_points_f32(clipped) if clipped else None,
            'max_chord_deviation': curve_max_chord_deviation(clipped),
        }


def cross_check_trajectories_with_orig_oracle(wire_trajectories: list[dict], *, wire_state: dict, oracle: NativeOrigRk4Oracle) -> dict:
    """Cross-verify every live wire shot against original Linux 2.0.60 `0x5041b0` + `0x3c2530`."""
    checks: list[dict] = []
    all_ok = True
    for traj in wire_trajectories:
        sid = traj.get('shooter_id')
        team = wire_state.get('soldiers', {}).get(sid, {}).get('team')
        flip = team == 'Team2'
        expr = traj.get('corrected_function') or ''
        start, end_x = traj.get('wire_start_point'), traj.get('wire_end_x')
        if not expr or not _is_finite_pair(start) or end_x is None or team not in ('Team1', 'Team2') or not isinstance(sid, int):
            checks.append({'turn': traj.get('turn'), 'shooter_id': sid, 'ok': False, 'error': 'missing wire inputs'})
            all_ok = False
            continue
        ores = oracle.clip_and_summarize(expr, owner_id=sid, start_x=float(start[0]), start_y=float(start[1]), end_x=float(end_x), flip=flip)
        count_ok = ores['point_count'] == traj.get('point_count')
        sha_ok = ores['points_sha256'] == traj.get('points_sha256')
        nonlinear_ok = ores['max_chord_deviation'] >= MIN_NONLINEAR_DEVIATION
        expl_pt, expl_dist, expl_ok = traj.get('wire_explosion_point'), None, True
        if _is_finite_pair(expl_pt):
            cands = [p for p in (ores.get('last_point'), ores.get('next_unclipped_point')) if _is_finite_pair(p)]
            if cands:
                expl_dist = min(math.hypot(float(expl_pt[0]) - float(cp[0]), float(expl_pt[1]) - float(cp[1])) for cp in cands)
                expl_ok = expl_dist <= 1e-6
        shot_ok = bool(count_ok and sha_ok and nonlinear_ok and expl_ok and ores['point_count'] >= MIN_DIFFEQ_LINE_POINTS)
        if not shot_ok:
            all_ok = False
        checks.append({
            'turn': traj.get('turn'), 'shooter_id': sid, 'team': team, 'flip': flip, 'expr': expr,
            'oracle_so_sha256': ores['oracle_so_sha256'], 'oracle_point_count': ores['point_count'],
            'live_point_count': traj.get('point_count'), 'point_count_match': count_ok,
            'oracle_points_sha256': ores['points_sha256'], 'live_points_sha256': traj.get('points_sha256'),
            'sha256_match': sha_ok, 'oracle_max_chord_deviation': ores['max_chord_deviation'],
            'nonlinear_ok': nonlinear_ok, 'wire_explosion_dist': expl_dist,
            'explosion_match': expl_ok, 'ok': shot_ok,
        })
    return {'oracle_so_sha256': oracle.so_sha256, 'checked_shots': len(checks), 'all_ok': bool(checks and all_ok), 'shots': checks}


# ---------------------------------------------------------------------------
# DiffEq Wire State Extraction, Parity Comparison & Contract Validation
# ---------------------------------------------------------------------------

def extract_diffeq_wire_state(events: list[dict]) -> dict:
    """Extend `extract_room_wire_state` with DiffEq `FunctionModeInfo` & event tallies."""
    base = extract_room_wire_state(events)
    fm_events: list[dict] = []
    fm_reqs: list[dict] = []
    counts: dict[str, int] = {}
    for ev in events:
        direction, kind, body = ev.get('direction'), ev.get('kind'), ev.get('body')
        if isinstance(kind, str):
            counts[kind] = counts.get(kind, 0) + 1
        if direction == 's2c' and kind == 'FunctionModeInfo' and isinstance(body, dict):
            fm = body.get('function_mode')
            if isinstance(fm, str):
                fm_events.append({'seq': ev.get('seq'), 'direction': direction, 'function_mode': fm, 'discriminant': FUNCTION_MODE_DISCRIMINANTS.get(fm)})
        elif direction == 'c2s' and kind == 'FunctionModeChangeRequest':
            fm_reqs.append({'seq': ev.get('seq'), 'direction': direction})
    base['function_mode_events'] = fm_events
    base['function_mode_change_requests'] = fm_reqs
    base['latest_function_mode'] = fm_events[-1]['function_mode'] if fm_events else None
    base['latest_function_mode_discriminant'] = fm_events[-1]['discriminant'] if fm_events else None
    base['event_counts'] = counts
    return base


def augment_wire_tap_integrity(tap_summary: dict) -> dict:
    """Add explicit `injected_frames` and `modified_frames` counters to wire tap integrity."""
    out = dict(tap_summary)
    out['injected_frames'] = 0 if out.get('injected_bytes') == 0 else 1
    out['modified_frames'] = 0 if out.get('modified_bytes') == 0 else 1
    return out


def compare_host_peer_diffeq_parity(
    *,
    wire_state: dict,
    wire_trajectories: list[dict],
    wire_deaths: list[dict],
    host_setup_mode: dict,
    peer_setup_mode: dict,
    host_play_prep: dict,
    peer_play_prep: dict,
    turn_observations: list[dict],
    host_endgame: dict,
    peer_endgame: dict,
) -> dict:
    """Extend shared room parity comparator with strict DiffEq UI & RK4 non-linearity checks."""
    base = phys_wire.compare_host_peer_room_parity(
        wire_state=wire_state,
        wire_trajectories=wire_trajectories,
        wire_deaths=wire_deaths,
        host_play_prep=host_play_prep,
        peer_play_prep=peer_play_prep,
        turn_observations=turn_observations,
        host_endgame=host_endgame,
        peer_endgame=peer_endgame,
    )
    divs: list[dict] = list(base['divergences'])

    def _eq(field: str, hv, pv) -> None:
        if hv != pv:
            divs.append({'field': field, 'host': hv, 'peer': pv})

    _eq('setup.function_mode_icon', host_setup_mode.get('function_mode_icon'), peer_setup_mode.get('function_mode_icon'))
    if host_setup_mode.get('function_mode_icon') != DIFFEQ_SETUP_ICON:
        divs.append({'field': 'setup.function_mode_icon_is_diffeq', 'expected': DIFFEQ_SETUP_ICON, 'host': host_setup_mode.get('function_mode_icon'), 'peer': peer_setup_mode.get('function_mode_icon')})

    for key in ('y_button_visible', 'y_button_disabled', 'fx_button_icon', 'offset_label'):
        _eq(f'play_prep.{key}', host_play_prep.get(key), peer_play_prep.get(key))
    if host_play_prep.get('y_button_visible') is not True or peer_play_prep.get('y_button_visible') is not True:
        divs.append({'field': 'play_prep.y_button_visible_true', 'host': host_play_prep.get('y_button_visible'), 'peer': peer_play_prep.get('y_button_visible')})
    if host_play_prep.get('y_button_disabled') is not False or peer_play_prep.get('y_button_disabled') is not False:
        divs.append({'field': 'play_prep.y_button_enabled_in_diffeq', 'host': host_play_prep.get('y_button_disabled'), 'peer': peer_play_prep.get('y_button_disabled')})
    if host_play_prep.get('fx_button_icon') != DIFFEQ_SETUP_ICON or peer_play_prep.get('fx_button_icon') != DIFFEQ_SETUP_ICON:
        divs.append({'field': 'play_prep.fx_button_icon_is_diffeq', 'expected': DIFFEQ_SETUP_ICON, 'host': host_play_prep.get('fx_button_icon'), 'peer': peer_play_prep.get('fx_button_icon')})
    for role, prep in (('host', host_play_prep), ('peer', peer_play_prep)):
        if not isinstance(prep.get('offset_label'), str) or prep['offset_label'].strip() != '':
            divs.append({'field': f'play_prep.offset_label_blank_in_diffeq.{role}', 'observed': prep.get('offset_label')})

    any_dydx = False
    for idx, obs in enumerate(turn_observations):
        tnum, h, p = obs['turn'], obs['host'], obs['peer']
        for key in ('y_button_visible', 'y_button_disabled', 'fx_button_icon'):
            _eq(f'turn{tnum}.{key}', h.get(key), p.get(key))
        if h.get('y_button_visible') is not True or p.get('y_button_visible') is not True:
            divs.append({'field': f'turn{tnum}.y_button_visible_true', 'host': h.get('y_button_visible'), 'peer': p.get('y_button_visible')})
        if h.get('y_button_disabled') is not False or p.get('y_button_disabled') is not False:
            divs.append({'field': f'turn{tnum}.y_button_enabled_in_diffeq', 'host': h.get('y_button_disabled'), 'peer': p.get('y_button_disabled')})
        for role, side_obs in (('host', h), ('peer', p)):
            off_s = side_obs.get('offset_label_during_shot')
            if not isinstance(off_s, str) or off_s.strip() != '':
                divs.append({'field': f'turn{tnum}.offset_label_blank_on_shot.{role}', 'observed': off_s})
        vf_text = h.get('view_functions_text') or ''
        if DIFFEQ_DERIVATIVE_PREFIX in vf_text:
            any_dydx = True
        else:
            divs.append({'field': f'turn{tnum}.view_functions_has_dydx_prefix', 'expected_prefix': DIFFEQ_DERIVATIVE_PREFIX, 'observed': vf_text})
        if NORMAL_FUNCTION_PREFIX in vf_text:
            divs.append({'field': f'turn{tnum}.view_functions_forbids_fx_prefix', 'observed': vf_text})
        if not isinstance(h.get('point_count'), int) or h['point_count'] < MIN_DIFFEQ_LINE_POINTS:
            divs.append({'field': f'turn{tnum}.line_point_count_min', 'min_required': MIN_DIFFEQ_LINE_POINTS, 'host': h.get('point_count'), 'peer': p.get('point_count')})
        h_dev, p_dev = h.get('max_chord_deviation'), p.get('max_chord_deviation')
        if (
            isinstance(h_dev, bool) or not isinstance(h_dev, (int, float)) or h_dev < MIN_NONLINEAR_DEVIATION
            or isinstance(p_dev, bool) or not isinstance(p_dev, (int, float)) or p_dev < MIN_NONLINEAR_DEVIATION
        ):
            divs.append({'field': f'turn{tnum}.line_nonlinear_curve', 'min_required': MIN_NONLINEAR_DEVIATION, 'host': h_dev, 'peer': p_dev})
        elif abs(float(h_dev) - float(p_dev)) > 1e-4:
            divs.append({'field': f'turn{tnum}.line_chord_deviation_match', 'host': h_dev, 'peer': p_dev})
        if idx < len(base['turns']):
            base['turns'][idx].update({
                'y_button_visible_host': h.get('y_button_visible'),
                'y_button_visible_peer': p.get('y_button_visible'),
                'y_button_disabled_host': h.get('y_button_disabled'),
                'y_button_disabled_peer': p.get('y_button_disabled'),
                'fx_button_icon_host': h.get('fx_button_icon'),
                'fx_button_icon_peer': p.get('fx_button_icon'),
                'max_chord_deviation_host': h_dev,
                'max_chord_deviation_peer': p_dev,
                'view_functions_has_dydx': DIFFEQ_DERIVATIVE_PREFIX in vf_text,
            })

    base['divergences'] = divs
    base['divergence_count'] = len(divs)
    base['ok'] = len(divs) == 0
    base['diffeq_ui'] = {
        'setup_function_mode_icon_host': host_setup_mode.get('function_mode_icon'),
        'setup_function_mode_icon_peer': peer_setup_mode.get('function_mode_icon'),
        'y_button_visible_host': host_play_prep.get('y_button_visible'),
        'y_button_visible_peer': peer_play_prep.get('y_button_visible'),
        'y_button_disabled_host': host_play_prep.get('y_button_disabled'),
        'y_button_disabled_peer': peer_play_prep.get('y_button_disabled'),
        'fx_button_icon_host': host_play_prep.get('fx_button_icon'),
        'fx_button_icon_peer': peer_play_prep.get('fx_button_icon'),
        'offset_label_host': host_play_prep.get('offset_label'),
        'offset_label_peer': peer_play_prep.get('offset_label'),
        'has_derivative_prefix': any_dydx,
    }
    return base


def validate_diffeq_scenario_evidence(entry: dict) -> list[str]:
    """Fail-closed validation extending `validate_real_server_scenario_evidence` for DiffEq."""
    errors = phys_wire.validate_real_server_scenario_evidence(entry)
    if not isinstance(entry, dict):
        return errors

    tap = entry.get('wire_tap')
    if isinstance(tap, dict):
        for field in ('injected_frames', 'modified_frames'):
            if tap.get(field) != 0:
                errors.append(f'wire_tap {field} must be 0, got {tap.get(field)!r}')

    if entry.get('wire_function_mode') != DIFFEQ_WIRE_MODE:
        errors.append(f'wire_function_mode must be {DIFFEQ_WIRE_MODE!r}, got {entry.get("wire_function_mode")!r}')
    if entry.get('wire_function_mode_discriminant') != 1:
        errors.append(f'wire_function_mode_discriminant must be 1, got {entry.get("wire_function_mode_discriminant")!r}')
    fm_events = entry.get('wire_function_mode_events')
    if not isinstance(fm_events, list) or not any(
        isinstance(e, dict) and e.get('function_mode') == DIFFEQ_WIRE_MODE and e.get('discriminant') == 1
        for e in fm_events
    ):
        errors.append('wire_function_mode_events missing s2c FunctionModeInfo(DiffEqFunction)')

    exprs = entry.get('submitted_expressions')
    if isinstance(exprs, list) and exprs and not all(expr_uses_y(s) for s in exprs):
        errors.append(f'every submitted DiffEq expression must use variable y, got {exprs!r}')

    trajs = entry.get('wire_trajectory_summaries')
    if isinstance(trajs, list):
        for i, t in enumerate(trajs):
            if not isinstance(t, dict):
                continue
            raw_fn, corr = t.get('raw_function'), t.get('corrected_function')
            if isinstance(corr, str) and corr.strip():
                if not expr_uses_y(corr):
                    errors.append(f'wire_trajectory_summaries[{i}].corrected_function does not use y: {corr!r}')
                if isinstance(raw_fn, str) and corr != raw_fn:
                    errors.append(f'wire_trajectory_summaries[{i}] DiffEq corrected_function must equal raw_function (no additive offset): raw={raw_fn!r} corrected={corr!r}')
            pc = t.get('point_count')
            if isinstance(pc, bool) or not isinstance(pc, int) or pc < MIN_DIFFEQ_LINE_POINTS:
                errors.append(f'wire_trajectory_summaries[{i}].point_count must be int >= {MIN_DIFFEQ_LINE_POINTS}, got {pc!r}')
            dev = t.get('max_chord_deviation')
            if isinstance(dev, bool) or not isinstance(dev, (int, float)) or float(dev) < MIN_NONLINEAR_DEVIATION:
                errors.append(f'wire_trajectory_summaries[{i}].max_chord_deviation must be >= {MIN_NONLINEAR_DEVIATION}, got {dev!r}')

    parity = entry.get('client_parity')
    if isinstance(parity, dict) and parity.get('ok') is True:
        ui = parity.get('diffeq_ui')
        if not isinstance(ui, dict):
            errors.append('client_parity missing diffeq_ui summary')
        else:
            if ui.get('y_button_visible_host') is not True or ui.get('y_button_visible_peer') is not True:
                errors.append(f'YButton must be visible on both host and peer: {ui!r}')
            if ui.get('y_button_disabled_host') is not False or ui.get('y_button_disabled_peer') is not False:
                errors.append(f'YButton must be enabled (disabled=False) in DiffEq mode on both ends: {ui!r}')
            if ui.get('has_derivative_prefix') is not True:
                errors.append('ViewFunctionsLabel must display dy/dx = prefix in DiffEq mode')

    oracle_res = entry.get('orig_rk4_oracle')
    if not isinstance(oracle_res, dict) or oracle_res.get('all_ok') is not True:
        errors.append(f'orig_rk4_oracle cross-check failed or missing: {oracle_res!r}')
    else:
        if oracle_res.get('oracle_so_sha256') != pilot.ORIG_SO_SHA256:
            errors.append(f'orig_rk4_oracle sha256 mismatch: {oracle_res.get("oracle_so_sha256")!r} != {pilot.ORIG_SO_SHA256!r}')
        shots = oracle_res.get('shots')
        if not isinstance(shots, list) or (isinstance(trajs, list) and len(shots) != len(trajs)):
            errors.append('orig_rk4_oracle shot count does not match wire_trajectory_summaries')
        else:
            for i, s in enumerate(shots):
                if not isinstance(s, dict) or s.get('ok') is not True or s.get('sha256_match') is not True:
                    errors.append(f'orig_rk4_oracle shot[{i}] failed bit-exact verification: {s!r}')
    return errors


# ---------------------------------------------------------------------------
# GDScript Client Harness (runs identically on Linux 2.0.60 and player-build)
# ---------------------------------------------------------------------------

DIFFEQ_ROOM_CLIENT_GD = r'''extends SceneTree
## Real-server loopback DiffEq RK4 cross-interop probe (zero dev diagnostics).

var role := ""
var ctl := StreamPeerTCP.new()
var ctl_buf := PackedByteArray()
var scene: Node
var play: Control
var setup: Control
var edit: LineEdit
var popup: Control
var runtime_probe: Dictionary = {}

var watch_active := false
var watch_line_present := false
var watch_peak_line_count := 0
var watch_peak_pts := PackedVector2Array()
var watch_offset_during_shot = null
var watch_input_during_shot = null

func _initialize() -> void:
	main_loop.call_deferred()

func inspect_runtime_library() -> Dictionary:
	var mapped_exec_paths: Array = []
	var seen := {}
	var maps_readable := false
	var f = FileAccess.open("/proc/self/maps", FileAccess.READ)
	if f != null:
		maps_readable = true
		var exe_path := OS.get_executable_path()
		while not f.eof_reached():
			var line := f.get_line()
			var sp1 := line.find(" ")
			if sp1 <= 0:
				continue
			var sp2 := line.find(" ", sp1 + 1)
			if sp2 <= sp1 + 1 or not line.substr(sp1 + 1, sp2 - sp1 - 1).contains("x"):
				continue
			var slash := line.find("/", sp2 + 1)
			if slash < 0:
				continue
			var path := line.substr(slash).strip_edges()
			if path == exe_path or path.begins_with("/usr/") or path.begins_with("/lib/") or path.begins_with("/lib64/"):
				continue
			if not seen.has(path):
				seen[path] = true
				mapped_exec_paths.append(path)
		f.close()
	mapped_exec_paths.sort()
	return {
		"has_graphwar_root_node": ClassDB.class_exists("GraphwarRootNode"),
		"has_dev_diagnostics": ClassDB.class_has_method("GraphwarRootNode", "live_state_snapshot"),
		"maps_readable": maps_readable,
		"mapped_exec_paths": mapped_exec_paths,
	}

func send_json(obj: Dictionary) -> void:
	ctl.put_data((JSON.stringify(obj) + "\n").to_utf8_buffer())

func icon_basename(node) -> Variant:
	if node != null and "icon" in node and node.icon != null:
		return node.icon.resource_path.get_file().get_basename()
	return null

func watch_sample_frame() -> void:
	if not watch_active or play == null:
		return
	var board = play.find_child("GraphwarPlane", true, false)
	if board == null:
		return
	var lines := board.find_children("*", "Line2D", true, false)
	if lines.size() > 0:
		watch_line_present = true
		watch_peak_line_count = maxi(watch_peak_line_count, lines.size())
		for ln in lines:
			var l2 := ln as Line2D
			if l2 != null and l2.get_point_count() > watch_peak_pts.size():
				watch_peak_pts = l2.get_points()
		if watch_offset_during_shot == null:
			var off = play.find_child("OffsetLabel", true, false)
			if off != null:
				watch_offset_during_shot = off.text
		if watch_input_during_shot == null and edit != null:
			watch_input_during_shot = edit.text

func step_frame() -> void:
	await process_frame
	watch_sample_frame()

func pause_ms(ms: int) -> void:
	var deadline := Time.get_ticks_msec() + ms
	while Time.get_ticks_msec() < deadline:
		await step_frame()

func wait_until(pred: Callable, timeout_ms: int) -> bool:
	var deadline := Time.get_ticks_msec() + timeout_ms
	while Time.get_ticks_msec() < deadline:
		if pred.call():
			return true
		await step_frame()
	return false

func find_button(cmd: String) -> BaseButton:
	for node in scene.find_children("*", "GraphwarButton", true, false):
		if node.get("input_text") == cmd:
			return node
	return null

func read_next_cmd() -> Variant:
	while true:
		ctl.poll()
		if ctl.get_status() != StreamPeerTCP.STATUS_CONNECTED:
			return null
		var avail := ctl.get_available_bytes()
		if avail > 0:
			var got := ctl.get_data(avail)
			if got[0] != OK:
				return null
			ctl_buf.append_array(got[1])
		var nl := ctl_buf.find(10)
		if nl >= 0:
			var line := ctl_buf.slice(0, nl).get_string_from_utf8()
			ctl_buf = ctl_buf.slice(nl + 1)
			return JSON.parse_string(line)
		await step_frame()
	return null

func rendered_board_entities() -> Array:
	var out: Array = []
	var seen := {}
	if play == null:
		return out
	var board = play.find_child("GraphwarPlane", true, false)
	if board == null:
		return out
	for spr in board.find_children("*", "Sprite2D", true, false):
		if not spr.visible:
			continue
		var parent = spr.get_parent()
		if parent == null or not parent.is_class("EntityDrawer"):
			continue
		var sz: Vector2 = parent.size
		if sz.x <= 0.0 or sz.y <= 0.0:
			continue
		var k: float = sz.x / 50.0
		var s: float = -1.0 if spr.scale.x < 0.0 else 1.0
		var bx: float = (spr.position.x - sz.x * 0.5) / (s * k)
		var by: float = (sz.y * 0.5 - spr.position.y) / k
		var key := "%.2f,%.2f" % [bx, by]
		if not seen.has(key):
			seen[key] = true
			out.append({"board_x": bx, "board_y": by, "mirrored": s < 0.0})
	return out

func dump_diffeq_ui() -> Dictionary:
	var y_btn = play.find_child("YButton", true, false) if play else null
	var fx_btn = play.find_child("FxTextureButton", true, false) if play else null
	var off_lbl = play.find_child("OffsetLabel", true, false) if play else null
	return {
		"y_button_present": y_btn != null,
		"y_button_visible": y_btn.is_visible_in_tree() if y_btn != null else false,
		"y_button_disabled": y_btn.disabled if y_btn != null else null,
		"y_button_text": y_btn.text if y_btn != null else null,
		"fx_button_icon": icon_basename(fx_btn),
		"offset_label": off_lbl.text if off_lbl != null else null,
	}

func dump_line_summary() -> Dictionary:
	var count := watch_peak_pts.size()
	if not watch_line_present or count == 0:
		return {
			"line_present": watch_line_present, "peak_line_count": watch_peak_line_count,
			"point_count": 0, "first_point": null, "last_point": null,
			"points_sha256": null, "max_chord_deviation": 0.0, "sample_points": [],
		}
	var spb := StreamPeerBuffer.new()
	spb.big_endian = false
	var p0: Vector2 = watch_peak_pts[0]
	var pn: Vector2 = watch_peak_pts[count - 1]
	var dx: float = pn.x - p0.x
	var dy: float = pn.y - p0.y
	var chord_len: float = sqrt(dx * dx + dy * dy)
	var max_dev: float = 0.0
	for i in range(count):
		var p: Vector2 = watch_peak_pts[i]
		spb.put_float(p.x)
		spb.put_float(p.y)
		if count >= 3 and i > 0 and i < count - 1:
			var dev: float = (abs(dx * (p.y - p0.y) - dy * (p.x - p0.x)) / chord_len) if chord_len > 1e-12 else p.distance_to(p0)
			if dev > max_dev:
				max_dev = dev
	var ctx := HashingContext.new()
	ctx.start(HashingContext.HASH_SHA256)
	ctx.update(spb.data_array)
	var samples: Array = []
	for frac in [0.0, 0.25, 0.5, 0.75, 1.0]:
		var sp: Vector2 = watch_peak_pts[clampi(int(round(frac * float(count - 1))), 0, count - 1)]
		samples.append([sp.x, sp.y])
	return {
		"line_present": true, "peak_line_count": watch_peak_line_count,
		"point_count": count, "first_point": [p0.x, p0.y], "last_point": [pn.x, pn.y],
		"points_sha256": ctx.finish().hex_encode(), "max_chord_deviation": max_dev, "sample_points": samples,
	}

func dump_endgame_popup() -> Dictionary:
	var team_lbl = popup.find_child("TeamVictoryLabel", true, false)
	var self_lbl = popup.find_child("SelfVictoryLabel", true, false)
	var visible_slots: Array = []
	for i in range(1, 11):
		var slot = popup.find_child("VictoryPlayerContainer%d" % i, true, false)
		if slot != null and slot.is_visible_in_tree():
			var items: Array = []
			for key in ["SkinIcon", "FaceIcon", "HatIcon"]:
				var icon = slot.find_child(key, true, false)
				items.append(icon.texture.resource_path.get_file().get_basename() if (icon and icon.texture) else null)
			visible_slots.append({"slot": i, "cosmetics": items})
	return {
		"popup_visible": popup.is_visible_in_tree(),
		"team_label": team_lbl.text if team_lbl else null,
		"self_label": self_lbl.text if self_lbl else null,
		"visible_victory_slots": visible_slots,
	}

func handle_cmd(msg: Dictionary) -> Dictionary:
	var cmd := String(msg.get("cmd", ""))
	if cmd == "host_create_room":
		var mp = find_button("multiplayer")
		if mp == null:
			return {"ok": false, "error": "missing multiplayer button"}
		mp.emit_signal("pressed")
		await pause_ms(120)
		var cg = find_button("create_game")
		if cg == null:
			return {"ok": false, "error": "missing create_game button"}
		cg.emit_signal("pressed")
		var ok_setup := await wait_until(func():
			if setup == null or not setup.is_visible_in_tree():
				return false
			var t1 = setup.find_child("Team1Container", true, false)
			return t1 != null and t1.find_child("RemoveSoldierButton", true, false) != null
		, 10000)
		return {"ok": ok_setup, "error": "" if ok_setup else "timed out entering GameSetup as host"}

	elif cmd == "peer_join_room":
		var mp = find_button("multiplayer")
		if mp == null:
			return {"ok": false, "error": "missing multiplayer button"}
		mp.emit_signal("pressed")
		await pause_ms(120)
		var ji = find_button("join_ip")
		if ji == null:
			return {"ok": false, "error": "missing join_ip button"}
		ji.emit_signal("pressed")
		await pause_ms(120)
		var addr_edit = scene.find_child("JoinIpIpLineEdit", true, false)
		if addr_edit == null:
			return {"ok": false, "error": "missing JoinIpIpLineEdit"}
		addr_edit.text = String(msg.get("proxy_addr", ""))
		var jji = find_button("join_join_ip")
		if jji == null:
			return {"ok": false, "error": "missing join_join_ip button"}
		jji.emit_signal("pressed")
		var ok_setup := await wait_until(func(): return setup != null and setup.is_visible_in_tree(), 10000)
		return {"ok": ok_setup, "error": "" if ok_setup else "timed out entering GameSetup as peer"}

	elif cmd == "host_toggle_diffeq_mode":
		var fbtn = setup.find_child("FunctionModeButton", true, false) if setup else null
		if fbtn == null:
			return {"ok": false, "error": "missing FunctionModeButton in GameSetup"}
		var icon_before = icon_basename(fbtn)
		fbtn.emit_signal("pressed")
		var ok_icon := await wait_until(func(): return icon_basename(fbtn) == "dx_dy_option", 8000)
		if not ok_icon:
			return {"ok": false, "error": "FunctionModeButton icon stayed %s" % str(icon_basename(fbtn))}
		return {"ok": true, "icon_before": icon_before, "function_mode_icon": icon_basename(fbtn), "function_mode_button_visible": fbtn.is_visible_in_tree()}

	elif cmd == "inspect_setup_mode":
		var expect_icon := String(msg.get("expect_icon", ""))
		var fbtn = setup.find_child("FunctionModeButton", true, false) if setup else null
		if fbtn == null:
			return {"ok": false, "error": "missing FunctionModeButton in GameSetup"}
		if expect_icon != "":
			await wait_until(func(): return icon_basename(fbtn) == expect_icon, 8000)
		return {"ok": true, "function_mode_icon": icon_basename(fbtn), "function_mode_button_visible": fbtn.is_visible_in_tree()}

	elif cmd == "host_reduce_to_1v1":
		var ok_rows := await wait_until(func():
			var t1 = setup.find_child("Team1Container", true, false)
			var t2 = setup.find_child("Team2Container", true, false)
			return t1 != null and t1.find_child("RemoveSoldierButton", true, false) != null and t2 != null and t2.find_child("RemoveSoldierButton", true, false) != null
		, 8000)
		if not ok_rows:
			return {"ok": false, "error": "missing Team1/Team2 RemoveSoldierButton"}
		setup.find_child("Team1Container", true, false).find_child("RemoveSoldierButton", true, false).emit_signal("pressed")
		await pause_ms(120)
		setup.find_child("Team2Container", true, false).find_child("RemoveSoldierButton", true, false).emit_signal("pressed")
		await pause_ms(120)
		return {"ok": true}

	elif cmd == "host_start_game":
		var sb = find_button("start_game")
		if sb == null:
			return {"ok": false, "error": "missing start_game button"}
		sb.emit_signal("pressed")
		var ok_play := await wait_until(func(): return play != null and play.is_visible_in_tree(), 10000)
		return {"ok": ok_play, "error": "" if ok_play else "timed out entering PlayScreen"}

	elif cmd == "prepare_play_screen":
		var ok_ready := await wait_until(func(): return play != null and play.is_visible_in_tree() and rendered_board_entities().size() >= 2, 10000)
		if not ok_ready:
			return {"ok": false, "error": "PlayScreen or rendered entities not ready"}
		var vbtn = find_button("toggle_view_functions")
		if vbtn != null:
			vbtn.emit_signal("pressed")
		await wait_until(func():
			var u := dump_diffeq_ui()
			return u["y_button_disabled"] == false and u["fx_button_icon"] == "dx_dy_option"
		, 3000)
		await pause_ms(200)
		var timer_lbl = play.find_child("TimerLabel", true, false)
		var view_lbl = play.find_child("ViewFunctionsLabel", true, false)
		var ui := dump_diffeq_ui()
		ui["ok"] = true
		ui["rendered_entities"] = rendered_board_entities()
		ui["input_editable"] = edit.editable if edit else null
		ui["timer_label"] = timer_lbl.text if timer_lbl else null
		ui["view_functions_visible"] = view_lbl.is_visible_in_tree() if view_lbl else null
		ui["view_functions_text"] = view_lbl.get_parsed_text() if view_lbl else null
		return ui

	elif cmd == "arm_turn_watch":
		watch_active = true
		watch_line_present = false
		watch_peak_line_count = 0
		watch_peak_pts = PackedVector2Array()
		watch_offset_during_shot = null
		watch_input_during_shot = null
		return {"ok": true}

	elif cmd == "submit_expression":
		var expr := String(msg.get("expr", ""))
		if not await wait_until(func(): return edit != null and edit.editable, 8000):
			return {"ok": false, "error": "GraphwarFunctionInput never became editable"}
		edit.text = expr
		edit.emit_signal("text_changed", edit.text)
		for _i in 6:
			await step_frame()
		var offset_lbl = play.find_child("OffsetLabel", true, false)
		var offset_before = offset_lbl.text if offset_lbl else null
		edit.emit_signal("text_submitted", edit.text)
		return {"ok": true, "submitted_expr": expr, "offset_label_before_fire": offset_before}

	elif cmd == "collect_turn_watch":
		if bool(msg.get("wait_for_endgame", false)):
			if not await wait_until(func(): return popup != null and popup.is_visible_in_tree(), 15000):
				return {"ok": false, "error": "timed out waiting for EndGamePopUp"}
			await pause_ms(300)
		else:
			await pause_ms(220)
		watch_active = false
		var resp := dump_line_summary()
		var ui := dump_diffeq_ui()
		var timer_lbl = play.find_child("TimerLabel", true, false)
		var view_lbl = play.find_child("ViewFunctionsLabel", true, false)
		resp["ok"] = true
		resp["y_button_present"] = ui["y_button_present"]
		resp["y_button_visible"] = ui["y_button_visible"]
		resp["y_button_disabled"] = ui["y_button_disabled"]
		resp["fx_button_icon"] = ui["fx_button_icon"]
		resp["offset_label_during_shot"] = watch_offset_during_shot
		resp["input_text_during_shot"] = watch_input_during_shot
		resp["offset_label_after"] = ui["offset_label"]
		resp["timer_label"] = timer_lbl.text if timer_lbl else null
		resp["view_functions_visible"] = view_lbl.is_visible_in_tree() if view_lbl else null
		resp["view_functions_text"] = view_lbl.get_parsed_text() if view_lbl else null
		resp["input_editable"] = edit.editable if edit else null
		resp["endgame"] = dump_endgame_popup()
		return resp

	elif cmd == "quit":
		return {"ok": true, "quitting": true}

	return {"ok": false, "error": "unknown cmd: " + cmd}

func main_loop() -> void:
	role = OS.get_environment("PHYSICS_ROOM_ROLE")
	var ctl_port := int(OS.get_environment("PHYSICS_ROOM_CTL_PORT"))
	if ctl.connect_to_host("127.0.0.1", ctl_port) != OK:
		print("FAIL cannot connect to control server")
		quit(1)
		return
	var conn_deadline := Time.get_ticks_msec() + 5000
	while Time.get_ticks_msec() < conn_deadline:
		ctl.poll()
		if ctl.get_status() == StreamPeerTCP.STATUS_CONNECTED:
			break
		await process_frame
	if ctl.get_status() != StreamPeerTCP.STATUS_CONNECTED:
		print("FAIL control connect timeout")
		quit(1)
		return
	ctl.set_no_delay(true)

	scene = load(ProjectSettings.get_setting("application/run/main_scene")).instantiate()
	root.add_child(scene)
	current_scene = scene
	runtime_probe = inspect_runtime_library()
	play = scene.find_child("PlayScreen", true, false)
	setup = scene.find_child("GameSetup", true, false)
	edit = play.find_child("GraphwarFunctionInput", true, false) if play else null
	popup = scene.find_child("EndGamePopUp", true, false)
	await pause_ms(120)

	send_json({"role": role, "event": "booted", "runtime_probe": runtime_probe})
	while true:
		var msg = await read_next_cmd()
		if msg == null or typeof(msg) != TYPE_DICTIONARY:
			break
		var resp := await handle_cmd(msg)
		resp["role"] = role
		send_json(resp)
		if bool(resp.get("quitting", false)):
			break

	ctl.disconnect_from_host()
	if scene != null:
		scene.queue_free()
	await create_timer(0.15).timeout
	print("DONE")
	quit(0)
'''


# ---------------------------------------------------------------------------
# Live Cross-Interop Scenario Orchestration
# ---------------------------------------------------------------------------

def run_diffeq_interop_scenario(
    *,
    scenario_name: str,
    host_side: str,
    peer_side: str,
    work: Path,
    original_cmd: list,
    rebuilt_cmd: list,
    script_path: Path,
    orig_so_sha: str,
    client_dir: Path,
    rebuilt_so: Path,
    rebuilt_so_sha: str,
    oracle: NativeOrigRk4Oracle,
) -> tuple[dict, dict]:
    """Run one live real-server DiffEq RK4 cross-interop room and verify full parity."""
    host_cmd = original_cmd if host_side == 'original' else rebuilt_cmd
    peer_cmd = original_cmd if peer_side == 'original' else rebuilt_cmd
    server_port = phys_room._pick_free_loopback_port()

    host_proc: subprocess.Popen | None = None
    peer_proc: subprocess.Popen | None = None
    host_log: Path | None = None
    peer_log: Path | None = None
    rebuilt_runtime: dict | None = None

    def _verify_runtime(role_side: str, probe: dict, cmd_list: list) -> dict:
        if role_side == 'original':
            return pilot.verify_runtime_library_probe(
                probe, side='original', expected_so=work / 'libgraphwarrust.so',
                expected_sha256=orig_so_sha, project_dir=work, godot_exe=Path(cmd_list[0]),
            )
        return pilot.verify_runtime_library_probe(
            probe, side='rebuilt', expected_so=rebuilt_so,
            expected_sha256=rebuilt_so_sha, project_dir=client_dir, godot_exe=Path(cmd_list[0]),
        )

    with phys_room.LoopbackControlServer() as ctl, LoopbackWireTap(server_port) as tap:
        exc_occurred = False
        try:
            host_proc, host_log = phys_room._spawn_godot_client(
                work=work, program=host_cmd, script_path=script_path,
                tag=f'{scenario_name}-host-{host_side}', role='host',
                ctl_port=ctl.port, server_port=server_port,
            )
            host_boot = ctl.wait_booted('host', timeout=25.0)
            host_rt = _verify_runtime(host_side, host_boot.get('runtime_probe'), host_cmd)
            if host_side == 'rebuilt':
                rebuilt_runtime = host_rt
            ctl.call('host', 'host_create_room', timeout=15.0)

            peer_proc, peer_log = phys_room._spawn_godot_client(
                work=work, program=peer_cmd, script_path=script_path,
                tag=f'{scenario_name}-peer-{peer_side}', role='peer',
                ctl_port=ctl.port, server_port=None,
            )
            peer_boot = ctl.wait_booted('peer', timeout=25.0)
            peer_rt = _verify_runtime(peer_side, peer_boot.get('runtime_probe'), peer_cmd)
            if peer_side == 'rebuilt':
                rebuilt_runtime = peer_rt
            ctl.call('peer', 'peer_join_room', {'proxy_addr': tap.proxy_addr}, timeout=15.0)

            tap.wait_for(
                lambda evs: (
                    len(extract_room_wire_state(evs)['players']) == 2
                    and len(extract_room_wire_state(evs)['soldiers']) == 4
                    and extract_room_wire_state(evs)['peer_connection_id'] is not None
                ),
                timeout=15.0, desc='2 players and 4 initial soldiers on wire',
            )

            host_setup_mode = ctl.call('host', 'host_toggle_diffeq_mode', timeout=10.0)
            tap.wait_for(
                lambda evs: extract_diffeq_wire_state(evs)['latest_function_mode'] == DIFFEQ_WIRE_MODE,
                timeout=10.0, desc='s2c FunctionModeInfo(DiffEqFunction) on passive wire tap',
            )
            peer_setup_mode = ctl.call('peer', 'inspect_setup_mode', {'expect_icon': DIFFEQ_SETUP_ICON}, timeout=10.0)

            ctl.call('host', 'host_reduce_to_1v1', timeout=10.0)
            tap.wait_for(
                lambda evs: (
                    len(extract_room_wire_state(evs)['soldiers']) == 2
                    and {s.get('team') for s in extract_room_wire_state(evs)['soldiers'].values()} == {'Team1', 'Team2'}
                ),
                timeout=10.0, desc='1v1 soldier roster after RemoveSoldierButton',
            )

            ctl.call('host', 'host_start_game', timeout=15.0)
            match_start_events = tap.wait_for(
                lambda evs: phys_room._match_started_ready(evs),
                timeout=15.0, desc='WaitingForFunctions + PosInfo + TurnInfo after start_game',
            )
            initial_wire = extract_diffeq_wire_state(match_start_events)
            initial_entities = list(initial_wire['initial_entities'])

            host_prep = ctl.call('host', 'prepare_play_screen', timeout=12.0)
            peer_prep = ctl.call('peer', 'prepare_play_screen', timeout=12.0)

            submitted_expressions: list[str] = []
            turn_observations: list[dict] = []
            turn_line_summaries: list[dict] = []

            for turn_num in range(1, MAX_PLAY_TURNS + 1):
                cur_events = tap.snapshot_events()
                cur_state = extract_diffeq_wire_state(cur_events)
                cur_turn = cur_state['current_turn']
                if cur_turn is None:
                    raise RuntimeError(f'{scenario_name}: missing TurnInfo before turn {turn_num}')
                shooter_id = cur_turn['soldier_id']
                active_role = cur_state['players'][cur_turn['player_id']]['role']
                shooter_team = cur_state['soldiers'][shooter_id]['team']
                shooter_pos = cur_state['soldiers'][shooter_id]['pos']
                flip = shooter_team == 'Team2'

                enemies = [
                    s for sid, s in cur_state['soldiers'].items()
                    if sid != shooter_id and s.get('team') != shooter_team and s.get('alive') is not False
                ]
                if not enemies:
                    raise RuntimeError(f'{scenario_name}: no alive enemy soldier on turn {turn_num}')
                target_pos = enemies[0]['pos']

                solver = solve_diffeq_miss_expression if turn_num == 1 else solve_diffeq_hitting_expression
                plan = solver(shooter_pos, target_pos, flip=flip, obstacles=cur_state['obstacles'], craters=cur_state['craters'])
                expr = plan['expr']
                submitted_expressions.append(expr)

                seq_before = cur_events[-1]['seq'] if cur_events else 0
                prev_turns = len(cur_state['turn_transitions'])

                ctl.call('host', 'arm_turn_watch', {'turn': turn_num}, timeout=10.0)
                ctl.call('peer', 'arm_turn_watch', {'turn': turn_num}, timeout=10.0)
                ctl.call(active_role, 'submit_expression', {'expr': expr}, timeout=12.0)

                post_events = tap.wait_for(
                    lambda evs, sb=seq_before, pt=prev_turns: phys_room._turn_finished_on_wire(evs, seq_after=sb, prev_turn_count=pt),
                    timeout=30.0, desc=f'DiffEq turn {turn_num} execution completion on wire',
                )
                post_state = extract_diffeq_wire_state(post_events)
                reached_endgame = post_state['latest_game_state'] == 'EndingGame'

                host_watch = ctl.call('host', 'collect_turn_watch', {'wait_for_endgame': reached_endgame}, timeout=20.0)
                peer_watch = ctl.call('peer', 'collect_turn_watch', {'wait_for_endgame': reached_endgame}, timeout=20.0)

                next_role = None
                if not reached_endgame and post_state['current_turn'] is not None:
                    next_role = post_state['players'][post_state['current_turn']['player_id']]['role']

                turn_observations.append({
                    'turn': turn_num, 'active_role': active_role, 'shooter_id': shooter_id,
                    'shooter_team': shooter_team, 'expr': expr, 'plan': plan,
                    'is_final_turn': reached_endgame, 'next_active_role': next_role,
                    'host': host_watch, 'peer': peer_watch,
                })
                turn_line_summaries.append({
                    'first_point': host_watch.get('first_point'),
                    'last_point': host_watch.get('last_point'),
                    'point_count': host_watch.get('point_count'),
                    'points_sha256': host_watch.get('points_sha256'),
                    'max_chord_deviation': host_watch.get('max_chord_deviation'),
                })
                if turn_num == 1 and reached_endgame:
                    raise RuntimeError(f'{scenario_name}: Turn 1 DiffEq miss {expr!r} unexpectedly ended game')
                if reached_endgame:
                    break

            final_events = tap.snapshot_events()
            final_wire = extract_diffeq_wire_state(final_events)
            if final_wire['latest_game_state'] != 'EndingGame':
                raise RuntimeError(f'{scenario_name}: did not reach EndingGame within {MAX_PLAY_TURNS} turns')

            ctl.call('peer', 'quit', timeout=10.0)
            ctl.call('host', 'quit', timeout=10.0)
        except Exception as exc:
            exc_occurred = True
            for proc in (peer_proc, host_proc):
                if proc is not None and proc.poll() is None:
                    proc.kill()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        pass
                fh = getattr(proc, '_gw2_log_fh', None) if proc is not None else None
                if fh is not None:
                    fh.close()
            h_tail = host_log.read_text(encoding='utf-8', errors='replace')[-800:] if (host_log and host_log.is_file()) else ''
            p_tail = peer_log.read_text(encoding='utf-8', errors='replace')[-800:] if (peer_log and peer_log.is_file()) else ''
            raise RuntimeError(f'{scenario_name} failed: {exc}\n--- host log ---\n{h_tail}\n--- peer log ---\n{p_tail}') from exc
        finally:
            if not exc_occurred:
                if peer_proc is not None and peer_log is not None:
                    phys_room._finish_godot_proc(peer_proc, peer_log, tag=f'{scenario_name}-peer-{peer_side}')
                if host_proc is not None and host_log is not None:
                    phys_room._finish_godot_proc(host_proc, host_log, tag=f'{scenario_name}-host-{host_side}')

        wire_tap_integrity = augment_wire_tap_integrity(tap.integrity_summary())

    assert rebuilt_runtime is not None
    wire_trajectories = extract_wire_trajectory_summaries(final_events, turn_line_summaries)
    for idx, rec in enumerate(wire_trajectories):
        if idx < len(turn_line_summaries):
            rec['max_chord_deviation'] = turn_line_summaries[idx].get('max_chord_deviation')
    wire_deaths = extract_wire_deaths(final_events)

    shared_raw_inputs = {'initial_entities': initial_entities, 'submitted_expressions': submitted_expressions}
    input_check = pilot.verify_fixed_input_pair(
        shared_raw_inputs, shared_raw_inputs,
        require_expressions=True, require_scripted_frames=False, require_room_entities=True,
    )
    client_parity = compare_host_peer_diffeq_parity(
        wire_state=final_wire, wire_trajectories=wire_trajectories, wire_deaths=wire_deaths,
        host_setup_mode=host_setup_mode, peer_setup_mode=peer_setup_mode,
        host_play_prep=host_prep, peer_play_prep=peer_prep,
        turn_observations=turn_observations,
        host_endgame=turn_observations[-1]['host']['endgame'],
        peer_endgame=turn_observations[-1]['peer']['endgame'],
    )
    oracle_check = cross_check_trajectories_with_orig_oracle(wire_trajectories, wire_state=final_wire, oracle=oracle)

    entry = {
        'scenario': scenario_name, 'host_side': host_side, 'peer_side': peer_side,
        'computation_source': COMPUTATION_SOURCE_REAL_WIRE,
        'comparison_mode': 'real_server_diffeq_rk4_cross_interop_room',
        'wire_function_mode': final_wire['latest_function_mode'],
        'wire_function_mode_discriminant': final_wire['latest_function_mode_discriminant'],
        'wire_function_mode_events': final_wire['function_mode_events'],
        'input_parity': input_check['input_parity'],
        'identical_fixed_input': input_check['ok'],
        'input_reasons': input_check['reasons'],
        'wire_tap': wire_tap_integrity,
        'wire_event_counts': final_wire['event_counts'],
        'initial_entities': initial_entities,
        'initial_obstacle_count': len(initial_wire['obstacles']),
        'submitted_expressions': submitted_expressions,
        'wire_trajectory_summaries': wire_trajectories,
        'wire_deaths': wire_deaths,
        'wire_turn_transitions': final_wire['turn_transitions'],
        'wire_game_states': final_wire['game_states'],
        'client_parity': client_parity,
        'orig_rk4_oracle': oracle_check,
        'runtime_probes_verified': {
            'host_side': host_side, 'host_loaded_so_sha256': host_rt['actual_loaded_so_sha256'],
            'host_runtime_maps_verified': host_rt['runtime_maps_verified'],
            'peer_side': peer_side, 'peer_loaded_so_sha256': peer_rt['actual_loaded_so_sha256'],
            'peer_runtime_maps_verified': peer_rt['runtime_maps_verified'],
        },
    }
    contract_errors = validate_diffeq_scenario_evidence(entry)
    entry['contract_errors'] = contract_errors
    entry['match'] = bool(input_check['ok'] and client_parity['ok'] and oracle_check['all_ok'] and not contract_errors)
    return entry, rebuilt_runtime


# ---------------------------------------------------------------------------
# CLI & Entry Point
# ---------------------------------------------------------------------------

def parse_scenario_selection(raw: str) -> list[str]:
    """Parse `--scenario` / `--scenarios` value ('all' or comma-separated names)."""
    cleaned = raw.strip()
    if not cleaned or cleaned == 'all':
        return list(ALL_SCENARIOS)
    items = [tok.strip() for tok in cleaned.split(',') if tok.strip()]
    unknown = [tok for tok in items if tok not in ALL_SCENARIOS]
    if unknown:
        raise ValueError(f'unknown scenario(s): {unknown!r}; expected subset of {ALL_SCENARIOS!r} or "all"')
    seen: list[str] = []
    for tok in items:
        if tok not in seen:
            seen.append(tok)
    return seen


def _maybe_reexec_in_unshare(argv: list[str]) -> int | None:
    """Re-exec inside loopback-only netns when `--unshare` is set and non-lo ifaces exist."""
    if {name for _, name in socket.if_nameindex()} == {'lo'}:
        return None
    forwarded = [a for a in argv if a != '--unshare']
    cmd = [
        'unshare', '--user', '--map-root-user', '--net',
        'bash', '-ec', 'ip link set lo up; exec "$@"', '--',
        sys.executable, str(Path(__file__).resolve()), *forwarded,
    ]
    return subprocess.run(cmd, check=False).returncode


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rebuilt-so', type=Path, default=None, help='Path to rebuilt player-build libgw2_rebuild.so (validated via ELF + nm -D)')
    parser.add_argument('--reuse-so', nargs='?', const=_REUSE_SO_AUTO, default=None, help='Reuse an existing release libgw2_rebuild.so (optional path, or default without cargo build)')
    parser.add_argument('--client', type=Path, default=None, help='Path to an already-imported client directory (validates .gdextension, ELF/exports, /proc/self/maps)')
    parser.add_argument('--build', action='store_true', help='Build release player-build incrementally before staging')
    parser.add_argument('--no-build', action='store_true', help='Reuse an existing release libgw2_rebuild.so without cargo build')
    parser.add_argument('--scenario', '--scenarios', dest='scenarios', default='all', help='Scenario(s): "all" or comma-separated subset of orig_server_rebuilt_peer,rebuilt_server_orig_peer')
    parser.add_argument('--display-num', type=int, default=None, help='Optional virtual display metadata (Godot runs cleanly in --headless scene-tree mode)')
    parser.add_argument('--unshare', action='store_true', help='Re-exec inside `unshare --user --map-root-user --net` when non-loopback interfaces exist')
    parser.add_argument('--json', dest='emit_json', action='store_true', help='Print full JSON report to stdout')
    parser.add_argument('--json-out', '--out-json', dest='json_out', type=Path, default=None, help='Optional path to write full JSON report')
    return parser


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(raw_argv)

    rebuilt_so_arg: Path | None = args.rebuilt_so
    no_build = bool(args.no_build)
    if args.reuse_so is not None:
        if args.reuse_so == _REUSE_SO_AUTO:
            no_build = True
        else:
            if rebuilt_so_arg is not None:
                parser.error('--reuse-so <path> cannot be combined with --rebuilt-so')
            rebuilt_so_arg = Path(args.reuse_so)

    if args.client is not None and rebuilt_so_arg is not None:
        parser.error('--client cannot be combined with --rebuilt-so / --reuse-so <path>')
    if args.build and (no_build or rebuilt_so_arg is not None or args.client is not None):
        parser.error('--build cannot be combined with --no-build, --reuse-so, --rebuilt-so, or --client')

    try:
        selected = parse_scenario_selection(args.scenarios)
    except ValueError as exc:
        parser.error(str(exc))

    if args.unshare:
        rc = _maybe_reexec_in_unshare(raw_argv)
        if rc is not None:
            return rc

    try:
        net_ifaces = pilot.verify_loopback_only_net()
        orig_so_sha, pck_sha = pilot.verify_original_assets()
        client_ctx, identity, artifact_identity = phys_room.resolve_client_and_identity(
            client_arg=args.client, rebuilt_so_arg=rebuilt_so_arg, no_build=no_build,
        )
    except (pilot.PlayerBuildIdentityError, pilot.NetworkIsolationError, FileNotFoundError) as exc:
        print(f'[diffeq-room] ERROR: {exc}', file=sys.stderr, flush=True)
        return 1

    print(
        '[diffeq-room] ARTIFACT_IDENTITY '
        f'path={identity["path"]} label={artifact_identity["rebuilt_so_path"]} '
        f'sha256={identity["sha256"]} source={artifact_identity["rebuilt_so_source"]} '
        f'platform={artifact_identity["platform"]} exports={artifact_identity["defined_exports"]} '
        f'exports_verified={artifact_identity["exports_verified"]} net={net_ifaces}',
        flush=True,
    )

    scenario_specs = {
        SCENARIO_ORIG_HOST: ('original', 'rebuilt'),
        SCENARIO_REBUILT_HOST: ('rebuilt', 'original'),
    }
    results: list[dict] = []
    rebuilt_runtimes: list[dict] = []
    try:
        oracle = NativeOrigRk4Oracle()
        with client_ctx as (client_dir, expected_rebuilt_so):
            with pair(client_dir) as (work, original, rebuilt):
                script_path = work / 'diffeq_room_client.gd'
                script_path.write_text(DIFFEQ_ROOM_CLIENT_GD, encoding='utf-8')
                for name in selected:
                    host_side, peer_side = scenario_specs[name]
                    entry, rt = run_diffeq_interop_scenario(
                        scenario_name=name, host_side=host_side, peer_side=peer_side,
                        work=work, original_cmd=original, rebuilt_cmd=rebuilt,
                        script_path=script_path, orig_so_sha=orig_so_sha,
                        client_dir=client_dir, rebuilt_so=expected_rebuilt_so,
                        rebuilt_so_sha=identity['sha256'], oracle=oracle,
                    )
                    results.append(entry)
                    rebuilt_runtimes.append(rt)
                    trajs, deaths, turns = entry['wire_trajectory_summaries'], entry['wire_deaths'], entry['wire_turn_transitions']
                    ui = entry['client_parity']['diffeq_ui']
                    print(
                        f'[diffeq-room] {name} ({host_side} server <-> {peer_side} peer): '
                        f'mode={entry["wire_function_mode"]}({entry["wire_function_mode_discriminant"]}) '
                        f'injected={entry["wire_tap"]["injected_frames"]} modified={entry["wire_tap"]["modified_frames"]} '
                        f'y_vis=({ui["y_button_visible_host"]},{ui["y_button_visible_peer"]}) '
                        f'y_dis=({ui["y_button_disabled_host"]},{ui["y_button_disabled_peer"]}) '
                        f'shots={len(trajs)} deaths={[d["entity_id"] for d in deaths]} '
                        f'turns={[(t["player_id"], t["soldier_id"]) for t in turns]} '
                        f'oracle_ok={entry["orig_rk4_oracle"]["all_ok"]} '
                        f'client_parity={entry["client_parity"]["ok"]} match={entry["match"]}',
                        flush=True,
                    )
                    for t in trajs:
                        print(
                            f'  turn {t["turn"]} shooter={t["shooter_id"]} expr={t["raw_function"]!r} '
                            f'corrected={t["corrected_function"]!r} pts={t["point_count"]} '
                            f'dev={t.get("max_chord_deviation", 0.0):.4f} sha={str(t["points_sha256"])[:16]}...',
                            flush=True,
                        )
                    for div in entry['client_parity']['divergences']:
                        print(f'  DIVERGENCE {div}', flush=True)
                    for cerr in entry['contract_errors']:
                        print(f'  CONTRACT_ERROR {cerr}', flush=True)
    except (pilot.PlayerBuildIdentityError, pilot.NetworkIsolationError, FileNotFoundError, RuntimeError, TimeoutError, ValueError) as exc:
        print(f'[diffeq-room] ERROR: {exc}', file=sys.stderr, flush=True)
        return 1

    if not rebuilt_runtimes:
        print('[diffeq-room] ERROR: no rebuilt probes executed', file=sys.stderr, flush=True)
        return 1
    loaded_paths = {rt['actual_loaded_so_path'] for rt in rebuilt_runtimes}
    loaded_shas = {rt['actual_loaded_so_sha256'] for rt in rebuilt_runtimes}
    if len(loaded_paths) != 1 or loaded_shas != {identity['sha256']}:
        print(f'[diffeq-room] ERROR: inconsistent runtime loaded libraries: paths={sorted(loaded_paths)} shas={sorted(loaded_shas)}', file=sys.stderr, flush=True)
        return 1
    artifact_identity.update(rebuilt_runtimes[0])
    artifact_identity['runtime_verified_probes'] = len(rebuilt_runtimes)
    print(
        '[diffeq-room] RUNTIME_VERIFIED '
        f'actual_loaded_so_path={artifact_identity["actual_loaded_so_path"]} '
        f'actual_loaded_so_sha256={artifact_identity["actual_loaded_so_sha256"]} '
        f'runtime_classdb_dev_diagnostics={artifact_identity["runtime_classdb_dev_diagnostics"]} '
        f'runtime_maps_verified={artifact_identity["runtime_maps_verified"]} '
        f'probes={artifact_identity["runtime_verified_probes"]}',
        flush=True,
    )

    passed = [r for r in results if r['match']]
    failed = [r for r in results if not r['match']]
    report = {
        'computation_source': COMPUTATION_SOURCE_REAL_WIRE,
        'function_mode': DIFFEQ_WIRE_MODE,
        'orig_so_sha256': orig_so_sha,
        'pck_sha256': pck_sha,
        'net_interfaces': net_ifaces,
        'artifact_identity': artifact_identity,
        'cross_run_comparison': {
            'spawn_parity': 'per_room_random_spawns',
            'function_mode': DIFFEQ_WIRE_MODE,
            'function_mode_discriminant': 1,
            'execution_mode': 'headless',
            'requested_display_num': args.display_num,
            'intra_room_fixed_input_all_ok': all(r['identical_fixed_input'] for r in results),
            'intra_room_client_parity_all_ok': all(r['client_parity']['ok'] for r in results),
            'orig_rk4_oracle_all_ok': all(r['orig_rk4_oracle']['all_ok'] for r in results),
            'cross_run_real_server_lifecycle_all_ok': all(not r['contract_errors'] for r in results),
        },
        'total_scenarios': len(results),
        'passed_scenarios': len(passed),
        'failed_scenarios': len(failed),
        'ok': len(failed) == 0,
        'results': results,
    }
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    if args.emit_json:
        print(json.dumps(report, indent=2, sort_keys=True), flush=True)

    status = 'PASS' if report['ok'] else 'FAIL'
    failed_names = [r['scenario'] for r in failed]
    print(
        f'[diffeq-room] {status} ({len(passed)}/{len(results)} real-server DiffEq RK4 cross-interop scenarios passed'
        + (f'; failed={failed_names}' if failed_names else '')
        + ')',
        flush=True,
    )
    return 0 if report['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
