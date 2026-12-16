#!/usr/bin/env python3
"""Run root input callbacks, backend and original client queue on Linux.

The native input and keypad registrations and the 22-module clients come from
separate emulated scenes. Rebind only the single captured backend Rc. Use the
original remote event dispatcher to construct the local and current player
lists. For bot exclusions supply only the lookup keys, never start AI workers.
"""
import itertools
import struct

from draw_util_oracle import DrawOracle
from function_button_oracle import Buttons
from game_client_oracle import DX
from linux_oracle import ROOT, fixture_mode, jsonl
from setup_request_oracle import Requests

OUT = ROOT / 'fixtures/input_delivery.jsonl'
CALLS = {0x514a10: 'button', 0x516ad0: 'update', 0x516510: 'fire', 0x463340: 'players'}


def registrations():
    scene = Buttons(set(range(1, 8)))
    out = {}
    for role, addr in (('edit', scene.editor + 0x58), ('submit', scene.editor + 0x68),
                       ('keypad', scene.keypad + 48)):
        env, vt = scene.rq(addr), scene.rq(addr + 8)
        assert scene.rq(env) == scene.backend and scene.sizes[env] == scene.rq(vt + 8) == 8
        out[role] = vt
    assert len(set(out.values())) == 3
    return out


class Delivery(Requests):
    def __init__(self, tables, seed):
        super().__init__(123, [])
        self.tables = tables
        self.boxes = {}
        self.trace_log = []
        for pc in CALLS:
            assert pc not in self.hook_funcs
            self.trace(pc, lambda uc, pc: self.trace_log.append(CALLS[pc]))
        state = self.alloc(16)
        self.wr(state, struct.pack('<QQ', seed, 78901))
        for addr in (0x3e6260, 0x47b5b0):
            self.hook(addr, lambda _: state)

        def keys(uc):
            uc.reg_write(DX, 45678)
            return seed

        self.hook(self.rq(0x9ba798), keys)

    def send(self, role, text, once=False):
        data = text.encode()
        p = self.alloc(len(data) + 1)
        self.wr(p, data + b'\0')
        before = self.wires()
        self.trace_log.clear()
        if role not in self.boxes:
            self.boxes[role] = self.alloc(8)
            self.wq(self.boxes[role], self.backend - 24)
            self.wq(self.backend - 24, self.rq(self.backend - 24) + 1)
        captured = self.rq(self.backend - 24)
        pc = self.rq(self.tables[role] + (24 if once else 32))
        assert pc not in self.hook_funcs
        self.invoke_sparse(pc, self.boxes[role], p, len(data))
        if once:
            del self.boxes[role]
        assert self.rq(self.backend - 24) == captured - int(once) and not self.rq(self.backend - 8)
        s = self.backend + 0xe0
        saved = self.rd(self.rq(s + 8), self.rq(s + 16)).decode()
        after = self.wires()
        assert after[:len(before)] == before
        return dict(role=role, text=text, once=once, cached=saved, calls=self.trace_log.copy(),
                    added=after[len(before):])

    def prepare(self, mode, players, turns):
        self.run('open')
        self.remote_event('NewConnection', connection_id=18)
        self.remote_event('TurnModeInfo', turn_mode=mode)
        for pid, connection in players:
            self.remote_event('PlayerInfo', player_id=pid, connection_id=connection)
        for pid, sid in turns:
            self.remote_event('TurnInfo', player_id=pid, soldier_id=sid)
        local = next(t[-1] for t in self.registry[-22:] if t[1] == 0x4694f0)
        current = next(t[-1] for t in self.registry[-22:] if t[1] == 0x46a030)
        self.bots = next(t[-1] for t in self.registry[-22:] if t[1] == 0x469e50)
        assert self.rq(self.bots + 72) == 0
        result = self.alloc(24)
        self.invoke_sparse(0x463340, result, current + 24)

        def ids(p):
            return [self.u32(self.rq(p + 8) + 4 * i) for i in range(self.rq(p + 16))]

        return dict(mode=mode, players=players, turns=turns, local=ids(local + 24), order=ids(result))


def cases():
    tables = registrations()
    seq, sim = 'SequentialTurns', 'SimultaneousTurns'
    players = [(7, 18), (11, 42), (22, 18)]
    turns = [(7, 107), (11, 111), (22, 122)]
    for name, mode, ps, ts in [
        ('no_turn', seq, players, []),
        ('remote', seq, players, turns[:2]),
        ('sequential', seq, players, turns),
        ('cleared', seq, players, [(7, 107), (7, 0)]),
        ('cleared_sim', sim, players, [(7, 107), (7, 0)]),
        ('high_id', seq, [(0xffffffff, 18)], [(0xffffffff, 303)]),
        ('unknown', sim, [], turns),
    ]:
        q = Delivery(tables, 2)
        start = [q.send('edit', ' cached π '), q.send('submit', 'fire'), q.send('keypad', 'start_game')]
        state = q.prepare(mode, ps, ts)
        steps = [q.send('keypad', 'fire'), q.send('edit', ' x^2 + π '), q.send('submit', 'fire'),
                 q.send('keypad', 'fire '), q.send('edit', ''), q.send('submit', 'fire', True),
                 q.send('edit', 'π\n\0x', True), q.send('keypad', 'fire', True),
                 q.send('submit', 'start_game')]
        q.run('stop')
        end = [q.send('submit', 'fire'), q.send('edit', 'after')]
        yield dict(case=name, seed=2, start=start, state=state, steps=steps, end=end)
    for game_state in ("Connecting", "Setup", "WaitingForFunctions", "CalculatingResults",
                       "SynchronizingResults", "ExecutingResults", "EndingGame", "Disconnected"):
        q = Delivery(tables, 2)
        state = q.prepare(seq, [(7, 18)], [(7, 107)])
        q.remote_event("GameStateInfo", game_state=game_state)
        state["game_state"] = game_state
        yield dict(case="forced", seed=2, state=state, start=[], end=[],
                   steps=[q.send("edit", "1+x"), q.send("submit", "fire")])
    orders = set()
    for seed in (1, 2, 3, 4, 5, 7):
        q = Delivery(tables, seed)
        state = q.prepare(sim, players, turns)
        orders.add(tuple(state['order']))
        steps = []
        for bots in ([], [7], [22], [7, 22]):
            DrawOracle.bot_keys(q, bots)
            steps.append(dict(bots=bots, callbacks=[q.send('edit', 'x'), q.send('keypad', 'fire')]))
        yield dict(case='sim', seed=seed, state=state, variants=steps)
    assert orders == set(itertools.permutations([7, 11, 22]))


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    records = list(cases())
    jsonl(OUT, records, write)
    print('all six simultaneous player orders, four bot masks per order')
