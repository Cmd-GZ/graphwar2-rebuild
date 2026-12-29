#!/usr/bin/env python3
"""Execute the three process() media clock checks in each verified 2.0.60 image.

Start after SystemTime::now with a synthetic return pair. Keep the original
duration_since, Result test and failure path. Stop at the success edge or
unwrap_failed entry. No host clock, OS API, save, panic or unwind runs.
"""

import argparse
from struct import unpack

from capstone import CS_OP_IMM
from capstone.x86_const import X86_REG_RIP
from unicorn import arm64_const as a, x86_const as x

import root_media_sites as sites
from android_entity_sites import REF, ORIGINAL, Static
from linux_oracle import LinuxOracle
from macos_machine import MachMachine
from macos_symbols import Mach, slices
from module_container_oracle import AndroidOracle
from media_gates import LAYOUT
from windows_machine import WindowsMachine

SITES = {(934, 104): "PNG", (1017, 104): "summary", (1091, 96): "clip"}
MSG = b"called `Result::unwrap()` on an `Err` value"
# Corresponding calls in the direct success prefix, followed by the error target.
NAMES = (
    "get_media_storage_path",
    "make_dir_recursive_absolute",
    "SystemTime>::now",
    "SystemTime>::duration_since",
    "core::result::unwrap_failed",
)


def sources():
    linux = LinuxOracle()
    got = [linux.rq(p) for p in (0x9BA8C0, 0x9BA8C8, 0x9BA678)]
    assert got == [0x8FC470, 0x8FC430, 0x925430]
    path = sites.verify("game/libgraphwarrust.so", sites.SHA256)
    yield "linux", linux, sites.elf(path, False), (0x3B00D0, 0x3EA170, *got)
    android = Static(REF, True)
    addrs = []
    for suffix in NAMES:
        (addr,) = [pc for pc, name in android.names.items() if name.endswith(suffix)]
        addrs.append(addr)
    yield (
        "android",
        AndroidOracle(),
        sites.elf(sites.verify(REF, ORIGINAL), True),
        addrs,
    )
    for tag, data in slices().items():
        im = Mach(
            tag, data, extra_crates=(b"DirAccess", b"SystemTime", b"unwrap_failed")
        )
        addrs = []
        for suffix in NAMES:
            (addr,) = [
                pc
                for name, pcs in im.names.items()
                if name.removesuffix("::<&str>").endswith(suffix)
                for pc in pcs
            ]
            addrs.append(addr)
        yield tag, MachMachine(im), sites.mac(im), addrs
    win = WindowsMachine()
    addrs = []
    for sub in (
        "16GraphwarRootNode22get_media_storage_path",
        "9DirAccess27make_dir_recursive_absolute",
        "10SystemTime3now",
        "10SystemTime14duration_since",
        "4core6result13unwrap_failed",
    ):
        (addr,) = [
            pc for pc, names in win.text.items() if any(sub in name for name in names)
        ]
        addrs.append(addr)
    yield "windows", win, sites.windows(), addrs


def target(i, vm):
    op = i.operands[0]
    if op.type == CS_OP_IMM:
        return op.imm
    assert i.mnemonic == "call" and op.mem.base == X86_REG_RIP
    return vm.rq(i.address + i.size + op.mem.disp)


def run(tag, vm, start, success, panic, ns):
    u = vm.uc
    sp = vm.alloc(0x4000) + 0x2000
    sec, nanos = divmod(ns, 10**9)
    arm = tag in ("arm64", "android")
    win = tag == "windows"
    if arm:
        pc = a.UC_ARM64_REG_PC
        u.reg_write(a.UC_ARM64_REG_SP, sp)
        u.reg_write(a.UC_ARM64_REG_X29, sp + (0x110 if tag == "android" else 0x350))
        if tag == "arm64":
            # Mac prologue and clip rebase. The panic path stores through x26 or x23.
            u.reg_write(a.UC_ARM64_REG_X27, sp + 0x1B8)
            u.reg_write(a.UC_ARM64_REG_X26, sp + 0x50)
            u.reg_write(a.UC_ARM64_REG_X23, sp + 0x50)
        u.reg_write(a.UC_ARM64_REG_X0, sec & ((1 << 64) - 1))
        u.reg_write(a.UC_ARM64_REG_X1, nanos)
    else:
        pc = x.UC_X86_REG_RIP
        u.reg_write(x.UC_X86_REG_RSP, sp)
        u.reg_write(x.UC_X86_REG_RBP, sp + 0x340)
        if win:
            assert ns % 100 == 0
            f = 116444736000000000 + ns // 100
            sec, nanos = f & 0xFFFFFFFF, f >> 32
        u.reg_write(x.UC_X86_REG_RAX, sec & ((1 << 64) - 1))
        u.reg_write(x.UC_X86_REG_RDX, nanos)
    end = panic if ns < 0 else success
    u.emu_start(start, end, count=500)
    assert u.reg_read(pc) == end, (tag, ns, hex(u.reg_read(pc)), hex(end))
    result = (
        sp
        + {
            "linux": 0x40,
            "android": 0x90,
            "arm64": 0x230,
            "x86_64": 0x230,
            "windows": 0x70,
        }[tag]
    )
    assert unpack("<QQI", vm.rd(result, 20)) == (
        int(ns < 0),
        *divmod(abs(ns), 10**9),
    ), (tag, ns)
    if ns >= 0:
        return
    if arm:
        msg, n, error, _, loc = [u.reg_read(a.UC_ARM64_REG_X0 + j) for j in range(5)]
        ret = u.reg_read(a.UC_ARM64_REG_LR)
    else:
        assert u.reg_read(x.UC_X86_REG_RSP) == sp - 8
        ret = vm.rq(sp - 8)
        if win:
            msg, n, error = map(
                u.reg_read, (x.UC_X86_REG_RCX, x.UC_X86_REG_RDX, x.UC_X86_REG_R8)
            )
            loc = vm.rq(sp + 0x20)
        else:
            msg, n, error, loc = map(
                u.reg_read,
                (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX, x.UC_X86_REG_R8),
            )
    assert n == len(MSG) and vm.rd(msg, n) == MSG
    assert unpack("<QI", vm.rd(error, 12)) == divmod(-ns, 10**9)
    addr, size, line, col = unpack("<QQII", vm.rd(loc, 24))
    assert size == len(sites.PATH) and vm.rd(addr, size) == sites.PATH
    return ret, loc, (line, col)


def check(tag, vm, sample, dest):
    locs, bodies, _ = sample
    arm = tag in ("android", "arm64")
    start, raw = bodies["process"]
    code = sites.instructions(arm, raw, start)
    assert vm.rd(start, len(raw)) == raw
    if tag == "arm64":
        for at, reg in (
            (0x16E968, "x27, sp, #0x1b8"),
            (0x16E96C, "x26, sp, #0x50"),
            (0x16F950, "x23, sp, #0x50"),
        ):
            i = code[(at - start) // 4]
            assert (i.address, i.mnemonic, i.op_str) == (at, "add", reg)
    refs = {
        p: code[j].address
        for j, p in sites.references(arm, code)
        if locs.get(p) in SITES
    }
    assert len(refs) == 3
    print(
        {"x86_64": "macOS-x86_64", "arm64": "macOS-arm64"}.get(tag, tag),
        "process",
        hex(start),
        *map(hex, dest),
    )
    calls = [(j, i) for j, i in enumerate(code) if i.mnemonic in ("bl", "call")]
    step = 100 if tag == "windows" else 1
    tests = (-step, -(10**9) - step, 0, step, 10**9 - step, 10**9)
    # Independent identification where available: Linux full prefix, Android
    # and Mac media_gates. Windows uses the common source anchors and the
    # literal following each clock site, not a replay of its full media prefix.
    directory_by_mode = {}
    if tag in LAYOUT:
        directory_by_mode = dict(zip(("PNG", "summary", "clip"), LAYOUT[tag].directory))
    elif tag == "linux":
        directory_by_mode = {"PNG": 0x3A59D8, "summary": 0x3A7C2A, "clip": 0x3A6EC3}
    else:
        labels = {}
        for index, ptr in sites.references(arm, code):
            data = sample[2](ptr, 42) or b""
            for line in (939, 1022, 1096):
                if f"src/graphwar_root_node.rs:{line} - ".encode() in data:
                    labels[code[index].address] = line
        assert sorted(labels.values()) == [939, 1022, 1096]
    seen = set()
    for k, (_, call) in enumerate(calls):
        if call.operands[0].type != CS_OP_IMM or target(call, vm) != dest[0]:
            continue
        block = calls[k : k + 4]
        assert [target(i, vm) for _, i in block] == list(dest[:4])
        (_, directory), (_, mkdir), (_, now), (j, duration) = block
        cmp_, branch = code[j + 2 : j + 4] if arm else code[j + 1 : j + 3]
        assert cmp_.mnemonic == "cmp" and cmp_.operands[1].imm == 1
        assert branch.mnemonic == ("b.eq" if arm else "je")
        result = {
            run(
                tag,
                vm,
                now.address + now.size,
                branch.address + branch.size,
                dest[4],
                ns,
            )
            for ns in tests
        }
        result.remove(None)
        ((ret, loc, key),) = result
        assert locs[loc] == key, "live Location differs from static record"
        assert key in SITES and key not in seen
        (panic,) = [i for _, i in calls if i.address + i.size == ret]
        assert target(panic, vm) == dest[4]
        assert branch.operands[0].imm < refs[loc] < panic.address
        if directory_by_mode:
            assert directory_by_mode[SITES[key]] == directory.address
        else:
            label = min(pc for pc in labels if pc > duration.address)
            assert labels[label] == key[0] + 5 and label - duration.address < 0xA00
        seen.add(key)
        print(
            f"  {SITES[key]:7s} {key[0]}:{key[1]}",
            *(hex(i.address) for i in (directory, mkdir, now, duration, branch)),
            "->",
            hex(branch.operands[0].imm),
            "loc",
            hex(loc),
            "via",
            hex(refs[loc]),
            "unwrap",
            hex(panic.address),
        )
    assert seen == set(SITES)
    print("  tested ns", tests)
    return len(seen) * len(tests)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument(
        "--negative",
        action="store_true",
        help="also corrupt a Location only in guest RAM",
    )
    args = ap.parse_args()
    if not __debug__:
        ap.error("assertions required")
    total = sum(check(*sample) for sample in sources())
    assert total == 90
    print("checked", total, "clock cases")

    if args.negative:
        tag, vm, sample, dest = next(sources())
        assert tag == "linux"
        vm.wr(0x951840 + 16, vm.rd(0x951990 + 16, 8))
        try:
            check(tag, vm, sample, dest)
        except AssertionError as err:
            if str(err) != "live Location differs from static record":
                raise
            print("rejected collapsed PNG / clip Location")
        else:
            raise RuntimeError("accepted merged Location")
