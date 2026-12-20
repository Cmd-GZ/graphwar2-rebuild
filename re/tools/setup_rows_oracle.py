#!/usr/bin/env python3
"""Drive Linux setup rows from independently timed server messages.

Run the original client and the visible row pass of 0x4d3180, including both
maps, team changes, soldier counts and the name, graphics and rank lookups.
Substitute the engine and resource handles. RetainRows also runs the actual
button registration. Stop at the first leader query, outside the row loop.
"""
import json
import struct

from unicorn import x86_const as x86

from linux_oracle import ROOT, fixture_mode, jsonl
from setup_control_oracle import Setup, DI, SI, DX, CX, R8


# Static call sites in process, indexed by (team, newly created).
ROW_CALLS = {
    (0, True):  (0x4d3fb7, 0x4d3ff5, 0x4d3a67),
    (1, True):  (0x4d421c, 0x4d425a, 0x4d42a0),
    (0, False): (0x4d42d8, 0x4d431c, 0x4d4362),
    (1, False): (0x4d439a, 0x4d43de, 0x4d4424),
}
RANK_WRITES = {0x4c2380: 'no_rank', 0x4c252a: 'no_texture', 0x4c265a: 'hit'}


def call_site(probe, uc):
    return probe.rq(uc.reg_read(x86.UC_X86_REG_RSP)) - 5  # call rel32


class Rows(Setup):
    def __init__(self, missing=(), *, ready=False):
        super().__init__(missing)
        if ready:
            self.ready_setup()
        self.start([])
        self.hook(0x3ac770, self.lookup)
        self.hook(0x4061a0, lambda _: 0)
        self.hook(0x3ec130, self.label)
        self.setup_icons()
        self.setup_ranks()
        self.setup_rows()
        self.modules = self.rq(self.client + 64)
        self.coverage = set()

    def label(self, uc):
        p, s = self.rq(uc.reg_read(DI)), uc.reg_read(SI)
        assert self.nodes[p] == 'PlayerNameLabel'
        self.record['names'].append(self.rd(self.rq(s + 8), self.rq(s + 16)).decode())

    def setup_icons(self):
        for p in [0x3acb00, 0x3adc50]:
            self.hook(p, self.lookup)
        for p in (0x405c70, self.rq(0x9ba808), 0x407580, self.rq(0x9ba720)):
            self.hook(p, lambda uc: 0)
        self.hook(0x447d10, self.hook_funcs[0x447e20])
        self.hook(self.rq(0x9ba810), lambda uc: 5)
        self.hook(self.rq(0x9ba818), self.at)
        self.hook(0x44ccc0, self.margin)
        self.hook(self.rq(0x9baff0), self.variant)
        self.hook(0x3a01a0, self.apply)
        table = self.rq(0x9ba6b0)
        self.wq(table + 0x3d8, 0x4066c0)
        self.wq(table + 0xc10, 0x4066c0)
        self.hook_funcs[self.rq(0x9ba978)] = self.visibility
        self.tnames = {}
        self.slot = None
        self.texture_table(0x150, ["yellow", "bot_0", "green"])
        self.texture_table(0x180, ["regular_eyes", "no_face"])
        self.texture_table(0x1b0, ["no_hat", "soldier_helmet"])

    def at(self, uc):
        self.slot = uc.reg_read(DI)
        return 2

    def margin(self, uc):
        uc.reg_write(DX, 2)
        return 1

    def visibility(self, uc):
        self.record["icons"].append([self.slot, self.nodes[self.rq(uc.reg_read(DI))], bool(uc.reg_read(SI))])

    def variant(self, uc):
        self.tex = self.tnames[self.rq(uc.reg_read(SI))]

    def apply(self, uc):
        prop = self.rd(uc.reg_read(DX), uc.reg_read(CX))
        assert prop == b'set_texture'
        node = self.nodes[self.rq(uc.reg_read(SI))]
        if node == 'RankIcon':
            branch = RANK_WRITES[call_site(self, uc)]
            assert 'rank_icon' not in self.record
            assert (branch == 'hit') == (self.tex != self.empty_icon)
            self.record['rank_icon'] = self.tex
            self.coverage.add((*self.row_kind, branch))
        else:
            self.record["icons"].append([self.slot, node, self.tex])

    def setup_ranks(self):
        # Use the original loader's keys/paths and the ELF's u32 hash. Gd
        # handles are distinct even when two source paths name the same file.
        entries = (ROOT / 'fixtures/resource_truth.jsonl').read_text().splitlines()
        textures = [json.loads(s) for s in entries]
        ranks = {r['key']: r['path'] for r in textures if r.get('offset') == 0x1e0}
        assert sorted(ranks) == list(range(22))
        self.empty_icon, = [r['path'] for r in textures if r.get('offset') == 0x280]
        base = self.loader + 24
        self.tnames[201] = self.empty_icon
        self.wr(base + 0x280, struct.pack('<2Q', 201, 2))
        table = base + 0x1e0
        self.wr(table + 32, struct.pack('<2Q', 12345, 67890))
        key = self.alloc(4)
        ctrl = self.alloc(32 * 24 + 48) + 32 * 24
        group = bytearray([255] * 32)
        for rank, path in ranks.items():
            self.wr(key, struct.pack('<I', rank))
            h = self.invoke_sparse(0x47dec0, table + 32, key)
            i = h & 31
            while group[i] != 255:
                i = (i + 1) & 31
            group[i] = h >> 57
            self.wr(ctrl - 24 * (i + 1), struct.pack('<3Q', rank, 301 + rank, 2))
            self.tnames[301 + rank] = path
        self.wr(ctrl, group + group[:16])
        self.wr(table, struct.pack('<4Q', ctrl, 31, 28 - len(ranks), len(ranks)))

    def texture_table(self, offset, names):
        p = self.loader + 24 + offset
        ctrl = self.alloc(16 * 40 + 32) + 16 * 40
        group = bytearray([255] * 16)
        self.wr(p + 32, struct.pack('<2Q', 12345, 67890))
        for name in names:
            data = name.encode()
            key = self.alloc(len(data))
            self.wr(key, data)
            h = self.invoke_sparse(0x47daa0, p + 32, key, len(data))
            i = h & 15
            while group[i] != 255:
                i = (i + 1) & 15
            group[i] = h >> 57
            self.tnames[key] = name
            self.wr(ctrl - 40 * (i + 1), struct.pack('<5Q', len(data), key, len(data), key, 2))
        self.wr(ctrl, group * 2)
        self.wr(p, struct.pack('<4Q', ctrl, 15, 14 - len(names), len(names)))


    def setup_rows(self):
        # Empty HashMaps with space for 14 rows. Keep their contents across frames.
        for offset in (0x170, 0x1a0):
            ctrl = self.alloc(16 * 24 + 32) + 16 * 24
            self.wr(ctrl, b'\xff' * 32)
            self.wr(self.scene + offset, struct.pack('<6Q', ctrl, 15, 14, 0, 12345, 67890))
        self.hook(self.rq(0x9bc168), lambda uc: 1)
        self.hook(0x3aafa0, self.container)
        for p in (0x406df0, 0x406b00, self.rq(0x9bb260)):
            self.hook(p, lambda uc: 0)
        self.hook(0x40ca50, self.instantiate)
        self.hook(0x4c4c20, self.connect_row)
        self.hook(self.rq(0x9bad70), self.release_row)
        self.trace(0x4c2ef0, self.scope)
        self.trace(0x4c1e40, self.scope)
        self.trace(0x4c2140, self.scope)
        self.trace(0x4d449d, self.done)
        self.rows = {}

    def container(self, uc):
        name = self.rd(uc.reg_read(CX), uc.reg_read(R8))
        self.team = [b'Team1Container', b'Team2Container'].index(name)
        assert call_site(self, uc) == (0x4d3dff, 0x4d4064)[self.team]
        self.containers.append(self.team)
        self.lookup(uc)

    def instantiate(self, uc):
        # +0x1d0 / +0x1e0 are the respective PackedScene handles.
        assert uc.reg_read(DI) == self.scene + 0x1d0 + 16 * self.team
        uc.reg_write(DX, 2)
        return self.alloc(16)

    def connect_row(self, uc):
        pid, node = uc.reg_read(SI), uc.reg_read(DX)
        self.rows[node] = (self.team, pid)
        self.changes.append(['add', self.team, pid])

    def release_row(self, uc):
        self.changes.append(['free', *self.rows.pop(self.rq(uc.reg_read(DI)))])

    def scope(self, uc, pc):
        team, pid = self.rows[uc.reg_read(SI)]
        assert uc.reg_read(DI) == pid and uc.reg_read(CX) == self.modules
        if pc == 0x4c2ef0:
            assert uc.reg_read(R8) == self.loader + 24
            self.row_kind = (team, ['add', team, pid] in self.changes)
            self.calls_seen = []
            self.record = dict(team=team, pid=pid, names=[], icons=[])
            self.writes.append(self.record)
        else:
            assert (team, pid) == (self.record['team'], self.record['pid'])
        self.calls_seen.append(call_site(self, uc))
        if pc == 0x4c2140:
            assert uc.reg_read(R8) == self.loader + 24
            assert tuple(self.calls_seen) == ROW_CALLS[self.row_kind]

    def done(self, uc, pc):
        raise RowsComplete

    def step(self, *events):
        for event in events:
            (tag, fields), = event.items()
            self.remote_event(tag, **fields)
        self.changes, self.writes, self.containers = [], [], []
        # The rest of process normally releases two Rc clones and a backend borrow.
        counters = (self.loader, self.backend - 24, self.backend - 8)
        before = [self.rq(p) for p in counters]
        try:
            self.invoke_sparse(0x4d3180, self.scene)
        except RowsComplete:
            # Registration retains four backend Rc handles per new row.
            # The synthetic button objects remain allocated for this run.
            for p, old in zip(counters, before):
                if p == self.backend - 24 and 0x4c4c20 not in self.hook_funcs:
                    old += 4 * len(self.containers)
                assert self.rq(p) == old + 1
                self.wq(p, old)
        else:
            raise AssertionError("did not reach end of player pass")
        assert self.containers == [t for action, t, _ in self.changes if action == 'add']
        assert sorted(self.rows.values()) == sorted((r['team'], r['pid']) for r in self.writes)
        for r in self.writes:
            assert 'rank_icon' in r
            # Compress actual writes, asserting their order and the three visibility
            # bits in every slot. Null texture/name means no setter was called.
            icons = iter(r.pop('icons'))
            r['visible'] = []
            for i in range(5):
                writes = []
                entry = next(icons)
                visible = entry[2]
                assert isinstance(visible, bool)
                for layer in ('SkinIcon', 'FaceIcon', 'HatIcon'):
                    assert entry == [i, layer, visible]
                    entry = next(icons)
                    if entry[1] == layer:
                        assert entry[0] == i and isinstance(entry[2], str)
                        writes.append(entry[2])
                        entry = next(icons)
                    else:
                        writes.append(None)
                assert entry == [i, 'EmptyIcon', not visible]
                assert r.setdefault('textures', writes) == writes
                r['visible'].append(visible)
            assert next(icons, None) is None
            names = r.pop('names')
            assert len(names) <= 1
            r['name'] = names[0] if names else None
        return dict(events=events, changes=self.changes, rows=self.writes)


class RowsComplete(Exception):
    pass


class RetainRows(Rows):
    """Check both deletion passes per team and register the live callbacks."""
    def __init__(self, missing=()):
        super().__init__(missing)
        del self.hook_funcs[0x4c4c20]
        self.hook(0x3ad570, self.lookup)
        self.trace(0x4c4c20, self.register)
        for pc in (0x3ab590, 0x4095a0, 0x3ad570, 0x4098f0, 0x4c537d, 0x4c5384):
            self.trace(pc, self.entry_call)
        for pc in (0x444760, 0x443de0, 0x444868, 0x443ee8, 0x444917, 0x443f97):
            self.trace(pc, self.retain)
        registry = {self.types[add][0]: rc for _, add, _, rc in self.registry}
        self.players = registry['GraphwarPlayerManager']
        self.teams = registry['GraphwarTeamManager']
        self.watched = [registry['Graphwar' + name + 'Manager'] for name in
                        ('Player', 'Team', 'Soldier', 'Graphics', 'Name', 'Rank')]
        for pc in (0x4d3dff, 0x4d4064, 0x4c4c20, 0x4c2ef0, 0x4c3029, 0x4c30f8,
                   0x4c32ca, 0x4c1e40, 0x4c1efe, 0x4c2028, 0x4c2140, 0x4c2208, *RANK_WRITES):
            self.trace(pc, self.check_borrows)
        for pc in (0x4d33a8, 0x4d3419, 0x4d3538, 0x4d3739, 0x4d35ea, 0x4d37fa,
                   0x4d35ef, 0x4d37ff, 0x4d3929, 0x4d3983, 0x4d3acd):
            self.trace(pc, self.visit)

    def register(self, uc, pc):
        self.connect_row(uc)
        self.entry_calls = []
        self.prev_leader = self.rd(self.scene + 0x1f5, 1)
        self.entry_pid = uc.reg_read(x86.UC_X86_REG_ESI)

    def entry_call(self, uc, pc):
        if self.entry_calls is None:
            return
        assert all(self.rq(rc + 16) == 1 for rc in (self.players, self.teams, self.loader))
        assert self.rq(self.backend - 8) == 1
        if pc in (0x3ab590, 0x4095a0):
            self.entry_calls.append('root' if pc == 0x3ab590 else 'backend')
        elif pc == 0x3ad570:
            self.entry_calls.append(self.rd(uc.reg_read(CX), uc.reg_read(R8)).decode())
        elif pc == 0x4098f0:
            self.entry_calls.append(self.nodes[self.rq(uc.reg_read(SI))])
        elif pc == 0x4c537d:
            names = ('ChangeTeamButton', 'RemovePlayerButton', 'AddSoldierButton', 'RemoveSoldierButton')
            assert self.entry_calls == ['root', 'backend'] + [v for key in names for v in (key, key)]
            assert self.rd(self.scene + 0x1f5, 1) == self.prev_leader
            slots = list(self.nodes)[-4:]
            assert [self.nodes[node] for node in slots] == list(names)
            for node in slots:
                assert self.rq(node + 72) == 1
                ptr = self.rq(node + 64)
                env, vt = self.rq(ptr), self.rq(ptr + 8)
                assert self.rq(vt + 8) == 16 and self.rq(env) == self.backend - 24
                assert self.u32(env + 8) == self.entry_pid
        else:
            assert self.rd(self.scene + 0x1f5, 1) == b'\x02'
            self.entry_calls = None

    def retain(self, uc, pc):
        team = int(pc in (0x443de0, 0x443ee8, 0x443f97))
        assert self.rq(self.players + 16) == self.rq(self.teams + 16) == 1
        assert self.rq(self.loader + 16) == 0
        if pc in (0x444760, 0x443de0):
            assert uc.reg_read(DI) == self.scene + (0x170, 0x1a0)[team]
            assert self.probed == [key for key in self.old if key[0] <= team]
            assert self.changes == self.expected_frees
            assert self.passes == list(range(team))
            self.passes.append(team)
        elif pc in (0x444868, 0x443ee8):
            self.retained_checks.append((team, uc.reg_read(x86.UC_X86_REG_EBP)))
        else:
            self.retained_teams.append((team, uc.reg_read(x86.UC_X86_REG_ESI)))

    def check_borrows(self, uc, pc):
        # Node lookup precedes the name/rank borrow, which covers the setter.
        icons = int(pc in (0x4c3029, 0x4c30f8, 0x4c32ca))
        borrows = [self.rq(rc + 16) for rc in self.watched]
        assert borrows == [1, 1 + icons, icons, icons, int(pc == 0x4c2028),
                           int(pc in RANK_WRITES)], (hex(pc), borrows)
        assert self.rq(self.loader + 16) == 1

    def visit(self, uc, pc):
        refs = self.rq(self.players + 16), self.rq(self.teams + 16)
        if pc in (0x4d33a8, 0x4d3419, 0x4d3929, 0x4d3983):
            assert self.rq(self.loader + 16) == int(pc >= 0x4d3929)
        if pc in (0x4d33a8, 0x4d3929):
            assert refs == (0, 0)
            self.seen.append(pc)
            if pc == 0x4d33a8:
                self.ids = [self.u32(a) for a in self.buckets(self.players + 48, 8)]
                self.old = [(team, self.u32(p)) for team, offset in enumerate((0x170, 0x1a0))
                            for p in self.buckets(self.scene + offset, 24)]
            else:
                assert self.passes == [0, 1]
                assert self.retained_checks == self.probed == self.old
                assert self.retained_teams == self.queried
                assert self.queried == [key for key in self.old if key[1] in self.ids]
                assert self.changes == self.expected_frees
            return
        if pc in (0x4d3419, 0x4d3983):
            assert refs == (1, 0)
            self.seen.append(pc)
            return
        assert refs == (1, 1)
        if pc == 0x4d3acd:
            self.scanned.append(uc.reg_read(x86.UC_X86_REG_ESI))
            return
        team = int(pc in (0x4d3739, 0x4d37fa, 0x4d37ff))
        pid = uc.reg_read(x86.UC_X86_REG_EBX)
        if pc in (0x4d3538, 0x4d3739):
            self.probed.append((team, pid))
            if pid not in self.ids:
                self.expected_frees.append(['free', team, pid])
        elif pc in (0x4d35ea, 0x4d37fa):
            assert pid == uc.reg_read(x86.UC_X86_REG_ESI)
            self.queried.append((team, pid))
        elif uc.reg_read(x86.UC_X86_REG_AL) != team:
            self.expected_frees.append(['free', team, pid])

    def step(self, *events):
        self.seen, self.probed, self.queried, self.expected_frees, self.scanned = [], [], [], [], []
        self.entry_calls = None
        self.passes, self.retained_checks, self.retained_teams = [], [], []
        row = super().step(*events)
        assert self.entry_calls is None
        assert self.seen == [0x4d33a8, 0x4d3419, 0x4d3929, 0x4d3983]
        assert self.scanned == self.ids
        assert all(self.rq(rc + 16) == 0 for rc in self.watched)
        return row


def mixed_rows():
    # More than one row in both maps. Check cross-team moves, a missing key in
    # each map and a player whose TeamInfo arrives a frame later.
    g = RetainRows()
    def player(pid):
        return {'PlayerInfo': dict(player_id=pid, connection_id=pid + 17)}

    def team(pid, index):
        return {'TeamInfo': dict(entity_id=pid, team=f'Team{index + 1}')}

    g.step(*(e for i in range(1, 7) for e in (player(i), team(i, i % 2))))
    g.step(team(1, 0), team(2, 1), {'EntityRemoved': dict(entity_id=3)},
           {'EntityRemoved': dict(entity_id=4)}, player(7))
    assert set(g.rows.values()) == {(0, 1), (1, 2), (1, 5), (0, 6)}
    assert len(g.expected_frees) == 4 and len(g.queried) == 4
    assert g.step(team(7, 1))['changes'] == [['add', 1, 7]]
    assert g.step()['changes'] == []
    drop_team = {'RemoveTeam': dict(entity_id=7)}
    assert g.step(drop_team)['changes'] == [['free', 1, 7]]
    assert (1, 7) in g.queried and (1, 7) in g.retained_teams
    assert g.step(team(7, 0))['changes'] == [['add', 0, 7]]


def required_nodes():
    # Missing scene nodes and absent player data take different branches.
    class MissingNode(Exception):
        pass

    for node, line, col in (
        ('Team1Container', 144, 149), ('Team2Container', 161, 149),
        ('PlayerNameLabel', 178, 127), ('RankIcon', 187, 121),
        ('SoldierIconContainer', 212, 148), ('SkinIcon', 227, 120),
        ('FaceIcon', 235, 120), ('HatIcon', 243, 118), ('EmptyIcon', 251, 122),
    ):
        q = RetainRows([node])

        def unwrap(uc):
            loc = uc.reg_read(DI)
            assert q.rd(q.rq(loc), q.rq(loc + 8)) == b'src/graphwar_setup_control.rs'
            raise MissingNode(q.u32(loc + 16), q.u32(loc + 20))

        q.hook(q.rq(0x9ba870), unwrap)
        team = 'Team2' if node == 'Team2Container' else 'Team1'
        try:
            q.step({'PlayerInfo': dict(player_id=7, connection_id=8)},
                   {'TeamInfo': dict(entity_id=7, team=team)})
        except MissingNode as e:
            assert e.args == (line, col), (node, e.args)
        else:
            raise AssertionError(f'{node} was not required')


def frames():
    p, b = 72304, 72314
    x = RetainRows()
    yield x.step({'PlayerInfo': dict(player_id=p, connection_id=32)})
    yield x.step({'TeamInfo': dict(entity_id=p, team='Team2')})
    yield x.step(*[{'SoldierInfo': dict(soldier_id=p + i, player_id=p)} for i in (1, 2)])
    yield x.step({'SkinGraphicsInfo': dict(entity_id=p + 1, graphics_str='green')})
    yield x.step({'SkinGraphicsInfo': dict(entity_id=p, graphics_str='yellow')})
    yield x.step({'NameInfo': dict(entity_id=p, name='小蓝')})
    yield x.step({'FaceGraphicsInfo': dict(entity_id=p, graphics_str='regular_eyes')})
    yield x.step({'HatGraphicsInfo': dict(entity_id=p, graphics_str='soldier_helmet')})
    yield x.step({'NameInfo': dict(entity_id=p, name='')})
    yield x.step({'NameInfo': dict(entity_id=p, name='再次加入')})
    yield x.step({'TeamInfo': dict(entity_id=p, team='Team2')})
    yield x.step({'TeamInfo': dict(entity_id=p, team='Team1')})
    yield x.step({'PlayerInfo': dict(player_id=b, connection_id=32)},
                 {'SoldierInfo': dict(soldier_id=b + 1, player_id=b)})
    yield x.step({'TeamInfo': dict(entity_id=b, team='Team2')})
    yield x.step({'SkinGraphicsInfo': dict(entity_id=b, graphics_str='bot_0')})
    yield x.step({'FaceGraphicsInfo': dict(entity_id=b, graphics_str='no_face')},
                 {'HatGraphicsInfo': dict(entity_id=b, graphics_str='no_hat')})
    yield x.step({'NameInfo': dict(entity_id=b, name='Skynet')})
    yield x.step({'SkinGraphicsInfo': dict(entity_id=p, graphics_str='unknown')})
    yield x.step({'SkinGraphicsInfo': dict(entity_id=p, graphics_str='green')})
    yield x.step({'EntityRemoved': dict(entity_id=b + 1)})
    yield x.step({'EntityRemoved': dict(entity_id=b)})
    yield x.step({'EntityRemoved': dict(entity_id=p)})
    yield x.step({'PlayerInfo': dict(player_id=b, connection_id=45)},
                 {'TeamInfo': dict(entity_id=b, team='Team1')})
    yield x.step({'NameInfo': dict(entity_id=b, name='new')})

    def rank(value):
        return {'RankInfo': dict(entity_id=b, rank=value)}

    def move(team):
        return {'TeamInfo': dict(entity_id=b, team=team)}

    for value in range(22):
        yield x.step(rank(value))
    yield x.step(rank(22))
    yield x.step(move('Team2'))
    yield x.step({'NameInfo': dict(entity_id=b, name='保留')})
    yield x.step(move('Team1'))
    yield x.step(rank(7), move('Team2'))
    yield x.step(rank(21))
    yield x.step(move('Team1'))
    yield x.step(rank(None))
    yield x.step(move('Team2'))
    yield x.step(rank(None))
    yield x.step(rank(0xffffffff), {'NameInfo': dict(entity_id=b, name='')})
    yield x.step({'EntityRemoved': dict(entity_id=b)})
    yield x.step(rank(3), move('Team1'), {'NameInfo': dict(entity_id=b, name='先到')})
    yield x.step({'PlayerInfo': dict(player_id=b, connection_id=47)})
    assert x.coverage == {(*route, branch) for route in ROW_CALLS for branch in RANK_WRITES.values()}


def main():
    write = fixture_mode(__doc__)
    mixed_rows()
    required_nodes()
    rows = list(frames())
    print(f'{sum(len(r["rows"]) for r in rows)} row refreshes, 4 routes × 3 rank branches, 9 missing nodes')
    jsonl(ROOT / 'fixtures/setup_rows_truth.jsonl', rows, write)


if __name__ == '__main__':
    main()
