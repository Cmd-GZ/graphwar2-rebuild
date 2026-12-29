"""Check ownership of the DiffEq incumbent before Win64 and Android read time.

Run both workers from entry to the first Instant::now, before it returns.
Supply import shims, a non-reusing allocator, a thread RNG and synthetic tables.
"""

import argparse
import gc
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86

from bot_candidate_copy import Android, Windows
from crossarch_emu import STACK, STACK_SZ
from guest_random import attach, cursor
from windows_evolution import B

# Lookup result, random creation stages, existing input, common join, allocation,
# copy, drop of source, first clock. Windows addresses are RVAs.
SITES = {
    Android: (
        0x413E74,
        0x413E80,
        0x413E90,
        0x413EB4,
        0x413EF0,
        0x413F04,
        0x413F2C,
        0x413F4C,
        0x413F6C,
        0x413F84,
    ),
    Windows: (
        0x139774,
        0x139784,
        0x139798,
        0x1397D1,
        0x139813,
        0x139823,
        0x13987D,
        0x13989B,
        0x1398E6,
        0x139909,
    ),
}


def observe(cls, seed, initial, move=False):
    vm = cls()
    a64 = cls is Android
    base = 0 if a64 else B
    regs = [arm.UC_ARM64_REG_X0 + i for i in range(3)] if a64 else vm.ARGS[:3]
    spreg = arm.UC_ARM64_REG_SP if a64 else x86.UC_X86_REG_RSP
    vm.freed = set()
    sources, prev = vm.inputs(
        dict(
            origin=(0.0, 0.0),
            target=(1.0, 0.0, 0.45),
            air=False,
            flip=False,
            previous=[],
            initial=initial,
        )
    )
    rng, core = attach(vm, 0x6C7FF8 if a64 else B + 0x4AFC20, a64, seed)
    before = vm.rd(rng, 0x168)
    missing = initial is None
    trace = []
    src = dst = limit = length = result = payload = parent = None

    def live(ptr, n):
        if a64:
            assert ptr not in vm.freed and vm.sizes[ptr] == n
        else:
            assert vm.allocations[ptr] == (n, 8)

    def hook(uc, pc, size, tag):
        nonlocal src, dst, limit, length, result, payload, parent
        trace.append(tag)
        sp = uc.reg_read(spreg)
        old = sp + (0x70 if a64 else 0x160)
        new = sp + (0x90 if a64 else 0x110)
        args = tuple(map(uc.reg_read, regs))
        if tag == "Q":
            assert (vm.rq(old) == 1 << 63) == missing
            if not missing:
                parent = vm.rd(old, 24)
        elif tag == "F":
            assert args[0] == sp + (0x140 if a64 else 0xE0)
        elif tag == "J":
            if missing:
                parent = vm.rd(sp + (0x140 if a64 else 0xE0), 24)
            assert parent == vm.rd(old, 24)
            limit, src, length = unpack("<3Q", vm.rd(old, 24))
            assert 0 <= length <= limit < 2000
            if length:
                live(src, limit * 16)
                payload = vm.rd(src, length * 16)
            else:
                assert not missing and (limit, src) == (0, 8)
            if move:
                # Counterfactual in the guest only: directly move the random
                # vector to the incumbent and skip both its copy and drop.
                assert missing and length and limit == length
                vm.wr(new, vm.rd(old, 24) + bytes(24))
                ip = arm.UC_ARM64_REG_PC if a64 else x86.UC_X86_REG_RIP
                uc.reg_write(ip, base + SITES[cls][-1])
        elif tag == "A":
            assert args[:2] == (length * 16, 8)
            live(src, limit * 16)
        elif tag == "C":
            dst = args[0]
            assert dst != src and args[1:] == (src, length * 16)
            live(src, limit * 16)
            live(dst, length * 16)
        elif tag == "D":
            assert args == (src, limit * 16, 8)
            live(src, limit * 16)
            assert vm.rd(src, length * 16) == vm.rd(dst, length * 16) == payload
        elif tag == "T":
            if length:
                assert vm.rq(new + 8) != src, "moved source at first clock"
                assert src in vm.freed if a64 else src not in vm.allocations
                live(dst, length * 16)
                assert vm.rd(dst, length * 16) == payload
            assert unpack("<3Q", vm.rd(new, 24)) == (length, dst or 8, length)
            result = vm.tokens_out(new)

    for key, pc in zip("QRMFSJACDT", SITES[cls], strict=True):
        vm.uc.hook_add(UC_HOOK_CODE, hook, key, base + pc, base + pc)
    tail = (*sources, 1, 0, prev)
    if a64:
        vm.wr(STACK + STACK_SZ - 0x2000, pack("<9Q", *tail))
        vm.call(
            0x4AFEF0, (0, 0, 7, 101, 1, 2, 5, 15), stop_at=0x80B0E0, max_steps=2_000_000
        )
        assert vm.uc.reg_read(arm.UC_ARM64_REG_PC) == 0x80B0E0
        assert vm.uc.reg_read(arm.UC_ARM64_REG_LR) == SITES[cls][-1] + 4
    else:
        for reg, v in zip(vm.ARGS, (0, 0, 7, 101), strict=True):
            vm.uc.reg_write(reg, v)
        vm.uc.reg_write(spreg, vm.SP)
        vm.wq(vm.SP, vm.END)
        vm.wr(vm.SP + 40, pack("<13Q", 1, 2, 5, 15, *tail))
        vm.uc.emu_start(vm.entry, B + 0x12F2D10, count=2_000_000)
        assert vm.uc.reg_read(x86.UC_X86_REG_RIP) == B + 0x12F2D10
        assert vm.rq(vm.uc.reg_read(spreg)) == B + SITES[cls][-1] + 5
    expected = ("QRMF" if missing else "QS") + "J" + ("ACD" if length else "") + "T"
    assert "".join(trace) == expected, trace
    if not missing:
        assert vm.rd(rng, 0x168) == before
        assert result == [
            tag if tag != 17 else f"{unpack('<Q', pack('<d', value))[0]:016x}"
            for tag, value in initial
        ]
    return expected, limit, length, cursor(vm, rng, core) if missing else 0, result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.parse_args()
    if not __debug__:
        ap.error("keep guest assertions enabled")
    reverse = bytes(reversed(range(32)))
    exact = b":" * 32
    for seed, initial, counts in (
        (reverse, None, (16, 14, 29)),
        (bytes(range(32)), None, (16, 3, 22)),
        (exact, None, (4, 4, 9)),
        (reverse, [], (0, 0, 0)),
        (reverse, [(3, 0.0), (17, 3.0), (17, 3.0)], (3, 3, 0)),
    ):
        pair = [observe(cls, seed, initial) for cls in SITES]
        assert pair[0] == pair[1] and pair[0][1:4] == counts, pair
        print(*pair[0])
        gc.collect()
    for cls in SITES:
        try:
            observe(cls, exact, None, move=True)
        except AssertionError as error:
            if str(error) != "moved source at first clock":
                raise
        else:
            raise AssertionError("accepted a direct move")
    print("PASS 10 workers up to the first clock, 2 direct moves rejected")


if __name__ == "__main__":
    main()
