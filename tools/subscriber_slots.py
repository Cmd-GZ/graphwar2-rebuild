#!/usr/bin/env python3
"""Resolve the remaining weak captures from the server, lobby, player and play screens.

Keep tables with shared code separate. For each callback, run the reference and
consuming slots, including specialization without a separate target method.
"""
import csv
import io
import struct

from addr_probe import Ctx, SO_DEFAULT
from button_callbacks import method_name, refs, slots
from linux_oracle import ROOT, LinuxOracle, fixture_mode
from macos_history import TARGET, load, require, tsv
from macos_machine import MachMachine
from manager_callbacks import dispatchers
from module_container_oracle import AndroidOracle
from player_grid_oracle import Grid
from play_subscription_oracle import Play
from server_connection_oracle import Server, V4, V6
from weak_callbacks import observe_weak
from weak_specializations import EVENT, OWNER, fixture, registrations

OUT = ROOT / 'fixtures/subscriber_slots.tsv'
SERVER = 'GraphwarServerConnectionHandler'
LOBBY = 'GraphwarLobbyControl'
PLAYER = 'GraphwarPlayerScreenControl'
PLAY = 'GraphwarPlayScreenControl'
SITES = {
    SERVER: (0x4500c0, 0x483574, 'graphwar_server_connection_handler'),
    LOBBY: (0x3ef990, 0x423de4, 'graphwar_lobby_control'),
    PLAYER: (0x4f57d0, 0x44ded0, 'graphwar_player_screen_control'),
    PLAY: (0x3dc7f0, 0x3e1a88, 'graphwar_play_screen_control'),
}


def original_tables():
    s = Server()
    server = {}
    for index, label, vt in s.subscriptions:
        if index == 2:
            server.setdefault(vt, []).append(label)
    require(list(map(len, server.values())) == [1] * 6 + [37], 'server slots')

    s.step(1, accept=[(8, V4), (9, V6)])
    ids = [s.u32(k) for k in s.buckets(s.ban + 48, 24)]
    s.step(local={'BanConnectionRequest': dict(player_connection_id=ids[0], leader_connection_id=ids[1])})
    require(s.rq(s.ban + 24) == 1, 'ban setup')
    addresses = sorted(s.rd(k, 21) for k in s.buckets(s.ban + 48, 24))
    # The event is a real dispatch operand but its contents are unused.
    # Use an unmapped pointer and leave the real ban-list methods in place.
    s.invoke(0x45a6b0, s.base, 1)
    require(s.rq(s.ban + 24) == 0 and len(addresses) == 2 and
            addresses == sorted(s.rd(k, 21) for k in s.buckets(s.ban + 48, 24)), 'clear bans')
    methods = ('tick', 'handle_connection_removed_event', 'handle_ban_connection_request_event',
               'handle_clear_bans_request_event', 'forward_connection_specific_event',
               'forward_connection_specific_event', 'forward_event')
    for (vt, labels), n, dest in zip(server.items(), (0, 1, 2, 3, 4, 4, 6), methods, strict=True):
        yield SERVER, 'subscribe_to_events_event_handler', n, ','.join(labels), dest, vt, s.rq(vt + 32)

    buttons, = [r['lobby'] for r in fixture('weak_caller_truth') if 'lobby' in r]
    for i, (item, label) in enumerate(zip(dict.fromkeys(r['closure'] for r in buttons), ('local', 'global'), strict=True)):
        yield LOBBY, 'new', i + 1, label, f'show_{label}_button', None, int(item, 16)

    grid = Grid()
    groups = grid.load_grid()['items']
    for items, kind in zip(groups, ('skin', 'face', 'hat'), strict=True):
        tables = set()
        for button, ptr in grid.nodes.items():
            if grid.text[grid.rq(ptr + 136) - 1] in items:
                grid.subscriber(button)
                tables.add(grid.rq(grid.rq(ptr + 64) + 8))
        vt, = tables
        yield PLAYER, f'load_{kind}s', 0, kind, f'{kind}_button_pressed', vt, grid.rq(vt + 32)

    for _, name, vt, body in Play().bindings():
        yield PLAY, 'new', 2, name, '-', int(vt, 16), int(body, 16)


def named_tables(vm, image, owner, rows):
    module = SITES[owner][2]
    caller = image.one(method_name((module, owner, 'load_items' if owner == PLAYER else 'new')))
    addresses = refs(vm.arm, caller, image.span(caller))
    expected = []
    for _, parent, n, *_ in rows:
        path = method_name((module, owner, parent)) + f'::{{closure#{n}}}'
        arg = EVENT if owner in (SERVER, PLAY) else '&str'
        shim = f'<{path} as core::ops::function::FnOnce<({arg},)>>::call_once::{{shim:vtable#0}}'
        expected.append((image.one(shim), image.one(path)))
    local = tables(vm, caller, addresses, [p for _, p in expected], len(image.data))
    require([r[2:] for r in local] == expected, f'{owner} named pairs {image.arch}')
    return local


def tables(vm, pc, references, bodies, length):
    results = []
    for vt in references:
        if 0 < vt <= length - 40 and vt % 8 == 0 and vm.rq(vt + 32) in bodies:
            size, once, body = slots(vm.rd, vt)
            require(size == 8, f'{pc:#x} capture size')
            results.append((pc, vt, once, body))
    return results


def mark_dirty(vm, pair, label):
    # The play-screen specialization writes inside the dispatcher. Do not
    # reinterpret a forwarded event pointer as an ordinary method address.
    env, ptr, event = vm.alloc(8), vm.alloc(168), vm.alloc(72)
    vm.wq(env, ptr)
    tag = {'function_info_event': 35, 'function_fire_event': 33}[label]
    vm.wr(event, struct.pack('<QI', (1 << 63) + tag, 51).ljust(72, b'\0'))
    for i, slot in enumerate(pair):
        vm.wr(ptr, struct.pack('<3Q', 1, 5, 0) + bytes(144))
        vm.invoke(slot, env, event)
        final = struct.pack('<3Q', 1, 4 + i, 0) + bytes(139) + b'\1' + bytes(4)
        require(vm.rd(ptr, 168) == final, f'{slot:#x} play flag')


def elf_groups(x, a, symbols, installed):
    ctx = Ctx(SO_DEFAULT)
    for owner, (pc, peer, _) in SITES.items():
        rows = [r for r in installed if r[0] == owner]
        refs_x = refs(False, pc, x.rd(pc, ctx.fde_extent(pc)[1] - pc))
        refs_a = refs(True, peer, a.rd(peer, int(symbols[peer]['st_size'])))
        linux = tables(x, pc, refs_x, [r[-1] for r in rows], len(x.data))
        arm = tables(a, peer, refs_a, [p for p, r in symbols.items()
                                     if r['owner'] == owner and r['form'] == 'closure'], len(a.data))
        for r, l, alt in zip(rows, linux, arm, strict=True):
            require((r[-2] is None or r[-2] == l[1]) and r[-1] == l[-1], f'{owner} installation')
            require(symbols[alt[3]]['method'] == r[1], f'{owner} Android parent')
            require(all(ctx.fde_extent(p)[0] == p for p in l[2:]), f'{owner} FDE')
        yield owner, rows, linux, arm


def arg_kind(owner, name):
    if owner == LOBBY or name == 'tick':
        return '-'
    return '&str' if owner == PLAYER else EVENT


def probe(vm, desc, local, dispatch, arm):
    owner, _, _, label, method, *_ = desc
    text = owner == PLAYER
    trace = observe_weak(vm, dispatch, *local[2:], arm=arm, text=text)
    if owner == PLAY:
        mark_dirty(vm, local[2:], label)
        return (trace[0] if trace else None, None)
    require(trace and trace[2] == (arg_kind(owner, method) != '-'), f'{label} forwarding')
    return trace[:2]


def mac_probe(groups, images):
    result = {}
    for version, pair in images.items():
        for arch, image in pair.items():
            vm = MachMachine(image, lse=True)
            for owner, rows, _, _ in groups:
                module = SITES[owner][2]
                pairs = named_tables(vm, image, owner, rows)
                for desc, loc in zip(rows, pairs, strict=True):
                    dest = desc[4]
                    arg = arg_kind(owner, dest)
                    kind = 'call_0' if arg == '-' else 'call'
                    tail = '' if arg == '-' else ', ' + arg
                    symbol = f'{OWNER}::{kind}::<graphwarrust::{module}::{owner}{tail}>'
                    pc = image.one(symbol) if symbol in image.names else None
                    dispatcher, method = probe(vm, desc, loc, [pc] if pc else [], vm.arm)
                    require(dispatcher == pc, f'{version} {arch} {symbol} {dispatcher} vs {pc}')
                    if owner != PLAY:
                        require(method == image.one(method_name((module, owner, dest))), f'{owner} {dest}')
                    if version == TARGET:
                        result[arch, desc] = loc
            print(f'{version} {arch}: 14 registered pairs')
    return result


def render():
    x, a = LinuxOracle(), AndroidOracle()
    symbols = {int(r['android_addr'], 16): r for r in tsv('denom_outside.tsv')}
    groups = list(elf_groups(x, a, symbols, list(original_tables())))
    # Check the complete set rather than comparing counts of unrelated samples.
    controls = {(r[0], r[-1]) for _, rows, _, _ in groups for r in rows}
    managers = {(r['owner'], int(r['linux_body'], 16))
                for path in ('manager_callbacks.tsv', 'weak_callbacks.tsv') for r in tsv(path)}
    require(not (controls & managers) and
            controls | managers == {(owner, body) for owner, body, _ in registrations()},
            'weak registration coverage')
    mac = mac_probe(groups, load()[0])
    weak = dispatchers()
    arm_weak = {p for p, r in symbols.items() if r['owner'] == 'WeakCaller' and r['method'] in ('call', 'call_0')}
    out = io.StringIO()
    writer = csv.writer(out, delimiter='\t', lineterminator='\n')
    sources = ('linux', 'android', 'mac_x86_64', 'mac_arm64')
    columns = ['module', 'owner', 'method', 'ordinal', 'consumer', 'capture_bytes']
    columns += [f'{s}_{part}' for s in sources for part in ('caller', 'vt', 'once', 'body')]
    writer.writerow(columns + ['target', 'argument', 'linux_weak', 'linux_target', 'android_weak', 'android_target'])
    for owner, rows, linux, android in groups:
        module = SITES[owner][2]
        for row, loc, alt in zip(rows, linux, android, strict=True):
            _, parent, n, label, dest, *_ = row
            arg = arg_kind(owner, dest)
            method = 'call_0' if arg == '-' else 'call'
            px, mx = probe(x, row, loc, [weak[owner, method]], False)
            pa, ma = probe(a, row, alt, arm_weak, True)
            require(px == weak[owner, method] and symbols[pa]['method'] == method, f'{owner} type')
            if owner != PLAY:
                require((symbols[ma]['owner'], symbols[ma]['method']) == (owner, dest), f'{owner} target')
            path = [loc, alt, mac['x86_64', row], mac['arm64', row]]
            writer.writerow([module, owner, parent, n, label, 8, *(hex(v) for group in path for v in group),
                             dest, arg, hex(px), hex(mx) if mx else '-', hex(pa), hex(ma) if ma else '-'])
    return out.getvalue().encode()


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    raw = render()
    if write:
        OUT.write_bytes(raw)
    require(OUT.read_bytes() == raw, f'{OUT.name} differs')
    print(f'{OUT.name}: Linux and Android slots verified')
