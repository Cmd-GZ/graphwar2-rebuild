"""Windows 2.0.60 replay and event Result cleanups, using the local GNU DLL.

Run a single load_game loop fragment, not the filesystem or decompressor.
Guest-only transfers to Rust landing pads stop before _Unwind_Resume.
"""

import argparse
import json
import struct

from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from unicorn import UC_HOOK_CODE, x86_const as x

from v3_gap_b6_backend_drop import parse_lsda
from windows_machine import WindowsMachine, _require as check
from windows_pe_check import ROOT


LOAD, FROM, VISITOR, INFO, EVENT = 0x18F690, 0x1390, 0x1C5C0, 0x18CB40, 0x1A78C0
INNER, OUTER, PLAIN = 0x2BA0, 0x1A2230, 0x1AEDB0
DROP_ERROR, FREE, RESUME = 0x2CA0, 0x1E3160, 0x13746C0
ERR, TOKEN = (1 << 63) + 74, 0x17A3B
# call -> cleanup, then Result drop call
CLOSING = {0x1CACD: (0x1D1A5, 0x1D1AD), 0x1CBE3: (0x1D196, 0x1D19E)}
LOGGING = {0x1A79FA: 0x48B850, 0x1A7A2C: 0x1352E60, 0x1A7A73: 0x1313150}
FORMULA = b'{"FunctionInfo":{"owner_id":7,"function":"abc","corrected_function":"test"}}'
BAD = b'"TickRequest"'


def pair(event):
    return b"[" + event + b",12]", b'{"tick":11,"event":' + event + b"}"


def static(m):
    base = m.pe.image_base

    def symbol(pc, needle):
        check(any(needle in n for n in m.text[base + pc]), ("COFF", hex(pc), needle))

    def results(owner):
        needle = (
            "drop_in_place$LT$core..result..Result$LT$graphwarrust.."
            + owner
            + "$C$serde_json..error..Error$GT$$GT$17h"
        )
        return sorted(pc - base for pc, names in m.text.items() for n in names if needle in n)

    check(results("graphwar_game_recorder..EventInfo") == [INNER, OUTER], "EventInfo instances")
    check(results("graphwar_event..GraphwarEvent") == [PLAIN], "GraphwarEvent instance")
    m.method(("graphwar_replay_reader", "GraphwarReplayReader"), "load_game", LOAD)
    m.method(("graphwar_event", "GraphwarEvent"), "deserialize", EVENT)
    symbol(INFO, "graphwar_game_recorder..EventInfo$GT$11deserialize17h")
    symbol(FROM, "serde_json2de10from_trait17h")
    symbol(VISITOR, "18deserialize_struct17h")
    symbol(DROP_ERROR, "drop_in_place$LT$serde_json..error..ErrorCode$GT$17h")
    symbol(0x26A0, "7end_seq17h")
    symbol(0x25F0, "7end_map17h")
    for pc in (0x1A2620, 0x1AF230):
        symbol(pc, "drop_in_place$LT$graphwarrust..graphwar_event..GraphwarEvent$GT$17h")
    for pc in (0x1A2410, 0x1AEF50):
        symbol(pc, "drop_in_place$LT$std..io..error..Error$GT$17h")
    symbol(FREE, "___rust_dealloc")
    symbol(RESUME, "_Unwind_Resume")
    symbol(0x135F7A1, "16panic_in_cleanup")

    (pdata,) = [s for s in m.pe.sections if s["name"] == ".pdata"]
    directory = m.pe.read(pdata["vaddr"], pdata["vsize"])
    spans = {p: (end, unwind) for p, end, unwind in struct.iter_unpack("<III", directory)}
    dis = Cs(CS_ARCH_X86, CS_MODE_64)
    expected = {LOAD: 2315, FROM: 378, VISITOR: 3075, INFO: 56, EVENT: 639, INNER: 101, OUTER: 142, PLAIN: 142}
    calls = {}
    for start, n in expected.items():
        check(spans[start][0] == start + n, ("extent", hex(start)))
        code = list(dis.disasm_lite(m.rd(base + start, n), start))
        check(sum(row[1] for row in code) == n, "partial decode")
        calls[start] = {p: int(a, 16) for p, _, op, a in code if op == "call" and a.startswith("0x")}

    # Both monomorphizations have the same body once their six resolved rel32 fields are removed.
    def shape(pc, drop_event, drop_io):
        code = bytearray(m.rd(base + pc, 142))
        for offset, target in [
            (0x3A, FREE),
            (0x47, drop_event),
            (0x50, drop_io),
            (0x69, FREE),
            (0x7F, FREE),
            (0x87, RESUME),
        ]:
            site = offset + 1
            check(code[offset] == (0xE9 if offset in (0x47, 0x69) else 0xE8), "cleanup instruction")
            check(pc + site + 4 + struct.unpack_from("<i", code, site)[0] == target, "cleanup target")
            code[site : site + 4] = bytes(4)
        return code

    check(shape(OUTER, 0x1A2620, 0x1A2410) == shape(PLAIN, 0x1AF230, 0x1AEF50), "normalized drops")
    expected_calls = {
        LOAD: {0x18FC06: FROM, 0x18FB23: OUTER},
        FROM: {0x13D2: VISITOR},
        INFO: {0x18CB6A: VISITOR},
        VISITOR: {
            0x1CACD: 0x26A0,
            0x1CBE3: 0x25F0,
            0x1D19E: INNER,
            0x1D1AD: INNER,
            0x1D1B5: RESUME,
            0x1D1BC: 0x135F7A1,
        },
        EVENT: {**LOGGING, 0x1A7A9A: PLAIN, 0x1A7B0A: PLAIN, 0x1A7B38: RESUME, 0x1A7B11: 0x135F7A1},
        INNER: {0x2BBC: DROP_ERROR},
    }
    for start, edges in expected_calls.items():
        check(edges.items() <= calls[start].items(), ("call targets", hex(start)))
        check(
            {p for p, t in calls[start].items() if t in (INNER, OUTER, PLAIN)} <= set(edges),
            "extra Result call",
        )

    def pads(start, wanted):
        u = spans[start][1]
        check(m.pe.read(u, 1) == b"\x19", "expected unwind v1 with handler")
        handler = u + 4 + 4 * ((m.pe.read(u + 2, 1)[0] + 1) // 2)
        symbol(struct.unpack("<I", m.pe.read(handler, 4))[0], "rust_eh_personality")
        lsda = handler + 4
        rows = parse_lsda(m.pe.read(lsda, 512), start, lsda)
        for pc, pair in wanted.items():
            check([(lp, action) for a, b, lp, action in rows if a <= pc < b] == [pair], ("LSDA", hex(pc)))

    pads(
        VISITOR,
        {**{p: (lp, 0) for p, (lp, _) in CLOSING.items()}, 0x1D19E: (0x1D1BC, 1), 0x1D1AD: (0x1D1BC, 1)},
    )
    pads(EVENT, {0x1A79FA: (0x1A7B02, 0), 0x1A7A73: (0x1A7AE3, 0), 0x1A7B0A: (0x1A7B11, 1)})


def exercise(m):
    base, uc = m.pe.image_base, m.uc
    st, out, text, vec = m.SP - 8, m.alloc(80), m.alloc(24), m.alloc(160)
    slot = st + 0x208
    drops, frees, logging = [], [], []
    reg = uc.reg_read
    entry = landing = None

    def observe(cpu, address, _size, _):
        pc = address - base
        sp = reg(x.UC_X86_REG_RSP)
        arg = reg(x.UC_X86_REG_RCX)
        if pc == FREE:
            frees.append((reg(x.UC_X86_REG_RDX), reg(x.UC_X86_REG_R8)))
        elif pc in (INNER, OUTER, PLAIN):
            drops.append((pc, m.rq(sp) - base - 5, arg - sp, m.rq(arg)))
        elif pc == entry:
            cpu.reg_write(x.UC_X86_REG_RAX, TOKEN)
            cpu.reg_write(x.UC_X86_REG_RIP, base + landing)
        elif pc in LOGGING:
            # Only stub these call sites. serde_json also uses format_inner.
            logging.append(pc)
            if pc == 0x1A7A2C:
                m.wr(arg, struct.pack("<QQQ", 0, 1, 0))
            cpu.reg_write(x.UC_X86_REG_RIP, address + 5)

    for rva in [FREE, INNER, OUTER, PLAIN, *CLOSING, *LOGGING]:
        uc.hook_add(UC_HOOK_CODE, observe, begin=base + rva, end=base + rva)
    blocks = m.memory_imports()

    def run(body, replay, transfer=(None, None)):
        nonlocal entry, landing
        entry, landing = transfer
        drops.clear()
        frees.clear()
        logging.clear()
        ptr = m.alloc(len(body))
        m.wr(ptr, body)
        m.wr(out, b"\xa5" * 80)
        m.wr(st - 4096, b"\xa5" * 5120)
        if replay:
            # Start at load_game+0x570 with a Vec holding one element and one free slot.
            m.wr(text, struct.pack("<QQQ", ptr, len(body), 0))
            m.wr(vec, b"\xff" * 160)
            m.wq(st + 0x48, 2)
            m.wq(st + 0x58, 1)
            uc.reg_write(x.UC_X86_REG_RSP, st)
            for r, v in zip(
                (x.UC_X86_REG_RBP, x.UC_X86_REG_R12, x.UC_X86_REG_R14, x.UC_X86_REG_R15, x.UC_X86_REG_RBX),
                (slot, text, ERR, vec, 1),
                strict=True,
            ):
                uc.reg_write(r, v)
            begin, end = base + 0x18FC00, base + 0x18FB28
        else:
            m.wq(m.SP, m.END)
            uc.reg_write(x.UC_X86_REG_RSP, m.SP)
            for r, v in zip(m.ARGS[:3], (out, ptr, len(body)), strict=True):
                uc.reg_write(r, v)
            begin, end = base + EVENT, m.END
        if entry:
            end = base + RESUME
        uc.emu_start(begin, end, count=300_000)
        check(reg(x.UC_X86_REG_RIP) == end, "instruction limit")
        if entry:
            check(reg(x.UC_X86_REG_RCX) == TOKEN and not blocks, "injected cleanup")
        else:
            check(reg(x.UC_X86_REG_RSP) == (st if replay else m.SP + 8), "exit stack")

    rows = [json.loads(line) for line in (ROOT / "fixtures/event_layout_truth.jsonl").read_text().splitlines()]
    check([r["tag"] for r in rows] == list(range(74)), "fixture coverage")
    for row in rows:
        event = row["event"].encode()
        for body, tick in zip(pair(event), (12, 11), strict=True):
            run(body, True)
            check(not drops and not logging and m.rq(st + 0x58) == reg(x.UC_X86_REG_RBX) == 2, "accepted line")
            check(m.rd(vec + 80, 80) == m.rd(slot, 80), "EventInfo copy")
            check(m.rq(slot) == row["head"] and m.rq(slot + 72) & 0xFFFFFFFF == tick, "EventInfo content")
            m.invoke(base + OUTER, vec + 80)
            check(not blocks, "explicit EventInfo cleanup")
        run(event, False)
        check(not drops and not logging and m.rq(out) == row["head"], "bare event")
        m.invoke(base + 0x1AF230, out)
        check(not blocks, "explicit event cleanup")
    for body in [*pair(BAD), b"{}", pair(FORMULA)[0] + b"x"]:
        run(body, True)
        check(not blocks and not logging and drops == [(OUTER, 0x18FB23, 0x210, ERR)], "replay error")
        check(m.rq(st + 0x58) == reg(x.UC_X86_REG_RBX) == 1 and m.rd(vec, 160) == b"\xff" * 160, "no append")
    for body in [BAD, b"{}"]:
        run(body, False)
        check(
            not blocks and logging == list(LOGGING) and drops == [(PLAIN, 0x1A7A9A, 0x60, ERR)], "event error"
        )
        check(m.rq(out) == ERR, "event error return")
    for event, header in [(FORMULA, (1 << 63) + 35), (BAD, ERR)]:
        for body, (pc, (lp, site)) in zip(pair(event), CLOSING.items(), strict=True):
            run(body, True, (pc, lp))
            check(drops == [(INNER, site, 0x38, header)], "visitor result")
            check(frees == ([(52, 1), (40, 8)] if header == ERR else [(3, 1), (4, 1)]), "visitor frees")
    for transfer in [(0x1A79FA, 0x1A7B02), (0x1A7A73, 0x1A7AE3)]:
        run(BAD, False, transfer)
        check(drops == [(PLAIN, 0x1A7B0A, 0x60, ERR)] and frees == [(52, 1), (40, 8)], "event unwind")
    print("Windows load_game fragment 148 accepted + 4 rejected, 4 injected visitor cleanups")
    print("Windows GraphwarEvent 74 accepted + 2 rejected, 2 injected event cleanups")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument("--negative", action="store_true")
    args = cli.parse_args()
    m = WindowsMachine()
    static(m)
    print("COFF: 0x2ba0 and 0x1a2230 EventInfo vs 0x1aedb0 GraphwarEvent, latter two share 142-byte shape")
    if args.negative:
        for site, target, owner in [
            (0x18FB23, PLAIN, LOAD),
            (0x1A7A9A, OUTER, EVENT),
            (0x1D19E, OUTER, VISITOR),
        ]:
            p = m.pe.image_base + site + 1
            old = m.rd(p, 4)
            try:
                m.wr(p, struct.pack("<i", target - site - 5))
                static(m)
            except AssertionError as exc:
                check(exc.args == (("call targets", hex(owner)),), "unrelated rejection")
            else:
                raise RuntimeError("accepted substituted cleanup")
            finally:
                m.wr(p, old)
        print("Windows rejected three substituted cleanup calls")
    exercise(m)


if __name__ == "__main__":
    main()
