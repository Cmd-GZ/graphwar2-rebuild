#!/usr/bin/env python3
"""Observe both button managers and the LineEdit commands in the pinned Linux ELF.

Start inside GraphwarRootNode::ready at channel creation. Run the real send,
both constructors, GraphwarButton::pressed/process and channel receive. The
Godot object/borrow APIs, class membership and client send are simulated. Text
edits are deliberately left to Godot (see function_button_live.py).
"""
import re
import struct

from unicorn.x86_const import (
    UC_X86_REG_R12, UC_X86_REG_RIP,
    UC_X86_REG_RBX, UC_X86_REG_RCX, UC_X86_REG_RSP,
)

from graphwar_nodes_oracle import Oracle as Nodes, RDI, RSI, RDX
from linux_oracle import ROOT, fixture_mode, jsonl

OUT = ROOT / 'fixtures/function_button_truth.jsonl'
METHODS = {
    0x4f3210: 'move_caret_left', 0x4f3910: 'move_caret_right',
    0x4f2010: 'move_caret_end', 0x4f31a0: 'move_caret_home',
    0x4f44c0: 'delete_token_at_caret', 0x4f4a60: 'delete_token_after_caret',
    0x4f53d0: 'clear', 0x4f4320: 'insert_text_at_caret',
}


class Buttons(Nodes):
    def __init__(self, compatible):
        super().__init__()
        self.visits, self.casts, self.entries = [], [], []
        self.compatible = compatible
        self.names = {i: 'PlayScreen' if i == 2 else 'other' for i in range(1, 8)}
        self.button = {}
        self.guard = self.alloc(32)
        self.wq(self.guard + 24, 42)
        self.root = self.alloc(0x1700)
        self.backend = self.rc(0x1e8)
        self.wq(self.root + 0x90, 3)
        self.input = struct.pack('<3Q', 990, 1990, 0)
        self.wq(self.root, 1)
        self.wr(self.root + 8, self.input)
        self.wq(self.root + 0x1668, self.backend)
        self.hook(0x4098f0, self.bind_button)
        self.hook(0x407400, lambda _: None)  # input clone check
        self.hook(self.rq(0x9ba7e8), lambda uc: self.wq(uc.reg_read(RDI), 3))
        self.trace(0x3a3584, self.ready_frame)
        self.hook(0x3a3aab, lambda _: None)  # stop just after storing both Rcs
        self.paths = [[], []]
        owners = [set(), set()]

        def find(uc, index):
            payload = uc.reg_read(RDI)
            owners[index].add(payload - 24)
            assert self.rq(payload - 8) == (1 << 64) - 1  # exclusive borrow
            assert self.rq(payload + 32) == (0x951360, 0x9513b8)[index]
            self.paths[index].append(uc.reg_read(RSI))

        for index, pc in enumerate((0x3aaca0, 0x3f00b0)):
            self.trace(pc, lambda uc, _, i=index: find(uc, i))
        self.invoke(0x3a3584)
        self.channel = self.rq(self.root + 0x98)
        self.general = self.rq(self.root + 0x16b8)
        self.keypad = self.rq(self.root + 0x16c0)
        assert owners == [{self.general}, {self.keypad}]
        assert self.general != self.keypad
        assert self.rq(self.general + 56) == 0x951360
        assert self.rq(self.keypad + 56) == 0x9513b8
        assert self.rq(self.rq(self.keypad + 48)) == self.backend
        assert self.rd(self.keypad + 64, 24) == self.input
        self.install_sinks()
        self.trace(0x3a3249, self.ready_frame)
        self.hook(0x3a3450, lambda _: None)
        self.invoke(0x3a3249)
        assert self.rq(self.editor + 0x60) == 0x9512f8 and self.rq(self.editor + 0x70) == 0x951320
        assert self.rq(0x9512f8 + 32) == 0x3a54e0 and self.rq(0x951320 + 32) == 0x3a55e0
        self.hook(self.rq(0x9ba888), lambda uc: self.record_string('update', uc))
        self.trace(0x4f231f, self.after_input_callback)
        assert self.rq(0x9bc330) == 0x8913e0 and self.rd(0x29dae6, 10) == b'grab_focus'
        self.hook(0x8913e0, lambda uc: self.ops.append(['grab_focus', uc.reg_read(RSI) & 0xff]))

    def ready_frame(self, uc, _):
        uc.reg_write(UC_X86_REG_R12, self.root)
        sp = uc.reg_read(UC_X86_REG_RSP)
        self.wr(sp + 0x90, self.input)
        self.wr(sp + 0x48, struct.pack('<3Q', 1, 1001, self.root))

    def bind_button(self, uc):
        p = uc.reg_read(RSI)
        node = self.rq(p)
        assert self.rq(p + 8) == node + 1000
        if node not in self.button:
            self.button[node] = self.alloc(0x98)
            self.wq(self.button[node] + 64, 8)  # empty Vec<Box<dyn FnMut(&str)>>
        self.wr(uc.reg_read(RDI), struct.pack('<3Q', self.guard, self.button[node], 42))

    def subscribers(self, node):
        b = self.button[node]
        for i in range(self.rq(b + 72)):
            entry = self.rq(b + 64) + 16 * i
            box, vt = self.rq(entry), self.rq(entry + 8)
            assert self.sizes[box] == 8
            manager = self.rq(box)
            assert manager in (self.general, self.keypad)
            yield manager, box, self.rq(vt + 32)

    def buttons(self, m):
        assert self.rq(m + 8) == 1 and self.rq(m + 16) == 0
        nodes = [self.rq(self.rq(m + 32) + 24 * i) for i in range(self.rq(m + 40))]
        assert self.rq(m) == len(nodes) + 1
        return nodes

    def setup_row(self):
        ids = [self.buttons(m) for m in (self.general, self.keypad)]
        for node in self.button:
            pairs = [(m, pc) for m, _, pc in self.subscribers(node)]
            assert pairs == [(self.general, 0x3aae60)] + (
                [(self.keypad, 0x3f06b0)] if node in ids[1] else [])
        return dict(compatible=sorted(self.compatible), paths=self.paths, buttons=ids,
                    allocations=[self.sizes[self.general], self.sizes[self.keypad]],
                    strong=[self.rq(self.general), self.rq(self.keypad)])

    def install_sinks(self):
        target = self.editor = self.alloc(0x140)

        def bind_input(uc):
            assert self.rd(uc.reg_read(RSI), 24) == self.input
            self.wr(uc.reg_read(RDI), struct.pack('<3Q', self.guard, target, 42))

        self.hook(0x409b30, bind_input)
        self.trace(0x3f3890, lambda uc, pc: self.channel_send(uc))
        assert self.rq(0x9ba890) == 0x514a10
        self.trace(0x514a10, self.backend_button)

        self.wq(self.backend + 24 + 0x1e0, self.rc(8))
        self.hook(self.rq(0x9bc450), lambda uc: self.record_string('fire', uc))
        for pc in METHODS:
            self.trace(pc, lambda _, addr: self.ops.append([METHODS[addr]]))
        # Engine object checks, variant conversion/drop, array/string cleanup.
        for pc in (0x44b1c0, 0x406840, 0x4ddb40, 0x47fb90,
                   self.rq(0x9ba680), self.rq(0x9baaa8), self.rq(0x9ba720)):
            self.hook(pc, lambda _: 0)
        destroy = self.alloc(8)
        self.wq(self.rq(0x9ba6b0) + 0x11e0, destroy)
        self.hook(destroy, lambda _: 0)
        self.hook(self.rq(0x9bc328), lambda _: self.caret)
        self.hook(self.rq(0x9bc318), lambda uc: self.ops.append(['column', uc.reg_read(RSI) & 0xffffffff]))
        self.hook(self.rq(0x9ba8e8), self.formatted)
        self.hook(self.rq(0x9bc240), lambda _: int(not self.command))
        self.trace(0x3a6d21, lambda uc, _: uc.reg_write(UC_X86_REG_RBX, self.root))
        self.hook(0x3a6a23, lambda _: 0)  # empty receiver exits the drain loop
        self.hook(0x3ecf80, lambda uc: self.record_string('insert', uc))
        self.hook(0x39fe10, lambda uc: self.record_string('defer', uc, RDX, UC_X86_REG_RCX))

    def record_string(self, kind, uc, p=RSI, length=RDX):
        self.ops.append([kind, self.rd(uc.reg_read(p), uc.reg_read(length)).decode()])

    def channel_send(self, uc):
        assert self.rq(uc.reg_read(RSI) + 8) == self.channel
        data = uc.reg_read(RDX)
        self.ops.append(['channel', self.rd(self.rq(data + 8), self.rq(data + 16)).decode()])

    def backend_button(self, uc, _):
        assert uc.reg_read(RDI) == self.backend + 24
        assert self.rq(self.backend + 16) == 2**64 - 1
        self.record_string('backend', uc)

    def formatted(self, uc):
        source = uc.reg_read(RDI)
        text = self.command if source in (self.active + 0x88, self.active + 0x90) else self.text
        return self.text_out(self.rq(uc.reg_read(RSI)), text)

    def text_out(self, dest, text):
        data = text.encode()
        p = self.alloc(len(data))
        self.wr(p, data or b'\0')
        self.wr(dest, struct.pack('<3Q', len(data), p, len(data)))
        return 0

    def press(self, node, command, text, caret, long_press=False):
        self.ops, self.text, self.caret = [], text, caret
        self.active, self.command = self.button[node], command
        self.text_out(self.backend + 24 + 0xe0, text)
        if long_press:
            self.wq(self.active + 0x68, 0)
            self.invoke(0x4e42a0, self.active)
            count = len(self.ops)
            self.invoke(0x4e42a0, self.active)
            assert len(self.ops) == count
        else:
            self.invoke(0x4ef560, self.active)
        assert self.rq(self.general + 16) == self.rq(self.keypad + 16) == self.rq(self.backend + 16) == 0
        self.invoke(0x3faf60, self.out, self.root + 0x90)
        assert self.rq(self.out) != 1 << 63
        assert self.rd(self.rq(self.out + 8), self.rq(self.out + 16)).decode() == command
        return self.ops

    def after_input_callback(self, uc, _):
        # Stop before the offset label and font size update.
        uc.reg_write(UC_X86_REG_RIP, 0xdeadbeef)
        raise StopIteration

    def refresh(self, text):
        self.text = text
        self.invoke(0x4f2200, self.editor)
        value = self.backend + 24 + 0xe0
        assert self.rd(self.rq(value + 8), self.rq(value + 16)) == text.encode()

    def submit_trace(self):
        self.ops = []
        self.refresh(' x + π ')
        self.invoke(0x4f4250, self.editor, 0xbed)
        return self.ops

    def fire_trace(self):
        self.ops, self.command = [], 'fire'
        self.active = self.button[7]
        self.refresh(' x + 1 ')
        self.wq(self.active + 0x68, 0)
        self.invoke(0x4e42a0, self.active)
        self.invoke(0x4e42a0, self.active)
        self.ops.append(['drain'])
        self.refresh('sin(x)')
        self.invoke(0x3a6d21)
        return self.ops

def rows():
    for compatible in ({1, 2}, {1, 2, 3, 5, 6, 7}, set(range(1, 8))):
        g = Buttons(compatible)
        yield g.setup_row()
    # Separate checks for the nested edit operations. In particular, the two
    # token branches share the deferred delete_chars_at_caret implementation.
    edits = set()
    for pc in (*METHODS, 0x4f4410, 0x4f4250):
        g.trace(pc, lambda _, addr: edits.add(addr))
    scene = (ROOT / 'recovered-src/play_screen.tscn').read_text()
    keys = re.findall(r'^(?:long_press_)?input_text = "(.*)"$', scene, flags=re.M)
    assert len(set(keys)) == 48
    keys += ['', 'exit_play', '⏮', '⏭︎', 'πx', 'fire ', 'c', 'toggle_view_functionx',
             'xoggle_view_functions', 'save_screenshoT', 'sin', "y'", 'start_game']
    for node in (2, 4, 7):
        text = 'πsqrt(sin(x)'
        yield dict(node=node, text=text, caret=6, cases={k: g.press(node, k, text, 6, long_press=k == 'fire') for k in keys})

    yield dict(long_press=g.fire_trace(), submit=g.submit_trace())
    functions = ['abs(', 'cos(', 'exp(', 'ln(', 'sin(', 'sqrt(', 'tan(']
    texts = {'', 'π', 'πsin', '𝑥sqrt(', 'π𝑥ln(π', 'y′', 'sinx', 'π(sin', 'asin(', 'sqrt()'}
    for fn in functions:
        texts.update(fn[i:j] for i in range(len(fn)) for j in range(i + 1, len(fn) + 1))
    positions = {(text, i) for text in texts for i in range(len(text) + 1)}
    positions.update((a + b, len(a)) for a in functions for b in functions)
    for text, col in sorted(positions):
        yield dict(node=7, text=text, caret=col, cases={k: g.press(7, k, text, col) for k in '←→⌫⌦'})


    assert edits == set(METHODS) | {0x4f4410, 0x4f4250}, edits


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    records = list(rows())
    jsonl(OUT, records, write)
    print('installed callback sequences:', sum(len(row.get('cases', {})) for row in records))
