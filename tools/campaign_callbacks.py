#!/usr/bin/env python3
"""Identify campaign and ordinary game closures by dispatch and named peers.

Run the Linux setup until it hands over both boxed callbacks. On the other
builds read the two vtables at the matching direct calls and resolve their
+0x20 slots by symbol. Only 2.0.60 supplies addresses to the output.
"""
import argparse
from collections import Counter
import gc
import re
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM
from capstone.arm64_const import ARM64_OP_IMM
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

from addr_probe import Ctx, SO_DEFAULT
from campaign_open_oracle import Campaign, CX, DX, R8, SI, callbacks
from game_client_oracle import ALLOCATION, DI, SP
from itch_reference import ROOT, require
from linux_oracle import LinuxOracle
from macos_history import TARGET, load, tsv
from macos_symbols import images
from module_container_oracle import AndroidOracle
from state_callbacks_oracle import Probe

OUT = ROOT / 'fixtures/campaign_callbacks.tsv'
LEVEL = '<graphwarrust::graphwar_level_manager::GraphwarLevelManager>::'
GEN = '<graphwarrust::graphwar_level_generator::GraphwarLevelGenerator>::'
START = '<graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager>::setup_and_start_game'
NAMES = ('terrain', 'layout')


def captures(room, ptr, size):
    """Read the referents while the stack frame and the Rc handles are live."""
    owners = {room.u32(p + 4) for p in room.buckets(room.managers[5] + 24, 8)}
    managers = {room.managers[i] - ALLOCATION: tag for i, tag in
                ((9, 'targets'), (5, 'soldiers'), (6, 'positions'))}
    names = []
    for i in range(0, size, 8):
        addr = room.rq(ptr + i)
        if addr == room.server + 88:
            names.append('modules')
        elif room.rq(addr) in managers:
            names.append(managers[room.rq(addr)])
        else:
            player = room.u32(addr)
            require(90 in owners and player in owners, f'unknown capture at {addr:#x}')
            names.append('human' if player == 90 else 'bot')
    return ','.join(names) or '-'


def linux(level, branch, site, terrain, layout):
    room = Campaign()
    seen, pair = [], []
    room.trace(branch, lambda _u, pc: seen.append(pc))

    def handoff(uc):
        # 5-byte direct CALL. Verify its actual return PC and both arguments.
        require(room.rq(uc.reg_read(SP)) == site + 5, 'generator caller differs')
        for arg, reg, expected in ((SI, DX, terrain), (CX, R8, layout)):
            vt = uc.reg_read(reg)
            size, pc = room.rq(vt + 8), room.rq(vt + 32)
            require(pc == expected and size % 8 == 0, f'level_{level} callback differs')
            pair.append((pc, captures(room, uc.reg_read(arg), size)))

    room.hook(0x466d20, handoff)
    room.hook(0x46f690, lambda _: None)
    room.dispatch(f'level_{level}')
    require(seen == [branch] and len(pair) == 2, f'level_{level} missing handoff')
    return site, pair


def regular_linux():
    """Vote to start on the original server. Run both callbacks through their deallocation."""
    room = Probe()
    boxes, freed, pair = [], [], []

    def handoff(uc, _):
        reg = uc.reg_read
        require(room.rq(reg(SP)) == 0x47485b, 'ordinary caller differs')
        boxes.extend([reg(SI), reg(CX)])
        generator, weak = map(room.rq, boxes)
        require(generator == reg(DI) and weak != generator and room.rq(generator) == room.rq(weak),
                'expected borrowed generator and separate weak handle')
        for vt, name in ((reg(DX), 'generator'), (reg(R8), 'weak')):
            require(room.rq(vt + 8) == 8, 'ordinary capture size differs')
            pair.append((room.rq(vt + 32), name))

    def release(uc, _):
        require(uc.reg_read(SI) == uc.reg_read(DX) == 8, 'deallocation layout differs')
        freed.append(uc.reg_read(DI))

    room.trace(0x466d20, handoff)
    room.trace(0x467229, release)
    room.trace(0x467251, release)
    room.vote('start')
    require(len(set(boxes)) == len(boxes) == 2 and freed == boxes[::-1], 'closure drop order')
    return 0x474856, pair


def tables(code, arm):
    """Require both argument registers to be defined by local address loads."""
    args = ('x2', 'x4') if arm else ('rdx', 'r8')
    found = {}
    for prev, ins in zip(code, code[1:]):
        ops = ins.operands
        for reg in ins.regs_access()[1]:
            found.pop(ins.reg_name(reg), None)
        if not ops or ins.reg_name(ops[0].reg) not in args:
            continue
        dest = ins.reg_name(ops[0].reg)
        if arm and ins.mnemonic == 'add' and prev.mnemonic == 'adrp':
            if (ops[1].reg == prev.operands[0].reg and ops[2].type == ARM64_OP_IMM
                    and not ops[2].shift.value):
                found[dest] = prev.operands[1].imm + ops[2].imm
        elif not arm and ins.mnemonic == 'lea' and ops[1].type == X86_OP_MEM:
            if ops[1].mem.base == X86_REG_RIP:
                found[dest] = ins.address + ins.size + ops[1].mem.disp
    require(set(found) == set(args), f'cannot resolve vtables after {code[0].address:#x}')
    return [found[arg] for arg in args]


def call_sites(arm, addr, raw, target):
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    call, kind = ('bl', ARM64_OP_IMM) if arm else ('call', X86_OP_IMM)
    code = list(md.disasm(raw, addr))
    for j, ins in enumerate(code):
        if (ins.mnemonic == call and ins.operands[0].type == kind
                and ins.operands[0].imm == target):
            yield ins.address, code[j-11:j]


def regular(arm, read, start, outer, generate, entries):
    if outer:
        # Android and the first two Apple versions have a separate outer method.
        _, = call_sites(arm, *start, outer[0])
    (site, code), = call_sites(arm, *(outer or start), generate)
    pair = []
    for vt, pc in zip(tables(code, arm), entries, strict=True):
        require(read(vt + 32) == pc and read(vt + 8) == 8, 'ordinary callback slot differs')
        pair.append((pc, 8, 'default'))
    return site, pair


def static(arm, methods, names, read, generate):
    out = {}
    for method, addr, raw in methods:
        for site, code in call_sites(arm, addr, raw, generate):
            pair = []
            for slot, vt in enumerate(tables(code, arm)):
                size, pc = read(vt + 8), read(vt + 32)
                owner, index = names[pc]
                require(index is None or index == slot, f'wrong closure ordinal at {pc:#x}')
                pair.append((pc, size, owner))
            level = pair[1][2]
            require(level not in out and method in ('setup_level', f'setup_level_{level}'),
                    f'conflicting caller of level_{level} at {site:#x}')
            out[level] = site, pair
    require(set(out) == set(range(21)) and len(names) == 31, 'incomplete caller set')
    require({p for _, pair in out.values() for p, _, _ in pair} == names.keys(), 'unused symbol')
    return out


def android(elf):
    methods, names = [], {}
    for row in tsv('denom_outside.tsv'):
        method = row['method']
        if row['owner'] != 'GraphwarLevelManager' or not method.startswith('setup_level'):
            continue
        addr = int(row['android_addr'], 16)
        if row['form'] == 'business':
            methods.append((method, addr, elf.rd(addr, int(row['st_size']))))
        elif row['form'] == 'closure':
            names[addr] = int(method.removeprefix('setup_level_')), None
    out = static(True, methods, names, elf.rq, 0x3dc29c)
    out['default'] = regular(True, elf.rq, (0x4aa614, elf.rd(0x4aa614, 1184)),
                             (0x3db780, elf.rd(0x3db780, 296)), 0x3dc29c, [0x3dc138, 0x3db8a8])
    return out


def apple(mach):
    methods, names = [], {}
    for name in mach.names:
        if not name.startswith(LEVEL + 'setup_level'):
            continue
        addr = mach.one(name)
        method = name.removeprefix(LEVEL)
        match = re.fullmatch(r'setup_level_(\d+)::\{closure#([01])\}', method)
        if match:
            names[addr] = tuple(map(int, match.groups()))
        else:
            methods.append((method, addr, mach.span(addr)))
    def read(p):
        return struct.unpack_from('<Q', mach.data, p)[0]

    def body(symbol):
        address = mach.one(symbol)
        return address, mach.span(address)

    outer = GEN + 'generate_level'
    arm, generate = mach.arch == 'arm64', mach.one(GEN + 'generate_level_custom')
    out = static(arm, methods, names, read, generate)
    out['default'] = regular(arm, read, body(START), body(outer) if outer in mach.names else None,
                             generate, [mach.one(outer + '::{closure#%d}' % i) for i in range(2)])
    return out


def scatter(read, arm, pc, target):
    """The folded callbacks pass a minimum in esi/w1 and tail-call generate_terrain."""
    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM) if arm else Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    reg, branch, kind = ('w1', 'b', ARM64_OP_IMM) if arm else ('esi', 'jmp', X86_OP_IMM)
    value = None
    for ins in md.disasm(read(pc, 48), pc):
        ops = ins.operands
        if ins.mnemonic == 'mov' and ins.reg_name(ops[0].reg) == reg and ops[1].type == kind:
            value = ops[1].imm
        if ins.mnemonic == branch:
            require(value is not None and ops[0].type == kind and ops[0].imm == target,
                    f'unexpected terrain branch at {ins.address:#x}')
            return value
    raise ValueError(f'no terrain branch from {pc:#x}')


def compare(elf, other):
    # Compare equivalence classes of entry addresses, not their relative order.
    for i in (0, 1):
        groups = {}
        for level, (_, pair) in elf.items():
            pc, capture = pair[i]
            other_pc, size, owner = other[level][1][i]
            count = len(capture.split(',')) if capture != '-' else 0
            require(size == count * 8, f'capture size mismatch at {level}/{i}')
            require(elf[owner][1][i][0] == pc, f'wrong representative for {level}/{i}')
            require(groups.setdefault(pc, other_pc) == other_pc, 'split entry')
        require(len(groups) == len(set(groups.values())) == (11, 22)[i], 'merged entry')


def generate(history):
    elf = {}
    ctx = Ctx(SO_DEFAULT)
    for row in tsv('level_setup_anchors.tsv'):
        if row['kind'] == 'dispatch':
            continue
        for field in ('preset', 'second'):
            pc = int(row[field + '_fn'], 16)
            start, end = ctx.fde_extent(pc)
            require(start == pc and row[field + '_fde'] == f'{start:#x}..{end:#x}({end-start}B)',
                    f'incorrect FDE at {pc:#x}')
    for level, anchors in callbacks().items():
        elf[level] = linux(level, *anchors)
        gc.collect()
    elf['default'] = regular_linux()
    linux_image = LinuxOracle()
    droid = AndroidOracle()
    a = android(droid)
    compare(elf, a)
    support = Counter(pair[0][0] for _, pair in elf.values())
    require(sorted(support.values()) == [1] * 8 + [2, 4, 8], 'unexpected preset sharing')
    minima = {}
    versions = load()[0] if history else {TARGET: images()}
    current = {}
    for version, slices in versions.items():
        for arch, mach in slices.items():
            m = apple(mach)
            if version == TARGET:
                current[arch] = m
            compare(elf, m)
            for level in elf:
                for i, (pc, size, owner) in enumerate(m[level][1]):
                    require((size, owner) == a[level][1][i][1:], f'owner mismatch at {level}/{i}')
                owner = m[level][1][0][2]
                if owner in (4, 5, 6, 7, 'default'):
                    minimum = scatter(lambda p, n: mach.data[p:p+n], arch == 'arm64',
                                      m[level][1][0][0], mach.one(GEN + 'generate_terrain'))
                    require(minima.setdefault(level, minimum) == minimum, 'terrain minimum differs')
            print(version, arch, '22 calls, 33 distinct callbacks',
                  'separate' if GEN + 'generate_level' in mach.names else 'direct')
    x, y = current['x86_64'], current['arm64']
    require(len(minima) == 16 and minima['default'] == 5, 'unexpected scatter count')
    header = 'level role symbol_level captures min_count linux_call linux android_call android ' \
             'mac_x86_call mac_x86 mac_arm_call mac_arm'
    rows = [header.split()]
    for level, (site, pair) in elf.items():
        for i, (pc, capture) in enumerate(pair):
            minimum = minima.get(level) if not i else None
            if minimum is not None:
                require(scatter(droid.rd, True, a[level][1][i][0], 0x3dc164) == minimum ==
                        scatter(linux_image.rd, False, pc, 0x466c40), 'ELF terrain minimum differs')
            row = [level, NAMES[i], a[level][1][i][2], capture, minimum or '-', hex(site), hex(pc)]
            for image in (a, x, y):
                row.extend([hex(image[level][0]), hex(image[level][1][i][0])])
            rows.append(row)
    return ''.join('\t'.join(map(str, row)) + '\n' for row in rows).encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history', action='store_true')
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--check', action='store_true')
    mode.add_argument('--write', action='store_true')
    args = parser.parse_args()
    data = generate(args.history)
    if args.write:
        OUT.write_bytes(data)
    else:
        require(OUT.read_bytes() == data, f'{OUT.name} differs')
    print(f'{OUT.name}: Linux handoff and captures, Android and macOS static checks, 44 rows')


if __name__ == '__main__':
    main()
