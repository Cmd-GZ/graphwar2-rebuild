#!/usr/bin/env python3
"""Check request_remove_player in five original 2.0.60 images, without executing them.

Addresses are ELF VAs, preferred PE VAs or Mach-O slice VAs. b denotes the
incoming Player RefCell count. The observable stores do not distinguish one
source-level guard from two adjacent guards optimized into the same code.

Outside Setup, the request returns before module lookup. An empty table
restores b immediately after the first b+1 store. A nonempty table calls
hash_one, writes b+1 again on both hit and miss, scans the unsigned minimum
connection ID and restores b. Only a hit unequal to that minimum emits Q72
(BanConnectionRequest). Both paths append the player ID before emitting Q14
(EntityRemoved). This checks normal control flow and four cold panic edges.
"""

import argparse
from collections.abc import Callable
from dataclasses import dataclass
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64
from capstone.x86 import X86_REG_RIP
from itch_reference import require
from loc_xrefs import KNOWN_SHA256, parse_eh_frame
from macos_symbols import Mach, slices
from name_bridge import Elf
from platform_source_sites import ANDROID, LINUX, pinned
from win_names import PE, find_locations
from windows_pe_check import DEFAULT_DLL, ORIGINAL_SHA256

SOURCE = "src/graphwar_game_state_manager.rs"
ANDROID_SHA = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
# In branch-site order. The two mutable-borrow failures are on the queue.
LOC = [(334, 117), (335, 59), (340, 42), (554, 26)]
PANIC = ["unwrap", "read", "write", "write"]
LEGACY = {
    "entry": "_ZN12graphwarrust27graphwar_game_state_manager24GraphwarGameStateManager21request_remove_player17h",
    "get": "_ZN12graphwarrust25graphwar_module_container23GraphwarModuleContainer13get_module_wk17h",
    "hash": "_ZN4core4hash11BuildHasher8hash_one17h",
    "send": "_ZN12graphwarrust20graphwar_event_queue18GraphwarEventQueue9add_event17h",
}
CORE = {
    "unwrap": "4core6option13unwrap_failed",
    "read": "4core4cell30panic_already_mutably_borrowed",
    "write": "4core4cell22panic_already_borrowed",
}
MAC = {
    "entry": "<graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager>::request_remove_player",
    "get": (
        "<graphwarrust::graphwar_module_container::GraphwarModuleContainer>::get_module_wk::"
        "<graphwarrust::graphwar_player_manager::GraphwarPlayerManager>"
    ),
    "hash": "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&u32>",
    "send": "<graphwarrust::graphwar_event_queue::GraphwarEventQueue>::add_event",
    "unwrap": "core::option::unwrap_failed",
    "read": "core::cell::panic_already_mutably_borrowed",
    "write": "core::cell::panic_already_borrowed",
}
# Entry, first b+1, empty b, nonempty b+1, nonempty b, hash_one.
PINS = {
    "linux": (0x475590, 0x4755E8, 0x47569E, 0x4756AD, 0x47575A, 0x47DEC0),
    "android": (0x4AB7A8, 0x4AB80C, 0x4AB8BC, 0x4AB8CC, 0x4AB978, 0x3EC7F0),
    "windows": (
        0x18005A750,
        0x18005A7AA,
        0x18005A865,
        0x18005A870,
        0x18005A91D,
        0x1800664F0,
    ),
    "mac-x64": (0x185E50, 0x185EAA, 0x185F65, 0x185F74, 0x18602E, 0x137410),
    "mac-arm": (0x8C49C, 0x8C4FC, 0x8C5B0, 0x8C5BC, 0x8C664, 0x114300),
}


@dataclass
class Image:
    name: str
    entry: int
    body: bytes
    roles: dict
    location: Callable
    got: dict
    read: Callable


def named(rows):
    roles = {}
    for pc, sym in rows:
        for role, prefix in LEGACY.items():
            if sym.startswith(prefix):
                roles[pc] = role
        for role, suffix in CORE.items():
            if sym.endswith(suffix):
                roles[pc] = role
    (entry,) = [pc for pc, role in roles.items() if role == "entry"]
    return entry, roles


def specimens():
    for name, path, digest in [
        ("linux", LINUX, KNOWN_SHA256),
        ("android", ANDROID, ANDROID_SHA),
    ]:
        elf = pinned(Elf(path), digest)
        if name == "linux":
            entry = 0x475590
            roles = {
                0x46D8C0: "get",
                0x47DEC0: "hash",
                0x3D3530: "send",
                0x925410: "unwrap",
                0x925320: "read",
                0x9252F0: "write",
            }
            va, off, n = elf.sec[".eh_frame"]
            size = dict(parse_eh_frame(elf.data[off : off + n], va))[entry]
            got = {a: dest for a, (kind, dest) in elf.relocs().items() if kind == 8}
            require(got[0x9BAC98] == 0x3C2530, "Linux RELATIVE control")
        else:
            symbols = elf.func_symbols()
            entry, roles = named((pc, n) for n, pc, _ in symbols)
            (size,) = [sz for _, pc, sz in symbols if pc == entry]
            got = {}
        va, off, _ = elf.sec[".text"]

        def read(pc, size, data=elf.data, delta=off - va):
            return data[pc + delta : pc + delta + size]

        yield Image(
            name, entry, read(entry, size), roles, elf.locations().get, got, read
        )

    pe = pinned(PE(DEFAULT_DLL), ORIGINAL_SHA256)
    text, base = pe.sec(".text"), pe.image_base
    entry, roles = named(
        (base + text["vaddr"] + off, n)
        for n, off, sec, *_ in pe.symbols()
        if sec == text["idx"]
    )
    size = dict(pe.pdata_funcs())[entry - base] - (entry - base)
    reloc = {pc for kind, pc in pe.relocs() if kind == 10}
    loc = {a: v for a, v in find_locations(pe, verbose=False).items() if a in reloc}
    yield Image("windows", entry, pe.read(entry, size), roles, loc.get, {}, pe.read)

    for (
        arch,
        raw,
    ) in slices().items():  # Verifies the universal library SHA before slicing.
        mach = Mach(arch, raw, extra_crates=(b"panic_already_", b"unwrap_failed"))
        entry = mach.one(MAC["entry"])
        roles = {mach.one(sym): role for role, sym in MAC.items()}

        def location(slot, data=raw):
            ptr, n, line, col = struct.unpack_from("<QQII", data, slot)
            require(n == len(SOURCE), "Mach-O source length")
            return data[ptr : ptr + n].decode("ascii"), line, col

        yield Image(
            "mac-arm" if arch == "arm64" else "mac-x64",
            entry,
            mach.span(entry),
            roles,
            location,
            {},
            lambda pc, n, data=raw: data[pc : pc + n],
        )


class Probe:
    def __init__(self, image):
        self.image = image
        self.arm = image.name in ("android", "mac-arm")
        md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if self.arm else Cs(CS_ARCH_X86, CS_MODE_64)
        md.detail = True
        self.ins = list(md.disasm(image.body, image.entry))
        self.index = {op.address: i for i, op in enumerate(self.ins)}
        self.text = [f"{op.mnemonic} {op.op_str}".strip() for op in self.ins]
        self.ret = self.text.index("ret")
        self.calls = {}
        for i, op in enumerate(self.ins):
            if op.mnemonic in ("call", "bl"):
                target = (
                    image.got[self.rip(i)] if "rip" in op.op_str else op.operands[0].imm
                )
                self.calls[i] = target
        self.get, self.hash, self.ban, self.remove = [
            i for i, pc in self.calls.items() if i < self.ret and pc in image.roles
        ]
        require(
            [
                image.roles[self.calls[i]]
                for i in (self.get, self.hash, self.ban, self.remove)
            ]
            == ["get", "hash", "send", "send"],
            "get/hash/queue target order",
        )
        self.hash_key(md)

    def hash_key(self, md):
        # Legacy hash_one names omit the key type. Check the seed and key
        # loads plus the four-byte write length in the actual callee.
        pc = self.calls[self.hash]
        prefix = []
        for op in md.disasm(self.image.read(pc, 0x70), pc):
            if op.mnemonic in ("call", "bl"):
                break
            prefix.append(f"{op.mnemonic} {op.op_str}")
        else:
            raise ValueError(f"{pc:#x}: no hash write call")
        if self.arm:
            needed = ["ldr q0, [x0]", "ldr w8, [x1]", "mov w2, #4"]
        elif self.image.name == "windows":
            needed = [
                "movdqu xmm0, xmmword ptr [rcx]",
                "mov eax, dword ptr [rdx]",
                "mov r8d, 4",
            ]
        else:
            needed = [
                "movdqu xmm0, xmmword ptr [rdi]",
                "mov eax, dword ptr [rsi]",
                "mov edx, 4",
            ]
        require(
            all(item in prefix for item in needed), f"{pc:#x}: hash seed or key width"
        )

    def rip(self, i):
        op = self.ins[i]
        ref = op.operands[-1].mem
        require(ref.base == X86_REG_RIP, "expected RIP-relative operand")
        return op.address + op.size + ref.disp

    def seq(self, i, *items):
        actual = self.text[i : i + len(items)]
        require(actual == list(items), f"{self.ins[i].address:#x}: {actual} != {items}")

    def preserved(self, start, end, *registers):
        # Only used for callee-saved registers spanning hash_one.
        for op in self.ins[start:end]:
            writes = {op.reg_name(r) for r in op.regs_access()[1]}
            require(
                writes.isdisjoint(registers), f"{op.address:#x}: clobbered saved value"
            )

    def branch(self, i, kind):
        op = self.ins[i]
        require(
            op.mnemonic == kind, f"{op.address:#x}: expected {kind}, got {op.mnemonic}"
        )
        return self.index[op.operands[-1].imm]

    def locations(self):
        # Match guard -> cold argument construction -> specific panic callee.
        seen, slots = [], []
        for (i, kind), role, (line, col) in zip(self.guards, PANIC, LOC, strict=True):
            j = self.branch(i, kind)
            op = self.ins[j]
            if self.arm:
                add = self.ins[j + 1]
                require(
                    op.mnemonic == "adrp"
                    and op.op_str.startswith("x0, ")
                    and add.mnemonic == "add"
                    and add.op_str.startswith("x0, x0, "),
                    "Location in x0",
                )
                addr, call = op.operands[1].imm + add.operands[2].imm, j + 2
            else:
                arg = "rcx" if self.image.name == "windows" else "rdi"
                require(
                    self.text[j].startswith("lea " + arg + ", [rip "),
                    "Location argument",
                )
                addr, call = self.rip(j), j + 1
            require(
                self.image.location(addr) == (SOURCE, line, col),
                f"{addr:#x}: expected {line}:{col}",
            )
            require(
                self.image.roles[self.calls[call]] == role, f"{addr:#x}: panic target"
            )
            seen.append(call)
            slots.append(addr)
        require(
            sorted(seen)
            == [i for i, pc in self.calls.items() if self.image.roles.get(pc) in PANIC],
            "unexpected panic edges",
        )
        return [f"{self.ins[i].address:#x}->{slot:#x}" for i, slot in zip(seen, slots)]

    def x64(self):
        win, mac = self.image.name == "windows", self.image.name == "mac-x64"
        if win:
            arg, key, player, state, pid, limit = (
                "rcx",
                "rdx",
                "rbx",
                "rdi",
                "esi",
                "r14",
            )
            b, plus, length, stack = "r15", "r13", "r12", "[rsp + 0x30]"
            bucket, index, minimum, candidate = "rbp", "r10", "r9d", "r10d"
        else:
            arg, key, player, state, pid, limit = (
                "rdi",
                "rsi",
                "r15",
                "r14",
                "ebx",
                "r12",
            )
            b, plus, length, stack = (
                ("rax", "rcx", "r13", "[rbp - 0x88]")
                if mac
                else ("r13", "rax", "rbp", "[rsp + 0x10]")
            )
            bucket, index, minimum, candidate = "r10", "r8", "r8d", "edi"
        t, get = self.text, self.get
        self.seq(get - 5, f"cmp byte ptr [{arg} + 0x120], 1")
        self.seq(
            get - 3,
            "mov esi, edx" if win else "mov ebx, esi",
            f"mov {state}, {arg}",
            f"add {arg}, 0xe0",
        )
        self.seq(get + 1, "test rax, rax")
        self.seq(get + 3, f"mov {player}, rax", f"movabs {limit}, 0x7fffffffffffffff")
        self.seq(get + 6, f"mov {b}, qword ptr [rax + 0x10]", f"cmp {b}, {limit}")
        # The same register later holds the queue. Do not count its writes.
        queue = t.index(f"mov {player}, qword ptr [{state} + 0xd8]")
        dest = f"mov qword ptr [{player} + 0x10], "
        first, empty, again, restore = [
            i for i, s in enumerate(t[:queue]) if s.startswith(dest)
        ]
        self.preserved(first, restore, "r15", "r15d", "r15w", "r15b")
        if win:
            self.preserved(first, restore, "rbx", "ebx", "bx", "bl", "bh")
        if not mac:
            self.preserved(
                first, again if win else restore, "r13", "r13d", "r13w", "r13b"
            )
        self.seq(
            first - 1,
            f"lea {plus}, [{b} + 1]",
            dest + plus,
            f"mov dword ptr {stack}, {pid}",
            f"mov {length}, qword ptr [{player} + 0x48]",
            f"test {length}, {length}",
        )
        require(self.branch(first + 4, "je") == empty, "empty table guard")
        self.seq(empty, dest + b)
        self.seq(
            self.hash - 3,
            f"mov {arg}, {player}",
            f"add {arg}, 0x50",
            f"lea {key}, {stack}",
        )
        if mac:
            self.seq(
                self.hash - 5,
                "mov qword ptr [rbp - 0x38], rcx",
                "mov qword ptr [rbp - 0x40], rax",
            )
            require(
                [
                    s
                    for s in t[first:restore]
                    if "[rbp - 0x38]" in s or "[rbp - 0x40]" in s
                ]
                == [t[self.hash - 5], t[self.hash - 4], t[again - 1], t[restore - 1]],
                "unexpected b/b+1 spill access",
            )
            self.seq(again - 1, "mov rsi, qword ptr [rbp - 0x38]", dest + "rsi")
            self.seq(restore - 1, "mov rcx, qword ptr [rbp - 0x40]", dest + "rcx")
        else:
            self.seq(restore, dest + b)
            if win:
                self.seq(again, dest + plus)
            else:
                self.seq(again - 1, "lea rsi, [r13 + 1]", dest + "rsi")

        hit = self.branch(t.index(f"cmp {pid}, dword ptr [{bucket} - 8]") + 1, "je")
        self.seq(
            hit,
            f"neg {index}",
            f"mov eax, dword ptr [rcx + {index}*8 - 4]",
            "mov dl, 1",
        )
        miss = t.index("xor edx, edx")
        require(
            self.branch(t.index("pcmpeqb xmm2, xmm1") + 3, "jne") == miss, "missing key"
        )
        seed = t.index(f"mov {minimum}, dword ptr [{'r10' if win else 'r8'} - 4]")
        self.seq(
            t.index(f"cmp {candidate}, {minimum}"),
            f"cmp {candidate}, {minimum}",
            f"cmovb {minimum}, {candidate}",
        )
        self.seq(restore + 1, f"cmp eax, {minimum}", "setne cl", "test dl, cl")
        gate = restore + 4
        self.seq(queue + 1, f"cmp qword ptr [{player} + 0x10], 0")
        self.seq(
            self.ban - 3, f"lea rax, [{limit} + 0x49]", f"mov qword ptr {stack}, rax"
        )
        push = t.index(f"mov dword ptr [rax + {player}*4], {pid}")
        self.seq(
            push + 2,
            f"mov qword ptr [{state} + 0xa0], {player}",
            f"mov {state}, qword ptr [{state} + 0xd8]",
            f"cmp qword ptr [{state} + 0x10], 0",
        )
        self.seq(
            self.remove - 3, f"add {limit}, 0xf", f"mov qword ptr {stack}, {limit}"
        )
        self.guards = [
            (get + 2, "je"),
            (get + 8, "jae"),
            (queue + 2, "jne"),
            (push + 5, "jne"),
        ]
        self.paths(first, empty, again, restore, hit, miss, seed, gate, push)
        return first, empty, again, restore

    def arm64(self):
        t, get = self.text, self.get
        android = self.image.name == "android"
        self.seq(get - 6, "ldrb w8, [x0, #0x120]", "cmp w8, #1")
        self.seq(get - (3 if android else 2), "mov x20, x0", "add x0, x0, #0xe0")
        self.seq(
            get - 1 if android else get - 3, "mov w19, w1" if android else "mov x19, x1"
        )
        require(t[get + 1].startswith("cbz x0, "), "missing module test")
        self.seq(
            get + (2 if android else 4),
            "ldr x23, [x0, #0x10]",
            "mov x8, #0x7fffffffffffffff",
        )
        self.seq(get + (4 if android else 2), "mov x21, x0")
        self.seq(get + 6, "cmp x23, x8")
        queue = t.index("ldr x21, [x20, #0xd8]")
        stores = [
            i
            for i, s in enumerate(t[:queue])
            if s.startswith("str ") and s.endswith("[x21, #0x10]")
        ]
        first, empty, again, restore = stores
        self.preserved(first, restore, "x21", "w21", "x23", "w23", "x25", "w25")
        self.seq(get + 10, "add x25, x23, #1")
        for i, reg in zip(stores, ("x25", "x23", "x25", "x23")):
            self.seq(i, f"str {reg}, [x21, #0x10]")
        self.seq(first + 1, "str w19, [sp, #8]")
        self.seq(first - 4 if android else first + 2, "ldr x24, [x21, #0x48]")
        require(
            t[self.hash - 3].startswith("cbz x24, ")
            and self.branch(self.hash - 3, "cbz") == empty,
            "empty table guard",
        )
        self.seq(self.hash - 2, "add x0, x21, #0x50", "add x1, sp, #8")
        hit = self.branch(t.index("cmp w19, w14") + 1, "b.eq")
        self.seq(t.index("cmp w19, w14") - 1, "ldur w14, [x13, #-8]")
        miss = self.branch(
            next(i for i, s in enumerate(t) if s.startswith("tbnz w12, #0,")), "tbnz"
        )
        seed = t.index("ldur w12, [x12, #-4]")
        self.seq(t.index("cmp w15, w12"), "cmp w15, w12", "csel w12, w15, w12, lo")
        gate = queue - 1
        # Android carries "miss", Mach carries "hit". Both skip a ban if absent or equal.
        if android:
            self.seq(hit, "ldur w8, [x13, #-4]", "mov w9, wzr")
            self.seq(miss, "mov w9, #1")
            self.seq(restore - 1, "cmp w8, w12")
            self.seq(restore + 1, "cset w10, ne", "bic w9, w10, w9")
        else:
            self.seq(hit, "ldur w9, [x13, #-4]", "mov w10, #1")
            self.seq(miss, "mov w10, #0")
            self.seq(restore + 1, "cmp w9, w12", "csel w8, wzr, w10, eq")
        test, second = ("x9", "x21") if android else ("x8", "x20")
        require(t[gate].startswith(f"tbz w{test[1:]}, #0, "), "ban predicate")
        self.seq(queue + 1, f"ldr {test}, [x21, #0x10]")
        self.seq(get + (9 if android else 8), "mov x22, #0xe")
        self.seq(get + (11 if android else 9), "movk x22, #0x8000, lsl #48")
        self.seq(self.ban - (5 if android else 4), "add x8, x22, #0x3a")
        self.seq(self.ban - 3, "str x8, [sp, #8]")
        push = t.index("str w19, [x8, x21, lsl #2]")
        self.seq(push + 1, "add x8, x21, #1")
        self.seq(push + (3 if android else 2), "str x8, [x20, #0xa0]")
        self.seq(push + (2 if android else 3), f"ldr {second}, [x20, #0xd8]")
        self.seq(push + 4, f"ldr x8, [{second}, #0x10]")
        self.seq(self.remove - 3, "str x22, [sp, #8]")
        require(
            t[queue + 2].startswith(f"cbnz {test}, ")
            and t[push + 5].startswith("cbnz x8, "),
            "queue guards",
        )
        self.guards = [
            (get + 1, "cbz"),
            (get + 7, "b.hs"),
            (queue + 2, "cbnz"),
            (push + 5, "cbnz"),
        ]
        self.paths(first, empty, again, restore, hit, miss, seed, gate, push)
        return stores

    def paths(self, first, empty, again, restore, hit, miss, seed, gate, push):
        """Contract normal-control-flow edges to the selected instructions.

        Calls are treated as returning. The gate's data predicate is checked
        separately above, so a lookup miss only takes its skip edge.
        """
        require(
            self.remove
            < self.branch(self.get - 4, "b.ne" if self.arm else "jne")
            <= self.ret,
            "phase != Setup must skip the request",
        )
        require(
            self.branch(empty + 1, "b" if self.arm else "jmp")
            == self.branch(gate, "tbz" if self.arm else "je"),
            "empty map and skipped ban must converge",
        )
        edges = {
            0: {self.get, self.ret},
            self.get: {first},
            first: {empty, self.hash},
            empty: {push},
            self.hash: {hit, miss},
            hit: {again},
            miss: {again},
            again: {seed},
            seed: {restore},
            restore: {gate},
            gate: {self.ban, push},
            self.ban: {push},
            push: {self.remove},
            self.remove: {self.ret},
        }
        cold = {i for i, _ in self.guards}
        for start, expected in edges.items():
            todo, seen, found = [start], set(), set()
            while todo:
                i = todo.pop()
                if i in seen:
                    continue
                seen.add(i)
                op = self.ins[i].mnemonic
                targets = [] if op in ("jmp", "b") else [i + 1]
                if op.startswith(("j", "b.")) or op in (
                    "b",
                    "cbz",
                    "cbnz",
                    "tbz",
                    "tbnz",
                ):
                    dest = self.branch(i, op)
                    if i in cold:
                        require(dest > self.ret, "expected a cold panic block")
                    else:
                        targets.append(dest)
                for j in targets:
                    require(j <= self.ret, "unexpected exit")
                    if j in edges or j == self.ret:
                        found.add(j)
                    else:
                        todo.append(j)
            require(
                found == expected,
                f"{self.ins[start].address:#x}: successor indices {found} != {expected}",
            )

    def check(self, pins):
        stores = self.arm64() if self.arm else self.x64()
        sites = [self.ins[i].address for i in stores]
        row = (self.image.entry, *sites, self.calls[self.hash])
        if pins:
            require(
                row == PINS[self.image.name],
                f"{self.image.name}: unexpected entry, writes or hash",
            )
        pcs = [
            *row,
            self.ins[self.hash].address,
            self.ins[self.ban].address,
            self.ins[self.remove].address,
        ]
        return self.image.name, *map(hex, pcs), *self.locations()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--check",
        action="store_true",
        help="also require the registered code addresses",
    )
    args = parser.parse_args()
    rows = [Probe(image).check(args.check) for image in specimens()]
    require([row[0] for row in rows] == list(PINS), "expected five 2.0.60 images")
    print(
        "image\tentry\tfirst_b+1\tempty_b\tnonempty_b+1\tnonempty_b\thash_one\thash_call\tQ72\tQ14\t"
        + "\t".join(f"call->Location_{line}:{col}" for line, col in LOC)
    )
    for row in rows:
        print(*row, sep="\t")


if __name__ == "__main__":
    main()
