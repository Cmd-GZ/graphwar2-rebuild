#!/usr/bin/env python3
"""Verify the absorbed Windows evidence fixtures against the original DLL **on Linux**.

The PR #1 probes (`tools/windows_*_probe.py`) reach the original DLL through
`ctypes.CDLL`, so they only run on Windows x64.  This tool replays the parts that
are *not* process-invocation: the DLL is read as a PE file (bytes and headers),
and -- for the pure-arithmetic entrypoints -- the original instructions are
executed with unicorn in an isolated x86-64 address space.

Subcommands (all read-only; nothing is written):

  dll                          SHA256 + image base + section table of the specimen
  anchors FIXTURE.json ...     every machine-readable (rva, bytes) anchor in the
                               given fixtures must equal the DLL bytes (R2)
  tables                       structural check of the three Windows score tables
                               against the frozen Linux fixtures (R5)
  versions                     dependency version strings recorded in
                               windows_effect_dependency_versions.json must be
                               present in the DLL (R6)
  math [--limit N]             replay every row of fixtures/windows_math_truth.tsv
                               by executing the original entrypoints (R3)

`math` needs unicorn (`$PWD/.reference/venv/bin/python`).  Everything else is
stdlib-only (`python3`).

Honest boundaries, measured by this tool and reported as such:

* `windows_math_truth.tsv` entrypoints `tan` and `log10` are **not implemented in
  the DLL**: both are `jmp qword ptr [rip+disp]` thunks that read the msvcrt.dll
  IAT slot (RVA 0x19c21b0 / 0x19c2128).  Their recorded values come from msvcrt's
  implementation, so they cannot be replayed by executing DLL bytes; the tool
  reports those rows as NOT REPLAYABLE instead of pretending a match.
* The other five entrypoints (`sin`/`cos`/`exp`/`ln`/`pow`) have real bodies in
  `.text` and are replayed row by row.  Windows API imports are stubbed (see
  `_install_import_stubs`), which is how the errno/`__setusermatherr` error arms
  are allowed to finish; the stub changes no arithmetic.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
REPO_ROOT = ROOT.parent
DEFAULT_DLL = REPO_ROOT / ".reference/windows/graphwarrust-2.0.60.dll"
ORIGINAL_SHA256 = "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8"
IMAGE_BASE = 0x180000000
MATH_TRUTH = ROOT / "fixtures/windows_math_truth.tsv"
ANCHOR_FIXTURES = [
    "fixtures/windows_effect_runtime_contract.json",
    "fixtures/windows_connection_acceptance.json",
    "fixtures/windows_campaign_target_reset.json",
    "fixtures/windows_function_history_evidence.json",
    "fixtures/windows_ode_fitness_evidence.json",
    "fixtures/windows_provider_activation.json",
    "fixtures/windows_effect_construction.json",
    "fixtures/windows_execution_timing_truth.json",
    "fixtures/windows_normal_fitness_truth.json",
]


# --------------------------------------------------------------------------- PE
class PE:
    """Minimal PE32+ reader: sections, RVA->file offset, import table."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.data = self.path.read_bytes()
        d = self.data
        pe = struct.unpack_from("<I", d, 0x3C)[0]
        if d[pe:pe + 4] != b"PE\0\0":
            raise ValueError("not a PE image: " + str(path))
        nsec, = struct.unpack_from("<H", d, pe + 6)
        optsz, = struct.unpack_from("<H", d, pe + 20)
        opt = pe + 24
        magic, = struct.unpack_from("<H", d, opt)
        if magic != 0x20B:
            raise ValueError("not PE32+ (AMD64): magic %#x" % magic)
        self.image_base, = struct.unpack_from("<Q", d, opt + 24)
        self.size_of_image, = struct.unpack_from("<I", d, opt + 56)
        self.size_of_headers, = struct.unpack_from("<I", d, opt + 60)
        self.data_dirs = [struct.unpack_from("<II", d, opt + 112 + 8 * i)
                          for i in range(16)]
        self.sections = []
        for i in range(nsec):
            o = opt + optsz + 40 * i
            name = d[o:o + 8].rstrip(b"\0").decode("ascii", "replace")
            vsize, vaddr, rawsize, rawptr = struct.unpack_from("<IIII", d, o + 8)
            self.sections.append(dict(name=name, vsize=vsize, vaddr=vaddr,
                                      rawsize=rawsize, rawptr=rawptr))

    def rva_to_offset(self, rva: int):
        for s in self.sections:
            span = max(s["vsize"], s["rawsize"])
            if s["vaddr"] <= rva < s["vaddr"] + span:
                delta = rva - s["vaddr"]
                if delta >= s["rawsize"]:
                    return None
                return s["rawptr"] + delta
        return None

    def read(self, rva: int, size: int):
        off = self.rva_to_offset(rva)
        if off is None or off + size > len(self.data):
            return None
        return self.data[off:off + size]

    def cstring(self, rva: int) -> str:
        off = self.rva_to_offset(rva)
        if off is None:
            raise ValueError("rva %#x is not backed by file bytes" % rva)
        end = self.data.index(b"\0", off)
        return self.data[off:end].decode("ascii", "replace")

    def imports(self):
        """[(dll, name, iat_rva)] for every imported symbol."""
        out = []
        rva, size = self.data_dirs[1]
        if not rva or not size:
            return out
        base = self.rva_to_offset(rva)
        if base is None:
            return out
        for i in range(size // 20):
            ilt, _ts, _fc, name_rva, iat = struct.unpack_from("<IIIII", self.data, base + 20 * i)
            if name_rva == 0:
                break
            dll = self.cstring(name_rva)
            look = self.rva_to_offset(ilt)
            k = 0
            while look is not None:
                value = struct.unpack_from("<Q", self.data, look + 8 * k)[0]
                if value == 0:
                    break
                if value >> 63:
                    name = "ord#%d" % (value & 0xFFFF)
                else:
                    name = self.cstring((value & 0x7FFFFFFF) + 2)
                out.append((dll, name, iat + 8 * k))
                k += 1
        return out


def load_dll(path: Path, expect_sha: bool = True) -> PE:
    pe = PE(path)
    digest = hashlib.sha256(pe.data).hexdigest()
    if expect_sha and digest != ORIGINAL_SHA256:
        raise SystemExit("wrong specimen sha256 %s (registered RVAs are only valid for %s)"
                         % (digest, ORIGINAL_SHA256))
    pe.sha256 = digest
    return pe


# ---------------------------------------------------------------------- anchors
def _hexint(text):
    """Parse '0x1234'; return None for ranges such as '0x100..0x200' or prose."""
    try:
        return int(text, 16)
    except (TypeError, ValueError):
        return None


def walk_anchors(node, path="", found=None):
    """Collect every dict that carries (rva, bytes) or (rva, utf8_hex)."""
    if found is None:
        found = []
    if isinstance(node, dict):
        rva = node.get("rva")
        rva_int = _hexint(rva) if isinstance(rva, str) else None
        if rva_int is None and isinstance(node.get("va"), str):
            # some fixtures record the Windows VA (image_base + RVA) instead
            va = _hexint(node["va"])
            if va is not None and va >= IMAGE_BASE:
                rva_int = va - IMAGE_BASE
        if rva_int is not None:
            raw = node.get("bytes")
            if isinstance(raw, str) and raw.strip():
                found.append((path, rva_int, bytes.fromhex(raw.replace(" ", "")), "bytes"))
            utf8 = node.get("utf8_hex")
            literal = node.get("literal")
            if isinstance(utf8, str) and utf8.strip() and isinstance(literal, dict):
                lit_rva = _hexint(literal.get("rva"))
                if lit_rva is not None:
                    found.append((path + "/literal", lit_rva,
                                  bytes.fromhex(utf8.replace(" ", "")), "utf8_hex"))
        if rva_int is not None and "literal" in node:
            utf8 = node["literal"].get("utf8_hex") if isinstance(node["literal"], dict) else None
            if isinstance(utf8, str) and utf8.strip():
                found.append((path + "/literal", rva_int,
                              bytes.fromhex(utf8.replace(" ", "")), "utf8_hex"))
        for key, value in node.items():
            walk_anchors(value, path + "/" + key, found)
    elif isinstance(node, list):
        for i, value in enumerate(node):
            walk_anchors(value, path + "[%d]" % i, found)
    return found


def collect_rvas(node, path="", found=None):
    """Collect every RVA that is recorded without bytes (existence check only)."""
    if found is None:
        found = []
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(value, str) and key.endswith("rva"):
                rva = _hexint(value)
                if rva is not None:
                    found.append((path + "/" + key, rva))
            elif isinstance(value, list) and key.endswith("rva"):
                for i, item in enumerate(value):
                    rva = _hexint(item) if isinstance(item, str) else None
                    if rva is not None:
                        found.append((path + "/" + key + "[%d]" % i, rva))
            else:
                collect_rvas(value, path + "/" + key, found)
    elif isinstance(node, list):
        for i, value in enumerate(node):
            collect_rvas(value, path + "[%d]" % i, found)
    return found


def cmd_dll(args):
    pe = load_dll(args.dll)
    print("path      ", pe.path)
    print("sha256    ", pe.sha256, "(registered" if pe.sha256 == ORIGINAL_SHA256 else "(MISMATCH", ")")
    print("format      PE32+ x86-64, image base %#x, size of image %#x" % (pe.image_base, pe.size_of_image))
    for s in pe.sections:
        print("  %-8s vaddr %#010x vsize %#09x raw %#09x @ %#09x"
              % (s["name"], s["vaddr"], s["vsize"], s["rawsize"], s["rawptr"]))
    return 0


def cmd_anchors(args):
    pe = load_dll(args.dll)
    paths = args.fixtures or [ROOT / p for p in ANCHOR_FIXTURES]
    grand = matches = misses = 0
    for path in paths:
        path = Path(path) if not str(path).startswith("/") else Path(path)
        if not path.exists():
            print("MISSING  %s" % path)
            misses += 1
            continue
        text = path.read_text(encoding="utf-8")
        try:
            doc = json.loads(text)
        except ValueError:
            print("SKIP     %s (not JSON; no machine-readable anchors)" % path.relative_to(ROOT))
            continue
        anchors = walk_anchors(doc)
        no_bytes = collect_rvas(doc)
        ok = bad = 0
        for where, rva, expected, kind in anchors:
            actual = pe.read(rva, len(expected))
            grand += 1
            if actual == expected:
                ok += 1
            else:
                bad += 1
                print("  MISMATCH %s%s rva %#x expected %s got %s"
                      % (path.name, where, rva, expected.hex(" "),
                         "None (unmapped)" if actual is None else actual.hex(" ")))
        landed = 0
        for where, rva in no_bytes:
            if pe.rva_to_offset(rva) is not None:
                landed += 1
        matches += ok
        misses += bad
        print("%-46s anchors %3d ok %3d bad %3d | rva-only %3d landed %3d"
              % (path.name, len(anchors), ok, bad, len(no_bytes), landed))
    print("TOTAL anchors %d, byte-exact %d, mismatched %d" % (grand, matches, misses))
    return 1 if misses else 0


def cmd_tables(args):
    """R5: the Windows score tables must keep the frozen Linux columns/rows."""
    fails = 0
    linux = (ROOT / "fixtures/path.tsv").read_text(encoding="utf-8").splitlines()
    windows = (ROOT / "fixtures/windows_path.tsv").read_text(encoding="utf-8").splitlines()
    linux = [line for line in linux if line and not line.startswith("#")]
    windows = [line for line in windows if line and not line.startswith("#")]
    print("path.tsv        linux rows %d, windows rows %d" % (len(linux), len(windows)))
    if len(linux) != len(windows):
        print("  FAIL row count differs")
        fails += 1
    same = 0
    for i, (a, b) in enumerate(zip(linux, windows), 1):
        pa, pb = a.split("\t"), b.split("\t")
        if pa[:8] == pb[:8]:
            same += 1
        else:
            if fails < 6:
                print("  FAIL row %d first 8 columns differ" % i)
            fails += 1
    print("  rows with identical first 8 columns: %d/%d" % (same, len(linux)))
    for name, want in (("windows_eval.tsv", 70), ("windows_simplify_truth.tsv", 104)):
        rows = [line for line in (ROOT / "fixtures" / name).read_text(encoding="utf-8").splitlines()
                if line and not line.startswith("#")]
        cols = {len(line.split("\t")) for line in rows}
        print("%-24s rows %d (want %d), column counts %s" % (name, len(rows), want, sorted(cols)))
        if len(rows) != want:
            fails += 1
    return 1 if fails else 0


def cmd_versions(args):
    """R6: the recorded dependency-version bytes must sit at the recorded offsets.

    ``windows_effect_dependency_versions.json`` records raw file offsets plus the
    exact ascii, so the check is byte equality at a fixed offset (not a text
    search).  Two version strings quoted by ``docs/WINDOWS-OPEN-STATUS.md``
    (minimp4 git rev ``f528d5d`` and ``openh264-0.6.1``) are checked separately
    because they only exist inside longer cargo path strings.
    """
    doc = json.loads((ROOT / "fixtures/windows_effect_dependency_versions.json").read_text(encoding="utf-8"))
    pe = load_dll(args.dll)
    bad = 0
    print("recorded observations (raw file offsets, %s):" % doc.get("address_convention", ""))
    for item in doc["observations"]:
        offset = item["file_offset"]
        ascii_ = item["ascii"].encode()
        actual = pe.data[offset:offset + len(ascii_)]
        ok = actual == ascii_
        print("  file_offset %-9d %-20s %s" % (offset, item["ascii"],
                                               "MATCH" if ok else "MISMATCH got " + repr(actual)))
        bad += not ok
    print("dependency strings quoted by docs/WINDOWS-OPEN-STATUS.md:")
    for needle, why in ((b"openh264-0.6.1", "openh264 crate version"),
                        (b"/git/checkouts/minimp4.rs-", "minimp4 is a git dependency"),
                        (b"/f528d5d/", "minimp4 rev f528d5d")):
        count = pe.data.count(needle)
        print("  %-26s occurrences %-3d %s" % (needle.decode(), count, "present" if count else "ABSENT"))
        bad += count == 0
    print("TOTAL %d recorded offsets + 3 quoted strings, %d failures"
          % (len(doc["observations"]), bad))
    return 1 if bad else 0


# ------------------------------------------------------------------------- math
def _disasm_first_rva(pe: PE, rva: int, size: int = 16):
    """Classify an entrypoint: in-DLL body, or a pure import thunk."""
    code = pe.read(rva, size)
    if code is None:
        return "unmapped", None
    # jmp qword ptr [rip+disp32] == ff 25 <disp32>
    if code[0] == 0xFF and code[1] == 0x25:
        disp, = struct.unpack_from("<i", code, 2)
        slot = rva + 6 + disp
        return "import-thunk", slot
    return "body", None


def cmd_math(args):
    try:
        from unicorn import Uc, UC_ARCH_X86, UC_MODE_64, UC_HOOK_CODE as _uc_hook_code
        from unicorn.x86_const import (UC_X86_REG_RSP, UC_X86_REG_RBP, UC_X86_REG_RIP,
                                       UC_X86_REG_RAX, UC_X86_REG_XMM0, UC_X86_REG_FPCW,
                                       UC_X86_REG_MXCSR)
    except ImportError:
        raise SystemExit("math replay needs unicorn: use $PWD/.reference/venv/bin/python")
    pe = load_dll(args.dll)
    if not MATH_TRUTH.exists():
        raise SystemExit("missing " + str(MATH_TRUTH))
    lines = MATH_TRUTH.read_text(encoding="utf-8").splitlines()
    header = [line for line in lines if line.startswith("#")]
    for line in header:
        print(line)
    body = [line for line in lines if line and not line.startswith("#")]
    if body[0].startswith("function\t"):
        body = body[1:]

    entry = {}
    for line in header:
        if "Direct COFF entrypoints:" in line:
            for part in line.split(":", 1)[1].split(";"):
                part = part.strip()
                if " RVA=" in part:
                    name, value = part.split(" RVA=")
                    entry[name.strip()] = int(value, 16)
    if not entry:
        raise SystemExit("cannot read entrypoint RVAs from the fixture header")
    print("entrypoints from fixture header:", {k: hex(v) for k, v in entry.items()})

    image_base = pe.image_base
    mapped = (pe.size_of_image + 0xFFF) & ~0xFFF
    STACK = 0x7_0000_0000
    STACK_SIZE = 0x0010_0000
    STUBS = 0x6_0000_0000
    SCRATCH = 0x6_1000_0000
    SENTINEL = 0xDEAD_BEEF_000

    uc = Uc(UC_ARCH_X86, UC_MODE_64)
    uc.mem_map(image_base, mapped, 7)
    uc.mem_write(image_base, bytes(mapped))
    for section in pe.sections:
        if section["rawsize"]:
            uc.mem_write(image_base + section["vaddr"],
                         pe.data[section["rawptr"]:section["rawptr"] + section["rawsize"]])
    uc.mem_map(STACK, STACK_SIZE, 7)
    uc.mem_map(SCRATCH, 0x1000, 7)
    errno_cell = SCRATCH + 0x100
    stubs = {}

    # Fill every IAT slot with a stub so the error arms (errno / math error
    # handler) can return.  `_errno` must hand back a writable cell.
    STUB_RET = STUBS                      # xor eax,eax ; pxor xmm0,xmm0 ; ret
    STUB_ERRNO = STUBS + 0x100            # mov rax, imm64 ; ret
    stub_page = bytearray(0x200)
    stub_page[0:6] = bytes([0x31, 0xC0, 0x66, 0x0F, 0xEF, 0xC0]) + bytes([0xC3])
    stub_page[0x100:0x100 + 10] = bytes([0x48, 0xB8]) + struct.pack("<Q", errno_cell) + bytes([0xC3])
    uc.mem_map(STUBS, 0x1000, 7)
    uc.mem_write(STUBS, bytes(stub_page))
    for dll, name, iat_rva in pe.imports():
        target = STUB_ERRNO if name in ("_errno", "__acrt_errno", "_get_errno") else STUB_RET
        stubs[name] = target
        off = pe.rva_to_offset(iat_rva)
        uc.mem_write(image_base + iat_rva, struct.pack("<Q", target))
    print("IAT stubs installed: %d slots, %d _errno" % (len(stubs), int("_errno" in stubs)))

    kinds = {}
    for name, rva in entry.items():
        kind, slot = _disasm_first_rva(pe, rva)
        kinds[name] = (kind, rva, slot)

    # The x87 transcendental helpers were compiled into the specimen (fsin /
    # fcos / fptan / f2xm1 / fyl2x ...).  unicorn executes x87, but its
    # transcendental helpers are not bit-faithful to real silicon, so rows whose
    # path executes one of these are *not comparable* -- they are reported
    # separately instead of being counted as matches or as genuine differences.
    import capstone
    decoder = capstone.Cs(capstone.CS_ARCH_X86, capstone.CS_MODE_64)
    X87 = {"fsin", "fcos", "fsincos", "fptan", "fpatan", "f2xm1", "fyl2x",
           "fyl2xp1", "fprem", "fprem1", "fscale", "frndint"}
    cache = {}
    used_x87 = {"flag": False}

    def x87_special(rva):
        if rva not in cache:
            code = pe.read(rva, 16)
            hit = False
            if code:
                for insn in decoder.disasm(bytes(code), rva):
                    hit = insn.mnemonic in X87
                    break
            cache[rva] = hit
        return cache[rva]

    def on_code(_uc, address, _size, _user):
        if x87_special(address - image_base):
            used_x87["flag"] = True

    uc.hook_add(_uc_hook_code, on_code)

    if args.limit:
        body = body[: args.limit]
    counts = {}
    fail = []
    not_replayable = {}
    unexplained = []
    for row in body:
        parts = row.split("\t")
        name, input_hex, output_hex = parts[0], parts[1], parts[2]
        exponent_hex = parts[3] if len(parts) > 3 else "-"
        kind, rva, slot = kinds[name]
        stat = counts.setdefault(name, {"rows": 0, "match": 0, "diff": 0, "exception": 0,
                                        "x87_limited": 0, "x87_any": 0, "match_x87": 0})
        stat["rows"] += 1
        if kind == "import-thunk":
            not_replayable[name] = (rva, slot)
            continue
        arguments = [struct.unpack("<d", struct.pack("<Q", int(input_hex, 16)))[0]]
        if exponent_hex != "-":
            arguments.append(struct.unpack("<d", struct.pack("<Q", int(exponent_hex, 16)))[0])
        expected = int(output_hex, 16)
        rsp = STACK + STACK_SIZE - 0x200
        uc.mem_write(rsp, struct.pack("<Q", SENTINEL))
        uc.reg_write(UC_X86_REG_RAX, 0)
        uc.reg_write(UC_X86_REG_RSP, rsp)
        uc.reg_write(UC_X86_REG_RBP, 0)
        for i, arg in enumerate(arguments):
            uc.reg_write(UC_X86_REG_XMM0 + i,
                         struct.unpack("<Q", struct.pack("<d", arg))[0])
        uc.reg_write(UC_X86_REG_FPCW, 0x027F)
        uc.reg_write(UC_X86_REG_MXCSR, 0x1F80)
        used_x87["flag"] = False
        try:
            uc.emu_start(image_base + rva, SENTINEL, count=args.count_limit)
            returned = (uc.reg_read(UC_X86_REG_RIP) & 0xFFFFFFFFFFFFFFFF) == SENTINEL
            got = uc.reg_read(UC_X86_REG_XMM0) & 0xFFFFFFFFFFFFFFFF
        except Exception as error:                      # noqa: BLE001 - report, never hide
            stat["exception"] += 1
            fail.append((name, input_hex, exponent_hex, output_hex,
                         "EXC " + str(error), used_x87["flag"]))
            continue
        if not returned:
            stat["exception"] += 1
            fail.append((name, input_hex, exponent_hex, output_hex,
                         "did not return (instruction limit)", used_x87["flag"]))
            continue
        stat["x87_any"] += used_x87["flag"]
        if got == expected:
            stat["match"] += 1
            stat["match_x87"] += used_x87["flag"]
        elif used_x87["flag"]:
            stat["x87_limited"] += 1
        else:
            stat["diff"] += 1
            unexplained.append((name, input_hex, exponent_hex, output_hex, "%016x" % got))

    print("")
    print("%-8s %8s %8s %8s %8s %8s %8s  %s" % ("function", "rows", "match", "diff", "exc",
                                                "x87any", "x87lim", "entrypoint kind"))
    total = dict(rows=0, match=0, diff=0, exception=0, x87_limited=0, x87_any=0,
                 match_x87=0)
    for name in sorted(counts):
        stat = counts[name]
        for key in total:
            total[key] += stat[key]
        kind, rva, slot = kinds[name]
        note = ""
        if kind == "import-thunk":
            note = "jmp [IAT %#x] -> imported CRT (NOT replayable)" % slot
        print("%-8s %8d %8d %8d %8d %8d %8d  %s @ %#x %s"
              % (name, stat["rows"], stat["match"], stat["diff"], stat["exception"],
                 stat["x87_any"], stat["x87_limited"], kind, rva, note))
    for name, (rva, slot) in sorted(not_replayable.items()):
        print("NOT REPLAYABLE %s: entrypoint %#x is `jmp qword ptr [%#x]` (import thunk); "
              "the fixture values are the imported CRT's output" % (name, rva, slot))
    imp = sum(counts[n]["rows"] for n in not_replayable)
    print("TOTAL rows %d = replayed-match %d (of which x87 path %d) + diff %d + exception %d "
          "+ x87-not-comparable %d + import-thunk-not-replayable %d"
          % (total["rows"], total["match"], total["match_x87"], total["diff"],
             total["exception"], total["x87_limited"], imp))
    print("x87-path rows overall: %d (bit-faithful %d, NOT bit-faithful %d)"
          % (total["x87_any"], total["match_x87"], total["x87_limited"]))
    for item in fail[: args.failures]:
        print("FAIL %s in=%s exp=%s expected=%s got=%s x87=%s"
              % (item[0], item[1], item[2], item[3], item[4], item[5]))
    for item in unexplained[: args.failures]:
        print("DIFF (no x87 on the path) %s in=%s exp=%s expected=%s got=%s"
              % (item[0], item[1], item[2], item[3], item[4]))
    if fail or unexplained:
        return 1
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dll", type=Path, default=DEFAULT_DLL,
                        help="original Windows specimen (default .reference/windows/graphwarrust-2.0.60.dll)")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("dll", help="specimen fingerprint and sections")
    anchors = sub.add_parser("anchors", help="byte-exact (rva, bytes) anchors from the fixtures")
    anchors.add_argument("fixtures", nargs="*", type=Path)
    sub.add_parser("tables", help="structural check of the Windows score tables")
    sub.add_parser("versions", help="dependency version strings inside the specimen")
    math = sub.add_parser("math", help="replay windows_math_truth.tsv by executing DLL bytes")
    math.add_argument("--limit", type=int, default=0, help="only the first N rows (debug)")
    math.add_argument("--failures", type=int, default=10, help="print at most N diffs")
    math.add_argument("--count-limit", type=int, default=2000000,
                      help="max instructions per emulated call (loop guard)")
    args = parser.parse_args(argv)
    handler = dict(dll=cmd_dll, anchors=cmd_anchors, tables=cmd_tables,
                   versions=cmd_versions, math=cmd_math)[args.command]
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())
