#!/usr/bin/env python3
"""Cross-check Rc::new_cyclic_in bodies by caller, type and first allocation.

Android still has named Rust callers and individual hashes, but no concrete
argument type in the symbol. Do not assign the six folded hashes to individual
owners. Mac provides type arguments, including for two ELF-inlined helpers.
"""
import argparse
import bisect
import csv
import io
from pathlib import Path
import re
import struct
import subprocess
from collections import Counter, defaultdict

import addr_probe as ap

OUT = Path(__file__).resolve().parents[1] / 'fixtures/cyclic_sites.tsv'
# Linux FDE, Android address, allocation including the 24-byte Rc/RefCell header.
# A shared function can have several constructor owners or both client/server sites.
LINKS = {
    0x522070: (0x41830c, 168, 'PlayScreenControl'),
    0x5224f0: (0x4188dc, 136, 'ClientConnectionHandler'),
    0x522710: (0x4186f8, 192, 'GraphicsManager'),
    0x522890: (0x4181e8, 96, 'RankManager PlayerManager SoldierManager TargetManager '
                              'EntityEffectManager ComputerPlayerManager'),
    0x5229d0: (0x419734, 152, 'ServerConnectionHandler'),
    0x522b50: (0x4194e0, 320, 'GameStateManager'),
    0x522e50: (0x419e20, 56, 'TeamManager'),
    0x523020: (0x419a7c, 104, 'ObstacleManager'),
    0x523250: (0x4198e0, 48, 'PlanePosManager'),
    0x523410: (0x419fbc, 184, 'ReplayScreenControl'),
    0x5236e0: (0x419c80, 56, 'FunctionManager/server FunctionManager/client'),
    0x5238c0: (0x41921c, 240, 'AudioControl'),
    0x523c20: (0x418d78, 120, 'LobbyControl'),
    0x523de0: (0x418acc, 96, 'LifeManager'),
    0x524140: (0x4190c4, 144, 'ColorManager'),
    0x5242f0: (0x418f08, 56, 'TurnManager'),
}
LOCATION = {0x522070, 0x523410, 0x5238c0}
MAC = [f'2.0.{v}_{a}' for v in (53, 54, 57, 60) for a in ('x86_64', 'arm64')]
HEADER = ('linux end caller site owner allocation android android_caller android_bl '
          'android_aliases module closure').split() + MAC
TYPED = re.compile(
    r'<alloc::rc::Rc<core::cell::RefCell<graphwarrust::(\w+)::(\w+)>>>::new_cyclic_in::'
    r'<<graphwarrust::\1::\2>::new::\{closure#(\d+)\}>')
CLIENT = 'GraphwarGameClient::new'
SERVER = 'game_server_thread'


def check(condition, message):
    if not condition:
        raise ValueError('cyclic: ' + message)


def parent(owner):
    if owner.endswith('/client'):
        return CLIENT
    if owner.endswith('/server') or owner == 'GraphwarServerConnectionHandler':
        return SERVER
    return owner + '::new'


def local(ctx):
    calls, rips, _ = ctx.index()
    check(ctx.rel.get(0x9bac98) == 0x3c2530 and 0x3c30c1 in rips[0x9bac98], 'GOT control')
    with (OUT.parent / 'function_coverage.tsv').open() as f:
        names = {int(r[0], 16): r[1].partition('::')[2]
                 for r in csv.reader(f, delimiter='\t') if r and r[0].startswith('0x')}
    with (OUT.parent / 'global_triage_entries.tsv').open() as f:
        for r in csv.reader(f, delimiter='\t'):
            if r and r[0] == '0x4c6b40':
                names[int(r[0], 16)] = '::'.join(r[4:6])
    slots = set(ctx.rel.values())
    for addr, (arm, size, labels) in LINKS.items():
        lo, hi = ctx.fde_extent(addr)
        check(lo == addr and addr not in slots, f'{addr:#x}: FDE or relative slot')
        sites = sorted(calls.get(addr, ()))
        check(len(sites) == len(set(sites)) == len(labels.split()), f'{addr:#x}: direct calls')
        for site, short in zip(sites, labels.split(), strict=True):
            caller = ctx.fde_extent(site)[0]
            owner = 'Graphwar' + short
            check(names.get(caller) == parent(owner), f'{site:#x}: expected {owner}')
            yield dict(linux=hex(addr), end=hex(hi), caller=hex(caller), site=hex(site),
                       owner=owner, allocation=str(size), android=hex(arm),
                       android_aliases=str(len({k.split('/')[0] for k in labels.split()})))


def validate(ctx, entries):
    """Cheap ledger check requiring no execution or access to the local Mac samples."""
    rows = list(local(ctx))
    check(len(entries) == len(rows) == 22, 'incomplete table')
    for row, actual in zip(rows, entries, strict=True):
        check(all(actual[k] == v for k, v in row.items()), f'{row["site"]}: ELF mismatch')
        owner = row['owner'].split('/')[0]
        check(actual['closure'] == ('1' if owner == 'GraphwarAudioControl' else '0'), owner)
        module = re.sub(r'(?<!^)([A-Z])', r'_\1', owner).lower()
        check(actual['module'] == module.replace('replay_screen', 'replay'), owner)
        check(int(actual['android_caller'], 16) < int(actual['android_bl'], 16), owner)
        check(sum(actual[k] != '-' for k in MAC) >= 4, f'{owner}: Mac evidence')
        for key in MAC:
            value = actual[key]
            if value == '-':
                continue
            old = owner == 'GraphwarReplayScreenControl' and key.startswith(('2.0.53', '2.0.54'))
            size = '168' if old else row['allocation']
            check(re.fullmatch('0x[0-9a-f]+>0x[0-9a-f]+:' + size, value), value)


def allocation(vm, arm, pc, allocator):
    """Stop before the first allocation. No game or Godot method is stubbed."""
    from unicorn import arm64_const as a, x86_const as x
    u = vm.uc
    sp = (vm.alloc(8192) + 4096) & ~15
    if arm:
        u.reg_write(a.UC_ARM64_REG_SP, sp)
        args = [a.UC_ARM64_REG_X0 + i for i in range(6)]
        ip = a.UC_ARM64_REG_PC
    else:
        u.reg_write(x.UC_X86_REG_RSP, sp + 8)
        args = [x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX, x.UC_X86_REG_RCX,
                x.UC_X86_REG_R8, x.UC_X86_REG_R9]
        ip = x.UC_X86_REG_RIP
    for r in args:
        u.reg_write(r, sp)
    u.emu_start(pc, allocator, count=64)
    check(u.reg_read(ip) == allocator and u.reg_read(args[1]) == 8, f'{pc:#x}: allocator')
    return u.reg_read(args[0])


def android_sites(path):
    from symtab_dump import Elf
    symbols = subprocess.check_output(['nm', '-nCS', str(path)], text=True)
    aliases, parents = Counter(), {}
    for line in symbols.splitlines():
        fields = line.split(maxsplit=3)
        if len(fields) != 4 or fields[2] not in ('t', 'T'):
            continue
        pc, size, name = int(fields[0], 16), int(fields[1], 16), fields[3]
        if name == 'alloc::rc::Rc<T,A>::new_cyclic_in':
            aliases[pc] += 1
        if name.startswith('graphwarrust::'):
            parents[pc] = size, name.split('::', 2)[-1]
    check(sum(aliases.values()) == 21 and set(aliases) == {v[0] for v in LINKS.values()},
          'Android aliases')
    starts = sorted(parents)
    elf = Elf(path)
    base, off, size = elf.sections['.text']
    result = {}
    for i, (word,) in enumerate(struct.iter_unpack('<I', elf.data[off:off+size])):
        if word >> 26 != 0b100101:
            continue
        site = base + 4*i
        target = site + (((word & 0x3ffffff) ^ 0x2000000) - 0x2000000)*4
        if target not in aliases:
            continue
        caller = starts[bisect.bisect_right(starts, site)-1]
        length, name = parents[caller]
        check(caller <= site < caller+length and (target, name) not in result, f'{site:#x}: caller')
        result[target, name] = hex(caller), hex(site), str(aliases[target])
    return result


def mac_sites():
    from button_callbacks import method_name, NODE
    from macos_closures import direct_calls
    from macos_history import load
    from macos_machine import MachMachine
    found = defaultdict(dict)
    for version, pair in load()[0].items():
        for arch, image in pair.items():
            tag = f'{version}_{arch}'
            vm = MachMachine(image, lse=True)
            alloc_pc = None
            for n in image.names:
                m = TYPED.fullmatch(n)
                if not m:
                    continue
                module, owner, closure = m.groups()
                addr = image.one(n)
                second = list(direct_calls(image, addr))[1][1]
                alloc_pc = alloc_pc or second
                check(alloc_pc == second, f'{tag} inconsistent allocator')
                size = allocation(vm, vm.arm, addr, alloc_pc)
                caller = method_name((module, owner, 'new'))
                callers = {owner: caller}
                client = method_name(('graphwar_game_client', 'GraphwarGameClient', 'new'))
                if owner == 'GraphwarFunctionManager':
                    callers = {owner+'/client': client,
                               owner+'/server': 'graphwarrust::graphwar_game_server::game_server_thread'}
                elif caller not in image.names:
                    callers[owner] = {'GraphwarComputerPlayerManager': client,
                                      'GraphwarReplayScreenControl': method_name(NODE)}[owner]
                for role, symbol in callers.items():
                    pc = image.one(symbol)
                    site, = [s for s, t in direct_calls(image, pc) if t == addr]
                    check(tag not in found[role], f'{tag}: duplicate role {role}')
                    found[role][tag] = (module, closure, site, addr, size)
    return found


def render(ctx):
    from crossarch_emu import SO_ANDROID
    from linux_oracle import LinuxOracle
    from module_container_oracle import AndroidOracle
    linux, arm = LinuxOracle(), AndroidOracle()
    android = android_sites(SO_ANDROID)
    mac = mac_sites()
    rows = list(local(ctx))
    for row in rows:
        x, a = int(row['linux'], 16), int(row['android'], 16)
        owner, size = row['owner'], int(row['allocation'])
        check(allocation(linux, False, x, 0x528060) == allocation(arm, True, a, 0x4d93f0) ==
              size, f'{owner}: first allocation')
        p, bl, aliases = android.pop((a, parent(owner)))
        check(row['android_aliases'] == aliases, f'{owner}: Android symbol count')
        group = mac.pop(owner)
        (module, closure), = {(v[0], v[1]) for v in group.values()}
        row.update(android_caller=p, android_bl=bl, module=module, closure=closure)
        for k in MAC:
            row[k] = '-'
            if k in group:
                _, _, pc, target, count = group[k]
                old_replay = owner == 'GraphwarReplayScreenControl' and k.startswith(('2.0.53', '2.0.54'))
                check(count == (168 if old_replay else size), f'{owner} {k}: {count}')
                row[k] = f'{pc:#x}>{target:#x}:{count}'
    check(not android and set(mac) == {'GraphwarEffectManager', 'GraphwarTickHandler'}, 'extra rows')
    validate(ctx, rows)
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=HEADER, delimiter='\t', lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return buf.getvalue().encode()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    args = parser.parse_args()
    data = render(ap.Ctx(ap.SO_DEFAULT))
    if args.write:
        OUT.write_bytes(data)
    check(data == OUT.read_bytes(), 'fixture mismatch')
    print('16 ELF entries, 21 Android symbols, 22 sites per ELF image and 8 Mac slices')
