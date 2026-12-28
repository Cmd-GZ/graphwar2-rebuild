"""Read the *static* root slot and borrow sites of two pinned 2.0.60 ELFs.

No machine code runs and no guest state is mutated here. The census covers exact
memory displacements, not aliases, bulk copies, or a path feasibility proof.
"""

import argparse
from struct import unpack

import capstone as cs

from android_grid import symbols
from level_key_sites import ACTIONS, SITES, eq, linux_machine
from linux_oracle import REF_DIR
from module_container_oracle import AndroidOracle

NAMES = ("init", "ready", "process", "process_button_pressed", *ACTIONS)
LINUX = (
    (0x3A22F0, 0xB1E),
    (0x3A2E10, 0x26C8),
    (0x3A5760, 0x4F36),
    (0x3B0830, 0x4688),
    (0x5148A0, 0x161),
    (0x515590, 0x406),
    (0x5147B0, 0x40),
)
ROOT_SLOT = 0x1668
LOC = b"src/graphwar_root_node.rs"


def insn(i, op, args):
    eq((i.mnemonic, i.op_str), (op, args))


def rip(i):
    mem = i.operands[-1].mem
    eq((i.reg_name(mem.base), mem.index), ("rip", 0))
    return i.address + i.size + mem.disp


def locations(vm, ref, n):
    p, size, line, col = unpack("<QQII", vm.rd(ref, 24))
    eq((size, line, col), (len(LOC), (225, 226, 228)[n], 34))
    eq(vm.rd(p, size), LOC)
    return f"{ref:#x} {line}:{col}"


def arm_methods(vm):
    syms = symbols(vm)
    targets = {}
    for a, size, name in syms:
        tail = name.rsplit("::", 1)[-1]
        if ("graphwar_root_node::GraphwarRootNode" in name and tail in NAMES[:4]) or (
            "graphwar_backend::GraphwarBackend" in name and tail in ACTIONS
        ):
            eq(tail not in targets, True)
            targets[tail] = (a, size)
    eq(dict((a, s) for a, _, s in syms)[0x836C70], "core::cell::panic_already_borrowed")
    result = [targets[n] for n in NAMES]
    eq(tuple(a for a, _ in result[3:]), SITES["android"][0])
    return result


def inspect(vm, arm):
    methods = arm_methods(vm) if arm else LINUX
    decoder = (
        cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_LITTLE_ENDIAN)
        if arm
        else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    decoder.detail = True
    if not arm:
        control = next(decoder.disasm(vm.rd(0x3C30C1, 6), 0x3C30C1))
        eq(
            (control.mnemonic, rip(control), vm.rq(rip(control))),
            ("call", 0x9BAC98, 0x3C2530),
        )
    code, stores, counts = {}, [], []
    for a, size in methods:
        reads = 0
        end = a
        for i in decoder.disasm(vm.rd(a, size), a):
            eq(i.address, end)
            code[end] = i
            end += i.size
            for op in i.operands:
                if op.type != cs.CS_OP_MEM or op.mem.disp != ROOT_SLOT:
                    continue
                eq(op.mem.index, 0)
                if op.access & cs.CS_AC_WRITE:
                    eq(i.mnemonic, "str" if arm else "mov")
                    stores.append(i.address)
                else:
                    eq(
                        (i.mnemonic, op.access),
                        ("ldr" if arm else "mov", cs.CS_AC_READ),
                    )
                    reads += 1
        eq(end, a + size)
        counts.append(reads)
    eq(counts, [0, 9, 13, 44, 0, 0, 0])
    eq(stores, [0x39A430 if arm else 0x3A2AB2])
    print("Android" if arm else "Linux", "init store", hex(stores[0]), "reads", counts)
    if arm:
        insn(code[0x399DF4], "mov", "x21, x8")
        insn(code[stores[0]], "str", "x23, [x21, #0x1668]")
        insn(code[0x39C8C4], "mov", "x19, x0")
        insn(code[0x39DA88], "mov", "x0, x19")
        insn(code[0x39DA90], "bl", "#0x3a6d48")
        insn(code[0x3A6D80], "mov", "x19, x0")
    else:
        insn(code[0x3A2306], "mov", "r15, rdi")
        insn(code[stores[0]], "mov", "qword ptr [r15 + 0x1668], r13")
        insn(code[0x3A5771], "mov", "rbx, rdi")
        insn(code[0x3A6D77], "mov", "rdi, rbx")
        insn(code[0x3A6D7D], "call", "0x3b0830")
        insn(code[0x3B0865], "mov", "rbx, rdi")
    rejected = 0
    for j, (callee, _) in enumerate(methods[4:]):
        if arm:
            p = (0x3A8DAC, 0x3A8DDC, 0x3A8E04)[j]
            insn(code[p], "ldr", "x21, [x19, #0x1668]")
            insn(code[p + 4], "ldr", "x8, [x21, #0x10]")
            failed = code[p + 8].operands[1].imm
            insn(code[p + 8], "cbnz", f"x8, #{failed:#x}")
            insn(code[p + 12], "mov", "x8, #-1")
            insn(code[p + 16], "str", "x8, [x21, #0x10]")
            call = SITES["android"][2][j]
            insn(code[call - 4], "add", "x0, x21, #0x18")
            insn(code[call], "bl", f"#{callee:#x}")
            release = call + 4
            if j == 2:
                insn(code[release], "b", "#0x3aa0f0")
                release = 0x3AA0F0
            insn(code[release], "ldr", "x8, [x21, #0x10]")
            insn(code[release + 4], "add", "x8, x8, #1")
            insn(code[release + 8], "str", "x8, [x21, #0x10]")
            page = code[failed].operands[1].imm
            low = code[failed + 4].operands[2].imm
            insn(code[failed], "adrp", f"x0, #{page:#x}")
            insn(code[failed + 4], "add", f"x0, x0, #{low:#x}")
            insn(code[failed + 8], "bl", "#0x836c70")
            ref = page + low
        else:
            p = (0x3B2B31, 0x3B2B66, 0x3B2B8E)[j]
            insn(code[p], "mov", "r15, qword ptr [rbx + 0x1668]")
            insn(code[p + 7], "cmp", "qword ptr [r15 + 0x10], 0")
            failed = code[p + 12].operands[0].imm
            insn(code[p + 12], "jne", f"{failed:#x}")
            insn(code[p + 18], "mov", "qword ptr [r15 + 0x10], 0xffffffffffffffff")
            insn(code[p + 26], "lea", "rdi, [r15 + 0x18]")
            call = (0x3B2B5C, 0x3B2B84, 0x3B2BBA)[j]
            eq(
                (code[call].mnemonic, rip(code[call]), vm.rq(rip(code[call]))),
                ("call", 0x9BAA88 + 8 * j, callee),
            )
            insn(code[call + 6], "inc", "qword ptr [r15 + 0x10]")
            eq((code[failed].mnemonic, code[failed].op_str[:4]), ("lea", "rdi,"))
            ref = rip(code[failed])
            panic = code[failed + 7]
            eq(
                (panic.mnemonic, rip(panic), vm.rq(rip(panic))),
                ("call", 0x9BA6D0, 0x9252F0),
            )
        print(
            ACTIONS[j],
            "load/call/failure/location",
            hex(p),
            hex(call),
            hex(failed),
            locations(vm, ref, j),
        )
        # Rotate only the offline source attribution. Never write guest memory.
        try:
            locations(vm, ref, (j + 1) % 3)
        except AssertionError:
            rejected += 1
    eq(rejected, 3)
    print("rejected", rejected, "misattributed borrow locations")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    inspect(linux_machine(REF_DIR / "game/libgraphwarrust.so", True), False)
    inspect(AndroidOracle(), True)
