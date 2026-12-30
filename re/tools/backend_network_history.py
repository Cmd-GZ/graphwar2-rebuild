#!/usr/bin/env python3
"""Offline backend calls on supplied originals. The two network callees are stubs.

Run with .reference/venv/bin/python -B re/tools/backend_network_history.py --check --negative.
No host sockets or system calls. Compare receivers, control flow and live stack.
"""

import argparse
from dataclasses import dataclass
from hashlib import sha256
from itertools import product
from struct import pack, unpack_from

import capstone as cs
from unicorn import (
    UC_ARCH_ARM64,
    UC_ARCH_X86,
    UC_HOOK_CODE,
    UC_MODE_64,
    UC_MODE_ARM,
    Uc,
)
from unicorn.arm64_const import (
    UC_ARM64_REG_LR,
    UC_ARM64_REG_PC,
    UC_ARM64_REG_SP,
    UC_ARM64_REG_X0,
    UC_ARM64_REG_X1,
    UC_ARM64_REG_X8,
)
from unicorn.x86_const import (
    UC_X86_REG_RAX,
    UC_X86_REG_RCX,
    UC_X86_REG_RDI,
    UC_X86_REG_RDX,
    UC_X86_REG_RIP,
    UC_X86_REG_RSP,
)

from itch_reference import require
from linux_oracle import LinuxOracle, SHA256, REF_DIR
from macos_history import load
from turn_type_history import OLD, named
from module_container_oracle import ANDROID
from windows_pe_check import DEFAULT_DLL, ORIGINAL_SHA256, PE

# Only process() and the named immediate caller/callee pair.
PATHS = (
    "graphwar_backend::GraphwarBackend",
    "graphwar_lan_broadcaster_v6::GraphwarLanBroadcasterV6",
    "graphwar_server_broker_handler::GraphwarServerBrokerHandler",
    "server_broker_request_connection::ServerBrokerRequestConnectionClient",
)
GOT = {0x9BBD40: 0x457790, 0x9BBD70: 0x4588D0}
OBJ, STACK, STOP = 0x73000000, 0x73010000, 0x73020000
U64 = 2**64 - 1
POISON = 0x12345678ABCDEF01


@dataclass
class Frame:
    name: str
    arm: bool
    methods: dict
    read: object
    # The desktop inventory distinguishes release versions within a platform.
    version: int = 0
    slots: dict | None = None

    @property
    def early(self):
        return 0 < self.version < 53 or self.name == "Win-old"

    @property
    def absent_lan(self):
        return U64 - 1 if self.mac and not self.early else (1 << 63) + 1

    @property
    def got(self):
        if self.slots is not None:
            return self.slots
        return {0x9BA938: self.methods["B"], **GOT} if self.name == "Linux" else {}

    @property
    def win(self):
        return (
            self.name.startswith("w") if self.version else self.name.startswith("Win")
        )

    @property
    def mac(self):
        return self.name.startswith("m") if self.version else self.name.startswith("2.")

    @property
    def ordinary(self):
        if self.version:
            return self.mac and self.version in (53, 54, 56)
        return self.name.startswith(("2.0.53", "2.0.54"))

    def addresses(self):
        return dict(
            L=0xE0 if self.early else 0x110,
            G=(0x1F8 if self.early else 0x228) + 8 * self.win,
        )


def inventory(name, rows, mac=False):
    found = {}
    suffixes = {}
    for key, root in zip("BLGC", PATHS):
        prefix = (
            ("<" if mac else "") + "graphwarrust::" + root + (">" if mac else "") + "::"
        )
        relevant = [(n[len(prefix) :], a) for n, a in rows if n.startswith(prefix)]
        suffixes[key] = sorted(n for n, _ in relevant)
        p = [a for n, a in relevant if n == "process"]
        if key == "C" and name.startswith(("2.0.53", "2.0.54")):
            require(not p, (name, p))
            continue
        require(len(p) == 1, (name, key, p))
        found[key] = p[0]
    require(
        not set(suffixes["L"]).intersection(("process_with_clock", "process_io")), name
    )
    require(
        not set(suffixes["G"]).intersection(("apply", "apply_event", "process_events")),
        name,
    )
    cold = [x for x in suffixes["G"] if x.startswith("process_events::")]
    require(
        cold == (["process_events::panic_cold_explicit"] if name == "Win-old" else []),
        (name, cold),
    )
    print(
        name,
        "methods",
        "LAN",
        ",".join(suffixes["L"]),
        "Global",
        ",".join(suffixes["G"]),
    )
    return found


def arm_slice(data, addr):
    start = unpack_from("<Q", data, 32)[0]
    width, count = unpack_from("<2H", data, 54)
    pairs = []
    for i in range(count):
        t, flags, off, va, _, length = unpack_from("<II4Q", data, start + i * width)
        if t == 1 and flags & 1 and va <= addr and addr + 0x1200 <= va + length:
            pairs.append(addr - va + off)
    [pos] = pairs
    return data[pos : pos + 0x1200]


def frames():
    require(
        sha256((REF_DIR / "game/libgraphwarrust.so").read_bytes()).hexdigest()
        == SHA256,
        "Linux",
    )
    vm = LinuxOracle()
    for p, v in {0x9BAC98: 0x3C2530, 0x9BA938: 0x515DC0, **GOT}.items():
        require(vm.rq(p) == v, hex(p))
    yield Frame(
        "Linux",
        False,
        dict(B=0x515DC0, L=0x457790, G=0x4588D0, C=0x3E5A80),
        lambda a: vm.rd(a, 0x1200),
    )
    arm = REF_DIR / "steam/android-2.0.60/libgraphwarrust.so"
    table = named(arm, ANDROID)
    data = arm.read_bytes()
    yield Frame(
        "Android",
        True,
        inventory("Android", [(n, a) for a, n in table]),
        lambda a: arm_slice(data, a),
    )
    for old in (True, False):
        path = (
            DEFAULT_DLL.with_name("graphwarrust-early2026.dll") if old else DEFAULT_DLL
        )
        table = named(path, OLD if old else ORIGINAL_SHA256)
        pe = PE(path)
        lab = "Win-old" if old else "Win-60"
        yield Frame(
            lab,
            False,
            inventory(lab, [(n, a) for a, n in table]),
            lambda a, pe=pe: pe.read(a - 0x180000000, 0x1200),
        )
    versions, _ = load()
    for version, images in versions.items():
        for arch, m in images.items():
            label = version + "." + arch
            names = [(n, a) for n, v in m.names.items() for a in v]
            yield Frame(label, arch == "arm64", inventory(label, names, True), m.span)


def edges(f):
    c = (
        cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_LITTLE_ENDIAN)
        if f.arm
        else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    )
    c.detail = True
    rows = {}
    for source, keys in (("B", "LG"), ("G", "C")):
        if source == "G" and "C" not in f.methods:
            continue
        start = f.methods[source]
        code = c.disasm(f.read(start), start)
        for ins in code:
            if ins.mnemonic not in ("b", "bl", "jmp", "call"):
                continue
            op = ins.operands[0]
            if op.type == cs.CS_OP_IMM:
                addr = op.imm
            elif op.type == cs.CS_OP_MEM and op.mem.base == cs.x86_const.X86_REG_RIP:
                addr = f.got.get(ins.address + ins.size + op.mem.disp)
            else:
                continue
            for k in keys:
                if f.methods[k] == addr:
                    require(k not in rows, (f.name, k))
                    kind = (
                        ("b" if f.arm else "jmp")
                        if k == "G" and not f.ordinary
                        else ("bl" if f.arm else "call")
                    )
                    require(ins.mnemonic == kind, (f.name, ins.mnemonic, kind))
                    rows[k] = ins
        require(all(k in rows for k in keys), (f.name, keys))
    if f.ordinary:
        # Old Mac: only the epilogue follows the ordinary call.
        pos = rows["G"].address + rows["G"].size
        data = f.read(f.methods["B"])
        epilogue = list(c.disasm(data[pos - f.methods["B"] :], pos, count=8))
        ops = [f"{i.mnemonic} {i.op_str}".strip() for i in epilogue]
        if f.arm:
            expected = [
                f"ldp x{r}, x{r + 1 if r == 29 else r - 1}, [sp, #{offset:#x}]"
                for r, offset in zip((29, 20, 22, 24, 26, 28), range(0x90, 0x30, -16))
            ] + ["add sp, sp, #0xa0", "ret"]
        else:
            expected = (
                ["add rsp, 0x78"]
                + [f"pop {r}" for r in ("rbx", "r12", "r13", "r14", "r15", "rbp")]
                + ["ret"]
            )
        require(ops == expected, (f.name, ops))
    return rows


def run(f, lan, glob, change):
    u = Uc(UC_ARCH_ARM64, UC_MODE_ARM) if f.arm else Uc(UC_ARCH_X86, UC_MODE_64)
    if f.arm:
        sp, pc, recv, outs = (
            UC_ARM64_REG_SP,
            UC_ARM64_REG_PC,
            UC_ARM64_REG_X0,
            (UC_ARM64_REG_X0, UC_ARM64_REG_X1),
        )
        initial = STACK + 0x3000
    else:
        sp, pc = UC_X86_REG_RSP, UC_X86_REG_RIP
        recv = UC_X86_REG_RCX if f.win else UC_X86_REG_RDI
        outs = (UC_X86_REG_RAX, UC_X86_REG_RDX)
        initial = STACK + 0x3000 - 8

    def put(addr, n):
        u.mem_write(addr, pack("<Q", n))

    def get(addr):
        return int.from_bytes(u.mem_read(addr, 8), "little")

    pages = set()

    def map_range(addr, count):
        for p in range(addr & ~4095, addr + count, 4096):
            if p not in pages:
                u.mem_map(p, 4096)
                pages.add(p)

    map_range(OBJ, 4096)
    map_range(STACK, 0x4000)
    map_range(STOP, 4096)
    for p, v in f.got.items():
        map_range(p, 8)
        put(p, v)
    b, local, g = (f.methods[k] for k in "BLG")
    code = f.read(b)
    map_range(b, len(code))
    u.mem_write(b, code)
    for p in (local, g):
        map_range(p, 4)
        u.mem_write(p, b"\xc0\x03\x5f\xd6" if f.arm else b"\xc3")
    u.reg_write(sp, initial)
    if f.arm:
        u.reg_write(UC_ARM64_REG_LR, STOP)
        u.reg_write(UC_ARM64_REG_X8, POISON ^ 0xFF)
    else:
        put(initial, STOP)
    offsets = f.addresses()
    u.reg_write(recv, OBJ)
    put(OBJ, 2)
    put(OBJ + offsets["L"], 0 if lan else f.absent_lan)
    put(OBJ + offsets["G"], 1 if glob else 0)
    seen = []

    def at(u, addr, size, _):
        if addr in (local, g):
            key = "L" if addr == local else "G"
            here = u.reg_read(sp)
            after = u.reg_read(UC_ARM64_REG_LR) if f.arm else get(here)
            sig = u.reg_read(UC_ARM64_REG_X8) if f.arm else None
            seen.append((key, u.reg_read(recv) - OBJ, after, initial - here, sig))
            if change:
                for j, r in enumerate(outs):
                    u.reg_write(r, POISON ^ (j * 0xF0))
        else:
            require(b <= addr < b + len(code), (f.name, "unexpected call", hex(addr)))

    u.hook_add(UC_HOOK_CODE, at)
    u.emu_start(b, STOP, count=160)
    require(u.reg_read(pc) == STOP, (f.name, "return", hex(u.reg_read(pc))))
    require(u.reg_read(sp) == initial + (0 if f.arm else 8), (f.name, "stack"))
    return seen


def verify(f, edges, seen, lan, glob):
    expected = [k for k, present in (("L", lan), ("G", glob)) if present]
    require([row[0] for row in seen] == expected, "order")
    for key, offset, after, depth, sig in seen:
        tail = key == "G" and not f.ordinary
        require(offset == f.addresses()[key], "receiver")
        require(
            after == (STOP if tail else edges[key].address + edges[key].size),
            "return pc",
        )
        wanted = 0xF0 if f.win else (0xA0 if f.early else 0xB0)
        if f.mac:
            wanted = (
                (0xA0 if f.arm else 0xB0) if f.ordinary else (0xB0 if f.arm else 0xD0)
            )
        require(depth == (0 if tail else wanted), "stack delta")
        if f.arm:
            require(sig == int(key == "G"), "indirect result area")
    if len(seen) == 2 and f.ordinary:
        require(seen[0][3] == seen[1][3], "changed frame")


def check_frame(f, negative):
    e = edges(f)
    for lan, glob in product((False, True), repeat=2):
        before = run(f, lan, glob, False)
        after = run(f, lan, glob, True)
        for seen in (before, after):
            verify(f, e, seen, lan, glob)
        require(before == after, "poisoned return")
    bad = 0
    if negative:
        corruptions = [(list(reversed(after)), "order")]
        for j in [0, 1]:
            for key, label in [
                (1, "receiver"),
                (2, "return pc"),
                (3, "stack delta"),
            ] + ([(4, "indirect result area")] if f.arm else []):
                fields = list(after[j])
                fields[key] = STACK if key == 4 else (0 if fields[key] else 8)
                corruptions.append(
                    (after[:j] + [tuple(fields)] + after[j + 1 :], label)
                )
        for broken, label in corruptions:
            try:
                verify(f, e, broken, True, True)
            except ValueError as exc:
                require(str(exc) == label, (label, str(exc)))
                bad += 1
            else:
                raise AssertionError((f.name, "accepted", broken))
    text = [f.name, f"B={f.methods['B']:#x}"]
    for n in ("L", "G", "C"):
        if n in e:
            text.append(f"{n}={e[n].address:#x}:{e[n].mnemonic}>{f.methods[n]:#x}")
    print(
        "frame",
        *text,
        "depth",
        [hex(x[3]) for x in after],
        "X8",
        [hex(x[4]) for x in after if f.arm],
        "rejected",
        bad,
    )
    return bad


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    counts = [check_frame(f, args.negative) for f in frames()]
    require(len(counts) == 12 and sum(counts) == (94 if args.negative else 0), counts)
    print("12 images; 96 frames;", sum(counts), "rejected")


if __name__ == "__main__":
    main()
