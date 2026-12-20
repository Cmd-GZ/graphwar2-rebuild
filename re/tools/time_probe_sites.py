"""Identify Linux TimeProbe copies without counting extra source methods."""

from collections import Counter

PRIMARY = 0x501d50
TEMPLATE_ADDR = 0x1b7989
TEMPLATE_BYTES = b'\xc0\x05: dt:\xc0\x01\n\x00'
THRESHOLD_ADDR = 0x19fdc0
THRESHOLD_BYTES = bytes.fromhex('7b14ae47e17a743f')
ELAPSED_SLOT = 0x9bafe8
PRINT_SLOT = 0x9ba770
DEALLOC_SLOT = 0x9ba5a0
NOW_SLOT = 0x9ba8f8

# Each process entry maps to the first PC with a complete probe, its stack
# offset, and the runtime label. These strings are part of the log format.
PROCESSES = {
    0x3dcbb0: (0x3dcc4b, 0x148, 'src/graphwar_play_screen_control.rs:561'),
    0x457790: (0x457826, 0x148, 'src/graphwar_lan_broadcaster_v6.rs:78'),
    0x4588d0: (0x458968, 0x180, 'src/graphwar_server_broker_handler.rs:94'),
    0x4b4b60: (0x4b4bed, 0x118, 'src/entity_drawer.rs:585'),
    0x4e2f80: (0x4e300d, 0x0a8, 'src/effect_drawer.rs:507'),
    0x4fd4a0: (0x4fd530, 0x110, 'src/graphwar_function_input.rs:519'),
}
INLINE = {0x3dcbb0: 0x3de396, 0x4b4b60: 0x4b55e9, 0x4e2f80: 0x4e361d, 0x4fd4a0: 0x4fe551}
CALLERS = {
    0x3e6750: {0x3dedd3: 0x3dcbb0},
    0x45f530: {0x457dd6: 0x457790, 0x45801b: 0x457790,
               0x458f05: 0x4588d0, 0x4592b2: 0x4588d0},
    0x4da730: {0x4b5b97: 0x4b4b60},
    PRIMARY: {0x4e3ab2: 0x4e2f80, 0x4feda3: 0x4fd4a0},
}


def signature(code, start):
    """Compare instructions, preserving internal branches and external targets."""
    from capstone import Cs, CS_ARCH_X86, CS_MODE_64, CS_GRP_CALL, CS_GRP_JUMP
    from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP

    md = Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    result = []
    for ins in md.disasm(code, start):
        raw = bytearray(ins.bytes)
        targets = []
        for op in ins.operands:
            if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP:
                # RIP-relative displacements are 32 bits even on the 66-prefixed
                # SSE instructions for which some decoders report disp_size=2.
                offset, width, disp = ins.disp_offset, 4, op.mem.disp
            elif (op.type == X86_OP_IMM and (ins.group(CS_GRP_CALL) or ins.group(CS_GRP_JUMP))
                  and not start <= op.imm < start + len(code)):
                offset, width, disp = ins.imm_offset, ins.imm_size, op.imm - ins.address - ins.size
            else:
                continue
            if not offset or not width or raw[offset:offset+width] != disp.to_bytes(width, 'little', signed=True):
                raise ValueError(f'invalid displacement at {ins.address:#x}')
            targets.append((offset, ins.address + ins.size + disp))
            raw[offset:offset+width] = bytes(width)
        result.append((bytes(raw), targets))
    if sum(len(raw) for raw, _ in result) != len(code):
        raise ValueError(f'incomplete disassembly at {start:#x}')
    return result


def validate(ctx):
    """Check the direct callers, all inline reports and the four complete FDEs."""
    direct, rips, _ = ctx.index()
    if (0x3c262f not in direct.get(0x4eb9d0, ())
            or ctx.rel.get(0x9bac98) != 0x3c2530 or 0x3c30c1 not in rips.get(0x9bac98, ())):
        raise ValueError('direct/GOT control')
    for addr, data in ((TEMPLATE_ADDR, TEMPLATE_BYTES), (THRESHOLD_ADDR, THRESHOLD_BYTES)):
        if (ctx.read(addr, len(data)) != data
                or Counter(ctx.owner(pc) for pc in rips[addr]) != Counter(CALLERS.keys() | INLINE.keys())):
            raise ValueError(f'TimeProbe reports referencing {addr:#x}')
    for owner, (ready, _, _) in PROCESSES.items():
        start, end = ctx.fde_extent(owner)
        if (start != owner or not start < ready < end
                or sum(start <= pc < ready for pc in rips[NOW_SLOT]) != 1):
            raise ValueError(f'TimeProbe clock at {owner:#x}')
        if owner in INLINE and (INLINE[owner] not in rips[ELAPSED_SLOT] or not ready < INLINE[owner] < end):
            raise ValueError(f'TimeProbe inline elapsed at {owner:#x}')
    reference = signature(ctx.read(PRIMARY, 0xdc), PRIMARY)
    if len(reference) != 53:
        raise ValueError('TimeProbe reference extent')
    for addr, calls in CALLERS.items():
        if ({pc: ctx.owner(pc) for pc in direct.get(addr, ())} != calls or addr in ctx.rel.values()
                or ctx.fde_extent(addr) != (addr, addr + 0xdc)
                or signature(ctx.read(addr, 0xdc), addr) != reference):
            raise ValueError(f'TimeProbe drop copy at {addr:#x}')
    return {a: tuple(sites) for a, sites in CALLERS.items() if a != PRIMARY}
