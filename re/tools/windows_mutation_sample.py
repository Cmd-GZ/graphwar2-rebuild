#!/usr/bin/env python3
"""Call the original and player Normal::sample directly with one synthetic RNG buffer.

The private Rust ABI below applies only to the inspected x86-64 DLLs. This
probe neither replaces exp nor starts a game. The original result decides
each comparison on this host, including a possible third random draw.
"""

import argparse
import ctypes as C
from hashlib import sha256
from pathlib import Path
import struct
import sys

if sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from win_names import PE
from windows_math_probe import ORIGINAL_SHA256, bits
from windows_mutation_exp import TRIALS

# The original function keeps the distribution in RCX and the RNG handle in RDX.
# One compiler emitted a 28-byte adapter around StandardNormal::sample.
INLINE = (1530, "33a8cd32a187ab9b43634efd17c83049d51a4b40b15140bfe875d00a9ffcb6ae")
SPLIT = (729, "622c3c580e24d4d69570caa86d976c00bf65ae402351411fd177343dcc2606b2")
CURSOR = 0x110
HEAD, TAIL = 0x01144C50AEF9CBD3, 0xCBE83B7409762C78
# The first proposal either succeeds or retries once on the fast path.
OUTCOMES = {(4, 0xC0231DDBDA9C660B), (6, 0x40233C2FCF61371E)}


# One portable adapter build inlines the distribution but outlines the uniform draw.
# Check the whole body and its inputs without depending on the image layout.
COMPACT = (1281, "3c0aeaeeb7a87be2c6532d1b4c5808be3853ce3c9cf0a14949c3bc304ec12530")


# The split-register build takes mean, deviation and RNG in XMM0, XMM1 and R8.
SCALAR = (821, "f383e7e79495e16b663eccb22a05d35fbd1b7ba263dcf498ba5e782eddf3986a")
_TABLE = 257 * 8


def _normalized(image, entry, code, constants, operands):
    """Retain instruction bytes, loaded data and ordered COFF call targets."""
    body = bytearray(code)
    refs = bytearray()

    def address(offset):
        rel = struct.unpack_from("<i", code, offset)[0]
        body[offset : offset + 4] = bytes(4)
        return entry + offset + 4 + rel

    for off, n in constants:
        va = image.image_base + address(off)
        if n == _TABLE:
            va = image.u64(va)
        data = image.read(va, n) if va else None
        if not data or len(data) != n:
            raise ValueError("missing Normal::sample constant")
        refs.extend(data)
    calls = [address(off) for off in operands]
    text = image.sec(".text")
    labels = {pc: set() for pc in calls}
    for name, start, section, *_ in image.symbols():
        pc = text["vaddr"] + start
        if section == text["idx"] and pc in labels:
            labels[pc].add(name)
    for pc in calls:
        if len(labels[pc]) != 1:
            raise ValueError("ambiguous Normal::sample call")
        refs.extend(next(iter(labels[pc])).encode("ascii") + b"\0")
    return body + refs, calls


def compact_digest(image, entry, code):
    constants = (
        (0x6A, 8),
        (0x71, _TABLE),
        (0x7A, 16),
        (0x81, _TABLE),
        (0x8A, 8),
        (0x221, 8),
        (0x22A, 8),
        (0x233, 8),
        (0x486, 8),
    )
    operands = (
        0xF8,
        0x12F,
        0x13F,
        0x16A,
        0x1DF,
        0x1FF,
        0x243,
        0x282,
        0x294,
        0x32C,
        0x378,
        0x3B7,
        0x3CA,
        0x421,
        0x431,
        0x45C,
    )
    body, _ = _normalized(image, entry, code, constants, operands)
    return sha256(body).hexdigest()


def scalar_digest(image, entry, code, ends):
    constants = (
        (0x7F, 8),
        (0x86, _TABLE),
        (0x8F, 16),
        (0x96, _TABLE),
        (0x9F, 8),
        (0x236, 8),
        (0x23F, 8),
        (0x2AD, 8),
    )
    operands = (0x118, 0x14F, 0x15F, 0x185, 0x1F5, 0x218, 0x257, 0x267, 0x276, 0x28A)
    body, calls = _normalized(image, entry, code, constants, operands)
    # Both uniform draws run out of line. Check their RNG offsets and scaling too.
    if calls[6] != calls[7]:
        raise ValueError("unexpected Open01 call targets")
    for pc, size, scale in ((calls[4], 247, 0xEC), (calls[6], 260, 0xF9)):
        raw = image.read(image.image_base + pc, size)
        if ends.get(pc) != pc + size or not raw or len(raw) != size:
            raise ValueError("unknown uniform draw")
        helper, _ = _normalized(image, pc, raw, [(scale, 8)], (0x67, 0x9D, 0xAA, 0xCC))
        body.extend(helper)
    return sha256(body).hexdigest()


def check_scalar_caller(image, entry, ends):
    # Validate an independent caller with known parameters before using the ABI.
    text = image.sec(".text")
    [pc] = {
        text["vaddr"] + off
        for name, off, section, *_ in image.symbols()
        if section == text["idx"]
        and "23GraphwarObstacleManager18generate_obstacles" in name
    }
    start = pc + 0x5B
    raw = image.read(image.image_base + start, 31)
    if ends.get(pc, 0) < start + 31 or not raw or len(raw) != 31:
        raise ValueError("missing Normal::sample caller")

    def target(offset):
        return start + offset + 4 + struct.unpack_from("<i", raw, offset)[0]

    if (
        raw[:9] != bytes.fromhex("4889442420f20f1005")
        or raw[13:17] != bytes.fromhex("f20f100d")
        or raw[21:27] != bytes.fromhex("4c8d442420e8")
        or target(27) != entry
        or image.read(image.image_base + target(9), 8) != struct.pack("<d", 15.0)
        or image.read(image.image_base + target(17), 8) != struct.pack("<d", 7.0)
    ):
        raise ValueError("unexpected Normal::sample caller")


def player_entry(image):
    text = image.sec(".text")
    if image.machine != 0x8664 or not image.chars & 0x2000 or not text:
        raise ValueError("expected an x86-64 player DLL")
    methods = {}
    for name, off, section, *_ in image.symbols():
        if section != text["idx"] or "rand_distr" not in name:
            continue
        # Exclude callers whose generic argument names the distribution.
        tail = name.split("rand_distr", 1)[1]
        if "6sample" in tail and "Normal" in tail:
            methods.setdefault("StandardNormal" in tail, set()).add(text["vaddr"] + off)
    [entry] = methods[False]
    ends = dict(image.pdata_funcs())
    size = ends[entry] - entry
    code = image.read(image.image_base + entry, size)
    if (size, sha256(code[:112]).hexdigest()) == INLINE:
        return entry
    if size == COMPACT[0] and compact_digest(image, entry, code) == COMPACT[1]:
        return entry
    if size == SCALAR[0]:
        if scalar_digest(image, entry, code, ends) != SCALAR[1]:
            raise ValueError("unknown scalar Normal::sample")
        check_scalar_caller(image, entry, ends)
        return entry
    # Validate the wrapper, direct call target, and RNG access before calling.
    if (
        size != 28
        or code[:9] != bytes.fromhex("564883ec204889cee8")
        or code[13:] != bytes.fromhex("f20f594608f20f58064883c4205ec3")
    ):
        raise ValueError(f"unrecognized Normal::sample at {entry:#x}")
    [dest] = methods[True]
    inner = image.read(image.image_base + dest, 80)
    if (
        entry + 13 + struct.unpack_from("<i", code, 9)[0] != dest
        or (ends[dest] - dest, sha256(inner).hexdigest()) != SPLIT
    ):
        raise ValueError("unrecognized StandardNormal::sample")
    return entry


def sample(fn, draw, index, *, scalar=False):
    # Offset 13 is the actual call. 0 and 58 check both edges without a refill.
    if index not in (0, 13, 58):
        raise ValueError("outside the checked single-buffer cases")
    block = C.create_string_buffer(0x168 + 48)
    address = (C.addressof(block) + 31) & ~15
    storage = bytearray(0x168)
    struct.pack_into("<QQ", storage, 0, 3, 1)
    struct.pack_into("<Q", storage, CURSOR, index)
    struct.pack_into("<QQQ", storage, 0x10 + index * 4, HEAD, draw, TAIL)
    handle = C.c_void_p(address)
    pair = (C.c_double * 2)(0.0, 10.2)
    C.memmove(address, bytes(storage), len(storage))
    args = (pair[0], pair[1]) if scalar else (C.byref(pair),)
    result = bits(fn(*args, C.byref(handle)))
    actual = C.string_at(address, len(storage))
    (cursor,) = struct.unpack_from("<Q", actual, CURSOR)
    outcome = cursor - index, result
    struct.pack_into("<Q", storage, CURSOR, cursor)
    if (
        outcome not in OUTCOMES
        or actual != storage
        or handle.value != address
        or bytes(pair) != struct.pack("<dd", 0.0, 10.2)
        or C.string_at(address - 16, 16) + C.string_at(address + len(storage), 16)
        != bytes(32)
    ):
        raise ValueError(f"unexpected sample result or write for {draw:#x}: {outcome}")
    return outcome


def measure(path, original, control):
    image = PE(path)
    digest = sha256(image.data).hexdigest()
    if original:
        if digest != ORIGINAL_SHA256:
            raise ValueError("expected the original 2.0.60 x86-64 DLL")
        entry = 0x49BA0
    else:
        if digest == ORIGINAL_SHA256:
            raise ValueError("an original DLL cannot be counted as a player")
        entry = player_entry(image)
    print(f"image {path.name} {digest} sample={entry:#x}", flush=True)
    dll = C.CDLL(str(path.resolve()), winmode=0x1100)
    address = dll._handle + entry
    length = 28 if original else dict(image.pdata_funcs())[entry] - entry
    if C.string_at(address, length) != image.read(image.image_base + entry, length):
        raise ValueError("loaded entry does not match disk")
    scalar = not original and length == SCALAR[0]
    params = (C.c_double, C.c_double) if scalar else (C.c_void_p,)
    fn = C.CFUNCTYPE(C.c_double, *params, C.c_void_p)(address)
    rows = {}
    for cw in (0x027F, 0x037F, 0x037F, 0x027F):
        if control.x87_select(cw) != cw:
            raise RuntimeError("cannot set x87 precision")
        for draw, threshold in TRIALS:
            for index in (13, 0, 58):
                actual = sample(fn, draw, index, scalar=scalar)
                if control.x87_control_word() != cw:
                    raise RuntimeError("sample changed x87 precision")
                key = cw, draw
                if key not in rows:
                    print(
                        f"{cw:04x} draw={draw:016x} threshold={threshold:016x} words={actual[0]} result={actual[1]:016x}"
                    )
                if rows.setdefault(key, actual) != actual:
                    raise ValueError(f"inconsistent repeat or offset for {key}")
    if len(rows) != 8:
        raise ValueError("incomplete comparison")
    return rows


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--original", type=Path, required=True)
    p.add_argument("--x87", type=Path, required=True)
    p.add_argument("--player", type=Path)
    args = p.parse_args()
    if sys.platform != "win32" or C.sizeof(C.c_void_p) != 8:
        p.error("requires Windows x86-64")
    control = C.CDLL(str(args.x87.resolve()), winmode=0x1100)
    control.x87_control_word.argtypes = ()
    control.x87_select.argtypes = (C.c_uint16,)
    control.x87_select.restype = control.x87_control_word.restype = C.c_uint16
    incoming = control.x87_control_word()
    if incoming not in (0x027F, 0x037F):
        raise ValueError("adapter cannot restore the incoming precision")
    try:
        truth = measure(args.original, True, control)
        if args.player:
            player = measure(args.player, False, control)
            if player != truth:
                raise ValueError(
                    {
                        key: (truth[key], player[key])
                        for key in truth
                        if player[key] != truth[key]
                    }
                )
    finally:
        if control.x87_select(incoming) != incoming:
            raise RuntimeError("cannot restore x87 precision")
    print(
        f"PASS 8 cases per DLL, 3 offsets twice, player={bool(args.player)}, restored={incoming:04x}"
    )


if __name__ == "__main__":
    main()
