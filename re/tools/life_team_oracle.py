"""Replay Life and Team manager mutations through the pinned Linux event pump."""
import struct

from unicorn.x86_const import UC_X86_REG_RDX, UC_X86_REG_RSI

from linux_oracle import ROOT, LinuxOracle, fixture_mode, jsonl

HIGH = 1 << 63
MAX = 0xffff_ffff
SUBSCRIPTIONS = [
    # subscription id, event, vtable, callback slot, handler
    (1, 5, 0x9528c0, 0x3c1fa0, 0x3c1cf0),
    (2, 14, 0x9528e8, 0x3c1f80, 0x3c1f40),
    (3, 5, 0x9566d0, 0x454750, 0x454120),
    (4, 14, 0x9566f8, 0x454770, 0x454420),
    (5, 0, 0x956720, 0x454730, 0x454020),
]
CALLS = {'team': 0x3c17d0, 'leave': 0x3c1980, 'set': 0x454b40, 'queue': 0x453de0}
BUS = {'connect': 5, 'remove': 14, 'tick': 0}


def serialized_team(oracle, team):
    """Run the real serde_json field writer on a single byte from the Team map."""
    compound = oracle.alloc(16)
    serializer = oracle.alloc(8)
    vec = oracle.alloc(24)
    buf = oracle.alloc(64)
    key = oracle.alloc(4)
    value = oracle.alloc(8)
    oracle.wr(compound, struct.pack('<QQ', serializer, 1))
    oracle.wq(serializer, vec)
    oracle.wr(vec, struct.pack('<QQQ', 64, buf, 0))
    oracle.wr(key, b'team')
    oracle.wq(value, team)
    assert oracle.invoke(0x3cbe80, compound, key, 4, value) == 0
    return oracle.rd(buf, oracle.rq(vec + 16))


class LifeTeam(LinuxOracle):
    def __init__(self, seed):
        super().__init__()
        self.init_event_bus(random_state=seed)
        container = self.module_container()
        self.team = self.invoke(0x3c1fc0, self.handler, self.queue, container) + 24
        self.life = self.invoke(0x454790, self.handler, self.queue) + 24
        for manager, weak in [(self.team, 4), (self.life, 5)]:
            assert self.rq(manager) == manager - 24 and self.rq(manager + 8) == self.queue
            assert self.rq(manager - 16) == weak  # implicit + self + callbacks
        assert self.rq(self.team + 16) == container
        assert serialized_team(self, 0) == b'"team":"Team1"'
        assert serialized_team(self, 1) == b'"team":"Team2"'
        self.teams = self.rq(self.team + 24) + 24
        self.alive = self.rq(self.life + 16) + 24
        self.seen = {0, MAX}
        self.outputs = []
        self.calls = []
        self.resend = []
        for pc in (0x454139, 0x45413e, 0x45419b, 0x4542eb, 0x4542f3):
            self.trace(pc, self.resend_step)
        self.trace(0x3d3530, self.publish)
        actual = sorted((self.u32(slot), self.rq(entry), self.rq(slot + 16))
                        for entry in self.buckets(self.handler + 8, 56)
                        for slot in self.buckets(entry + 8, 24))
        assert actual == [item[:3] for item in SUBSCRIPTIONS]
        for _, _, vtable, callback, method in SUBSCRIPTIONS:
            assert self.rq(vtable + 32) == callback
            for address in (callback, method):
                self.trace(address, lambda uc, pc: self.calls.append(pc))

    def resend_step(self, uc, pc):
        assert self.op == 'connect'
        assert self.u32(self.alive - 8) == int(pc == 0x4542eb)
        self.resend.append(pc)

    def publish(self, uc, pc):
        event = uc.reg_read(UC_X86_REG_RSI)
        tag = self.rq(event) - HIGH
        if tag in BUS.values():
            return
        value = self.u32(event + 12)
        row = [tag, self.u32(event + 8)]
        if tag in (24, 27):
            row.append(value & 255)  # ignore uninitialized padding
        elif tag == 28:
            row.append(value)
        else:
            assert tag == 25, tag
        assert self.u32(self.teams - 8) == int(tag in (24, 25))
        assert self.u32(self.alive - 8) == int(tag == 27 and self.op == 'connect')
        if tag == 27 and self.op == 'connect':
            self.resend.append(pc)
        self.outputs.append(row)

    def dispatch(self, op, *args):
        self.op = op
        self.outputs.clear()
        self.calls.clear()
        self.resend.clear()
        if op not in ('connect', 'tick'):
            self.seen.add(args[0])
        if op in BUS:
            event = self.alloc(72)
            self.wr(event, struct.pack('<QI', HIGH + BUS[op], args[0]))
            self.invoke(0x3d3530, self.queue + 24, event)
        else:
            manager = self.team if op in ('team', 'leave') else self.life
            self.invoke(CALLS[op], manager, *args)
        self.invoke(0x3d3630, self.handler)
        assert self.rq(self.queue + 48) == self.rq(self.queue + 72) == 0
        expected = [item[3:] for item in SUBSCRIPTIONS if item[1] == BUS.get(op)]
        assert sorted(zip(self.calls[::2], self.calls[1::2])) == sorted(expected)
        assert len(self.calls) == 2 * len(expected)
        if op == 'connect':
            # Snapshot keys first, then lock and publish each current value separately.
            per_entity = [0x45419b, 0x3d3530, 0x4542eb, 0x4542f3]
            assert self.resend == [0x454139, 0x45413e] + per_entity * self.rq(self.alive + 24)
        # Preserve the observed order. NewConnection walks two randomized maps,
        # so only that operation is compared as a multiset in the Rust test.
        return dict(op=op, args=args, emit=self.outputs.copy(), **self.snapshot())

    def snapshot(self):
        vec = self.alloc(24)
        self.invoke(0x453c60, vec, self.life)
        ids = sorted(self.u32(self.rq(vec + 8) + i * 4) for i in range(self.rq(vec + 16)))
        assert ids == sorted(self.u32(b) for b in self.buckets(self.alive, 8))
        states = []
        for key in sorted(self.seen):
            team = self.invoke(0x3c2120, self.team, key) & 255
            alive = self.invoke(0x454950, self.life, key) & 255
            present = self.invoke(0x453a60, self.life, key) & MAX
            assert present in (0, 1)
            death = self.uc.reg_read(UC_X86_REG_RDX) & MAX if present else None
            states.append([key, team, alive, death])
        pending = sorted([self.u32(b), [self.u32(self.rq(b + 16) + i * 4)
                                        for i in range(self.rq(b + 24))]]
                         for b in self.buckets(self.life + 24, 32))
        return dict(ids=ids, states=states, pending=pending,
                    pick=self.invoke(0x3c1b40, self.team) & 255)


def rows():
    cases = [
        ('lobby', [
            ('connect', 5), ('leave', 0), ('team', 1, 0), ('team', MAX, 1), ('team', 42, 1),
            ('team', 42, 1), ('team', 42, 0), ('team', 0, 1), ('leave', MAX),
            ('leave', MAX), ('set', 0, 1, 1, MAX), ('set', 1, 0, 1, 0), ('queue', 1, 8),
            ('connect', 0), ('set', 1, 1, 0, 0), ('tick', 8), ('remove', 1), ('remove', 1),
            ('connect', MAX), ('leave', 42), ('remove', 0), ('connect', 4),
        ]),
        ('order', [
            ('set', 17, 1, 0, 0), ('set', 33, 0, 1, 10), ('queue', 33, 11), ('queue', 17, 11),
            ('queue', 33, 11), ('queue', MAX, 0), ('queue', 17, 13), ('queue', 17, MAX),
            ('tick', 12), ('tick', 13), ('tick', 13), ('connect', 7), ('tick', 11),
            ('set', 17, 1, 1, 0), ('set', 17, 0, 0, MAX), ('tick', MAX), ('tick', 0),
            ('remove', MAX), ('connect', 9),
        ]),
        ('cancel', [
            ('set', 17, 0, 1, 0), ('team', 17, 0), ('queue', 17, 6), ('queue', 17, 6),
            ('queue', 2, 6), ('queue', 17, 6), ('queue', 3, 6), ('queue', 2, 6),
            ('queue', 17, 6), ('queue', 17, 9), ('queue', 17, 4), ('queue', 0, 4),
            ('tick', 5), ('remove', 17), ('set', 17, 1, 0, 0), ('tick', 6), ('tick', 9),
            ('tick', 4), ('queue', 99, 1), ('remove', 99), ('tick', 1), ('connect', 11),
        ]),
    ]
    result = []
    for i, (name, actions) in enumerate(cases):
        oracle = LifeTeam((12345 + i, 45678 + i))
        for action in actions:
            result.append(dict(case=name, **oracle.dispatch(*action)))
    return result


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(ROOT / 'fixtures/life_team_truth.jsonl', rows(), write)
