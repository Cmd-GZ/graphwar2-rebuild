#!/usr/bin/env python3
"""Run the two remote-join call sites on the five supplied 2.0.60 images.

Begin after address parsing or channel receive. Keep the original RefCell
checks, pointer arithmetic and borrow release. Intercept the backend at entry
and the panic before unwinding. Also run the complete standalone COFF method.
"""
import argparse
import struct

from unicorn import UC_HOOK_CODE
from unicorn import arm64_const as arm, x86_const as x86

from linux_oracle import LinuxOracle
from macos_closures import direct_calls
from macos_machine import MachMachine
from macos_symbols import images
from module_container_oracle import AndroidOracle
from room_lookup_oracle import V4, V6
from windows_machine import WindowsMachine


def machines():
    # Each partial block gives start, end, root register and incoming
    # address offset relative to the stack (frame pointer on Intel macOS).
    vm = LinuxOracle()
    assert vm.rq(0x9baab0) == 0x5159a0 and vm.rq(0x9ba6d0) == 0x9252f0
    yield 'Linux', vm, 0x5159a0, 0x9252f0, (
        (0x3b330d, 0x3b2270, x86.UC_X86_REG_RBX, 0xd0),
        (0x4f9216, 0x4f9246, x86.UC_X86_REG_RAX, 0x260),
    )
    yield 'Android', AndroidOracle(), 0x407b9c, 0x836c70, (
        (0x3a9448, 0x3a9480, arm.UC_ARM64_REG_X19, 0x1590),
        (0x450d50, 0x450d7c, arm.UC_ARM64_REG_X8, 0xa0),
    )
    vm = WindowsMachine()
    base = vm.pe.image_base
    backend = vm.method(('graphwar_backend', 'GraphwarBackend'), 'start_client_to_remote_server', 0x12fbe0)
    yield 'Windows', vm, backend, base + 0x135f430, (
        (base + 0x1d49be, base + 0x1d38ef, x86.UC_X86_REG_RSI, 0xa0),
        (base + 0x3d9a5, base + 0x3d9d4, x86.UC_X86_REG_RAX, 0x270),
    )
    for m in images().values():
        vm = MachMachine(m)
        remote = m.one('<graphwarrust::graphwar_backend::GraphwarBackend>::start_client_to_remote_server')
        root = m.one('<graphwarrust::graphwar_root_node::GraphwarRootNode>::process_button_pressed')
        rooms = m.one('<graphwarrust::graphwar_lan_vbox::GraphwarLanVBox as '
                      'godot_core::gen::classes::v_box_container::re_export::IVBoxContainer>::process')
        for caller in (root, rooms):
            assert sum(dst == remote for _, dst in direct_calls(m, caller)) == 1
        if vm.arm:
            yield 'macOS arm64', vm, remote, 0x4e2a2c, (
                (0x163268, 0x163298, arm.UC_ARM64_REG_X19, 0x1580),
                (0x1363dc, 0x136404, arm.UC_ARM64_REG_X8, 0x120),
            )
        else:
            yield 'macOS x86_64', vm, remote, 0x5b1b60, (
                (0x11ef6c, 0x11df72, x86.UC_X86_REG_R13, -0x1600),
                (0x15b898, 0x15b8c6, x86.UC_X86_REG_RAX, -0x128),
            )


def run(name, vm, backend, panic, blocks):
    win = isinstance(vm, WindowsMachine)
    a64 = isinstance(vm, AndroidOracle) or getattr(vm, 'arm', False)
    if a64:
        arg, addr, pc, sp = (arm.UC_ARM64_REG_X0, arm.UC_ARM64_REG_X1,
                             arm.UC_ARM64_REG_PC, arm.UC_ARM64_REG_SP)
    else:
        arg, addr = vm.ARGS[:2] if win else (x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI)
        pc, sp = x86.UC_X86_REG_RIP, x86.UC_X86_REG_RSP
    uc = vm.uc
    root = vm.alloc(0x1700)
    cell = vm.alloc(0x560)
    stack = (vm.alloc(0x6000) + 0x2000) & -16
    fp = stack + 0x1800
    vm.wq(root + 0x1668, cell)
    vm.wr(cell, struct.pack('<3Q', 1, 1, 0))
    calls = []

    def trace(uc, site, *_):
        ptr = uc.reg_read(arg)
        if site == panic:
            source, length, line, col = struct.unpack('<QQII', vm.rd(ptr, 24))
            assert vm.rd(source, length) == b'src/graphwar_root_node.rs'
            calls.append((line, col))
            uc.emu_stop()
            return
        assert ptr == cell + 24 and vm.rq(cell + 16) == 2**64 - 1
        calls.append(vm.rd(uc.reg_read(addr), 32))
        if a64:
            uc.reg_write(pc, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            ret = uc.reg_read(sp)
            uc.reg_write(pc, vm.rq(ret))
            uc.reg_write(sp, ret + 8)

    for site in (backend, panic):
        uc.hook_add(UC_HOOK_CODE, trace, begin=site, end=site)

    def examine(start, end, reg, offset, location, standalone=False):
        for value, borrow in ((V4, 0), (V6, 0), (V4, 1), (V6, 2**64 - 1)):
            vm.wq(cell + 16, borrow)
            before = vm.rd(cell, 0x560), vm.rd(root, 0x1700)
            source = (fp if offset < 0 else stack) + offset
            vm.wr(source, value)
            calls.clear()
            uc.reg_write(sp, stack)
            if a64:
                # The VBox receive loop keeps the exclusive borrow marker in x27.
                uc.reg_write(arm.UC_ARM64_REG_X27, 0)
                if location == (630, 22):
                    marker = 0x450c7c if isinstance(vm, AndroidOracle) else 0x136310
                    uc.emu_start(marker, marker + 4, count=1)
                    assert uc.reg_read(arm.UC_ARM64_REG_X27) == 2**64 - 1
            else:
                uc.reg_write(x86.UC_X86_REG_RBP, fp)
            uc.reg_write(reg, root)
            if standalone:
                uc.reg_write(addr, source)
                vm.wq(stack, end)
            uc.emu_start(start, end, count=64)
            assert calls == [location if borrow else value], (name, hex(start), calls)
            assert uc.reg_read(pc) == (panic if borrow else end)
            assert before == (vm.rd(cell, 0x560), vm.rd(root, 0x1700))

    for block, location in zip(blocks, [(398, 34), (630, 22)], strict=True):
        examine(*block, location)
    if win:
        standalone = vm.method(('graphwar_root_node', 'GraphwarRootNode'), 'process_join_button_pressed', 0x1d68a0)
        examine(standalone, vm.END, arg, 0x80, (630, 22), True)
    print(name, 'IP 398:34, list 630:22, IPv4 + scoped IPv6, shared + exclusive borrow conflicts',
          '+ COFF method' if win else '')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.parse_args()
    for args in machines():
        run(*args)
