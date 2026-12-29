"""Resolve the actual layout callees and guest ABIs for campaign_layout_matrix."""

import math
import subprocess
from hashlib import sha256
from struct import pack, unpack
from typing import NamedTuple

from android_grid import symbols
from campaign_dispatch import calls
from campaign_join import function_insns
from campaign_layout_edges import BARRIERS
from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from capstone.x86 import X86_OP_IMM
from linux_oracle import _require as check
from macos_symbols import Mach
from player_machine import XMM0
from unicorn import arm64_const as arm
from unicorn import x86_const as x86
from windows_pe_check import DEFAULT_DLL


class Methods(NamedTuple):
    hash: int
    draw: int
    obstacle: int
    exits: tuple
    position_return: int
    dealloc: int


def linux(image, original):
    _, m, targets, sites = image
    if original:
        check(
            m.rq(0x9BA5A0) == 0x528070
            and all(m.rd(p, 1) == b"\xc3" for p in (0x3C6419, 0x3F16CE)),
            "Linux exits",
        )
        return Methods(0x47DEC0, 0x3F11E0, 0x3F15B0, (0x3F16CE,), 0x3C6419, 0x528070)
    legacy = any(
        n.endswith("::GraphwarPlanePosManager::get_position") for _, n in m.symbols
    )
    candidates = {pc for pc, n in m.symbols if n.endswith("::hash_one::<&u32>")}
    if legacy:
        candidates = set(m.sites("core::hash::BuildHasher::hash_one"))

    def callees(pc):
        return {dst for _, _, dst in calls(m, pc)}

    def only_ret(pc):
        [ret] = [i.address for i in function_insns(m, pc) if i.mnemonic == "ret"]
        return ret

    [hasher] = candidates & callees(targets[2]) & callees(sites[0])

    def method(name):
        return m.pick(name.replace(">::", "::") if legacy else name)

    obstacle = method("::GraphwarObstacleManager>::is_obstacle")
    return Methods(
        hasher,
        method("::GraphwarObstacleData>::draw_circle"),
        obstacle,
        (only_ret(obstacle),),
        only_ret(sites[0]),
        m.one("__rustc::__rust_dealloc"),
    )


def linux_inline_query(m, entry, hasher):
    """Locate the first bucket probe in a bot layout with loop-invariant hashing."""
    if any(target == hasher for _, _, target in calls(m, entry)):
        return None
    code = list(function_insns(m, entry))
    # Each opponent starts a fresh lookup with the same hash. Chain probes
    # jump straight to the mask, bypassing this copy of the 64-bit value.
    masks = [
        ins.address
        for i, ins in enumerate(code[:-1])
        if ins.mnemonic == "and"
        and ins.op_str == "r9, r12"
        and code[i + 1].mnemonic == "movdqu"
        and code[i + 1].op_str.endswith("[rbx + r9]")
    ]
    checks = [
        ins.address
        for ins in code
        if ins.mnemonic == "cmp" and ins.op_str == "ebp, dword ptr [r11 - 0x20]"
    ]
    check(
        len(masks) == len(checks) == 1 and masks[0] < checks[0],
        ("inline bucket", entry),
    )
    [pc] = [
        ins.address
        for i, ins in enumerate(code[:-1])
        if ins.mnemonic == "mov"
        and ins.op_str == "r9, rsi"
        and code[i + 1].mnemonic == "jmp"
        and code[i + 1].operands[0].type == X86_OP_IMM
        and code[i + 1].operands[0].imm == masks[0]
    ]
    return pc


def inline_key(vm, u, level):
    key = u.reg_read(x86.UC_X86_REG_EBP)
    slot = vm.hasher
    check(slot is not None and vm.level == level, ("inline level", level))
    check(u.reg_read(x86.UC_X86_REG_RBX) == vm.m.rq(slot - 32), "inline table")
    check(u.reg_read(x86.UC_X86_REG_R12) == vm.m.rq(slot - 24), "inline mask")
    check(u.reg_read(x86.UC_X86_REG_RSI) == vm.hashes[key], "inline key")
    return key


def darwin(image):
    _, m, _, sites = image
    arch = m.image

    def method(suffix):
        [pc] = {
            p
            for name, entries in arch.names.items()
            if name.endswith(suffix)
            for p in entries
        }
        return pc

    check(
        sites[:2]
        == (
            method("::GraphwarPlanePosManager>::get_position"),
            method("::GraphwarPathCalculator>::calculate_paths"),
        ),
        "Mach-O lookup entries",
    )
    obstacle = method("::GraphwarObstacleManager>::is_obstacle")
    cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if m.arm else Cs(CS_ARCH_X86, CS_MODE_64)

    def body(pc):
        return cs.disasm_lite(arch.span(pc), pc)

    [ret] = [pc for pc, _, op, _ in body(obstacle) if op == "ret"]
    # The arm64 mutex unlock uses a tail call. Read Some(Position) after the tag store.
    end = 0x96AC0 if m.arm else 0x192729
    [store] = [(op, arg) for pc, n, op, arg in body(sites[0]) if pc + n == end]
    check(
        store == (("str", "x8, [x19]") if m.arm else ("mov", "qword ptr [rbx], rcx")),
        "Some(Position) store",
    )
    dealloc = Mach(arch.arch, arch.data, extra_crates=(b"rustc",)).one(
        "__rustc::__rust_dealloc"
    )
    return Methods(
        method("::hash_one::<&u32>"),
        method("::GraphwarObstacleData>::draw_circle"),
        obstacle,
        (ret,),
        end,
        dealloc,
    )


def windows_math(m):
    # MinGW players use imported CRT functions for nonnegative pixel coordinates.
    def stub(fn):
        def evaluate(*_):
            bits = m.uc.reg_read(XMM0) & (2**64 - 1)
            x = unpack("<d", pack("<Q", bits))[0]
            check(math.isfinite(x) and x >= 0, (fn, x))
            m.uc.reg_write(XMM0, fp(fn(x)))

        return evaluate

    for _, name, slot in m.pe.imports():
        if name in ("floor", "ceil"):
            addr = m.alloc(16)
            m.wq(m.pe.image_base + slot, addr)
            m.hook(addr, stub(getattr(math, name)))


def mobile_or_pe(image, path):
    tag, m, targets, sites = image
    pe = tag == "windows"
    if pe:
        if path:
            windows_math(m)
        src = path or DEFAULT_DLL
        raw = subprocess.check_output(["nm", "-C", "--defined-only", src], text=True)
        check(src.read_bytes() == m.pe.data, "changed PE image")
        names = [
            (int(v[0], 16), v[2])
            for line in raw.splitlines()
            if len(v := line.split(maxsplit=2)) == 3 and v[1] in ("T", "t")
        ]
        [free] = [
            pc
            for pc, syms in m.text.items()
            if any(name.endswith("___rust_dealloc") for name in syms)
        ]
        cs = Cs(CS_ARCH_X86, CS_MODE_64)

        def length(pc):
            return min(i for i in m.text if i > pc) - pc
    else:
        entries = symbols(m)
        sizes = {pc: n for pc, n, _ in entries}
        names = [(pc, name) for pc, _, name in entries]
        [free] = {pc for pc, name in names if name.endswith("__rustc::__rust_dealloc")}
        cs = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        length = sizes.__getitem__

    def method(s):
        suffix = s if path else s.replace(">::", "::")
        [pc] = {p for p, n in names if n.endswith(suffix)}
        return pc

    def body(pc):
        return cs.disasm_lite(m.rd(pc, length(pc)), pc)

    def callees(pc):
        return {
            int(arg.lstrip("#"), 0)
            for _, _, op, arg in body(pc)
            if (op == "bl" or (op == "call" and arg.startswith("0x")))
        }

    check(
        sites[:2]
        == (
            method("::GraphwarPlanePosManager>::get_position"),
            method("::GraphwarPathCalculator>::calculate_paths"),
        ),
        (tag, "lookup entries"),
    )
    obs = method("::GraphwarObstacleManager>::is_obstacle")
    draw = method("::GraphwarObstacleData>::draw_circle")
    hashes = {
        p
        for p, n in names
        if n.endswith("::hash_one::<&u32>" if path else "::BuildHasher::hash_one")
    }
    [hasher] = hashes & callees(sites[0]) & callees(targets[2])
    for level in BARRIERS:
        check(obs in callees(targets[level]), (level, "is_obstacle"))
    [got] = [a for a, _, op, _ in body(sites[0]) if op == "ret"]
    returns = tuple(a for a, _, op, _ in body(obs) if op == "ret")
    check(len(returns) == (1 if pe else 2), (tag, returns))
    if not path:
        want = (
            (0x1800664F0, 0x180103320, 0x1801038D0, (0x1801039E7,))
            if pe
            else (0x3EC7F0, 0x4251E0, 0x425474, (0x425588, 0x4255AC))
        )
        check((hasher, draw, obs, returns) == want, (tag, "reference entries"))
    return Methods(hasher, draw, obs, returns, got, free)


def resolve(image, path):
    tag, m, targets, _ = image
    check(
        set(targets) == set(range(21)) and len(set(targets.values())) == 21,
        "layout entries",
    )
    if tag == "linux":
        methods = linux(image, path is None)
    elif tag.startswith("mac"):
        methods = darwin(image)
    else:
        methods = mobile_or_pe(image, path)
    print(
        tag,
        "player " + sha256(path.read_bytes()).hexdigest() if path else "original",
        "hash/draw/hit/position/free",
        *map(
            hex,
            (*methods[:3], *methods.exits, methods.position_return, methods.dealloc),
        ),
    )
    return methods


def invoke(vm, pc, *args):
    if vm.tag == "android":
        return vm.m.call(pc, args, max_steps=1_000_000)
    value = vm.m.invoke(pc, *args)
    return value[0] if vm.tag == "windows" else value


def fp(value):
    return unpack("<Q", pack("<d", value))[0]


def paint(vm, circle, size):
    m = vm.m
    if vm.tag == "android":
        m.call(vm.draw, (vm.raster, size, 0), circle, max_steps=1_000_000)
    elif vm.tag == "windows":
        x, y, r = circle
        m.uc.reg_write(x86.UC_X86_REG_XMM2, fp(x))
        m.uc.reg_write(x86.UC_X86_REG_XMM3, fp(y))
        m.wr(m.SP + 0x28, pack("<dQ", r, 0))
        m.invoke(vm.draw, vm.raster, size)
    else:
        for i, v in enumerate(circle):
            m.uc.reg_write((arm.UC_ARM64_REG_D0 if vm.arm else XMM0) + i, fp(v))
        m.invoke(vm.draw, vm.raster, size, 0)
