#!/usr/bin/env python3
"""Replay ten pairs of inlined ID allocations and drive four Linux GSM entry points.

The two ELFs are pinned by LinuxOracle and AndroidOracle. The isolated runs
execute the actual atomic sequences. The integrated runs keep the original
client, queue, dispatch, hash tables and RNG, with fixed OS entropy.
"""
import struct

from capstone import Cs, CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM
from unicorn import x86_const as x86

from addr_probe import Ctx, SO_DEFAULT
from game_client_oracle import DI, SI, DX
from linux_oracle import ROOT, LinuxOracle, fixture_mode, jsonl
from manager_sync_oracle import Sync, MASK, words
from module_container_oracle import AndroidOracle, a64c

OUT = ROOT / 'fixtures/id_maker_truth.jsonl'
LINUX, ANDROID = 0x9c10c0, 0x8b4378
# Linux xadd, Android adrp / ldxr. execute_results hoists one address for two sites.
SITES = (
    (0x3d4e15, 0x4882cc, 0x4882d4),
    (0x45b0f0, 0x48c684, 0x48c6d4),
    (0x46f389, 0x4a5768, 0x4a5770),
    (0x46f6a6, 0x4a5b5c, 0x4a5b64),
    (0x472930, 0x4a87bc, 0x4a89a4),
    (0x472d9f, 0x4a87bc, 0x4a8c68),
    (0x473a54, 0x4a9914, 0x4a991c),
    (0x474b55, 0x4aabb8, 0x4aabc0),
    (0x476c8f, 0x4ace98, 0x4acf78),
    (0x514b59, 0x406eb4, 0x406ebc),
)


def atomics():
    ctx = Ctx(SO_DEFAULT)
    linux, android = LinuxOracle(), AndroidOracle()
    assert ctx.elf.data == linux.data
    refs = ctx.index()[1]
    assert ctx.rel[0x9bac98] == 0x3c2530 and 0x3c30c1 in refs[0x9bac98]
    assert refs[LINUX] == [r[0] for r in SITES]
    assert linux.rd(LINUX, 4) == android.rd(ANDROID, 4) == words(1)
    md = Cs(CS_ARCH_X86, CS_MODE_64)
    arm = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    for pc, load, loop in SITES:
        ins = next(md.disasm(linux.rd(pc, 12), pc))
        assert ins.mnemonic == 'lock xadd'
        reg = ins.op_str.split(', ')[1].upper()
        old = getattr(x86, 'UC_X86_REG_' + reg)
        start = pc - (6 if reg.startswith('R') else 5)
        seq = list(arm.disasm(android.rd(loop, 16), loop))
        assert [i.mnemonic for i in seq] == ['ldxr', 'add', 'stxr', 'cbnz']
        assert seq[3].op_str.endswith(f'#{loop:#x}')
        dest, base = seq[0].op_str.upper().replace('[', '').replace(']', '').split(', ')
        android.uc.emu_start(load, load + 8, count=2)
        assert android.uc.reg_read(getattr(a64c, 'UC_ARM64_REG_' + base)) == ANDROID
        for before in (0, 1, 70, (1 << 31) - 1, MASK):
            linux.wr(LINUX, words(before))
            linux.uc.emu_start(start, pc + ins.size, count=2)
            android.wr(ANDROID, words(before))
            android.uc.emu_start(loop, loop + 16, count=8)
            assert android.uc.reg_read(a64c.UC_ARM64_REG_PC) == loop + 16
            assert linux.uc.reg_read(old) == before
            assert android.uc.reg_read(getattr(a64c, 'UC_ARM64_REG_' + dest)) == before
            assert linux.rd(LINUX, 4) == android.rd(ANDROID, 4) == words((before + 1) & MASK)
    print('Linux / Android: 10 counter sites × 5 input words per ELF')


class StateOracle(Sync):
    def __init__(self, seed=77):
        super().__init__(seed)
        self.gsm = self.managers[7]
        for addr, name in self.imports.copy().items():
            if name in ('pthread_atfork', '__cxa_thread_atexit_impl', 'syscall'):
                del self.imports[addr]
                self.hook(addr, self.entropy if name == 'syscall' else lambda _: 0)

    def entropy(self, uc):
        assert uc.reg_read(DI) == 318
        length = uc.reg_read(DX)
        self.wr(uc.reg_read(SI), bytes(range(length)))
        return length


def runs():
    for seed in (70, MASK - 1):
        c = StateOracle()
        c.step()
        assert c.u32(LINUX) == 70
        c.wr(LINUX, words(seed))

        def operation(fn, argument=None):
            before = c.u32(LINUX)
            args = () if argument is None else (argument,)
            c.invoke(fn, c.gsm, *args, max_steps=30_000_000)
            stream = c.step()['stream']
            if fn == 0x46f690:
                # Only the opening synthetic connection pair is relevant here.
                assert list(stream[0]) == ['NewConnection']
                assert list(stream[1]) == ['ConnectionRemoved']
                stream = stream[:2]
            return dict(fn=hex(fn), arg=argument, before=before, after=c.u32(LINUX), stream=stream)

        rejected = operation(0x4739c0, 11)
        assert rejected['stream'] == [] and c.u32(LINUX) == seed
        yield dict(seed=seed, **rejected)
        c.step(30, words(1))
        yield operation(0x4739c0, 11)
        for team in (0, 1):
            yield operation(0x46f310, team)
        for _ in range(6):
            yield operation(0x474a10, seed)
        for connection in range(12, 22):
            owner = c.u32(LINUX)
            yield operation(0x4739c0, connection)
            if connection < 21:
                yield operation(0x474a10, owner)
        yield operation(0x46f690)


if __name__ == '__main__':
    write = fixture_mode(__doc__)
    atomics()
    jsonl(OUT, list(runs()), write)
