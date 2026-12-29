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

# The direct function keeps the distribution in RCX and the RNG handle in RDX.
# One compiler emitted a 28-byte adapter around StandardNormal::sample.
INLINE = (1530, "33a8cd32a187ab9b43634efd17c83049d51a4b40b15140bfe875d00a9ffcb6ae")
SPLIT = (729, "622c3c580e24d4d69570caa86d976c00bf65ae402351411fd177343dcc2606b2")
CURSOR = 0x110
HEAD, TAIL = 0x01144C50AEF9CBD3, 0xCBE83B7409762C78
# The first proposal either succeeds or retries once on the fast path.
OUTCOMES = {(4, 0xC0231DDBDA9C660B), (6, 0x40233C2FCF61371E)}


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


def sample(fn, draw, index):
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
    result = bits(fn(C.byref(pair), C.byref(handle)))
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
    if C.string_at(address, 28) != image.read(image.image_base + entry, 28):
        raise ValueError("loaded entry does not match disk")
    fn = C.CFUNCTYPE(C.c_double, C.c_void_p, C.c_void_p)(address)
    rows = {}
    for cw in (0x027F, 0x037F, 0x037F, 0x027F):
        if control.x87_select(cw) != cw:
            raise RuntimeError("cannot set x87 precision")
        for draw, threshold in TRIALS:
            for index in (13, 0, 58):
                actual = sample(fn, draw, index)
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
