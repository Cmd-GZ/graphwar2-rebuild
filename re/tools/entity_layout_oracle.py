#!/usr/bin/env python3
"""Observe the original EntityDrawer::process and sprite/label updates.

The four Godot child getters return inert handles, distinguished by id and
layer. The client, life state, tick, layout and visibility decisions are
made in the supplied Linux ELF. Record low f32 words at the engine boundary.
"""
import struct
from entity_ring_oracle import Ring, DI, SI, DX, X0, initial
from linux_oracle import ROOT, fixture_mode, jsonl
from plane_oracle import f32


class Layout(Ring):
    def __init__(self):
        super().__init__()
        self.loader = self.rc(0x100)
        self.play = self.rc(0x300)
        self.wq(self.root + 0x16a0, self.loader)
        self.wq(self.root + 0x16c8, self.play)
        self.events, self.redraw = [], 0
        self.visibility = {}
        self.dimensions = (712.25, 427.75, 60., 18.)
        self.overviews = []
        from unicorn.x86_const import UC_X86_REG_EAX
        for pc in (0x4b9598, 0x4b9892):
            self.trace(pc, lambda uc, _: self.overviews.append(uc.reg_read(UC_X86_REG_EAX)))
        for off in (0x48, 0x78, 0xa8, 0xd8):
            self.wr(self.scene + off, self.rd(0x953228, 32))
        for addr in (0x405bc0, 0x4079b0, 0x407580):
            self.hook(addr, lambda _: 0)
        for layer, pc in enumerate((0x4bb6b0, 0x4bb0a0, 0x4b9e70, 0x4ba4a0)):
            self.hook(pc, lambda uc, k=layer: self.child(uc, k))
        for slot, method in (
                (0x9ba978, self.visible), (0x9baa20, self.is_visible),
                (0x9bc068, self.texture), (0x9bc070, lambda _: 128),
                (0x9bb000, lambda uc: self.size(uc, 0)), (0x9bc080, lambda uc: self.size(uc, 2)),
                (0x9bc088, self.modulate), (0x9baa60, self.redraw_call),
                (0x9bb238, lambda uc: self.coords(uc, 'scale')),
                (0x9bb230, lambda uc: self.coords(uc, 'sprite')),
                (0x9bc090, lambda uc: self.coords(uc, 'label')),
                (0x9bc078, lambda uc: self.event(uc, 'flip', uc.reg_read(SI) & 1)),
                (0x9bafe8, lambda uc: uc.reg_write(DX, 0) or 0)):
            self.hook(self.rq(slot), method)
        for pc in (0x4b9810, 0x4b9530):
            self.trace(pc, lambda uc, addr: self.visits.append(addr))

    def child(self, uc, layer):
        assert uc.reg_read(SI) == self.scene
        sid = uc.reg_read(DX) & 0xffffffff
        self.wr(uc.reg_read(DI), struct.pack('<3Q', 1, 4 * sid + layer, 1))

    def texture(self, uc):
        self.wr(uc.reg_read(DI), struct.pack('<3Q', 1, 0, 0))

    def size(self, uc, i):
        for k in (0, 1):
            uc.reg_write(X0+k, f32(self.dimensions[i+k]))

    def coords(self, uc, what):
        self.event(uc, what, *(uc.reg_read(X0+k) & 0xffffffff for k in (0, 1)))

    def modulate(self, uc):
        self.event(uc, 'modulate', *struct.unpack('<4I', self.rd(uc.reg_read(SI), 16)))

    def event(self, uc, label, *values):
        handle = self.rq(uc.reg_read(DI))
        self.events.append([*divmod(handle, 4), label, *values])

    def visible(self, uc):
        value = uc.reg_read(SI) & 1
        self.visibility[self.rq(uc.reg_read(DI))] = value
        self.event(uc, 'visible', value)

    def is_visible(self, uc):
        return self.visibility.get(self.rq(uc.reg_read(DI)), 1)

    def redraw_call(self, uc):
        self.redraw += 1

    def process(self, tick, dirty, names=True):
        self.events.clear()
        self.visits.clear()
        self.overviews.clear()
        self.redraw = 0
        self.wr(self.tick + 64, struct.pack('<I', tick))
        self.wr(self.play + 0xa1, bytes([names]))
        self.wr(self.scene + 0x108, bytes([dirty]))
        self.invoke(0x4b4b60, self.scene, xmm=[1./60.], max_steps=2000000)
        assert self.rd(self.scene + 0x108, 1) == b'\0' and self.redraw == 1
        return dict(tick=tick, dirty=dirty, names=names, events=list(self.events),
                    labels=self.visits.count(0x4b9810), sprites=self.visits.count(0x4b9530))

class Labels(Layout):
    """Keep the actual label getter, name/owner/color maps and retain call."""
    def __init__(self):
        super().__init__()
        self.hook_funcs.pop(0x4ba4a0)
        self.handle = 1000
        self.out_label = self.alloc(24)
        self.calls = []
        self.hook(0x4b1b60, self.load)
        self.hook(0x40cad0, self.instantiate)
        self.hook(0x44ac60, self.pair)
        for addr in (0x406df0, 0x45baa0, 0x405d20, self.rq(0x9ba8b8)):
            self.hook(addr, lambda uc: 0)
        for slot, name in [
                (0x9bad70, 'queue_free'), (0x9baff8, 'push_color'),
                (0x9bb008, 'push_font_size'), (0x9bb010, 'push_outline_size'),
                (0x9bb018, 'push_outline_color'), (0x9bb020, 'pop'), (0x9bb260, 'add_child')]:
            self.hook(self.rq(slot), lambda uc, op=name: self.method(uc, op))
        self.hook(0x3eb2f0, self.append_text)

    def pair(self, uc):
        uc.reg_write(DX, 123)
        return self.handle

    def load(self, uc):
        self.calls.append(['load', self.rd(uc.reg_read(DI), uc.reg_read(SI)).decode()])
        return self.pair(uc)

    def instantiate(self, uc):
        self.handle += 1
        self.calls.append(['instantiate', self.handle])
        return self.pair(uc)

    def method(self, uc, name):
        args = []
        if name in ('push_color', 'push_outline_color'):
            args = struct.unpack('<4I', self.rd(uc.reg_read(SI), 16))
        elif name in ('push_font_size', 'push_outline_size'):
            args = [uc.reg_read(SI) & 0xffffffff]
        elif name == 'queue_free':
            args = [self.rq(uc.reg_read(DI))]
        self.calls.append([name, *args])

    def append_text(self, uc):
        _, ptr, n = struct.unpack('<3Q', self.rd(uc.reg_read(SI), 24))
        self.calls.append(['append_text', self.rd(ptr, n).decode()])

    def getter(self, entity_id, dirty, width):
        self.calls.clear()
        self.dimensions = (width, *self.dimensions[1:])
        self.wr(self.scene + 0x108, bytes([dirty]))
        self.invoke(0x4ba4a0, self.out_label, self.scene, entity_id, self.modules)
        present, obj, _ = struct.unpack('<3Q', self.rd(self.out_label, 24))
        return dict(id=entity_id, dirty=dirty, width=width, handle=obj if present else None,
                    calls=list(self.calls), count=self.rq(self.scene + 0xf0))


def label_rows():
    r = Labels()
    for width, entity, dirty, events in [
            (712.25, 107, True, list(initial())),
            (712.25, 107, True, [('NameInfo', dict(entity_id=107, name='child'))]),
            (712.25, 107, True, [('NameInfo', dict(entity_id=7, name='甲[1]'))]),
            (975., 107, False, [('NameInfo', dict(entity_id=7, name='乙'))]),
            (975., 107, True, []),
            (999.75, 111, True, [('NameInfo', dict(entity_id=11, name=''))]),
            (1000., 111, True, []),
            (1000., 119, True, [('TargetInfo', dict(target_id=119)),
                                ('NameInfo', dict(entity_id=119, name='T'))]),
            (1000., 111, False, [('LifeInfo', dict(entity_id=111, alive=False))])]:
        if events:
            r.feed(events)
        yield dict(events=[{name: data} for name, data in events], **r.getter(entity, dirty, width))
    for sid in (None, 107, 111):
        events = [] if sid is None else [('EntityRemoved', dict(entity_id=sid))]
        if events:
            r.feed(events)
        r.calls.clear()
        r.process(250, False)
        yield dict(events=[{name: data} for name, data in events], process=250,
                   calls=list(r.calls), count=r.rq(r.scene + 0xf0))


def frames():
    yield 80, True, True, list(initial())
    yield 81, False, True, []
    yield 84, True, False, []
    yield 90, True, False, [('LifeInfo', dict(entity_id=107, alive=False))]
    for tick in (91, 120, 149, 150, 155):
        yield tick, False, False, []
    yield 156, True, True, [('LifeInfo', dict(entity_id=107, alive=True))]
    yield 160, True, True, [
        ('PosInfo', dict(entity_id=107, pos_x=-24.875, pos_y=14.625, radius=.5)),
        ('PosInfo', dict(entity_id=111, pos_x=24.875, pos_y=-14.625, radius=.5))]
    yield 170, True, True, [('LifeInfo', dict(entity_id=111, alive=False))]
    yield 173, True, True, []
    yield 179, False, True, []
    yield 200, False, True, []
    yield 230, False, True, []
    yield 231, True, True, [('LifeInfo', dict(entity_id=111, alive=True))]


def rows():
    r = Layout()
    overview = 0
    for tick, dirty, names, events in frames():
        r.wr(r.tick + 64, struct.pack('<I', tick))
        if events:
            r.feed(events)
        out = r.process(tick, dirty, names)
        if r.overviews:
            overview = r.overviews[0]
            assert all(v == overview for v in r.overviews)
        yield dict(input=[{name: data} for name, data in events],
                   size=r.dimensions, overview=overview, **out)



def process_boundaries():
    """Measure the three root accesses, early exits and redraw in the Linux process."""
    from itertools import product
    from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

    case = Layout()
    assert [case.rq(s) for s in (0x9bac98, 0x9baa60)] == [0x3c2530, 0x8ab760]
    root, redraw = 0x4095a0, 0x8ab760
    counters = dict(backend=case.owner, loader=case.loader, play=case.play, modules=case.modules)
    for _, add, _, rc in case.registry:
        name = case.types[add][0]
        if name in ('GraphwarPlanePosManager', 'GraphwarLifeManager', 'GraphwarTickHandler'):
            counters[name.removeprefix('Graphwar').removesuffix('Manager').removesuffix('Handler')] = rc
    visits = []

    def observe(uc, pc, *unused):
        active = {k: case.rq(rc + 16) for k, rc in counters.items() if case.rq(rc + 16)}
        visits.append(('root' if pc == root else 'redraw', active))

    def mark(uc, op, addr, size, value, key):
        visits.append((key, None if key == 'names' else value))

    for pc in (root, redraw):
        case.uc.hook_add(UC_HOOK_CODE, observe, begin=pc, end=pc)
    for k, rc in counters.items():
        case.uc.hook_add(UC_HOOK_MEM_WRITE, mark, k, begin=rc + 16, end=rc + 16)
    case.uc.hook_add(UC_HOOK_MEM_READ, mark, 'names', begin=case.play + 0xa1, end=case.play + 0xa1)
    for client, panel, dirty in product((False, True), repeat=3):
        case.wq(case.owner + 0x1f8, case.rq(case.client) if client else 0)
        case.wq(case.root + 0x16c8, case.play if panel else 0)
        case.wr(case.scene + 0x108, bytes([dirty]))
        visits.clear()
        case.invoke(0x4b4b60, case.scene, xmm=[1./60.], max_steps=2000000)
        active = {'backend': 1}
        expected = [('root', {}), ('backend', 1), ('root', active), ('root', active)]
        if client and panel:
            expected.extend([('loader', 1), ('play', 1), ('names', None)])
            for key, n in (('PlanePos', 1), ('Life', 1), ('Tick', 0), ('PlanePos', 2)):
                expected += [('modules', 1), ('modules', 0)]
                if n:
                    expected.append((key, n))
            expected += [('PlanePos', 1), ('Life', 0), ('PlanePos', 0), ('play', 0),
                         ('loader', 0), ('redraw', active)]
        expected.append(('backend', 0))
        assert visits == expected, (client, panel, dirty, visits)
        assert all(case.rq(rc + 16) == 0 for rc in counters.values())
        assert case.rd(case.scene + 0x108, 1) == bytes([dirty and not (client and panel)])


def texture_boundaries():
    """After a successful getter, update_sprite requires a texture and uses its width as is."""
    class NoTexture(Exception):
        pass

    layout = Layout()
    layout.feed(list(initial()))

    def missing(uc):
        loc = uc.reg_read(DI)
        assert layout.rd(layout.rq(loc), layout.rq(loc + 8)) == b'src/entity_drawer.rs'
        raise NoTexture(layout.u32(loc + 16), layout.u32(loc + 20))

    layout.hook(layout.rq(0x9ba870), missing)
    layout.hook(layout.rq(0x9bc068), lambda uc: layout.wr(uc.reg_read(DI), bytes(24)))
    try:
        layout.process(80, True)
    except NoTexture as e:
        assert e.args == (192, 50)
    else:
        raise AssertionError('missing texture did not raise at the original unwrap')

    layout = Layout()
    layout.feed(list(initial()))
    layout.hook(layout.rq(0x9bc070), lambda _: 0)
    events = layout.process(80, True)['events']
    assert [e[3:] for e in events if e[2] == 'scale'] == [[0x7f800000, 0xff800000]] * 6


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    process_boundaries()
    texture_boundaries()
    jsonl(ROOT / 'fixtures/entity_layout_truth.jsonl', list(rows()), write)
    jsonl(ROOT / 'fixtures/entity_label_truth.jsonl', list(label_rows()), write)
