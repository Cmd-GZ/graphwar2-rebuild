#!/usr/bin/env python3
"""Drive all 13 target levels from native setup through the return to Setup.

Only the stream, clock and sources of entropy are supplied. Submit expressions
as framed client requests, without modifying geometry, life or game state.
"""
import gc

from unicorn.x86_const import (
    UC_X86_REG_RAX as AX, UC_X86_REG_RDX as DX, UC_X86_REG_RSI as SI,
    UC_X86_REG_RCX as CX, UC_X86_REG_R15 as R15,
)

from campaign_open_oracle import Campaign
from linux_oracle import ROOT, fixture_mode, jsonl
from room_cycle_oracle import RoomSnapshot
from server_connection_oracle import frame

OUT = ROOT / 'fixtures/campaign_cycle_truth.jsonl'
MAX = 0xffff_ffff
# Expressions are inputs for the pinned maps only. Two distinct last-turn
# outcomes are exercised for levels 7 (one target) and 13 (reset enabled).
CASES = [
    (0, ['0', '-0.142*x']),
    (1, ['0'] * 4 + ['-0.142*x']),
    (2, ['0.33139*x', '0.025*x^2+0.396*x']),
    (3, ['-0.02*x^2+0.214*x', '0.012*x^2+0.007*x']),
    (4, ['-0.0205*x^2-0.1534*x']),
    (6, ['0', '-0.022*x', '-0.02356*x^2-0.1416*x']),
    (7, ['0']),
    (7, ['-0.012*x^2-0.24559*x']),
    (8, ['0', '-0.022*x', '-0.00056*x^3-0.01653*x^2+0.0038*x']),
    (10, ['0', '-0.022*x', '-0.02356*x^2-0.1416*x']),
    (12, ['0.33139*x', '0.025*x^2+0.396*x']),
    (13, ['0', '-0.022*x', '0', '0', '-0.022*x']),
    (13, ['0'] * 4 + ['-0.02356*x^2-0.1416*x']),
    (16, ['0', '-0.142']),
    (17, ['0', '-0.022', '-0.04712*x-0.1416']),
]


class TargetRoom(RoomSnapshot, Campaign):
    def process_events(self):
        self.invoke_sparse(0x3d3630, self.handler)

    def open(self, level):
        self.mask = self.rq(self.managers[12] + 24)
        self.dispatch(f'level_{level}')
        self.step()  # deliver the initial turn, including NewConnection replay
        soldiers, targets = self.roster()
        assert targets
        self.ids = sorted(soldiers + targets)
        self.checks = []
        for pc in (0x473591, 0x473617, 0x47364a, 0x475b8c, 0x475c81, 0x475d39):
            self.trace(pc, self.check_borrows)
        self.trace(0x475a77, self.end_test)
        self.trace(0x475b83, self.visit_target)
        self.trace(0x475d2d, self.visit_target)
        self.trace(0x475c14, self.winner)
        self.trace(0x475db5, self.next_turn)

    def check_borrows(self, _, pc):
        # RefCell borrow counts at get_all_entities, get_alive and get_team,
        # and directly after dropping each temporary in the two target loops.
        life, team, target = [self.rq(self.managers[i] - 8) for i in (11, 10, 9)]
        if pc in (0x473591, 0x473617, 0x47364a):
            assert (life, team) == (1, int(pc == 0x47364a))
        else:
            assert (life, target) == (0, int(pc != 0x475c81))

    def end_test(self, u, _):
        # 0x475a6b setae, 0x475a72 get_alive_teams. The valid bit of the
        # optional limit gates setae, whose second operand can be inactive.
        enabled = self.u32(self.gsm + 200)
        assert enabled in (0, 1)
        at_limit = bool(enabled and u.reg_read(R15) & 1)
        assert at_limit == bool(enabled and self.u32(self.gsm + 280) >= self.u32(self.gsm + 204))
        self.checks.append(dict(count=self.u32(self.gsm + 280), at_limit=at_limit,
                                teams=[u.reg_read(reg) & 1 for reg in (AX, DX)],
                                tested=[], revived=[]))

    def visit_target(self, u, pc):
        sid = u.reg_read(SI) & MAX
        writing = pc == 0x475d2d
        # Each life borrow is scoped to the single 0x454950 or 0x454b40 call.
        assert self.rq(self.managers[9] - 8) == 1
        assert self.rq(self.managers[11] - 8) == (0xffff_ffff_ffff_ffff if writing else 1)
        if writing:
            assert (u.reg_read(DX) & 255, u.reg_read(CX) & MAX) == (1, 0)
        self.checks[-1]['revived' if writing else 'tested'].append(sid)

    def winner(self, u, _):
        self.checks[-1]['winner'] = u.reg_read(AX) & 255

    def next_turn(self, *_):
        self.checks[-1]['next'] = True

    def state(self):
        life = self.managers[11]
        rows = []
        for entity in self.ids:
            live = self.invoke(0x454950, life, entity) & 255
            present = self.invoke(0x453a60, life, entity) & MAX
            assert present in (0, 1)
            death = self.uc.reg_read(DX) & MAX if present else None
            rows.append([entity, live, death])
        return dict(**self.snapshot_room(), life=rows)

    def pump(self, tick, requests=()):
        # Here 'name' is the event tag. Wire payloads can also have their own
        # 'name' field (NameInfo), so frame takes the tag positionally.
        chunks = []
        for request in requests:
            payload = request.copy()
            chunks.append(frame(payload.pop('name'), **payload))
        data = b''.join(chunks)
        result = self.step(tick, receive=[(8, data)] if data else ())
        assert not result['closed'] and result['connections'] == [[89, 8]]
        expected = [e for e in result['stream'] if 'Tick' not in e and 'FunctionsCalculated' not in e]
        assert expected == result['attempts'].get(8, [])
        step = dict(tick=tick, requests=requests, stream=result['stream'], after=self.state())
        self.steps.append(step)
        return step

    def play(self, level, functions):
        self.open(level)
        self.steps = []
        initial = self.state()
        for turn, expression in enumerate(functions, 1):
            now = self.u32(self.tick + 64)
            self.pump(now + 1, [dict(name='FunctionUpdateRequest', player_id=90, function=expression),
                                dict(name='FunctionFireRequest', player_id=90)])
            execution = self.pump(now + 2, [dict(name='FunctionsCalculated')])
            (end, count), = execution['after']['triggers']
            assert count == 1
            ticks = {end}
            for event in execution['stream']:
                body, = event.values()
                for key in ('tick', 'start_tick', 'active_tick', 'death_tick'):
                    if key in body:
                        ticks.add(body[key])
            for t in sorted(ticks | {t - 1 for t in ticks}):
                if t > self.u32(self.tick + 64):
                    settle = self.pump(t)
            assert len(self.checks) == turn and settle['tick'] == end
            if turn != len(functions):
                assert settle['after']['phase'] == 2 and self.checks[-1]['next']
        back = settle['after']['back']
        assert back == end + 300 and settle['after']['winner'] == self.checks[-1]['winner']
        assert self.pump(back)['after']['phase'] == 6
        assert self.pump(back + 1)['after']['phase'] == 1
        return dict(level=level, initial=initial, checks=self.checks, steps=self.steps)


def rows():
    for level, functions in CASES:
        yield TargetRoom().play(level, functions)
        gc.collect()


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(rows()), write)
