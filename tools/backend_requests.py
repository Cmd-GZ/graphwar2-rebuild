#!/usr/bin/env python3
"""Exercise Windows 2.0.60 backend requests, client methods and both queue paths.

Run the real add_event, get_event, clear_buffer and send_buffer. The room-name,
function, bot and lock routes stop at the client method. For connection state,
substitute the typed module lookup and execute the handler's uncontended read.
"""
import argparse
import struct

from windows_machine import WindowsMachine

BACKEND = 'graphwar_backend', 'GraphwarBackend'
CLIENT = 'graphwar_game_client', 'GraphwarGameClient'
QUEUE = 'graphwar_event_queue', 'GraphwarEventQueue'
HIGH = 1 << 63
# Backend spelling, RVA, client spelling, RVA, tag, whether a u32 ID is present.
ROUTES = (
    ('team_change', 0x12eb30, 'change_team', 0x131fe0, 11, True),
    ('remove_player', 0x12ed00, 'remove_player', 0x1322b0, 12, True),
    ('add_soldier', 0x12eaa0, 'add_soldier', 0x131f80, 16, True),
    ('remove_soldier', 0x12eef0, 'remove_soldier', 0x132310, 17, True),
    ('axis_mode_change', 0x12f210, 'axis_mode_change', 0x132370, 18, False),
    ('function_mode_change', 0x12f740, 'function_mode_change', 0x132570, 19, False),
    ('turn_mode_change', 0x12f2f0, 'turn_mode_change', 0x132510, 20, False),
    ('time_mode_change', 0x12f280, 'time_mode_change', 0x1324b0, 21, False),
)


def requests(vm, obj, store):
    vm.method(QUEUE, 'add_event', 0x18c9c0)
    get = vm.method(QUEUE, 'get_event', 0x18cac0)
    send = vm.method(QUEUE, 'send_buffer', 0x18c860)
    clear = vm.method(QUEUE, 'clear_buffer', 0x18c980)
    button = vm.method(BACKEND, 'button_pressed', 0x12e730)
    start = vm.method(CLIENT, 'request_start_game', 0x131f10)
    start_key = vm.alloc(10)
    vm.wr(start_key, b'start_game')
    client, queue = obj + 0x1e8, store + 24
    main, stage = vm.alloc(72 * 64), vm.alloc(72 * 64)
    out = vm.alloc(72)
    # Use a nonzero head so that the main queue must wrap.
    vm.wr(queue, struct.pack('<7Q', 64, main, 60, 0, 64, stage, 0))
    pairs = []
    for back, brva, front, frva, tag, has_id in ROUTES:
        b = vm.method(BACKEND, 'request_' + back, brva)
        c = vm.method(CLIENT, 'request_' + front, frva)
        for arg in ((0, 0x12345678, 0xffffffff) if has_id else (0,)):
            pairs.append(((b, obj, arg), (c, client, arg), (tag, arg if has_id else None)))
    pairs.append(((button, obj, start_key, 10), (start, client), (31, None)))

    def sizes():
        return vm.rq(queue + 24), vm.rq(queue + 48)

    def drain(expected):
        for tag, value in expected:
            vm.invoke(get, out, queue)
            assert vm.rq(out) == HIGH + tag, (vm.rq(out), tag)
            if value is not None:
                assert vm.rq(out + 8) & 0xffffffff == value
        vm.invoke(get, out, queue)
        assert vm.rq(out) == HIGH + 74

    for back, _, _ in pairs:
        vm.invoke(*back)
        assert sizes() == (0, 0)
    vm.wq(client, store)
    for staged in (False, True):
        vm.wr(queue + 56, bytes([staged]))
        for i, (back, front, _) in enumerate(pairs, 1):
            for k, call in enumerate((back, front), 1):
                vm.invoke(*call)
                n = (i - 1) * 2 + k
                assert sizes() == ((0, n) if staged else (n, 0))
                assert vm.rq(store + 16) == 0
        if staged:
            drain([])
            vm.invoke(send, queue)
            vm.invoke(send, queue)
            assert vm.rq(queue + 48) == 0 and vm.rd(queue + 56, 1) == b'\x01'
        drain([item for _, _, item in pairs for _ in (0, 1)])
    vm.invoke(start, client)
    assert sizes() == (0, 1)
    vm.invoke(clear, queue)
    assert sizes() == (0, 0) and vm.rd(queue + 56, 1) == b'\x01'
    drain([])
    print(f'{len(pairs)} missing-client calls and {4 * len(pairs)} queued requests, direct and buffered')


def simple_calls(vm, obj, store):
    client = obj + 0x1e8
    calls = []
    for name, entry, leaf in [('request_add_bot', 0x12e860, 0x1314d0),
                              ('request_lock_change', 0x12eb10, 0x132040)]:
        back = vm.method(BACKEND, name, entry)
        vm.hook(vm.method(CLIENT, name, leaf), lambda c, arg, *_: calls.append((c, arg)))
        for state in (0, store):
            vm.wq(client, state)
            for arg in (0, 3, 1000, 0xffffffff):
                calls.clear()
                vm.invoke(back, obj, arg)
                assert calls == ([(client, arg)] if state else [])
    print('16 bot and lock calls, including a missing client')


def strings(vm, allocated, obj, store):
    name = vm.method(BACKEND, 'set_game_name', 0x12e6b0)
    text = vm.method(BACKEND, 'function_text_update', 0x12ebc0)
    pressed = vm.method(BACKEND, 'button_pressed', 0x12e730)
    calls = []
    client = obj + 0x1e8
    for target, rva in [('request_game_name_change', 0x1323d0),
                        ('update_function', 0x131620), ('fire_function', 0x131060)]:
        def capture(c, p, n, _, method=target):
            assert c == client
            calls.append((method, p, vm.rd(p, n)))
        vm.hook(vm.method(CLIENT, target, rva), capture)

    def data(value):
        p = vm.alloc(len(value)) if value else 1
        if value:
            vm.wr(p, value)
        return p

    arg = vm.alloc(24)
    fire = data(b'fire')
    name_slot, text_slot = obj + 0xf8, obj + 0xe0
    for slot in (name_slot, text_slot):
        vm.wq(slot + 8, 1)
    for index, raw in enumerate(['一 二', ' π + x ', '', 'a\0z', 'sqrt(x)', '']):
        source = raw.encode()
        present = index not in (0, 4)
        vm.wq(client, store if present else 0)
        capacity = len(source) + (5 if source else 0)
        p = data(source.ljust(capacity, b'#'))
        if source:
            allocated[p] = (capacity, 1)
        vm.wr(arg, struct.pack('<QQQ', capacity, p, len(source)))
        calls.clear()
        vm.invoke(name, obj, arg)
        assert vm.rd(name_slot, 24) == vm.rd(arg, 24)
        assert calls == ([('request_game_name_change', p, source)] if present else [])
        calls.clear()
        borrowed = data(source)
        vm.invoke(text, obj, borrowed, len(source))
        cap, buf, n = struct.unpack('<QQQ', vm.rd(text_slot, 24))
        assert cap == n == len(source) and vm.rd(buf, n) == source
        if source:
            assert buf not in (p, borrowed) and set(allocated) == {p, buf}
        assert calls == ([('update_function', borrowed, source)] if present else [])
        calls.clear()
        vm.invoke(pressed, obj, fire, 4)
        if present:
            assert len(calls) == 1 and calls[0][0] == 'fire_function' and calls[0][2] == source
            if source:
                assert calls[0][1] not in (p, borrowed, buf)
        else:
            assert not calls
        assert set(allocated) == ({p, buf} if source else set())
    print('6 name moves, function copies and fire calls, including empty and missing-client inputs')


def state(vm, client):
    pc = vm.method(CLIENT, 'get_connection_state', 0x1321d0)
    handler = ('graphwar_client_connection_handler', 'GraphwarClientConnectionHandler')
    vm.method(handler, 'get_connection_state', 0x180aa0)
    lookup = vm.pe.image_base + 0x4fd60
    assert any('23GraphwarModuleContainer10get_module17h' in n for n in vm.text[lookup])
    modules, cch, mutex = vm.alloc(72), vm.alloc(128), vm.alloc(32)
    vm.wq(client + 64, modules)
    vm.wq(cch, 2)
    vm.wq(cch + 24 + 72, mutex)

    def load(ptr, *_):
        assert ptr == modules + 24 and vm.rq(modules + 16) == 1
        vm.wq(cch, vm.rq(cch) + 1)
        return cch

    vm.hook(lookup, load)
    for value in range(4):
        vm.wr(mutex + 18, bytes([value]))
        result, _ = vm.invoke(pc, client)
        assert result & 0xff == value
        assert vm.rq(modules + 16) == vm.rq(cch + 16) == 0
        assert vm.rq(cch) == 2 and vm.rd(mutex + 16, 2) == bytes(2)
    print('4 connection states, handler unlocked and module references released')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', required=True, action='store_true')
    parser.parse_args()
    vm = WindowsMachine()
    allocated = vm.memory_imports()
    obj, store = vm.alloc(0x280), vm.alloc(88)
    requests(vm, obj, store)
    simple_calls(vm, obj, store)
    strings(vm, allocated, obj, store)
    state(vm, obj + 0x1e8)
    assert not allocated


if __name__ == '__main__':
    main()
