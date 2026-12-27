"""Positive call-site checks. This scans direct calls; it makes no negative GOT claims."""

from pathlib import Path
from functools import partial
import argparse
import struct
import re
import capstone as cs
import parser_boundaries as pb
from parser_boundaries import REF, check


def inspect(tag, u, pcs, *, a64=False, win=False, previous=False, expect=0):
    if tag not in ("linux", "android") and str(tag).endswith(".so"):
        check(a64, tag)
    target = pcs["simplify_recursive"]
    calls = []
    for base, end, _ in u.mem_regions():
        if not base <= target <= end:
            continue
        image = bytes(u.mem_read(base, end - base + 1))
        if a64:
            for m in re.finditer(b"[\x94-\x97]", image):
                i = m.start() - 3
                if i < 0 or (i + base) % 4:
                    continue
                code = struct.unpack_from("<I", image, i)[0]
                imm = ((code & 0x3FFFFFF) ^ 0x2000000) - 0x2000000
                if base + i + 4 * imm == target:
                    calls.append(base + i)
        else:
            for m in re.finditer(b"\xe8", image):
                i = m.start()
                if (
                    i + 5 <= len(image)
                    and base + i + 5 + struct.unpack_from("<i", image, i + 1)[0]
                    == target
                ):
                    calls.append(base + i)
    inner = [a for a in calls if target <= a < target + 0x900]
    outer = [a for a in calls if a not in inner]
    print(
        tag,
        hex(target),
        "internal",
        *[hex(i) for i in inner],
        "external",
        *[hex(i) for i in outer],
        flush=True,
    )
    check(len(inner) == 3, (tag, inner))
    check(len(outer) == (5 if win else 4), (tag, "direct outer", outer))
    if win:
        wrapper = {"early2026": 0x180094640, "2.0.60": 0x18002F520}[tag]
        check(wrapper + 0x16 == outer[0], tag)
        check(
            u.mem_read(wrapper, 22)
            == bytes.fromhex(
                "56 48 83 ec 30 48 89 ce 48 c7 44 24 28 00 00 00 00 4c 8d 44 24 28"
            ),
            tag,
        )
        check(
            u.mem_read(wrapper + 27, 9) == bytes.fromhex("48 89 f0 48 83 c4 30 5e c3"),
            tag,
        )
        print(tag, "wrapper", hex(wrapper), "rcx out, rdx unchanged, r8 stack cursor 0")
    if a64:
        md = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        for a in outer:
            rows = list(md.disasm_lite(bytes(u.mem_read(a - 16, 20)), a - 16))
            check(
                len(rows) == 5
                and rows[0][2] in ("stur", "str")
                and rows[0][3].startswith("xzr, "),
                rows,
            )
            check(rows[4][2] == "bl", rows)
            expected_args = ["x8", "x0", "x1"] if expect else ["x0", "x1", "x2"]
            check([r[3].split(",")[0] for r in rows[1:4]] == expected_args, rows)
            check(all(r[2] in ("sub", "add") for r in rows[1:4]), rows)
            reg, offset = rows[3][3].split(", ")[1:]
            offset = int(offset[1:], 0) * (-1 if rows[3][2] == "sub" else 1)
            check(rows[0][3] == f"xzr, [{reg}, #{offset:#x}]", rows)
            print(hex(a), " ".join(i[2] + " " + i[3] for i in rows))
    if tag == "linux":
        check(outer == [0x51B993, 0x51BDD7, 0x51D3C5, 0x51E564], outer)
    if tag == "android":
        check(outer == [0x412D04, 0x412FBC, 0x413FDC, 0x414C8C], outer)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--arm-x0", type=Path, action="append", default=[])
    p.add_argument("--arm-x8", type=Path, action="append", default=[])
    opts = p.parse_args()
    if not __debug__:
        p.error("Run without -O for the image readers")
    players = opts.arm_x0 + opts.arm_x8
    check(len(players) == len({x.resolve(strict=True) for x in players}), "duplicate player")
    pb.elf(REF / "game/libgraphwarrust.so", "linux", token_probe=inspect)
    pb.elf(
        REF / "steam/android-2.0.60/libgraphwarrust.so", "android", token_probe=inspect
    )
    for version in pb.WIN:
        pb.windows(
            REF / f"windows/graphwarrust-{version}.dll", version, token_probe=inspect
        )
    pb.mac(token_probe=inspect)
    for files, n in ((opts.arm_x8, 8), (opts.arm_x0, 0)):
        for lib in files:
            check(lib.suffix == ".so", lib)
            pb.elf(lib, str(lib), token_probe=partial(inspect, expect=n))


if __name__ == "__main__":
    main()
