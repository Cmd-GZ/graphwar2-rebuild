#!/usr/bin/env python3
"""Client tick to FunctionPoints storage, history and active windows on the Linux ELF.

The connection uses the same scripted fd as client_connection_oracle. Run the
parser, team/mode lookup, sampler, retain, setter and queue callbacks unhooked.
Only observe their calls. Store digests in git, stream all raw f64 pairs on
request for a local byte comparison.
"""
import sys

from unicorn.x86_const import UC_X86_REG_XMM0 as XMM0

from client_connection_oracle import ALLOCATION, Connection, DI, DX, SI, frame
from function_manager_oracle import NONE, Oracle
from linux_oracle import ROOT, fixture_mode, jsonl
from room_cycle_oracle import digest

OUT = ROOT / 'fixtures/client_function_truth.jsonl'
SID = 210


class Functions(Connection):
    def __init__(self, stream):
        super().__init__()
        self.bind_function_math()
        self.output = stream
        self.history = self.registry[18][3] + ALLOCATION
        self.fm = self.registry[7][3] + ALLOCATION
        self.visible = self.alloc(24)
        self.samplers = []
        self.stores = []
        for address in (0x3c2530, 0x456810):
            assert address not in self.hook_funcs
        self.trace(0x3c2530, lambda uc, _: self.samplers.append(uc.reg_read(DX) & 1))
        self.trace(0x456810, self.capture)
        for op in ('tick', 'start', 'success', 'tick'):
            self.step(op)
        assert self.u32(self.tick + 64) == 2 and self.rq(self.history + 16) == 0

    def process_events(self):
        self.invoke_sparse(0x3d3630, self.handler)

    def capture(self, uc, _):
        assert uc.reg_read(DI) == self.fm
        self.stores.append([uc.reg_read(SI) & 0xffffffff, self.rq(uc.reg_read(DX) + 16)])

    def records(self):
        table = self.functions + 24
        assert self.u32(self.functions + 16) == 0
        entries = sorted((self.u32(p), p + 8) for p in self.buckets(table, 120))
        assert len(entries) == self.rq(table + 24)
        for sid, p in entries:
            pts = None
            if self.rq(p + 72) != NONE:
                n = self.rq(p + 88)
                assert n <= self.rq(p + 72) and n <= 10000
                raw = self.rd(self.rq(p + 80), 16 * n) if n else b''
                if self.output:
                    self.output.write(raw)
                pts = [n, digest(raw)]
            yield dict(id=sid, text=Oracle.string(self, p + 24), corrected=Oracle.string(self, p + 48),
                       points=pts, updated=Oracle.option_tick(self, p + 96),
                       active=Oracle.option_tick(self, p + 104))

    def sample(self, tick):
        row = dict(tick=tick)
        for key, addr in (('visible', 0x456df0), ('revealing', 0x456f80)):
            self.invoke(addr, self.visible, self.fm, tick)
            row[key] = sorted(i for i, in Oracle.vector(self, self.visible, '<I'))
        self.invoke(0x455a40, self.functions + 24, SID, tick)
        row['fade_bits'] = self.uc.reg_read(XMM0) & ((1 << 64) - 1)
        return row

    def run(self, case, packets, ticks):
        self.samplers.clear()
        self.stores.clear()
        before = self.rq(self.history + 16)
        row = self.step(data=b''.join(packets))
        assert not row['pending'] and len(row['remote']) == len(packets), (case, row)
        assert len(self.stores) == len(self.samplers)
        history = self.rq(self.history + 8)
        added = [[Oracle.string(self, p), self.u32(p + 24), self.u32(p + 28)]
                 for p in range(history + before * 32, history + self.rq(self.history + 16) * 32, 32)]
        return dict(case=case, frames=[pkt[2:].decode() for pkt in packets], remote=row['remote'],
                    events=row['events'], calls=self.samplers.copy(), stores=self.stores.copy(),
                    history=added, records=list(self.records()), samples=[self.sample(t) for t in ticks])


def info(text, raw='x', sid=SID):
    return frame('FunctionInfo', owner_id=sid, function=raw, corrected_function=text)


def points(x=-1., y=0., end=1., sid=SID):
    return frame('FunctionPoints', owner_id=sid, start_x=x, start_y=y, end_x=end)


def active(tick, sid=SID):
    return frame('FunctionActive', owner_id=sid, active_tick=tick)


def team(index, sid=SID):
    return frame('TeamInfo', entity_id=sid, team=f'Team{index}')


def cases():
    # The wire transfers endpoints. The interior is generated at the receiver.
    windows = [0, 99, 100, 101, 102, 107, 108, 159, 160, 161, 167, 168, 169, 0xffffffff]
    setup = frame('GameStateInfo', game_state='Setup')
    soldier = frame('SoldierInfo', soldier_id=SID, player_id=20)
    yield 'no-entry', [setup, active(100), points()], []
    yield 'team-only', [team(1), points()], []
    yield 'function-only', [frame('RemoveTeam', entity_id=SID), info('0'), points()], []
    yield 'info-before-soldier', [info('0'), soldier, team(1)], []
    yield 'fire', [frame('FunctionFire', soldier_id=SID)], []
    yield 'active-before-path', [info('0'), active(100)], windows
    yield 'full-width', [points(-25., 0., 25.)], []
    yield 'one-unit', [points(0., 0., 1.)], []
    yield 'horizontal', [points()], windows
    yield 'start-off-curve', [points(y=0.5)], windows
    yield 'zero-length', [points(end=-1.)], windows
    yield 'inverted', [points(end=-1.1)], windows
    yield 'one-step', [points(end=-0.990625)], []
    yield 'one-ulp-left', [points(end=-0.9906250000000001)], []
    yield 'two-ulp-left', [points(end=-0.9906250000000002)], []
    yield 'overwrite', [info('-x + 1', '−x'), points(0., 1., 2.), active(100)], windows
    yield 'other-team', [team(2), points(0., 1., -2.)], windows
    yield 'other-inverted', [points(0., 1., 2.)], []
    yield 'none', [info(None, 'x*x'), points(0., 0., -2.)], []
    yield 'empty', [info('', 'x*x'), points(0., 0., -2.)], []
    yield 'negative-zero', [info('-0'), points(1., -0., -1.), active(0)], [0, 1, 60, 67, 68]
    yield 'no-team-keeps-path', [frame('RemoveTeam', entity_id=SID), points()], []
    yield 'ordinary', [team(1), info('x*x'), points(0., 0., 2.)], []
    yield 'ode-x', [frame('FunctionModeInfo', function_mode='DiffEqFunction'),
                    info('x'), points(0., 0., 2.), active(100)], windows
    yield 'ode-y', [info('y'), points(-1., .5, 1.), active(100)], windows
    yield 'ode-right', [team(2), points(1., .5, -1.)], windows
    yield 'same-tick', [points(1., 1., 0.), points(1., .5, 0.), active(101)], windows
    yield 'reset-active', [info('0', '中文')], windows
    yield 'activate-at-max', [points(10., 1., -10.), active(0xffffffff)], windows
    yield 'two-owners', [team(1, 211), info('1', '1', 211), points(0., 0., 1., 211),
                         active(100, 211), active(100)], windows
    yield 'normal-again', [frame('FunctionModeInfo', function_mode='NormalFunction'),
                           info('x + 1'), points(1., 0., -1.), active(100)], windows
    yield 'setup-keeps-records', [setup], windows
    yield 'removal-and-path', [frame('EntityRemoved', entity_id=SID), points(1., 0., 0.)], windows
    yield 'removal-drained', [points(1., 0., -1.)], []
    yield 'no-owner-history', [info('0'), active(100)], []
    yield 'replace-owner', [frame('SoldierInfo', soldier_id=SID, player_id=21),
                            info('0'), team(1), points(), active(100)], windows


def main():
    stream = sys.argv[1:] == ['--point-bytes']
    write = False if stream else fixture_mode(__doc__)
    client = Functions(sys.stdout.buffer if stream else None)
    rows = [client.run(*case) for case in cases()]
    if not stream:
        jsonl(OUT, rows, write)
        print(sum(len(r['frames']) for r in rows), 'frames,',
              sum(len(r['events']) for r in rows), 'events,',
              sum(len(r['stores']) for r in rows), 'stores,',
              sum(len(r['samples']) for r in rows), 'windows,',
              sum((f['points'] or [0])[0] for r in rows for f in r['records']), 'point pairs')


if __name__ == '__main__':
    main()
