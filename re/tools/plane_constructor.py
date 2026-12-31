"""Compare Windows plane constructors, including the two orders of the cold blocks.

Keep the literal order-sensitive profile. Check relocation targets before
comparing control flow. Execute only through calls to the diagnostic sites,
using a synthetic Rc, allocator and event sink. Exception dispatch is static.
"""

import gc
import re
from argparse import ArgumentParser
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from struct import iter_unpack, pack, unpack

from capstone.x86_const import X86_OP_IMM
from desktop_history import RUST, release_path, releases
from parser_boundaries import pe_machine
from plane_clear_history import PFILE, POS, check, decode, direct, normalized, rip
from unicorn import UC_HOOK_CODE
from unicorn import x86_const as x
from v3_gap_b6_backend_drop import _sleb, _uleb, parse_lsda
from win_names import PE

EARLY = (
    348,
    87,
    18,
    "253ba891255e555af4f04d332c955423e5f4da0c4433e9db9a48aa5f90e6053a",
)
BORROW_FIRST = (
    347,
    87,
    19,
    "6225c379b23a3af422fdb0596329d63a9f2a630b7bad3a11c19be6281fe07b74",
)
ALLOC_FIRST = (
    347,
    87,
    19,
    "36de88da2e52c90b93363580f9bf9c2030ccb596795371c288c4c6303a5f0270",
)
RELEASES = {
    **dict.fromkeys(("w45", "w47", "w48", "w50"), EARLY),
    **dict.fromkeys(("w53a", "w56", "w57"), ALLOC_FIRST),
    **dict.fromkeys(("w53b", "w54", "w60"), BORROW_FIRST),
}
EVENTS = (b"new_connection_event", b"entity_removed_event")


def compare_manager(windows, out):
    check(
        set(windows) == {"get_all_positions", "get_position", "send_all_info_events", "new"},
        "method set",
    )
    check(windows["new"] == BORROW_FIRST, "Windows 2.0.60 constructor layout")
    check(out == dict(windows, new=ALLOC_FIRST), ("manager pair profiles", windows, out))
    print("Windows 2.0.60 normalized match 3/4, new differs (allocation errors first)")


def index(pe, crate):
    text = pe.sec(".text")
    symbols = defaultdict(list)
    for name, rva, section, *_ in pe.symbols():
        if section == text["idx"] and name != ".text":
            symbols[pe.image_base + text["vaddr"] + rva].append(name)
    pattern = POS.replace("12graphwarrust", crate) + r"3new17h([0-9a-f]{16})E"
    [pc] = [p for p, names in symbols.items() for n in names if re.fullmatch(pattern, n)]
    sizes = {pe.image_base + a: e - a for a, e in pe.pdata_funcs()}
    check(len(symbols[pc]) == 1 and pc in sizes, "constructor boundaries")
    check(not any(pc < q < pc + sizes[pc] for q in symbols), "inner symbol")
    return symbols, sizes, pc


def check_calls(code, symbols, crate, early):
    kinds = {
        "cyclic": "2rc11Rc$LT$T$GT$10new_cyclic17h"
        if early
        else "2rc15Rc$LT$T$C$A$GT$13new_cyclic_in17h",
        "shim": "___rust_no_alloc_shim_is_unstable_v2",
        "alloc": "__rust_alloc",
        "subscribe": "_ZN"
        + crate
        + "22graphwar_event_handler20GraphwarEventHandler18subscribe_to_event17h",
        "borrow": "4core4cell22panic_already_borrowed",
        "oom": "5alloc5alloc18handle_alloc_error",
        "weak": "alloc..rc..Weak$LT$T$C$A$GT$$u20$as$u20$core..ops..drop..Drop$GT$4drop17h",
        "rc": "alloc..rc..Rc$LT$T$C$A$GT$$u20$as$u20$core..ops..drop..Drop$GT$4drop17h"
        if early
        else "2rc15Rc$LT$T$C$A$GT$9drop_slow17h",
        "resume": "_Unwind_Resume",
        "panic": "4core9panicking16panic_in_cleanup",
    }
    calls, addresses = {}, {}
    for off, i in code.items():
        if i.mnemonic != "call":
            continue
        ptr = direct(i)
        [symbol] = symbols[ptr]
        # Match complete method suffixes, allowing either Rust mangling.
        stem = re.sub(r"17h[0-9a-f]{16}E$", "", symbol)
        [kind] = [k for k, name in kinds.items() if stem.endswith(name.removesuffix("17h"))]
        if kind == "subscribe":
            check(re.fullmatch(kinds[kind] + r"[0-9a-f]{16}E", symbol), "subscribe symbol")
        check(addresses.setdefault(kind, ptr) == ptr, "inconsistent direct call")
        calls[off] = kind
    check(set(addresses) == (kinds.keys() - ({"shim"} if early else set())), "callee roles")
    check(len(set(addresses.values())) == len(addresses), "distinct callees")
    return calls, addresses


def vtable(pe, syms, sizes, p, crate, idx):
    drop, size, align, shim = unpack("<4Q", pe.read(p, 32))
    check((size, align) == (8, 8), "closure size and alignment")
    marker = (
        crate[2:]
        + "..graphwar_plane_pos_manager..GraphwarPlanePosManager..subscribe_to_events_event_handler.."
    )
    check(
        len(set(syms[drop])) == 2 and all(marker in s and "drop_in_place" in s for s in syms[drop]),
        "shared closure destructor",
    )
    [name] = syms[shim]
    check("6FnOnce40call_once" in name and "vtable.shim" in name, "call_once shim")
    body = decode(pe.read(shim, sizes[shim]), shim)
    targets = [
        direct(i)
        for i in body.values()
        if i.mnemonic == "call" and i.operands[0].type == X86_OP_IMM
    ]
    [weak] = [p for p in targets if any("11weak_caller10WeakCaller" in n for n in syms[p])]
    [callee] = syms[weak]
    method = ("6call_0", "4call")[idx]
    check(
        re.fullmatch(
            "_ZN" + crate + "11weak_caller10WeakCaller" + method + r"17h[0-9a-f]{16}E",
            callee,
        ),
        "WeakCaller target",
    )
    return drop, shim, weak


def read_unwind(pe, names, base, new):
    b = pe.image_base
    s = pe.sec(".pdata")
    pdata = pe.read(b + s["vaddr"], s["vsize"] // 12 * 12)
    [(lo, hi, u)] = [r for r in iter_unpack("<III", pdata) if r[0] <= base - b < r[1]]
    check((lo, hi) == (base - b, base - b + 347), "runtime function bounds")
    h = pe.read(b + u, 4)
    end = b + u + 4 + 4 * ((h[2] + 1) // 2)
    check(
        pe.read(b + u, end - b - u).hex() == "190704000772033002700160",
        "unwind opcodes",
    )
    (handler,) = unpack("<I", pe.read(end, 4))
    check(names[b + handler] == ["rust_eh_personality"], "personality")
    tab = end + 4
    raw = pe.read(tab, 48)
    check(raw[:2] == b"\xff\x00", "LSDA encoding")
    n, k = _uleb(raw, 2)
    check(k + n == len(raw) and raw[k] == 1, "call-site encoding")
    n, k = _uleb(raw, k + 1)
    selector, q = _sleb(raw, k + n)
    delta, q = _sleb(raw, q)
    check((selector, delta) == (-1, 0) and raw[q:] == bytes(3), "action 1 filter")
    rows = [
        (lo - base, r - base, p - base if p else 0, a) for lo, r, p, a in parse_lsda(raw, base, tab)
    ]
    cold = (
        [(238, 253, 298, 0), (255, 270, 296, 0), (272, 284, 291, 0)]
        if new
        else [(238, 250, 312, 0), (252, 267, 293, 0), (269, 284, 291, 0)]
    )
    check(
        rows
        == [
            (0, 102, 0, 0),
            (102, 223, 286, 0),
            *cold,
            (320, 330, 340, 1),
            (330, 347, 0, 0),
        ],
        "exact LSDA rows",
    )
    return rows


def check_refs(pe, symbols, sizes, code, crate, early):
    offsets = (110, 122, 194, 206) if early else (102, 114, 187, 199)
    [loc] = [k for k, i in code.items() if k > 220 and "rip" in i.op_str]
    out = {loc: "borrow location"}
    file, n, line, col = unpack("<QQII", pe.read(rip(code[loc]), 24))
    check(
        n == len(PFILE) and (pe.read(file, n), line, col) == (PFILE, 81, 27),
        "panic Location",
    )
    tables = []
    for idx, event in enumerate(EVENTS):
        v, s = offsets[2 * idx : 2 * idx + 2]
        check(pe.read(rip(code[s]), 20) == event, ("subscription", s))
        vt = rip(code[v])
        tables.append(vtable(pe, symbols, sizes, vt, crate, idx))
        out[s] = event.decode()
        out[v] = ("call_0", "call")[idx]
        if not early:
            owner = POS.replace("12graphwarrust", crate)
            (cb,) = unpack("<Q", pe.read(vt + 32, 8))
            check(
                any(owner + "33subscribe_to_events_event_handler" in a for a in symbols[cb]),
                "closure",
            )
            # Leaf wrappers have no RUNTIME_FUNCTION. Limit the decode to the
            # next named start and require a single transfer in this extent.
            stop = min(p for p in symbols if p > cb)
            check(stop - cb == 32, "leaf wrapper span")
            closure = list(decode(pe.read(cb, stop - cb), cb).values())
            [load] = [i for i in closure if i.mnemonic == "lea"]
            [tail] = [i for i in closure if i.mnemonic == "jmp"]
            method = ("20send_all_info_events", "27handle_entity_removed_event")[idx]
            check(
                any(owner + method + "17h" in a for a in symbols[rip(load)])
                and tail.operands[0].imm == tables[-1][2],
                "closure dispatch",
            )
    check(
        tables[0][0] == tables[1][0] and all(a != b for a, b in zip(tables[0][1:], tables[1][1:])),
        "distinct callbacks",
    )
    check(
        set(out) | ({72} if early else set()) == {k for k in code if "rip" in code[k].op_str},
        "RIP fields",
    )
    return out


def landing(rows, code, calls):
    bound = set(code) | {347}
    prev = 0
    for lo, r, p, a in rows:
        check(prev <= lo < r and {lo, r, p} <= bound, "row boundaries")
        prev = r
    out = {}
    for k in calls:
        # Intervals must contain the entire call.
        hits = {(lo, r, p, a) for lo, r, p, a in rows if lo <= k and k + code[k].size <= r}
        check(len(hits) <= 1, "overlap")
        if hits:
            _, _, p, a = hits.pop()
            out[k] = p, a
        else:
            out[k] = None
    return out


def canonical(code, calls, data, pads):
    """Entry-rooted graph. Include every fallthrough, taken edge and LSDA transfer.

    Ignore unconditional jump-only threads but keep their destinations. Distinguish
    missing LSDA rows from null pads. Keep non-address instruction bits verbatim.
    """
    base = code[0].address
    seen = set()
    nodes = {}
    graph = []

    def visit(k):
        trail = set()
        while code[k].mnemonic == "jmp":
            check(k not in trail, "jump loop")
            trail.add(k)
            seen.add(k)
            k = code[k].operands[0].imm - base
        seen.add(k)
        if k in nodes:
            return nodes[k]
        idx = nodes[k] = len(graph)
        graph.append(None)
        i = code[k]
        raw = bytearray(i.bytes)
        arg = None
        edges = []
        if i.mnemonic not in ("ud2", "ret"):
            edges.append(("next", visit(k + i.size)))
        if i.mnemonic.startswith("j") or k in calls:
            pos, width = i.imm_offset, i.imm_size
            raw[pos : pos + width] = bytes(width)
            if k in calls:
                arg = calls[k]
                pad = pads[k]
                if pad is None:
                    edges.append(("no row",))
                elif pad[0]:
                    edges.append(("pad", pad[1], visit(pad[0])))
                else:
                    edges.append(("null", pad[1]))
            else:
                edges.append(("taken", visit(i.operands[0].imm - base)))
        elif k in data:
            raw[i.disp_offset : i.disp_offset + i.disp_size] = bytes(i.disp_size)
            arg = data[k]
        graph[idx] = (raw.hex(), arg, edges)
        return idx

    visit(0)
    check(seen == set(code), ("unreached", set(code) - seen))
    check(len(graph) == 81, "81 non-jumps")
    return graph


def execute(pe, base, code, calls, pads):
    """Use the real branch and cleanup instructions, intercept calls at entry.

    For cleanup tests resume at the statically selected landing pad, with
    RAX carrying a sentinel exception. This does not run a Windows unwinder.
    """
    vm = pe_machine(pe)
    data = 0x41000000
    vm.mem_map(data, 0x10000)
    rc, handler, modules, box0, exn, sp, ret = (
        data + n for n in (0x100, 0x200, 0x300, 0x400, 0x500, 0xA008, 0xC000)
    )
    ip, stack, rv = x.UC_X86_REG_RIP, x.UC_X86_REG_RSP, x.UC_X86_REG_RAX
    argregs = (x.UC_X86_REG_RCX, x.UC_X86_REG_RDX, x.UC_X86_REG_R8, x.UC_X86_REG_R9)
    full = (1 << 64) - 1
    early = pads is None
    offsets = (110, 194) if early else (102, 187)
    calls_by_return = {base + k + code[k].size: k for k in calls}
    panic = next(k for k, i in code.items() if k > 220 and "rip" in i.op_str)

    def get(p):
        return unpack("<Q", vm.mem_read(p, 8))[0]

    def entry(u, pc, _size, _):
        nonlocal allocs, subs
        if base <= pc < end:
            return
        s = u.reg_read(stack)
        k = calls_by_return[get(s)]
        check(pc == direct(code[k]) and s % 16 == 8, "Windows ABI target")
        a, b, c, d = map(u.reg_read, argregs)
        role = calls[k]
        log.append(role)
        value = 0
        if role == "cyclic":
            check(a == modules, "cyclic input")
            value = rc
        elif role == "shim":
            check(not early, "unexpected shim")
        elif role == "alloc":
            allocs += 1
            check(
                (a, b) == (8, 8) and get(rc + 8) == 2 + allocs and get(rc + 16) == full,
                "allocation",
            )
            if bad != allocs:
                value = box0 + 8 * (allocs - 1)
        elif role == "subscribe":
            check(
                allocs == subs + 1 and (a, c, d) == (handler, 20, box0 + 8 * subs),
                "subscription arguments",
            )
            check(
                bytes(u.mem_read(b, c)) == EVENTS[subs] and get(s + 40) == rip(code[offsets[subs]]),
                "event and vtable",
            )
            check(
                get(d) == rc and get(rc + 8) == 2 + allocs and get(rc + 16) == full,
                "boxed Weak",
            )
            subs += 1
        elif role == "borrow":
            check(
                a == rip(code[panic]) and get(rc + 16) == loan and not allocs,
                "borrow error",
            )
        elif role == "oom":
            check(
                (a, b) == (8, 8) and allocs == bad and get(rc + 16) == full,
                "allocation error",
            )
        elif role == "weak":
            check(
                get(a) == rc and get(rc + 16) == full and get(rc + 8) == 2 + allocs,
                "drop Weak before unborrow",
            )
            # Stub only the count change; no allocator or deallocation.
            u.mem_write(rc + 8, pack("<Q", 1 + allocs))
        elif role == "rc":
            check(
                get(a) == rc and get(rc) == 0 and get(rc + 16) == loan,
                "drop_slow after release",
            )
        elif role == "resume":
            check(a == exn, "exception token")
            u.emu_stop()
            return
        else:
            raise AssertionError(role)
        fault = role in ("borrow", "oom") or (role == "subscribe" and subs == throw)
        if fault and not strong:
            u.emu_stop()
            return
        if fault:
            pad, action = pads[k]
            check(pad and not action, "cleanup edge")
            value = exn
            dest = base + pad
        else:
            dest = get(s)
        u.reg_write(stack, s + 8)
        u.reg_write(rv, value)
        u.reg_write(ip, dest)

    end = base + sum(i.size for i in code.values())
    hook = vm.hook_add(UC_HOOK_CODE, entry)
    count = 0
    try:
        for strong in (0,) if early else (0, 1, 2):
            cases = [(1, 0, 0), (full, 0, 0), (0, 1, 0), (0, 2, 0)]
            cases.extend([(0, 0, 1), (0, 0, 2)] if strong else [(0, 0, 0)])
            for loan, bad, throw in cases:
                vm.mem_write(rc, pack("<6Q", strong or 1, 2, loan, rc, modules, 0))
                vm.mem_write(box0, bytes(16))
                vm.mem_write(sp, pack("<Q", ret))
                vm.reg_write(stack, sp)
                vm.reg_write(argregs[0], handler)
                vm.reg_write(argregs[1], modules)
                allocs = subs = 0
                log = []
                vm.emu_start(base, ret, count=200)
                expected = ["cyclic"]
                if loan:
                    expected.append("borrow")
                else:
                    for i in (1, 2):
                        if not early:
                            expected.append("shim")
                        expected += ["alloc", "oom" if bad == i else "subscribe"]
                        if bad == i or throw == i:
                            break
                if strong:
                    if bad:
                        expected.append("weak")
                    if strong == 1:
                        expected.append("rc")
                    expected.append("resume")
                elif not (bad or loan):
                    check(
                        vm.reg_read(ip) == ret
                        and vm.reg_read(stack) == sp + 8
                        and vm.reg_read(rv) == rc,
                        "constructor return",
                    )
                check(log == expected, ("order", expected, log))
                check(
                    get(rc) == (strong - 1 if strong else 1)
                    and get(rc + 8) == 2 + subs + int(bool(bad and not strong))
                    and get(rc + 16) == (full if bad and not strong else loan),
                    "final counts",
                )
                count += 1
    finally:
        vm.hook_del(hook)
    return count


def negative(pe, pc, code, fingerprint, symbols, sizes, crate, calls, data, pads, reference):
    # The first three corruptions are invisible to the normalized digest.
    buf = pe.read(pc, sizes[pc])
    for off, dest in ((114, 199), (102, 187), (133, 174)):
        mutated = bytearray(buf)
        i = code[off]
        pos = off + (i.imm_offset if off in calls else i.disp_offset)
        addr = direct(code[dest]) if off in calls else rip(code[dest])
        mutated[pos : pos + 4] = pack("<i", addr - i.address - i.size)
        changed = decode(bytes(mutated), pc)
        check(normalized(mutated, pc, changed) == fingerprint, "relocation control")
        try:
            if off in calls:
                check(
                    check_calls(changed, symbols, crate, False)[0] == calls,
                    "redirected call",
                )
            else:
                check_refs(pe, symbols, sizes, changed, crate, False)
        except AssertionError:
            continue
        raise AssertionError(("undetected target", off))
    for ix in (1, 2, 3, 4):
        # Only mutate an in-memory copy. Tests bypass file and profile SHA checks.
        bad = pads.copy()
        borrow = next(k for k, v in calls.items() if v == "borrow")
        if ix == 1:
            bad[borrow], bad[133] = bad[133], bad[borrow]
        elif ix == 2:
            bad[325] = (340, 0)
        elif ix == 3:
            bad[174] = None
        else:
            bad[85] = None
        check(
            canonical(code, calls, data, bad) != reference,
            ("accepted invalid edge", ix),
        )
    # Directly change the short pad jump to land just after unborrow.
    badbuf = bytearray(buf)
    check(code[289].mnemonic == "jmp" and code[289].size == 2, "short landing jump")
    badbuf[290] = 315 - 291
    badcode = decode(badbuf, pc)
    check(
        canonical(badcode, calls, data, pads) != reference,
        "accepted jump skipping unborrow",
    )


def inputs(managers, cross):
    published = releases()
    check(
        {k for k, row in published.items() if row["os"] == "windows"} == set(RELEASES),
        "Windows set",
    )
    for tag in ("w60", *sorted(set(RELEASES) - {"w60"})):
        row = published[tag]
        yield tag, release_path(row, RUST), row["rust_sha256"], RELEASES[tag]
    if managers:
        for role in ("baseline", "candidate"):
            yield (
                "managers/" + role,
                managers / "win96" / (role + ".dll"),
                None,
                ALLOC_FIRST,
            )
    if cross:
        for role in ("baseline", "registry_only", "draw_only", "candidate"):
            profile = BORROW_FIRST if role in ("baseline", "registry_only") else ALLOC_FIRST
            yield "split/" + role, cross / (role + ".dll"), None, profile


def verify(tag, path, digest, profile, reference, controls):
    pe = PE(path)
    sha = sha256(pe.data).hexdigest()
    if digest:
        check(sha == digest, tag + " checksum")
    crate = "12graphwarrust" if digest else "11gw2_rebuild"
    syms, sizes, base = index(pe, crate)
    buf = pe.read(base, sizes[base])
    code = decode(buf, base)
    check(normalized(buf, base, code) == profile, tag + " strict shape")
    early = profile == EARLY
    calls, dest = check_calls(code, syms, crate, early)
    data = check_refs(pe, syms, sizes, code, crate, early)
    cyclic = dest["cyclic"]
    child = pe.read(cyclic, sizes[cyclic])
    check(
        normalized(child, cyclic, decode(child, cyclic))
        == (
            (
                446,
                98,
                20,
                "b893e7e3201006989e035137a242b777dfaefd5d280771c32fe8795a29d82fde",
            )
            if early
            else (
                447,
                102,
                20,
                "f8ab895e81ce7878878a00a842beff0e5728afdf4b1138ac90d077c4544dc693",
            )
        ),
        "cyclic constructor",
    )
    pads = None
    if not early:
        reordered = profile == ALLOC_FIRST
        rows = read_unwind(pe, syms, base, reordered)
        pads = landing(rows, code, calls)
        check(len(calls) == 14, "all calls")
        graph = canonical(code, calls, data, pads)
        if tag == "w60":
            reference = graph
        check(graph == reference, "constructor graph")
        if controls:
            negative(
                pe,
                base,
                code,
                profile,
                syms,
                sizes,
                crate,
                calls,
                data,
                pads,
                reference,
            )
    count = execute(pe, base, code, calls, pads)
    check(count == (5 if early else 17), "case matrix")
    print(
        tag,
        hex(base),
        profile[-1][:10],
        "subscribe bytes",
        sizes[dest["subscribe"]],
        count,
        "cases",
        "cleanup NOT RUN" if early else "81 nodes + 12 synthetic cleanup entries",
    )
    return reference, sha, count


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--negative", action="store_true")
    p.add_argument("--managers", type=Path, help="paired manager_order_build.sh libraries")
    p.add_argument("--cross", type=Path, help="module_registry_build.sh win96split output")
    args = p.parse_args()
    reference = None
    seen = set()
    total = controls = 0
    for tag, path, digest, profile in inputs(args.managers, args.cross):
        reference, sha, count = verify(tag, path, digest, profile, reference, args.negative)
        check(sha not in seen, ("duplicate DLL", tag))
        seen.add(sha)
        total += count
        if profile != EARLY and args.negative:
            controls += 8
        gc.collect()
    print(len(seen), "DLLs", total, "cases", controls, "negative controls")
    for group in ("managers", "cross", "negative"):
        if not getattr(args, group):
            print(group, "NOT RUN")


if __name__ == "__main__":
    main()
