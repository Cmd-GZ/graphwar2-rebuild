#!/usr/bin/env python3
"""Execute Linux GraphwarSetupControl::on_visibility_change (0x4c4ba0) in Unicorn.

Hook the Godot binding and guard operations (`base_mut`, `upcast_ref`, `call_deferred`,
`Variant::drop`, `Guard::drop`) and verify the dispatch sequence,
receiver forwarding, method name `"force_title_update"` (18 bytes), `argc == 0`,
and teardown. setup_guard_paths.py checks the identities of the hooked entries.
"""
import hashlib
import struct

from unicorn.x86_const import (
    UC_X86_REG_RCX as CX, UC_X86_REG_RDI as DI, UC_X86_REG_RDX as DX,
    UC_X86_REG_RSI as SI, UC_X86_REG_R8 as R8, UC_X86_REG_R9 as R9,
)

from linux_oracle import LinuxOracle, REF_DIR, ROOT, SHA256, fixture_mode, jsonl, _require

ENTRY = 0x4c4ba0
BASE_MUT = 0x4b1640
UPCAST_REF = 0x4066c0
CALL_DEFERRED = 0x39fe10
VARIANT_DROP_SLOT = 0x9ba720
GUARD_DROP = 0x47fb90
OUT = ROOT / 'fixtures/setup_visibility_truth.jsonl'


class SetupVisibilityOracle(LinuxOracle):
    def __init__(self, self_words, obj_pair):
        super().__init__()
        game_so = REF_DIR / 'game/libgraphwarrust.so'
        _require(hashlib.sha256(game_so.read_bytes()).hexdigest() == SHA256)

        self.self_ptr = self.alloc(0x200)
        self.guard_words = self_words
        self.obj_pair = obj_pair
        self.variant_sentinel = (0x56415201, 0x56415202, 0x56415203)
        self.gd_slot = None
        self.variant_slot = None
        self.events = []
        self.visits = []

        self.trace(ENTRY, lambda _uc, pc: self.visits.append(pc))
        self.hook(BASE_MUT, self._base_mut)
        self.hook(UPCAST_REF, self._upcast_ref)
        self.hook(CALL_DEFERRED, self._call_deferred)
        self.hook(self.rq(VARIANT_DROP_SLOT), self._variant_drop)
        self.hook(GUARD_DROP, self._guard_drop)

    def _base_mut(self, uc):
        out = uc.reg_read(DI)
        recv = uc.reg_read(SI)
        _require(recv == self.self_ptr)
        self.gd_slot = out
        self.wr(out, struct.pack('<5Q', *self.guard_words, *self.obj_pair))
        self.events.append(['base_mut', recv == self.self_ptr, list(self.obj_pair)])

    def _upcast_ref(self, uc):
        ptr = uc.reg_read(DI)
        name = self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode()
        _require(self.gd_slot is not None and ptr == self.gd_slot + 0x18)
        _require(name == 'upcast_ref')
        pair = list(struct.unpack('<2Q', self.rd(ptr, 16)))
        _require(pair == list(self.obj_pair))
        self.events.append(['upcast_ref', name, pair])

    def _call_deferred(self, uc):
        sret = uc.reg_read(DI)
        recv = uc.reg_read(SI)
        method = self.rd(uc.reg_read(DX), uc.reg_read(CX)).decode()
        args_ptr = uc.reg_read(R8)
        argc = uc.reg_read(R9)
        _require(recv == self.gd_slot + 0x18)
        _require(method == 'force_title_update')
        _require(args_ptr == 8 and argc == 0)
        pair = list(struct.unpack('<2Q', self.rd(recv, 16)))
        _require(pair == list(self.obj_pair))
        self.variant_slot = sret
        self.wr(sret, struct.pack('<3Q', *self.variant_sentinel))
        self.events.append(['call_deferred', method, argc, pair])

    def _variant_drop(self, uc):
        ptr = uc.reg_read(DI)
        _require(ptr == self.variant_slot)
        vals = struct.unpack('<3Q', self.rd(ptr, 24))
        _require(vals == self.variant_sentinel)
        self.events.append(['variant_drop', True])

    def _guard_drop(self, uc):
        ptr = uc.reg_read(DI)
        _require(ptr == self.gd_slot)
        words = struct.unpack('<5Q', self.rd(ptr, 40))
        _require(words == (*self.guard_words, *self.obj_pair))
        self.events.append(['guard_drop', True])

    def run(self):
        self.invoke(ENTRY, self.self_ptr)
        _require(ENTRY in self.visits and self.visits.count(ENTRY) == 1)
        _require([e[0] for e in self.events] == [
            'base_mut', 'upcast_ref', 'call_deferred', 'variant_drop', 'guard_drop'
        ])
        return dict(entry=hex(ENTRY), visits=self.visits.count(ENTRY), events=self.events)


def rows():
    cases = (
        ('primary', (0x10, 0x20, 0x30), (0x1001, 0x2002)),
        ('alternate', (0xaa, 0xbb, 0xcc), (0x7777, 0x8888)),
    )
    for name, guard_words, obj_pair in cases:
        yield dict(case=name, **SetupVisibilityOracle(guard_words, obj_pair).run())


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(rows()), write)
