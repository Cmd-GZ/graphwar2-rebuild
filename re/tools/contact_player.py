#!/usr/bin/env python3
"""Compare Linux contact records and operation order with equal synthetic seeds.

The guest runs the original or compiled sort/retain path. Entries and keys
of table operations are observed, without replacing any of the operations.
--previous is a negative control for the older single-insert implementation.
"""

import argparse
from collections import Counter
from pathlib import Path
from struct import pack, unpack

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from capstone.x86 import X86_OP_MEM, X86_REG_RSP
from unicorn import UC_HOOK_CODE

import contact_order_oracle as contacts
from addr_probe import Ctx
from contact_sites import GROW, HASH, INSERT, SYMBOLS
from player_machine import ReleaseMachine, IP, SI, SP

CALCULATOR = "::GraphwarShotCalculator>::"
PREVIOUS = Counter({INSERT: 1240, HASH: 2056, GROW: 87})
EXPECTED = Counter({INSERT: 624, HASH: 2656, GROW: 87})


def stack_slot(insn, side):
    if insn.mnemonic == "mov":
        op = insn.operands[side]
        if (
            op.type == X86_OP_MEM
            and op.size == 8
            and op.mem.base == X86_REG_RSP
            and not op.mem.index
        ):
            return op.mem.disp
    return None


def player_sites(path, method, outer):
    ctx = Ctx(path)
    start, end = ctx.fde_extent(method or outer)
    assert start == (method or outer)
    dis = Cs(CS_ARCH_X86, CS_MODE_64)
    dis.detail = True
    code = list(dis.disasm(ctx.elf.read(start, end - start), start))
    # Both sort paths rejoin the n<2 fast path before TLS access.
    (order,) = (
        i
        for i in range(2, len(code) - 1)
        if code[i].mnemonic == "lea"
        and code[i].op_str.startswith("rdi, [rip + ")
        and code[i + 1].mnemonic == "call"
        and code[i - 1].mnemonic == "jae"
        and code[i - 2].mnemonic == "cmp"
        and code[i - 2].op_str.endswith(", 2")
    )
    sorted_pc = code[order].address
    if method:
        return method, None, sorted_pc, None

    # Inlined releases move the three words of the input Vec onto the
    # stack. The next IntoIter holds ptr, ptr, cap, ptr + 32 * retained.
    choices = []
    for i in range(max(0, order - 16), order - 5):
        slot = stack_slot(code[i], 1)
        if slot is None:
            continue
        slots = [stack_slot(code[i + j], 1 - j % 2) for j in range(6)]
        if slots == [slot, 32, slot + 8, 40, slot + 16, 48]:
            choices.append((i, slot))
    ((head, source),) = choices
    tail = next(
        k
        for k in range(order, len(code) - 4)
        if [stack_slot(x, 0) for x in code[k : k + 4]] == [80, 96, 88, 104]
        and any(
            x.mnemonic == "shl" and x.op_str.endswith(", 5") for x in code[k - 3 : k]
        )
    )
    return code[head].address, code[tail + 4].address, sorted_pc, source


# Start, stop after dropping the set, sorted, Vec input/output slots, and
# call targets. The 1.80 builds use merge_sort before retaining contacts.
SITES = {
    48: (0x1AA11E, 0x1AA535, 0x1AA16D, 0x140, 0x170, 0x1E8290, 0xF88F0, 0x8D580),
    50: (0x22716E, 0x22740E, 0x2271BF, 0x140, 0x170, 0x210830, 0x176430, 0x91F50),
    60: (0x3C4876, 0x3C4BDB, 0x3C48B9, 0x130, 0x180, INSERT, HASH, GROW),
}


class ContactMachine(ReleaseMachine):
    def __init__(self, version, path=None):
        super().__init__(version, path)
        if self.original:
            (
                self.start,
                self.end,
                order,
                self.source,
                self.result,
                insert,
                lookup,
                grow,
            ) = SITES[version]
            targets = {INSERT: insert, HASH: lookup, GROW: grow}
        else:
            targets = {k: self.pick(SYMBOLS[k]) for k in (INSERT, HASH, GROW)}
            suffix = CALCULATOR + "remove_duplicate_hits"
            method = (
                self.pick(suffix)
                if any(name.endswith(suffix) for _, name in self.symbols)
                else None
            )
            outer = self.pick(CALCULATOR + "calculate_shot_results")
            self.start, self.end, order, self.source = player_sites(path, method, outer)
        self.uc.hook_add(UC_HOOK_CODE, self.sorted, begin=order, end=order)
        self.events = []
        for role, pc in targets.items():
            self.uc.hook_add(UC_HOOK_CODE, self.observe, role, begin=pc, end=pc)

    def sorted(self, uc, pc, size, user):
        assert self.ordered is None
        self.ordered = contacts.read(self, self.ptr, self.n, self.n)

    def observe(self, uc, pc, size, role):
        arg = uc.reg_read(SI)
        key = (
            self.u32(arg)
            if role == HASH
            else arg & 0xFFFFFFFF
            if role == INSERT
            else None
        )
        self.events.append((role, key))

    def execute(self, records):
        self.events.clear()
        self.ordered = None
        n = self.n = len(records)
        p = self.ptr = contacts.buffer(self, b"".join(records))
        vec = pack("<QQQ", n, p, n)
        if self.end is None:
            arg, out = self.alloc(24), self.alloc(24)
            self.wr(arg, vec)
            self.invoke(self.start, out, arg)
        else:
            sp = self.STACK_BASE + self.STACK_SIZE - 0x2000
            self.uc.reg_write(SP, sp)
            self.wr(sp + self.source, vec)
            self.uc.emu_start(self.start, self.end, timeout=3000000, count=10000000)
            assert self.uc.reg_read(IP) == self.end and self.uc.reg_read(SP) == sp
            if self.original:
                out = sp + self.result
        if self.original or self.end is None:
            cap, ptr, used = unpack("<QQQ", self.rd(out, 24))
            assert (cap, ptr) == (n, p)
        else:
            a, b, cap, end = unpack("<QQQQ", self.rd(sp + 0x50, 32))
            assert (a, b, cap) == (p, p, n) and (end - p) % 32 == 0
            used = (end - p) // 32
        assert self.ordered is not None and not self.blocks
        kept = contacts.read(self, p, n, used)
        assert sorted(contacts.markers(self.ordered, records)) == list(range(n))
        assert len(set(contacts.markers(kept, records))) == used
        return (self.ordered, kept), tuple(self.events)


def sample(machine):
    rows = {}
    for name, events in contacts.cases():
        records = [contacts.record(item, i) for i, item in enumerate(events)]
        assert name not in rows
        rows[name] = machine.execute(records)
    return rows


def counts(rows):
    return Counter(op for _, log in rows.values() for op, _ in log)


def compare(ref, player, previous):
    actual = sample(player)
    assert ref.keys() == actual.keys()
    differences = []
    for name, (data, trace) in ref.items():
        assert actual[name][0] == data, ("sorted or retained bytes", name)
        if actual[name][1] != trace:
            differences.append(name)
    assert counts(actual) == (PREVIOUS if previous else EXPECTED), counts(actual)
    assert len(differences) == (22 if previous else 0), differences
    label = "previous" if previous else "player"
    shape = "standalone" if player.end is None else "inline"
    print(
        label,
        shape,
        hex(player.start),
        f"records match {len(ref)}, call/key differences {len(differences)}",
    )


def main():
    if not __debug__:
        raise SystemExit("Assertions must be enabled")
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--player", action="append", type=Path, required=True)
    ap.add_argument("--previous", action="append", type=Path, default=[])
    ap.add_argument(
        "--history",
        action="store_true",
        help="also require the Linux .48 and .50 releases",
    )
    args = ap.parse_args()
    ref = sample(ContactMachine(60))
    assert len(ref) == 26 and counts(ref) == EXPECTED
    assert sum(len(data[1]) for data, _ in ref.values()) == 787 * 32
    print(
        "Linux reference",
        dict(
            inserts=EXPECTED[INSERT], hash_calls=EXPECTED[HASH], growths=EXPECTED[GROW]
        ),
    )
    if args.history:
        for version in (48, 50):
            assert sample(ContactMachine(version)) == ref, version
            print(f"Linux 2.0.{version}: all records and operation keys match")
    else:
        print("Linux 2.0.48 and 2.0.50 not requested")
    for files, previous in [(args.player, False), (args.previous, True)]:
        for path in files:
            compare(ref, ContactMachine(None, path), previous)


if __name__ == "__main__":
    main()
