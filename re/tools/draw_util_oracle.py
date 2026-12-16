#!/usr/bin/env python3
"""Execute GraphwarDrawUtil with the supplied Linux managers and event queue.

The nullable client contains only the observed container slot. Local player
IDs and the bot keys are controlled inputs. The ELF constructs the teams,
turn data and container and performs all four lookups and both turn modes.
"""
import itertools
import struct

from linux_oracle import LinuxOracle, ROOT, fixture_mode, jsonl


class DrawOracle(LinuxOracle):
    def __init__(self):
        super().__init__()
        self.init_event_bus()
        self.lookups = []
        for addr in (0x46c430, 0x46b460, 0x46b8b0, 0x46b740):
            self.trace(addr, lambda uc, pc: self.lookups.append(pc))
        self.turn_lists = []
        self.trace(0x4be7f6, self.read_turns)
        self.trace(0x4beb95, self.check_freed)
        assert self.rq(0x9bbec8) == 0x4627c0

    def read_turns(self, uc, _):
        from unicorn.x86_const import UC_X86_REG_RSP
        vec = uc.reg_read(UC_X86_REG_RSP) + 0x60
        n = self.rq(vec + 16)
        assert n <= 128
        self.turn_lists.append([self.u32(self.rq(vec + 8) + i * 4) for i in range(n)])

    def check_freed(self, uc, _):
        assert self.counts() == self.base_counts

    def counts(self):
        return [(self.rq(p), self.rq(p + 8), self.rq(p + 16))
                for p in (self.container, self.local, self.bots, self.teams, self.turns)]

    def bot_keys(self, keys):
        # +0x30 in the Rc is the ctrl pointer, with 120-byte buckets.
        size = 16
        assert len(keys) <= 14
        self.wr(self.bots + 0x50, struct.pack('<QQ', 12345, 67890))
        key = self.alloc(4)
        ctrl = self.alloc(size * 120 + 32) + size * 120
        group = bytearray([255] * size)
        for player in keys:
            self.wr(key, struct.pack('<I', player))
            h = self.invoke(0x47dec0, self.bots + 0x50, key)
            index = h & 15
            while group[index] != 255:
                index = (index + 1) & 15
            group[index] = h >> 57
            self.wr(ctrl - 120 * (1 + index), self.rd(key, 4))
        self.wr(ctrl, group * 2)
        self.wr(self.bots + 0x30, struct.pack('<QQQQ', ctrl, 15, 14 - len(keys), len(keys)))

    def setup(self, client, local, teams, bots, turn, mode):
        self.client = client
        self.container = self.module_container()
        self.wq(client, 1)
        self.wq(client + 0x40, self.container)
        self.local = self.rc(64)
        self.bots = self.rc(72)
        self.teams = self.invoke(0x3c1fc0, self.handler, self.queue, self.container)
        self.turns = self.invoke(0x463790, self.handler, self.queue, self.container)
        for rc, add in [(self.local, 0x4694f0), (self.bots, 0x469e50),
                        (self.teams, 0x469770), (self.turns, 0x46a030)]:
            self.add_module(self.container, add, rc)
        data = self.alloc(len(local) * 4)
        if local:
            self.wr(data, struct.pack('<' + 'I' * len(local), *local))
        self.wr(self.local + 24, struct.pack('<QQQ', len(local), data, len(local)))
        self.bot_keys(bots)
        for pid, team in teams:
            self.invoke(0x3c17d0, self.teams + 24, pid, team)
        for i, pid in enumerate(turn):
            self.invoke(0x4638f0, self.turns + 24, pid, i + 1000)
        self.invoke(0x462d20, self.turns + 24, mode)
        self.lookups.clear()
        self.turn_lists.clear()
        self.base_counts = self.counts()

    def validate(self, turn, mode):
        assert self.lookups == [0x46c430, 0x46b460, 0x46b8b0, 0x46b740]
        assert len(self.turn_lists) == 1
        assert sorted(self.turn_lists[0]) == (sorted(set(turn)) if mode else turn[-1:])
        assert self.counts() == self.base_counts

    def overview(self, case, local, teams, bots, turn, mode):
        self.setup(self.alloc(0x80), local, teams, bots, turn, mode)
        result = self.invoke(0x4be6e0, self.client)
        self.validate(turn, mode)
        return dict(case=case, local=local, teams=teams, bots=bots, turn=turn, mode=mode,
                    packed=result)


def cases():
    teams = [(7, 0), (11, 1), (13, 0), (17, 1)]
    # Same turn ids with and without a local human on either team.
    for mode, loc, bot, turn in itertools.product(
            (0, 1), ([], [7], [11], [7, 11]), ([], [7], [11], [7, 11]),
            ([], [7], [11], [7, 11], [13, 17])):
        yield 'matrix', loc, teams, bot, turn, mode
    yield 'missing-team', [3, 4, 7], teams, [], [3, 4], 1
    yield 'repeated', [7, 11, 7, 11], teams, [7], [7, 11, 7], 0
    yield 'exclusions', [7, 11, 13, 17], teams, [7, 17], [17, 7], 1
    yield 'unsigned', [0xffffffff, 0x80000000], [(0xffffffff, 0), (0x80000000, 1)], [], [0xffffffff], 0
    for n in (15, 16, 17, 31, 32, 33):
        ids = list(range(50, 50 + n))
        yield 'vector', [ids[0], ids[-1], 250], [(ids[0], 0), (ids[-1], 1), (250, 0)], [], ids, 1


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    o = DrawOracle()
    assert o.invoke(0x4be6e0, 0) == 0 and not o.lookups
    rows = [o.overview(*case) for case in cases()]
    print('packed outputs', sorted(set(hex(row['packed']) for row in rows)))
    jsonl(ROOT / 'fixtures/draw_util_truth.jsonl', rows, write)
