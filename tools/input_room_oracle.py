#!/usr/bin/env python3
"""Feed captured LineEdit JSON to the original server and observe the calculation cutoff.

The live harness supplies only local requests. Use two connections on a fresh
room, vary when the second soldier submits, and keep the game handlers,
parser, dispatcher and shot calculator intact. No wall clock or socket IO.
"""
import gc
import json

from linux_oracle import ROOT, fixture_mode, jsonl
from room_cycle_oracle import Room, words

OUT = ROOT / 'fixtures/input_room_truth.jsonl'
LIVE = ROOT / 'fixtures/input_room_live.jsonl'


class InputRoom(Room):
    def invoke(self, addr, *args, max_steps=None):
        return self.invoke_sparse(addr, *args)

    def receive(self, packet):
        payload = packet.encode('utf-8')
        data = self.alloc(len(payload))
        self.wr(data, payload)
        raw = self.alloc(72)
        self.invoke(0x5041b0, raw, data, len(payload))
        event = self.wire(self.rd(raw, 72))
        assert event == json.loads(packet)
        self.invoke(0x3dee00, 11, raw, self.alloc(128), self.gsm+216, self.gsm+224)
        self.record(event, self.step()['stream'], 11)

    def ignored(self, packets):
        for packet in packets:
            before = self.steps[-1]['after']
            self.receive(packet)
            assert not self.steps[-1]['stream']
            assert self.steps[-1]['after'] == before


def cases():
    live = [r for r in map(json.loads, LIVE.read_text().splitlines()) if r['case'] == 'edit']
    assert len(live) == 16
    by_label = {row['label']: row['packets'] for row in live}
    after = by_label['more'] + by_label['extra']
    assert len(after) == 3
    # The same inputs can straddle synchronization in different orders.
    for name, cutoff, expected in [
        ('first_only', 'submitted', 'x'),
        ('changed_no_fire', 'changed', 'x/2'),
        ('resubmitted', 'resubmitted', 'x/2'),
        ('keypad', 'keypad1', 'x/2+1'),
        ('held', 'held', 'x/2+1'),
        ('sequential', 'submitted', 'x'),
    ]:
        both = name != 'sequential'
        orders = set()
        for seed in ([1, 77] if both else [77]):
            gc.collect()
            g = InputRoom(False, False, 1., 0., 100, both=both, seed=seed)
            orders.add(tuple(g.initial['pending']))
            visits = []
            for pc in (0x5041b0, 0x3dee00, 0x475f50, 0x4754c0, 0x3c2bc0):
                g.trace(pc, lambda _, addr: visits.append(addr))

            for label, packets in by_label.items():
                for packet in packets:
                    g.receive(packet)
                if label == cutoff:
                    break
            if both:
                assert g.steps[-1]['after']['pending'] == [74]
                g.client_request(12, 34, g.string('x-x') + words(73))
                g.client_request(12, 32, words(73))
            assert g.steps[-1]['after']['phase'] == 4
            fired = [e['FunctionFire']['soldier_id'] for row in g.steps
                     for e in row['stream'] if 'FunctionFire' in e]
            assert fired == ([71, 74] if both else [71])
            final = {e['FunctionInfo']['owner_id']: e['FunctionInfo']['function']
                     for e in g.steps[-1]['stream'] if 'FunctionInfo' in e}
            assert final == ({71: expected, 74: 'x-x'} if both else {71: expected})

            # Inject the remaining pre-execution edits after the cutoff, then
            # inject the very same last three packets in sync and execution.
            rest = list(by_label)[list(by_label).index(cutoff)+1:list(by_label).index('flying')]
            for label in rest:
                g.ignored(by_label[label])
            g.ignored(after)
            g.client_request(11, 38)
            g.client_request(12, 38)
            assert g.steps[-1]['after']['phase'] == 5
            g.ignored(after)
            assert visits.count(0x5041b0) == sum(s['conn'] == 11 for s in g.steps) - 1
            assert visits.count(0x3dee00) == len(g.steps)
            assert 0x475f50 in visits and 0x4754c0 in visits
            assert visits.count(0x3c2bc0) == len(g.configs) == 1
            g.finish_cycle(12)
            assert g.steps[-1]['after']['phase'] == 2
            yield dict(name=name, right=False, ode=False, wall=1., height=0., start=100,
                       both=both, seed=seed, initial=g.initial, steps=g.steps)
        assert orders == ({(71, 74), (74, 71)} if both else {(71,)})


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    rows = list(cases())
    jsonl(OUT, rows, write)
    print(sum(len(row['steps']) for row in rows), 'server steps including the next turn')
