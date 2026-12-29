"""Exercise the four non-Linux 2.0.60 gdext_rust_init exports without loading Godot.

Emulate the exported entry and load_library. Stand in for the engine interface,
current thread, panic hook and allocation. Do not run either layer callback.
"""

import argparse
import re
import subprocess
from struct import pack

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as a, x86_const as x
from crossarch_emu import elf_dynsyms
from linux_oracle import _require as check
from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import AndroidOracle
from win_names import PE
from windows_broker_edges import exports
from windows_machine import WindowsMachine

# Export, loader, minimum-level write, initialization, deinitialization.
# Windows uses VAs at the preferred image base; Mach-O uses unslid slice VAs.
SITES = {
    "windows": (0x18009C680, 0x1800B88C0, 0x1800B896B, 0x1800B8A10, 0x1800B8B20),
    "android": (0x496014, 0x3B2AB4, 0x3B2B60, 0x3B2C1C, 0x3B2CCC),
    "x86_64": (0xD9A90, 0x41970, 0x41A23, 0x41AD0, 0x41B70),
    "arm64": (0xB2AA4, 0xE14CC, 0xE1578, 0xE1620, 0xE16D0),
}
# godot_ffi::initialize, std::thread::current, allocator shim, alloc, set_hook.
STUBS = {
    "windows": (0x1812CA4E0, 0x181314B20, 0x1801E3190, 0x1801E3150, 0x181312B60),
    "android": (0x7EDD34, 0x81AEDC, 0x4D9400, 0x4D93F0, 0x81A278),
    "x86_64": (0x533A80, 0x55B8C0, 0x196400, 0x1963C0, 0x55AE30),
    "arm64": (0x46CCA0, 0x495098, 0x174080, 0x174070, 0x494688),
}


def verify_names(tag, m):
    entry, loader, _, begin, end = SITES[tag]
    names = ("__gdext_load_library", "ffi_initialize_layer", "ffi_deinitialize_layer")
    if tag == "windows":
        exports(PE(m.pe.path), entry - m.pe.image_base)
        index = m.text
    elif tag == "android":
        rows = elf_dynsyms(m.data, m.secmap)
        check(
            [
                (info, addr)
                for name, info, section, addr, _ in rows
                if name == "gdext_rust_init" and section
            ]
            == [(0x12, entry)],
            "ELF export",
        )
        table = subprocess.check_output(
            ["llvm-nm", "--defined-only", "-"], input=m.data
        ).decode()
        index = {}
        for addr, name in re.findall(r"(?m)^([0-9a-fA-F]+) [Tt] (\S+)$", table):
            index.setdefault(int(addr, 16), set()).add(name)
    else:
        table = subprocess.check_output(
            ["llvm-objdump", "--macho", "--exports-trie", "-"], input=m.image.data
        ).decode()
        found = re.findall(r"(?m)^(0x[0-9a-fA-F]+) +_gdext_rust_init$", table)
        check([int(s, 16) for s in found] == [entry], "Mach export")
        for pc, name in zip((loader, begin, end), names):
            check(
                m.image.one(
                    f"godot_core::init::{name}::<graphwarrust::GraphwarExtension>"
                )
                == pc,
                name,
            )
        return
    for pc, name in zip((loader, begin, end), names):
        prefix = f"_ZN10godot_core4init{len(name)}{name}17h"
        check(any(s.startswith(prefix) for s in index[pc]), (tag, name))


def validate(data, ctx, begin, end):
    check(data[:8] == bytes(4) + b"\xa5" * 4, "minimum level and padding")
    check(data[8:16] == pack("<Q", ctx), "context")
    check(data[16:] == pack("<QQ", begin, end), "callbacks")


def trial(tag, m):
    verify_names(tag, m)
    entry, loader, store, begin, end = SITES[tag]
    arm = tag in ("arm64", "android")
    if arm:
        args = [a.UC_ARM64_REG_X0 + i for i in range(3)]
        ip, result = a.UC_ARM64_REG_PC, a.UC_ARM64_REG_X0
    else:
        args = m.ARGS[:3] if tag == "windows" else m.args[:3]
        ip, result = x.UC_X86_REG_RIP, x.UC_X86_REG_RAX
    proc, lib, buf, thread = [m.alloc(64) for _ in range(4)]
    out = buf + 16
    m.wr(buf, b"\xa5" * 64)
    m.wr(thread, pack("<3Q", 2, 1, 0xA510C))
    order = []
    blocks = []
    writes = []

    def trace(uc, pc, *_):
        # Do not enter engine APIs or execute either layer callback.
        check(
            pc in STUBS[tag] or entry <= pc < entry + 24 or loader <= pc < store + 64,
            (tag, "unexpected target", hex(pc)),
        )
        if pc == loader:
            check(
                not order and [uc.reg_read(r) for r in args] == [proc, lib, out],
                "loader arguments",
            )
            order.append("load")
            return
        if pc not in STUBS[tag]:
            return
        kind = STUBS[tag].index(pc)
        order.append(kind)
        p, q, r = (uc.reg_read(reg) for reg in args)
        value = 0
        if kind == 0:
            check((p, q, r & 255) == (proc, lib, 1), "engine setup")
        elif kind == 1:
            value = thread
        elif kind == 3:
            check((p, q) == ((8 if not blocks else 32), 8), "allocation")
            value = m.alloc(p)
            blocks.append(value)
        elif kind == 4:
            check(p == blocks[0] and m.rq(p) == 0xA510C, "hook")
        uc.reg_write(result, value)
        if arm:
            uc.reg_write(ip, uc.reg_read(a.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(x.UC_X86_REG_RSP)
            uc.reg_write(x.UC_X86_REG_RSP, sp + 8)
            uc.reg_write(ip, m.rq(sp))

    def update(uc, access, addr, size, value, _):
        writes.append((uc.reg_read(ip), addr - out, size))

    m.uc.hook_add(UC_HOOK_CODE, trace)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, update, begin=buf, end=buf + 63)
    ret = m.invoke(entry, proc, lib, out)
    check((ret[0] if tag == "windows" else ret) & 255 == 1, (tag, "return"))
    check(order == ["load", 0, 1, 2, 3, 4, 2, 3] and m.rq(thread) == 1, (tag, order))
    check(m.rq(blocks[1]) == lib, "library handle")
    check(
        len(writes) == 4
        and writes[0] == (store, 0, 4)
        and [(d, n) for _, d, n in writes[1:]] == [(8, 8), (16, 8), (24, 8)],
        (tag, writes),
    )
    check(m.rd(buf, 16) == m.rd(out + 32, 16) == b"\xa5" * 16, (tag, "output guards"))
    data = m.rd(out, 32)
    validate(data, blocks[1], begin, end)
    for altered, reason in (
        (pack("<I", 2) + data[4:], "minimum level and padding"),
        (data[:8] + bytes(8) + data[16:], "context"),
        (data[:16] + data[24:] + data[16:24], "callbacks"),
    ):
        try:
            validate(altered, blocks[1], begin, end)
        except AssertionError as error:
            check(str(error) == reason, error)
        else:
            raise AssertionError(("accepted", tag, reason))
    print(
        tag,
        *(hex(v) for v in SITES[tag]),
        "level=0 writes",
        *[hex(v) for v, _, _ in writes],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.parse_args()
    if not __debug__:
        parser.error("keep upstream assertions enabled")
    trial("windows", WindowsMachine())
    trial("android", AndroidOracle())
    mac = images()
    for arch in ("x86_64", "arm64"):
        trial(arch, MachMachine(mac[arch], lse=True))
    print("PASS 4 exports, 8 layer pointers, 12 rejected mutations")


if __name__ == "__main__":
    main()
