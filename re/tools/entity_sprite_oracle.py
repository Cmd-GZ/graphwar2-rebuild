#!/usr/bin/env python3
"""Run all four Linux entity getters and all four retain passes in one frame.

Use the same mocked Godot boundary as entity_layout_oracle. The fake texture
loader contains only the four names supplied in the cases. The hash lookups,
life / position queries, cache writes and retain loops run in the original ELF.
"""
import struct

from unicorn import x86_const as x86

from entity_layout_oracle import Labels, initial, DI, SI, DX
from linux_oracle import ROOT, fixture_mode, jsonl
from setup_rows_oracle import Rows

OUT = ROOT / 'fixtures/entity_sprite_truth.jsonl'
RETAIN = (0x4b548c, 0x4b5498, 0x4b54a7, 0x4b54b6)
LAYERS = ('Skin', 'Face', 'Hat')
NAMES = ('yellow', 'regular_eyes', 'soldier_helmet')
# For each layer, the process call site of the getter and the subsequent
# update_sprite (alive) or set_visible(false) (dead), then the label getter.
ALIVE = ((0x4b5069, 0x4b50a1), (0x4b50c1, 0x4b50f9), (0x4b5119, 0x4b5151))
DEAD = ((0x4b51df, 0x4b5215), (0x4b5236, 0x4b526c), (0x4b528d, 0x4b52c3))
LABELS = (0x4b516c, 0x4b52df)
# Godot instantiation, add_child and HashMap insertion in each getter.
SPRITE_CREATION = (0x4bba6d, 0x4bbb4e, 0x4bbba3, 0x4bb45d, 0x4bb53e, 0x4bb593,
                   0x4ba249, 0x4ba32d, 0x4ba382)
LABEL_CREATION = (0x4baa5f, 0x4bacee, 0x4bad42)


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
        managers = {self.types[add][0]: rc for _, add, _, rc in self.registry}
        self.watched = [managers['Graphwar' + name + 'Manager'] for name in
                        ('PlanePos', 'Life', 'Graphics', 'Soldier', 'Name', 'Color')]
        self.watched += [self.owner, self.loader, self.play]
        self.covered = set()
        for pc in (*SPRITE_CREATION, *LABEL_CREATION, *RETAIN, 0x4b9593, 0x4b988d):
            self.trace(pc, self.borrow_span)
        for pc in (0x4b503b, *LABELS, 0x4b5306, *(p for pair in ALIVE + DEAD for p in pair)):
            self.trace(pc, self.record_call)

    def borrow_span(self, uc, pc):
        label = int(pc in LABEL_CREATION)
        counts = [self.rq(rc + 16) for rc in self.watched]
        assert counts == [1 + (pc in RETAIN), 1, int(pc in SPRITE_CREATION),
                          label, label, label, 1, 1, 1], (hex(pc), counts)
        self.covered.add(pc)

    def record_call(self, uc, pc):
        if pc == 0x4b503b:  # immediately after get_alive, including None
            self.passes.append((uc.reg_read(x86.UC_X86_REG_R15D),
                                uc.reg_read(x86.UC_X86_REG_AL) != 0, []))
        else:
            self.passes[-1][2].append(pc)

    def check_order(self, dirty, children):
        for eid, alive, calls in self.passes:
            expected = []
            if dirty:
                for index, (get, apply) in enumerate(ALIVE if alive else DEAD):
                    expected.append(get)
                    if (eid, index) in children:
                        expected.append(apply)
            if dirty or not alive:
                expected.append(LABELS[0 if alive else 1])
            if not alive and (eid, 3) in children:
                expected.append(0x4b5306)  # get_death_tick only after a label hit
            assert calls == expected, (eid, alive, dirty, calls, expected)
        assert len(self.overviews) == self.visits.count(0x4b9530) + self.visits.count(0x4b9810)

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
        self.passes = []
        self.probes, self.expected = [], []
        old = {h: k for k, h in self.children().items()}
        self.process(tick, dirty)
        assert len(self.probes) == 4 and self.probes == self.expected
        for i, (op, *_) in enumerate(self.calls):
            if op == 'set':
                assert self.calls[i + 1:i + 4] == [['filter', 4], ['flip_v', 1], ['add_child']]
        visible = []
        live = self.children()
        self.check_order(dirty, live)
        assert all(self.rq(rc + 16) == 0 for rc in self.watched)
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


def first_dead_frame():
    drawer = Sprites()
    row = drawer.step(80, True, [
        *initial(), *graphics(107), ('LifeInfo', dict(entity_id=107, alive=False)),
        ('TargetInfo', dict(target_id=119)),
        ('PosInfo', dict(entity_id=119, pos_x=3., pos_y=0., radius=.5)),
        ('SkinGraphicsInfo', dict(entity_id=119, graphics_str='target')),
        ('LifeInfo', dict(entity_id=119, alive=False)),
    ])
    assert [(layer, shown) for eid, layer, _, _, shown in row['nodes']
            if eid == 107 and layer < 3] == [(0, False), (1, False), (2, False)]
    assert [(layer, shown) for eid, layer, _, _, shown in row['nodes']
            if eid == 119] == [(0, False)]
    drawer.step(81, False, [])


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    first_dead_frame()
    drawer = Sprites()
    rows = [drawer.step(*args) for args in frames()]
    assert drawer.covered == {*SPRITE_CREATION, *LABEL_CREATION, *RETAIN, 0x4b9593, 0x4b988d}
    jsonl(OUT, rows, write)
