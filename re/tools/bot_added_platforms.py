#!/usr/bin/env python3
"""Observe BotAdded field loads, module access and actual bot registration.

Start with a live 22-manager client in each image. No network or event pump
after startup. Supply a zero ThreadRng block at name selection. Two synthetic
controls replace input words during a call. Neither models concurrent play.
--previous requires the earlier level-first path and a second tag read.
"""
from argparse import ArgumentParser
from gc import collect
from pathlib import Path
from struct import pack, unpack

from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_OP_IMM, CS_OP_REG, Cs
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn import arm64_const as a, x86_const as x

from bot_slot_boundaries import TIERS
from connection_removed_ingress import B, Dispatch, HIGH, MASK, REMOTE, Stop, borrow_stop
from empty_request_platforms import STAMP
from linux_oracle import LinuxOracle
from macos_symbols import Mach, slices
from player_machine import CX, DI, DX, R8, R9, SI, SP, player_elf_machines

# Event loads (the ARM pair shares a PC), lookup site/entry, level compares
# in threshold order, mutable borrow test, enter, exit, Rc release, thread_rng.
# Windows uses RVAs. Mach-O uses slice virtual addresses.
SITES = {
    "linux": ((0x3E284E, 0x3E3D75, 0x3E3D78), 0x3E3D7F, 0x46C5A0,
              (0x3E3DA0, 0x3E3DAF, 0x3E3DB9, 0x3E456D, 0x3E458D),
              0x3E45A8, 0x3E45B3, 0x3E45D2, 0x3E45DB, 0x750180),
    "android": ((0x3E6E18, 0x3E7F48, 0x3E7F48), 0x3E7F50, 0x4A4660,
                (0x3E7F5C, 0x3E84BC, 0x3E8738, 0x3E87F8, 0x3E8818),
                0x3E882C, 0x3E8838, 0x3E885C, 0x3E8868, 0x6C7FF8),
    "windows": ((0x19B1B2, 0x19C556, 0x19C559), 0x19C55F, 0x53B20,
                (0x19C580, 0x19C58F, 0x19C598, 0x19CCF4, 0x19CD13),
                0x19CD2C, 0x19CD37, 0x19CD5C, 0x19CD65, 0x4AFC20),
    "x86_64": ((0x18C991, 0x18E1B5, 0x18E1BE), 0x18E1C5, 0x737D0,
               (0x18E1EE, 0x18E1FE, 0x18E208, 0x18EBAA, 0x18EBC8),
               0x18EBE8, 0x18EBF3, 0x18F090, 0x18F094, 0x3D1F60),
    "arm64": ((0x91BE8, 0x92F24, 0x92F24), 0x92F2C, 0x28060,
              (0x92F94, 0x92F88, 0x92F7C, 0x92F70, 0x92F64),
              0x92F9C, 0x92FAC, 0x93AE8, 0x93AF4, 0x358004),
}
# In both Mach-O slices the dispatcher constructs the entry itself and
# calls the map insert. Other originals call add_computer_player.
REGISTER = {
    "linux": (0x3E45CD, 0x478FC0),
    "android": (0x3E884C, 0x4AEDB8), "windows": (0x19CD57, 0x5DE30),
    "x86_64": (0x18ED02, 0x10DB40), "arm64": (0x93020, 0xAF820),
}
THRESHOLDS = tuple(lo for lo, *_ in TIERS[1:])
LEVELS = tuple(level for lo, hi, *_ in TIERS for level in (lo, hi))
EXTRA = [b"panic_already", b"unwrap_failed", b"__rust_dealloc", b"3Utc3now",
         b"5stdio6__print", b"5alloc3fmt6format12format_inner", b"rand"]
U32 = 0xFFFFFFFF
TAG = HIGH + 10


def player_getters(names, container, owner):
    """A legacy symbol omits the type. Identify the live lookup by its caller and Rc."""
    named = f"{container}::get_module_wk::<{owner}>"
    legacy = f"{container[1:-1]}::get_module_wk"
    typed = {pc for pc, symbol in names if symbol == named}
    untyped = {pc for pc, symbol in names if symbol == legacy}
    if untyped:
        assert not typed
        return untyped
    assert len(typed) == 1
    return typed


def player_sites(d, md):
    """Resolve the callees by name, and the comparisons in the dispatcher itself."""
    m = d.vm

    def unique(name):
        [pc] = {pc for pc, symbol in m.names if symbol == name}
        return pc

    owner = "gw2_rebuild::graphwar_computer_player_manager::GraphwarComputerPlayerManager"
    container = "<gw2_rebuild::graphwar_module_container::GraphwarModuleContainer>"
    getters = player_getters(m.names, container, owner)
    register = m.pick("::GraphwarComputerPlayerManager>::add_computer_player")
    end = min(pc for pc, _ in m.names if pc > d.down)
    code = list(md.disasm(m.rd(d.down, end - d.down), d.down))
    # Hook candidate comparisons and check the live operand at execution.
    # Both toolchains also emit unsigned >25 in place of >=26.
    cmps = {}
    for ins, nxt in zip(code, code[1:]):
        if ins.mnemonic != "cmp":
            continue
        lhs, rhs = ins.operands
        if lhs.type != CS_OP_REG or rhs.type != CS_OP_IMM:
            continue
        if d.arm and not ins.reg_name(lhs.reg).startswith("w"):
            continue
        if not d.arm and lhs.size != 4:
            continue
        if rhs.imm in THRESHOLDS or (rhs.imm == 25 and nxt.mnemonic in ("ja", "b.hi")):
            cmps[ins.address] = rhs.imm
    assert set(cmps.values()) in (set(THRESHOLDS), {4, 11, 25, 101, 251})
    return getters, register, unique("rand::rngs::thread::thread_rng"), unique("core::option::unwrap_failed"), cmps, end


def registered_args(d, u, bot, pid, params):
    m = d.vm
    if d.mac:
        skip = 0 if d.arm else 1  # x86-64 hidden output
        table, key, data = (u.reg_read(r) for r in d.args[skip:skip+3])
        assert table == bot + 48 and key == pid
        assert unpack("<4I", m.rd(data + 96, 16)) == params
        return
    if d.windows:
        args = tuple(u.reg_read(r) for r in d.args) + unpack("<I4xI", m.rd(u.reg_read(SP) + 40, 12))
    else:
        regs = [a.UC_ARM64_REG_X0 + i for i in range(6)] if d.arm else [DI, SI, DX, CX, R8, R9]
        args = tuple(u.reg_read(r) for r in regs)
    assert args[0] == bot + 24 and tuple(v & U32 for v in args[1:]) == (pid, *params), args


def requests(d):
    """Decode all five requests including None's active discriminant."""
    m = d.vm
    cap, buf, head, n, _, _, staged = unpack("<7Q", m.rd(d.q + 24, 56))
    assert n <= cap and not staged and m.rq(d.q + 16) == 0 and n % 5 == 0
    for i in range(n):
        p = buf + 72 * ((i + head) % cap)
        tag = m.rq(p) - HIGH
        if tag == 66:
            assert m.rd(p + 8, 4) == bytes(4)
            yield tag, unpack("<I", m.rd(p + 16, 4))[0], None
        else:
            assert tag in (59, 50, 52, 54)
            _, _, raw = d.text(p + 8)
            yield tag, unpack("<I", m.rd(p + 32, 4))[0], raw


def run(arch, *, image=None, path=None, previous=False):
    if not __debug__:
        raise RuntimeError("requires assertions")
    d = Dispatch(arch, STAMP, role="previous" if previous else "player", path=path, image=image)
    m = d.vm
    base = B if d.windows else 0
    md = Cs(CS_ARCH_ARM64, 0) if d.arm else Cs(CS_ARCH_X86, CS_MODE_64)
    md.detail = True
    if path:
        getters, register, rng, unwrap, comparisons, end = player_sites(d, md)
    else:
        loads, call, get, cmps, test, take, give, release, rng = SITES[arch]
        getters = {get}
        site, register = REGISTER[arch]
        comparisons = dict(zip(cmps, THRESHOLDS, strict=True))
        if d.mac:
            owner = "graphwarrust::graphwar_computer_player_manager::GraphwarComputerPlayerManager"
            container = "<graphwarrust::graphwar_module_container::GraphwarModuleContainer>"
            assert image.one(f"{container}::get_module_wk::<{owner}>") == get
            assert image.one("rand::rngs::thread::thread_rng") == rng
            unwrap = image.one("core::option::unwrap_failed")
        else:
            unwrap = {"windows": 0x135F6B0, "android": 0x836D74, "linux": 0x925410}[arch]
    # Keep the instruction immediate, even where the level split is equivalent.
    immediates = (4, 11, 25, 101, 251) if 25 in comparisons.values() else THRESHOLDS
    reg = m.rq(d.client + 64)
    managers = {m.rq(p + 16) for p in LinuxOracle.buckets(m, reg + 24, 32)}
    assert len(managers) == 22

    def owners(tag):
        return {m.rq(m.rq(v + 8)) for b in LinuxOracle.buckets(m, d.client + 16, 56)
                if m.rq(b) == tag for v in LinuxOracle.buckets(m, b + 8, 24)}

    # The only registered manager subscribed to Tick, TurnInfo and EntityRemoved.
    [bot] = managers & owners(0) & owners(43) & owners(14)
    assert unpack("<6Q", m.rd(bot, 48)) == (1, 5, 0, bot, d.q, reg)
    assert m.rq(bot + 72) == 0
    headers = {p: m.rd(p, 24) for p in managers}
    event = m.alloc(72)
    block = m.alloc(512)
    dead = m.alloc(8)
    m.wr(dead, pack("<Q", MASK))
    trace, pcs, output = [], {}, []

    def mark(label, pc):
        trace.append(label)
        pcs.setdefault(label, set()).add(pc)

    def enter(u, pc, size, _):
        at = pc - base
        if at in getters or at == register:
            ret = u.reg_read(a.UC_ARM64_REG_LR) if d.arm else m.rq(u.reg_read(SP))
            caller = ret - base - (4 if d.arm else 5)
            if path:
                # The release build also reaches add_computer_player via the GOT.
                if not d.arm and m.rd(ret - 6, 2) == b"\xff\x15":
                    caller = ret - 6
                    slot = ret + unpack("<i", m.rd(ret - 4, 4))[0]
                    assert m.rq(slot) == pc
                else:
                    op = next(md.disasm(m.rd(caller, 8), caller))
                    assert op.mnemonic in ("call", "bl") and op.operands[0].imm == at
                assert d.down <= caller < end
            else:
                assert caller == (call if at == get else site)
        if at in getters:
            live_getters.add(at)
            assert u.reg_read(d.args[0]) == weak
            mark("lookup", caller)
            if phase == "lookup":
                m.wr(event + 12, pack("<II", pid ^ U32, level ^ U32))
        elif at == unwrap:
            assert stop == "missing"
            mark("unwrap", at)
            borrow_stop(m, u.reg_read(d.args[0]))
        elif at == register:
            mark("register", caller)
            assert m.rq(bot) == 2 and m.rq(bot + 16) == MASK
            registered_args(d, u, bot, key, params)
        elif arch == "arm64" and at == 0x92FA0:
            mark("csel", at)
            assert next(md.disasm(m.rd(pc, size), at)).mnemonic == "csel"
        elif at == rng:
            mark("rng", at)
            assert m.rq(bot) == 2 and m.rq(bot + 16) == MASK
            assert rows() == inserted
            m.wr(block, pack("<QQ496x", 2, 1))
            u.reg_write(a.UC_ARM64_REG_X0 if d.arm else x.UC_X86_REG_RAX, block)
            d.ret(u)
        elif at in drops:
            assert u.reg_read(d.args[0]) == event
            mark("drop", at)
        else:
            insn = next(md.disasm(m.rd(pc, size), at))
            name = insn.reg_name(insn.operands[0].reg).upper()
            r = getattr(a, "UC_ARM64_REG_" + name) if d.arm else getattr(x, "UC_X86_REG_" + name)
            assert insn.mnemonic == "cmp" and u.reg_read(r) == level
            assert insn.operands[1].imm == comparisons[at]
            mark(comparisons[at], at)

    def access(u, kind, addr, size, value, _):
        at = u.reg_read(d.pc) - base
        if event <= addr < event + 72:
            assert kind == UC_MEM_READ
            if addr == event + 16 and phase == "level":
                m.wr(event + 12, pack("<I", pid ^ U32))
            mark((addr - event, size), at)
        elif addr == bot and kind != UC_MEM_READ:
            assert size == 8 and (value, m.rq(bot)) in ((2, 1), (1, 2))
            mark("retain" if value == 2 else "release", at)
        elif addr == bot + 16:
            assert size == 8
            if kind == UC_MEM_READ:
                mark("borrow" if m.rq(addr) != MASK else "locked", at)
            else:
                assert (m.rq(addr), value & MASK) in ((0, MASK), (MASK, 0))
                mark("take" if value else "give", at)
        elif addr == d.q + 16:
            assert size == 8 and (m.rq(addr), value & MASK) in ((0, MASK), (MASK, 0))
            mark("Q+" if value else "Q-", at)

    def rows():
        values = {unpack("<I", m.rd(p, 4))[0]: unpack("<4I", m.rd(p + 104, 16))
                  for p in LinuxOracle.buckets(m, bot + 48, 120)}
        assert len(values) == m.rq(bot + 72)
        return values

    drops = set()
    if path:
        drops = {pc for pc, n in m.names if n in {
            "core::ptr::drop_glue::<gw2_rebuild::graphwar_event::GraphwarEvent>",
            "core::ptr::drop_in_place::<gw2_rebuild::graphwar_event::GraphwarEvent>",
            "core::ptr::drop_in_place<gw2_rebuild::graphwar_event::GraphwarEvent>",
        }}
        assert drops
    live_getters = set()
    points = [*getters, *comparisons, register, rng, unwrap, *drops]
    if arch == "arm64":
        points.append(0x92FA0)
    for pc in points:
        m.uc.hook_add(UC_HOOK_CODE, enter, begin=base + pc, end=base + pc)
    for p, n in ((event, 72), (bot, 24)):
        m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, access, begin=p, end=p + n - 1)
    m.uc.hook_add(UC_HOOK_MEM_WRITE, access, begin=d.q + 16, end=d.q + 23)
    m.uc.ctl_flush_tb()
    inserted, queue, stops = {}, [], {}
    # "lookup" flips both values at lookup entry. "level" flips the ID
    # at the load of level, catching the earlier delayed ID read.
    cases = [(level, phase, None) for phase in ("plain", "lookup", "level") for level in LEVELS]
    cases += [(251, "plain", "missing"), (251, "plain", "busy")]
    for index, (level, phase, stop) in enumerate(cases):
        pid = 0x81234500 + index
        key = pid ^ U32 if previous and phase == "level" else pid
        tier = sum(level >= k for k in THRESHOLDS)
        lo, hi, elite, limit = TIERS[tier]
        assert lo <= level <= hi
        params = (level, elite, 5, limit)
        weak = dead if stop == "missing" else d.client + 64
        if stop == "busy":
            m.wr(bot + 16, pack("<Q", 1))
        if not stop:
            inserted[key] = params
            queue.extend([(59, key, b"Deep Thought"), (50, key, f"bot_{tier}".encode()),
                          (52, key, b"no_face"), (54, key, b"no_hat"), (66, key, None)])
        m.wr(event, pack("<QIII52x", TAG, 0xAABBCCDD, pid, level))
        trace.clear()
        try:
            m.invoke(d.down, event, d.client, weak)
        except Stop as exc:
            assert stop and exc.args[0] == REMOTE, exc.args
            line, col = exc.args[1:]
            assert line and col
            if not path:
                assert (line, col) == ((488, 108) if stop == "missing" else (536, 21))
            stops[stop] = (line, col)
        else:
            assert not stop
        order = immediates[::-1] if arch == "arm64" else immediates[:tier + 1]
        if previous:
            expected = [(0, 8), (16, 4), *order, (12, 4), "lookup"]
        else:
            expected = [(0, 8), (12, 4), (16, 4), "lookup"]
        if stop == "missing":
            expected.append("unwrap")
        else:
            expected.extend(["retain", *(() if previous else order), "borrow"])
            if arch == "arm64":
                expected.append("csel")
        if not stop:
            expected.extend(["take", "register", "rng"] + ["Q+", "Q-"] * 5 + ["locked", "give", "release"])
            if previous:
                expected.extend(["drop", (0, 8)])
        assert trace == expected, (arch, index, trace, expected)
        values = (pid if phase == "plain" else pid ^ U32, level ^ U32 if phase == "lookup" else level)
        assert m.rd(event + 12, 8) == pack("<II", *values)
        assert (m.rq(bot), m.rq(bot + 16)) == ((2, 1) if stop == "busy" else (1, 0))
        table = rows()
        assert table == inserted
        current = list(requests(d))
        assert current == queue, (current[-5:], queue[-5:])
        if not stop:
            assert headers == {p: m.rd(p, 24) for p in managers}
            assert m.rq(block) == 1
            output.append((table[key], current[-5:]))
    if not path:
        labels = ((0, 8), (12, 4), (16, 4), "lookup", *THRESHOLDS, "borrow", "take", "register", "give", "release")
        for label, addr in zip(labels, (*loads, call, *cmps, test, take, site, give, release), strict=True):
            assert pcs[label] == {addr}, (label, pcs[label], addr)
    assert len(live_getters) == len(pcs["lookup"]) == 1
    assert not d.outputs and not d.clocks and len(stops) == 2 and len(output) == 36
    print(" ".join(f"{label}=" + "/".join(map(hex, sorted(addresses))) for label, addresses in pcs.items()))
    print(len(output), "registrations,", len(queue), "requests,", stops, "first level control ID", hex(output[24][1][0][1]))
    return output


def main():
    parser = ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", required=True)
    parser.add_argument("--previous", type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("requires assertions")
    players = player_elf_machines(args.player, args.previous)
    truth = run("linux")
    for arch in ("android", "windows"):
        result = run(arch)
        assert result == truth
        collect()
    images = slices()
    assert set(images) == {"x86_64", "arm64"}
    for arch, data in images.items():
        result = run(arch, image=Mach(arch, data, extra_crates=EXTRA))
        assert result == truth
        collect()
    for path, machine in players.items():
        previous = path in args.previous
        result = run("android" if machine == 183 else "linux", path=path, previous=previous)
        if previous:
            # Require the mismatch, including all five emitted IDs.
            assert result[:24] == truth[:24]
            for (entry, requests_old), (row, requests_now) in zip(result[24:], truth[24:], strict=True):
                assert entry == row
                assert requests_old == [(tag, key ^ U32, data) for tag, key, data in requests_now]
        else:
            assert result == truth
        collect()
    print(f"PASS originals=5 players={len(args.player)} previous={len(args.previous)}")


if __name__ == "__main__":
    main()
