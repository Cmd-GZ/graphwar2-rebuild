#!/usr/bin/env python3
"""Execute Linux EntityDrawer::init (0x4b3ff0) directly in Unicorn.

Verifies the 24-byte Base<Control> copy, the 5 empty HashMap headers and
sequential RandomState keys (both warm TLS and cold TLS seed paths), TLS key
increment by +5, and the dirty flag write `mov byte ptr [rbx + 0x108], 1`
matching `src/entity_drawer.rs::EntityDrawer::init`.
"""
import hashlib
import struct

from unicorn.x86_const import UC_X86_REG_RDI as DI, UC_X86_REG_RDX as DX

from linux_oracle import LinuxOracle, REPO_ROOT, ROOT, SHA256, fixture_mode, jsonl

ENTRY = 0x4b3ff0
COLD_INIT = 0x4b40ec
DIRTY_STORE = 0x4b40d8
TLS_GET_ADDR = 0x94ecd0
TLS_GD_DESC = 0x9ba778
EMPTY_CTRL_SLOT = 0x95e2e0
RANDOM_SEED_SLOT = 0x9ba798
INIT_GOT_SLOT = 0x9bb748
MAP_OFFSETS = (0x18, 0x48, 0x78, 0xa8, 0xd8)
DIRTY_OFFSET = 0x108
STRUCT_END = 0x109
OUT = ROOT / 'fixtures/entity_drawer_init_truth.jsonl'


class DrawerInitOracle(LinuxOracle):
    def __init__(self, tls_init, seed_pair, cold_pair=(0x1122334455667788, 0x99aabbccddeeff00)):
        super().__init__()
        game_so = REPO_ROOT / '.reference/game/libgraphwarrust.so'
        assert hashlib.sha256(game_so.read_bytes()).hexdigest() == SHA256
        assert self.rq(INIT_GOT_SLOT) == ENTRY
        self.empty_ctrl = self.rq(EMPTY_CTRL_SLOT)
        assert self.empty_ctrl == 0x19c030

        self.tls = self.alloc(24)
        self.wr(self.tls, struct.pack('<QQB7x', seed_pair[0], seed_pair[1], int(tls_init)))
        self.cold_pair = cold_pair
        self.tls_calls = 0
        self.cold_seed_calls = 0
        self.visits = []

        self.hook(TLS_GET_ADDR, self._tls_get_addr)
        self.hook(self.rq(RANDOM_SEED_SLOT), self._cold_seed)
        for pc in (ENTRY, COLD_INIT, DIRTY_STORE):
            self.trace(pc, lambda _uc, addr: self.visits.append(addr))

    def _tls_get_addr(self, uc):
        assert uc.reg_read(DI) == TLS_GD_DESC
        self.tls_calls += 1
        return self.tls

    def _cold_seed(self, uc):
        self.cold_seed_calls += 1
        uc.reg_write(DX, self.cold_pair[1])
        return self.cold_pair[0]

    def run(self, base_words, fill):
        buf = self.alloc(0x140)
        self.wr(buf, bytes([fill]) * 0x140)
        sret = buf + 0x10
        base = self.alloc(24)
        self.wr(base, struct.pack('<3Q', *base_words))

        ret = self.invoke(ENTRY, sret, base)
        assert ret == sret
        assert ENTRY in self.visits and self.visits.count(ENTRY) == 1
        assert self.visits.count(DIRTY_STORE) == 1
        assert self.tls_calls == 1

        # Guard bands before sret and after offset 0x109 must remain untouched.
        assert self.rd(buf, 0x10) == bytes([fill]) * 0x10
        assert self.rd(sret + STRUCT_END, 0x130 - STRUCT_END) == bytes([fill]) * (0x130 - STRUCT_END)

        copied_base = list(struct.unpack('<3Q', self.rd(sret, 24)))
        assert copied_base == list(base_words)

        maps = []
        for off in MAP_OFFSETS:
            ctrl, mask, growth, items, k0, k1 = struct.unpack('<6Q', self.rd(sret + off, 48))
            assert ctrl == self.empty_ctrl and (mask, growth, items) == (0, 0, 0)
            maps.append(dict(offset=hex(off), ctrl=hex(ctrl), k0=k0, k1=k1))

        dirty = self.rd(sret + DIRTY_OFFSET, 1)[0]
        assert dirty == 1

        tls_k0, tls_k1, tls_flag = struct.unpack('<QQB', self.rd(self.tls, 17))
        assert tls_flag == 1
        base_k0 = maps[0]['k0']
        base_k1 = maps[0]['k1']
        assert [m['k0'] for m in maps] == [base_k0 + i for i in range(5)]
        assert all(m['k1'] == base_k1 for m in maps)
        assert tls_k0 == base_k0 + 5 and tls_k1 == base_k1

        return dict(
            entry=hex(ENTRY),
            visits=self.visits.count(ENTRY),
            cold_init_visits=self.visits.count(COLD_INIT),
            cold_seed_calls=self.cold_seed_calls,
            base=copied_base,
            maps=maps,
            kernel_dirty=bool(dirty),
            tls_after=[tls_k0, tls_k1, tls_flag],
        )


def rows():
    cases = (
        ('warm_tls', True, (1000, 2000), (11, 22, 33)),
        ('cold_tls', False, (0, 0), (0x101, 0x202, 0x303)),
    )
    for name, tls_init, seed_pair, base_words in cases:
        r1 = DrawerInitOracle(tls_init, seed_pair).run(base_words, 0xa5)
        r2 = DrawerInitOracle(tls_init, seed_pair).run(base_words, 0x5a)
        assert r1 == r2
        if tls_init:
            assert r1['cold_init_visits'] == 0 and r1['cold_seed_calls'] == 0
        else:
            assert r1['cold_init_visits'] == 1 and r1['cold_seed_calls'] == 1
        yield dict(case=name, **r1)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    jsonl(OUT, list(rows()), write)
