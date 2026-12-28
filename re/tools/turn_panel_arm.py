"""Follow the Android panel's shared clock read through its first display arguments.

Supply synthetic Rc/RefCell state and replace only the game-state module lookup
and the label type check. Stub the first format call so the second u32 and
separator are observed too. No Godot rendering or formatting is claimed.
"""

from collections import Counter
from struct import pack, unpack

from linux_oracle import _require as check
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, arm64_const as reg

MASK = 0xFFFF_FFFF


def panel_inputs(ops, wrapped):
    """Track the saved process receiver and the tick read before the shared getter."""
    first_call = next(i for i, op in enumerate(ops) if op.mnemonic == "bl")
    saved = [op for op in ops[:first_call] if op.mnemonic == "mov" and op.op_str.endswith(", x0")]
    ticks = [op for op in ops if op.mnemonic == "ldr" and op.op_str.startswith("w")
             and op.operands[1].mem.disp == 88]
    check(len(saved) == len(ticks) == 1, ("panel inputs", saved, ticks))
    roots = [op for op in ops[:first_call] if op.mnemonic == "mov" and op.op_str.endswith(", x1")]
    check(not wrapped or len(roots) == 1, "client context")
    result = []
    for op in (saved + ticks + (roots if wrapped else [])):
        name = op.reg_name(op.operands[0].reg)
        num = int(name[1:])
        check(19 <= num <= 28, ("unsaved panel input", name))
        for later in ops[ops.index(op) + 1:]:
            writes = {later.reg_name(r) for r in later.regs_access()[1]}
            check(not writes.intersection((f"x{num}", f"w{num}")), ("overwritten input", name))
        result.append(num)
    return result[0], result[1], result[2] if wrapped else None


def validate_arm_panel(m, ops, index, branch, symbols=None):
    """Execute both successors. A branch mnemonic alone cannot identify the paths."""
    caller = ops[index]
    setup = ops[index - 1]
    check(
        setup.mnemonic == "add" and setup.op_str.startswith("x0, x") and setup.operands[2].imm == 24,
        "turn manager argument",
    )
    owner = int(setup.reg_name(setup.operands[1].reg)[1:])
    check(owner in (20, 21), ("turn owner", owner))
    check(branch.mnemonic in ("tbz", "tbnz") and branch.op_str.startswith("w0, #0, "), "flag bit")
    call_sites = {ins.address: ins.operands[0].imm for ins in ops if ins.mnemonic == "bl"}
    # Without local ThinLTO, the client lookup can keep its own call boundary.
    wrapper = "gw2_rebuild::graphwar_game_client::GraphwarGameClient::get_module"
    helpers = {p: (symbols or {}).get(target) for p, target in call_sites.items()}
    receiver, current, root = panel_inputs(ops[:index], wrapper in helpers.values())
    check(len({owner, receiver, current, root}) == 4, "aliased panel inputs")
    uc = m.uc
    saved = uc.context_save()
    stack, panel, game, arc = (m.alloc(n) for n in (8192, 1024, 512, 144))
    prefix = m.alloc(64)
    refs = {i: m.alloc(1024 if i == root else 128) for i in range(19, 29) if i not in (receiver, current)}
    turn = refs[owner]
    m.wq(game + 16, 4)
    m.wr(turn + 48, pack("<Q", arc))
    m.wr(arc, pack("<3Q", 8, 1, 0))
    bit = branch.address
    gate = Counter()
    targets = {}
    observed = {}

    def timer(flag, tick, now, limit, count):
        for i, p in refs.items():
            uc.reg_write(reg.UC_ARM64_REG_X0 + i, p)
            m.wr(p + 16, pack("<Q", 5 if i == owner else 4))
        uc.reg_write(reg.UC_ARM64_REG_X0 + receiver, panel)
        uc.reg_write(reg.UC_ARM64_REG_X0 + current, now)
        uc.reg_write(reg.UC_ARM64_REG_X0, turn + 24)
        uc.reg_write(reg.UC_ARM64_REG_SP, stack + 4096)
        uc.reg_write(reg.UC_ARM64_REG_X29, stack + 6144)
        m.wr(stack + 4096, b"\xa5" * 2048)
        m.wr(arc + 56, pack("<II", flag, tick))
        m.wr(game + 224, pack("<II", int(limit is not None), limit or 0))
        m.wr(game + 304, pack("<I", count))
        result = []
        visited = []
        reads = []
        lookups = []
        first = []
        upcasts = []

        def word(p):
            check(stack + 4096 <= p <= stack + 6140, ("format argument", hex(p)))
            return unpack("<I", m.rd(p, 4))[0]

        def accessed(_uc, _access, p, size, _value, _info):
            reads.append((p - game, size))

        def step(cpu, pc, _size, _info):
            if pc == bit:
                check(m.rq(turn + 16) == 4, "panel must release the turn borrow before testing")
                check(
                    (cpu.reg_read(reg.UC_ARM64_REG_W0), cpu.reg_read(reg.UC_ARM64_REG_W1))
                    == (flag, tick),
                    "wrong two-word result",
                )
                visited.append(pc)
                return
            if visited and len(visited) == 1:
                visited.append(pc)
            if pc not in call_sites or pc == caller.address:
                return
            x, y, n = (cpu.reg_read(reg.UC_ARM64_REG_X0 + i) for i in range(3))
            if helpers[pc] == "alloc::vec::Vec<T,A>::reserve":
                check(first and (x, y) == (first[0][-1], 1), "unexpected reservation")
                return  # Execute the real fast path in the preallocated buffer.
            if helpers[pc] == wrapper or x - 24 in refs.values():
                if helpers[pc] == wrapper:
                    check(x == refs[root] + 480, "client field")
                else:
                    check(x != turn + 24 and m.rq(x - 8) == 5, "missing module borrow")
                lookups.append(pc)
                cpu.reg_write(reg.UC_ARM64_REG_X0, game)
                cpu.reg_write(reg.UC_ARM64_REG_PC, pc + 4)
                return
            if x == panel + 40:
                if n == 10:
                    upcasts.append(pc)
                    check(m.rd(y, n) == b"upcast_ref", ("unexpected method", pc))
                    cpu.reg_write(reg.UC_ARM64_REG_PC, pc + 4)
                    return
                check(n == 5, ("label bytes", n))
                row = ("blank", m.rd(y, n))
            else:
                check(stack + 4096 <= y <= stack + 6120, ("format list", hex(pc), hex(y)))
                a = word(m.rq(y))
                if lookups:
                    row = ("turns", a)
                elif not first:
                    out = cpu.reg_read(reg.UC_ARM64_REG_X8)
                    first.append((a, pc, x, m.rq(y + 8), out))
                    check(stack + 4096 <= out <= stack + 6120, ("minute return", hex(out)))
                    m.wr(prefix, b"XX?")
                    m.wr(out, pack("<3Q", 64, prefix, 2))
                    cpu.reg_write(reg.UC_ARM64_REG_PC, pc + 4)
                    return
                else:
                    minutes, first_pc, template, formatter, _ = first[0]
                    check(
                        pc != first_pc
                        and (x, m.rq(y + 8)) == (template, formatter)
                        and m.rd(prefix, 3) == b"XX:",
                        "minute/second join",
                    )
                    row = ("time", minutes, a)
            check(targets.setdefault(row[0], pc) == pc, ("unstable call site", pc))
            result.append(row)
            cpu.emu_stop()

        hooks = [
            uc.hook_add(UC_HOOK_CODE, step, begin=caller.address, end=ops[-1].address),
            uc.hook_add(UC_HOOK_MEM_READ, accessed, begin=game + 224, end=game + 307),
        ]
        try:
            uc.emu_start(caller.address, ops[-1].address + 4, count=210)
        finally:
            for handle in hooks:
                uc.hook_del(handle)
        check(len(result) == 1 and len(visited) == 2, ("incomplete panel", visited, result))
        if flag & 1:
            left = max(0, tick - now)
            expected = ("time", left // 3600, (left // 60) % 60)
            expected_reads = []
        elif limit is not None:
            expected = ("turns", max(0, limit - count))
            expected_reads = [(224, 4), (228, 4), (304, 4)]
        else:
            expected = ("blank", b"     ")
            expected_reads = [(224, 4)]
        check(len(upcasts) == (expected[0] == "blank"), ("upcast", upcasts))
        check(result == [expected], (flag, tick, now, limit, count, expected, result))
        check(
            len(lookups) == int(flag & 1 == 0) and sorted(reads) == expected_reads,
            ("game-state reads", lookups, reads, expected_reads),
        )
        check(all(m.rq(p + 16) == 4 for p in refs.values()), "unreleased register owner")
        taken = bool(flag & 1) == (branch.mnemonic == "tbnz")
        check(visited[1] == (branch.operands[2].imm if taken else bit + 4), "wrong flag direction")
        check(observed.setdefault(flag & 1, visited[1]) == visited[1], "unstable branch")
        gate[expected[0]] += 1

    try:
        for flag in (0, 1, 2, 3, 255, 256, 257, 0x80000001, MASK):
            for tick, now in [(0, MASK), (60, 1), (61, 1), (3600, 1), (3601, 1), (MASK, 0)]:
                for limit, count in [(None, 7), (12, 7), (4, 7)]:
                    timer(flag, tick, now, limit, count)
    finally:
        uc.context_restore(saved)
    check(len(set(observed.values())) == 2 and len(set(targets.values())) == 3, "missing display path")
    print(
        "Android panel",
        hex(bit),
        branch.mnemonic,
        f"receiver=x{receiver} now=w{current}",
        "clear/set",
        hex(observed[0]),
        hex(observed[1]),
        {k: hex(v) for k, v in targets.items()},
        dict(gate),
    )
