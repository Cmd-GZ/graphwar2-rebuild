#!/usr/bin/env python3
"""Bitwise Linux x86-64 player check. Run on trusted, optimized player builds.

  .reference/venv/bin/python -B re/tools/linux_math_probe.py --check \
      --candidate /path/to/libgw2_rebuild.so [--libm231 /path/to/libm-2.31.so]

Use the original 2.0.60 evaluator as the only oracle. The Windows corpus
supplies input bits only. No expression parsing, game startup, hooks or
normalization of zeros/NaNs. --libm231 adds a second run with the pinned
sniper libm in private link namespaces. All other dependencies still
come from the host. Fail if either requested runtime cannot load.
"""

import argparse
from collections import Counter
import ctypes as ct
import hashlib
from pathlib import Path
import re
import struct
import subprocess

from capstone.x86 import X86_OP_MEM, X86_REG_RIP

from linux_oracle import REPO_ROOT, ROOT, SHA256
from math_function_native import Math, isolated_image
from replay_clock_disasm import Elf

ORIGINAL = REPO_ROOT / ".reference/upstream/libgraphwarrust.so"
INPUTS = ROOT / "fixtures/windows_math_truth.tsv"
INPUT_SHA = "1856039672272d396f4451e8330ef0f17b8c4aec3427e7d0b71935afce3d1499"
TAGS = {"sin": 14, "cos": 15, "tan": 16, "exp": 12, "ln": 11, "log10": 10, "pow": 8}
SCALARS = (set(TAGS) - {"ln"}) | {"log"}
TRACKED = SCALARS | {"sincos", "logf", "expf", "fmodf"}


def inputs():
    digest = hashlib.sha256()
    rows = []
    for i, line in enumerate(INPUTS.read_text().splitlines(), 1):
        if line.startswith(("#", "function\t")):
            continue
        name, x, _, y = line.split("\t")
        digest.update(f"{name} {x} {y}\n".encode())
        tokens = [(TAGS[name], 0), (0, 0)] + ([(1, 0)] if name == "pow" else [])
        raw = (x, y) if name == "pow" else (x,)
        args = tuple(struct.unpack(">d", bytes.fromhex(t))[0] for t in raw)
        if tuple(struct.pack(">d", a).hex() for a in args) != raw:
            raise ValueError(f"input bits changed at line {i}")
        rows.append((i, name, raw, tokens, args))
    if len(rows) != 30106 or digest.hexdigest() != INPUT_SHA:
        raise ValueError("unexpected input rows or order")
    print("Inputs SHA256", INPUT_SHA, dict(Counter(r[1] for r in rows)))
    return rows


def branches(elf, start, end):
    """Direct GOT calls and tail jumps, including locally relocated Rust helpers."""
    for ins in elf.dis(start, end - start):
        if ins.mnemonic in ("call", "jmp"):
            op = ins.operands[0]
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                yield ins.address + ins.size + op.mem.disp


def player_entry(elf, frames):
    # Identify the private ABI before calling it. Both layouts have the same
    # unary and leaf masks and a recursive GOT call to the same FDE.
    matches = []
    for start, end in frames.items():
        code = elf.read(start, end - start)
        if not code or not all(struct.pack("<I", v) in code for v in (0x1FE20, 0xE0007)):
            continue
        # Slice: cursor in RDX, length in RSI, data in RDI.
        # Vec: cursor in RSI, length at RDI+16, data at RDI+8.
        old = re.search(rb"\x48\x8b\x02\x66?\x0f\x57\xc0\x48\x39\xf0", code[:48])
        vec = re.search(
            rb"\x48\x8b\x06(?:\x66?\x0f\x57\xc0)?\x48\x3b\x47\x10"
            rb"(?:\x73.|\x0f\x83.{4})\x48\x8b\x4f\x08", code[:48], re.S
        )
        if bool(old) == bool(vec):
            continue
        if any(elf.deref(slot) == start for slot in branches(elf, start, end)):
            matches.append((start, "vec" if vec else "slice"))
    if len(matches) != 1:
        raise ValueError(f"unsupported player evaluator ABI or ambiguous entry: {matches}")
    return matches[0]


def inspect_image(path, original=False):
    elf = Elf(path)
    digest = hashlib.sha256(elf.data).hexdigest()
    if original and digest != SHA256:
        raise ValueError(f"unrecognized Linux original: {digest}")
    frames = dict(elf.fde_table())
    entry, abi = (0x4EB9D0, "vec") if original else player_entry(elf, frames)
    rel = subprocess.check_output(["readelf", "-Wr", path], text=True)
    imports = {}
    for addr, symbol in re.findall(
        r"^([0-9a-f]+)\s+\w+\s+R_X86_64_(?:GLOB_DAT|JUMP_SLOT)\s+\w+\s+(\S+)", rel, re.M
    ):
        if symbol.split("@")[0] in TRACKED:
            imports[int(addr, 16)] = symbol
    print(path, "SHA256", digest)
    print("Tracked image imports", *sorted(set(imports.values())))
    slots = set(branches(elf, entry, frames[entry]))
    # Some builds inline evaluate_token. Others tail-call a separate body.
    for slot in list(slots):
        target = elf.deref(slot)
        if target in frames and target != entry:
            slots.update(branches(elf, target, frames[target]))
    used = {s: imports[s] for s in sorted(slots) if s in imports}
    print(f"Evaluator {entry:#x} abi={abi}", *(f"{s:#x}={name}" for s, name in used.items()))
    if len(used) != 7 or {v.split("@")[0] for v in used.values()} != SCALARS:
        raise ValueError("expected seven scalar libm slots on the evaluator path")
    if original and set(used.values()) != {f"{v}@GLIBC_2.2.5" for v in SCALARS}:
        raise ValueError("original import control failed")
    return entry, used, abi


def dl_info(address):
    # Dl_info on x86-64: file name, load bias, symbol name, symbol address.
    info = (ct.c_void_p * 4)()
    if not ct.CDLL(None).dladdr(ct.c_void_p(address), ct.byref(info)):
        raise ValueError("cannot determine the loaded image")
    return Path(ct.string_at(info[0]).decode()).resolve(strict=True), info[1]


def check_binding(base, slots, expected):
    bound = {dl_info(ct.c_void_p.from_address(base + slot).value)[0] for slot in slots}
    if bound != {expected}:
        raise ValueError(f"wrong evaluator libm binding: {bound}, expected {expected}")


class Player:
    def __init__(self, path, entry, abi, libm231):
        self.lib = ct.CDLL(str(path)) if libm231 is None else isolated_image(path, libm231)
        image, self.base = dl_info(ct.cast(self.lib.gdext_rust_init, ct.c_void_p).value)
        if image != path:
            raise ValueError("wrong player loaded")
        p, u, d = ct.c_void_p, ct.c_size_t, ct.c_double
        self.abi = abi
        prefix = {"slice": (p, u, p), "vec": (p, p)}[abi]
        self.evaluate = ct.CFUNCTYPE(d, *prefix, d, d, d)(self.base + entry)

    def evaluate_tokens(self, tokens, x, y=0.0, dy=0.0):
        buf = (ct.c_uint64 * (2 * len(tokens)))(*(v for pair in tokens for v in pair))
        pos = ct.c_size_t()
        if self.abi == "vec":
            vec = (ct.c_size_t * 3)(len(tokens), ct.addressof(buf), len(tokens))
            result = self.evaluate(vec, ct.byref(pos), x, y, dy)
        else:
            result = self.evaluate(buf, len(tokens), ct.byref(pos), x, y, dy)
        if pos.value != len(tokens):
            raise ValueError(f"player consumed {pos.value}/{len(tokens)} tokens")
        return result


def outputs(image, rows):
    # Verify transport through XMM0/1/2, including the signaling NaN payload.
    raw = ("8000000000000000", "7ff0123456789abc", "fff8123456789abc")
    args = [struct.unpack(">d", bytes.fromhex(x))[0] for x in raw]
    for tag, expected in enumerate(raw):
        if struct.pack(">d", image.evaluate_tokens([(tag, 0)], *args)).hex() != expected:
            raise ValueError(f"input ABI control failed for tag {tag}")
    return [
        struct.pack(">d", image.evaluate_tokens(tokens, *args)) for _, _, _, tokens, args in rows
    ]


def compare(rows, expected, actual, label):
    differences = Counter()
    pairs = Counter()
    for (line, name, raw, _, _), a, b in zip(rows, expected, actual, strict=True):
        if a != b:
            if differences[name] < 4:
                print(label, "DIFF", line, name, *raw, a.hex(), b.hex())
            differences[name] += 1
            pairs[a, b] += 1
    if len(pairs) == 1:
        (a, b), count = pairs.popitem()
        print(label, "all", count, "differences:", a.hex(), "vs", b.hex())
    print(label, f"{len(rows) - differences.total()}/{len(rows)} identical", dict(differences))
    return differences.total()


def ln_sign_control(rows, expected, actual, count):
    """Classify the deliberately unpinned negative control on this runtime."""
    if not 1 <= count <= len(rows):
        raise ValueError("expected a positive number of log differences")
    changed = 0
    for (line, name, raw, _, _), a, b in zip(rows, expected, actual, strict=True):
        if a == b:
            continue
        if (name != "ln" or a.hex() != "7ff8000000000000" or b.hex() != "fff8000000000000"):
            raise ValueError(f"unexpected control difference at {line}: {name} {raw} {a.hex()} {b.hex()}")
        changed += 1
    if changed != count:
        raise ValueError(f"expected {count} log sign differences, got {changed}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="require exact equality")
    mode.add_argument("--expect-ln-sign", type=int, metavar="N",
                      help="negative control: require N log NaN sign changes and no other differences per runtime")
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--expect-abi", choices=("vec", "slice"), help="reject an unexpected player ABI")
    parser.add_argument("--libm231", type=Path, help="also require the isolated sniper libm run")
    args = parser.parse_args()
    if not __debug__:
        parser.error("use Python without -O to keep the native oracle's cursor check")
    candidate = args.candidate.resolve(strict=True)
    rows = inputs()
    _, original_slots, _ = inspect_image(ORIGINAL, original=True)
    entry, player_slots, abi = inspect_image(candidate)
    if args.expect_abi and abi != args.expect_abi:
        parser.error(f"expected {args.expect_abi}, found {abi}")
    host, _ = dl_info(ct.cast(ct.CDLL("libm.so.6").sin, ct.c_void_p).value)
    failures = 0
    runtimes = [("host", None)]
    if args.libm231:
        runtimes.append(("sniper-libm", args.libm231.resolve(strict=True)))
    for label, libm in runtimes:
        path = libm or host
        print(label, path, "SHA256", hashlib.sha256(path.read_bytes()).hexdigest())
        original = Math(libm231=libm)
        check_binding(original.base, original_slots, path)
        truth = outputs(original, rows)
        print(label, "original f64be SHA256", hashlib.sha256(b"".join(truth)).hexdigest())
        if libm is None:
            host_truth = truth
        else:
            compare(rows, host_truth, truth, "original host vs sniper-libm")
        try:
            player = Player(candidate, entry, abi, libm)
        except (OSError, RuntimeError) as exc:
            parser.error(f"{label} player load failed: {exc}")
        check_binding(player.base, player_slots, path)
        actual = outputs(player, rows)
        differences = compare(rows, truth, actual, label + " original vs player")
        if args.expect_ln_sign is None:
            failures += differences
        else:
            ln_sign_control(rows, truth, actual, args.expect_ln_sign)
            print(label, "negative control confirmed, candidate differs")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
