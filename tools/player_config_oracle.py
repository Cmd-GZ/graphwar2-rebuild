#!/usr/bin/env python3
"""Original player-config state/serialization oracle. Only allocator and Godot I/O seams are mocked.

Core setters, lock/unlock and save serialization execute pinned Linux machine code.
No Godot rendering, OS lookup or failure-unwinding equivalence is claimed.
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
SO = ROOT / '.reference/upstream/libgraphwarrust.so'
SHA256 = '9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187'
sys.path.insert(0, str(ROOT / '.reference/analysis-repo/analysis'))
import emu
emu.SO = str(SO)
from unicorn import UcError
from unicorn.x86_const import UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX, UC_X86_REG_RCX, UC_X86_REG_RIP

OUT = ROOT / 'fixtures/player_config_truth.jsonl'
DEFAULTS = ['yellow', 'regular_eyes', 'soldier_helmet']
METHODS = {'hat': 0x417c70, 'face': 0x417d50, 'skin': 0x417e20, 'lock': 0x4173f0, 'unlock': 0x417ba0, 'save': 0x417560}


class Oracle(emu.Emu):
    def __init__(self, opened=True):
        super().__init__()
        assert hashlib.sha256(self.data).hexdigest() == SHA256
        self.opened = opened
        self.writes = []
        self.at_save = []
        self.p = self.alloc(0xb0)
        self.wr(self.p, bytes(0xb0))
        self.hook(0x528060, lambda uc: self.alloc(uc.reg_read(UC_X86_REG_RDI)))
        self.hook(0x528070, lambda uc: None)
        self.hook(0x5280a0, lambda uc: None)
        self.hook(0x94b340, lambda uc: (_ for _ in ()).throw(RuntimeError('unexpected unwind')))
        self.hook(0x3eacf0, self.open_file)
        self.hook(0x4076e0, lambda uc: None)  # Godot RTTI check, valid fake FileAccess handle
        self.hook(0x3ea440, self.store_string)
        self.hook(0x8b4f10, lambda uc: None)  # FileAccess::close
        self.hook(0x405d20, lambda uc: None)
        self.hook(0x88d750, lambda uc: 0)     # fake handle does not own a Godot ref
        self.trace(0x417560, lambda uc, _: self.at_save.append(self.state()))

    def string(self, addr, value):
        data = value.encode('utf-8')
        ptr = self.alloc(max(1, len(data)))
        self.wr(ptr, data)
        for offset, n in enumerate((len(data), ptr, len(data))): self.wq(addr + offset * 8, n)

    def read_string(self, addr):
        return self.rd(self.rq(addr + 8), self.rq(addr + 16)).decode('utf-8')

    def open_file(self, uc):
        out, path, size, mode = (uc.reg_read(r) for r in (UC_X86_REG_RDI, UC_X86_REG_RSI, UC_X86_REG_RDX, UC_X86_REG_RCX))
        assert self.rd(path, size) == b'user://player.config' and mode == 2
        self.wq(out, int(self.opened))
        self.wq(out + 8, 0x1234)
        self.wq(out + 16, 0x5678)

    def store_string(self, uc):
        self.writes.append(self.read_string(uc.reg_read(UC_X86_REG_RSI)))

    def init(self, state):
        self.string(self.p, state['name'])
        for i, item in enumerate(state['saved'] + state['active']): self.string(self.p + 24 + i * 24, item)
        self.wr(self.p + 0xa8, state['counter'].to_bytes(4, 'little') + bytes((state['unlocked'], state['muted'])))

    def state(self):
        return dict(name=self.read_string(self.p), saved=[self.read_string(self.p + 24 + i*24) for i in range(3)],
                    active=[self.read_string(self.p + 0x60 + i*24) for i in range(3)],
                    counter=int.from_bytes(self.rd(self.p + 0xa8, 4), 'little'),
                    unlocked=bool(self.rd(self.p + 0xac, 1)[0]), muted=bool(self.rd(self.p + 0xad, 1)[0]))

    def invoke(self, name, value=''):
        args = [self.p]
        if name in ('skin', 'face', 'hat'):
            arg = self.alloc(24)
            self.string(arg, value)
            args.append(arg)
        try:
            self.call(METHODS[name], args, max_steps=1000000)
        except UcError:
            # Upstream Emu.call tries to dereference the return register even for ().
            if self.uc.reg_read(UC_X86_REG_RIP) != 0xdeadbeef: raise
        assert self.uc.reg_read(UC_X86_REG_RIP) == 0xdeadbeef, 'instruction budget exhausted'


def cases():
    initial = dict(name='CG', saved=['red', 'cat_eyes', 'crown'], active=['blue', 'regular_eyes', 'no_hat'],
                   counter=7, unlocked=True, muted=False)
    for unlocked in (False, True):
        for method in ('hat', 'face', 'skin', 'lock', 'unlock', 'save'):
            for value in (['', 'novel_帽子', 'a'*160] if method in ('hat', 'face', 'skin') else ['']):
                for opened in (False, True):
                    s = dict(initial, saved=list(initial['saved']), active=list(initial['active']), unlocked=unlocked,
                             counter=0xffffffff if not value else 7)
                    yield s, [(method,value)], opened
    for muted in (False, True):
        for name in ('', '玩家\nname: x', 'a'*180):
            s = dict(initial, name=name, muted=muted)
            yield s, [('save','')], True
    yield initial, [('lock',''),('hat','preview'),('skin','green'),('unlock',''),('face','new_face'),('save','')], True


def render():
    assert hashlib.sha256(SO.read_bytes()).hexdigest() == SHA256
    rows = []
    for initial, ops, opened in cases():
        g = Oracle(opened)
        g.init(initial)
        steps = []
        for method,value in ops:
            g.invoke(method,value)
            steps.append(dict(method=method, value=value, state=g.state(), at_save=g.at_save[:], writes=g.writes[:]))
        rows.append(dict(initial=initial, opened=opened, steps=steps))
    return ''.join(json.dumps(r, ensure_ascii=False, sort_keys=True)+'\n' for r in rows)


if __name__ == '__main__':
    ap=argparse.ArgumentParser(description=__doc__);ap.add_argument('--check',action='store_true');args=ap.parse_args()
    result=render()
    if args.check: assert OUT.read_text() == result, 'original fixture changed'
    else: OUT.write_text(result)
    print(f'original config: {len(result.splitlines())} scenarios; fixture '+('matches' if args.check else 'written'))
