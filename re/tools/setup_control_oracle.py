#!/usr/bin/env python3
"""Run Linux GraphwarSetupControl::ready, its chat/state callbacks and clear_state.

Only the Gd/scene boundary is simulated. Observe signal receivers, native button
vtable slots, backend subscriptions, and engine effects in their original order.
Messages pass through the original JSON decoder, GameClient and Backend proxies.
"""
import json
import struct

from backend_subscription_oracle import Subscriptions, DI, DX, SI, HIGH
from linux_oracle import ROOT, fixture_mode, jsonl
from plane_oracle import PlaneOracle, CX, R8

OUT = ROOT / 'fixtures/setup_control_truth.jsonl'
BUTTON = 0x95f428


class Setup(Subscriptions):
    def __init__(self, missing=()):
        super().__init__()
        self.guard = self.alloc(0x50)
        self.scene = p = self.alloc(0x220)
        self.wr(p, bytes(0x220))
        self.wr(p + 0x140, struct.pack('<3Q', 0, 8, 0))
        self.wr(p + 0x158, struct.pack('<3Q', 0, 1, 2))
        self.bound = True
        self.missing = missing
        self.nodes = {}
        self.signals = []
        self.draw = []
        # Include both standalone textures following the rank and chat tables.
        self.loader = self.rc(0x2a0)
        self.wq(self.root + 0x16a0, self.loader)
        self.textures()
        for addr in (0x4066c0, 0x406840, 0x4068f0, 0x407100, 0x4071d0,
                     0x4079b0, 0x47fb90, self.rq(0x9ba680), self.rq(0x9ba6a8),
                     self.rq(0x9ba8b8), 0x405d20):
            self.hook(addr, lambda _: 0)
        for addr, op in [
                (0x44ac60, 'to_gd'), (0x447e20, 'tree'), (0x3ab590, 'node'),
                (0x4095a0, 'root_node'), (0x44c270, 'cast'), (0x409fb0, 'plane_node'),
                (self.rq(0x9bb7c0), 'release'), (self.rq(0x9ba7e8), 'release'),
                (0x4b1640, 'plane_base'), (0x4362f0, 'callable')]:
            self.hook(addr, lambda uc, func=getattr(PlaneOracle, op): func(self, uc))
        for addr in (0x3ab490, 0x3ab190, 0x3ab790, 0x3aaea0):
            self.hook(addr, self.lookup)
        self.hook(0x3a0fb0, self.connect)
        self.hook(self.rq(0x9ba908), self.clear)
        self.hook(self.rq(0x9bc158), self.parent)
        self.hook(0x4098f0, self.button)
        self.hook(0x409490, lambda uc: uc.reg_write(DX, self.scene) or self.guard)
        self.hook(0x41ce80, self.texture)
        self.hook(0x3ec6f0, self.icon)
        self.hook(self.rq(0x9ba978), self.popup)
        # Inert Godot Callable::drop for the three signal connections.
        table = self.rq(0x9ba6b0)
        self.wr(table + 0x14f0, b'\1')
        self.wq(table + 0xb10, 0x4066c0)

    def connect(self, uc):
        node = self.rq(uc.reg_read(DI))
        name = 'self' if node == 1 else self.nodes[node]
        signal = self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode()
        self.signals.append((name, signal, self.calls.pop()))
        return 0

    def textures(self):
        # Three u8 -> Gd<Texture2D> entries. Use the image's hash function.
        p = self.loader
        self.wr(p + 0x248, struct.pack('<2Q', 12345, 67890))
        key = self.alloc(1)
        ctrl = self.alloc(16 * 24 + 32) + 16 * 24
        group = bytearray([255] * 16)
        for k in (0, 1, 2):
            self.wr(key, bytes([k]))
            h = self.invoke_sparse(0x47ea80, p + 0x248, key)
            i = h & 15
            while group[i] != 255:
                i = (i + 1) & 15
            group[i] = h >> 57
            self.wr(ctrl - 24 * (1 + i), struct.pack('<3Q', k, k + 101, 2))
        self.wr(ctrl, group * 2)
        self.wr(p + 0x228, struct.pack('<4Q', ctrl, 15, 11, 3))

    def parent(self, uc):
        self.wr(uc.reg_read(DI), struct.pack('<3Q', 1, 1, 2))

    def lookup(self, uc):
        name = self.rd(uc.reg_read(CX), uc.reg_read(R8)).decode()
        node = self.alloc(0x80)
        present = name not in self.missing
        self.nodes[node] = name
        self.wr(node + 0x38, struct.pack('<3Q', 0, 8, 0))
        data = struct.pack('<4Q', 1, node, 2, 3) if present else bytes(32)
        self.wr(uc.reg_read(DI), data[:32 if 'Button' in name else 24])

    def button(self, uc):
        node = self.rq(uc.reg_read(SI))
        assert node in self.nodes
        self.wr(uc.reg_read(DI), struct.pack('<3Q', self.guard, node, 0))

    def texture(self, uc):
        p = uc.reg_read(DI)
        uc.reg_write(DX, self.rq(p + 8))
        return self.rq(p)

    def icon(self, uc):
        self.draw.append((self.nodes[self.rq(uc.reg_read(DI))], self.rq(uc.reg_read(SI)) - 101))

    def popup(self, uc):
        self.draw.append((self.nodes[self.rq(uc.reg_read(DI))], uc.reg_read(SI)))

    def clear(self, uc):
        self.draw.append((self.nodes[self.rq(uc.reg_read(DI))], 0))

    def remote_event(self, kind, **kwargs):
        text = json.dumps({kind: kwargs}, ensure_ascii=False).encode()
        data, event = self.alloc(len(text)), self.alloc(72)
        self.wr(data, text)
        self.invoke_sparse(0x5041b0, event, data, len(text))
        assert 0 <= self.rq(event) - HIGH < 74
        self.invoke_sparse(0x3e2830, event, self.client, self.client + 64)
        self.invoke_sparse(0x3d3630, self.client + 8)

    def emit(self, variant, **args):
        text = json.dumps({variant: args}, ensure_ascii=False).encode()
        data, event = self.alloc(len(text)), self.alloc(72)
        self.wr(data, text)
        self.invoke_sparse(0x5041b0, event, data, len(text))
        assert self.rq(event) == HIGH + (30 if variant == 'GameStateInfo' else 71)
        self.invoke_sparse(0x3d3530, self.queue + 24, event)
        self.invoke_sparse(0x3d3630, self.client + 8)

    def click(self, name):
        node, = [p for p, n in self.nodes.items() if n == name]
        v = self.rq(node + 64)
        assert self.rq(node + 72) == 1 and self.rq(v + 8) == BUTTON
        self.invoke_sparse(self.rq(BUTTON + 32), self.rq(v))

    def ready_setup(self):
        self.invoke_sparse(0x4cf670, self.scene)
        targets = {
            'AxisModeButton': 0x4d1e60, 'FunctionModeButton': 0x4d2550,
            'TurnModeButton': 0x4d1d50, 'TurnTimeButton': 0x4d1ca0, 'LockButton': 0x4d1e00,
            'ChatButtonSetup': 0x4d1f10, 'ChatButtonPlay': 0x4d1f10,
        }
        buttons = []
        for p, name in self.nodes.items():
            if self.rq(p + 72):
                v = self.rq(self.rq(p + 64) + 8)
                assert self.rq(p + 72) == 1 and self.rq(v + 32) == targets[name]
                assert self.rq(v + 8) == (56 if v == BUTTON else 8)
                buttons.append(name)
        assert buttons == [name for name in targets if name not in self.missing]
        regs = sorted(self.entries())
        assert [(v, self.rq(v + 32), self.rq(v + 8)) for _, _, _, v in regs] == [
            (0x95f3a8, 0x4d2f70, 24), (0x95f3d0, 0x4d2600, 96)]
        return dict(missing=self.missing, signals=self.signals, buttons=buttons,
                    events=[name for _, name, _, _ in regs])

    def messages(self):
        for i in range(self.rq(self.scene + 0x150)):
            p = self.rq(self.scene + 0x148) + i * 56
            assert self.rq(p + 8) == HIGH  # no cached sender name
            yield self.u32(p), self.rd(self.rq(p + 40), self.rq(p + 48)).decode()

    def trace_chat(self):
        """Observe lookups and controller-side clones before the mock setter."""
        calls = []

        def observe(uc, pc):
            readers = self.rq(self.loader + 16)
            state = self.rd(self.scene + 0x1f6, 1)[0]
            if pc in (0x4d2197, 0x4d29b3, 0x4d2b63):
                # A received message releases the first guard before trying Play.
                assert readers == 0, (hex(pc), readers)
                return
            op = actions[pc]
            if op == 'get':
                assert uc.reg_read(DI) == self.loader + 0x248
                key = self.rd(uc.reg_read(SI), 1)[0]
            elif op == 'clone':
                key = self.rq(uc.reg_read(DI)) - 101
            else:
                key = None
            calls.append((op, readers, state, key))

        actions = {0x47ea80: 'get', 0x41ce80: 'clone', 0x3ec6f0: 'icon',
                   self.rq(0x9ba908): 'clear', self.rq(0x9ba978): 'visible'}
        for pc in (*actions, 0x4d2197, 0x4d29b3, 0x4d2b63):
            self.trace(pc, observe)
        return calls

    def checked_chat(self, calls, step):
        previous = self.rd(self.scene + 0x1f6, 1)[0]
        calls.clear()
        row = self.run(*step)
        # Direct invocation passes &Loader. setup_chat_oracle covers its caller.
        guard = int(step[0] != 'clear')
        expected = []
        for node, key in row['draw']:
            if node == 'ChatBox':
                expected.append(('clear', 0, previous, None))
            elif node == 'ChatPopUp':
                expected.append(('visible', 0, row['icon'], None))
            else:
                assert node in ('ChatButtonSetup', 'ChatButtonPlay')
                expected.extend([('get', guard, previous, key), ('clone', guard, previous, key),
                                 ('icon', guard, previous, None)])
        assert calls == expected and not self.rq(self.loader + 16), (step, calls, expected)
        return row

    def run(self, op, value=None):
        self.draw.clear()
        p = self.scene
        if op == 'open':
            self.start([])
            assert sorted(tag for tag, _, _ in self.proxies()) == [30, 71]
        elif op == 'stop':
            self.invoke_sparse(0x5147f0, self.backend)
        elif op == 'state':
            # Model the frame consumer clearing the dirty bit before delivery.
            self.wr(p + 0x1f4, b'\0')
            self.emit('GameStateInfo', game_state=value)
        elif op == 'chat':
            self.wr(p + 0x1f3, b'\0')
            self.emit('ChatMessage', entity_id=value[0], message=value[1])
        elif op == 'click':
            self.click(value)
        elif op == 'clear':
            self.invoke_sparse(0x4c1ae0, p, self.loader + 24)
        else:
            raise ValueError(op)
        flags = list(self.rd(p + 0x1f3, 4))
        return dict(op=op, value=value, draw=list(self.draw), messages=list(self.messages()),
                    chat=flags[0], ip=flags[1], icon=flags[3])


def rows():
    a, b = 'ChatButtonSetup', 'ChatButtonPlay'
    for missing in [(), (a,), (b,), (a, b), ('ChatPopUp',), (a, b, 'ChatPopUp', 'ChatBox')]:
        x = Setup(missing)
        row = x.ready_setup()
        steps = [('open',)]
        if not missing:
            steps += [('state', s) for s in (
                'Connecting', 'Setup', 'WaitingForFunctions', 'CalculatingResults',
                'SynchronizingResults', 'ExecutingResults', 'EndingGame', 'Disconnected')]
        steps += [('chat', (3, 'first')), ('chat', (0xffffffff, '你好\n🌙'))]
        for name in (a, b):
            if name not in missing:
                steps += [('click', name), ('chat', (9, 'while open')), ('click', name)]
        if not missing:
            steps += [('click', b), ('click', a)]
        steps += [('clear',), ('state', 'Setup'), ('stop',), ('open',),
                  ('chat', (0, '')), ('chat', (44, '[b]again[/b]')), ('clear',)]
        calls = x.trace_chat()
        row['steps'] = [x.checked_chat(calls, step) for step in steps]
        yield row


def required_lookups():
    """Fail the root lookup or exactly one get_parent call, before any unwind."""
    class Missing(Exception):
        pass

    pins = {0x4cf670: [(652, 127), (744, 88), (745, 82), (746, 88)],
            0x4d3180: [(813, 137)], 0x4c27f0: [(462, 133)],
            0x4c44b0: [(494, 133)], 0x4c4850: [(474, 133)]}
    for method, sites in pins.items():
        for index, expected in enumerate(sites):
            q = Setup()
            count = 0

            def unwrap(uc):
                pin = uc.reg_read(DI)
                assert q.rd(q.rq(pin), q.rq(pin + 8)) == b'src/graphwar_setup_control.rs'
                raise Missing(q.u32(pin + 16), q.u32(pin + 20))

            def parent(uc):
                nonlocal count
                count += 1
                if count == index:
                    q.wr(uc.reg_read(DI), bytes(24))
                else:
                    q.parent(uc)

            if index:
                q.hook(q.rq(0x9bc158), parent)
            else:
                q.hook(0x3ab590, lambda uc: q.wq(uc.reg_read(DI), 0))
            q.hook(q.rq(0x9ba870), unwrap)
            try:
                q.invoke_sparse(method, q.scene, 0)
            except Missing as exc:
                assert exc.args == expected and count == index, (hex(method), index, exc.args)
                continue
            raise AssertionError((hex(method), index, 'missing mandatory node accepted'))


def captured_buttons():
    """Callbacks keep their own handles. clear_state reads the controller anew."""
    names = ('ChatButtonSetup', 'ChatButtonPlay')
    for mask in range(4):
        missing = [name for i, name in enumerate(names) if mask & (1 << i)]
        q = Setup(missing)
        q.ready_setup()
        slots = q.scene + 0xb8
        (_, _, state, _), (_, _, chat, _) = sorted(q.entries())
        assert q.rd(chat + 72, 24) == q.rd(state, 24)
        assert q.rq(chat + 64) == q.loader
        present = []
        for i, name in enumerate(names):
            src, dst = slots + 32 * i, chat + 32 * i
            if name in missing:
                assert not q.rq(src) and not q.rq(dst)
                continue
            assert q.rd(src, 32) == q.rd(dst, 32)
            node = q.rq(src + 8)
            assert q.nodes[node] == name
            click = q.rq(q.rq(node + 64))
            assert q.rq(click) == q.loader and q.rd(click + 8, 24) == q.rd(state, 24)
            assert q.rd(click + 32, 24) == q.rd(src + 8, 24)
            present.append(name)
        q.run('open')
        q.wr(slots, bytes(64))
        assert q.run('chat', (7, 'incoming'))['draw'] == [(name, 2) for name in present]
        for i, name in enumerate(present):
            assert q.run('click', name)['draw'] == [(name, 1 - i), ('ChatPopUp', 1 - i)]
        assert q.run('clear')['draw'] == [('ChatBox', 0), ('ChatPopUp', 0)]


def rejected():
    class Rejected(Exception):
        pass

    def panic(uc):
        assert x.rd(uc.reg_read(DI), uc.reg_read(SI)) == b'explicit panic'
        raise Rejected

    for i in (0, 1):
        x = Setup()
        x.ready_setup()
        x.hook(x.rq(0x9ba608), panic)
        _, _, env, v = sorted(x.entries())[i]
        ev = x.alloc(72)
        x.wq(ev, HIGH + (71 if i == 0 else 30))
        try:
            x.invoke_sparse(x.rq(v + 32), env, ev)
        except Rejected:
            continue
        raise AssertionError('invalid variant accepted')


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    rejected()
    required_lookups()
    captured_buttons()
    print("8 mandatory lookups and 4 registered chat button combinations")
    data = list(rows())
    jsonl(OUT, data, write)
    print(sum(len(r['steps']) for r in data), 'steps, two explicit panics')
