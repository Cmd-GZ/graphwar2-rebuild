#!/usr/bin/env python3
"""R02 Pillar 3: Linux compile-time math linkage vs runtime libm 2x2 separation.

Quantitatively separates three independent axes on Linux x86_64:
  Axis 1 (Compile-time math linkage):
      compat/math/elf_math.rs (@GLIBC_2.2.5) vs plain f64 (@@GLIBC_2.29)
  Axis 2 (Runtime libm substitution):
      host libm.so.6 (glibc 2.44) vs Steam Runtime sniper libm-2.31.so
  Axis 3 (CPU / emulator):
      native x86-64 SSE2 mulsd(-qNaN, +qNaN) vs QEMU SoftFloat (Unicorn)

Modes:
  --check-direct      Direct dlvsym 2x2 scalar check (30,106) + Normal Ziggurat
                      boundary separation (§528) + live original Linux 2.0.60
                      evaluator under host vs sniper (no prebuilt .so needed).
  --check-matrix      Full rebuilt-library 2x2 matrix across 30,106 scalars,
                      49,742 parse_matrix slots, 117,747 real replay evaluations
                      (unless --skip-real-replays), 5 DiffEq RK4 boundary shots,
                      and native fmodf@GLIBC_2.38 loader separation.
  --negative          Run tamper/classification negative controls.
"""

from __future__ import annotations

import argparse
from collections import Counter
import copy
import ctypes as ct
import gzip
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import sys

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from linux_math_probe import INPUT_SHA, SCALARS, TAGS, TRACKED, dl_info, player_entry
from math_function_native import STEAM_LIBM_SHA, isolated_image
from parse_matrix import NAN_SIGN_SLOTS, XY, load_truth
from removal_replays import read as read_replay, windows as replay_windows
from replay_clock_disasm import Elf
from replay_function_oracle import projections as replay_projections

ORIG_LINUX_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
HOST_LIBM_244_SHA256 = "3f8e6b51b408826f4c48e537e5fd5fe955bfc3a78905516994de0d8ff14f9ff9"
SNIPER_REL_PATH = Path("steam/sniper-3.0.20261110.268881/x86_64-linux-gnu/libm-2.31.so")
ORIG_REL_PATH = Path("game/libgraphwarrust.so")
REPLAYS_REL_DIR = Path("replays/gw2-replays-snapshot/replays")

DIFFEQ_CASES = [
    ("1783255136", 0),
    ("1783264425", 4),
    ("1783266262", 0),
    ("1783428287", 2),
    ("1783428358", 0),
]

EXPECTED_LINK_SCALAR_DIFFS = 1432
EXPECTED_RUNTIME_SCALAR_DIFFS = 10
EXPECTED_RUNTIME_SCALAR_BY_OP = {"cos": 2, "tan": 4, "exp": 2, "pow": 2}
EXPECTED_LINK_PARSE_SLOTS = 177
EXPECTED_LINK_PARSE_CASES = 108
EXPECTED_RUNTIME_PARSE_SLOTS = 1
EXPECTED_LINK_REAL_SLOTS = 135
EXPECTED_LINK_REAL_TEXTS = 43
EXPECTED_RUNTIME_REAL_SLOTS = 5
NAN_POS = "7ff8000000000000"
NAN_NEG = "fff8000000000000"

# Ziggurat Normal boundary inputs from re/tools/normal_libm.py (§528).
ZIGGURAT_BOUNDARIES = {
    "tail_log": ("log", "3f911c1c04000020", "c0105e0621732642", "c0105e0621732641"),
    "wedge_exp": ("exp", "c01795cbbe5be661", "3f66866a1b63b04d", "3f66866a1b63b04c"),
}

ENV = dict(os.environ, LC_ALL="C")


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise ValueError(msg)


def resolve_ref_dir(override: Path | None = None) -> Path:
    if override is not None:
        return override.resolve(strict=True)
    for key in ("GW2_REFERENCE_DIR", "GW2_REFERENCE"):
        val = os.environ.get(key)
        if val and Path(val).is_dir():
            return Path(val).resolve()
    local = REPO_ROOT / ".reference"
    if local.is_dir():
        return local
    try:
        common = subprocess.check_output(
            ["git", "-C", str(REPO_ROOT), "rev-parse", "--git-common-dir"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        cand = (REPO_ROOT / common).resolve().parent / ".reference"
        if cand.is_dir():
            return cand
    except (OSError, subprocess.CalledProcessError):
        pass
    return local


def file_sha256(path: Path) -> str:
    h = sha256()
    with path.open("rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()


def f64_hex(val: float) -> str:
    return struct.pack(">d", val).hex()


def hex_f64(bits: str) -> float:
    return struct.unpack(">d", bytes.fromhex(bits))[0]


def host_glibc_version() -> str:
    libc = ct.CDLL(None)
    libc.gnu_get_libc_version.restype = ct.c_char_p
    return libc.gnu_get_libc_version().decode("ascii")


def load_scalar_inputs() -> list[tuple[int, str, tuple[str, ...], list[tuple[int, int]], tuple[float, ...]]]:
    fixture = REPO_ROOT / "re/fixtures/windows_math_truth.tsv"
    digest = sha256()
    rows = []
    for idx, line in enumerate(fixture.read_text(encoding="ascii").splitlines(), 1):
        if line.startswith(("#", "function\t")):
            continue
        name, x, _, y = line.split("\t")
        digest.update(f"{name} {x} {y}\n".encode("ascii"))
        tokens = [(TAGS[name], 0), (0, 0)] + ([(1, 0)] if name == "pow" else [])
        raw = (x, y) if name == "pow" else (x,)
        args = tuple(hex_f64(t) for t in raw)
        require(tuple(f64_hex(a) for a in args) == raw, f"input bit drift at line {idx}")
        rows.append((idx, name, raw, tokens, args))
    require(len(rows) == 30106 and digest.hexdigest() == INPUT_SHA, "windows_math_truth.tsv mismatch")
    return rows


# ---------------------------------------------------------------------------
# 1. Direct dlvsym 2x2 separation (host vs sniper x GLIBC_2.2.5 vs GLIBC_2.29)
# ---------------------------------------------------------------------------

def bind_dlvsym_2x2(sniper_libm: Path) -> tuple[dict[str, dict], dict]:
    sniper_libm = sniper_libm.resolve(strict=True)
    require(file_sha256(sniper_libm) == STEAM_LIBM_SHA, f"sniper libm SHA256 mismatch: {sniper_libm}")

    host_cdll = ct.CDLL("libm.so.6")
    host_path, _ = dl_info(ct.cast(host_cdll.exp, ct.c_void_p).value)
    host_sha = file_sha256(host_path)

    dl = ct.CDLL(None)
    dl.dlmopen.restype = ct.c_void_p
    dl.dlmopen.argtypes = [ct.c_long, ct.c_char_p, ct.c_int]
    dl.dlvsym.restype = ct.c_void_p
    dl.dlvsym.argtypes = [ct.c_void_p, ct.c_char_p, ct.c_char_p]
    dl.dlsym.restype = ct.c_void_p
    dl.dlsym.argtypes = [ct.c_void_p, ct.c_char_p]

    sniper_handle = dl.dlmopen(-1, bytes(sniper_libm), 2)
    require(bool(sniper_handle), "dlmopen(sniper libm-2.31.so) failed")

    # Functions with distinct GLIBC_2.2.5 vs GLIBC_2.29 implementations on x86-64:
    versioned = {"ln": ("log", 1), "exp": ("exp", 1), "pow": ("pow", 2)}
    unversioned = {"sin": ("sin", 1), "cos": ("cos", 1), "tan": ("tan", 1), "log10": ("log10", 1)}

    cells: dict[str, dict] = {}
    for rt_name, handle, expected_path in (
        ("host", host_cdll._handle, host_path),
        ("sniper", sniper_handle, sniper_libm),
    ):
        for symver in ("2.2.5", "2.29"):
            fns = {}
            for op, (sym, arity) in {**versioned, **unversioned}.items():
                if op in versioned:
                    addr = dl.dlvsym(handle, sym.encode("ascii"), f"GLIBC_{symver}".encode("ascii"))
                else:
                    addr = dl.dlvsym(handle, sym.encode("ascii"), b"GLIBC_2.2.5") or dl.dlsym(handle, sym.encode("ascii"))
                require(bool(addr), f"missing {sym}@{symver} in {rt_name}")
                resolved_path, _ = dl_info(addr)
                require(resolved_path == expected_path, f"{rt_name} {sym}@{symver} resolved to {resolved_path}")
                ftype = (
                    ct.CFUNCTYPE(ct.c_double, ct.c_double, ct.c_double)
                    if arity == 2
                    else ct.CFUNCTYPE(ct.c_double, ct.c_double)
                )
                fns[op] = ftype(addr)
            cells[f"{rt_name}_{symver}"] = fns

    meta = {
        "host_libm_path": str(host_path),
        "host_libm_sha256": host_sha,
        "host_glibc_version": host_glibc_version(),
        "host_matches_pinned_244": host_sha == HOST_LIBM_244_SHA256,
        "sniper_libm_path": str(sniper_libm),
        "sniper_libm_sha256": STEAM_LIBM_SHA,
    }
    return cells, meta


def eval_dlvsym_scalars(fns: dict, rows: list) -> list[str]:
    out = []
    for _, name, _, _, args in rows:
        fn = fns[name]
        val = fn(args[0], args[1]) if len(args) == 2 else fn(args[0])
        out.append(f64_hex(val))
    return out


def diff_summary(rows: list, a: list[str], b: list[str]) -> dict:
    by_op: Counter = Counter()
    pairs: Counter = Counter()
    total = 0
    nan_only = True
    finite_1ulp_only = True
    for (_, op, _, _, _), ha, hb in zip(rows, a, b, strict=True):
        if ha != hb:
            total += 1
            by_op[op] += 1
            pairs[(ha, hb)] += 1
            is_nan_pair = {ha, hb} == {NAN_POS, NAN_NEG}
            if not is_nan_pair:
                nan_only = False
            ua, ub = int(ha, 16), int(hb, 16)
            fa, fb = hex_f64(ha), hex_f64(hb)
            if not (math.isfinite(fa) and math.isfinite(fb) and abs(ua - ub) == 1):
                finite_1ulp_only = False
    return {
        "total": total,
        "by_op": dict(by_op),
        "distinct_pairs": len(pairs),
        "top_pairs": [(k, v) for k, v in pairs.most_common(5)],
        "nan_sign_only": total > 0 and nan_only,
        "finite_1ulp_only": total > 0 and finite_1ulp_only,
    }


def verify_direct_2x2_metrics(metrics: dict) -> None:
    link_host = metrics["link_on_host"]
    link_sniper = metrics["link_on_sniper"]
    rt_225 = metrics["runtime_on_225"]
    rt_229 = metrics["runtime_on_229"]
    diag = metrics["diagonal_sniper229_vs_host225"]

    require(link_host["total"] == EXPECTED_LINK_SCALAR_DIFFS, f"link_on_host={link_host['total']} != {EXPECTED_LINK_SCALAR_DIFFS}")
    require(link_sniper["total"] == EXPECTED_LINK_SCALAR_DIFFS, f"link_on_sniper={link_sniper['total']} != {EXPECTED_LINK_SCALAR_DIFFS}")
    require(link_host["by_op"] == {"ln": EXPECTED_LINK_SCALAR_DIFFS} and link_host["nan_sign_only"],
            f"link_on_host not pure ln NaN-sign flip: {link_host}")
    require(link_sniper["by_op"] == {"ln": EXPECTED_LINK_SCALAR_DIFFS} and link_sniper["nan_sign_only"],
            f"link_on_sniper not pure ln NaN-sign flip: {link_sniper}")
    require(link_host["top_pairs"] == [((NAN_POS, NAN_NEG), EXPECTED_LINK_SCALAR_DIFFS)],
            f"unexpected host ln NaN sign direction: {link_host['top_pairs']}")
    require(link_sniper["top_pairs"] == [((NAN_POS, NAN_NEG), EXPECTED_LINK_SCALAR_DIFFS)],
            f"unexpected sniper ln NaN sign direction: {link_sniper['top_pairs']}")

    if metrics["host_matches_pinned_244"]:
        require(rt_225["total"] == EXPECTED_RUNTIME_SCALAR_DIFFS, f"runtime_on_225={rt_225['total']} != {EXPECTED_RUNTIME_SCALAR_DIFFS}")
        require(rt_229["total"] == EXPECTED_RUNTIME_SCALAR_DIFFS, f"runtime_on_229={rt_229['total']} != {EXPECTED_RUNTIME_SCALAR_DIFFS}")
        require(rt_225["by_op"] == EXPECTED_RUNTIME_SCALAR_BY_OP and rt_225["finite_1ulp_only"],
                f"runtime_on_225 mismatch: {rt_225}")
        require(rt_229["by_op"] == EXPECTED_RUNTIME_SCALAR_BY_OP and rt_229["finite_1ulp_only"],
                f"runtime_on_229 mismatch: {rt_229}")
        require(diag["total"] == EXPECTED_LINK_SCALAR_DIFFS + EXPECTED_RUNTIME_SCALAR_DIFFS,
                f"diagonal={diag['total']} != {EXPECTED_LINK_SCALAR_DIFFS + EXPECTED_RUNTIME_SCALAR_DIFFS}")
        for name, z in metrics["ziggurat"].items():
            require(z["link_diff_host"] == 0 and z["link_diff_sniper"] == 0, f"Ziggurat {name} showed linkage diff: {z}")
            require(z["runtime_diff_225"] == 1 and z["runtime_diff_229"] == 1, f"Ziggurat {name} missing runtime diff: {z}")
    else:
        require(rt_225["total"] == rt_229["total"], "linkage-runtime non-orthogonality detected")
        require(diag["total"] == EXPECTED_LINK_SCALAR_DIFFS + rt_225["total"], "diagonal non-orthogonal")


# ---------------------------------------------------------------------------
# 2. Loaded ELF evaluators (original Linux 2.0.60 + rebuilt player .so)
# ---------------------------------------------------------------------------

def inspect_elf_math_imports(path: Path, is_original: bool = False) -> dict:
    elf = Elf(path)
    digest = file_sha256(path)
    if is_original:
        require(digest == ORIG_LINUX_SHA256, f"original Linux SHA256 mismatch: {digest}")
    frames = dict(elf.fde_table())
    entry, abi = (0x4EB9D0, "vec") if is_original else player_entry(elf, frames)
    rel = subprocess.check_output(["readelf", "-Wr", str(path)], text=True, env=ENV)
    imports = set()
    for sym in re.findall(r"R_X86_64_(?:GLOB_DAT|JUMP_SLOT)\s+\w+\s+(\S+)", rel):
        if sym.split("@")[0] in TRACKED:
            imports.add(sym)
    return {
        "path": str(path),
        "sha256": digest,
        "entry": hex(entry),
        "abi": abi,
        "tracked_imports": sorted(imports),
    }


class LoadedEvaluator:
    def __init__(self, path: Path, is_original: bool, sniper_libm: Path | None):
        self.path = path.resolve(strict=True)
        self.is_original = is_original
        self.info = inspect_elf_math_imports(self.path, is_original=is_original)
        self.lib = ct.CDLL(str(self.path)) if sniper_libm is None else isolated_image(self.path, sniper_libm)
        p, u, d = ct.c_void_p, ct.c_size_t, ct.c_double
        if is_original:
            self.base = ct.cast(self.lib.gdext_rust_init, p).value - 0x4DC6E0
            self.alloc = ct.CFUNCTYPE(p, u, u)(self.base + 0x528060)
            self.dealloc = ct.CFUNCTYPE(None, p, u, u)(self.base + 0x528070)
            self.parse_new = ct.CFUNCTYPE(None, p, p)(self.base + 0x4ED670)
        else:
            img_path, self.base = dl_info(ct.cast(self.lib.gdext_rust_init, p).value)
            require(img_path == self.path, f"loaded wrong image: {img_path} != {self.path}")
            self.alloc = self.dealloc = self.parse_new = None
        entry = int(self.info["entry"], 16)
        self.abi = self.info["abi"]
        prefix = {"slice": (p, u, p), "vec": (p, p)}[self.abi]
        self.evaluate = ct.CFUNCTYPE(d, *prefix, d, d, d)(self.base + entry)

    def eval_tokens(self, tokens: list[tuple[int, int]], x: float, y: float = 0.0, dy: float = 0.0) -> float:
        buf = (ct.c_uint64 * (2 * len(tokens)))(*(v for pair in tokens for v in pair))
        pos = ct.c_size_t()
        if self.abi == "vec":
            vec = (ct.c_size_t * 3)(len(tokens), ct.addressof(buf), len(tokens))
            res = self.evaluate(vec, ct.byref(pos), x, y, dy)
        else:
            res = self.evaluate(buf, len(tokens), ct.byref(pos), x, y, dy)
        require(pos.value == len(tokens), f"consumed {pos.value}/{len(tokens)} tokens")
        return res

    def parse_tokens(self, text: str) -> list[tuple[int, int]]:
        require(self.is_original, "parse_tokens only supported on original binary")
        data = text.encode("utf-8")
        size = max(1, len(data))
        buf = self.alloc(size, 1)
        require(bool(buf), "original alloc failed")
        ct.memmove(buf, data, len(data))
        vec_t = ct.c_size_t * 3
        out = vec_t()
        self.parse_new(out, vec_t(size, buf, len(data)))
        cap, ptr, count = out
        try:
            raw = ct.string_at(ptr, count * 16)
            return [(tag, bits if tag == 17 else 0) for tag, bits in struct.iter_unpack("<QQ", raw)]
        finally:
            if cap:
                self.dealloc(ptr, cap * 16, 8)

    def eval_scalar_rows(self, rows: list) -> list[str]:
        out = []
        for _, _, _, tokens, args in rows:
            x = args[0]
            y = args[1] if len(args) == 2 else 0.0
            out.append(f64_hex(self.eval_tokens(tokens, x, y, 0.0)))
        return out

    def eval_expr_tokens(self, token_lists: list[list[tuple[int, int]]]) -> list[list[str]]:
        out = []
        for toks in token_lists:
            out.append([f64_hex(self.eval_tokens(toks, x, y, dy)) for (x, y, dy) in XY])
        return out


def rk4_diffeq_trace(ev: LoadedEvaluator, tokens: list[tuple[int, int]], start_x: float, start_y: float, flip: bool) -> tuple[int, str, str]:
    """Exact arc-length bisection RK4 DiffEq stepper matching GraphwarShotCalculator::calculate_function."""
    step = 0.01
    length_tol = 0.001
    budget = 20000  # int(200.0 / 0.01)
    max_bisect = 100
    pts = [(start_x, start_y)]
    x = -start_x if flip else start_x
    y = start_y
    for _ in range(budget):
        k1 = ev.eval_tokens(tokens, x, y, 0.0)
        lo = x
        hi = x + step
        advanced = False
        for _ in range(max_bisect):
            mid = (lo + hi) * 0.5
            h = mid - x
            half = x + h * 0.5
            k2 = ev.eval_tokens(tokens, half, y + k1 * h * 0.5, 0.0)
            k3 = ev.eval_tokens(tokens, half, y + k2 * h * 0.5, 0.0)
            k4 = ev.eval_tokens(tokens, x + h, y + k3 * h, 0.0)
            next_y = y + (h / 6.0) * (k1 + 2.0 * k2 + 2.0 * k3 + k4)
            dy_ = next_y - y
            chord = math.sqrt(h * h + dy_ * dy_)
            if not (length_tol > abs(chord - step)):
                if chord > step or math.isnan(chord):
                    hi = mid
                else:
                    lo = mid
                continue
            if math.isnan(mid) or math.isnan(next_y) or abs(mid) > 25.0 or abs(next_y) > 15.0:
                lx, ly = pts[-1]
                return len(pts), f64_hex(lx), f64_hex(ly)
            pts.append((-mid if flip else mid, next_y))
            x = mid
            y = next_y
            advanced = True
            break
        if not advanced:
            break
    lx, ly = pts[-1]
    return len(pts), f64_hex(lx), f64_hex(ly)


def load_diffeq_shot_specs(ref_dir: Path) -> list[dict]:
    replays_dir = ref_dir / REPLAYS_REL_DIR
    specs = []
    for fname, batch_idx in DIFFEQ_CASES:
        p = replays_dir / fname
        require(p.is_file(), f"missing replay file: {p}")
        events = list(read_replay(p))
        start, stop, _ = list(replay_windows(events))[batch_idx]
        (projection,) = (r for r in replay_projections(p) if start <= r[3][0] < stop)
        team, mode, _, points, sid, _ = projection
        require(json.loads(mode[1])["FunctionModeInfo"]["function_mode"] == "DiffEqFunction",
                f"{fname}/{batch_idx}: not DiffEqFunction")
        submission = next(
            d for _, k, d in reversed(events[:start])
            if k == "FunctionInfo" and d["owner_id"] == sid
        )
        pos = next(
            d for _, k, d in reversed(events[:start])
            if k == "PosInfo" and d["entity_id"] == sid
        )
        setup = (pos["pos_x"], pos["pos_y"])
        require(setup == tuple(events[points[0]][2][k] for k in ("start_x", "start_y")),
                f"{fname}/{batch_idx}: PosInfo/FunctionPoints start mismatch")
        flip = json.loads(team[1])["TeamInfo"]["team"] == "Team2"
        specs.append({
            "case": f"{fname}/{batch_idx}",
            "text": submission["function"],
            "start_x": setup[0],
            "start_y": setup[1],
            "flip": flip,
        })
    return specs


def load_parse_matrix_truth() -> tuple[list[list[tuple[int, int]]], list[list[str]]]:
    truth = load_truth()
    require(len(truth) == 7106, f"expected 7106 parse_matrix rows, got {len(truth)}")
    token_lists = []
    emu_evals = []
    for idx in range(len(truth)):
        row = truth[idx]
        token_lists.append([(int(tag), int(bits, 16)) for tag, bits in row["tok"]])
        emu_evals.append(list(row["ev"]))
    return token_lists, emu_evals


def extract_unique_replay_texts(ref_dir: Path) -> list[str]:
    replays_dir = ref_dir / REPLAYS_REL_DIR
    texts = set()
    for p in sorted(replays_dir.iterdir()):
        if not p.name.isdigit():
            continue
        try:
            raw = gzip.open(p, "rb").read()
        except OSError:
            raw = p.read_bytes()
        try:
            txt = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        for line in txt.splitlines():
            if '"FunctionInfo"' not in line:
                continue
            try:
                fi = json.loads(line)["event"]["FunctionInfo"]
            except (KeyError, ValueError, TypeError):
                continue
            for key in ("function", "corrected_function"):
                val = fi.get(key)
                if isinstance(val, str) and val:
                    texts.add(val)
    return sorted(texts)


def compare_expr_grids(a: list[list[str]], b: list[list[str]]) -> dict:
    diff_cases = 0
    diff_slots = 0
    nan_pos_to_neg = 0
    nan_neg_to_pos = 0
    finite_1ulp = 0
    other = 0
    for row_a, row_b in zip(a, b, strict=True):
        case_diff = False
        for ha, hb in zip(row_a, row_b, strict=True):
            if ha != hb:
                diff_slots += 1
                case_diff = True
                if ha == NAN_POS and hb == NAN_NEG:
                    nan_pos_to_neg += 1
                elif ha == NAN_NEG and hb == NAN_POS:
                    nan_neg_to_pos += 1
                else:
                    fa, fb = hex_f64(ha), hex_f64(hb)
                    if math.isfinite(fa) and math.isfinite(fb) and abs(int(ha, 16) - int(hb, 16)) == 1:
                        finite_1ulp += 1
                    else:
                        other += 1
        if case_diff:
            diff_cases += 1
    return {
        "cases": diff_cases,
        "slots": diff_slots,
        "nan_pos_to_neg": nan_pos_to_neg,
        "nan_neg_to_pos": nan_neg_to_pos,
        "finite_1ulp": finite_1ulp,
        "other": other,
    }


def check_direct(ref_dir: Path) -> dict:
    sniper_libm = ref_dir / SNIPER_REL_PATH
    orig_so = ref_dir / ORIG_REL_PATH
    rows = load_scalar_inputs()
    cells, meta = bind_dlvsym_2x2(sniper_libm)

    res = {k: eval_dlvsym_scalars(fns, rows) for k, fns in cells.items()}
    ziggurat = {}
    for label, (sym, in_hex, exp_host, exp_sniper) in ZIGGURAT_BOUNDARIES.items():
        op_key = "ln" if sym == "log" else sym
        x = hex_f64(in_hex)
        vals = {k: f64_hex(cells[k][op_key](x)) for k in cells}
        if meta["host_matches_pinned_244"]:
            require(vals["host_2.2.5"] == exp_host and vals["host_2.29"] == exp_host, f"Ziggurat {label} host mismatch: {vals}")
        require(vals["sniper_2.2.5"] == exp_sniper and vals["sniper_2.29"] == exp_sniper, f"Ziggurat {label} sniper mismatch: {vals}")
        ziggurat[label] = {
            "input": in_hex,
            "values": vals,
            "link_diff_host": int(vals["host_2.2.5"] != vals["host_2.29"]),
            "link_diff_sniper": int(vals["sniper_2.2.5"] != vals["sniper_2.29"]),
            "runtime_diff_225": int(vals["host_2.2.5"] != vals["sniper_2.2.5"]),
            "runtime_diff_229": int(vals["host_2.29"] != vals["sniper_2.29"]),
        }

    metrics = {
        **meta,
        "scalar_count": len(rows),
        "link_on_host": diff_summary(rows, res["host_2.2.5"], res["host_2.29"]),
        "link_on_sniper": diff_summary(rows, res["sniper_2.2.5"], res["sniper_2.29"]),
        "runtime_on_225": diff_summary(rows, res["host_2.2.5"], res["sniper_2.2.5"]),
        "runtime_on_229": diff_summary(rows, res["host_2.29"], res["sniper_2.29"]),
        "diagonal_sniper229_vs_host225": diff_summary(rows, res["host_2.2.5"], res["sniper_2.29"]),
        "ziggurat": ziggurat,
    }
    verify_direct_2x2_metrics(metrics)

    # Also verify live original Linux 2.0.60 libgraphwarrust.so in BOTH namespaces
    orig_host = LoadedEvaluator(orig_so, is_original=True, sniper_libm=None)
    orig_sniper = LoadedEvaluator(orig_so, is_original=True, sniper_libm=sniper_libm)
    oh_vals = orig_host.eval_scalar_rows(rows)
    os_vals = orig_sniper.eval_scalar_rows(rows)
    d_oh = diff_summary(rows, oh_vals, res["host_2.2.5"])["total"]
    d_os = diff_summary(rows, os_vals, res["sniper_2.2.5"])["total"]
    d_orig_rt = diff_summary(rows, oh_vals, os_vals)
    require(d_oh == 0, f"orig_host != dlvsym(host_2.2.5): {d_oh}")
    require(d_os == 0, f"orig_sniper != dlvsym(sniper_2.2.5): {d_os}")
    require(d_orig_rt["total"] == metrics["runtime_on_225"]["total"], "orig runtime diff != dlvsym runtime diff")
    metrics["orig_vs_dlvsym_host"] = d_oh
    metrics["orig_vs_dlvsym_sniper"] = d_os
    metrics["orig_host_vs_orig_sniper"] = d_orig_rt
    return metrics


def check_matrix(
    ref_dir: Path,
    compat_lib: Path,
    plain_lib: Path,
    plain217_lib: Path | None = None,
    compat_native: Path | None = None,
    plain_native: Path | None = None,
    skip_real_replays: bool = False,
) -> dict:
    sniper_libm = ref_dir / SNIPER_REL_PATH
    orig_so = ref_dir / ORIG_REL_PATH
    rows = load_scalar_inputs()

    orig_host = LoadedEvaluator(orig_so, True, None)
    orig_sniper = LoadedEvaluator(orig_so, True, sniper_libm)
    compat_host = LoadedEvaluator(compat_lib, False, None)
    compat_sniper = LoadedEvaluator(compat_lib, False, sniper_libm)
    plain_host = LoadedEvaluator(plain_lib, False, None)
    plain_sniper = LoadedEvaluator(plain_lib, False, sniper_libm)

    # 1) ELF symbol-version audit
    require(any(s.endswith("@GLIBC_2.2.5") for s in compat_host.info["tracked_imports"]),
            f"compat_lib missing @GLIBC_2.2.5 imports: {compat_host.info['tracked_imports']}")
    require(any(s.endswith("@GLIBC_2.29") for s in plain_host.info["tracked_imports"]),
            f"plain_lib missing @GLIBC_2.29 imports: {plain_host.info['tracked_imports']}")

    # 2) 30,106 scalars across 2x2 matrix
    sc = {
        "orig_host": orig_host.eval_scalar_rows(rows),
        "orig_sniper": orig_sniper.eval_scalar_rows(rows),
        "compat_host": compat_host.eval_scalar_rows(rows),
        "compat_sniper": compat_sniper.eval_scalar_rows(rows),
        "plain_host": plain_host.eval_scalar_rows(rows),
        "plain_sniper": plain_sniper.eval_scalar_rows(rows),
    }
    require(diff_summary(rows, sc["compat_host"], sc["orig_host"])["total"] == 0, "compat_host != orig_host (scalars)")
    require(diff_summary(rows, sc["compat_sniper"], sc["orig_sniper"])["total"] == 0, "compat_sniper != orig_sniper (scalars)")
    d_ph = diff_summary(rows, sc["orig_host"], sc["plain_host"])
    d_ps = diff_summary(rows, sc["orig_sniper"], sc["plain_sniper"])
    d_ch_cs = diff_summary(rows, sc["compat_host"], sc["compat_sniper"])
    d_ph_ps = diff_summary(rows, sc["plain_host"], sc["plain_sniper"])
    d_diag = diff_summary(rows, sc["orig_host"], sc["plain_sniper"])
    require(d_ph["total"] == EXPECTED_LINK_SCALAR_DIFFS and d_ph["nan_sign_only"], f"plain_host scalar diff mismatch: {d_ph}")
    require(d_ps["total"] == EXPECTED_LINK_SCALAR_DIFFS and d_ps["nan_sign_only"], f"plain_sniper scalar diff mismatch: {d_ps}")
    require(d_ch_cs["total"] == d_ph_ps["total"], "compat vs plain runtime diff mismatch")
    require(d_diag["total"] == EXPECTED_LINK_SCALAR_DIFFS + d_ch_cs["total"], "diagonal scalar non-orthogonal")

    plain217_report = None
    if plain217_lib is not None:
        p217_h = LoadedEvaluator(plain217_lib, False, None)
        p217_s = LoadedEvaluator(plain217_lib, False, sniper_libm)
        require(diff_summary(rows, p217_h.eval_scalar_rows(rows), sc["orig_host"])["total"] == 0, "plain217_host != orig_host")
        require(diff_summary(rows, p217_s.eval_scalar_rows(rows), sc["orig_sniper"])["total"] == 0, "plain217_sniper != orig_sniper")
        plain217_report = {"imports": p217_h.info["tracked_imports"], "host_scalar_diffs": 0, "sniper_scalar_diffs": 0}

    # 3) 7,106 x 7 = 49,742 parse_matrix evaluations + Unicorn CPU NaN-sign axis
    pm_tokens, pm_emu = load_parse_matrix_truth()
    pm_oh = orig_host.eval_expr_tokens(pm_tokens)
    pm_os = orig_sniper.eval_expr_tokens(pm_tokens)
    pm_ch = compat_host.eval_expr_tokens(pm_tokens)
    pm_cs = compat_sniper.eval_expr_tokens(pm_tokens)
    pm_ph = plain_host.eval_expr_tokens(pm_tokens)
    pm_ps = plain_sniper.eval_expr_tokens(pm_tokens)
    require(compare_expr_grids(pm_ch, pm_oh)["slots"] == 0, "compat_host != orig_host (parse_matrix)")
    require(compare_expr_grids(pm_cs, pm_os)["slots"] == 0, "compat_sniper != orig_sniper (parse_matrix)")
    pm_link_h = compare_expr_grids(pm_oh, pm_ph)
    pm_link_s = compare_expr_grids(pm_os, pm_ps)
    pm_rt = compare_expr_grids(pm_oh, pm_os)
    require(pm_link_h["slots"] == EXPECTED_LINK_PARSE_SLOTS and pm_link_h["cases"] == EXPECTED_LINK_PARSE_CASES,
            f"parse_matrix link_h mismatch: {pm_link_h}")
    require(pm_link_s == pm_link_h, f"parse_matrix link_s != link_h: {pm_link_s}")
    require(pm_link_h["finite_1ulp"] == 0 and pm_link_h["other"] == 0, f"parse_matrix link not pure NaN-sign: {pm_link_h}")
    require(pm_rt["slots"] == EXPECTED_RUNTIME_PARSE_SLOTS and pm_rt["finite_1ulp"] == EXPECTED_RUNTIME_PARSE_SLOTS,
            f"parse_matrix runtime mismatch: {pm_rt}")

    # Verify the 7 Unicorn SoftFloat NAN_SIGN_SLOTS agree across ALL native cells (0 native diffs)
    emu_diffs = []
    for ci, (row_e, row_h) in enumerate(zip(pm_emu, pm_oh, strict=True)):
        for si, (he, hh) in enumerate(zip(row_e, row_h, strict=True)):
            if he != hh:
                emu_diffs.append((ci, si))
    require(set(emu_diffs) == set(NAN_SIGN_SLOTS), f"Unicorn vs native NAN_SIGN_SLOTS mismatch: {emu_diffs}")
    for ci, si in NAN_SIGN_SLOTS:
        vals = {pm_oh[ci][si], pm_os[ci][si], pm_ch[ci][si], pm_cs[ci][si], pm_ph[ci][si], pm_ps[ci][si]}
        require(vals == {NAN_NEG}, f"native cell disagreed on Unicorn slot ({ci},{si}): {vals}")

    # 4) 16,821 x 7 real replay texts (optional skip for quick unit tests)
    real_report = None
    if not skip_real_replays:
        real_texts = extract_unique_replay_texts(ref_dir)
        real_tokens = [orig_host.parse_tokens(t) for t in real_texts]
        r_oh = orig_host.eval_expr_tokens(real_tokens)
        r_os = orig_sniper.eval_expr_tokens(real_tokens)
        r_ch = compat_host.eval_expr_tokens(real_tokens)
        r_cs = compat_sniper.eval_expr_tokens(real_tokens)
        r_ph = plain_host.eval_expr_tokens(real_tokens)
        r_ps = plain_sniper.eval_expr_tokens(real_tokens)
        require(compare_expr_grids(r_ch, r_oh)["slots"] == 0, "compat_host != orig_host (real replays)")
        require(compare_expr_grids(r_cs, r_os)["slots"] == 0, "compat_sniper != orig_sniper (real replays)")
        r_link_h = compare_expr_grids(r_oh, r_ph)
        r_link_s = compare_expr_grids(r_os, r_ps)
        r_rt = compare_expr_grids(r_oh, r_os)
        require(r_link_h["slots"] == EXPECTED_LINK_REAL_SLOTS and r_link_h["cases"] == EXPECTED_LINK_REAL_TEXTS,
                f"real replay link_h mismatch: {r_link_h}")
        require(r_link_s == r_link_h, f"real replay link_s != link_h: {r_link_s}")
        require(r_link_h["finite_1ulp"] == 0 and r_link_h["other"] == 0, f"real replay link not pure NaN-sign: {r_link_h}")
        require(r_rt["slots"] == EXPECTED_RUNTIME_REAL_SLOTS and r_rt["finite_1ulp"] == EXPECTED_RUNTIME_REAL_SLOTS,
                f"real replay runtime mismatch: {r_rt}")
        real_report = {
            "unique_texts": len(real_texts),
            "total_slots": len(real_texts) * len(XY),
            "compat_vs_orig_host": 0,
            "compat_vs_orig_sniper": 0,
            "link_diff": r_link_h,
            "runtime_diff": r_rt,
        }

    # 5) 5 DiffEq RK4 trajectory boundary shots
    diffeq_specs = load_diffeq_shot_specs(ref_dir)
    diffeq_rows = []
    for spec in diffeq_specs:
        toks = orig_host.parse_tokens(spec["text"])
        tr_oh = rk4_diffeq_trace(orig_host, toks, spec["start_x"], spec["start_y"], spec["flip"])
        tr_os = rk4_diffeq_trace(orig_sniper, toks, spec["start_x"], spec["start_y"], spec["flip"])
        tr_ch = rk4_diffeq_trace(compat_host, toks, spec["start_x"], spec["start_y"], spec["flip"])
        tr_cs = rk4_diffeq_trace(compat_sniper, toks, spec["start_x"], spec["start_y"], spec["flip"])
        tr_ph = rk4_diffeq_trace(plain_host, toks, spec["start_x"], spec["start_y"], spec["flip"])
        tr_ps = rk4_diffeq_trace(plain_sniper, toks, spec["start_x"], spec["start_y"], spec["flip"])
        require(tr_ch == tr_oh and tr_ph == tr_oh, f"DiffEq {spec['case']} host mismatch: {tr_oh} vs {tr_ch}/{tr_ph}")
        require(tr_cs == tr_os and tr_ps == tr_os, f"DiffEq {spec['case']} sniper mismatch: {tr_os} vs {tr_cs}/{tr_ps}")
        require(tr_oh != tr_os, f"DiffEq {spec['case']} expected runtime divergence host vs sniper")
        diffeq_rows.append({
            "case": spec["case"],
            "host_trace": tr_oh,
            "sniper_trace": tr_os,
            "same_runtime_link_diff": False,
            "runtime_diverged": True,
        })

    # 6) Native host-linker fmodf@GLIBC_2.38 loader boundary (optional)
    native_loader = None
    if compat_native is not None and plain_native is not None:
        cn_info = inspect_elf_math_imports(compat_native.resolve(strict=True), is_original=False)
        pn_info = inspect_elf_math_imports(plain_native.resolve(strict=True), is_original=False)
        require("fmodf@GLIBC_2.38" in cn_info["tracked_imports"],
                f"compat_native expected fmodf@GLIBC_2.38 import: {cn_info['tracked_imports']}")
        require(not any(s.startswith("fmodf") for s in pn_info["tracked_imports"]),
                f"plain_native unexpectedly imported fmodf dynamically: {pn_info['tracked_imports']}")
        cn_sniper_err = None
        try:
            LoadedEvaluator(compat_native, False, sniper_libm)
        except RuntimeError as exc:
            cn_sniper_err = str(exc)
        require(cn_sniper_err is not None and "GLIBC_2.38" in cn_sniper_err,
                f"expected compat_native sniper load failure on GLIBC_2.38, got: {cn_sniper_err}")
        pn_sniper = LoadedEvaluator(plain_native, False, sniper_libm)
        pn_s_diffs = diff_summary(rows, sc["orig_sniper"], pn_sniper.eval_scalar_rows(rows))["total"]
        require(pn_s_diffs == EXPECTED_LINK_SCALAR_DIFFS, f"plain_native sniper scalar diffs={pn_s_diffs}")
        native_loader = {
            "compat_native_imports": cn_info["tracked_imports"],
            "compat_native_sniper_error": cn_sniper_err,
            "plain_native_imports": pn_info["tracked_imports"],
            "plain_native_sniper_loaded": True,
            "plain_native_sniper_scalar_diffs": pn_s_diffs,
        }

    return {
        "compat_imports": compat_host.info["tracked_imports"],
        "plain_imports": plain_host.info["tracked_imports"],
        "scalars": {
            "compat_vs_orig_host": 0,
            "compat_vs_orig_sniper": 0,
            "plain_vs_orig_host": d_ph,
            "plain_vs_orig_sniper": d_ps,
            "compat_host_vs_sniper": d_ch_cs,
            "plain_host_vs_sniper": d_ph_ps,
            "diagonal_plain_sniper_vs_orig_host": d_diag,
        },
        "plain217": plain217_report,
        "parse_matrix": {
            "total_slots": len(pm_tokens) * len(XY),
            "compat_vs_orig_host": 0,
            "compat_vs_orig_sniper": 0,
            "link_diff": pm_link_h,
            "runtime_diff": pm_rt,
            "unicorn_nan_sign_slots_all_native_agree": len(NAN_SIGN_SLOTS),
        },
        "real_replays": real_report,
        "diffeq_boundary_shots": diffeq_rows,
        "native_loader_boundary": native_loader,
    }


# ---------------------------------------------------------------------------
# 3. Negative tamper controls
# ---------------------------------------------------------------------------

def expect_rejected(label: str, expected_substr: str, fn, *args) -> None:
    try:
        fn(*args)
    except ValueError as exc:
        msg = str(exc)
        require(expected_substr in msg, f"negative control {label!r} failed for wrong reason: {msg!r} (wanted {expected_substr!r})")
        print(f"  [neg-ok] {label}: rejected ({msg})")
        return
    raise ValueError(f"negative control {label!r} unexpectedly passed")


def run_negative_controls(metrics: dict) -> None:
    # 1) Claiming 0 linkage diffs on host (erasing the 1,432 ln(-x) NaN-sign flips)
    m1 = copy.deepcopy(metrics)
    m1["link_on_host"]["total"] = 0
    expect_rejected("claim_zero_link_diffs", "link_on_host=0", verify_direct_2x2_metrics, m1)

    # 2) Claiming 0 runtime diffs on pinned glibc 2.44 vs sniper 2.31
    m2 = copy.deepcopy(metrics)
    m2["host_matches_pinned_244"] = True
    m2["runtime_on_225"]["total"] = 0
    expect_rejected("claim_zero_runtime_diffs", "runtime_on_225=0", verify_direct_2x2_metrics, m2)

    # 3) Reversing ln NaN sign direction (claiming fff8 -> 7ff8 instead of 7ff8 -> fff8)
    m3 = copy.deepcopy(metrics)
    m3["link_on_host"]["top_pairs"] = [((NAN_NEG, NAN_POS), EXPECTED_LINK_SCALAR_DIFFS)]
    expect_rejected("flip_ln_nan_sign_direction", "unexpected host ln NaN sign direction", verify_direct_2x2_metrics, m3)

    # 4) Breaking linkage-runtime orthogonality on the diagonal
    m4 = copy.deepcopy(metrics)
    m4["host_matches_pinned_244"] = True
    m4["diagonal_sniper229_vs_host225"]["total"] = EXPECTED_LINK_SCALAR_DIFFS
    expect_rejected("break_diagonal_orthogonality", "diagonal=1432", verify_direct_2x2_metrics, m4)

    # 5) Claiming Ziggurat boundary differs by linkage instead of runtime
    m5 = copy.deepcopy(metrics)
    m5["host_matches_pinned_244"] = True
    m5["ziggurat"]["tail_log"]["link_diff_host"] = 1
    expect_rejected("claim_ziggurat_linkage_diff", "Ziggurat tail_log showed linkage diff", verify_direct_2x2_metrics, m5)

    # 6) Swapping sniper libm with host libm fails SHA-256 pin
    expect_rejected("wrong_sniper_libm_sha", "sniper libm SHA256 mismatch", bind_dlvsym_2x2, Path(metrics["host_libm_path"]))


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--ref-dir", type=Path, default=None, help="Path to .reference directory")
    ap.add_argument("--check-direct", action="store_true", help="Run direct dlvsym 2x2 + Ziggurat + live original Linux check")
    ap.add_argument("--check-matrix", action="store_true", help="Run rebuilt .so 2x2 matrix across scalars, parse_matrix, real replays, DiffEq")
    ap.add_argument("--compat-lib", type=Path, default=None, help="Rebuilt player .so linked with compat/math (@GLIBC_2.2.5)")
    ap.add_argument("--plain-lib", type=Path, default=None, help="Rebuilt player .so linked with plain f64 (@@GLIBC_2.29)")
    ap.add_argument("--plain217-lib", type=Path, default=None, help="Optional rebuilt plain f64 player .so targeting glibc 2.17")
    ap.add_argument("--compat-native", type=Path, default=None, help="Optional host-linker compat .so (tests fmodf@GLIBC_2.38)")
    ap.add_argument("--plain-native", type=Path, default=None, help="Optional host-linker plain .so (tests static compiler_builtins fmodf)")
    ap.add_argument("--skip-real-replays", action="store_true", help="Skip 16,821x7 real replay scan in --check-matrix")
    ap.add_argument("--negative", action="store_true", help="Run tamper/classification negative controls")
    ap.add_argument("--json", type=Path, default=None, help="Optional JSON report output path")
    args = ap.parse_args()

    if not (args.check_direct or args.check_matrix or args.negative):
        ap.error("specify at least one of --check-direct, --check-matrix, --negative")

    ref_dir = resolve_ref_dir(args.ref_dir)
    report: dict = {}

    direct_metrics = None
    if args.check_direct or args.negative:
        direct_metrics = check_direct(ref_dir)
        report["direct"] = direct_metrics
        if args.check_direct:
            print(
                f"PASS --check-direct (30,106 scalars: link={direct_metrics['link_on_host']['total']} ln NaN-sign, "
                f"runtime={direct_metrics['runtime_on_225']['total']} finite 1-ULP, "
                f"diag={direct_metrics['diagonal_sniper229_vs_host225']['total']}; "
                f"orig_host=0, orig_sniper=0; Ziggurat 0 link / 2 runtime)"
            )

    if args.negative:
        run_negative_controls(direct_metrics)
        print("PASS --negative (6 tamper controls rejected)")

    if args.check_matrix:
        if args.compat_lib is None or args.plain_lib is None:
            ap.error("--check-matrix requires --compat-lib and --plain-lib")
        mat = check_matrix(
            ref_dir,
            args.compat_lib,
            args.plain_lib,
            plain217_lib=args.plain217_lib,
            compat_native=args.compat_native,
            plain_native=args.plain_native,
            skip_real_replays=args.skip_real_replays,
        )
        report["matrix"] = mat
        rr = mat["real_replays"]
        rr_str = f"real={rr['total_slots']} (link={rr['link_diff']['slots']}, rt={rr['runtime_diff']['slots']})" if rr else "real=skipped"
        nl = mat["native_loader_boundary"]
        nl_str = f", native_fmodf238_blocked={bool(nl['compat_native_sniper_error'])}/plain_loaded={nl['plain_native_sniper_loaded']}" if nl else ""
        print(
            f"PASS --check-matrix (scalars=30106, parse_matrix={mat['parse_matrix']['total_slots']} "
            f"[link={mat['parse_matrix']['link_diff']['slots']}, rt={mat['parse_matrix']['runtime_diff']['slots']}, "
            f"unicorn_nan_slots=7/7 native-agree], {rr_str}, diffeq=5/5 runtime-only{nl_str})"
        )

    if args.json is not None:
        args.json.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
