#!/usr/bin/env python3
"""Round-trip every event payload through the supplied Linux 2.0.60 event queue.

The primary input is the independently checked Linux/Android layout fixture.
Each entry is constructed by the Linux decoder. Re-encode each queue slot with
the Linux serializer. Ignore all padding and the numeric values of pointers.
"""
import argparse
import json
import struct

from event_codec_oracle import Codec, DIR


def check():
    vm = Codec()
    rows = [json.loads(line) for line in (DIR / 'event_layout_truth.jsonl').read_text().splitlines()]
    assert [r['tag'] for r in rows] == list(range(74))
    queue = vm.alloc(64)
    cap, head = 96, 58
    # A preallocated VecDeque with room to wrap and a distinct staging Vec.
    main, staged = vm.alloc(72 * cap), vm.alloc(72 * cap)
    vm.wr(queue, struct.pack('<8Q', cap, main, head, 0, cap, staged, 0, 0))

    def put(row):
        value = row['event'].encode()
        vm.wr(vm.input, value)
        vm.invoke(0x5041b0, vm.event_ptr, vm.input, len(value))
        assert vm.rq(vm.event_ptr) == row['head']
        vm.invoke(0x3d3530, queue, vm.event_ptr)

    def check_serialization(ptr, row):
        vm.invoke(0x504500, vm.result, ptr)
        n = vm.rq(vm.result + 16)
        assert 0 < n < 65536
        raw = vm.rd(vm.rq(vm.result + 8), n)
        assert raw == row['event'].encode(), (row['tag'], raw)

    for index, row in enumerate(rows):
        put(row)
        assert vm.rq(queue + 24) == index + 1 and vm.rq(queue + 48) == 0
        check_serialization(main + 72 * ((head + index) % cap), row)

    # Use a fresh queue with two existing elements at the same nonzero head.
    main = vm.alloc(72 * cap)
    vm.wr(queue, struct.pack('<8Q', cap, main, head, 0, cap, staged, 0, 0))
    for row in rows[-2:]:
        put(row)
    vm.wr(queue + 56, b'\1')
    for index, row in enumerate(rows):
        put(row)
        assert vm.rq(queue + 24) == 2 and vm.rq(queue + 48) == index + 1
        check_serialization(staged + 72 * index, row)
    # The two nonempty version strings of event 4 must be cloned by send_buffer.
    ptrs = [vm.rq(staged + 4 * 72 + offset) for offset in (16, 40)]
    for _ in range(2):
        vm.invoke(0x3d3410, queue)
        assert vm.rq(queue + 24) == 76 and vm.rq(queue + 48) == 0
        assert vm.rq(queue + 56) == 1 and vm.rq(queue + 40) == staged
        for index, row in enumerate(rows[-2:] + rows):
            check_serialization(main + 72 * ((head + index) % cap), row)
        version = main + 72 * ((head + 6) % cap)
        assert all(vm.rq(version + offset) != ptr for offset, ptr in zip((16, 40), ptrs))
    print('Linux: 74 direct entries, 74 staged entries and 2 × 76 queue reads match the layout corpus')
    check_forwarding(rows)


def check_forwarding(rows):
    """Exercise the original subscriber table and stream with a scripted socket."""
    from client_connection_oracle import Connection, FD, ALLOCATION, SI, SP

    vm = Connection()
    for op in ('tick', 'start', 'tick', 'success', 'tick'):
        vm.step(op)

    # Ban and ClearBans are negative controls. Request 4 deliberately uses
    # non-default version strings to catch replacement by a fresh handshake.
    tags = (1, 4, 8, 9, 11, 12, 16, 17, 18, 19, 20, 21, 22, 31, 32, 34, 38,
            50, 52, 54, 59, 66, 68, 70, 72, 73)
    bodies = [rows[tag]['event'].encode() for tag in tags]
    expected = b''.join(len(raw).to_bytes(2, 'big') + raw for raw in bodies[:24])
    forwarded, entries = [], []

    def on_forward(uc, _):
        # The callback borrows the exact slot copied to the pump's stack.
        address = uc.reg_read(SI)
        assert address == entries[-1]
        forwarded.append(vm.rq(address))

    vm.trace(0x3d3841, lambda uc, _: entries.append(uc.reg_read(SP) + 0x50))
    vm.trace(0x459690, on_forward)
    queue = vm.queue + ALLOCATION
    for staged in (0, 1):
        vm.writes.clear()
        vm.delivered.clear()
        forwarded.clear()
        entries.clear()
        vm.wr(queue + 56, bytes([staged]))
        for raw in bodies:
            vm.enqueue(json.loads(raw))
        if staged:
            vm.process_events()
            assert not vm.writes and not vm.delivered
            vm.invoke(0x3d3410, queue)
        vm.process_events()
        assert len(entries) == len(tags)
        assert [int.from_bytes(e[:8], 'little') for e in vm.delivered] == [
            rows[tag]['head'] for tag in tags
        ]
        assert forwarded == [rows[tag]['head'] for tag in tags[:24]]
        assert vm.writes[FD] == expected
    print(f'Linux: 2 × 26 delivered, 2 × 24 forwarded by reference, {len(expected)} bytes each run')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', required=True, action='store_true')
    parser.parse_args()
    check()
