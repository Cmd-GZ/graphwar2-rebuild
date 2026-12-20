#!/usr/bin/env python3
"""Exercise Linux GraphwarRootNode::check_save_level and the real nested save.

Use a real client registry and module lookup. The previous root state, current
winner byte, selected key, and Godot disk and visibility interfaces are inputs.
"""
import struct

from unicorn import x86_const as x86
from unicorn.x86_const import UC_X86_REG_RAX as AX

from campaign_control_oracle import Oracle as Campaign, ADDR_SAVE_CURRENT_LEVEL, PanicTrap
from game_client_oracle import Client, DI, SI
from linux_oracle import ROOT, fixture_mode, jsonl

OUT = ROOT / 'fixtures/check_save_level_truth.jsonl'
CHECK = 0x3afcf0
HIGH = 1 << 63


class Gate(Client, Campaign):
    def __init__(self):
        super().__init__(12345, None, True, trace_queue=False)
        del self.hook_funcs[0x418170]  # use the real get_current_level inside save
        self.gsm, = [rc for _, add, _, rc in self.registry if self.types[add][2] == 0x46be70]
        self.root = self.alloc(0x1710)
        self.wr(self.root, bytes(0x1710))
        self.be = self.rc(608)
        self.invoke_sparse(0x515b30, self.be + 24, self.profile)
        assert self.rq(self.be + 0x1f8) == 0
        self.wq(self.root + 0x1668, self.be)
        self.wq(self.rc_cell, 1)
        self.wq(self.rc_cell + 8, 1)
        self.wr(self.be + 0x1f8, self.rd(self.client, 72))
        assert self.rq(self.be + 0x238) == self.modules
        self.active = self.rq(self.client)
        self.ref_count = self.rq(self.gsm)
        self.trace(0x46be70, self.lookup)
        self.trace(0x3afd78, self.loaded)
        self.trace(0x3afd95, self.outcome)
        self.trace(ADDR_SAVE_CURRENT_LEVEL, self.saving)
        self.steps = []
        self.missing = False
        self.conflict = None

    def refs(self):
        return [self.rq(k + 16) for k in (self.be, self.modules, self.gsm, self.rc_cell)]

    def lookup(self, uc, _):
        assert uc.reg_read(DI) == self.modules + 24
        assert self.refs() == [1, 1, 2 * HIGH - 1 if self.conflict == 'state' else 0,
                               2 * HIGH - 1 if self.conflict == 'campaign' else 0]
        self.steps.append('module')

    def loaded(self, uc, _):
        if self.missing:
            assert uc.reg_read(AX) == 0
            return
        assert uc.reg_read(AX) == self.gsm
        assert self.rq(self.gsm) == self.ref_count + 1

    def outcome(self, uc, _):
        assert uc.reg_read(AX) == self.gsm
        assert self.refs() == [1, 0, 0, 2 * HIGH - 1 if self.conflict == 'campaign' else 0]
        self.steps.append('winner')

    def saving(self, uc, _):
        assert (uc.reg_read(DI), uc.reg_read(SI)) == (self.ctrl, self.root + 0xb0)
        assert self.rq(self.gsm) == self.ref_count
        assert self.refs() == [0, 0, 0, 2 * HIGH - 1]
        self.steps.append('save')

    def invoke_gate(self):
        self.invoke_sparse(CHECK, self.root)

    def run(self, previous=6, winner=0, key='level_1', client=True, controller=True,
            old=None, writable=True):
        self.wr(self.root + 0x1705, bytes([previous]))
        self.wq(self.be + 0x1f8, self.active if client else 0)
        self.wq(self.root + 0x16d0, self.rc_cell if controller else 0)
        if key is None:
            self.wq(self.root + 0xb0, HIGH)
        else:
            ptr, _, _ = self._alloc_rust_string(key)
            self.wr(self.root + 0xb0, self.rd(ptr, 24))
        self.wr(self.gsm + 0x137, bytes([winner]))
        self.file_text, self.write_ok = old, writable
        self.opens, self.writes, self.closes, self.show_hide_limits, self.visibility = [], [], 0, [], []
        self.steps.clear()
        self.invoke_gate()
        assert self.rq(self.gsm) == self.ref_count and self.refs() == [0, 0, 0, 0]
        return dict(previous=previous, winner=winner, key=key, client=client, controller=controller,
                    old=old, writable=writable, steps=self.steps.copy(), opens=self.opens,
                    writes=self.writes, closes=self.closes, limits=self.show_hide_limits)

    def fail(self, where):
        # Capture the panic::Location; never return to Rust's unwinder.
        def trap(uc):
            raise PanicTrap('borrow', uc.reg_read(DI))
        self.hook(0x925320, trap)
        self.hook(0x9252f0, trap)
        if where == 'missing':
            self.modules = self.module_container()
            self.wq(self.be + 0x238, self.modules)
            self.missing = True
        else:
            self.conflict = where
            ptr = dict(backend=self.be, modules=self.modules, state=self.gsm, campaign=self.rc_cell)[where]
            self.wq(ptr + 16, 2 * HIGH - 1)
        try:
            self.run()
        except PanicTrap as error:
            p, n, line, col = struct.unpack('<QQII', self.rd(error.location, 24))
            return (self.rd(p, n).decode(), line, col)
        raise AssertionError(where)


class Setup(Gate):
    """Drive the campaign caller through the actual gate, lookup and save routine."""

    def __init__(self):
        super().__init__()
        self.frame = (self.alloc(0x20000) + 0x18000) & -16
        self.wq(self.frame + 0xa8, self.root)
        self.wr(self.root + 0x1704, b'\x01')
        self.calls = []
        self.trace(CHECK, self.enter)
        self.hook(0x5147f0, self.stop_client)
        self.hook(0x514860, self.stop_server)
        self.hook(0x3af850, self.show)
        self.trace(0x3a8a10, self.done)

    def enter(self, uc, _):
        assert uc.reg_read(DI) == self.root and self.refs() == [0] * 4
        self.calls.append('check')

    def stop_client(self, uc):
        assert uc.reg_read(DI) == self.be + 24 and self.refs() == [2 * HIGH - 1, 0, 0, 0]
        self.calls.append('stop_client')

    def stop_server(self, uc):
        assert uc.reg_read(DI) == self.be + 24 and self.refs() == [2 * HIGH - 1, 0, 0, 0]
        self.calls.append('stop_server')

    def show(self, uc):
        assert self.refs() == [0] * 4
        self.calls.append(self.rd(uc.reg_read(SI), uc.reg_read(x86.UC_X86_REG_RDX)).decode())

    def done(self, uc, _):
        assert self.rd(self.root + 0x1705, 1) == b'\x01'
        uc.reg_write(x86.UC_X86_REG_RIP, 0xdeadbeef)

    def invoke_gate(self):
        previous = self.rd(self.root + 0x1705, 1)[0]
        self.calls.clear()
        self.uc.reg_write(x86.UC_X86_REG_RBX, self.root)
        self.uc.reg_write(x86.UC_X86_REG_R15, 1)
        self.uc.reg_write(x86.UC_X86_REG_RBP, self.frame + 0x1000)
        self.invoke_sparse(0x3a6c0d, stack=self.frame)
        expected = [] if previous == 1 else ['check']
        if previous == 6:
            expected.extend(('stop_client', 'stop_server', 'Campaign'))
        assert self.calls == expected, (previous, self.calls)


def rows():
    vm = Gate()
    for prev in range(9):
        for winner in range(4):
            yield vm.run(previous=prev, winner=winner)
    for key in (None, '', 'level_0', 'level_2', 'level_20', 'level_88', 'bad', 'level_0\n'):
        for old in (None, 'level_1', 'invalid'):
            yield vm.run(key=key, old=old)
    yield vm.run(client=False)
    yield vm.run(controller=False)
    yield vm.run(writable=False)
    yield vm.run(key='level_4', old='level_2', writable=False)
    yield vm.run(key='level_1', old='level_1')
    for pos, (label, line, col) in enumerate((
        ('backend', 656, 54), ('modules', 152, 22), ('missing', 152, 49),
        ('state', 661, 47), ('campaign', 676, 42),
    )):
        path = 'src/graphwar_game_client.rs' if pos in (1, 2) else 'src/graphwar_root_node.rs'
        loc = Gate().fail(label)
        assert loc == (path, line, col), (label, loc)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    direct = list(rows())
    setup = Setup()
    for row in direct:
        fields = ('previous', 'winner', 'key', 'client', 'controller', 'old', 'writable')
        actual = setup.run(**{key: row[key] for key in fields})
        assert actual == row, (actual, row)
    print(f'Campaign Setup caller: {len(direct)} results match direct check_save_level')
    jsonl(OUT, direct, write)
