#!/usr/bin/env python3
"""Recover both connection handlers' static registration lists from pinned game images.

Only the setup paths with a live Weak owner are followed. This is a check of the
two automatic forwarding lists, not a search for all possible socket writers.
No game code is executed. The Windows addresses below are RVAs.
"""

import argparse
import csv
import json
import struct

from capstone import (
    CS_OP_IMM,
    CS_OP_MEM,
    CS_OP_REG,
    Cs,
    CS_ARCH_ARM64,
    CS_ARCH_X86,
    CS_MODE_ARM,
    CS_MODE_64,
)

import event_tags
import win_names
from itch_reference import ROOT, REF, expected, require, fingerprint
from windows_pe_check import DEFAULT_DLL, load_dll
from macos_symbols import images


# subscribe_to_event, first argument materializations, actual forward_event targets.
# Linux/Android inline the server constructor into game_server_thread.
SITES = {
    "linux": (0x3D38F0, (0x459A75, 0x45084A), (0x459690, 0x45A560)),
    "android": (0x486BC8, (0x48B0D0, 0x483A28), (0x48AC54, 0x48BADC)),
    "windows": (0x134960, (0x180CC3, 0x1A0E85), (0x1808E0, 0x19F460)),
    "mac_x86_64": (0x33040, (0x36E7E, 0x52B68), (0x36B00, 0x51C80)),
    "mac_arm64": (0xEDE7C, (0x14D280, 0xF552C), (0x14CED0, 0xF4650)),
}


def q(data, addr):
    return struct.unpack_from("<Q", data, addr)[0]


def elf(path, digest):
    data = path.read_bytes()
    require(fingerprint(data) == digest, "ELF digest")
    (header,) = struct.unpack_from("<Q", data, 32)
    stride, count = struct.unpack_from("<HH", data, 54)
    segments = [struct.unpack_from("<IIQQQQ", data, header + stride * i) for i in range(count)]
    memory = bytearray(max(va + n for t, flags, offset, va, pa, n in segments if t == 1))
    for t, flags, offset, va, pa, n in segments:
        if t == 1:
            memory[va : va + n] = data[offset : offset + n]
    for t, flags, offset, va, pa, n in segments:
        if t == 2:
            tags = dict(struct.iter_unpack("<QQ", data[offset : offset + n]))
            relas = memory[tags[7] : tags[7] + tags[8]]
            for addr, info, addend in struct.iter_unpack("<QQQ", relas):
                if info in (8, 1027):
                    struct.pack_into("<Q", memory, addr, addend)
    return memory


def check_coff():
    obj = win_names.PE(DEFAULT_DLL)
    text = obj.sec(".text")
    symbols = {k: text["vaddr"] + v for k, v, sec, *_ in obj.symbols() if sec == text["idx"]}

    def method(*parts):
        prefix = "_ZN12graphwarrust" + "".join(f"{len(part)}{part}" for part in parts) + "17h"
        (result,) = [rva for k, rva in symbols.items() if k.startswith(prefix)]
        return result

    register, _, forwards = SITES["windows"]
    assert method("graphwar_event_handler", "GraphwarEventHandler", "subscribe_to_event") == register
    for side, fn in zip(("client", "server"), forwards):
        assert (
            method(
                f"graphwar_{side}_connection_handler",
                f"Graphwar{side.title()}ConnectionHandler",
                "forward_event",
            )
            == fn
        )


def platforms():
    linux = elf(REF / "game/libgraphwarrust.so", expected("linux")["libgraphwarrust.so"])
    assert q(linux, 0x9BAC98) == 0x3C2530 and q(linux, 0x9BAC88) == SITES["linux"][0]
    # Independent positive control for the same GOT resolution as subscribe_to_event.
    control = Slice("linux", False, linux)
    assert control.step(next(control.code(0x3C30C1, 6))) == 0x3C2530
    yield "linux", False, linux
    path = REF / "steam/android-2.0.60/libgraphwarrust.so"
    yield (
        "android",
        True,
        elf(path, (14979192, "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df")),
    )
    pe = load_dll(DEFAULT_DLL)
    check_coff()
    assert pe.image_base == 0x180000000
    data = bytearray(pe.size_of_image)
    for s in pe.sections:
        off = s["rawptr"]
        data[s["vaddr"] : s["vaddr"] + s["rawsize"]] = pe.data[off : off + s["rawsize"]]
    yield "windows", False, data
    for arch, mach in images().items():
        key = "mac_" + arch
        reg, _, forwards = SITES[key]
        assert reg == mach.one(
            "<graphwarrust::graphwar_event_handler::GraphwarEventHandler>::subscribe_to_event"
        )
        for side, fn in zip(("client", "server"), forwards):
            owner = f"graphwar_{side}_connection_handler::Graphwar{side.title()}ConnectionHandler"
            assert fn == mach.one(f"<graphwarrust::{owner}>::forward_event")
        yield key, arch == "arm64", mach.data


SP = 0x40000000


class Slice:
    """Propagate constants in a known straight-line constructor slice; ignore error exits."""

    def __init__(self, key, arm, data):
        self.data = data
        self.cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
        self.cs.detail = True
        self.regs = {"sp": SP, "rsp": SP, "rbp": SP + 0x4000, "xzr": 0}
        self.stack = {}
        self.win = key == "windows"
        self.clobber = (
            [f"x{i}" for i in range(19)]
            if arm
            else ["rax", "rcx", "rdx", "r8", "r9", "r10", "r11"] + ([] if self.win else ["rdi", "rsi"])
        )
        self.args = (
            ("x1", "x2", "x4") if arm else ("rdx", "r8", "shadow") if self.win else ("rsi", "rdx", "r8")
        )

    def code(self, pc, size):
        return self.cs.disasm(bytes(self.data[pc : pc + size]), pc)

    def addr(self, m):
        base = self.regs.get(self.reg(m.base))
        if not m.index and base is not None:
            return base + m.disp

    def reg(self, r):
        name = self.cs.reg_name(r)
        if name.startswith("w"):
            return "x" + name[1:]
        if name.startswith("e"):
            return "r" + name[1:]
        return name.removesuffix("d") if name[1:2].isdigit() else name

    def value(self, o):
        if o.type == CS_OP_IMM:
            return o.imm
        if o.type == CS_OP_REG:
            return self.regs.get(self.reg(o.reg))
        assert o.type == CS_OP_MEM
        p = self.addr(o.mem)
        if p is not None and 0 <= p < len(self.data) - 7:
            return q(self.data, p)
        return self.stack.get(p)

    def step(self, ins):
        self.regs["rip"] = ins.address + ins.size
        m, ops = ins.mnemonic, ins.operands
        if m in ("bl", "call"):
            return self.value(ops[0])
        if m not in ("adr", "adrp", "lea", "add", "mov", "stp", "str", "ldr", "ldp"):
            return
        if m in ("str", "stp") or (m == "mov" and ops[0].type == CS_OP_MEM):
            mem, items = (ops[-1], ops[:-1]) if m != "mov" else (ops[0], ops[1:])
            p = self.addr(mem.mem)
            if p and p >= SP - 0x1000:
                for i, item in enumerate(items):
                    v = self.value(item)
                    if isinstance(v, tuple):
                        self.stack[p], self.stack[p + 8] = v
                    else:
                        self.stack[p + 8 * i] = v
                if p == SP + 0x20:
                    self.regs["shadow"] = self.stack[p]
            return
        dest = self.reg(ops[0].reg)
        if m == "ldp":
            p = self.addr(ops[2].mem)
            pair = (self.stack.get(p), self.stack.get(p + 8)) if p else (None, None)
            self.regs[dest], self.regs[self.reg(ops[1].reg)] = pair
            return
        if m == "lea":
            v = self.addr(ops[1].mem)
        elif m == "add":
            src, delta = self.value(ops[-2]), self.value(ops[-1])
            v = src + delta if src is not None and delta is not None else None
        else:
            v = self.value(ops[1])
            if m == "ldr" and dest == "q0":
                ptr = self.addr(ops[1].mem)
                v = (v, q(self.data, ptr + 8))
        self.regs[dest] = v


def registrations(key, arm, data, side):
    target, starts, forwards = SITES[key]
    s = Slice(key, arm, data)
    n, explicit = (24, 2) if side == 0 else (37, 6)
    if key == "linux" and side == 1:
        # The thread initialized its live loop cursor before constructing modules.
        s.step(next(s.code(0x450267, 8)))
        assert s.regs["rbx"] == SP + 0x150
    calls = []
    for ins in s.code(starts[side], 0x900):
        called = s.step(ins)
        if called == target:
            ptr, size, vt = (s.regs[r] for r in s.args)
            assert ptr is not None and size is not None and vt is not None, (
                key,
                side,
                hex(ins.address),
                ptr,
                size,
                vt,
            )
            calls.append((ptr, size, vt, ins.address))
            if len(calls) == explicit + 1:
                break
        if ins.mnemonic in ("call", "bl"):
            for name in s.clobber:
                s.regs.pop(name, None)
    assert len(calls) == explicit + 1, (key, side, calls)
    first, length, table, pc = calls.pop()
    (base,) = [p for p in s.stack if s.stack[p] == first and s.stack.get(p + 8) == length]
    pairs = [(s.stack[base + 16 * i], s.stack[base + 16 * i + 8]) for i in range(n)]
    # The iterator is stored as (begin=0, end=n) immediately before the &str pairs.
    assert s.stack[base - 16] == 0 and s.stack[base - 8] == n
    final = list(s.code(pc, 24))[1:5]
    (stride,) = [i for i in final[:2] if i.mnemonic == "add" and i.operands[-1].imm == 16]
    assert s.value(stride.operands[0]) == base + 8
    (inc,) = [i for i in final[:2] if i is not stride]
    assert inc.mnemonic == "inc" or (inc.mnemonic == "add" and inc.operands[-1].imm == 1)
    assert s.value(inc.operands[0]) == 1 and inc.operands[0].reg == final[2].operands[0].reg
    assert final[2].mnemonic == "cmp" and final[2].operands[-1].imm == n + 1
    assert final[3].mnemonic in ("b.ne", "jne") and final[3].operands[0].imm < pc
    body = q(data, table + 32) - (0x180000000 if s.win else 0)
    closure = Slice(key, arm, data)
    for ins in closure.code(body, 72):
        if ins.mnemonic in ("jmp", "b"):
            assert closure.regs[closure.args[0]] == forwards[side]
            break
        closure.step(ins)
    else:
        raise ValueError("missing forward_event tail call")
    return calls, pairs, table, body, pc


def event_ids():
    image = event_tags.Image(REF / "game/libgraphwarrust.so")
    decoded = event_tags.Decoder(image).decode()
    ids = {row["name"]: row["disc"] for row in decoded}
    assert len(ids) == 72 and set(ids.values()) == set(range(74)) - {63, 65}
    (row,) = [r for r in decoded if r["disc"] == 3]
    assert row["name"] == "subscribe_event" and row["tag"] == 3 and row["match"] == 0x3D47A2
    assert row["disc_at"] == 0x3D47DF
    cs = Cs(CS_ARCH_X86, CS_MODE_64)
    cs.detail = True
    code = list(cs.disasm(image.read(row["match"], 0x3D47E9 - row["match"]), row["match"]))
    # String occupies the first three payload words. The prototype's ID is zero.
    assert [(i.operands[0].mem.disp, i.operands[1].imm) for i in code[:4]] == [
        (8, 0),
        (16, 1),
        (24, 0),
        (32, 0),
    ]
    assert code[4].operands[1].imm & ((1 << 64) - 1) == 1 << 63
    assert code[5].mnemonic == "or" and code[5].operands[1].imm == 3
    assert [(i.address, i.op_str) for i in code if i.mnemonic in ("call", "jmp")] == [
        (0x3D47DA, "0x3e6830"),
        (0x3D47E4, "0x3d4c5c"),
    ]
    return ids


def check(key, arm, data, side, ids, listing):
    direction = ("client", "server")[side]
    f = ("manager_callbacks.tsv", "subscriber_slots.tsv")[side]
    with (ROOT / "fixtures" / f).open() as src:
        rows = [
            r
            for r in csv.DictReader(src, delimiter="\t")
            if r["module"] == f"graphwar_{direction}_connection_handler"
        ]
    calls, pairs, vt, body, pc = registrations(key, arm, data, side)
    tables = [v for _, _, v, _ in calls] + [vt]
    if key != "windows":
        assert tables == [int(r[key + "_vt"], 16) for r in rows]
        assert body == int(rows[-1][key + "_body"], 16)
    singles = [(p, n) for p, n, v, _ in calls]
    names = [data[p : p + n].decode("ascii") for p, n in singles + pairs]
    assert names == [name for r in rows for name in r["consumer"].split(",")]
    assert len(names) == len(set(names)) == (26, 43)[side]
    tags = [ids[name] for name in names]
    assert 3 not in tags and tags[len(calls)] == (1, 13)[side]
    if side:
        assert tags[4:6] == [5, 10] and len(pairs) == 37
        # Replace a single equal-length name in a disposable copy only.
        k = tags.index(27) - len(calls)
        p, n = pairs[k]
        assert data[p : p + n] == b"life_info_event" and n == len("subscribe_event")
        copy = bytearray(data)
        copy[p : p + n] = b"subscribe_event"
        reread = registrations(key, arm, copy, side)[1]
        changed = [ids[copy[start : start + length].decode("ascii")] for start, length in reread]
        expected = tags[len(calls) :]
        expected[k] = 3
        assert changed == expected
    print(
        key,
        direction,
        len(calls),
        "single,",
        len(pairs),
        "bulk, call/table/FnMut/forward_event",
        *(hex(i) for i in (pc, vt, body, SITES[key][2][side])),
    )
    if listing:
        print("   ", *[f"{tag}:{name}" for tag, name in zip(tags, names)])


def archived():
    with (ROOT / "fixtures/protocol_live_frames.jsonl").open() as f:
        meta = json.loads(next(f))
        frames = [json.loads(line) for line in f]
    assert meta["frames_deduped"] == len(frames) == 1717 and len({r["event"] for r in frames}) == 56
    for r in frames:
        assert list(json.loads(bytes.fromhex(r["hex"]))) == [r["event"]]
        assert r["tag"] != 3 and r["event"] != "Subscribe"
    assert sum(r["event"] == "TickRequest" and r["dir"] == "client→server" for r in frames) == 163
    assert sum(r["event"] == "LifeInfo" and r["dir"] == "server→client" for r in frames) == 144
    with (ROOT / "fixtures/remote_output_truth.jsonl").open() as f:
        logs = [r for r in map(json.loads, f) if r["tag"] == 3]
    assert {r["upstream"] for r in logs} == {True, False}
    assert all("Discriminant(3)" in r["line"] and "can't handle event" in r["line"] for r in logs)
    for file, loc, field in (
        ("client_remote_dispatch_truth", "line_77", "stream_writes"),
        ("remote_dispatch_truth", "line_129", "emitted_events"),
    ):
        with (ROOT / "fixtures" / f"{file}.jsonl").open() as f:
            (row,) = [r for r in map(json.loads, f) if r.get("tag") == 3]
        assert row["event"] == "Subscribe" and row["logs"][0]["loc"] == loc
        assert row["logs"][0]["kind"].startswith("default_unhandled")
        assert all(
            not row[name]
            for name in ("calls", "direct_queue", "inline_writes", "modules_queried", field)
        )
    print("Archived frames: 0/1717 Subscribe. Both synthetic directions have unhandled tag 3.")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--list", action="store_true", help="show names in registration order")
    args = p.parse_args()
    if not __debug__:
        p.error("Python assertions required")
    ids = event_ids()
    for key, arm, data in platforms():
        for i in (0, 1):
            check(key, arm, data, i, ids, args.list)
    archived()


if __name__ == "__main__":
    main()
