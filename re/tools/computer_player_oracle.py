#!/usr/bin/env python3
"""Drive the Linux computer player callbacks through the original queue and mpsc.

The Linux ELF constructs and registers the manager, adds bots, resolves all
seven dependencies, creates the channel, takes the previous population, polls
and posts both requests. At std::thread::spawn we retain the real sender and
supply controlled Vec<FunctionResult> results (including delayed completion).
Game callbacks, channel send/receive and random name selection run in the ELF.
OS entropy and thread bookkeeping are emulated below. This tests the manager
independently of the time-limited worker search.
"""

import struct

from unicorn import UC_HOOK_MEM_WRITE
from unicorn.x86_const import (
    UC_X86_REG_RAX, UC_X86_REG_RDI, UC_X86_REG_RDX, UC_X86_REG_RIP, UC_X86_REG_RSI, UC_X86_REG_RSP,
)

from evolutionator_oracle import Evolutionator, HIGH
from linux_oracle import ROOT, fixture_mode, jsonl
from module_container_oracle import targets


class ComputerPlayer(Evolutionator):
    def __init__(self):
        super().__init__()
        self.init_event_bus()
        self.container = self.module_container()
        self.manager = self.invoke(0x47a720, self.handler, self.queue, self.container) + 24
        assert self.rq(self.manager) == self.manager - 24
        assert self.rq(self.manager + 8) == self.queue
        assert self.rq(self.manager + 16) == self.container
        self.table_addr = self.manager + 24
        self.subscriptions = []
        for entry in self.buckets(self.handler + 8, 56):
            slot, = self.buckets(entry + 8, 24)
            self.subscriptions.append((self.u32(slot), self.rq(entry), self.rq(slot + 16)))
        assert sorted(self.subscriptions) == [(1, 0, 0x959fa0), (2, 43, 0x959fc8), (3, 14, 0x959ff0)]

        offsets = {
            0x46ebe0: 48,  # GraphwarObstacleManager
            0x46c9e0: 40,  # GraphwarPlanePosManager
            0x46d6a0: 40,  # GraphwarLifeManager
            0x46ce20: 48,  # GraphwarTurnManager
            0x46e9c0: 48,  # GraphwarFunctionManager
            0x46e7a0: 48,  # GraphwarTeamManager
            0x46e140: 0,   # GraphwarModeManager
        }
        self.arcs = {}
        self.mask = bytes(range(256)) * 2343 + bytes(range(192))
        assert len(self.mask) == 600000
        for name, size, add, _, weak in targets('x86'):
            if weak not in offsets:
                continue
            rc = self.rc(size)
            if offsets[weak]:
                data = self.rc(128)
                self.arcs[name] = data
                self.wq(rc + offsets[weak], data)
                if weak == 0x46ebe0:
                    self.wr(data + 24, self.vector(len(self.mask), self.mask))
                    self.mask_ptr = self.rq(data + 32)
            else:
                self.mode = rc + 0x32
            self.add_module(self.container, add, rc)

        for addr, name in self.imports.copy().items():
            if name in ('pthread_atfork', '__cxa_thread_atexit_impl', 'pthread_detach', 'syscall'):
                del self.imports[addr]
                self.hook(addr, self.getrandom if name == 'syscall' else lambda _: 0)
        self.senders = {}
        self.hook(0x438d20, self.spawn)
        self.hook(0x43aa80, self.join)
        self.trace(0x3d3530, self.publish)
        self.trace(0x4790fe, lambda uc, _: self.row.update(random_word=uc.reg_read(UC_X86_REG_RAX)))
        for address in (0x47a6e0, 0x4785f0, 0x47a6c0, 0x479520, 0x47a700, 0x47a520):
            self.trace(address, lambda _, pc: self.callbacks.append(pc))

        for call in (0x478727, 0x4789b3, 0x4789dc):
            self.trace(call, self.print_winner)

    def print_winner(self, uc, pc):
        assert self.rq(uc.reg_read(UC_X86_REG_RDX)) == 0
        p = uc.reg_read(UC_X86_REG_RSI)
        self.prints.append((pc, p, self.individual(p)))

    def getrandom(self, uc):
        assert uc.reg_read(UC_X86_REG_RDI) == 318
        n = uc.reg_read(UC_X86_REG_RDX)
        assert n in (0, 32)
        if n:
            self.wr(uc.reg_read(UC_X86_REG_RSI), bytes(range(n)))
        return n

    def publish(self, uc, _):
        p = uc.reg_read(UC_X86_REG_RSI)
        tag = self.rq(p) - HIGH
        if tag in (59, 50, 52, 54, 34):
            self.row['posted'].append([tag, self.u32(p + 32), self.string(p + 8)])
        elif tag == 66:
            assert self.u32(p + 8) == 0
            self.row['posted'].append([tag, self.u32(p + 16), None])
        elif tag == 32:
            self.row['posted'].append([tag, self.u32(p + 8)])
        else:
            assert tag in (0, 14, 43), tag

    def string(self, p):
        n = self.rq(p + 16)
        assert n < 256
        return self.rd(self.rq(p + 8), n).decode()

    def spawn(self, uc):
        p = self.rq(uc.reg_read(UC_X86_REG_RSP) + 8)
        assert self.rq(p + 32) == len(self.mask)
        assert self.rq(p + 24) != self.mask_ptr
        assert self.rd(self.rq(p + 24), len(self.mask)) == self.mask
        for i, name in enumerate(('PlanePos', 'Life', 'Turn', 'Function', 'Team')):
            assert self.rq(p + 64 + i * 8) == self.arcs['Graphwar' + name + 'Manager']
        player, soldier, *params = struct.unpack('<6I', self.rd(p + 104, 24))
        self.row['spawn'] = dict(player=player, soldier=soldier, params=params,
                                 mode=self.rd(p + 128, 1)[0], through=bool(self.rd(p + 129, 1)[0]),
                                 population=self.population(p + 40))
        sender = self.alloc(16)
        self.wr(sender, self.rd(p, 16))
        self.senders[player] = sender
        self.wr(uc.reg_read(UC_X86_REG_RDI), struct.pack('<3Q', player, 0, 0))

    def join(self, uc):
        player = self.rq(uc.reg_read(UC_X86_REG_RDI))
        self.row.setdefault('joined', []).append(player)
        return 0

    def send(self, player, x, hits, count):
        # The runner-up deliberately has the larger score. The manager uses
        # index zero and never reorders the vector.
        result = (self.tokens([(17, x)]) + struct.pack('<ddII', 12.5, 10., hits & 0xffffffff, count)
                  + self.tokens([(0, 0.)]) + struct.pack('<ddII', 500., 3., 0, 0))
        vec = self.alloc(24)
        self.wr(vec, self.vector(2, result))
        self.invoke(0x3f27d0, self.ret, self.senders.pop(player), vec)
        self.row['delivered'] = self.rq(self.ret) == HIGH

    def individual(self, p):
        assert self.rq(p + 16) == 1
        tag, value = struct.unpack('<Qd', self.rd(self.rq(p + 8), 16))
        return [tag, value, *struct.unpack('<ddII', self.rd(p + 24, 24))]

    def population(self, p):
        n, ptr = self.rq(p + 16), self.rq(p + 8)
        assert n <= 2
        return [self.individual(ptr + i * 48) for i in range(n)]

    def bots(self):
        out = []
        for b in self.buckets(self.table_addr, 120):
            soldiers = []
            for s in self.buckets(b + 56, 88):
                soldiers.append([self.u32(s), self.individual(s + 8), self.population(s + 56),
                                 bool(self.rd(s + 80, 1)[0])])
            state = self.rq(b + 8)
            assert state in (1, 3)
            out.append([self.u32(b), struct.unpack('<4I', self.rd(b + 104, 16)),
                        state, self.u32(b + 48) if state == 1 else None, sorted(soldiers)])
        return sorted(out)

    def run(self, op, *args):
        self.row = {'do': [op, *args], 'posted': []}
        self.callbacks = []
        self.prints = []
        before = self.bots() if op == 'tick' else []
        if op == 'add':
            self.invoke(0x478fc0, self.manager, *args)
        elif op == 'send':
            self.send(*args)
        else:
            tag = {'turn': 43, 'remove': 14, 'tick': 0}[op]
            if op == 'turn':
                self.wr(self.mode, bytes([args[2]]))
            ev = self.alloc(72)
            self.wr(ev, struct.pack('<QII', HIGH + tag, args[0], args[1] if op == 'turn' else 0))
            self.invoke(0x3d3530, self.queue + 24, ev)
        self.invoke(0x3d3630, self.handler)
        assert self.rq(self.queue + 48) == 0
        assert self.callbacks == {'turn': [0x47a6c0, 0x479520], 'tick': [0x47a6e0, 0x4785f0],
                                  'remove': [0x47a700, 0x47a520]}.get(op, [])
        self.row['bots'] = self.bots()
        # Only completed jobs print. Lookup by player and soldier, since a bot
        # may have a winner for a different soldier when this one's entry is new.
        previous = {pid: (sid, dict((s[0], s[1]) for s in soldiers))
                    for pid, _, _, sid, soldiers in before}
        after = {(pid, s[0]): s[1] for pid, _, _, _, soldiers in self.row['bots'] for s in soldiers}
        for tag, pid, *_ in self.row['posted']:
            if tag != 34:
                continue
            sid, winners = previous[pid]
            sent, p, winner = self.prints.pop(0)
            assert (sent, winner) == (0x478727, after[pid, sid])
            if sid in winners:
                pc, old, prior = self.prints.pop(0)
                assert (pc, prior) == (0x4789b3, winners[sid]) and old != p
                assert self.prints.pop(0) == (0x4789dc, p, winner)
        assert not self.prints, self.prints
        return self.row


def cases():
    g = ComputerPlayer()
    yield g.run('turn', 7, 101, 0)
    for i, (level, elite, limit) in enumerate(((3, 10, 5), (4, 20, 5), (11, 30, 10),
                                              (26, 40, 15), (101, 50, 25), (251, 50, 200))):
        yield g.run('add', 7 + i, level, elite, 5, limit)
    for pid in (12, 11, 10, 9):
        yield g.run('remove', pid)
    yield g.run('turn', 99, 101, 0)
    yield g.run('turn', 7, 101, 0)
    yield g.run('turn', 7, 102, 1)
    yield g.run('turn', 8, 201, 1)
    yield g.run('tick', 1)
    yield g.run('send', 8, -2.5, 1, 1)
    yield g.run('tick', 2)
    yield g.run('send', 7, 3., 1, 0)
    yield g.run('tick', 3)
    for t, (sid, x, hits, count) in enumerate(((101, 3.0001, 1, 0), (102, 2., 1, 0),
                                               (101, 5., 0, 0), (101, 6., -1, 0),
                                               (101, 7., 1, 3), (101, 8., 2, 0),
                                               (101, 8., 0, 0), (101, 0., 1, 0)), 4):
        yield g.run('turn', 7, sid, t % 2)
        yield g.run('send', 7, x, hits, count)
        yield g.run('tick', t)
    yield g.run('remove', 101)
    yield g.run('turn', 7, 101, 0)
    yield g.run('remove', 7)
    yield g.run('send', 7, 9., 1, 0)
    yield g.run('tick', 12)
    yield g.run('turn', 7, 101, 0)
    yield g.run('add', 8, 55, 40, 5, 15)
    yield g.run('remove', 8)


class ThreadProbe(ComputerPlayer):
    """Resume the captured closure inline, with an empty but present function.

    The emulated TLS is shared with add_computer_player. Thus the name consumes
    one random u64 before the worker. Wall time is fixed throughout the search.
    """

    def spawn(self, uc):
        capture = self.rq(uc.reg_read(UC_X86_REG_RSP) + 8)
        self.closure = self.alloc(136)
        self.wr(self.closure, self.rd(capture, 136))
        super().spawn(uc)

    def clock(self, uc):
        assert uc.reg_read(UC_X86_REG_RDI) == 1  # CLOCK_MONOTONIC
        self.wr(uc.reg_read(UC_X86_REG_RSI), struct.pack('<QQ', 123, 4))
        return 0

    def prepare(self, initial=()):
        for addr, name in self.imports.copy().items():
            if name == 'clock_gettime':
                del self.imports[addr]
                self.hook(addr, self.clock)
        pos, life, turn, functions, teams = (
            self.arcs['Graphwar' + name + 'Manager']
            for name in ('PlanePos', 'Life', 'Turn', 'Function', 'Team'))
        self.table(pos + 24, [struct.pack('<I4xddd', k, x, y, .45)
                              for k, x, y in ((101, 0., 0.), (102, 1., 0.))])
        self.table(life + 24, [struct.pack('<II', k, 1) for k in (101, 102)])
        self.table(life + 72, [])
        self.wr(turn + 24, self.ids([7]) + struct.pack('<QII', 0, 1, 240))
        self.table(turn + 64, [struct.pack('<I4x', 7) + self.ids([101]) + bytes(8)])
        self.table(functions + 24, [self.state(101, initial)] if initial is not None else [])
        self.table(teams + 24, [struct.pack('<II', k, t) for k, t in ((101, 0), (102, 1))])

    def individual(self, p):
        if self.rq(p + 16) == 0:
            return [None, None, *struct.unpack('<ddII', self.rd(p + 24, 24))]
        return super().individual(p)

    def worker(self, mode, removed):
        """Run the real worker after capturing the job, optionally closing its receiver first."""
        trace, buffers, arcs = [], {}, {}
        mask = self.rq(self.closure + 24)

        def release(uc, op, addr, width, value, data):
            off, count = arcs[addr]
            assert (width, value) == (8, count - 1), (off, count, value)
            trace.append((off, uc.reg_read(UC_X86_REG_RIP)))

        for off in range(64, 104, 8):
            addr = self.rq(self.closure + off)
            arcs[addr] = off, self.rq(addr)
            self.uc.hook_add(UC_HOOK_MEM_WRITE, release, begin=addr, end=addr+7)

        result = None

        def observe(uc, pc):
            nonlocal result
            arg = uc.reg_read(UC_X86_REG_RDI)
            if pc == 0x3f27d0:
                result = arg
                src = uc.reg_read(UC_X86_REG_RDX)
                cap, vec, n = struct.unpack('<3Q', self.rd(src, 24))
                assert n == (10, 1)[mode], n
                for i in range(n):
                    count, ptr = struct.unpack('<2Q', self.rd(vec + 48*i, 16))
                    if count:
                        buffers[ptr] = (i, 16*count)
                buffers[vec] = ('population', 48*cap)
            elif pc == 0x47a43b:
                assert (self.rq(result) == HIGH) == (not removed)
            elif pc == 0x528070:
                if arg == mask:
                    trace.append('mask')
                if arg in buffers:
                    label, size = buffers.pop(arg)
                    assert (uc.reg_read(UC_X86_REG_RSI), uc.reg_read(UC_X86_REG_RDX)) == (size, 8)
                    trace.append(label)
                return
            trace.append(pc)

        for pc in (0x3f27d0, 0x47a43b, 0x47d9f0, 0x402c20, 0x43bbc0, 0x925430, 0x528070):
            self.trace(pc, observe)
        self.invoke_sparse(0x438780, self.closure)
        assert all(self.rq(a) == n-1 for a, (_, n) in arcs.items())
        expected = [(96, 0x51f527), (88, 0x51f543), (80, 0x51f55f), (72, 0x51f57b),
                    (64, 0x51f597), 0x3f27d0, 0x47a43b]
        if removed:
            expected += [*range((10, 0)[mode]), 'population']
        expected += [0x47d9f0, 'mask', 0x402c20]
        assert trace == expected, (mode, removed, trace)
        assert len(buffers) == (0 if removed else (11, 1)[mode]), buffers
        return buffers

    def probe(self, mode, removed=False):
        self.prepare()
        calls = []
        for address in (0x438780, 0x47a300, 0x51eb90, 0x51b440, 0x51d080, 0x51a750, 0x3f27d0):
            self.trace(address, lambda _, pc: calls.append(pc))
        sent = []
        self.trace(0x3f27d0, lambda uc, _: sent.append(self.rq(uc.reg_read(UC_X86_REG_RDX) + 16)))
        self.run('add', 7, 1, 10, 5, 5)
        self.run('turn', 7, 101, mode)
        if removed:
            self.run('remove', 7)
        buffers = self.worker(mode, removed)
        assert calls[:4] == [0x438780, 0x47a300, 0x51eb90, (0x51b440, 0x51d080)[mode]]
        assert calls[4:-1] == [0x51a750] * (53, 11)[mode] and calls[-1] == 0x3f27d0
        assert sent == [(10, 1)[mode]]
        if removed:
            print(f"ELF 0x438780 mode={mode} closed receiver, worker released result")
            return
        result = self.run('tick', 1)
        assert result['joined'] == [7]
        assert result['posted'] == [[34, 7, ('0.00', '')[mode]], [32, 7]]
        assert result['bots'][0][4][0][1] == (
            [17, 0., -1.09, 1., 0, 0], [None, None, -1., 1., 0, 0])[mode]
        self.run('remove', 7)
        assert not buffers, buffers
        print(f"ELF 0x438780 mode={mode} scores={len(calls)-5} sent={sent[0]} {result['posted']}")


if __name__ == '__main__':
    if not __debug__:
        raise SystemExit("Run without -O to enable the worker and channel assertions.")
    write = fixture_mode(__doc__)
    for mode in (0, 1):
        for removed in (False, True):
            ThreadProbe().probe(mode, removed)
    jsonl(ROOT / 'fixtures/computer_player_truth.jsonl', list(cases()), write)
