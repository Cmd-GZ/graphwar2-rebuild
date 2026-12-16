#!/usr/bin/env python3
"""Linux GameSetup frames, from incoming events through leader and chat writes.

Execute ready before starting a real client, keeping its subscription proxies,
then process from the Godot virtual wrapper through return. Substitute the
instance borrow, Rows' Godot/row stubs, two buttons and an absent IP label.
The controlled setup begins with an invalidated leader
cache and has no team rows. No actual sockets or game service are used.
"""
import struct

from linux_oracle import ROOT, fixture_mode, jsonl
from play_text_oracle import Panel, x86
from setup_control_oracle import DI, SI, DX, HIGH
from setup_rows_oracle import Rows

OUT = ROOT / "fixtures/setup_messages_truth.jsonl"


class ChatBox(Panel):
    def __init__(self, runner):
        super().__init__(runner)
        self.label = runner.scene + 0x118
        assert runner.nodes[runner.rq(self.label)] == "ChatBox"
        self.ops = []

    def record(self, uc, name):
        if name == 'size':
            # This particular size is read from the setup control itself.
            assert self.runner.rq(uc.reg_read(DI)) == 1
            uc.reg_write(x86.UC_X86_REG_XMM0, self.width)
            self.ops.append(['size'])
        else:
            super().record(uc, name)


class Messages(Rows):
    def __init__(self):
        super().__init__(['GameIpLabel'], ready=True)
        self.wr(self.scene + 0x1f5, b'\2')
        self.chat = ChatBox(self)
        self.visible = True
        self.hook_funcs[self.rq(0x9bc168)] = lambda _: int(self.visible)
        self.hook(self.rq(0x9baa20), lambda _: 0)
        self.hook(0x3ab290, self.lookup)
        self.hook(0x3ab890, self.lookup)
        self.hook(0x4477f0, self.hook_funcs[0x447e20])
        self.hook(0x3af430, self.buttons)
        self.hook(0x407630, lambda _: 0)
        self.hook(self.rq(0x9bb050), self.set_disabled)
        self.hook(self.rq(0x9bc170), self.set_editable)
        self.hook(0x3ed260, self.title)
        self.trace(0x4d44a2, self.leader)
        self.trace(0x4d4d35, self.leader)
        self.trace(0x4d521a, self.sender)
        self.trace(0x4c2d4f, self.owner)
        registry = {self.types[add][0]: rc for _, add, _, rc in self.registry}
        self.players = registry['GraphwarPlayerManager']
        self.local = registry['GraphwarLocalPlayerManager']
        self.names = registry['GraphwarNameManager']
        self.colors = registry['GraphwarColorManager']
        assert self.rq(0x9bb7b8) == 0x4d3180
        # The wrapper takes a pointer to the instance handle. The acquisition
        # hook uses the scene address as the opaque handle and returns a guard.
        self.instance = self.alloc(8)
        self.wq(self.instance, self.scene)
        self.process_guard = self.alloc(32)
        self.frame_args = self.alloc(16)
        self.wr(self.frame_args, struct.pack('<Qd', self.frame_args + 8, 1 / 60))
        self.wq(self.process_guard + 24, 7)
        self.hook(0x4b11d0, self.acquire_setup)
        self.trace(0x4d3180, self.enter_process)
        self.trace(0x424d19, self.leave_process)

    def acquire_setup(self, uc):
        assert uc.reg_read(SI) == self.scene
        self.dispatch.append('borrow')
        self.wr(uc.reg_read(DI), struct.pack('<3Q', self.process_guard, self.scene, 7))

    def enter_process(self, uc, _):
        assert uc.reg_read(DI) == self.scene
        assert uc.reg_read(x86.UC_X86_REG_XMM0) == self.rq(self.frame_args + 8)
        self.dispatch.append('process')

    def leave_process(self, uc, _):
        assert uc.reg_read(SI) == self.process_guard + 16
        self.dispatch.append('release')

    def done(self, uc, pc):
        # Rows stops here. Run both leader queries and the entire chat pass.
        assert uc.reg_read(DI) == self.client

    def buttons(self, uc):
        ptr = self.alloc(32)
        self.wr(ptr, struct.pack('<4Q', 43, 44, 45, 46))
        self.wr(uc.reg_read(DI), struct.pack('<3Q', 2, ptr, 2))

    def set_disabled(self, uc):
        assert self.rq(uc.reg_read(DI)) == 43 + 2 * len(self.disabled)
        self.disabled.append(bool(uc.reg_read(SI)))

    def set_editable(self, uc):
        assert self.nodes[self.rq(uc.reg_read(DI))] == 'RoomNameLineEdit'
        self.editable.append(bool(uc.reg_read(SI)))

    def title(self, uc):
        assert self.nodes[self.rq(uc.reg_read(DI))] == 'RoomNameLineEdit'
        self.titles.append(self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode())

    def ids(self, ptr):
        return [self.u32(self.rq(ptr) + 4*i) for i in range(self.rq(ptr+8))]

    def leader(self, uc, _):
        self.leaders.append(bool(uc.reg_read(x86.UC_X86_REG_RAX) & 255))

    def owner(self, uc, _):
        assert self.rq(self.players + 16) == self.rq(self.local + 16) == 1
        self.owners.append(self.ids(uc.reg_read(x86.UC_X86_REG_RSP) + 0x20))

    def sender(self, uc, _):
        assert self.rq(self.colors + 16) == self.rq(self.players + 16) == 1
        self.senders.append(self.ids(uc.reg_read(x86.UC_X86_REG_RSP) + 0xc8))

    def cache(self):
        for i in range(self.rq(self.scene + 0x150)):
            p = self.rq(self.scene + 0x148) + i * 56
            yield None if self.rq(p+8) == HIGH else self.rd(self.rq(p+16), self.rq(p+24)).decode()

    def frame(self, name, *events, visible=True, width=1280):
        self.visible = visible
        self.chat.width = struct.unpack('<I', struct.pack('<f', width))[0]
        self.leaders, self.disabled, self.editable, self.titles = [], [], [], []
        self.senders, self.owners = [], []
        for event in events:
            (kind, fields), = event.items()
            self.remote_event(kind, **fields)
        self.draw.clear()
        self.chat.ops.clear()
        self.writes, self.changes = [], []
        refs = [self.players, self.local, self.names, self.colors, self.backend - 24, self.loader]
        before = [(self.rq(r), self.rq(r+16)) for r in refs]
        dirty = self.rd(self.scene + 0x1f3, 1) == b'\1'
        self.dispatch = []
        self.invoke_sparse(0x4cf2c0, self.instance, self.frame_args, 0)
        assert self.dispatch == ['borrow', 'process', 'release']
        assert before == [(self.rq(r), self.rq(r+16)) for r in refs]
        assert not self.writes and not self.changes
        assert self.rd(self.scene + 0x1f3, 1) == b'\0'
        assert self.draw == ([('ChatBox', 0)] if dirty else [])
        assert self.chat.ops[:1] == ([['size']] if dirty else [])
        assert self.editable == self.leaders[:1] and self.leaders == self.editable * 2
        assert len(self.leaders) == 2 * visible
        if self.disabled:
            assert self.disabled == [not self.leaders[0]] * 2
        pairs = [struct.unpack('<2I', self.rd(q, 8)) for q in self.buckets(self.players + 48, 8)]
        if visible and pairs:
            assert self.owners == [self.owners[0]] * 2 and self.owners[0]
        else:
            assert not self.owners
        return dict(name=name, events=events, visible=visible, width=width, pairs=pairs,
                    local=self.ids(self.local+32), owners=self.owners[:1], leader=self.leaders[:1],
                    disabled=self.disabled[:1], titles=self.titles, senders=self.senders,
                    cache=list(self.cache()), dirty=dirty, ops=self.chat.ops[1:])


def frames():
    g = Messages()
    def player(p, c=32):
        return {'PlayerInfo': dict(player_id=p, connection_id=c)}
    def name(p, s):
        return {'NameInfo': dict(entity_id=p, name=s)}
    def color(p, r, b=7):
        return {'ColorInfo': dict(entity_id=p, color=dict(r=r, g=123, b=b))}
    def chat(s, c=32):
        return {'ChatMessage': dict(entity_id=c, message=s)}
    def remove(p):
        return {'EntityRemoved': dict(entity_id=p)}

    yield g.frame('empty')
    yield g.frame('before-ack', player(71), {'NewConnection': dict(connection_id=32)})
    row = g.frame('first-vs-min', player(7), name(7, '七'), color(7, 254), chat('hello'))
    assert row['owners'] == [[71, 7]] and row['local'] == [7] and row['leader'] == [False]
    yield row
    yield g.frame('both-local', player(71), name(71, 'later'), color(71, 0, 255))
    yield g.frame('new-name', name(7, '改名'), color(7, 87))
    yield g.frame('cached-name', chat('新消息'), chat('a\nb'), width=1249.75)
    yield g.frame('new-smallest', remove(7), chat('last one'), visible=False)
    yield g.frame('no-sender', remove(71), chat('unknown'))
    yield g.frame('missing-name', player(90, 1), color(90, 44), chat('wait', 1))
    yield g.frame('name-only', name(90, '小蓝'))
    yield g.frame('unrelated', chat('unrelated', 91), width=0)
    yield g.frame('missing-color', player(91, 91), name(91, ''), chat('no color', 91))
    yield g.frame('color-only', color(91, 31, 129))
    yield g.frame('empty-name-cached', name(91, '补名'), chat('after', 91), width=999)
    yield g.frame('new-player', player(1), name(1, 'first'), color(1, 16), chat('back'))
    yield g.frame('lower-id', player(0), chat('zero'))
    yield g.frame('hidden', name(0, '零'), color(0, 20), chat('hidden'), visible=False)
    yield g.frame('focus', remove(90))
    yield g.frame('unsigned', player(0xffffffff, 0xffffffff), color(0xffffffff, 255),
                  name(0xffffffff, 'upper'), chat('max', 0xffffffff))
    yield g.frame('last', remove(1), remove(0), remove(91), remove(0xffffffff), chat('gone'))
    yield g.frame('clean')


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(frames()), write)
