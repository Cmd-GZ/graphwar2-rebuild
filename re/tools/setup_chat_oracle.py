#!/usr/bin/env python3
"""Execute three process_button_pressed call sites that look up GraphwarSetupControl.

Run Linux from the node lookup to just before dropping the Godot binding. The
scene and cached buttons come from the game's own ready. Compare both branches
of enable_play_chat_button with the named Android method, including a missing
button. The node lookup itself has separate traversal probes.
"""
import struct

from unicorn.x86_const import UC_X86_REG_RBX, UC_X86_REG_RAX

from linux_oracle import emu, fixture_mode, jsonl, ROOT
from module_container_oracle import AndroidOracle
from plane_state_oracle import GodotCalls
from setup_control_oracle import Setup, DI, SI


class ExitBlock(Exception):
    pass


def android(enabled, present):
    a = AndroidOracle()
    gd = GodotCalls(a)
    p = a.alloc(0x220)
    a.wr(p + 0xd8, struct.pack('<3Q', int(present), 77, 88))
    seen = []

    def upcast():
        assert gd.arg(0) == p + 0xe0 and a.rd(gd.arg(1), gd.arg(2)) == b'upcast_ref'

    def disabled():
        assert gd.arg(0) == p + 0xe0
        seen.append(('ChatButtonPlay', gd.arg(1)))

    gd.hook(None, 0x38242c, upcast)
    gd.hook(None, 0x7b8ac0, disabled)
    a.invoke(0x4ca2f4, p, enabled)
    return seen


def linux(present):
    g = Setup(() if present else ('ChatButtonPlay',))
    g.ready_setup()
    called = []
    obj = g.alloc(24)

    def lookup(uc):
        assert uc.reg_read(SI) == obj
        g.wr(uc.reg_read(DI), struct.pack('<4Q', 1, g.scene, 1, 1))

    def bind(uc):
        assert g.rq(uc.reg_read(SI)) == g.scene

    def disabled(uc):
        assert uc.reg_read(DI) == g.scene + 0xe0
        g.draw.append((g.nodes[g.rq(uc.reg_read(DI))], uc.reg_read(SI)))

    def entry(uc, pc):
        assert uc.reg_read(DI) == g.scene
        param = uc.reg_read(SI)
        if pc == 0x4c1ae0:
            assert param == g.loader + 24 and g.rq(g.loader + 16) == 1
            param = None
        called.append((pc, param))

    def done(uc):
        raise ExitBlock

    g.hook(0x3ab0a0, lookup)
    g.hook(0x409fb0, bind)
    g.hook(0x47fa50, lambda _: g.scene)
    g.hook(g.rq(0x9bb050), disabled)
    icons = g.trace_chat()
    for addr in (0x4c5e10, 0x4c1ae0):
        g.traces.setdefault(addr, []).append(entry)
    for start, end, target, enabled in (
        (0x3b2307, 0x3b237a, 0x4c5e10, 0),
        (0x3b2c2f, 0x3b2ca5, 0x4c5e10, 1),
        (0x3b2efb, 0x3b2f9c, 0x4c1ae0, None),
    ):
        g.hook(end, done)
        g.draw.clear()
        called.clear()
        icons.clear()
        g.uc.reg_write(UC_X86_REG_RBX, g.root)
        g.uc.reg_write(UC_X86_REG_RAX, obj)
        try:
            g.invoke_sparse(start, stack=emu.STACK + emu.STACK_SZ - 0x5000)
        except ExitBlock:
            pass
        else:
            raise AssertionError(hex(start))
        del g.hook_funcs[end]
        assert called == [(target, enabled)] and not g.rq(g.loader + 16)
        writes = list(g.draw)
        if enabled is not None:
            assert not icons
            assert writes == android(enabled, present)
        else:
            reset = [('get', 1, 0, 0), ('clone', 1, 0, 0), ('icon', 1, 0, None)]
            assert icons == [('clear', 1, 0, None)] + reset * (1 + present) + [('visible', 1, 0, None)]
            g.traces[target].remove(entry)
            assert writes == g.run('clear')['draw']
        yield dict(lookup=hex(start + 11), target=hex(target), present=present,
                   enabled=enabled, writes=writes)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(ROOT / 'fixtures/setup_chat.jsonl', [*linux(True), *linux(False)], write)
