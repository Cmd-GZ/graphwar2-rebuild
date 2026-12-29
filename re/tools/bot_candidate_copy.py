"""Trace a parent and a child from the pinned Windows/Android workers to send.

Use the real simplifier, mutation, zero parser, both score passes and sort.
Imports, allocation, thread RNG and time are supplied by the offline guests.
A changed address after mutation is specific to the non-reusing guest heap.
"""

import argparse
import json
from struct import pack, unpack

from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86

from crossarch_emu import STACK, STACK_SZ
from guest_random import attach, cursor
from function_ingress import windows_setup
from module_container_oracle import AndroidOracle
from windows_evolution import B, Board, REFERENCE, Worker


class Android(Board, AndroidOracle):
    hash_key = 0x3EC7F0

    def owned(self, ptr, size, align):
        assert self.sizes[ptr] == size and ptr % align == 0

    def _do_import(self, name):
        if name in ("free", "realloc"):
            self.freed.add(self.uc.reg_read(arm.UC_ARM64_REG_X0))
        return super()._do_import(name)

    def run(self, row):
        self.freed = set()
        sources, previous = self.inputs(row)
        rng, core = attach(self, 0x6C7FF8, True, bytes(row["key"]))
        assert self.invoke(0x4593B8) == row["first"]

        def clock(uc, pc, *_):
            uc.reg_write(arm.UC_ARM64_REG_X0, 123 if pc == 0x80B0E0 else 0)
            uc.reg_write(arm.UC_ARM64_REG_X1, 0)
            uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(arm.UC_ARM64_REG_LR))

        for pc in (0x80B0E0, 0x80B0E8):
            self.uc.hook_add(UC_HOOK_CODE, clock, begin=pc, end=pc)
        self.wr(STACK + STACK_SZ - 0x2000, pack("<9Q", *sources, 0, 0, previous))
        self.call(
            0x4AFEF0,
            (0, 0, 7, 101, 1, 1, 2, row["limit"]),
            stop_at=0x42A868,
            max_steps=80000000,
        )
        assert self.uc.reg_read(arm.UC_ARM64_REG_PC) == 0x42A868
        assert self.uc.reg_read(arm.UC_ARM64_REG_LR) == 0x4AFFD4
        return self.population(self.uc.reg_read(arm.UC_ARM64_REG_X1)), cursor(
            self, rng, core
        ) - 2


class Windows(Worker):
    def __init__(self):
        super().__init__(self)

    def attach_math(self, vm):
        windows_setup(vm)


# Root simplify, memcpy, mutation, length comparison, parse "0", discard,
# coarse score, release of prepared argument, release of unmutated simplified value.
SITES = {
    Android: (
        (
            0x412D04,
            0x412D5C,
            None,
            0x412D6C,
            0x412DA4,
            0x412DBC,
            0x412F0C,
            0x412F6C,
            0x412F8C,
        ),
        (
            0x412FBC,
            0x413020,
            0x413038,
            0x413048,
            0x413080,
            0x413098,
            0x4131C4,
            0x413228,
            0x41324C,
        ),
    ),
    Windows: (
        (
            0x137F79,
            0x138001,
            None,
            0x138026,
            0x138073,
            0x13808D,
            0x138270,
            0x13830A,
            0x138340,
        ),
        (
            0x1383C1,
            0x138434,
            0x13845A,
            0x13846F,
            0x1384BC,
            0x1384E0,
            0x138676,
            0x138710,
            0x13874D,
        ),
    ),
}


def observe(cls, row):
    vm = cls()
    a64 = cls is Android
    base = 0 if a64 else B
    spreg = arm.UC_ARM64_REG_SP if a64 else x86.UC_X86_REG_RSP
    regs = [arm.UC_ARM64_REG_X0 + i for i in range(3)] if a64 else vm.ARGS[:3]
    seq, lengths, moved, scores, parses = [], [], [], [], []
    original = duplicate = prepared = candidate = payload = None

    def vec(addr):
        return unpack("<QQQ", vm.rd(addr, 24))

    def live(buf):
        cap, p, n = buf
        assert 0 < n <= cap
        if a64:
            assert p not in vm.freed and vm.sizes[p] == cap * 16
        else:
            assert vm.allocations[p] == (cap * 16, 8)

    def release(buf, args):
        live(buf)
        assert args == (buf[1], buf[0] * 16, 8)

    def site(uc, pc, size, key):
        nonlocal original, duplicate, prepared, candidate, payload
        i, name = key
        seq.append(name)
        sp = uc.reg_read(spreg)
        args = tuple(map(uc.reg_read, regs))
        source = sp + (0xD8 if a64 else 0xE0)
        raw = sp + (0xF0 if a64 else 0x80)
        argument = sp + (0x90 if a64 else 0x30)
        if name == "S":
            assert args[0] == source and vm.rq(args[2]) == 0
            return
        if name == "C":
            original = vec(source)
            dest, src, n = args
            assert src == original[1] and src != dest and n == 16 * original[2]
            duplicate = (n // 16, dest, n // 16)
            live(duplicate)
            payload = vm.rd(src, n)
        live(original)
        assert vec(source) == original and vm.rd(original[1], len(payload)) == payload
        if name in "ML" and (name == "M" or i == 0):
            assert vec(argument if i else raw) == duplicate
            assert vm.rd(duplicate[1], len(payload)) == payload
            if name == "M":
                assert args[1 if a64 else 2] == argument
        if name == "L":
            candidate = vec(raw)
            live(candidate)
            assert candidate[1] != original[1]
            lengths.append(candidate[2])
            moved.append(candidate[1] != duplicate[1])
        if name == "Z":
            cap, p, n = vec(args[0 if a64 else 1])
            assert cap == n == 1 and vm.rd(p, n) == b"0"
        if name == "D":
            release(candidate, args)
        if name == "F":
            if lengths[-1] > row["limit"]:
                candidate = vec(raw)
                assert vm.tokens_out(raw) == ["0000000000000000"]
            live(candidate)
            prepared = vec(argument)
            live(prepared)
            assert (
                args[2] == argument
                and len({original[1], candidate[1], prepared[1]}) == 3
            )
        if name == "P":
            release(prepared, args)
            assert vec(vm.rq(sp + (0x68 if a64 else 0xC0)) + 48 * i) == candidate
        if name == "R":
            release(original, args)
            assert prepared[1] in vm.freed if a64 else prepared[1] not in vm.allocations
            live(candidate)

    for index, pcs in enumerate(SITES[cls]):
        for tag, pc in zip("SCMLZDFPR", pcs, strict=True):
            if pc:
                vm.uc.hook_add(UC_HOOK_CODE, site, (index, tag), base + pc, base + pc)

    def calls(uc, pc, size, collection):
        ret = uc.reg_read(arm.UC_ARM64_REG_LR) if a64 else vm.rq(uc.reg_read(spreg))
        collection.append(ret - base - (4 if a64 else 5))

    for dst, collection in (
        (0x411DDC if a64 else 0x136E10, scores),
        (0x446C4C if a64 else 0x2EAD0, parses),
    ):
        vm.uc.hook_add(UC_HOOK_CODE, calls, collection, base + dst, base + dst)
    result, words = vm.run(row)
    assert scores == [pcs[6] for pcs in SITES[cls]] + [0x41341C if a64 else 0x138971]
    assert parses == [
        pcs[4] for pcs, n in zip(SITES[cls], lengths, strict=True) if n > row["limit"]
    ]
    assert len(result) == 1 and len(lengths) == 2
    expected = "".join(
        ("SCM" if i else "SC") + "L" + ("ZD" if n > row["limit"] else "") + "FPR"
        for i, n in enumerate(lengths)
    )
    assert "".join(seq) == expected, seq
    assert original[1] in vm.freed if a64 else original[1] not in vm.allocations
    return lengths, moved, expected, words, result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if not __debug__:
        raise SystemExit("assertions required")
    row = json.loads(REFERENCE.read_text().splitlines()[0])
    assert row["name"] == "cold" and not row["mode"] and row["generations"] == 1
    row.update(slots=1, per=2, previous=[[[3, 0.0]] * 3 + [[0, 0.0]] * 4])
    for label, limit, sizes, draws in (
        ("both", 5, [7, 13], 17),
        ("child", 7, [7, 13], 17),
        ("equal", 13, [7, 13], 17),
        ("room", 100, [7, 13], 17),
        ("parent", 5, [7, 1], 27),
        ("constant", 1, [1, 1], 6),
    ):
        if label == "parent":
            row.update(key=[0] * 32, first=6050961064690644123)
        elif label == "constant":
            row.update(
                key=[3] * 32, first=18405794169770496134, previous=[[[17, 3.25]]]
            )
        row.update(limit=limit)
        pair = [observe(cls, row) for cls in (Android, Windows)]
        assert pair[0] == pair[1], pair
        lengths, moved, sequence, words, _ = pair[0]
        assert (
            lengths == sizes
            and moved == [False, label != "constant"]
            and words == draws
        )
        print(label, limit, lengths, moved, sequence, words)
    print("PASS Android + Win64: 12 workers, 24 coarse scores, 12 fine scores")


if __name__ == "__main__":
    main()
