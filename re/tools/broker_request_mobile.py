"""Run the 2.0.60 broker request *client* process and format_inner in Unicorn.
Use PYTHONPATH=re/tools from the repository root. No network or guest OS.
"""

import argparse
import struct
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

import unicorn.arm64_const as a
import unicorn.x86_const as x
from capstone import CS_ARCH_ARM64, CS_ARCH_X86, CS_MODE_64, CS_MODE_ARM, Cs
from crossarch_emu import SO_ANDROID, elf_dynsyms, elf_sections
from macos_symbols import slices
from unicorn import (
    UC_ARCH_ARM64,
    UC_ARCH_X86,
    UC_HOOK_CODE,
    UC_HOOK_MEM_WRITE,
    UC_MODE_64,
    UC_MODE_ARM,
    Uc,
)

ANDROID = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"


def require(condition, label):
    if not condition:
        raise ValueError(label)


def macho(data):
    symbols = defaultdict(list)
    count, size = struct.unpack_from("<II", data, 16)
    pos = 32
    for _ in range(count):
        cmd, width = struct.unpack_from("<II", data, pos)
        if cmd == 0x19 and data[pos + 8 : pos + 15] == b"__TEXT\0":
            require(struct.unpack_from("<4Q", data, pos + 24)[::2] == (0, 0), "nonzero __TEXT")
        elif cmd == 2:
            tab, n, strs, span = struct.unpack_from("<4I", data, pos + 8)
        pos += width
    for i in range(n):
        name, kind, section, _, addr = struct.unpack_from("<IBBHQ", data, tab + i * 16)
        if kind & 0xEE == 0xE and section == 1:
            start = strs + name
            symbols[addr].append(
                data[start : data.index(b"\0", start, strs + span)].decode("ascii", "replace")
            )
    return symbols, 0


def android(data):
    require(sha256(data).hexdigest() == ANDROID, "unexpected Android library")
    sections = {s["name"]: s for s in elf_sections(data)}
    text = sections[".text"]
    symbols = defaultdict(list)
    rows = elf_dynsyms(data, {".dynsym": sections[".symtab"], ".dynstr": sections[".strtab"]})
    for name, _, _, addr, size in rows:
        if text["va"] <= addr < text["va"] + text["size"] and name:
            symbols[addr].append(name)
    return symbols, text["va"] - text["off"]


def load():
    for isa, data in dict(**slices(), android=Path(SO_ANDROID).read_bytes()).items():
        syms, bias = (android if isa == "android" else macho)(data)
        dis = Cs(CS_ARCH_X86, CS_MODE_64) if isa == "x86_64" else Cs(CS_ARCH_ARM64, CS_MODE_ARM)
        yield isa, data, bias, syms, dis


# start end read grow now format print dealloc error-drop event-drop chrono_display string_display error_display msg loc
SITES = {
    "x86_64": (
        0xD8250,
        0xD852F,
        0x1089C0,
        0x594E30,
        0x3CDBC0,
        0x570DE0,
        0x55B230,
        0x1963D0,
        0x581350,
        0xDC110,
        0xD845C + 0xCC04,
        0xD8471 + 0x15FF,
        0xD840F + 0x4A7AE1,
        0x6E5871,
        0x6E58E5,
    ),
    "arm64": (
        0x10DA5C,
        0x10DCF4,
        0xAA97C,
        0x4C8168,
        0x353E88,
        0x4A93BC,
        0x494A78,
        0x174074,
        0x4B8610,
        0x9BEC4,
        0xA4060,
        0x10EA8C,
        0x4B7290,
        0x61A6E8,
        0x61A72E,
    ),
    "android": (
        0x3EA0CC,
        0x3EA2D8,
        0x45C51C,
        0x3ED540,
        0x6C30F8,
        0x82FA28,
        0x81A7FC,
        0x4D93F4,
        0x3EAA90,
        0x3BB1A0,
        0x4D8E80,
        0x3D4F94,
        0x81FE28,
        0x182C6A,
        0x18456D,
    ),
}

# no_alloc_shim, rust_alloc, fmt::write, end of successful fast path
FORMAT = {
    "x86_64": (0x196400, 0x1963C0, 0x577CE0, 0x570F34),
    "arm64": (0x174080, 0x174070, 0x4B003C, 0x4A951C),
    "android": (0x4D9400, 0x4D93F0, 0x836750, 0x82FB7C),
}
# set_functions_inner, from_raw_os_error::FUNCTIONS, getter, decoder
OS = {"x86_64": (0x5B2050, 0x7C6020, 0x578D20, 0x55F580), "arm64": (0x4E2E6C, 0x763CC8, 0x4B1438, 0x4986D8)}
MSG = b"\x1bFailed to read tcp_stream. \xc0\0"
LOC = b"\x01[\xc0\x30] src/server_broker_request_connection.rs:100 - \xc0\x01\n\0"
MASK = (1 << 64) - 1
THIS, OUT, VEC, OWNER, BUF, BIG, TOP, STOP = range(0xA00000, 0xA80000, 0x10000)


def check(isa, data, bias, syms, dis, negative):
    intel, android = isa == "x86_64", isa == "android"
    entry, end, read, grow, now, fmt, pr, dealloc, drop, event, chrono, string, display, msg, loc = SITES[
        isa
    ]
    shim, alloc, write, fmt_end = FORMAT[isa]

    def match(pc, *parts):
        require(any(all(p in name for p in parts) for name in syms[pc]), (hex(pc), parts, syms[pc]))

    match(entry, "server_broker_request_connection", "ServerBrokerRequestConnectionClient7process")
    match(read, "GraphwarStreamBuffer10read_event")
    match(grow, "RawVec", "grow_one")
    match(now, "chrono", "Utc3now")
    match(fmt, "alloc3fmt6format12format_inner")
    match(pr, "stdio6__print")
    match(dealloc, "rust_dealloc")
    match(drop, "drop_in_place", "io..error..Error") if android else match(drop, "CustomOwner", "Drop4drop")
    match(event, "drop", "graphwar_event", "GraphwarEvent")
    match(chrono, "chrono", "DateTime", "Display")
    match(string, "String", "Display")
    match(display, "error", "Error", "Display")
    match(shim, "rust_no_alloc_shim")
    match(alloc, "rust_alloc")
    match(write, "core3fmt5write")
    require(data.startswith(MSG, msg) and data.startswith(LOC, loc), "message templates")
    ranges = [(entry, end), (fmt, fmt_end)]
    if android:
        kind = 0x3D4DA8
        match(kind, "Error4kind")
        ranges.append((kind, 0x3D4F0C))
        sec = next(s for s in elf_sections(data) if s["name"] == ".rela.dyn")
        relocs = struct.iter_unpack("<QQq", data[sec["off"] : sec["off"] + sec["size"]])
        require([(t, v) for o, t, v in relocs if o == 0x8AEF18] == [(1027, display)], "Display relocation")
    else:
        setter, table, getter, decoder = OS[isa]
        match(setter, "set_functions_inner")
        match(getter, "get_os_functions")
        match(decoder, "decode_error_kind")
        provider, addr = struct.unpack_from("<QQ", data, table)
        match(provider, "from_raw_os_error", "FUNCTIONS")
        require(addr == decoder, "OS functions table")
        ranges.extend([(setter, setter + 16), (getter, getter + 16), (decoder, decoder + 36)])
    # Custom error with a synthetic zero-sized inner payload. Run the native drop paths.
    if android:
        ranges.append((drop, 0x3EAB10))
    else:
        custom, payload, inner = (0x570840, 0x5707D0, 0x580B10) if intel else (0x4A8E04, 0x4A8D8C, 0x4B7E60)
        match(custom, "custom_owner_from_box", "drop_box_raw", "Custom")
        match(payload, "custom_owner_from_box", "drop_box_raw", "Send")
        match(inner, "Custom", "Drop4drop")
        ranges.extend(
            [(drop, drop + 12), (custom, custom + 44), (payload, payload + 96), (inner, inner + 24)]
        )
    # Verify direct callsites independently, and record every dynamic caller.
    calls = {
        i.address: int(i.op_str.lstrip("#"), 0)
        for start, finish in ranges[:2]
        for i in dis.disasm(data[start - bias : finish - bias], start)
        if i.mnemonic in ("call", "bl") and i.op_str.lstrip("#").startswith("0x")
    }
    for target in (read, grow, now, fmt, pr, dealloc, drop, event, shim, alloc, write):
        require(target in calls.values(), ("missing call", hex(target)))
    print(isa, hex(entry), " ".join(f"{site:x}>{dest:x}" for site, dest in calls.items()))
    if intel:
        arg = (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX, x.UC_X86_REG_RCX)
        pc, sp, rv = x.UC_X86_REG_RIP, x.UC_X86_REG_RSP, x.UC_X86_REG_RAX
    else:
        arg = (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1, a.UC_ARM64_REG_X2, a.UC_ARM64_REG_X3)
        pc, sp, rv = a.UC_ARM64_REG_PC, a.UC_ARM64_REG_SP, a.UC_ARM64_REG_X0
    empty, err, fail = ((1 << 63) + 74, (1 << 63) + 75, 1 << 63) if android else (MASK, MASK - 1, MASK)
    uc = Uc(UC_ARCH_X86, UC_MODE_64) if intel else Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(0x1000, 0xAFF000)
    r, w = uc.reg_read, uc.reg_write

    def put(p, *values):
        uc.mem_write(p, struct.pack(f"<{len(values)}Q", *values))

    def get(p, n=1):
        return struct.unpack(f"<{n}Q", uc.mem_read(p, n * 8))

    for start, finish in ranges:
        uc.mem_write(start, data[start - bias : finish - bias])
    # Raw, immutable bytes used by the original instructions.
    for start, length in [(msg, len(MSG)), (loc, len(LOC))] + {
        "x86_64": [(0xD85EC, 16), (0x6DD006, 102)],
        "arm64": [(0x6118AA, 102)],
        "android": [(0x19B7BC, 122)],
    }[isa]:
        uc.mem_write(start, data[start : start + length])
    if android:
        put(0x8AEF18, display)
    else:
        uc.mem_write(table, data[table : table + 16])

    def start(address):
        w(sp, TOP - 8 if intel else TOP)
        if intel:
            put(TOP - 8, STOP)
        else:
            w(a.UC_ARM64_REG_X30, STOP)
        uc.emu_start(address, STOP, count=6000)
        require(r(pc) == STOP and r(sp) == TOP, ("no return", hex(r(pc))))

    def hook(_, p, size, user):
        nonlocal n, clock, errptr, fmtargs
        if p not in (read, grow, now, fmt, pr, dealloc, drop, event, shim, alloc, write):
            require(any(lo <= p < hi for lo, hi in ranges), ("unexpected pc", hex(p)))
            return
        ret = get(r(sp))[0] if intel else r(a.UC_ARM64_REG_X30)
        site = ret - (5 if intel else 4)
        require(
            calls.get(site) == p or (p == dealloc and calls.get(site) == drop), ("bad caller", hex(site))
        )
        z, y, t, v = map(r, arg)
        out = z if intel else r(a.UC_ARM64_REG_X8)
        if p == read:
            require((y if intel else z) == THIS + 48 and n <= count, "read_event")
            if n < count:
                uc.mem_write(out, events[n])
            elif form == "empty":
                put(out, empty)
            else:
                put(out, err, encoded)
            n += 1
        elif p == grow:
            require(get(z, 3) == (0, 8, 0), "initial Vec")
            put(z, 4, VEC, 0)
        elif p == now:
            trace.append("utc")
            clock = out
            uc.mem_write(clock, b"T" * 12)
        elif p == fmt:
            trace.append("format")
            template, fmtargs = (y, t) if intel else (z, y)
            errptr, fn = get(fmtargs, 2)
            require(template == msg and fn == display and get(errptr) == (encoded,), "io::Error display")
            return  # execute format_inner, including its capacity calculation
        elif p == shim:
            pass
        elif p == alloc:
            trace.append("alloc")
            require((z, y) == (54, 1), ("initial alloc", z, y))
            w(rv, BUF)
        elif p == write:
            trace.append("write")
            require((t, v) == (msg, fmtargs) and get(z, 3) == (54, BUF, 0), "format destination")
            put(z, *result)
            w(rv, 0)
        elif p == pr:
            trace.append("print")
            stamp, tf, body, bf = get(y, 4)
            require((z, stamp, tf, bf) == (loc, clock, chrono, string), "outer display bindings")
            require(
                bytes(uc.mem_read(stamp, 12)) == b"T" * 12 and get(body, 3) == result, "String and time"
            )
        elif p == dealloc:
            if calls.get(site) == drop:
                require((z, y, t) == (OWNER, 24 if android else 40, 8), "error allocation")
                trace.append("free_owner")
            elif t == 1:
                require((z, y) == (result[1], result[0]), "release final String by capacity")
                trace.append("free_body")
            else:
                require((z, y, t) == (VEC, 4 * 72, 8), "release Vec by capacity")
                trace.append("free_vec")
        elif p == drop:
            require(get(z) == (encoded if android else OWNER,), "drop argument")
            require(get(OUT)[0] == (fail if hard else 123), "out before drop")
            trace.append("drop_err")
            return  # run native drop; custom allocations tail-call dealloc
        elif p == event:
            idx = trace.count("drop_event")
            require(z == VEC + idx * 72 and bytes(uc.mem_read(z, 72)) == events[idx], "event order/bytes")
            trace.append("drop_event")
        if intel:
            w(sp, r(sp) + 8)
        w(pc, ret)

    def publish(_, op, p, size, value, user):
        if p == OUT and size == 8 and value & MASK == fail:
            trace.append("none")

    uc.hook_add(UC_HOOK_MEM_WRITE, publish, begin=OUT, end=OUT + 7)
    uc.hook_add(UC_HOOK_CODE, hook)
    if not android:
        w(arg[0], table)
        start(setter)  # register a real from_raw_os_error::FUNCTIONS table

    def run(form0, code, count0, hard0, large=False):
        nonlocal n, clock, errptr, fmtargs, events, form, count, hard, encoded, result, trace
        form, count, hard = form0, count0, hard0
        n = clock = errptr = fmtargs = 0
        events = [bytes(8) + bytes(range(1 + i, 65 + i)) for i in range(count)]
        trace = []
        put(OUT, 123, 124, 125)
        if form == "custom":
            put(OWNER + 128, 0, 0, 1)
            if android:
                put(OWNER, 1, OWNER + 128, code)
            else:
                put(OWNER, 1, OWNER + 128, payload, custom, code)
            encoded = OWNER + 1
        elif form == "message":
            put(OWNER + 16, code)
            encoded = OWNER
        else:
            encoded = (code << 32) | (2 if form == "os" else 3)
        result = (128, BIG, 87) if large else (54, BUF, 34)
        w(arg[1] if intel else arg[0], THIS)
        w(arg[0] if intel else a.UC_ARM64_REG_X8, OUT)
        start(entry)
        require(n == count + 1, "consumed extra events")
        if hard:
            require(get(OUT, 3) == (fail, 124, 125), ("hard return", get(OUT, 3)))
        else:
            require(get(OUT, 3) == ((4, VEC, count) if count else (0, 8, 0)), "preserved Vec")
            require(not count or bytes(uc.mem_read(VEC, 72 * count)) == b"".join(events), "delivered bytes")
        expected = ["utc", "format", "alloc", "write", "print", "free_body", "none"] if hard else []
        if form != "empty" and (android or form == "custom"):
            expected.append("drop_err")
        if form == "custom":
            expected.append("free_owner")
        if hard and count:
            expected += ["drop_event"] * count + ["free_vec"]
        require(trace == expected, ("trace", trace, expected))
        return trace

    n = clock = errptr = fmtargs = encoded = 0
    events = form = count = hard = result = trace = None
    cases = [
        ("empty", 0, False),
        ("os", 11 if android else 35, False),
        ("os", 104 if android else 54, True),
    ]
    cases.extend((form, k, k != 13) for form in ("simple", "message", "custom") for k in (12, 13, 14))
    for f, k, h in cases:
        for c in (0, 2):
            run(f, k, c, h)
    print("  normal", len(cases) * 2, "+ grown body", run("custom", 14, 2, True, True))
    if negative:
        # Isolated one-variable mutations in Unicorn memory only. Restore and rerun each positive.
        cmp_addr, step_addr, align_addr = {
            "x86_64": (0xD83E9, 0xD84F6, 0xD8520),
            "arm64": (0x10DB84, 0x10DCC4, 0x10DCE8),
            "android": (0x3EA1C8, 0x3EA2A8, 0x3EA2C8),
        }[isa]
        mutations = [
            ("kind", cmp_addr, b"\x3c\x0e" if intel else bytes.fromhex("1f390071"), "out before drop"),
            ("prefix", msg, b"\x1a" + MSG[1:27] + b"\xc0\0", ("initial alloc", 52, 1)),
            ("stride", step_addr + (3 if intel else 1), b"\x40" if intel else b"\x00", "event order/bytes"),
            (
                "vec_align",
                align_addr,
                bytes.fromhex("ba04000000" if intel else "82008052"),
                "release Vec by capacity",
            ),
        ]
        for name, addr, bad, reason in mutations:
            positive = ("custom", 13 if name == "kind" else 14, 2, name != "kind")
            before = bytes(uc.mem_read(addr, len(bad)))
            require(before != bad, "inert mutation")

            def install(b):
                uc.mem_write(addr, b)
                uc.ctl_remove_cache(entry, end)

            install(bad)
            try:
                run(*positive)
            except ValueError as exc:
                require(exc.args == (reason,), ("wrong rejection", name, exc.args))
            else:
                raise ValueError(f"accepted {name}")
            finally:
                install(before)
            run(*positive)
        print("  rejected and restored", ",".join(m[0] for m in mutations))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", required=True, action="store_true")
    p.add_argument("--negative", action="store_true")
    args = p.parse_args()
    for image in load():
        check(*image, args.negative)
