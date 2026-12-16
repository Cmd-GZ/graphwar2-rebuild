#!/usr/bin/env python3
"""Trace Linux 0x438780 -> 0x47a300 -> real mpsc, then the next event pump.

Uses evolution_search_oracle's fixed entropy, clock and captured job. Include
both player and soldier removal *after* spawn but before resuming that same
job. Thread bookkeeping is emulated, the channel and event code are not.
"""
import json

from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RSI as SI, UC_X86_REG_RSP as SP

from evolution_search_oracle import Search, cases
from linux_oracle import ROOT, fixture_mode, jsonl

OUT = ROOT / 'fixtures/worker_delivery_truth.jsonl'


class Delivery(Search):
    def __init__(self, remove):
        super().__init__()
        self.remove = remove
        self.steps = []
        self.freed = []
        self.delivered = None
        for pc in (0x438780, 0x47a300, 0x51eb90, 0x51b440, 0x51d080, 0x3f27d0,
                   0x47a4b5, 0x47a4bf):
            assert pc not in self.hook_funcs
            self.trace(pc, lambda _, p: self.steps.append(p))
        self.trace(0x51e6ac, self.free_old)
        self.trace(0x47a43b, self.send_result)
        for pc in (0x47a490, 0x47a4aa):
            self.trace(pc, lambda uc, _: self.freed.append((uc.reg_read(DI), uc.reg_read(SI))))

    def individual(self, p):
        return [self.decode(p), self.evaluation(p + 24)]

    def resume(self):
        self.old = self.rq(self.closure + 48)
        self.old_cap = self.rq(self.closure + 40)
        if self.remove is not None:
            self.run('remove', self.remove)
        super().resume()

    def free_old(self, uc, pc):
        assert (uc.reg_read(DI), uc.reg_read(SI)) == (self.old, 48 * self.old_cap)
        self.steps.append(pc)

    def send_result(self, uc, _):
        assert self.delivered is None
        p = uc.reg_read(SP) + 16
        cap = self.rq(p)
        self.delivered = cap == (1 << 63)
        self.expected_free = []
        if not self.delivered:
            data, n = self.rq(p + 8), self.rq(p + 16)
            assert n == len(self.sent)
            for item in range(data, data + n * 48, 48):
                assert self.individual(item) == self.sent[(item - data) // 48]
                if self.rq(item):
                    self.expected_free.append((self.rq(item + 8), 16 * self.rq(item)))
            self.expected_free.append((data, 48 * cap))

    def observe(self, name, options, reference):
        result = self.search(name, **options)
        for field in ('sent', 'times', 'words', 'scores'):
            assert result[field] == reference[field], (name, field)
        mode = result['mode']
        free_old = bool(mode and self.old_cap)
        assert self.steps == [0x438780, 0x47a300, 0x51eb90, (0x51b440, 0x51d080)[mode],
                              *([0x51e6ac] if free_old else []), 0x3f27d0, 0x47a4b5, 0x47a4bf]
        assert self.delivered == (self.remove != 7)
        assert self.freed == self.expected_free
        tick = self.run('tick', 1)
        if self.delivered:
            assert tick['joined'] == [7]
            soldier, winner, prior, through = tick['bots'][0][4][0]
            assert soldier == 101 and winner == self.sent[0] and not prior and not through
            assert [event[0] for event in tick['posted']] == [34, 32]
        else:
            assert not tick['bots'] and not tick.get('joined') and not tick['posted']
        assert not self.run('tick', 2)['posted']
        return dict(name=name, remove=self.remove, delivered=self.delivered,
                    old_buffer_dropped=free_old, returned_allocations=len(self.freed),
                    posted=tick['posted'])


def samples():
    with (ROOT / 'fixtures/evolution_search_truth.jsonl').open() as f:
        reference = {row['name']: row for row in map(json.loads, f)}
    for name, options in cases():
        removals = (None, 7, 101) if name in ('cold', 'old_cold') else (None,)
        for remove in removals:
            yield Delivery(remove).observe(name, options, reference[name])


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(samples()), write)
