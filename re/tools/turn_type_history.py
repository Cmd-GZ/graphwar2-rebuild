#!/usr/bin/env python3
"""Check surviving type names and the turn data constructor (C-38).

Use pinned originals only. Never interpret a disabled timer's payload.
Do not infer a source declaration from a register pair or a symbol gap.
"""

from argparse import ArgumentParser
from hashlib import sha256
import re
from struct import pack, unpack_from
import subprocess

import capstone as cs
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn.x86_const import UC_X86_REG_RIP, UC_X86_REG_RSP

from itch_reference import require
from linux_oracle import REF_DIR, LinuxOracle
from macos_history import load
from macos_symbols import demangle
from module_container_oracle import ANDROID
from turn_timer_init import instructions
from windows_machine import WindowsMachine
from windows_pe_check import DEFAULT_DLL, ORIGINAL_SHA256, PE

OLD = "05c1830b2449e92b48c036bcbab5213e393c7ec90c817ea44dc3f9cd743a0540"
TURN = "graphwarrust::graphwar_turn_manager::"
OPTION = "core::option::Option<"
TYPES = {"GraphwarTurnData", "GraphwarTurnManager", "TurnHolder", "TurnMode"}


def named(path, digest, *, vec_drop=False):
    require(sha256(path.read_bytes()).hexdigest() == digest, path)
    lines = subprocess.check_output(
        ["nm", "-aC", "--defined-only", path], text=True
    ).splitlines()
    symbols = []
    for line in lines:
        m = re.fullmatch(r"([0-9a-f]+) \S (.*)", line)
        if m and (
            "graphwarrust" in m[2]
            or (vec_drop and m[2] == "core::ptr::drop_in_place<alloc::vec::Vec<u32>>")
        ):
            if "graphwar_turn_manager" in m[2]:
                require(TURN in m[2], line)
            symbols.append((int(m[1], 16), m[2]))
    return symbols


def mac_names(image):
    # Cover named data as well as code in LC_SYMTAB.
    d = image.data
    pos = 32
    tables = []
    for _ in range(unpack_from("<I", d, 16)[0]):
        cmd, size = unpack_from("<II", d, pos)
        if cmd == 2:
            tables.append(unpack_from("<4I", d, pos + 8))
        pos += size
    [(start, count, names, size)] = tables
    symbols = []
    for i in range(count):
        index = unpack_from("<I", d, start + i * 16)[0]
        begin = names + index
        if d[begin : begin + 3] != b"__R":
            continue
        raw = d[begin + 1 : d.index(b"\0", begin, names + size)]
        if b"graphwarrust" in raw:
            # The two 2.0.60 images have a Darwin thread-local initializer.
            symbols.append(raw.removesuffix(b"$tlv$init").decode("ascii"))
    return demangle(symbols)


def names(label, syms, count, mac=False):
    words = [s for s in syms if TURN in s]
    heads = {t for s in words for t in re.findall(TURN + r"(\w+)", s)}
    if "_" in heads:
        require(
            all("serde" in s for s in words if TURN + "_::" in s), "anonymous module"
        )
        heads.remove("_")
    require(len(words) == count and heads == TYPES, (label, len(words), heads))
    require(any("MutexGuard<" + TURN + "GraphwarTurnData>" in s for s in words), label)
    require(
        any(
            "RawTable<(u32," + TURN + "TurnHolder)>" in s.replace(" ", "")
            for s in words
        ),
        label,
    )
    require(
        any(
            OPTION + "graphwarrust::graphwar_computer_player_manager::ThreadData>" in s
            for s in syms
        ),
        label,
    )
    require(not any(OPTION in s for s in words), (label, "inspect nested Option"))
    if mac:
        other = [s for s in syms if OPTION + "u32>" in s]
        require(len(other) == 3 and all("serde" in s for s in other), other)
    print(
        label,
        len(words),
        "turn rows",
        len(set(words)),
        "unique; MutexGuard, TurnHolder, optional ThreadData present",
    )


class Historical(WindowsMachine):
    @staticmethod
    def specimen():
        return PE(DEFAULT_DLL.with_name("graphwarrust-early2026.dll"))


def check_constructor(machine, old):
    """Run both the named function and the cyclic helper separately on the same keys."""
    m = machine
    ctor = m.method(
        ("graphwar_turn_manager", "GraphwarTurnData"),
        "new",
        0xF3FC0 if old else 0x4A6F0,
    )
    outer = m.method(
        ("graphwar_turn_manager", "GraphwarTurnManager"),
        "new",
        0xF43F0 if old else 0x4B380,
    )
    cyclic = 0x1801971A0 if old else 0x180140380
    tls = 0x1813F9470 if old else 0x1800E2700
    alloc = 0x1801ABFF0 if old else 0x1801E3150
    [call] = [i for i in instructions(m, False, ctor) if i.mnemonic == "call"]
    first = next(i for i in instructions(m, False, outer) if i.mnemonic == "call")
    require(
        (call.operands[0].imm, first.operands[0].imm) == (tls, cyclic),
        "constructor edges",
    )
    if not old:
        m.hook(0x1801E3190, lambda *_: None)
    keys = m.alloc(16)
    trace = []

    def tls_hook(*args):
        trace.append("keys")
        return keys

    def allocate(length, alignment, *_):
        require(alignment == 8 and length in (56, 120), (length, alignment))
        trace.append(length)
        return m.alloc(length)

    m.hook(tls, tls_hook)
    m.hook(alloc, allocate)
    for first_key, second_key in [(12345, 67890), (2**64 - 1, 0x1234567890123456)]:
        initial = pack("<QQ", first_key, second_key)
        final = pack("<QQ", (first_key + 1) % 2**64, second_key)
        result = m.alloc(96)
        m.wr(result, b"\xa5" * 96)
        m.wr(keys, initial)
        trace.clear()
        accesses = []

        def observe(u, op, address, width, *_):
            accesses.append((op, address - result, width, u.reg_read(UC_X86_REG_RIP)))

        watch = m.uc.hook_add(
            UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, observe, begin=result, end=result + 95
        )
        try:
            require(m.invoke(ctor, result)[0] == result, "sret")
        finally:
            m.uc.hook_del(watch)
        require(trace == ["keys"] and m.rd(keys, 16) == final, trace)
        require(all(kind != UC_MEM_READ for kind, *_ in accesses), accesses)
        touched = sorted(i for _, p, w, _ in accesses for i in range(p, p + w))
        require(touched == [*range(36), *range(40, 89)], accesses)
        require(
            accesses[-1][1:] == (32, 4, 0x1800F400E if old else 0x18004A745), accesses
        )
        require(
            m.rd(result, 36) == pack("<4QI", 0, 4, 0, 0, 0), "holder and disabled flag"
        )
        require(m.rd(result + 72, 17) == initial + b"\0", "hash keys and mode")
        m.wr(keys, initial)
        trace.clear()
        rc = m.invoke(cyclic, 0x9000, 0xA000)[0]
        require((trace, m.rd(keys, 16)) == ([56, "keys", 120], final), trace)
        require(
            m.rq(rc + 32) == 0x9000 and m.rq(rc + 40) == 0xA000, "wrong manager fields"
        )
        data = m.rq(rc + 48) + 24
        for offset, length in ((0, 36), (40, 49)):
            require(
                m.rd(result + offset, length) == m.rd(data + offset, length),
                (ctor, offset),
            )
    print(
        "Win", hex(ctor), "vs", hex(cyclic), "2 key pairs, [0,36) and [40,89) matched"
    )
    return m.rd(data - 24, 120)


def check_rotation_drop(m, table, old, initial):
    """Compare independently named cleanups before interpreting an inlined field."""

    def sites(name):
        return sorted(
            pc for pc, s in table if s == "core::ptr::drop_in_place<" + name + ">"
        )

    poison = "" if old else "poison::"
    [outer] = sites(
        "alloc::sync::ArcInner<std::sync::"
        + poison
        + "mutex::Mutex<"
        + TURN
        + "GraphwarTurnData>>"
    )
    [holder] = sites(TURN + "TurnHolder")
    vectors = sites("alloc::vec::Vec<u32>")
    leaves = [holder, *vectors]
    require(
        len(vectors) == (4 if old else 2) and len(set(leaves)) == len(leaves), leaves
    )
    [free] = [
        pc
        for pc, names in m.text.items()
        if any(name.endswith("__rust_dealloc") for name in names)
    ]
    require(free == (0x1801AC000 if old else 0x1801E3160), hex(free))
    md = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    md.detail = True
    normalized = set()
    for entry in leaves:
        code = m.rd(entry, 28)
        insns = list(md.disasm(code, entry))
        require(
            [i.mnemonic for i in insns]
            == ["mov", "test", "je", "mov", "shl", "mov", "jmp", "ret"],
            hex(entry),
        )
        jump = insns[-2]
        start = jump.address - entry + jump.imm_offset
        require(
            (jump.operands[0].imm, start, jump.imm_size) == (free, 23, 4), hex(entry)
        )
        require(insns[2].operands[0].imm == entry + 27, hex(entry))
        normalized.add(code[:start] + code[start + 4 :])
    require(len(normalized) == 1, "different drop bodies")
    calls = []

    def release(ptr, size, align, _):
        calls.append((ptr, size, align, m.rq(m.uc.reg_read(UC_X86_REG_RSP))))

    m.hook(free, release)
    trials = 0
    for entry in [*leaves, outer]:
        for cap, length, cursor in [
            (0, 0, 0),
            (4, 0, 0),
            (4, 1, 0),
            (4, 3, 2),
            (8, 3, 2),
        ]:
            ptr = m.alloc(4 * cap) if cap else 4
            base = m.alloc(len(initial))
            m.wr(base, initial)
            field = base + 24
            m.wr(field, pack("<4Q", cap, ptr, length, cursor))
            loads = []

            def observe(uc, op, addr, size, *_):
                require(op == UC_MEM_READ, "rotation write")
                loads.append((addr - field, size))

            calls.clear()
            hook = m.uc.hook_add(
                UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE,
                observe,
                begin=field,
                end=field + 31,
            )
            try:
                m.invoke(entry, base if entry == outer else field)
            finally:
                m.uc.hook_del(hook)
            ret = (0x1801952D7 if old else 0x18013D6DC) if entry == outer else m.END
            require(calls == ([(ptr, cap * 4, 4, ret)] if cap else []), calls)
            require(loads == ([(0, 8), (8, 8)] if cap else [(0, 8)]), loads)
            trials += 1
    print(
        "Win",
        hex(outer),
        "inline and",
        len(leaves),
        "named drops;",
        trials,
        "trials",
        *(hex(pc) for pc in leaves),
    )


KEYS = (
    ("graphwar_turn_manager", "GraphwarTurnManager", "get_end_of_turn_tick"),
    ("graphwar_game_state_manager", "GraphwarGameStateManager", "handle_tick"),
    ("graphwar_play_screen_control", "GraphwarPlayScreenControl", "process"),
    ("graphwar_turn_manager", "GraphwarTurnManager", "set_end_of_turn_tick"),
    (
        "graphwar_remote_event_handler",
        "GraphwarRemoteEventHandler",
        "handle_server_remote_event",
    ),
)


def check_edges(label, addresses, code, arm, *, old=False, mac=False, elf=None):
    decoder = (
        cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        if arm
        else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    decoder.detail = True

    def caller(i, key):
        start = addresses[i]
        seq = list(decoder.disasm(code(start), start))

        def dest(u):
            if u.mnemonic not in ("bl", "call"):
                return None
            op = u.operands[0]
            if op.type == cs.CS_OP_IMM:
                return op.imm
            if (
                elf
                and op.type == cs.CS_OP_MEM
                and op.mem.base == cs.x86.X86_REG_RIP
                and not op.mem.index
            ):
                return elf.rq(u.address + u.size + op.mem.disp)
            return None

        [j] = [j for j, u in enumerate(seq) if dest(u) == addresses[key]]
        return seq, j

    evidence = []
    for i in (1, 2):
        seq, j = caller(i, 0)
        [op] = [
            u
            for u in seq[j + 1 : j + 6]
            if (u.mnemonic in ("tbz", "tbnz", "cmp", "test"))
            and u.op_str.split(",")[0] in ("w0", "eax", "al")
        ]
        if arm:
            ok = (
                (op.mnemonic, op.op_str) == ("cmp", "w0, #1")
                if i == 1
                else op.mnemonic in ("tbz", "tbnz") and op.op_str.startswith("w0, #0,")
            )
        else:
            ok = (op.mnemonic, op.op_str) == (
                ("cmp", "eax, 1") if i == 1 or old else ("test", "al, 1")
            )
        require(
            ok, (label, hex(seq[j].address), hex(op.address), op.mnemonic, op.op_str)
        )
        evidence.append(f"{seq[j].address:#x}/{op.address:#x} {op.mnemonic}")
    if len(addresses) > 3:
        seq, j = caller(4, 3)
        writes = [seq[k].op_str.split(",")[0] for k in (j - 2, j - 1)]
        desired = ["x1", "x2"] if arm else (["esi", "edx"] if mac else ["edx", "r8d"])
        require(
            writes == desired and all(seq[k].mnemonic == "mov" for k in (j - 2, j - 1)),
            (label, writes),
        )
        evidence.append(
            f"setter regs {'/'.join(writes)} {seq[j].address:#x}->{addresses[3]:#x}"
        )
        start = addresses[3]
        seq = list(decoder.disasm(code(start), start))
        pattern = (
            [
                "mov x23, x2",
                "mov x22, x1",
                "ldr x24, [x0, #0x18]",
                "stp w22, w23, [x24, #0x40]",
                "ldr w9, [x24, #0x40]",
                "tbz w9, #0,",
                "ldr w9, [x24, #0x44]",
            ]
            if arm
            else [
                "mov r12d, edx",
                "mov r15d, esi",
                "mov rbx, qword ptr [rdi + 0x18]",
                "mov dword ptr [rbx + 0x40], r15d",
                "mov dword ptr [rbx + 0x44], r12d",
                "cmp byte ptr [rbx + 0x40], 0",
                "mov eax, dword ptr [rbx + 0x44]",
            ]
            if mac
            else [
                "mov dword ptr [rbx + 0x38], edx",
                "mov dword ptr [rbx + 0x3c], r8d",
                "cmp dword ptr [rbx + 0x38], 0"
                if old
                else "cmp byte ptr [rbx + 0x38], 0",
                ("mov edx, " if old else "mov eax, ") + "dword ptr [rbx + 0x3c]",
            ]
        )
        matched = []
        for u in seq[:60]:
            ins = u.mnemonic + " " + u.op_str
            wanted = pattern[len(matched)]
            if ins == wanted or (wanted.startswith("tbz") and ins.startswith(wanted)):
                matched.append(u.address)
                if len(matched) == len(pattern):
                    break
        require(len(matched) == len(pattern), (label, matched, pattern))
        evidence.append(
            f"first store {matched[3 if mac else 0]:#x}, reread {matched[-3 if arm else -2]:#x}"
        )

    print(label, f"getter {addresses[0]:#x}", *evidence)


def mac_edges(label, m, independent):
    entries = []
    for a, b, c in KEYS:
        key = f"<graphwarrust::{a}::{b}>::{c}"
        if c == "set_end_of_turn_tick" and not independent:
            require(key not in m.names, label)
            break
        entries.append(m.one(key))
    check_edges(label, entries, m.span, m.arch == "arm64", mac=True)


def windows_edges(label, m, table, old):
    entries = []
    for parts in KEYS:
        [addr] = [pc for pc, s in table if s == "graphwarrust::" + "::".join(parts)]
        entries.append(addr)

    def code(addr):
        return m.rd(addr, min(p for p in m.text if p > addr) - addr)

    check_edges(label, entries, code, False, old=old)


def linux_edges():
    m = LinuxOracle()
    control = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    control.detail = True
    [op] = list(control.disasm(m.rd(0x3C30C1, 6), 0x3C30C1))
    slot = op.address + op.size + op.operands[0].mem.disp
    require((slot, m.rq(slot)) == (0x9BAC98, 0x3C2530), "positive GOT control")
    sizes = {0x470840: 0x32D, 0x3DCBB0: 0x2242}
    check_edges("Linux", [0x462EC0, *sizes], lambda p: m.rd(p, sizes[p]), False, elf=m)


def android_edges(path, syms):
    from module_container_oracle import AndroidOracle

    entries = []
    for parts in KEYS[:3]:
        [addr] = [pc for pc, s in syms if s == "graphwarrust::" + "::".join(parts)]
        entries.append(addr)
    m = AndroidOracle()
    sizes = {}
    for line in subprocess.check_output(
        ["nm", "-S", "-C", "--defined-only", path], text=True
    ).splitlines():
        words = line.split()
        if len(words) >= 4 and words[2] in {"t", "T"} and int(words[0], 16) in entries:
            sizes[int(words[0], 16)] = int(words[1], 16)
    check_edges("Android", entries, lambda p: m.rd(p, sizes[p]), True)


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    for old in (True, False):
        dll = (
            DEFAULT_DLL.with_name("graphwarrust-early2026.dll") if old else DEFAULT_DLL
        )
        table = named(dll, OLD if old else ORIGINAL_SHA256, vec_drop=True)
        names(dll.name, [s for _, s in table], 36 if old else 33)
        m = Historical() if old else WindowsMachine()
        initial = check_constructor(m, old)
        check_rotation_drop(m, table, old, initial)
        windows_edges(dll.name, m, table, old)
    arm = REF_DIR / "steam/android-2.0.60/libgraphwarrust.so"
    table = named(arm, ANDROID)
    names("Android", [s for _, s in table], 27)
    android_edges(arm, table)
    linux_edges()
    versions, _ = load()
    for version, images in versions.items():
        for arch, m in images.items():
            names(
                version + "/" + arch,
                mac_names(m),
                53 if version in ("2.0.53", "2.0.54") else 60,
                mac=True,
            )
            mac_edges(version + "/" + arch, m, version in ("2.0.53", "2.0.54"))


if __name__ == "__main__":
    main()
