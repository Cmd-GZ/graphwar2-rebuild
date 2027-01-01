#!/usr/bin/env python3
"""Independent audit tool for C-36 (Windows math CRT/history) and C-12 (Unicorn NaN).

Run the expression comparison with assertions enabled in the imported parser.
Subcommands / modes:
  --check-history        Audit desktop 2.0.45-2.0.60 rustc/PE/Location transition (C-36c).
  --check-iat            Audit PE IAT diffs and direct _errno/math references across DLLs (C-36a/b).
  --check-unicorn-nan    Compare both complete Linux expressions, 14 argument slots,
                         and their two SSE2 multiplies in Unicorn and on the host (C-12).
  --check-wine-openh264  Run live openh264 H.264 encode parity across Windows video DLLs
                         under Wine (or native Windows) with a 1-pixel negative control (C-36b).
  --self-test            Run positive and negative tamper controls for the audit checks.
"""

from __future__ import annotations

import argparse
import bisect
import ctypes as C
import hashlib
import json
import mmap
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


def require(cond: bool, msg: str) -> None:
    if not cond:
        raise ValueError(msg)


# ---------------------------------------------------------------------------
# 1. C-36c: Historical 2.0.45-2.0.60 transition (w45..w60, l45..l60, m45..m60)
# ---------------------------------------------------------------------------

EXPECTED_WIN_MATH_IMPORTS = (
    "__setusermatherr",
    "_errno",
    "atan",
    "cos",
    "exp",
    "log",
    "log10",
    "pow",
    "sin",
    "tan",
)
EXPECTED_BASE_LOCATIONS = (
    (52, 43),
    (53, 43),
    (75, 10),
    (184, 24),
    (285, 28),
    (452, 44),
    (454, 44),
)
EXPECTED_NEW_LOCATIONS_53 = (
    (458, 41),
    (461, 49),
    (463, 49),
    (466, 45),
    (470, 41),
    (473, 49),
    (475, 49),
    (478, 45),
)


def extract_pe_math_locations(pe_obj) -> list[tuple[int, int]]:
    data = pe_obj.data
    found: set[tuple[int, int]] = set()
    for pat in (b"src\\math_function.rs", b"src/math_function.rs"):
        pos = 0
        while True:
            pos = data.find(pat, pos)
            if pos < 0:
                break
            for sec in pe_obj.sections:
                raw, rsize = sec["rawptr"], sec["rawsize"]
                if raw <= pos < raw + rsize:
                    str_va = pe_obj.image_base + sec["vaddr"] + (pos - raw)
                    needle = struct.pack("<QQ", str_va, len(pat))
                    p2 = 0
                    while True:
                        p2 = data.find(needle, p2)
                        if p2 < 0:
                            break
                        line, col = struct.unpack_from("<II", data, p2 + 16)
                        found.add((line, col))
                        p2 += 8
            pos += len(pat)
    return sorted(found)


def verify_history_record(
    build: str,
    rustc_commits: list[str],
    linker_ver: tuple[int, int] | None,
    math_imports: list[str] | None,
    locations: list[tuple[int, int]] | None,
    sizes: dict[str, int] | None,
) -> None:
    if build in ("w45", "w47", "w48", "w50", "w53a", "w53b", "w54", "w56", "w57", "w60"):
        early = build in ("w45", "w47", "w48", "w50")
        compiler = ("129f3b9964af4d4a709d1383930ade12dfe7c081" if early
                    else "ac68faa20c58cbccd01ee7208bf3b6e93a7d7f96")
        require(rustc_commits == ["rustc/" + compiler], f"{build}: unexpected rustc {rustc_commits}")
        require(linker_ver == (2, 41), f"{build}: unexpected PE linker version {linker_ver}")
        require(tuple(math_imports or ()) == EXPECTED_WIN_MATH_IMPORTS, f"{build}: unexpected imports {math_imports}")
        expected_sites = EXPECTED_BASE_LOCATIONS + (() if early else EXPECTED_NEW_LOCATIONS_53)
        require(tuple(locations or ()) == expected_sites, f"{build}: unexpected math_function.rs locations {locations}")
        lengths = (340, 255, 1439) if early else (288, 683, 1429)
        require(sizes == dict(zip(MATH_METHODS, lengths, strict=True)), f"{build}: unexpected function sizes {sizes}")
    elif build == "l45":
        require(rustc_commits == ["rustc/129f3b9964af4d4a709d1383930ade12dfe7c081"], f"{build}: {rustc_commits}")
    elif build in ("l46", "l47", "l48", "l50"):
        require(rustc_commits == ["rustc/051478957371ee0084a7c0913941d2a8c4757bb9"], f"{build}: {rustc_commits}")
    elif build in ("l53a", "l53b", "l54", "l56", "l57", "l60"):
        require(rustc_commits == ["rustc/ac68faa20c58cbccd01ee7208bf3b6e93a7d7f96"], f"{build}: {rustc_commits}")
    elif build in ("m45", "m47", "m48", "m50"):
        require(rustc_commits == ["rustc/129f3b9964af4d4a709d1383930ade12dfe7c081"], f"{build}: {rustc_commits}")
    elif build in ("m53a", "m53b", "m54"):
        require(rustc_commits == ["rustc/8bab26f4f68e0e26f0bb7960be334d5b520ea452"], f"{build}: {rustc_commits}")
    elif build in ("m56", "m57", "m60"):
        require(rustc_commits == ["rustc/88d9e12ae178fab0fb5cc050a94da85685d449ea"], f"{build}: {rustc_commits}")
    else:
        raise ValueError(f"unknown build {build}")


MATH_METHODS = ("evaluate_token", "evaluate_recursive", "simplify_recursive")


def check_history(ref_dir: Path) -> None:
    from desktop_history import RUST, release_path, releases
    import windows_pe_check as pe

    hist_dir = ref_dir / "steam/history"
    table = (REPO_ROOT / "re/fixtures/desktop_token_history.tsv").read_bytes()
    require(hashlib.sha256(table).hexdigest() == "a5f5d033e1f089f1ae9e85e5bf1b19174fde2cc2dbfd29934dca8ca0568b93bc",
            "unexpected desktop token history")
    tok_rows = {row[0]: row for line in table.decode("ascii").splitlines()[1:]
                if (row := line.split("\t"))[0].startswith("w")}
    rows = releases()
    require(len(rows) == 31 and len(tok_rows) == 10, "unexpected release count")
    imports = {}
    for build, row in rows.items():
        bin_path = release_path(row, RUST, hist_dir)
        p = pe.PE(bin_path) if row["os"] == "windows" else None
        data = p.data if p else bin_path.read_bytes()
        require(hashlib.sha256(data).hexdigest() == row["rust_sha256"], f"{build}: Rust library digest")
        commits = sorted({m.decode("ascii") for m in re.findall(rb"rustc/[0-9a-f]{40}", data)})
        if p is None:
            verify_history_record(build, commits, None, None, None, None)
            continue
        pe_off = struct.unpack_from("<I", data, 0x3C)[0]
        linker_ver = struct.unpack_from("<BB", data, pe_off + 26)
        ms_set = {fn for mod, fn, _ in p.imports() if mod.lower() == "msvcrt.dll"}
        imports[build] = ms_set
        selected = sorted(ms_set.intersection(EXPECTED_WIN_MATH_IMPORTS))
        # The PE exception directory gives the actual populated .pdata extent.
        records = p.read(*p.data_dirs[3])
        extent = {start: end - start for start, end, _ in struct.iter_unpack("<III", records)}
        sizes = {}
        for method, va in zip(MATH_METHODS, tok_rows[build][2:5], strict=True):
            rva = int(va, 16) - p.image_base
            require(rva in extent, f"{build}: missing .pdata entry for {method} {rva:#x}")
            sizes[method] = extent[rva]
        verify_history_record(build, commits, linker_ver, selected, extract_pe_math_locations(p), sizes)
    require(imports.keys() == tok_rows.keys() and len(imports["w45"]) == 57, "Windows import coverage")
    for tag, names in imports.items():
        expected = imports["w45"] | ({"_exit"} if tag == "w60" else set())
        require(names == expected, f"{tag}: MSVCRT import set")
    print("HISTORY PASS: 31 Rust library SHA-256 and compiler path markers, 10 Windows PE linker fields 2.41,"
          " 10 selected MSVCRT names, 7 shared locations and .pdata 340/255/1439 -> 288/683/1429")


# ---------------------------------------------------------------------------
# 2. C-36a/b: PE IAT & candidate direct _errno / math references
# ---------------------------------------------------------------------------

EXPECTED_MIN12_MSVCRT = frozenset({"__setusermatherr", "_errno", "log10", "tan"})
EXPECTED_ERRNO_CALLERS = frozenset({"__powi", "cos", "exp", "ldexp", "log", "pow", "sin"})


def collect_pe_iat(dll_path: Path) -> dict[str, set[str]]:
    import windows_pe_check as pe

    p = pe.PE(dll_path)
    by_dll: dict[str, set[str]] = {}
    for dll, fn, _ in p.imports():
        by_dll.setdefault(dll.lower(), set()).add(fn)
    return by_dll


def collect_import_callers(dll_path: Path, dll_filter: set[str]) -> dict[tuple[str, str], set[str]]:
    import win_names
    import windows_pe_check as pe

    p = pe.PE(dll_path)
    coff = win_names.PE(dll_path)
    funcs = sorted(coff.pdata_funcs())
    starts = [s for s, _ in funcs]
    sym_by_rva: dict[int, str] = {}
    for name, off, sec, *_ in coff.symbols():
        if sec > 0:
            sym_by_rva[coff.sec_by_idx(sec)["vaddr"] + off] = name

    def find_func(rva: int) -> str:
        i = bisect.bisect_right(starts, rva) - 1
        if i >= 0 and funcs[i][0] <= rva < funcs[i][1]:
            s = funcs[i][0]
            return sym_by_rva.get(s, f"sub_{s:x}")
        return "<unknown>"

    target_slots: dict[int, tuple[str, str]] = {}
    for dll, fn, rva in p.imports():
        dl = dll.lower()
        if dl in dll_filter:
            target_slots[rva] = (dl, fn)

    text = next(s for s in p.sections if s["name"] == ".text")
    code = p.read(text["vaddr"], text["vsize"])
    base = text["vaddr"]
    thunk_map: dict[int, tuple[str, str]] = {}
    callers: dict[tuple[str, str], set[str]] = {v: set() for v in target_slots.values()}

    # Matching byte sequences can fall inside a different instruction. These
    # candidates exclude register-indirect routes and cannot prove non-use.
    for i in range(len(code) - 6 + 1):
        if code[i] == 0xFF and code[i + 1] in (0x15, 0x25):
            disp = struct.unpack_from("<i", code, i + 2)[0]
            tgt = base + i + 6 + disp
            if tgt in target_slots:
                if code[i + 1] == 0x25:
                    thunk_map[base + i] = target_slots[tgt]
                else:
                    callers[target_slots[tgt]].add(find_func(base + i))

    for i in range(len(code) - 5 + 1):
        if code[i] in (0xE8, 0xE9):
            disp = struct.unpack_from("<i", code, i + 1)[0]
            tgt = base + i + 5 + disp
            if tgt in thunk_map:
                callers[thunk_map[tgt]].add(find_func(base + i))

    return callers


def verify_min12_iat_and_callers(
    label: str,
    adapter_iat: dict[str, set[str]],
    min12_iat: dict[str, set[str]],
    callers: dict[tuple[str, str], set[str]],
    *,
    video: bool,
) -> None:
    a_flat = {(d, f) for d, fns in adapter_iat.items() for f in fns}
    m_flat = {(d, f) for d, fns in min12_iat.items() for f in fns}
    added = m_flat - a_flat
    removed = a_flat - m_flat

    expected_added = {("msvcrt.dll", fn) for fn in EXPECTED_MIN12_MSVCRT}
    expected_removed = {
        ("api-ms-win-crt-math-l1-1-0.dll", "exp"),
        ("api-ms-win-crt-math-l1-1-0.dll", "log"),
        ("api-ms-win-crt-math-l1-1-0.dll", "tan"),
        ("api-ms-win-crt-math-l1-1-0.dll", "trunc"),
        ("kernel32.dll", "LoadLibraryExA"),
    }
    if video:
        expected_removed.add(("api-ms-win-crt-math-l1-1-0.dll", "log10"))

    require(added == expected_added, f"{label}: unexpected added IAT imports {sorted(added)}")
    require(removed == expected_removed, f"{label}: unexpected removed IAT imports {sorted(removed)}")
    require(
        min12_iat.get("msvcrt.dll") == set(EXPECTED_MIN12_MSVCRT),
        f"{label}: unexpected msvcrt.dll set {sorted(min12_iat.get('msvcrt.dll', set()))}",
    )
    require(
        "_errno" not in min12_iat.get("api-ms-win-crt-runtime-l1-1-0.dll", set()),
        f"{label}: unexpected UCRT _errno import",
    )
    require(
        "__setusermatherr" not in min12_iat.get("api-ms-win-crt-math-l1-1-0.dll", set()),
        f"{label}: unexpected UCRT __setusermatherr import",
    )

    errno_callers = callers.get(("msvcrt.dll", "_errno"), set())
    require(
        errno_callers == set(EXPECTED_ERRNO_CALLERS),
        f"{label}: unexpected msvcrt::_errno callers {sorted(errno_callers)}",
    )
    log10_callers = callers.get(("msvcrt.dll", "log10"), set())
    tan_callers = callers.get(("msvcrt.dll", "tan"), set())
    require(
        any("math_function" in c for c in log10_callers),
        f"{label}: math_function missing from msvcrt::log10 callers {sorted(log10_callers)}",
    )
    require(
        any("math_function" in c for c in tan_callers),
        f"{label}: math_function missing from msvcrt::tan callers {sorted(tan_callers)}",
    )
    if video:
        require(
            any("ParamValidation" in c for c in log10_callers)
            and any("DetermineTemporalSetting" in c for c in log10_callers),
            f"{label}: expected openh264 log10 callers in {sorted(log10_callers)}",
        )


def require_distinct_images(paths: list[Path]) -> None:
    from windows_pe_check import ORIGINAL_SHA256

    hashes = [hashlib.sha256(path.read_bytes()).hexdigest() for path in paths]
    require(hashes[0] == ORIGINAL_SHA256, "first DLL must be the registered Windows 2.0.60 original")
    require(len(set(hashes)) == len(paths), "duplicate comparison image")
    for path, digest in zip(paths, hashes, strict=True):
        print(f"PE image {path.name} sha256={digest}")


def check_iat(
    original: Path,
    adapter_normal: Path,
    adapter_video: Path,
    min12_normal: Path,
    min12_video: Path,
) -> None:
    require_distinct_images([original, adapter_normal, adapter_video, min12_normal, min12_video])
    orig_iat = collect_pe_iat(original)
    require(
        set(EXPECTED_MIN12_MSVCRT) <= orig_iat.get("msvcrt.dll", set()),
        "original 2.0.60 DLL missing expected MSVCRT imports",
    )
    for label, ad_p, m12_p, video in (
        ("min12-normal", adapter_normal, min12_normal, False),
        ("min12-video", adapter_video, min12_video, True),
    ):
        ad_iat = collect_pe_iat(ad_p)
        m12_iat = collect_pe_iat(m12_p)
        callers = collect_import_callers(m12_p, {"msvcrt.dll", "api-ms-win-crt-math-l1-1-0.dll"})
        verify_min12_iat_and_callers(label, ad_iat, m12_iat, callers, video=video)
        ucrt_math = sorted(m12_iat.get("api-ms-win-crt-math-l1-1-0.dll", set()))
        print(
            f"IAT PASS {label}: msvcrt={sorted(m12_iat['msvcrt.dll'])} "
            f"_errno_direct_candidates={len(callers[('msvcrt.dll', '_errno')])} "
            f"ucrt_math={len(ucrt_math)} ({','.join(ucrt_math)})"
        )


# ---------------------------------------------------------------------------
# 3. C-12: Linux Unicorn 7 NaN-sign differences
# ---------------------------------------------------------------------------

def _uc_sse(code_bytes: bytes, x0: int, x1: int) -> int:
    from unicorn import UC_ARCH_X86, UC_MODE_64, Uc, x86_const as x86

    mu = Uc(UC_ARCH_X86, UC_MODE_64)
    mu.mem_map(0x100000, 0x1000)
    mu.mem_write(0x100000, code_bytes)
    mu.reg_write(x86.UC_X86_REG_XMM0, x0)
    mu.reg_write(x86.UC_X86_REG_XMM1, x1)
    mu.emu_start(0x100000, 0x100000 + len(code_bytes))
    return mu.reg_read(x86.UC_X86_REG_XMM0) & ((1 << 64) - 1)


def _cpu_sse(code_bytes: bytes, x0: int, x1: int) -> int:
    buf = mmap.mmap(-1, 4096, prot=mmap.PROT_READ | mmap.PROT_WRITE | mmap.PROT_EXEC)
    try:
        buf.write(code_bytes + b"\xc3")
        addr = C.addressof(C.c_char.from_buffer(buf))
        fn = C.CFUNCTYPE(C.c_double, C.c_double, C.c_double)(addr)
        a = struct.unpack("<d", struct.pack("<Q", x0))[0]
        b = struct.unpack("<d", struct.pack("<Q", x1))[0]
        res = fn(a, b)
        return struct.unpack("<Q", struct.pack("<d", res))[0]
    finally:
        buf.close()


def check_unicorn_nan(ref_dir: Path) -> None:
    import platform

    require(platform.system() == "Linux" and platform.machine() == "x86_64", "requires Linux x86-64")
    from linux_oracle import LinuxOracle, REF_DIR, SHA256
    from math_function_native import Math
    import parse_matrix as pm
    from replay_clock_disasm import Elf
    import unicorn
    from unicorn.x86_const import UC_X86_REG_XMM0, UC_X86_REG_XMM3, UC_X86_REG_XMM5

    orig_so = ref_dir / "upstream/libgraphwarrust.so"
    require(REF_DIR.samefile(ref_dir), "Linux oracle reference directory differs")
    require(hashlib.sha256(orig_so.read_bytes()).hexdigest() == SHA256, "unexpected Linux image")

    # 1. Verify direct SSE2 instruction behavior: native x86_64 CPU vs Unicorn SoftFloat.
    qnan_pos = 0x7FF8000000000000
    qnan_neg = 0xFFF8000000000000
    qnan_neg_p1 = 0xFFF8000000000001
    qnan_pos_p2 = 0x7FF8000000000002
    mulsd = b"\xf2\x0f\x59\xc1"  # mulsd xmm0, xmm1
    divsd = b"\xf2\x0f\x5e\xc1"  # divsd xmm0, xmm1

    # divsd(0.0, 0.0) matches on both (QNaN indefinite 0xfff8...).
    require(_cpu_sse(divsd, 0, 0) == qnan_neg, "native divsd(0,0) unexpected")
    require(_uc_sse(divsd, 0, 0) == qnan_neg, "unicorn divsd(0,0) unexpected")

    # On the sampled CPU the first operand survives. Unicorn 2.1.4 returns +qNaN.
    cpu_neg_pos = _cpu_sse(mulsd, qnan_neg, qnan_pos)
    uc_neg_pos = _uc_sse(mulsd, qnan_neg, qnan_pos)
    require(cpu_neg_pos == qnan_neg, f"native mulsd(-qNaN,+qNaN)={cpu_neg_pos:#x}")
    require(uc_neg_pos == qnan_pos, f"unicorn mulsd(-qNaN,+qNaN)={uc_neg_pos:#x}")

    # Negative/symmetry control: swapped order (+qNaN, -qNaN) returns +qNaN on both.
    require(_cpu_sse(mulsd, qnan_pos, qnan_neg) == qnan_pos, "native mulsd(+qNaN,-qNaN) unexpected")
    require(_uc_sse(mulsd, qnan_pos, qnan_neg) == qnan_pos, "unicorn mulsd(+qNaN,-qNaN) unexpected")

    # Both orders distinguish these payloads from a fixed source-register choice.
    require(_cpu_sse(mulsd, qnan_neg_p1, qnan_pos_p2) == qnan_neg_p1, "native payload rule failed")
    require(_uc_sse(mulsd, qnan_neg_p1, qnan_pos_p2) == qnan_pos_p2, "unicorn payload rule unexpected")

    require(_cpu_sse(mulsd, qnan_pos_p2, qnan_neg_p1) == qnan_pos_p2, "reversed CPU payload")
    require(_uc_sse(mulsd, qnan_pos_p2, qnan_neg_p1) == qnan_pos_p2, "reversed Unicorn payload")

    elf = Elf(orig_so)
    sites = [(i.address, i.op_str) for i in elf.dis(0x4EB9D0, 0x210) if i.mnemonic == "mulsd"]
    require(sites == [(0x4EBB70, "xmm5, xmm3")], f"unexpected mulsd in 0x4eb9d0: {sites}")
    native = Math(image=orig_so)
    vm = LinuxOracle()
    vm.bind_function_math()
    # Each expression reaches this instruction twice. Only one visit per
    # divergent slot has two quiet NaNs with the observed operand order.
    mask = (1 << 64) - 1
    visits = []

    def before(uc, _pc):
        visits.append([uc.reg_read(UC_X86_REG_XMM5) & mask, uc.reg_read(UC_X86_REG_XMM3) & mask])

    def after(uc, _pc):
        if visits and len(visits[-1]) == 2:
            value = uc.reg_read(UC_X86_REG_XMM5)
            visits[-1].append(value & mask)
            if replay_cpu_product and visits[-1][:2] == [qnan_neg, qnan_pos]:
                uc.reg_write(UC_X86_REG_XMM5, (value & ~mask) | cpu_neg_pos)

    vm.trace(0x4EBB70, before)
    vm.trace(0x4EBB74, after)
    fixtures = REPO_ROOT / "re/fixtures"
    cases, truth = {}, {}
    for line in (fixtures / "parse_matrix.jsonl").read_text(encoding="utf-8").splitlines():
        obj = json.loads(line)
        cid = obj["id"]
        if cid in (2517, 4372):
            require(cid not in cases, f"duplicate matrix id {cid}")
            cases[cid] = obj["text"]
    for line in (fixtures / "parse_matrix_truth.tsv").read_text(encoding="utf-8").splitlines():
        parts = line.split("\t")
        if parts[0] in ("2517", "4372"):
            cid = int(parts[0])
            require(cid not in truth and len(parts) == 4, f"duplicate or malformed truth {cid}")
            truth[cid] = pm.dec_tokens(parts[2]), parts[3].split(",")
    require(cases.keys() == truth.keys() == {2517, 4372}, "missing NaN cases")
    actual = {}
    for cid, text in cases.items():
        expected_tokens, expected_bits = truth[cid]
        tokens, native_bits = native.parse_eval(text)
        require(len(pm.XY) == len(expected_bits) == len(native_bits) == 7, f"slot count {cid}")
        require(list(map(tuple, tokens)) == expected_tokens, f"native tokens {cid}")

        raw = text.encode()
        buf, src, dst, cursor = (vm.alloc(n) for n in (len(raw), 24, 24, 8))
        vm.wr(buf, raw)
        vm.wr(src, struct.pack("<QQQ", len(raw), buf, len(raw)))
        vm.invoke(0x4ED670, dst, src)
        cap, ptr, count = struct.unpack("<QQQ", vm.rd(dst, 24))
        require(count <= cap and count == len(tokens), f"Unicorn token count {cid}")
        blob = vm.rd(ptr, count * 16)
        parsed = [(tag, f"{bits if tag == 17 else 0:016x}") for tag, bits in struct.iter_unpack("<QQ", blob)]
        require(parsed == expected_tokens, f"Unicorn tokens {cid}")
        storage = C.create_string_buffer(blob)
        vec = (C.c_size_t * 3)(count, C.addressof(storage), count)

        for slot, xyz in enumerate(pm.XY):
            key = cid, slot
            for replay_cpu_product in (False, True):
                visits.clear()
                vm.wq(cursor, 0)
                vm.invoke(0x4EB9D0, dst, cursor, xmm=xyz)
                result = vm.uc.reg_read(UC_X86_REG_XMM0) & mask
                expected = (native_bits if replay_cpu_product else expected_bits)[slot]
                require(vm.rq(cursor) == count and f"{result:016x}" == expected, f"result {key}")
                require(len(visits) == 2 and all(len(v) == 3 for v in visits), f"visits {key}")
                if replay_cpu_product:
                    continue
                hits = [i for i, v in enumerate(visits) if v == [qnan_neg, qnan_pos, uc_neg_pos]]
                if native_bits[slot] == expected:
                    require(not hits, f"control visit {key}")
                    continue
                require(len(hits) == 1 and result == uc_neg_pos and int(native_bits[slot], 16) == cpu_neg_pos,
                        f"unexpected NaN difference {key} {visits}")
                actual[key] = hits[0]
                # Evaluate each operand through the native recursive entry,
                # keeping the full token vector for missing-operand defaults.
                pos = C.c_size_t(1 if cid == 2517 else 2)
                left = native.evaluate(vec, C.byref(pos), *xyz)
                right = native.evaluate(vec, C.byref(pos), *xyz)
                require(pos.value == count and struct.pack("<dd", left, right) == struct.pack("<QQ", qnan_neg, qnan_pos),
                        f"native subexpressions {key}")
    require(actual == {(2517, 6): 1, **{(4372, k): 0 for k in range(6)}}, f"unexpected visits {actual}")
    print(f"UNICORN_NAN PASS: Unicorn {unicorn.__version__}, host GLIBC_2.2.5 math imports, "
          "14 complete slots, 7 sign differences at 0x4ebb70, 0 after replaying the host product")


# ---------------------------------------------------------------------------
# 4. C-36b: Live Wine / Windows openh264 H.264 encode parity probe
# ---------------------------------------------------------------------------

EXPECTED_OPENH264_SHA256 = "275dca1f6763c772a418651a9c61027e2625b3b8e2d59d63b20bc10418d7f4de"


def _encode_openh264_windows(dll_path: Path, *, perturb_pixel: bool = False) -> tuple[str, int, str]:
    import win_names

    class OpenH264Version(C.Structure):
        _fields_ = [("uMajor", C.c_uint), ("uMinor", C.c_uint), ("uRevision", C.c_uint), ("uReserved", C.c_uint)]

    class SEncParamBase(C.Structure):
        _fields_ = [
            ("iUsageType", C.c_int),
            ("iPicWidth", C.c_int),
            ("iPicHeight", C.c_int),
            ("iTargetBitrate", C.c_int),
            ("iRCMode", C.c_int),
            ("fMaxFrameRate", C.c_float),
        ]

    class SSourcePicture(C.Structure):
        _fields_ = [
            ("iColorFormat", C.c_int),
            ("iStride", C.c_int * 4),
            ("pData", C.c_void_p * 4),
            ("iPicWidth", C.c_int),
            ("iPicHeight", C.c_int),
            ("uiTimeStamp", C.c_longlong),
        ]

    class SLayerBSInfo(C.Structure):
        _fields_ = [
            ("uiTemporalId", C.c_ubyte),
            ("uiSpatialId", C.c_ubyte),
            ("uiQualityId", C.c_ubyte),
            ("eFrameType", C.c_int),
            ("uiLayerType", C.c_ubyte),
            ("iSubSeqId", C.c_int),
            ("iNalCount", C.c_int),
            ("pNalLengthInByte", C.POINTER(C.c_int)),
            ("pBsBuf", C.POINTER(C.c_ubyte)),
        ]

    class SFrameBSInfo(C.Structure):
        _fields_ = [
            ("iLayerNum", C.c_int),
            ("sLayerInfo", SLayerBSInfo * 128),
            ("eFrameType", C.c_int),
            ("iFrameSizeInBytes", C.c_int),
            ("uiTimeStamp", C.c_longlong),
        ]

    pe_obj = win_names.PE(dll_path)
    syms = {
        name: pe_obj.sec_by_idx(sec)["vaddr"] + off
        for name, off, sec, *_ in pe_obj.symbols()
        if sec > 0 and name in ("WelsGetCodecVersion", "WelsCreateSVCEncoder", "WelsDestroySVCEncoder")
    }
    require(len(syms) == 3, f"{dll_path}: missing openh264 symbols {syms}")

    lib = C.CDLL(str(dll_path.resolve()), winmode=0x1100)
    base = lib._handle
    get_ver = C.CFUNCTYPE(OpenH264Version)(base + syms["WelsGetCodecVersion"])
    create = C.CFUNCTYPE(C.c_int, C.POINTER(C.c_void_p))(base + syms["WelsCreateSVCEncoder"])
    destroy = C.CFUNCTYPE(None, C.c_void_p)(base + syms["WelsDestroySVCEncoder"])

    ver = get_ver()
    enc_ptr = C.c_void_p()
    require(create(C.byref(enc_ptr)) == 0 and bool(enc_ptr.value), f"{dll_path}: WelsCreateSVCEncoder failed")
    vtable = (C.c_void_p * 12).from_address(C.c_void_p.from_address(enc_ptr.value).value)
    fn_init = C.CFUNCTYPE(C.c_int, C.c_void_p, C.POINTER(SEncParamBase))(vtable[0])
    fn_uninit = C.CFUNCTYPE(C.c_int, C.c_void_p)(vtable[3])
    fn_encode = C.CFUNCTYPE(C.c_int, C.c_void_p, C.POINTER(SSourcePicture), C.POINTER(SFrameBSInfo))(vtable[4])

    w, h = 64, 64
    param = SEncParamBase(0, w, h, 256000, 0, 30.0)
    require(fn_init(enc_ptr.value, C.byref(param)) == 0, f"{dll_path}: Initialize failed")
    stream = bytearray()
    for frame_idx in range(5):
        y_vals = [((i + frame_idx * 17) & 0xFF) for i in range(w * h)]
        if perturb_pixel and frame_idx == 2:
            y_vals[0] ^= 0x55
        y_buf = (C.c_ubyte * (w * h))(*y_vals)
        u_buf = (C.c_ubyte * ((w // 2) * (h // 2)))(*[(64 + frame_idx * 9) & 0xFF] * ((w // 2) * (h // 2)))
        v_buf = (C.c_ubyte * ((w // 2) * (h // 2)))(*[(192 - frame_idx * 7) & 0xFF] * ((w // 2) * (h // 2)))
        pic = SSourcePicture()
        pic.iColorFormat = 23
        pic.iPicWidth = w
        pic.iPicHeight = h
        pic.iStride[0], pic.iStride[1], pic.iStride[2] = w, w // 2, w // 2
        pic.pData[0], pic.pData[1], pic.pData[2] = C.addressof(y_buf), C.addressof(u_buf), C.addressof(v_buf)
        pic.uiTimeStamp = frame_idx * 33
        info = SFrameBSInfo()
        rc = fn_encode(enc_ptr.value, C.byref(pic), C.byref(info))
        require(rc == 0 and info.iFrameSizeInBytes > 0, f"{dll_path}: EncodeFrame {frame_idx} failed rc={rc}")
        for li in range(info.iLayerNum):
            layer = info.sLayerInfo[li]
            total = sum(layer.pNalLengthInByte[ni] for ni in range(layer.iNalCount))
            stream.extend(C.string_at(layer.pBsBuf, total))
    fn_uninit(enc_ptr.value)
    destroy(enc_ptr.value)
    return f"{ver.uMajor}.{ver.uMinor}.{ver.uRevision}", len(stream), hashlib.sha256(stream).hexdigest()


def check_wine_openh264(dlls: list[Path], wine_python: Path | None, wine_prefix: Path | None) -> None:
    require(len(dlls) >= 2, "need the original then at least one candidate for openh264 parity")
    require_distinct_images(dlls)
    if sys.platform != "win32":
        require(wine_python is not None and wine_python.is_file(), "pass --wine-python on Linux")
        env = dict(os.environ, WINEDEBUG="-all")
        if wine_prefix is not None:
            env["WINEPREFIX"] = str(wine_prefix.resolve())
        cmd = [
            "wine",
            str(wine_python.resolve()),
            "-I",
            "-B",
            str(Path(__file__).resolve()),
            "--check-wine-openh264",
            *[str(d.resolve()) for d in dlls],
        ]
        subprocess.run(cmd, env=env, check=True)
        return

    baseline = None
    for dll in dlls:
        ver, nbytes, digest = _encode_openh264_windows(dll)
        print(f"OPENH264 {dll.name:22s} ver={ver} bytes={nbytes} sha256={digest}")
        require(
            digest == EXPECTED_OPENH264_SHA256 and nbytes == 1729,
            f"{dll.name}: unexpected bitstream {nbytes} {digest}",
        )
        if baseline is None:
            baseline = digest
        else:
            require(digest == baseline, f"{dll.name}: bitstream mismatch vs baseline")

    # Negative control: 1-pixel perturbation must produce a different bitstream.
    _, pbytes, pdigest = _encode_openh264_windows(dlls[-1], perturb_pixel=True)
    require(pdigest != baseline, "negative control failed: 1-pixel perturbation kept identical SHA256")
    print(f"OPENH264 NEGATIVE PASS: perturbed bytes={pbytes} sha256={pdigest} != {baseline}")


# ---------------------------------------------------------------------------
# 5. Self-test (positive + negative tamper controls)
# ---------------------------------------------------------------------------

def expect_fail(fn, label: str) -> None:
    try:
        fn()
    except ValueError:
        return
    raise AssertionError(f"negative control did not reject: {label}")


def self_test() -> None:
    # 1. History verifier positive + negative controls.
    verify_history_record(
        "w50",
        ["rustc/129f3b9964af4d4a709d1383930ade12dfe7c081"],
        (2, 41),
        list(EXPECTED_WIN_MATH_IMPORTS),
        list(EXPECTED_BASE_LOCATIONS),
        {"evaluate_token": 340, "evaluate_recursive": 255, "simplify_recursive": 1439},
    )
    verify_history_record(
        "w53a",
        ["rustc/ac68faa20c58cbccd01ee7208bf3b6e93a7d7f96"],
        (2, 41),
        list(EXPECTED_WIN_MATH_IMPORTS),
        sorted(EXPECTED_BASE_LOCATIONS + EXPECTED_NEW_LOCATIONS_53),
        {"evaluate_token": 288, "evaluate_recursive": 683, "simplify_recursive": 1429},
    )
    expect_fail(
        lambda: verify_history_record(
            "w53a",
            ["rustc/129f3b9964af4d4a709d1383930ade12dfe7c081"],
            (2, 41),
            list(EXPECTED_WIN_MATH_IMPORTS),
            sorted(EXPECTED_BASE_LOCATIONS + EXPECTED_NEW_LOCATIONS_53),
            {"evaluate_token": 288, "evaluate_recursive": 683, "simplify_recursive": 1429},
        ),
        "wrong rustc hash for w53a",
    )
    expect_fail(
        lambda: verify_history_record(
            "w53a",
            ["rustc/ac68faa20c58cbccd01ee7208bf3b6e93a7d7f96"],
            (2, 41),
            list(EXPECTED_WIN_MATH_IMPORTS),
            [(185, 24)],
            {"evaluate_token": 288, "evaluate_recursive": 683, "simplify_recursive": 1429},
        ),
        "shifted math_function.rs location",
    )

    # 2. IAT + caller verifier positive + negative controls.
    ad_iat = {
        "kernel32.dll": {"LoadLibraryExA", "CloseHandle"},
        "api-ms-win-crt-math-l1-1-0.dll": {"exp", "log", "log10", "tan", "trunc", "floor"},
        "api-ms-win-crt-runtime-l1-1-0.dll": {"abort"},
    }
    m12_iat = {
        "kernel32.dll": {"CloseHandle"},
        "api-ms-win-crt-math-l1-1-0.dll": {"floor"},
        "api-ms-win-crt-runtime-l1-1-0.dll": {"abort"},
        "msvcrt.dll": set(EXPECTED_MIN12_MSVCRT),
    }
    callers = {
        ("msvcrt.dll", "_errno"): set(EXPECTED_ERRNO_CALLERS),
        ("msvcrt.dll", "log10"): {
            "gw2_rebuild::math_function::evaluate_token",
            "WelsEnc::ParamValidation",
            "WelsEnc::DetermineTemporalSetting",
        },
        ("msvcrt.dll", "tan"): {"gw2_rebuild::math_function::evaluate_token"},
    }
    verify_min12_iat_and_callers("synthetic-video", ad_iat, m12_iat, callers, video=True)

    # Tamper 1: extra msvcrt heap import
    bad_iat = {k: set(v) for k, v in m12_iat.items()}
    bad_iat["msvcrt.dll"].add("malloc")
    expect_fail(
        lambda: verify_min12_iat_and_callers("bad-malloc", ad_iat, bad_iat, callers, video=True),
        "extra msvcrt::malloc import",
    )

    # Tamper 2: UCRT __setusermatherr left behind (s907-style leakage)
    bad_ucrt = {k: set(v) for k, v in m12_iat.items()}
    bad_ucrt["msvcrt.dll"].remove("__setusermatherr")
    bad_ucrt["api-ms-win-crt-math-l1-1-0.dll"].add("__setusermatherr")
    expect_fail(
        lambda: verify_min12_iat_and_callers("bad-ucrt-matherr", ad_iat, bad_ucrt, callers, video=True),
        "UCRT __setusermatherr import",
    )

    # Tamper 3: non-math caller touching msvcrt::_errno
    bad_callers = {k: set(v) for k, v in callers.items()}
    bad_callers[("msvcrt.dll", "_errno")].add("WelsEnc::SomeCodecFunc")
    expect_fail(
        lambda: verify_min12_iat_and_callers("bad-errno-caller", ad_iat, m12_iat, bad_callers, video=True),
        "non-math _errno caller",
    )

    # Tamper 4: LoadLibraryExA still imported
    bad_k32 = {k: set(v) for k, v in m12_iat.items()}
    bad_k32["kernel32.dll"].add("LoadLibraryExA")
    expect_fail(
        lambda: verify_min12_iat_and_callers("bad-loadlib", ad_iat, bad_k32, callers, video=True),
        "residual kernel32::LoadLibraryExA",
    )

    print("SELF_TEST PASS: all positive and 6 negative tamper controls verified")


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--ref-dir", type=Path, default=REPO_ROOT / ".reference", help="path to read-only .reference dir")
    p.add_argument("--self-test", action="store_true")
    p.add_argument("--check-history", action="store_true")
    p.add_argument("--check-unicorn-nan", action="store_true")
    p.add_argument("--check-iat", action="store_true")
    p.add_argument("--original", type=Path)
    p.add_argument("--adapter-normal", type=Path)
    p.add_argument("--adapter-video", type=Path)
    p.add_argument("--min12-normal", type=Path)
    p.add_argument("--min12-video", type=Path)
    p.add_argument("--check-wine-openh264", nargs="+", type=Path, metavar="DLL",
                   help="original 2.0.60 DLL, followed by distinct candidates")
    p.add_argument("--wine-python", type=Path)
    p.add_argument("--wine-prefix", type=Path)
    args = p.parse_args()

    if args.check_unicorn_nan and not __debug__:
        p.error("--check-unicorn-nan needs parser checks enabled. Run without -O.")
    ran = False
    if args.self_test:
        self_test()
        ran = True
    if args.check_history:
        check_history(args.ref_dir.resolve())
        ran = True
    if args.check_unicorn_nan:
        os.environ["GW2_REFERENCE_DIR"] = str(args.ref_dir.resolve())
        check_unicorn_nan(args.ref_dir.resolve())
        ran = True
    if args.check_iat:
        orig = args.original or (args.ref_dir / "windows/graphwarrust-2.0.60.dll")
        for opt_name, val in (
            ("--adapter-normal", args.adapter_normal),
            ("--adapter-video", args.adapter_video),
            ("--min12-normal", args.min12_normal),
            ("--min12-video", args.min12_video),
        ):
            require(val is not None and val.is_file(), f"--check-iat requires existing {opt_name}")
        check_iat(orig, args.adapter_normal, args.adapter_video, args.min12_normal, args.min12_video)
        ran = True
    if args.check_wine_openh264:
        check_wine_openh264(args.check_wine_openh264, args.wine_python, args.wine_prefix)
        ran = True
    if not ran:
        p.error("select at least one action (--self-test, --check-history, --check-iat, --check-unicorn-nan, --check-wine-openh264)")


if __name__ == "__main__":
    main()
