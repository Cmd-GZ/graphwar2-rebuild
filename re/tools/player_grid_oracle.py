#!/usr/bin/env python3
"""Run the Linux player shop, its button closures and config setters on a synthetic scene.

The ELF does the texture lookups, scene traversal (including failed casts), row
packing, subscriber registration, WeakCaller dispatch and preview refresh. Hooks
stand in for Godot objects and the file save boundary. No assets are loaded.

.reference/venv/bin/python tools/player_grid_oracle.py --check
"""
from collections import defaultdict
import struct

from unicorn.x86_const import UC_X86_REG_RCX as RCX

from graphwar_nodes_oracle import Oracle, RootPanic, RDI, RSI, RDX
from linux_oracle import ROOT, fixture_mode, jsonl

OUT = ROOT / 'fixtures/player_grid_truth.jsonl'
LOAD, INSERT, REFRESH, PAINT = 0x4f57d0, 0x4f7bb0, 0x4f8050, 0x4f8330
VBOXES = ('SkinsVbox', 'FacesVbox', 'HatsVbox')
BLOCKS = ('SkinBlock', 'PendingBlock')
BUTTON = 'GraphwarButton'
BACKGROUND = 'SkinBackgroundButton'
SCENE = b'res://shop_button_entry.tscn'
TABLES = ((0x9606b0, 15), (0x960538, 15), (0x960930, 27))


class Grid(Oracle):
    def __init__(self):
        super().__init__()
        self.entries, self.visits, self.casts = [], [], []
        self.painted, self.added, self.visible, self.saves = [], [], [], []
        self.no_root = False
        self.tree = {1: [24, 25, 26, 21, 22, 23]}
        self.names = defaultdict(lambda: 'row', enumerate((*VBOXES, 'GraphwarRootNode', *BLOCKS), 21))
        self.classes_by_node = dict.fromkeys((21, 22, 23), 'VBoxContainer')
        self.classes_by_node.update({24: 'GraphwarRootNode', 25: 'Control', 26: 'Control'})
        self.next_id = 30
        self.scenes, self.raw_buttons = 0, 0
        self.hide_button = None
        self.nodes, self.text, self.texture, self.flags = {}, [], {}, defaultdict(list)

        self.ctrl = self.rc(32) + 24
        self.config = self.rc(176) + 24
        self.loader = self.rc(608) + 24
        self.root, self.guard = self.alloc(0x1800), self.alloc(32)
        self.wq(self.root + 0x16a0, self.loader - 24)
        self.wr(self.ctrl, struct.pack('<4Q', self.config - 24, self.ctrl - 24, 6, 1006))
        self.wr(self.config, bytes(176))
        self.wr(self.loader, bytes(608))
        self.wr(self.guard, bytes(32))
        for op in (0x405c70, 0x4066c0, 0x406b00, 0x406df0, 0x4071d0):
            self.hook(op, self.check_node)
        for op in (0x447e20, 0x4477f0):
            self.hook(op, self.cast_node)
        for addr, handler in {
                0x405d20: lambda _: 0,
                0x41ce80: self.copy_gd, 0x44a600: self.new_button, 0x449d80: self.cast_button,
                0x4de050: self.load_scene, 0x40ca50: self.instantiate, 0x420a40: self.new_row,
                0x4098f0: self.borrow_button, 0x4095a0: self.borrow_root, 0x3ec6f0: self.icon,
                0x417560: self.save}.items():
            self.hook(addr, handler)
        for slot, action in {
                0x9ba688: lambda _: 0, 0x9bb310: lambda u: self.wq(u.reg_read(RDI), 1 << 63),
                0x9bb318: lambda _: None, 0x9ba8b8: lambda _: 0, 0x9ba9b0: self.input_text,
                0x9ba7e8: self.release, 0x9bb7c0: self.release, 0x9bb260: self.add_child,
                0x9ba978: self.set_visible}.items():
            self.hook(self.rq(slot), action)
        for slot in (0x9bc338, 0x9bc340, 0x9bc348):
            self.hook(self.rq(slot), lambda u, s=slot: self.flag(u, s))
        drop = self.alloc(8)
        self.wq(self.rq(0x9ba6b0) + 0x11e0, drop)
        self.hook(drop, lambda _: None)
        for pc in (LOAD, INSERT, REFRESH, PAINT, 0x3aafa0, 0x3ad570, 0x47daa0, 0x3d10e0,
                   0x4f7940, 0x4f7870, 0x4f77a0, 0x417e20, 0x417d50, 0x417c70):
            assert pc not in self.hook_funcs

    def string(self, value):
        raw = value.encode()
        ptr = self.alloc(len(raw))
        self.wr(ptr, raw)
        return ptr, len(raw)

    def set_config(self, saved):
        for i, text in enumerate(('name', saved, 'regular_eyes', 'soldier_helmet',
                                  'red', 'regular_eyes', 'soldier_helmet')):
            p, n = self.string(text)
            self.wr(self.config + 24 * i, struct.pack('<3Q', n, p, n))

    def keys(self, start):
        return [self.rd(self.rq(p + 8), self.rq(p + 16)).decode()
                for p in range(self.config + start, self.config + start + 72, 24)]

    def textures(self, skip=None):
        # hashbrown 32 buckets, 16 mirrored control bytes. Use the ELF's
        # RandomState hash with synthetic zero keys, never a mocked get().
        for group, (addr, length) in enumerate(TABLES):
            base = self.loader + 0x150 + 48 * group
            ctrl = self.alloc(40 * 32 + 48) + 40 * 32
            self.wr(ctrl, b'\xff' * 48)
            count = 0
            for j in range(length):
                key, n = struct.unpack('<2Q', self.rd(addr + j * 16, 16))
                text = self.rd(key, n).decode()
                if text == skip:
                    continue
                h = self.invoke(0x47daa0, base + 32, key, n)
                i = h & 31
                while self.rd(ctrl + i, 1) != b'\xff':
                    i = (i + 1) & 31
                self.wr(ctrl + i, bytes([h >> 57]))
                if i < 16:
                    self.wr(ctrl + i + 32, bytes([h >> 57]))
                ident = 200 + 40 * group + j
                self.texture[ident] = text
                self.wr(ctrl - (1 + i) * 40, struct.pack('<5Q', n, key, n, ident, 1000 + ident))
                count += 1
            self.wr(base, struct.pack('<4Q', ctrl, 31, 28 - count, count))

    def count(self, uc):
        self.parent = self.rq(uc.reg_read(RDI))
        return len(self.tree.get(self.parent, ()))

    def element(self, uc):
        return self.tree[self.parent][uc.reg_read(RSI)]

    def is_class(self, uc):
        obj = self.rq(uc.reg_read(RDI))
        if obj == 1:
            return super().is_class(uc)
        name, = [n for n, (idx, _, _) in self.classes.items() if idx == uc.reg_read(RSI)]
        return int(self.classes_by_node.get(obj) == name)

    def unwrap_failed(self, uc):
        loc = uc.reg_read(RDI)
        assert self.rd(self.rq(loc), self.rq(loc + 8)) == b'src/graphwar_player_screen_control.rs'
        raise RootPanic(self.u32(loc + 16), self.u32(loc + 20))

    def run_entry(self, pc, *args):
        try:
            self.invoke_sparse(pc, *args)
        except RootPanic as exc:
            return list(exc.args)

    def copy_gd(self, uc):
        ptr = uc.reg_read(RDI)
        uc.reg_write(RDX, self.rq(ptr + 8))
        return self.rq(ptr)

    def cast_node(self, uc):
        self.wr(uc.reg_read(RDI), struct.pack('<3Q', 0, uc.reg_read(RSI), uc.reg_read(RDX)))

    def cast_button(self, uc):
        self.wr(uc.reg_read(RDI), bytes(8) + self.rd(uc.reg_read(RSI), 16))

    def new_row(self, uc):
        self.next_id += 1
        uc.reg_write(RDX, self.next_id + 1000)
        return self.next_id

    def new_button(self, uc):
        self.raw_buttons += 1
        n = self.new_row(uc)
        self.classes_by_node[n] = BUTTON
        self.wr(uc.reg_read(RDI), struct.pack('<2Q', n, n + 1000))
        return uc.reg_read(RDI)

    def load_scene(self, uc):
        assert self.rd(uc.reg_read(RDI), uc.reg_read(RSI)) == SCENE
        self.scenes += 1
        uc.reg_write(RDX, 1094)
        return 94

    def instantiate(self, uc):
        n = self.new_row(uc)
        self.tree[n] = [n + 360, n + 460]
        self.names[n + 360], self.names[n + 460] = BACKGROUND, 'Button'
        self.classes_by_node[n + 360] = BUTTON
        if self.scenes != self.hide_button:
            self.classes_by_node[n + 460] = BUTTON
        return n

    def add_child(self, uc):
        assert uc.reg_read(RDX) == uc.reg_read(RCX) == 0
        parent, entry = self.rq(uc.reg_read(RDI)), self.rq(uc.reg_read(RSI) + 8)
        self.added.append([parent, entry])
        self.tree.setdefault(parent, []).append(entry)

    def borrow_button(self, uc):
        n = self.rq(uc.reg_read(RSI))
        assert self.classes_by_node[n] == BUTTON
        if n not in self.nodes:
            self.nodes[n] = b = self.alloc(144)
            self.wr(b, bytes(144))
            self.wr(b + 56, struct.pack('<3Q', 0, 8, 0))
        dst = uc.reg_read(RDI)
        self.wr(dst, struct.pack('<3Q', self.guard, self.nodes[n], 0))
        return dst

    def borrow_root(self, uc):
        uc.reg_write(RDX, self.root)
        return self.guard

    def release(self, uc):
        self.wq(uc.reg_read(RDI), 3)

    def input_text(self, uc):
        self.text.append(self.rd(uc.reg_read(RDI), uc.reg_read(RSI)).decode())
        return len(self.text)

    def flag(self, uc, slot):
        self.flags[self.rq(uc.reg_read(RDI))].append((slot, uc.reg_read(RSI)))

    def icon(self, uc):
        self.painted.append([self.rq(uc.reg_read(RDI)), self.texture[self.rq(uc.reg_read(RSI))]])

    def set_visible(self, uc):
        self.visible.append([self.names[self.rq(uc.reg_read(RDI))], bool(uc.reg_read(RSI))])

    def save(self, uc):
        assert uc.reg_read(RDI) == self.config
        self.saves.append(self.keys(24))

    def subscriber(self, button):
        b = self.nodes[button]
        assert self.rq(b + 72) == 1
        closure, vtable = struct.unpack('<2Q', self.rd(self.rq(b + 64), 16))
        assert self.rq(vtable + 8) == 8 and self.rq(closure) == self.ctrl - 24
        return self.rq(vtable + 32), closure

    def load_grid(self, missing=None, saved='yellow'):
        self.textures(missing)
        self.set_config(saved)
        if missing in VBOXES:
            self.tree[1].remove(21 + VBOXES.index(missing))
        if missing in ('face_button', 'hat_button'):
            self.hide_button = 1 if missing == 'face_button' else 16
        panic = self.run_entry(LOAD, self.ctrl, self.loader)
        groups, funcs, row_sizes = [], [], []
        for j in range(3):
            rows = self.tree.get(21 + j, [])
            row_sizes.append([len(self.tree[r]) for r in rows])
            buttons = [e + (460 if j else 0) for r in rows for e in self.tree[r]]
            groups.append([self.text[self.rq(self.nodes[b] + 136) - 1] for b in buttons])
            funcs.append(sorted({hex(self.subscriber(b)[0]) for b in buttons}))
        assert self.text == sum(groups, [])
        assert list(self.nodes) == [b for b, _ in self.painted[:len(self.nodes)]]
        assert self.text == [t for _, t in self.painted[:len(self.nodes)]]
        assert all(self.flags[b] == [(0x9bc338, 1), (0x9bc340, 1), (0x9bc348, 1)]
                   for b in self.nodes)
        bg = self.painted[len(self.nodes):]
        if bg:
            assert [b for b, _ in bg] == [e + 360 for box in (22, 23) for r in self.tree[box]
                                            for e in self.tree[r]]
            assert len({t for _, t in bg}) == 1
        row = dict(case='load', missing=missing, saved=saved, panic=panic, rows=row_sizes,
                   raw=self.raw_buttons, scenes=self.scenes, backgrounds=len(bg),
                   texture=bg[0][1] if bg else None)
        if not panic and saved == 'yellow':
            row.update(items=groups, subscribers=funcs)
        return row

    def click(self, name, unlocked, dead=False):
        # Change only the config bit to isolate the setters from the purchase flow.
        self.wr(self.config + 172, bytes([unlocked]))
        if dead:
            self.wq(self.ctrl - 24, 0)
        b, = [b for b, p in self.nodes.items() if self.text[self.rq(p + 136) - 1] == name]
        self.painted.clear()
        self.saves.clear()
        pc, closure = self.subscriber(b)
        self.invoke_sparse(pc, closure, *self.string(name))
        assert all(t == name for _, t in self.painted)
        return dict(case='click', name=name, unlocked=unlocked, dead=dead, saved=self.keys(24),
                    active=self.keys(96), counter=self.u32(self.config + 168),
                    saves=self.saves.copy(), backgrounds=len(self.painted))

    def nested(self, missing=None, skin='yellow', empty=False):
        # 4 matches itself, 7 has the right name but wrong type, 9 and
        # 10 both match. 11 has a different name. 12 and 25 are nested.
        self.tree = {1: [21, 22], 21: [2, 3], 22: [23], 23: [24], 24: [25],
                     2: [4, 5], 3: [6], 4: [7, 8], 5: [9, 10], 6: [11], 7: [12]}
        self.names = dict.fromkeys(range(1, 26), BACKGROUND)
        self.names.update({8: 'wrong', 11: 'wrong', 21: VBOXES[1], 22: VBOXES[2], 23: 'row'})
        self.classes_by_node = dict.fromkeys((4, 8, 9, 10, 11, 12, 25), BUTTON)
        self.classes_by_node.update({21: 'VBoxContainer', 22: 'VBoxContainer'})
        if missing:
            self.tree[1].remove(20 + VBOXES.index(missing))
        if not empty:
            self.textures()
        panic = self.run_entry(REFRESH, self.ctrl, *self.string(skin), self.loader)
        return dict(case='nested', missing=missing, skin=skin, empty=empty, panic=panic,
                    painted=self.painted)

    def packing(self):
        self.tree = {1: [2, 3], 2: [88, 89], 3: []}
        self.next_id = 3
        for i in range(91, 98):
            self.invoke(INSERT, 1, 1001, i, 1000 + i)
        return dict(case='packing', added=self.added, rows=[self.tree[r] for r in self.tree[1]])

    def blocks(self, missing):
        if missing:
            self.tree[1].remove(25 + BLOCKS.index(missing))
        panic = []
        for pc in (0x4f8850, 0x4f8990, 0x4f8ad0):
            panic.append(self.run_entry(pc, self.ctrl))
        return dict(case='blocks', missing=missing, panic=panic, visible=self.visible)


def cases():
    yield Grid().packing()
    for missing in (None, *VBOXES[1:]):
        yield Grid().nested(missing)
    yield Grid().nested(skin='unknown')
    yield Grid().nested(empty=True)
    for missing in (None, *BLOCKS):
        yield Grid().blocks(missing)
    for missing in (*VBOXES, 'pink', 'blue_eyes', 'mohawk', 'face_button', 'hat_button'):
        yield Grid().load_grid(missing)
    yield Grid().load_grid(saved='unknown')
    grid = Grid()
    yield grid.load_grid()
    for name in ('blue', 'eye_patch', 'crown'):
        yield grid.click(name, False)
    for name in ('pink', 'aviator_glare', 'no_hat'):
        yield grid.click(name, True)
    yield grid.click('blue', True, dead=True)

    # Use a fresh controller so the original mixed preview/save sequence
    # remains independently replayable. The same registered slots are reused.
    grid = Grid()
    groups = grid.load_grid()['items']
    for unlocked, dead in ((False, False), (True, False), (True, True)):
        for items in groups:
            for name in items:
                row = grid.click(name, unlocked, dead)
                row['case'] = 'click_all'
                yield row


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(cases()), write)
