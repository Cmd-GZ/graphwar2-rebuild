#!/usr/bin/env python3
"""Observe all Linux direct calls to the shared u32 ownership collector.

Record the actual input table pointer and compare the result against a walk
of the original control bytes. Only a unique live manager match establishes
which query runs at a particular call site. Repeated invocations do not add
source methods. No sockets, threads or Godot binaries are started.
"""
import argparse
from collections import defaultdict
import gc
import struct

from unicorn.x86_const import UC_X86_REG_R15

from addr_probe import Ctx, SO_DEFAULT
from campaign_open_oracle import callbacks, Campaign, Predicate
from client_wait_oracle import network, stream_cases
from game_client_oracle import DI, SI, SP
from linux_oracle import ROOT, emu
from server_connection_oracle import frame
from setup_control_oracle import Setup
from setup_rows_oracle import Rows

OUT = ROOT / 'fixtures/owner_queries.tsv'
COLLECT = 0x3bf230
TYPES = {'GraphwarPlayerManager': 'get_players_from_connection',
         'GraphwarSoldierManager': 'get_soldiers_from_owner'}
VERSUS = (5, 9, 11, 14, 15, 18, 19, 20)


class Queries:
    def __init__(self):
        self.ctx = Ctx(SO_DEFAULT)
        calls = self.ctx.index()[0]
        assert 0x3c262f in calls[0x4eb9d0] and self.ctx.rel[0x9bac98] == 0x3c2530
        self.sites = set(calls[COLLECT])
        assert len(self.sites) == 59
        self.by_site = defaultdict(list)
        self.seen = {}
        self.layout = []

    def attach(self, g):
        pending = {}

        def enter(u, _):
            site = g.rq(u.reg_read(SP)) - 5
            assert site in self.sites and not pending
            it = u.reg_read(SI)
            ctrl, n, key = g.rq(it), g.rq(it + 32), g.u32(g.rq(it + 40))
            managers = [(g.types[add][0], rc + 48) for _, add, _, rc in g.registry
                        if g.types[add][0] in TYPES and g.rq(rc + 48) == ctrl]
            if len(managers) == 1:
                manager, table = managers[0]
                assert self.seen.setdefault(site, manager) == manager
                pairs = [struct.unpack('<II', g.rd(p, 8)) for p in g.buckets(table, 8)]
                assert n == len(pairs) == g.rq(table + 24)
            else:
                # Two never-allocated tables may share the empty sentinel.
                assert len(managers) == 2 and n == 0
                pairs = []
            if self.layout:
                assert self.seen[site] == 'GraphwarSoldierManager'
                assert g.rq(table - 32) == 1  # shared borrow of the soldier manager
                self.layout.append(key)
            pending[site] = u.reg_read(DI), n, key, [k for k, v in pairs if v == key]

        def leave(u, pc):
            site = pc - 5
            out, n, key, want = pending.pop(site)
            cap, ptr, count = struct.unpack('<3Q', g.rd(out, 24))
            assert count <= cap and count == len(want), hex(site)
            got = [g.u32(ptr + 4*i) for i in range(count)]
            assert got == want
            self.by_site[site].append((n, key, got))

        g.trace(COLLECT, enter)
        for site in self.sites:
            g.trace(site + 5, leave)

    def campaign(self):
        isolated_visits = defaultdict(int)
        opening_visits = defaultdict(int)
        for level, (_, _, _, accept) in callbacks().items():
            g = Campaign()
            self.attach(g)
            g.dispatch('level_' + str(level))
            del g
            gc.collect()
            if level in VERSUS:
                # Full openings and isolated callbacks visit some of the same instructions.
                before = {s: len(log) for s, log in self.by_site.items()}
                g = Predicate(level, accept)
                self.attach(g)
                def paths(u, pc):
                    assert not self.layout and g.rq(g.managers[5] - 8) == 1
                    self.layout.append('paths')

                g.trace(0x467530, paths)
                observed = 0
                bot_owners = {g.u32(p + 4) for p in g.buckets(g.managers[5] + 24, 8)
                              if g.u32(p) in g.bots}
                bot, = bot_owners
                for sample in g.cases():
                    assert self.layout == ['paths', 90] + [bot] * len(g.humans), (level, sample['name'])
                    assert g.rq(g.managers[5] - 8) == 0
                    observed += 1
                    self.layout.clear()
                sites = sorted(s for s in self.by_site if self.ctx.fde_extent(s)[0] == accept)
                assert len(sites) == 3 and observed > 0
                for i, site in enumerate(sites):
                    logs = self.by_site[site]
                    assert {key for _, key, _ in logs} == {bot if i else 90}
                    full = before.get(site, 0)
                    isolated = len(logs) - full
                    assert isolated > 0
                    owner = 'opponent' if i else 'human'
                    isolated_visits[owner] += isolated
                    opening_visits[owner] += full
                    print(f'level {level} {site:#x}: isolated {isolated}, opening {full}')
                del g
                gc.collect()

        assert isolated_visits == {'human': 245, 'opponent': 977}, isolated_visits
        assert opening_visits == {'human': 8, 'opponent': 29}, opening_visits

    def lobby(self):
        g = Campaign()
        self.attach(g)
        origins = []
        g.trace(0x455660, lambda u, _: origins.append(g.rq(u.reg_read(SP)) - 5))
        for kind in ('Skin', 'Face', 'Hat'):
            request = frame(kind + 'GraphicsRequest', entity_id=90, graphics_str='yellow')
            g.step(3, receive=[(8, request)])
        assert sorted(origins) == sorted(self.ctx.index()[0][0x455660])
        g.step(local={'SkinGraphicsInfo': dict(entity_id=90, graphics_str='bot_yellow')})
        for kind in ('ChangeTeamRequest', 'AddSoldierRequest', 'RemoveSoldierRequest'):
            g.step(3, receive=[(8, frame(kind, player_id=90))])
        g.step(4, receive=[(8, frame('NewPlayerRequest', connection_id=89))])
        g.step(5, receive=[(8, None)])

    def setup(self):
        g = Rows()
        self.attach(g)
        g.step({'NewConnection': dict(connection_id=32)},
               {'PlayerInfo': dict(player_id=72304, connection_id=32)},
               {'TeamInfo': dict(entity_id=72304, team='Team2')},
               {'SoldierInfo': dict(soldier_id=500, player_id=72304)})
        assert g.invoke_sparse(0x4c2b90, g.client) & 255 == 1
        # Run only the chat subpath with the same backend, player map and
        # queue format as an actual received ChatMessage. Stop before drawing.
        g = Setup()
        g.ready_setup()
        g.run('open')
        self.attach(g)
        g.remote_event('PlayerInfo', player_id=72304, connection_id=32)
        g.emit('ChatMessage', entity_id=32, message='Hi')
        assert list(g.messages()) == [(32, 'Hi')]
        sp = (emu.STACK + emu.STACK_SZ - 0x1000) & -16
        g.wq(sp + 0x68, g.backend - 24)
        g.uc.reg_write(UC_X86_REG_R15, g.scene)

        class Done(Exception):
            pass

        def finish(u, pc):
            raise Done()

        g.trace(0x4d521a, finish)
        try:
            g.invoke_sparse(0x4d5009, stack=sp)
        except Done:
            assert self.by_site[0x4d5215] == [(1, 32, [72304])]
        else:
            raise AssertionError('chat sender lookup not reached')

    def render(self):
        self.campaign()
        self.lobby()
        self.setup()
        network(*next(s for s in stream_cases() if s[0] == 'delayed-owner'), observe=self.attach)
        assert set(self.seen) == self.sites == set(self.by_site), list(map(hex, self.sites - self.seen.keys()))
        rows = ['site\tcaller\towner\tmethod\tvisits\tnonempty\tfirst_key\tfirst_result']
        for site, logs in sorted(self.by_site.items()):
            name = self.seen[site]
            _, key, keys = logs[0]
            caller = self.ctx.fde_extent(site)[0]
            result = ','.join(map(str, keys)) or '—'
            populated = sum(bool(k) for _, _, k in logs)
            rows.append(f'{site:#x}\t{caller:#x}\t{name}\t{TYPES[name]}\t{len(logs)}\t{populated}\t{key}\t{result}')
        return ('\n'.join(rows) + '\n').encode()


class NativePaths(Predicate):
    """Run level 5 with the real path finder, preserving the captured closure."""

    def invoke(self, addr, *args, **kwargs):
        if addr == getattr(self, 'accept', None):
            return self.invoke_sparse(addr, *args)
        return super().invoke(addr, *args, **kwargs)

    def prepare_paths(self, entities):
        def paths(u, pc):
            assert self.rq(self.managers[5] - 8) == 1
            self.path_calls += 1
            self.log.append('paths')

        def soldiers(u, _):
            assert self.rq(self.managers[5] - 8) == 1
            it = u.reg_read(SI)
            assert self.rq(it) == self.rq(self.managers[5] + 24)
            self.log.append((self.rq(u.reg_read(SP)) - 5, self.u32(self.rq(it + 40))))

        self.trace(0x467530, paths)
        self.trace(COLLECT, soldiers)


def check_native_paths():
    """Change only a blocked soldier's owner after the geometry controls."""
    g = NativePaths(5, callbacks()[5][-1])
    assert sorted(g.humans) == [91, 92] and sorted(g.bots) == [94, 95]
    coords = {91: (-16., -8.), 92: (-16., 8.), 94: (16., -8.), 95: (16., 8.)}
    blocked = (16., 8., 2.)

    def check(circle, want):
        g.log = []
        got = g.run('native', coords, {}, circle)
        assert got['accept'] == want and got['calls'] == 1, got
        assert g.log == ['paths', (0x4a0e72, 90), (0x4a0f5e, 93), (0x4a0f5e, 93)], g.log
        assert g.rq(g.managers[5] - 8) == 0

    for circle, want in ((None, True), (blocked, False), ((16., -8., 2.), False), (None, True)):
        check(circle, want)
    for owner, want in ((93, False), (800, True), (93, False)):
        g.invoke(0x442330, g.managers[5] + 24, 95, owner)
        assert 95 in g.owned(owner)
        check(blocked, want)
    print('level 5: 4 geometry and 3 ownership controls (separate from ledger visits)')


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    args = ap.parse_args()
    if not __debug__:
        ap.error('the machine-code checks need Python assertions; run without -O')
    queries = Queries()
    raw = queries.render()
    check_native_paths()
    if args.write:
        OUT.write_bytes(raw)
    else:
        assert raw == OUT.read_bytes(), 'owner query traces differ'
    for owner in TYPES:
        sites = [s for s in queries.sites if queries.seen[s] == owner]
        print(owner, len(sites), 'sites,', sum(len(queries.by_site[s]) for s in sites), 'results')
