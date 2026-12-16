#!/usr/bin/env python3
"""Run all four Linux entity getters and all four retain passes in one frame.

Use the same mocked Godot boundary as entity_layout_oracle. The fake texture
loader contains only the four names supplied in the cases. The hash lookups,
life / position queries, cache writes and retain loops run in the original ELF.
"""
import struct

from entity_layout_oracle import Labels, initial, DI, SI, DX
from linux_oracle import ROOT, fixture_mode, jsonl
from setup_rows_oracle import Rows

OUT = ROOT / 'fixtures/entity_sprite_truth.jsonl'
RETAIN = (0x4b548c, 0x4b5498, 0x4b54a7, 0x4b54b6)
LAYERS = ('Skin', 'Face', 'Hat')
NAMES = ('yellow', 'regular_eyes', 'soldier_helmet')


class Sprites(Labels):
    def __init__(self):
        super().__init__()
        self.loader = self.rc(0x200)
        self.wq(self.root + 0x16a0, self.loader)
        self.tnames, self.texture_names, self.born = {}, {}, {}
        for i, name in enumerate(NAMES):
            Rows.texture_table(self, 0x150 + i * 0x30, [name, 'target'] if i == 0 else [name])
        for a in (0x4bb6b0, 0x4bb0a0, 0x4b9e70):
            self.hook_funcs.pop(a)
        self.hook(0x41ce80, self.clone_texture)
        self.hook(0x420940, self.instantiate)
        self.hook(0x3ed540, self.set_texture)
        self.hook(0x45b880, lambda uc: 0)
        for slot, name in [(0x9bc0b8, 'filter'), (0x9bc0c0, 'flip_v')]:
            self.hook(self.rq(slot), lambda uc, n=name: self.calls.append([n, uc.reg_read(SI) & 255]))
        for pc in (*RETAIN, 0x444468, 0x444658):
            self.trace(pc, self.visit)

    def clone_texture(self, uc):
        tex = self.rq(uc.reg_read(DI))
        uc.reg_write(DX, 2)
        return tex

    def set_texture(self, uc):
        handle = self.rq(uc.reg_read(DI))
        assert handle not in self.texture_names
        self.texture_names[handle] = self.tnames[self.rq(uc.reg_read(SI))]
        self.calls.append(['set', handle])

    def nodes(self, index):
        table = self.scene + 0x48 + 0x30 * index
        return {self.u32(p): self.rq(p + 8) for p in self.buckets(table, 24)}

    def visit(self, uc, pc):
        if pc in RETAIN:
            index = len(self.probes)
            assert pc == RETAIN[index] and uc.reg_read(DI) == self.scene + 0x48 + 0x30 * index
            self.probes.append([])
            self.expected.append(list(self.nodes(index)))
        else:
            assert pc == (0x444468 if len(self.probes) == 4 else 0x444658)
            self.probes[-1].append(uc.reg_read(DX) & 0xffffffff)

    def children(self):
        return {(eid, i): h for i in range(4) for eid, h in self.nodes(i).items()}

    def step(self, tick, dirty, events):
        self.wr(self.tick + 64, struct.pack('<I', tick))
        if events:
            self.feed(events)
        self.calls.clear()
        self.probes, self.expected = [], []
        old = {h: k for k, h in self.children().items()}
        self.process(tick, dirty)
        assert len(self.probes) == 4 and self.probes == self.expected
        for i, (op, *_) in enumerate(self.calls):
            if op == 'set':
                assert self.calls[i + 1:i + 4] == [['filter', 4], ['flip_v', 1], ['add_child']]
        visible = []
        live = self.children()
        freed = [old[c[1]] for c in self.calls if c[0] == 'queue_free']
        assert sorted(freed) == sorted(k for h, k in old.items() if h not in live.values())
        for (eid, layer), h in sorted(live.items()):
            born = self.born.setdefault(h, tick)
            visible.append([eid, layer, born, self.texture_names.get(h), bool(self.visibility.get(h, 1))])
        return dict(tick=tick, dirty=dirty, input=[{k: d} for k, d in events], nodes=visible, freed=freed)


def graphics(eid):
    return [(k + 'GraphicsInfo', dict(entity_id=eid, graphics_str=v)) for k, v in zip(LAYERS, NAMES)]


def frames():
    pos = lambda i: ('PosInfo', dict(entity_id=i, pos_x=3., pos_y=0., radius=.5))
    skin = lambda i, name: ('SkinGraphicsInfo', dict(entity_id=i, graphics_str=name))
    remove = lambda i: ('EntityRemoved', dict(entity_id=i))
    yield 80, True, [*initial(), *graphics(7), ('NameInfo', dict(entity_id=7, name='P'))]
    yield 81, True, [skin(107, 'unknown'), *graphics(107)[1:]]
    yield 82, True, [skin(107, 'yellow')]
    yield 83, True, [skin(107, 'target')]
    yield 84, True, [pos(421), skin(421, 'target')]
    yield 85, True, [('TargetInfo', dict(target_id=119)), pos(119), skin(119, 'target')]
    yield 86, True, [('LifeInfo', dict(entity_id=107, alive=False))]
    yield 87, False, []
    yield 146, False, []
    yield 147, True, [('LifeInfo', dict(entity_id=107, alive=True))]
    yield 148, False, [remove(107)]  # retain is independent of the dirty bit
    yield 149, True, [pos(107), skin(107, 'target')]
    yield 150, True, [remove(421)]
    yield 151, True, [remove(119)]
    yield 152, False, [remove(107), remove(111)]


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    drawer = Sprites()
    jsonl(OUT, [drawer.step(*args) for args in frames()], write)
