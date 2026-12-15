#!/usr/bin/env python3
"""Recover the root's writer and reference-counted fields from drop glue.

Linux has three copies of both routines. Check direct and GOT calls, FDE
splits, the object vtable and both discriminants. The Mac v0 symbols provide
type arguments missing from the Linux and Android Rc::drop_slow entries.
"""
import argparse
from collections import Counter
import re
import struct
import subprocess

ROOT = 'graphwarrust::graphwar_root_node::GraphwarRootNode'
WRITER = 'graphwarrust::graphwar_video_writer::GraphwarVideoWriter'
OPTION = f'core::option::Option<{WRITER}>'
ROOT_G = (0x3ba4c0, 0x419fa0, 0x4db3c0)
WRITER_G = (0x3b7860, 0x418bf0, 0x4d9c90)
PAIRS = ((0x3ba77e, 0x3baa01), (0x41a25b, 0x41a4d9), (0x4db67b, 0x4db8f9))
PROCESS = (0x3a7adf, 0x3a88ac)
BUTTONS = (0x3b1b4a, 0x3b3c32, 0x3b403d, 0x3b4052, 0x3b41b0, 0x3b42bd)
# Declaration order inferred from the normal drop path. One target, 5268d0,
# has no *entry* in the Ghidra census, only two interior instruction fragments.
RC = (
    (0x1620, 0x525030, 'godot_core::obj::base_init::InitState'),
    (0x16b8, 0x524f70, 'button_manager::ButtonManager'),
    (0x16c0, 0x525350, 'function_button_manager::FunctionButtonManager'),
    (0x1668, 0x525f60, 'graphwar_backend::GraphwarBackend'),
    (0x16c8, 0x527740, 'graphwar_play_screen_control::GraphwarPlayScreenControl'),
    (0x16d0, 0x524900, 'graphwar_campaign_control::GraphwarCampaignControl'),
    (0x16d8, 0x5273a0, 'graphwar_lobby_control::GraphwarLobbyControl'),
    (0x16e0, 0x5278c0, 'graphwar_player_screen_control::GraphwarPlayerScreenControl'),
    (0x16e8, 0x524ca0, 'graphwar_replay_control::GraphwarReplayScreenControl'),
    (0x16f0, 0x5268d0, 'graphwar_audio_control::GraphwarAudioControl'),
    (0x16a0, 0x526d80, 'graphwar_texture_loader::GraphwarTextureLoader'),
    (0x16a8, 0x525bd0, 'graphwar_player_config::GraphwarPlayerConfig'),
    (0x16b0, 0x525200, 'graphwar_logger::GraphwarLogger'),
)
SPLIT = {0x4db3d8: 0x4db3c0, 0x524f7d: 0x524f70, 0x527781: 0x527740,
         0x524906: 0x524900, 0x524cbc: 0x524ca0, 0x52691c: 0x5268d0,
         0x52699b: 0x5268d0, 0x526ea1: 0x526d80, 0x525263: 0x525200}


def slow(t):
    cell = f'Cell<{t}>' if t.startswith('godot_core::') else f'RefCell<graphwarrust::{t}>'
    return f'<alloc::rc::Rc<core::cell::{cell}>>::drop_slow'


def validate(ctx, starts):
    """Recheck the Linux evidence used in global_triage without loading a VM."""
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64

    direct, rips, _ = ctx.index()
    if ctx.rel.get(0x9bac98) != 0x3c2530 or 0x3c30c1 not in rips[0x9bac98]:
        raise ValueError('GOT control')
    if (ctx.rel[0x951128] != ROOT_G[0] or ctx.elf.read(0x951130, 16) != struct.pack('<QQ', 0x1708, 8)
            or sorted(rips[0x951128]) != [0x4253ee, 0x42fe73]
            or 0x425433 not in rips[0x1c1b57] or ctx.elf.read(0x1c1b57, len(ROOT)) != ROOT.encode()):
        raise ValueError('root vtable')
    targets = [t for _, t, _ in RC]
    slots = [(pc, dest) for slot, dest in ctx.rel.items() if dest in targets for pc in rips.get(slot, [])]
    result = {}
    for i, (root, drop, pair) in enumerate(zip(ROOT_G, WRITER_G, PAIRS)):
        sites = (*PROCESS, *BUTTONS, *pair) if i == 0 else pair
        if tuple(sorted(direct[drop])) != sites or any(ctx.fde_extent(pc)[0] != root for pc in pair):
            raise ValueError(f'writer drop calls at {root:#x}')
        if [t for pc, t in sorted(slots) if root <= pc < root + 0x300] != targets:
            raise ValueError(f'Rc order at {root:#x}')
        result[root] = ('drop-glue', f'core::ptr::drop_in_place<{ROOT}>',
                        f'观测 根节点析构，Rc 顺序一致，+0xc8 经 {pair[0]:#x} 调用 {drop:#x}')
        result[drop] = ('drop-glue', f'core::ptr::drop_in_place<{OPTION}>',
                        f'观测 {root:#x} 的 +0xc8 析构，Some 依次释放编码器和两个字节缓冲')
    for off, target, t in RC:
        if target != 0x5268d0:
            result[target] = ('spec-rc', slow(t),
                              f'观测 三处根节点析构的 +{off:#x} 强计数归零分支。具体类型按八份 Mac 顺序推断')
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    for owner in {*targets, *ROOT_G, *WRITER_G}:
        start, end = ctx.fde_extent(owner)
        part = {p for p in starts if start <= p < end}
        if start != owner or part != ({owner} & result.keys()) | {a for a, h in SPLIT.items() if h == owner}:
            raise ValueError(f'FDE coverage {owner:#x}')
        if owner not in SPLIT.values():
            continue
        insns = list(md.disasm(ctx.elf.read(start, end - start), start))
        if insns[-1].address + insns[-1].size != end:
            raise ValueError(f'incomplete decode {owner:#x}')
        for addr in part - {owner}:
            if direct.get(addr) or rips.get(addr) or addr in ctx.rel.values():
                raise ValueError(f'possible alternate entry {addr:#x}')
            ins, = (i for i in insns if i.address <= addr < i.address + i.size)
            if ins.address == addr and (addr, ins.mnemonic) not in ((0x4db3d8, 'jne'), (0x525263, 'nop')):
                raise ValueError(f'unexpected split {addr:#x}')
            result[addr] = ('dup:ghidra-split', '',
                            f'观测 FDE {start:#x}..{end:#x} 内的 {ins.address:#x} {ins.mnemonic} +{addr-ins.address}')
    return result


def check_linux():
    from linux_oracle import LinuxOracle
    from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RDX as DX

    vm = LinuxOracle()
    for _, target, _ in RC:
        vm.hook(target, lambda u, a=target: ops.append((u.reg_read(DI) - r, a)))
    for drop in WRITER_G:
        vm.trace(drop, lambda u, pc: ops.append((u.reg_read(DI) - r, pc)))
    for drop in (0x6e0ec0, 0x6e0ed0):
        vm.hook(drop, lambda u, a=drop: ops.append((u.reg_read(DI) - r, a)))
    vm.hook(vm.rq(0x9ba5a0), lambda u: ops.append(tuple(u.reg_read(k) for k in (DI, SI, DX))))
    for idx, root in enumerate(ROOT_G):
        for present in (False, True):
            for count in (1, 2):
                r = vm.alloc(0x1708)
                vm.wr(r, bytes(0x1708))
                refs = []
                ops = []
                for off, _, _ in RC:
                    rc = vm.rc(32)
                    refs.append(rc)
                    vm.wq(rc, count)
                    vm.wq(r + off, rc)
                for off in (0x90, 0xa0):
                    vm.wq(r + off, 3)
                vm.wq(r + 0xb0, 1 << 63)
                buffers = [(vm.alloc(n), n, 1) for n in (41, 67)]
                for off, (ptr, size, _) in zip((0xc8, 0xe0), buffers):
                    vm.wq(r + off, size)
                    vm.wq(r + off + 8, ptr)
                if not present:
                    vm.wq(r + 0xc8, 1 << 63)
                vm.invoke(root, r)
                assert all(vm.rq(p) == count - 1 for p in refs)
                slow_ops = [(off, target) for off, target, _ in RC] if count == 1 else []
                expected = [*slow_ops[:-1], (0xc8, WRITER_G[idx])]
                if present:
                    expected.extend([(0x108, 0x6e0ec0), (0x120, 0x6e0ed0), *buffers])
                assert ops == expected + slow_ops[-1:], (hex(root), present, count, ops)


def check_android():
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
    from module_container_oracle import AndroidOracle

    vm = AndroidOracle()
    nm = subprocess.check_output(['nm', '-nSC', vm.so], text=True)
    symbols = {}
    for line in nm.splitlines():
        p = line.split(maxsplit=3)
        if len(p) == 4 and p[2] in ('t', 'T'):
            symbols[int(p[0], 16)] = (int(p[1], 16), re.sub(r'::h[0-9a-f]{16}$', '', p[3]))
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)

    def calls(addr):
        size = symbols[addr][0]
        for _, _, m, op in md.disasm_lite(vm.rd(addr, size), addr):
            if m in ('bl', 'b') and op.startswith('#0x'):
                yield m, int(op[1:], 16)

    rc = [0x41afa4, 0x41cea8, 0x41afd0, 0x41acac, 0x41aa64, 0x41d0cc,
          0x41b2d0, 0x41d030, 0x41c9dc, 0x41d0f8, 0x41b958, 0x41cbdc, 0x41a8d8]
    for root, writer in [(0x395550, 0x393c88), (0x3af898, 0x3ad2f4), (0x4d7f34, 0x4d679c)]:
        assert symbols[root][1] == f'core::ptr::drop_in_place<{ROOT}>'
        assert symbols[writer][1] == f'core::ptr::drop_in_place<{OPTION}>'
        seq = list(calls(root))
        assert seq.count(('bl', writer)) == 2
        assert all(symbols[t][1] == 'alloc::rc::Rc<T,A>::drop_slow' for t in rc)
        assert [(m, t) for m, t in seq if t in rc][:13] == [('bl', t) for t in rc[:-1]] + [('b', rc[-1])]
    totals = Counter(t for m, t in calls(0x39c8a0) if m == 'bl')
    for target, n in zip((0x3a670c, 0x3a51a8, 0x4494e4, 0x449b74, 0x3ad2f4), (3, 6, 2, 2, 2)):
        assert totals[target] == n


def check_mac(image):
    from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_ARM, CS_MODE_64
    from macos_closures import direct_calls

    root = image.one(f'core::ptr::drop_glue::<{ROOT}>')
    writers = image.names[f'core::ptr::drop_glue::<{OPTION}>']
    process = image.one(f'<{ROOT} as godot_core::gen::classes::node::re_export::INode>::process')
    names = {p: n for n, addrs in image.names.items() for p in addrs if n.endswith('::drop_slow')}
    arm = image.arch == 'arm64'
    decoder = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    tail = 'b' if arm else 'jmp'
    seq = []
    for _, _, m, op in decoder.disasm_lite(image.span(root), root):
        if m in (tail, 'bl' if arm else 'call') and re.fullmatch('#?0x[0-9a-f]+', op):
            dest = int(op.lstrip('#'), 16)
            if dest in names:
                seq.append(names[dest])
                if m == tail:
                    break
    assert seq == [slow(t) for _, _, t in RC], (image.arch, seq)
    assert sum(t in writers for _, t in direct_calls(image, root)) == 2
    totals = Counter(t for _, t in direct_calls(image, process))
    assert sum(totals[t] for t in writers) == 2
    for n, count in [(f'<{ROOT}>::get_media_storage_path', 3),
                     ('<graphwarrust::graphwar_nodes::GraphwarNodes>::get_node_by_name_rec::'
                      '<godot_core::gen::classes::control::re_export::Control>', 6),
                     (f'<{WRITER}>::write_video', 2), (f'<{WRITER}>::add_frame', 2)]:
        assert totals[image.one(n)] == count, (image.arch, n)


def main():
    from global_triage import build_index
    from macos_closures import load

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', required=True, action='store_true')
    parser.parse_args()
    if not __debug__:
        raise RuntimeError('requires assertions')
    ctx, starts, _ = build_index(False)
    rows = validate(ctx, starts)
    check_linux()
    check_android()
    versions, _ = load()
    n = 0
    for images in versions.values():
        for image in images.values():
            check_mac(image)
            n += 1
    assert n == 8
    print(f'Linux {len(rows)} starts, 12 root drops, Android 3 pairs, Mac {n} images, {len(RC)} Rc fields')


if __name__ == '__main__':
    main()
