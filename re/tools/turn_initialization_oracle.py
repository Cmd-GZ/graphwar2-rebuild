#!/usr/bin/env python3
"""Separate the two player-table traversals inside the original start_game.

Normal cases keep both tables unchanged. In the controlled rematch, swap the
complete player RawTable at the second lookup, between unborrowed reads. No
Rust code in the sample is patched. A switched roster is a diagnostic input,
not a claim about a possible network event at this point.
"""
from collections import Counter
import struct

from unicorn.x86_const import UC_X86_REG_RSP as SP

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl
from macos_closures import direct_calls, load
from macos_machine import MachMachine, mac_imports
from module_container_oracle import AndroidOracle, MAGIC, a64c
from turn_manager_oracle import Oracle, DI, SI, DX, HIGH
import turn_sites as sites

TURN = 'graphwarrust::graphwar_turn_manager::'
GSM = '<graphwarrust::graphwar_game_state_manager::GraphwarGameStateManager>::'
INSERT = ('<hashbrown::map::HashMap<u32, ' + TURN +
          'TurnHolder, std::hash::random::RandomState>>::insert')
# Linux call sites. The four values are the expected RefCell borrow counters
# of player, team and soldier managers, followed by the turn mutex lock word.
LOCKS = {
    0x46fa55: (1, 0, 0, 0),
    0x46fa7e: (0, 0, 0, 0),
    0x46fbbb: (0, 1, 0, 1),
    0x46fcdf: (0, 1, 0, 1),
    0x46fda3: (0, 0, 0, 1),
    0x46ff12: (0, 0, 0, 0),
    0x46ff8f: (1, 0, 0, 0),
    0x46fffd: (0, 0, 0, 0),
    0x47009b: (0, 0, 1, 0),
    0x470157: (0, 0, 0, 1),
    0x470266: (0, 0, 0, 0),
    0x47027c: (0, 0, 0, 0),
}


class Opening(Oracle):
    def __init__(self, swap, counts):
        super().__init__()
        self.counts = counts
        self.swap = swap
        self.round = 0
        for pc in LOCKS:
            self.trace(pc, self.visit)
        self.trace(0x3bea40, self.enter)
        for site in (0x46fa55, 0x46ff8f, 0x473832):
            self.trace(site + 5, self.result)
        self.trace(0x490970, self.grow)

    def grow(self, uc, pc):
        self.counts[self.rq(uc.reg_read(SP)) - 6] += 1

    def enter(self, uc, pc):
        it = uc.reg_read(SI)
        assert self.rq(it) == self.rq(self.p + 24)
        self.out = uc.reg_read(DI)
        self.keys = [self.u32(p) for p in self.buckets(self.p + 24, 8)]
        assert len(self.keys) == self.rq(it + 32)

    def result(self, uc, pc):
        assert self.vec(self.out) == self.keys
        if pc == 0x473837:
            self.counts[pc-5] += 1
        else:
            self.reads.append(self.keys)

    def visit(self, uc, pc):
        self.counts[pc] += 1
        counters = tuple(self.rq(x - 8) for x in (self.p, self.teams, self.s))
        assert counters + (self.u32(self.a + 16),) == LOCKS[pc], hex(pc)
        assert self.rq(self.t - 8) == (0 if pc == 0x47027c else 2**64 - 1)
        if pc in (0x46fbbb, 0x46fcdf):
            self.queries.append([int(pc == 0x46fcdf), uc.reg_read(SI)])
        elif pc == 0x46ff12 and self.round == 2 and self.swap:
            self.wr(self.p + 24, self.replacement)
        elif pc == 0x47009b:
            self.owners.append(self.u32(uc.reg_read(SP) + 0x18))
        elif pc == 0x470157:
            self.writes.append(uc.reg_read(DX))
        elif pc == 0x47027c:
            assert uc.reg_read(SI) == 2

    def advance(self, tick, time, start=False):
        assert start
        self.round += 1
        if self.swap and self.round == 2:
            tmp = self.alloc(96)
            self.wr(tmp, self.rd(self.p - 24, 96))
            self.map_inputs(tmp, [(4, 24), (99, 119)])
            self.replacement = self.rd(tmp + 48, 32)
        self.reads, self.queries, self.owners, self.writes = [], [], [], []
        step = super().advance(tick, time, start)
        assert len(self.reads) == 2 and self.reads[0] == self.players
        assert self.reads[1] == self.owners == self.writes
        assert sorted(self.reads[0]) == sorted(step['before']['order'])
        if self.swap and self.round == 2:
            assert set(self.reads[1]) == {4, 99}
            assert {e[0] for e in step['before']['entries']} == {4, 7, 99}
        else:
            assert self.reads[0] == self.reads[1]
        return dict(reads=self.reads, queries=self.queries, owners=self.owners, writes=self.writes,
                    **step)


def scenarios(counts):
    # The earliest pair exercises replacement, the wider case triggers table growth.
    for mode in (0, 1):
        for swap in (False, True):
            vm = Opening(swap, counts)
            teams = [(4, 0), (7, 1)]
            soldiers = [(41, 4), (71, 7), (991, 99), (993, 99), (72, 7)]
            result = vm.start_game(teams, soldiers, [0, 0, 0x80000000]*2 + [0]*58, mode, 2)
            vm.invoke(0x4737a0, vm.gsm)
            yield dict(swap=swap, **result)
    vm = Opening(False, counts)
    teams = [(k+1, k % 2) for k in range(10)]
    soldiers = [(200 + k, k) for k in range(1, 9)]
    yield dict(swap=False, **vm.start_game(teams, soldiers, list(range(64)), 0, 2))
    vm = Opening(False, counts)
    for pid in range(10):
        vm.invoke(0x4638f0, vm.t, pid + 1, pid + 400)
    assert counts[0x443564] and counts[0x463d38]


def returning(g, addr, arm64, output, *args):
    if not arm64:
        g.invoke(addr, output, *args)
    elif isinstance(g, AndroidOracle):
        g.call(addr, args, sret=output, max_steps=100000)
        assert g.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC
    else:
        g.uc.reg_write(a64c.UC_ARM64_REG_X8, output)
        g.invoke(addr, *args)


def key_order(g, addr, arm64, indices):
    # Recreate a Rust Keys iterator after loading its first group of controls.
    ctrl = g.alloc(320) + 256
    table = bytearray([255] * 32)
    for i in indices:
        table[i] = i
        g.wr(ctrl - 8 * (i + 1), struct.pack('<II', (i + 4) * 53, i + 21))
    g.wr(ctrl, bytes(table))
    it, out = g.alloc(40), g.alloc(24)
    if arm64:
        mask = sum(128 << (8 * i) for i in indices if i < 8)
        args = [ctrl, mask, ctrl + 8, ctrl + 32, len(indices)]
    else:
        mask = sum(1 << i for i in indices if i < 16)
        args = [ctrl, ctrl + 16, ctrl + 32, mask, len(indices)]
    g.wr(it, struct.pack('<5Q', *args))
    returning(g, addr, arm64, out, it)
    assert g.rq(out + 16) == len(indices)
    if indices:
        keys = g.rd(g.rq(out + 8), len(indices) * 4)
        assert keys == b''.join(struct.pack('<I', (i + 4) * 53) for i in indices)


def exercise(g, collect, insert, arm64):
    for indices in ([], [0], [2, 5, 12, 15, 16, 17, 19, 31], [31], [9, 18, 23, 24, 25, 30]):
        key_order(g, collect, arm64, indices)
    table, ctrl = g.alloc(48), g.alloc(16)
    g.wr(ctrl, b'\xff' * 16)
    g.wr(table, struct.pack('<6Q', ctrl, 0, 0, 0, 7, 19))
    holder, out = g.alloc(32), g.alloc(32)
    saved = {}
    for i, pid in enumerate(list(range(20)) + [0, 4, 7, 7, 12]):
        vec = g.alloc(12)
        g.wr(vec, struct.pack('<3I', 100 + i, 200 + i, 300 + i))
        new = struct.pack('<4Q', 3, vec, 3, i % 3)
        g.wr(holder, new)
        g.wr(out, b'\xa5' * 32)
        returning(g, insert, arm64, out, table, pid, holder)
        if pid in saved:
            assert g.rd(out, 32) == saved[pid]
        else:
            assert g.rq(out) == (2**64 - 1 if isinstance(g, MachMachine) else HIGH)
        saved[pid] = new
        assert g.rq(table + 24) == len(saved)


def mac_sites():
    versions, _ = load()
    for version, pair in versions.items():
        for g in pair.values():
            def calls(parent, dest):
                return [pc for pc, target in direct_calls(g, parent) if target == dest]

            aliases = []
            for _, _, _, _, role, _ in sites.CALLS[sites.COLLECT]:
                parent = GSM if role == 'remove_all_players' else '<' + TURN + 'GraphwarTurnManager>::'
                name, = [s for s in g.names if 'Keys<u32, u32>' in s and
                         parent + role + '::{closure#0}' in s and s.endswith('>>::from_iter')]
                aliases.append(g.one(name))
            collect, = set(aliases)
            start = g.one(GSM + 'start_game')
            remove = g.one(GSM + 'remove_all_players')
            setter = '<' + TURN + 'GraphwarTurnManager>::set_turn'
            insert = g.one(INSERT)
            grow, = [g.one(n) for n in g.names if n.startswith(
                '<hashbrown::raw::RawTable<(u32, ' + TURN + 'TurnHolder)>>::reserve_rehash::<')]
            first, second = calls(start, collect)
            write, = calls(start, insert)
            assert first < second < write and len(calls(remove, collect)) == 1
            assert len(calls(insert, grow)) == 1
            if version in ('2.0.53', '2.0.54'):
                assert len(calls(g.one(setter), grow)) == 1
            else:
                assert setter not in g.names
            m = MachMachine(g)
            mac_imports(m)
            exercise(m, collect, insert, m.arm)
            yield version, g.arch


def main():
    import addr_probe
    from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
    write = fixture_mode(__doc__)
    android = AndroidOracle()
    dis = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    for group in sites.CALLS.values():
        for _, _, bl, dst, _, _ in group:
            op, = dis.disasm(android.rd(bl, 4), bl)
            assert (op.mnemonic, op.op_str) == ('bl', f'#{dst:#x}')
    exercise(LinuxOracle(), sites.COLLECT, sites.INSERT, False)
    exercise(android, 0x3b3650, 0x4636e0, True)
    assert len(set(mac_sites())) == 8
    counts = Counter()
    games = list(scenarios(counts))
    assert all(counts[pc] for pc in LOCKS)
    entries = list(sites.rows(addr_probe.Ctx(addr_probe.SO_DEFAULT), counts))
    raw = '\t'.join(sites.HEADER) + '\n' + ''.join('\t'.join(r.values()) + '\n' for r in entries)
    if write:
        sites.OUT.write_bytes(raw.encode())
    elif sites.OUT.read_bytes() != raw.encode():
        raise SystemExit(f'{sites.OUT.name} differs')
    jsonl(ROOT / 'fixtures/turn_initialization_truth.jsonl', games, write)
    print('Linux/Android/Mac x8 keys and TurnHolder inserts, Linux visits',
          {hex(k): v for k, v in counts.items()})


if __name__ == '__main__':
    main()
