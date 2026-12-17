#!/usr/bin/env python3
"""Execute Linux GraphwarPlayerScreenControl::new (0x4f8770) and unlock (0x4f8990).

Runs the real Linux 0x4f8770 constructor and its inner 0x4f8990 unlock call in
Unicorn, verifying the 0x38-byte RcBox<RefCell<GraphwarPlayerScreenControl>>
allocation (`strong=1, weak=2, borrow=0` on return, `borrow=-1` during unlock),
field placement `(config, weak_self, node)`, and `SkinBlock`/`PendingBlock`
visibility hiding.
"""
import hashlib
import struct

from unicorn.x86_const import (
    UC_X86_REG_RCX as CX, UC_X86_REG_RDI as DI, UC_X86_REG_RDX as DX,
    UC_X86_REG_RSI as SI, UC_X86_REG_R8 as R8,
)

from linux_oracle import LinuxOracle, REPO_ROOT, ROOT, SHA256, fixture_mode, jsonl

ENTRY = 0x4f8770
UNLOCK = 0x4f8990
CLONE_CHECK = 0x4068f0
GET_NODE_BY_NAME = 0x3ab190
UPCAST_REF = 0x4066c0
SET_VISIBLE_SLOT = 0x9ba978
ALLOC_SLOT = 0x9ba630
NO_ALLOC_SHIM_SLOT = 0x9ba628
OUT = ROOT / 'fixtures/player_screen_new_truth.jsonl'


class PlayerScreenNewOracle(LinuxOracle):
    def __init__(self, node_pair):
        super().__init__()
        game_so = REPO_ROOT / '.reference/game/libgraphwarrust.so'
        assert hashlib.sha256(game_so.read_bytes()).hexdigest() == SHA256

        self.node_pair = node_pair
        self.config_rc = self.rc(176)
        self.alloc_calls = []
        self.clones = 0
        self.lookups = []
        self.visible_calls = []
        self.unlock_borrow_state = None
        self.visits = []
        self._node_handles = {}
        self._next_handle = 0x7000

        self.trace(ENTRY, lambda _uc, pc: self.visits.append(pc))
        self.trace(UNLOCK, self._on_unlock)
        self.hook(self.rq(NO_ALLOC_SHIM_SLOT), lambda _uc: None)
        self.hook(self.rq(ALLOC_SLOT), self._rust_alloc)
        self.hook(CLONE_CHECK, self._clone_check)
        self.hook(GET_NODE_BY_NAME, self._get_node_by_name)
        self.hook(UPCAST_REF, self._upcast_ref)
        self.hook(self.rq(SET_VISIBLE_SLOT), self._set_visible)

    def _rust_alloc(self, uc):
        size = uc.reg_read(DI)
        align = uc.reg_read(SI)
        ptr = self.alloc(size)
        self.wr(ptr, b'\xaa' * size)
        self.alloc_calls.append([size, align, ptr])
        return ptr

    def _on_unlock(self, uc, pc):
        self.visits.append(pc)
        ctrl_ptr = uc.reg_read(DI)
        rc_ptr = ctrl_ptr - 0x18
        strong, weak, borrow = struct.unpack('<QQq', self.rd(rc_ptr, 24))
        self.unlock_borrow_state = [strong, weak, borrow]

    def _clone_check(self, uc):
        name = self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode()
        assert name == 'clone'
        self.clones += 1

    def _get_node_by_name(self, uc):
        sret = uc.reg_read(DI)
        node_obj = uc.reg_read(SI)
        node_id = uc.reg_read(DX)
        name = self.rd(uc.reg_read(CX), uc.reg_read(R8)).decode()
        self.lookups.append([name, node_obj, node_id])
        handle = self._next_handle
        self._next_handle += 0x10
        self._node_handles[handle] = name
        # Option<Gd<Control>>: tag=1 at +0, (obj, id) at +8..+24.
        self.wr(sret, struct.pack('<3Q', 1, handle, handle + 1))

    def _upcast_ref(self, uc):
        name = self.rd(uc.reg_read(SI), uc.reg_read(DX)).decode()
        assert name == 'upcast_ref'

    def _set_visible(self, uc):
        ptr = uc.reg_read(DI)
        visible = bool(uc.reg_read(SI) & 0xff)
        handle = self.rq(ptr)
        self.visible_calls.append([self._node_handles[handle], visible])

    def run(self):
        rc_ptr = self.invoke(ENTRY, self.node_pair[0], self.node_pair[1], self.config_rc)
        assert ENTRY in self.visits and self.visits.count(ENTRY) == 1
        assert UNLOCK in self.visits and self.visits.count(UNLOCK) == 1
        assert len(self.alloc_calls) == 1
        size, align, alloc_ptr = self.alloc_calls[0]
        assert (size, align, alloc_ptr) == (0x38, 8, rc_ptr)

        # During unlock, RefCell is mutably borrowed (-1).
        assert self.unlock_borrow_state == [1, 2, -1]

        # After return, RefCell borrow is released back to 0.
        strong, weak, borrow = struct.unpack('<QQq', self.rd(rc_ptr, 24))
        assert (strong, weak, borrow) == (1, 2, 0)

        cfg, weak_self, node_obj, node_id = struct.unpack('<4Q', self.rd(rc_ptr + 0x18, 32))
        assert cfg == self.config_rc
        assert weak_self == rc_ptr
        assert (node_obj, node_id) == self.node_pair
        assert self.visible_calls == [['SkinBlock', False], ['PendingBlock', False]]

        return dict(
            entry=hex(ENTRY),
            visits=self.visits.count(ENTRY),
            unlock_visits=self.visits.count(UNLOCK),
            alloc_size=size,
            alloc_align=align,
            borrow_during_unlock=self.unlock_borrow_state,
            rc_after=[strong, weak, borrow],
            config_matches=cfg == self.config_rc,
            weak_self_matches=weak_self == rc_ptr,
            node=list(self.node_pair),
            clones=self.clones,
            lookups=[name for name, _, _ in self.lookups],
            visible_calls=self.visible_calls,
        )


def rows():
    cases = (
        ('bound_node', (0x1234, 0x5678)),
        ('null_node', (0, 0)),
    )
    for name, node_pair in cases:
        r = PlayerScreenNewOracle(node_pair).run()
        if node_pair == (0, 0):
            assert r['clones'] == 0
        else:
            assert r['clones'] == 2
        yield dict(case=name, **r)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(rows()), write)
