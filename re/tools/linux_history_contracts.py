#!/usr/bin/env python3
"""History-only, isolated ABI witnesses. The guest never calls host libc, Godot or Steam."""

import re
import struct

from capstone import CS_ARCH_X86, CS_GRP_CALL, CS_MODE_64, Cs
from capstone.x86_const import X86_OP_IMM, X86_OP_MEM, X86_REG_RIP
from linux_history_names import LINUX, MIDDLE, OLD, check, command, pinned
from unicorn import UC_ARCH_X86, UC_HOOK_CODE, UC_MODE_64, Uc
from unicorn.x86_const import (
    UC_X86_REG_RAX as AX,
)
from unicorn.x86_const import (
    UC_X86_REG_RDI as DI,
)
from unicorn.x86_const import (
    UC_X86_REG_RDX as DX,
)
from unicorn.x86_const import (
    UC_X86_REG_RIP as IP,
)
from unicorn.x86_const import (
    UC_X86_REG_RSI as SI,
)
from unicorn.x86_const import (
    UC_X86_REG_RSP as SP,
)

STOP = 0x1600000
STACK = 0x180FFF8
STUB = STOP + 32
PTR = STOP + 0x1000
CS = Cs(CS_ARCH_X86, CS_MODE_64)
CS.detail = True


def word(n):
    return struct.pack("<Q", n & ((1 << 64) - 1))


def code(image, va, n):
    body = image[va : va + n]
    inst = list(CS.disasm(body, va))
    check(sum(i.size for i in inst) == n, (va, n))
    return inst


def relative(i):
    memory = [op for op in i.operands if op.type == X86_OP_MEM and op.mem.base == X86_REG_RIP]
    if memory:
        return i.address + i.size + i.disp
    if i.group(CS_GRP_CALL) and i.operands[0].type == X86_OP_IMM:
        return i.operands[0].imm


def normalized(inst):
    out = bytearray()
    for i in inst:
        b = bytearray(i.bytes)
        if relative(i) is not None:
            if i.disp_size:
                start, width = i.disp_offset, i.disp_size
            else:
                start, width = i.imm_offset, i.imm_size
            check(width == 4, (hex(i.address), width))
            b[start : start + width] = bytes(width)
        out.extend(b)
    return bytes(out)


class Guest:
    """Map PT_LOAD and R_X86_64_RELATIVE at guest base 0, model the one signal import."""

    def __init__(self, path):
        pinned(path)
        data = path.read_bytes()
        img = bytearray(0xB00000)
        p = struct.unpack_from("<Q", data, 32)[0]
        step, count = struct.unpack_from("<HH", data, 54)
        for i in range(count):
            kind, _, off, va, _, n, mem = struct.unpack_from("<IIQQQQQ", data, p + step * i)
            if kind == 1:
                check(va + mem < len(img), (path, va))
                img[va : va + n] = data[off : off + n]
        rels = command("readelf", "-rW", path)
        for addr, dest in re.findall(
            r"^([a-f0-9]+)\s+\S+\s+R_X86_64_RELATIVE\s+([0-9a-f]+)$", rels, re.M
        ):
            struct.pack_into("<Q", img, int(addr, 16), int(dest, 16))
        (self.signal,) = [
            int(x, 16)
            for x in re.findall(
                r"^(\w+)\s+\S+\s+R_X86_64_GLOB_DAT\s+0+\s+signal@GLIBC_2\.2\.5 ", rels, re.M
            )
        ]
        struct.pack_into("<Q", img, self.signal, STUB)
        self.image = bytes(img)
        self.u = Uc(UC_ARCH_X86, UC_MODE_64)
        self.u.mem_map(0, len(img))
        self.u.mem_write(0, self.image)
        self.u.mem_map(STOP, 0x210000)
        self.hooks = {}
        self.u.hook_add(UC_HOOK_CODE, self.dispatch)

    def dispatch(self, u, address, size, user):
        if address in self.hooks:
            sp = u.reg_read(SP)
            check(sp % 16 == 8, f"unaligned call {address:x}")
            value = self.hooks[address](u.reg_read(DI), u.reg_read(SI), u.reg_read(DX))
            u.reg_write(AX, value or 0)
            u.reg_write(IP, self.readq(sp))
            u.reg_write(SP, sp + 8)

    def readq(self, p):
        return int.from_bytes(self.u.mem_read(p, 8), "little")

    def run(self, entry, a=0, b=0, c=0, *, end=STOP):
        for reg, val in zip((DI, SI, DX, SP), (a, b, c, STACK)):
            self.u.reg_write(reg, val)
        self.u.mem_write(STACK, word(STOP))
        self.u.emu_start(entry, end, count=500)
        check(self.u.reg_read(IP) == end, f"guest did not reach 0x{end:x}")


def abi(path, ready, body, n, printer, capture, fmt):
    g = Guest(path)
    check(f"pc={body:016x}..{body + n:016x}" in command("readelf", "-wf", path), "missing handler FDE")
    entry = ready + 0x1B
    code1 = code(g.image, entry, 36)
    code2 = code(g.image, body, n)
    check([relative(i) for i in code1[:2]] == [body, g.signal], "registration address")
    for reply in (0, body, 0xFFFF_FFFF_FFFF_FFFF):
        calls = []

        def install(sig, addr, unused):
            calls.append((sig, addr))
            return reply

        g.hooks = {STUB: install}
        g.run(ready, PTR, end=entry + 36)
        check(calls == [(10, body), (12, body)], calls)
    for num in (10, 12, 0xFFFF_FFF9):
        events = []

        def trace(ptr, unused1, unused2):
            events.append(("capture", ptr))
            g.u.mem_write(ptr, word(0))  # model a result without a heap allocation
            return ptr

        def output(arg, arg2, unused):
            idx = 0 if not events else 1
            prefix = (b"Signal ", b"Backtrace: ")[idx]
            if path == OLD:
                pieces, np, params, na = struct.unpack("<4Q", g.u.mem_read(arg, 32))
                check((np, na) == (2, 1), (np, na))
                left, nl, right, nr = struct.unpack("<4Q", g.u.mem_read(pieces, 32))
                check(g.u.mem_read(left, nl) == prefix and g.u.mem_read(right, nr) == b"\n", "pieces")
            else:
                template = bytes([len(prefix)]) + prefix + b"\xc0\x01\x0a\0"
                check(g.u.mem_read(arg, len(template)) == template, "fmt template")
                params = arg2
            pointer, function = struct.unpack("<2Q", g.u.mem_read(params, 16))
            check(function == fmt[idx], "argument formatter")
            if not idx:
                check(int.from_bytes(g.u.mem_read(pointer, 4), "little") == num, "signal value")
            else:
                check(len(events) == 2 and events[1] == ("capture", pointer), "trace address")
            events.append(("print", prefix))

        g.hooks = {printer: output, capture: trace}
        g.run(body, num)
        check([x[0] for x in events] == ["print", "capture", "print"], events)
    print(
        path.parent.name,
        "ready",
        hex(ready),
        "handler",
        hex(body),
        n,
        "B",
        "3 registration pairs, 3 callback traces",
    )
    return g, normalized(code1), normalized(code2)


def join(g):
    # Only the two lookups are replaced. The old method borrows its own backend,
    # branches on presence/hits, copies the result and releases the borrow.
    backend = PTR
    key, result, record = PTR + 0x500, PTR + 0x600, PTR + 0x700
    u = g.u
    check((g.readq(0x8695A0), g.readq(0x866588)) == (0x103020, 0x1E78A0), "room lookups")
    for a in ("absent", "miss", "hit"):
        for b in ("absent", "miss", "hit"):
            u.mem_write(backend, bytes(0x480))
            u.mem_write(result, 64 * b"\xa5")
            u.mem_write(backend + 0x10, word(2))  # existing shared borrows
            u.mem_write(backend + 0xF8, word(0x8000_0000_0000_0001 if a == "absent" else 0))
            u.mem_write(backend + 0x210, word(0 if b == "absent" else 0xDEAD))
            calls = []

            def lookup(kind, offset, answer):
                def call(this, addr, unused):
                    check(this == backend + offset and addr == key, "lookup receiver or key")
                    check(g.readq(backend + 0x10) == 3, "shared borrow not held")
                    calls.append(kind)
                    if answer == "hit":
                        u.mem_write(record + 0x18, bytes([kind, 0]) + bytes(range(kind, kind + 30)))
                        return record
                    return 0

                return call

            g.hooks = {0x103020: lookup(0, 0xF8, a), 0x1E78A0: lookup(1, 0x210, b)}
            g.run(0x1C6680, result, backend, key)
            expected = ([0] if a != "absent" else []) + ([1] if a != "hit" and b != "absent" else [])
            check(calls == expected and g.readq(backend + 0x10) == 2, (a, b, calls))
            tag = 0 if a == "hit" else (1 if b == "hit" else 2)
            data = bytes([tag, 0])
            if tag != 2:
                data += bytes(range(tag, tag + 30))
            check(u.mem_read(result, 64) == data + bytes([0xA5]) * (64 - len(data)), (a, b, tag))
    print("Historical get_join_address: 9/9 lookup order, shared borrow count, result bytes")


def animation(g):
    u = g.u
    times = iter(((41, 123456789), (42, 765432100)))
    calls = []

    def now(*args):
        sec, ns = next(times)
        u.reg_write(DX, ns)
        calls.append("now")
        return sec

    def base(result, ptr, unused):
        check(ptr == PTR, "base_mut receiver")
        u.mem_write(result, bytes(40))
        calls.append("base")

    def noop(*args):
        return 0

    def redraw(*args):
        calls.append("redraw")

    def release(*args):
        calls.append("drop")

    u.mem_write(PTR, bytes(32))
    g.hooks = {
        0x5BFFF0: now,
        0x1ABB50: base,
        0x565A40: noop,
        0x581B60: noop,
        0x592240: noop,
        0x56B240: redraw,
        0x117900: release,
    }
    for label, t, n in (
        ("start", 41, 123456789),
        ("start", 42, 765432100),
        ("stop", 42, 10**9),
        ("stop", 42, 10**9),
    ):
        calls.clear()
        g.run(0x1B6540 if label == "start" else 0x1B65F0, PTR)
        check(list(struct.unpack("<QI", u.mem_read(PTR + 16, 12))) == [t, n], label)
        check(calls == (["now"] if label == "start" else []) + ["base", "redraw", "drop"], calls)
    print("Historical animation: 2 restarts + 2 stops, one redraw request each")


def old_links(g):
    # Require actual .symtab names, not nearest-name objdump labels.
    symbols = command("nm", "-n", "--defined-only", OLD)
    names = {}
    for line in command("c++filt", "-s", "rust", data=symbols).splitlines():
        addr, kind, name = line.split(" ", 2)
        names.setdefault(int(addr, 16), set()).add(re.sub(r"::h[0-9a-f]{16}$", "", name))
    for va, suffix in (
        (0x1BE190, "INode>::ready"),
        (0x1E9780, "graphwarrust::backtracer::handle_interrupt"),
        (0x5EFA30, "impl core::fmt::Display for i32>::fmt"),
        (0x5B9410, "<std::backtrace::Backtrace as core::fmt::Display>::fmt"),
        (0x5BC060, "std::io::stdio::_print"),
        (0x5B9110, "std::backtrace::Backtrace::force_capture"),
        (0x103020, "GraphwarLanBroadcasterV6::get_game_info"),
        (0x1E78A0, "GraphwarServerBrokerHandler::get_game_info"),
        (0x1C6680, "GraphwarLanVBox::get_join_address"),
        (0x1B6540, "GraphwarLongPressAnimation::start"),
        (0x1B65F0, "GraphwarLongPressAnimation::stop"),
        (0x56B240, "CanvasItem::queue_redraw"),
        (0x5BFFF0, "std::time::Instant::now"),
        (0x56D530, "CanvasItem::draw_set_transform_full"),
        (0x86A010, "GraphwarIdMaker::get_unique_id::CURRENT_ID"),
        (0x195210, "GraphwarDrawUtil::set_plane_transform"),
        (0x1DCB90, "GraphwarTurnManager::initialize_turns"),
    ):
        check(any(n.endswith(suffix) for n in names[va]), (hex(va), names[va]))
    check(g.u.mem_read(0x86A010, 4) == b"\1\0\0\0", "initial value of CURRENT_ID")
    for site, callee in (
        (0x1C6756, 0x1C6680),
        (0x150BFB, 0x1B6540),
        (0xFB7A4, 0x1B65F0),
        (0xFBD97, 0x1B65F0),
        (0x1246B2, 0x195210),
        (0x126DFE, 0x195210),
        (0x14E917, 0x195210),
        (0x1952BF, 0x194C60),
        (0x1A4624, 0x1DCB90),
        (0x1238BB, 0x8B440),
        (0x22429A, 0x9CB60),
        (0x1E84C7, 0x9C150),
    ):
        (inst,) = code(g.image, site, 5)
        check(relative(inst) == callee and inst.group(CS_GRP_CALL), (site, callee))
    for site, callee in (
        (0x19535E, 0x56D530),
        (0x1E97E7, 0x5B9110),
        (0x1B6548, 0x5BFFF0),
        (0x1B65B6, 0x56B240),
        (0x1B665D, 0x56B240),
    ):
        (inst,) = code(g.image, site, 6)
        check(g.readq(relative(inst)) == callee and inst.group(CS_GRP_CALL), (site, callee))
    for target, module, loc in (
        (0x8B440, "effect_drawer", (459, 18)),
        (0x9CB60, "graphwar_event_handler", (445, 17)),
        (0x9C150, "graphwar_server_broker_handler", (114, 22)),
        (0x9BF90, "graphwar_target_manager", (84, 18)),
    ):
        _, load, call = code(g.image, target, 14)
        check(relative(call) == 0x868F70 and g.readq(relative(call)) == 0xB0AA0, "panic slot")
        name, size, line, col = struct.unpack_from("<QQII", g.image, relative(load))
        check(
            g.image[name : name + size].decode() == f"src/{module}.rs" and (line, col) == loc,
            (target, module, loc),
        )
        print(hex(target), module, loc)


def main():
    g, x, _ = abi(OLD, 0x1BE190, 0x1E9780, 242, 0x5BC060, 0x5B9110, (0x5EFA30, 0x5B9410))
    _, y, a = abi(MIDDLE, 0x493790, 0x468450, 155, 0x8F86F0, 0x8EAF10, (0x91EE80, 0x8FEAA0))
    _, z, b = abi(LINUX, 0x3A2E10, 0x4B9490, 155, 0x906630, 0x8F8BC0, (0x92E2C0, 0x90CF00))
    check(x == y == z and a == b, "normalized registrations or 2026 handlers differ")
    print("Normalized registration", len(x), "B x3; normalized 2026 callback", len(a), "B x2")
    old_links(g)
    join(g)
    animation(g)


if __name__ == "__main__":
    main()
