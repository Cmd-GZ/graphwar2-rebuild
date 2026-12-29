#!/usr/bin/env python3
"""Follow the two skin copies on add_soldier_to_player in four 2.0.60 images.

Supply module lookups and empty tables. Seed the player's skin through the
real setter. For the busy branch leave an additional shared borrow outstanding
and enter the image's own LSDA cleanup with an artificial exception token.
Stop at _Unwind_Resume. The three content changes are synthetic controls.
"""

from struct import pack, unpack, iter_unpack
import re
import subprocess

from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE
from unicorn import arm64_const as a, x86_const as x

from entity_setup_platforms import (
    sites,
    MachMachine,
    WindowsMachine,
    AndroidOracle,
    hook_registry,
    string,
    event,
    buckets,
)
from macos_symbols import images
from v3_gap_b6_backend_drop import parse_lsda, parse_elf_eh_frame


def machines():
    for image in images().values():
        yield (
            image.arch,
            MachMachine(image, lse=True),
            image.one(
                "<graphwarrust::graphwar_event_queue::GraphwarEventQueue>::add_event"
            ),
        )
    yield "Android", AndroidOracle(), 0x3D7A40
    yield "Windows", WindowsMachine(), 0x18018C9C0


# add entry; first clone, shared release, second clone, check, acquire, setter,
# borrow panic; clone, setter and panic targets, plus cleanup landing address.
# fmt: off
LOC = {
    "Windows": (0x180059B60, 0x180059DFC, 0x180059E23, 0x180059E39, 0x180059E4D, 0x180059E5D, 0x180059E7F,
                0x18005A2DF, 0x1813535D0, 0x180102AA0, 0x18135F430, 0x18005A364),
    "Android": (0x4AAAB4, 0x4AAD8C, 0x4AADB4, 0x4AADC4, 0x4AADD0, 0x4AADE4, 0x4AADF8,
                0x4AB394, 0x82FDA8, 0x49DD00, 0x836C70, 0x4AB4A8),
    "arm64":   (0x8B8C8, 0x8BBAC, 0x8BBCC, 0x8BBE0, 0x8BBEC, 0x8BBFC, 0x8BC14,
                0x8C1A0, 0x4A9724, 0x32AEC, 0x4E2A2C, 0x8C2A4),
    "x86_64":  (0x185290, 0x18558F, 0x1855BE, 0x1855D6, 0x1855ED, 0x1855FF, 0x185629,
                0x185BD3, 0x571160, 0x82E20, 0x5B1B60, 0x185CA0),
}
# fmt: on
MASK = 2**64 - 1
MARK = 0x12345678


class End(Exception):
    pass


def unwind(m, entry, panic_site):
    # Read the call-site map before transferring the mock exception.
    if isinstance(m, MachMachine):
        raw = subprocess.check_output(
            ["llvm-objdump", "--macho", "--unwind-info", "--indirect-symbols", "-"],
            input=m.image.data,
        ).decode()
        [lsda] = [
            int(b, 16)
            for a, b in re.findall(r"function offset=(0x\w+), LSDA offset=(0x\w+)", raw)
            if int(a, 16) == entry
        ]

        def stub(n):
            return int(re.search(r"^0x(\w+)\s+\d+ " + n + "$", raw, re.M)[1], 16)

        resume, free = stub("__Unwind_Resume"), stub("_free")
    elif isinstance(m, WindowsMachine):
        base = m.pe.image_base
        [pdata] = [s for s in m.pe.sections if s["name"] == ".pdata"]
        [u] = [
            base + v
            for a, _, v in iter_unpack(
                "<III", m.pe.read(pdata["vaddr"], pdata["vsize"])
            )
            if base + a == entry
        ]
        assert m.rd(u, 1) == b"\x19"
        handler = u + 4 + 4 * ((m.rd(u + 2, 1)[0] + 1) // 2)
        assert any(
            "rust_eh_personality" in name
            for name in m.text[base + int.from_bytes(m.rd(handler, 4), "little")]
        )
        lsda = handler + 4
        resume, free = 0x1813746C0, m.allocator_site("dealloc")
    else:
        sec = m.secmap[".eh_frame"]
        _, _, lsda = parse_elf_eh_frame(m.data, sec["off"], sec["size"], sec["va"])[
            entry
        ]
        resume, free = 0x840BF4, 0x4D93F4
    [(pad, action)] = [
        (p, f)
        for a, b, p, f in parse_lsda(m.rd(lsda, 4096), entry, lsda)
        if a <= panic_site < b
    ]
    assert pad and not action
    return pad, resume, free


def probe(name, m, push):
    arm = name in ("Android", "arm64")
    win = name == "Windows"
    mac = isinstance(m, MachMachine)
    pc = a.UC_ARM64_REG_PC if arm else x.UC_X86_REG_RIP
    args = (
        (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1, a.UC_ARM64_REG_X2)
        if arm
        else m.ARGS[:3]
        if win
        else m.args[:3]
    )
    (
        entry,
        first,
        give,
        second,
        test,
        lock,
        put,
        panic,
        cloner,
        setter,
        error,
        landing,
    ) = LOC[name]
    pad, resume, free = unwind(m, entry, panic)
    assert pad == landing
    size_t = 4 if arm else 5
    for ip, target in [
        (first, cloner),
        (second, cloner),
        (put, setter),
        (panic, error),
    ]:
        if arm:
            assert m.rd(ip, 4) == pack(
                "<I", 0x94000000 | ((target - ip) // 4 & 0x3FFFFFF)
            )
        else:
            assert m.rd(ip, 5) == b"\xe8" + pack("<i", target - ip - 5)
    active = False

    def register(u, addr, *_):
        if not active:
            return
        r = u.reg_read
        if addr == free:
            # Dropping a copied string precedes dropping the manager handles.
            assert [m.rq(rc) for rc in refs[:4]] == [2] * 4
            freed.append(r(args[0]))
            returns.append(r(a.UC_ARM64_REG_LR) if arm else m.rq(r(x.UC_X86_REG_RSP)))
            trace.append(("free", m.rq(borrow)))
        elif addr == resume:
            assert r(args[0]) == MARK
            trace.append("resume")
            raise End()
        elif addr in (first, second):
            src = r(args[0] if arm else args[1])
            assert m.rq(src + 8) == copies[-1]
            trace.append(("copy", m.rq(borrow)))
            if addr == first and busy:
                # Keep an extra reader across the ordinary shared release.
                assert m.rq(borrow) == 1
                m.wq(borrow, 2)
            out.append(r(a.UC_ARM64_REG_X8 if arm else args[0]))
        elif addr == put:
            assert r(args[0]) == refs[2] + 24 and r(args[1]) & 0xFFFFFFFF == 310
            assert m.rq(r(args[2]) + 8) == copies[2]
            trace.append(("put", m.rq(borrow)))
        elif addr == panic:
            p, n, line, col = unpack("<QQII", m.rd(r(args[0]), 24))
            assert (
                n == len(b"src/graphwar_game_state_manager.rs")
                and m.rd(p, n) == b"src/graphwar_game_state_manager.rs"
            )
            assert (line, col) == (518, 34)
            trace.append(("panic", m.rq(borrow)))
            u.reg_write(a.UC_ARM64_REG_X0 if arm else x.UC_X86_REG_RAX, MARK)
            u.reg_write(a.UC_ARM64_REG_X1 if arm else x.UC_X86_REG_RDX, 0)
            u.reg_write(pc, pad)
        else:
            assert addr in (first + size_t, second + size_t)
            cap, p, n = unpack("<3Q", m.rd(out.pop(), 24))
            assert cap == n == len(text) and m.rd(p, n) == text
            assert (p > 1 and p not in copies) if n else (p == 1)
            copies.append(p)
            if (len(copies) == 2 and change == 0) or (
                len(copies) == 3 and change in (1, 2)
            ):
                m.wr(copies[change], b"new_")

    for ip in (
        first,
        second,
        first + size_t,
        second + size_t,
        put,
        panic,
        free,
        resume,
    ):
        m.uc.hook_add(UC_HOOK_CODE, register, begin=ip, end=ip)
    entries, slots, counter = sites(m, push)
    assert entries["add"] == entry
    root, q, buf = (m.alloc(n) for n in (296, 88, 64 * 72))
    refs = [m.alloc(208) for _ in slots]
    borrow = refs[2] + 16

    def access(u, op, p, n, val, kind):
        ip = u.reg_read(pc)
        if active and (
            (kind == "read" and ip == test) or (kind == "write" and ip in (give, lock))
        ):
            assert n == 8 and p == borrow
            trace.append((kind, val & MASK if kind == "write" else m.rq(p)))

    for typ, label in [(UC_HOOK_MEM_WRITE, "write"), (UC_HOOK_MEM_READ, "read")]:
        m.uc.hook_add(typ, access, label, begin=borrow, end=borrow + 7)
    seen = []
    hook_registry(m, slots, root, refs, arm, seen)
    cases = [(None, False, None)]
    cases.extend(
        (s, b, None) for s in (b"", b"fox\0skin", b"bot_gold") for b in (False, True)
    )
    # Change only the source, retained copy or setter copy after cloning.
    cases.extend((b"bot_gold", False, i) for i in range(3))
    for text, busy, change in cases:
        seen.clear()
        m.wr(root, bytes(296))
        m.wr(root + 144, pack("<3Q", 8, m.alloc(32), 0))
        m.wq(root + 216, q)
        m.wr(counter, pack("<I", 310))
        m.wr(q, pack("<11Q", 7, 1, 0, 64, buf, 0, 0, 0, 8, 0, 0))
        for rc in refs:
            m.wr(rc, pack("<6Q", 1, 4, 0, rc, q, 0))
        team = m.alloc(96)
        m.wr(team, pack("<2Q", 2, 1))
        m.wq(refs[1] + 48, team)
        graphics = refs[2] + 48
        for table, width in [
            (refs[0] + 48, 8),
            (refs[3] + 48, 8),
            (team + (32 if mac else 24), 8),
            *((graphics + i * 48, 32) for i in range(3)),
        ]:
            ctrl = m.alloc(32 * width + 48) + 32 * width
            m.wr(ctrl, b"\xff" * 48)
            m.wr(table, pack("<6Q", ctrl, 31, 28, 0, 11, 22))
        copies = []
        if text is not None:
            ptr = m.alloc(len(text) + 12)
            m.wr(ptr, text + b"!" * 12)
            src = m.alloc(24)
            m.wr(src, pack("<3Q", len(text) + 12, ptr, len(text)))
            m.invoke(setter, refs[2] + 24, 47, src)
            m.wq(q + 48, 0)
            copies.append(ptr)
        out, freed, returns, trace = [], [], [], []
        active = True
        try:
            m.invoke(entry, root, 47)
            assert not busy
        except End:
            assert busy
        finally:
            active = False
        assert seen == [0, 1, 2, 3] and all(m.rq(rc) == 1 for rc in refs)
        assert m.rq(borrow) == int(busy)
        expected = [dict(SoldierInfo=dict(soldier_id=310, player_id=47))]
        skin = buckets(m, graphics, 32)
        assert set(buckets(m, refs[0] + 48)) == {310}
        assert m.rq(q + 16) == 0 and m.rq(q + 40) == 0
        if text is not None:
            assert len(copies) == 3 and m.rq(skin[47] + 16) == ptr
            assert string(m, skin[47] + 8) == (
                "new_gold" if change == 0 else text.decode()
            )
            b = int(busy)
            start = [("copy", 1), ("write", b), ("copy", b), ("read", b)]
            finish = [("panic", 1)] if busy else [("write", MASK), ("put", MASK)]
            lifetime = (copies[:0:-1] if busy else [copies[1]]) if text else []
            finish += [("free", b)] * len(lifetime)
            if busy:
                finish.append("resume")
                assert set(skin) == {47}
            else:
                assert set(skin) == {47, 310}
                value = "new_gold" if change == 2 else text.decode()
                assert (
                    m.rq(skin[310] + 16) == copies[2]
                    and string(m, skin[310] + 8) == value
                )
                expected.append(
                    dict(SkinGraphicsInfo=dict(entity_id=310, graphics_str=value))
                )
            assert freed == lifetime and trace == start + finish, (trace, freed)
        else:
            assert not skin and not freed and not trace
        if not busy:
            ash = text and text.startswith(b"bot_") and change != 1
            effect = "AshEffect" if ash else "DeathEffect"
            expected.append(
                dict(EntityEffectInfo=dict(entity_id=310, effect_type=effect))
            )
        assert m.rq(q + 48) == len(expected)
        assert [event(m, buf + i * 72) for i in range(len(expected))] == expected
        if text == b"bot_gold" and change is None:
            print(
                name,
                "busy" if busy else "ready",
                "pad",
                hex(pad) if busy else "-",
                "free returns",
                *(hex(i) for i in returns),
            )
    print(name, "PASS", len(cases), "cases")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("assertions required")
    for n, m, p in machines():
        probe(n, m, p)
