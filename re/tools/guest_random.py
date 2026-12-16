"""Supply an isolated thread RNG to an emulated game. The guest performs all draws."""
import struct

from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86


def attach(vm, thread, a64, seed):
    """Match the different alignment of the RNG core after the buffer cursor."""
    assert len(seed) == 32
    rng = vm.alloc(0x168)
    vm.wr(rng, struct.pack('<2Q', 2, 1))
    vm.wq(rng + 0x110, 64)
    core = rng + (0x118 if a64 else 0x120)
    vm.wr(core, seed + struct.pack('<4Q', 0, 0, 65536, 65536))

    def acquire(uc, *_):
        vm.wq(rng, vm.rq(rng) + 1)
        if a64:
            uc.reg_write(arm.UC_ARM64_REG_X0, rng)
            uc.reg_write(arm.UC_ARM64_REG_PC, uc.reg_read(arm.UC_ARM64_REG_LR))
        else:
            sp = uc.reg_read(x86.UC_X86_REG_RSP)
            uc.reg_write(x86.UC_X86_REG_RAX, rng)
            uc.reg_write(x86.UC_X86_REG_RSP, sp + 8)
            uc.reg_write(x86.UC_X86_REG_RIP, vm.rq(sp))

    vm.uc.hook_add(UC_HOOK_CODE, acquire, begin=thread, end=thread)
    return rng, core


def cursor(vm, rng, core):
    # The stream is short enough not to reach the reseed boundary.
    assert vm.rq(rng) == 2
    used = vm.rq(rng + 0x110)
    blocks = vm.rq(core + 32)
    assert 0 < used <= 64 and 0 < blocks < 1024 and blocks % 4 == 0
    assert vm.rq(core + 56) == 65536 - blocks * 64
    return (blocks - 4) * 16 + used
