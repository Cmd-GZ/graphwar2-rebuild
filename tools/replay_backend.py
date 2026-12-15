#!/usr/bin/env python3
"""Run the Windows 2.0.60 replay control wrappers and both clip lookups.

Stop navigation at the named player methods or inject_events, and stop
GraphwarGameClient::inject_event at the remote handler. The Linux replay player
oracle separately exercises event dispatch and the manager graph.
"""
import argparse
import struct

from windows_machine import WindowsMachine

BACKEND = 'graphwar_backend', 'GraphwarBackend'
PLAYER = 'graphwar_replay_player', 'GraphwarReplayPlayer'
CLIENT = 'graphwar_game_client', 'GraphwarGameClient'
HANDLER = 'graphwar_event_handler', 'GraphwarEventHandler'
REMOTE = 'graphwar_remote_event_handler', 'GraphwarRemoteEventHandler'
U32, U64 = (1 << 32) - 1, (1 << 64) - 1


def method(vm, owner, name, rva):
    prefix = '_ZN12graphwarrust' + ''.join(f'{len(p)}{p}' for p in (*owner, name)) + '17h'
    addr, = [pc for pc, symbols in vm.text.items() if any(s.startswith(prefix) for s in symbols)]
    assert addr == vm.pe.image_base + rva
    return addr


def navigation(vm, obj):
    routes = [
        ('pause_replay', 0x12e510, 'pause', 0x18efe0),
        ('toggle_replay_pause', 0x12eba0, 'toggle_pause', 0x18dd70),
        ('go_to_next_replay_checkpoint', 0x12f720, 'go_to_next_checkpoint', 0x18e5a0),
        ('go_to_first_replay_checkpoint', 0x12fbc0, 'go_to_first_checkpoint', 0x18e730),
        ('go_to_previous_replay_checkpoint', 0x12fd70, 'go_to_previous_checkpoint', 0x18e920),
        ('is_paused', 0x130580, 'is_paused', 0x18f3a0),
        ('advance_replay_tick', 0x12ea60, 'inject_events', 0x18de90),
    ]
    calls = []
    client = obj + 0x1e8  # Windows. The Linux inline client starts at +0x1e0.
    for _, _, target, rva in routes:
        def leaf(*args, name=target):
            calls.append((name, args if name == 'inject_events' else args[:2]))
            return paused
        vm.hook(method(vm, PLAYER, target, rva), leaf)

    step = method(vm, PLAYER, 'go_to_next_tick', 0x18e580)
    count = direct = 0
    for name, addr, target, _ in routes:
        entry = method(vm, BACKEND, name, addr)
        for has_client in (False, True):
            vm.wq(client, 0x12340 if has_client else 0)
            for tag in (0, 1, 2):  # present without/with cursor, no player
                for index, tick, paused in [(17, 99, 0), (U64, U32, 1)]:
                    vm.wq(obj, tag)
                    vm.wq(obj + 8, index)
                    vm.wq(obj + 0x58, tick)
                    calls.clear()
                    before = vm.rd(obj, 0x230)
                    result, _ = vm.invoke(entry, obj)
                    count += 1
                    present = has_client and tag != 2
                    if name == 'is_paused':
                        assert result & 0xff == (paused if present else 0)
                    args = obj, client
                    if target == 'inject_events':
                        args = obj, ((index + 1) & U64 if tag == 1 else 0), (tick + 1) & U32, client
                    expected = [(target, args)] if present else []
                    assert calls == expected, (name, tag, has_client, calls, expected)
                    assert vm.rd(obj, 0x230) == before
                    if name == 'advance_replay_tick' and present:
                        calls.clear()
                        vm.invoke(step, obj, client)
                        assert calls == expected, (calls, expected)
                        direct += 1
    print(f'{count} backend control calls, {direct} direct single steps')


def clips(vm, obj):
    backend = method(vm, BACKEND, 'get_next_clip_checkpoint', 0x12f190)
    player = method(vm, PLAYER, 'get_next_clip_checkpoint', 0x18e8a0)
    count = 0
    vm.wq(obj + 0x1e8, 0)  # never require a client
    for values in [[], [0], [99], [1, 1, 1, 5, 7, 7, U32], [0, 12, 12, 13, 21, 101, U32 - 1, U32]]:
        buf = vm.alloc(4 * len(values)) if values else 4
        if values:
            vm.wr(buf, struct.pack(f'<{len(values)}I', *values))
        vm.wr(obj + 0x40, struct.pack('<QQQ', len(values), buf, len(values)))
        for tag in (0, 1, 2):
            vm.wq(obj, tag)
            for tick in (0, 1, 4, 5, 7, 10, 12, 13, 21, 98, 99, 101, U32 - 1, U32):
                expected = next((v for v in values if v > tick), None)
                for entry in ([backend] if tag == 2 else [backend, player]):
                    has, value = vm.invoke(entry, obj, tick)
                    assert has in (0, 1)
                    result = value & U32 if has else None
                    assert result == (None if tag == 2 else expected), (values, tag, tick, result)
                    count += 1
    print(f'{count} clip queries including empty, duplicate and maximum ticks')


def injection(vm):
    inject = method(vm, CLIENT, 'inject_event', 0x130fc0)
    remote = method(vm, REMOTE, 'handle_server_remote_event', 0x19b180)
    client, modules, event = vm.alloc(72), vm.alloc(72), vm.alloc(72)
    vm.wq(client + 0x40, modules)
    vm.wq(modules, 3)
    vm.wq(modules + 8, 11)
    calls = []

    def enter(payload, queue, weak, _):
        assert payload != event and vm.rd(payload, 72) == vm.rd(event, 72)
        assert queue == client and vm.rq(weak) == modules
        calls.append((vm.rq(modules), vm.rq(modules + 8)))

    vm.hook(remote, enter)
    for i in range(3):
        vm.wr(event, bytes(range(i, i + 72)))
        vm.invoke(inject, client, event)
        assert vm.rq(modules) == 3 and vm.rq(modules + 8) == 11
    assert calls == [(3, 12)] * 3
    print('3 client injections, 72-byte payload and temporary module weak reference checked')


def forwarding(vm):
    client = vm.alloc(72)
    for name, entry, leaf in [('process_events', 0x1314c0, 0x134690),
                              ('subscribe_to_event', 0x131f70, 0x134960)]:
        calls = []
        vm.hook(method(vm, HANDLER, name, leaf), lambda *args: calls.append(args))
        vm.invoke(method(vm, CLIENT, name, entry), client, 0x11, 0x22, 0x33)
        assert calls == [(client + 8, 0x11, 0x22, 0x33)], calls
    print('2 client forwards to the embedded handler at +8')


def recorder(vm):
    start = method(vm, CLIENT, 'start_game_recorder', 0x132150)
    new = method(vm, ('graphwar_game_recorder', 'GraphwarGameRecorder'), 'new', 0x18ce30)
    add = vm.pe.image_base + 0x4ed30
    assert any('23GraphwarModuleContainer10add_module17h' in n for n in vm.text[add])
    client, queue, modules = vm.alloc(72), vm.alloc(72), vm.alloc(72)
    vm.wq(client, queue)
    vm.wq(client + 0x40, modules)
    vm.wq(queue, 2)
    vm.wq(modules + 8, 11)
    result = vm.alloc(80)
    order = []

    def make(handler, queue_arg, weak, _):
        assert (handler, queue_arg, weak) == (client + 8, queue, modules)
        assert (vm.rq(queue), vm.rq(modules + 8), vm.rq(modules + 16)) == (3, 12, U64)
        order.append('new')
        return result

    def install(container, value, *_):
        assert (container, value) == (modules + 24, result)
        assert vm.rq(modules + 16) == U64
        order.append('add')

    vm.hook(new, make)
    vm.hook(add, install)
    vm.invoke(start, client)
    assert order == ['new', 'add'] and vm.rq(modules + 16) == 0
    print('recorder construction and installation under a single mutable borrow')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true', required=True)
    parser.parse_args()
    vm = WindowsMachine()
    obj = vm.alloc(0x270)
    navigation(vm, obj)
    clips(vm, obj)
    injection(vm)
    forwarding(vm)
    recorder(vm)


if __name__ == '__main__':
    main()
