"""Static Windows directory callers. No DLL loading, HTTP or sockets.

Use COFF names, image DIR64 slots and byte-level entry references. Missing
edges below say nothing about dynamically computed targets or external tools.
"""

import argparse
from collections import defaultdict
from hashlib import sha256
import re
from struct import pack, unpack_from

from win_names import PE
from windows_pe_check import DEFAULT_DLL, IMAGE_BASE, ORIGINAL_SHA256

HIST = "05c1830b2449e92b48c036bcbab5213e393c7ec90c817ea44dc3f9cd743a0540"
# Scan overlapping candidates rather than assuming a single instruction stream.
REL = re.compile(rb"(?=(\xe8|\xe9|\x0f[\x80-\x8f]|[\x8d\x8b\x89\xff][\x05\x0d\x15\x1d\x25\x2d\x35\x3d]))")
REQ = (
    "new",
    "accept_connections",
    "process",
    "send_event",
    "send_event_to_connection",
    "get_clients_systems",
)
PROV = ("new", "accept_connections", "process", "get_full_info_events")


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def edges(code, base, focus):
    hits = defaultdict(list)
    for m in REL.finditer(code):
        end = m.end(1) + 4
        if end > len(code):
            continue
        destination = base + end + unpack_from("<i", code, end - 4)[0]
        if destination in focus:
            hits[destination].append(base + m.start())
    return hits


def short_edges(code, base, target):
    for i in range(max(0, target - base - 129), min(len(code) - 1, target - base + 127)):
        if code[i] == 0xEB or 0x70 <= code[i] <= 0x7F:
            if base + i + 2 + unpack_from("<b", code, i + 1)[0] == target:
                yield base + i


def exports(pe, entry):
    opt = unpack_from("<I", pe.data, 0x3C)[0] + 24
    directory = unpack_from("<I", pe.data, opt + 112)[0]
    table = pe.read(IMAGE_BASE + directory, 40)
    count, names, funcs, strings, ids = unpack_from("<IIIII", table, 20)
    check((count, names) == (1, 1), "export counts")
    check(pe.read(IMAGE_BASE + ids, 2) == bytes(2), "export index")
    name = unpack_from("<I", pe.read(IMAGE_BASE + strings, 4))[0]
    check(pe.cstring(pe.va2off(IMAGE_BASE + name)) == "gdext_rust_init", "export name")
    check(pe.read(IMAGE_BASE + funcs, 4) == pack("<I", entry), "export address")


def audit(old, negative):
    def at(current, historical):
        return historical if old else current

    dll = at(DEFAULT_DLL, DEFAULT_DLL.with_name("graphwarrust-early2026.dll"))
    pe = PE(dll)
    check(pe.machine == 0x8664 and pe.image_base == IMAGE_BASE, "PE type or image base")
    check(sha256(pe.data).hexdigest() == at(ORIGINAL_SHA256, HIST), "unexpected specimen")
    exports(pe, at(0x9C680, 0x15F6B0))
    text = pe.sec(".text")
    start = text["vaddr"]
    code = pe.read(IMAGE_BASE + start, text["vsize"])
    sym = defaultdict(set)
    for n, off, idx, *_ in pe.symbols():
        if idx == text["idx"]:
            sym[start + off].add(n)
    pdata = dict(pe.pdata_funcs())
    slots = {va - IMAGE_BASE: pe.u64(va) - IMAGE_BASE for t, va in pe.relocs() if t == 10}

    def has(addr, part):
        check(any(part in n for n in sym[addr]), f"{addr:x} missing {part}")

    def link(caller, at, dest, op=0xE8):
        end = pdata.get(caller, caller + 16)
        check(caller <= at and at + 5 <= end, f"caller {caller:x} at {at:x}")
        check(code[at - start : at - start + 5] == pack("<Bi", op, dest - at - 5), f"edge {at:x}->{dest:x}")

    # Positive controls. A root process call reaches two different chains.
    root, button, backend, spawn = at(
        (0x1C5CB0, 0x1D1F90, 0x12F6A0, 0x5FB00), (0x17D200, 0x174280, 0x1A05A0, 0x41C10)
    )
    has(root, "INode$GT$7process17h")
    callback = at(0x1CAD60, 0x181650)
    has(callback, "ImplementsGodotVirtual")
    for lea, dest, label in (
        (at(0x1CAD86, 0x181663), at(0x14EA3FA, 0x159F34A), b"GraphwarRootNode"),
        (at(0x1CAD9B, 0x181678), at(0x14EB070, 0x159F5F3), b"process"),
    ):
        check(pe.read(IMAGE_BASE + lea, 7) == b"\x48\x8d\x05" + pack("<i", dest - lea - 7), "context LEA")
        check(pe.read(IMAGE_BASE + dest, len(label)) == label, "context name")
    if old:
        link(callback, 0x1816BA, 0x12720)
        link(0x12720, 0x127D2, 0x43830)
        link(0x43830, 0x4386C, root)
    else:
        link(callback, 0x1CADDD, 0xB2F40)
        link(0xB2F40, 0xB2FC3, root)
    has(button, "GraphwarRootNode22process_button_pressed17h")
    has(backend, "GraphwarBackend27start_server_broker_handler17h")
    link(root, at(0x1C7215, 0x17F34F), button)
    for pos in at(
        (0x1D2FA5, 0x1D4806, 0x1D4E1D, 0x1D4F12, 0x1D502E, 0x1D551A),
        (0x175E63, 0x17673A, 0x1767FB, 0x1769C5, 0x1770BF, 0x1772D0),
    ):
        link(button, pos, backend)
    link(backend, at(0x12F6BF, 0x1A05BD), at(0x17F720, 0xFA480))
    if old:
        link(backend, 0x1A05D2, spawn)
    else:
        link(backend, 0x12F6CA, 0x17F900)
        link(0x17F900, 0x17F966, spawn)
    load, table, shim, worker = at(
        (0x5FDEF, 0x14CE1A0, 0x622D0, 0x1850F0), (0x41E90, 0x1582F88, 0x47A90, 0x891C0)
    )
    check(spawn <= load < pdata[spawn], "worker dispatch")
    check(slots[table + 24] == shim, "FnOnce slot")
    has(shim, "FnOnce40call_once")
    has(worker, "__rust_begin_short_backtrace")
    link(shim, at(0x62380, 0x47B0B), worker)
    link(worker, at(0x1854BC, 0x894D6), at(0x12F35F0, 0x13D2330))
    if old:
        link(worker, 0x8951B, 0xDA410)
    has(at(0x12F35F0, 0x13D2330), "connect_timeout")
    write = at(0xE7C40, 0xD7DE0)
    link(worker, at(0x1856C2, 0x89600), write)
    tick, broker, client = at((0x130000, 0x17FA40, 0x1AB170), (0x19F5E0, 0xFA8E0, 0xDA4E0))
    has(tick, "GraphwarBackend7process17h")
    has(broker, "GraphwarServerBrokerHandler7process17h")
    has(client, "ServerBrokerRequestConnectionClient7process17h")
    link(root, at(0x1C6F30, 0x17F119), tick)
    link(tick, at(0x1303A9, 0x19F908), broker, 0xE9)
    link(broker, at(0x17FB58, 0xFAA08), client)

    req = at(
        (0x1ABF30, 0x1AB660, 0x1AC120, 0x1AB650, 0x1ABC80, 0x1AB9A0),
        (0x84FE0, 0x854E0, 0x857C0, 0x857D0, 0x857E0, 0x851E0),
    )
    prov = at((0x1AC640, 0x1AC130, 0x1AC790, 0x1AC490), (0xD8ED0, 0xD9020, 0xD93C0, 0xD9430))
    http = at((0xE9360, 0xE95B0), (0xD95F0, 0xD9A20))
    for owner, methods, addresses in (
        ("RoomRequest", REQ, req),
        ("RoomProvider", PROV, prov),
        ("Http", ("new", "process"), http),
    ):
        for method, rva in zip(methods, addresses, strict=True):
            has(rva, f"ServerBroker{owner}Handler{len(method)}{method}17h")
    handlers = set((*req, *prov, *http))
    check(len(handlers) == 12, "handler alias")
    read, send, publish = at((0xF95D0, 0xF9080, 0xF8A90), (0x6ACB0, 0x6A420, 0x6B770))
    status = at(0xE980E, 0xD9CB2)
    link(http[1], status, req[5])
    link(req[2], req[2] + 8, read, 0xE9)
    link(req[3], req[3] + 8, send, 0xE9)
    link(prov[2], prov[2] + 0x2C, publish)
    link(read, at(0xF96CD, 0x6AD9E), at(0x1AB4C0, 0xDA2A0))
    link(send, at(0xF9146, 0x6A4F8), write)
    link(req[4], at(0x1ABD56, 0x858D1), write)
    link(publish, at(0xF8B5F, 0x6B83E), at(0x19EB20, 0x85CA0))
    if old:
        link(req[1], 0x85662, 0xDA1E0)
    # All five source-line formats. The older image takes &[&str].
    sites = at(
        {72: 0x1AB6B6, 90: 0xF978E, 109: 0xF91FA, 125: 0x1ABE04, 51: 0x1AC272},
        {72: 0x855CB, 90: 0x6ADE9, 109: 0x6A526, 125: 0x85908, 51: 0xD9113},
    )
    loads = {table: load}
    for line, site in sites.items():
        owner = "provider" if line == 51 else "request"
        marker = f"] src/server_broker_room_{owner}_handler.rs:{line} - ".encode()
        check(pe.data.count(marker) == 1, f"marker {line}")
        text_rva = pe.off2va(pe.data.index(marker)) - IMAGE_BASE
        if old:
            [target] = [slot - 16 for slot, value in slots.items() if value == text_rva]
        else:
            target = text_rva - 4
        loads[target] = site
    check(len(loads) == 6, "template alias")
    direct = {
        req[5]: status,
        read: req[2] + 8,
        send: req[3] + 8,
        publish: prov[2] + 0x2C,
        broker: at(0x1303A9, 0x19F908),
        client: at(0x17FB58, 0xFAA08),
    }
    hits = edges(code, start, handlers | set(direct) | set(loads))
    for dest, site in loads.items():
        check(hits[dest] == [site + 1] and code[site - start + 1] == 0x8D, f"lea {site:x}")
    for dest, site in direct.items():
        check(hits[dest] == [site], f"direct {site:x}")
    for dest in handlers:
        check(not any(value == dest for value in slots.values()), f"pointer to {dest:x}")
        check(pack("<Q", IMAGE_BASE + dest) not in pe.data, f"absolute {dest:x}")
        for s in pe.sections:
            if s["name"] != ".pdata" and s["rawsize"]:
                offset = s["rawptr"]
                check(
                    pe.data.find(pack("<I", dest), offset, offset + s["rawsize"]) < 0,
                    f"RVA {dest:x} in {s['name']}",
                )
        short = list(short_edges(code, start, dest))
        if not old and dest == req[3]:
            # A pair of bytes inside the rel32 immediate of the _print call.
            link(0x1AB4C0, 0x1AB5D2, 0x1313150)
            check(short == [0x1AB5D3], "overlapping Jcc")
        else:
            check(not short, f"short {dest:x} {short}")
        if dest != req[5]:
            check(not hits[dest], f"unexpected reference {dest:x}")
    print("2.0.50" if old else "2.0.60", len(code), "text bytes", len(slots), "DIR64")
    print(f"Godot process {callback:x}=>{root:x}; buttons via {button:x} into {backend:x}")
    print(f"client thread {table + 24:x}->{shim:x}->{worker:x}; poll {tick:x}->{broker:x}->{client:x}")
    print(f"{len(handlers)} handlers, 1 internal HTTP edge, 3 retain callers, 5 format owners")
    if negative:
        # Synthetic, never patch the DLL. Each case must make the absence claim false.
        exercise(req[1])


def exercise(addr):
    for op in (b"\xe8", b"\xe9", b"\x0f\x85", b"\x48\x8d\x0d", b"\xff\x15", b"\xff\x25"):
        data = op + pack("<i", addr - len(op) - 4)
        check(edges(data, 0, {addr})[addr] == [int(op[0] == 0x48)], "missed rel32 control")
    for opcode in (0xEB, 0x75):
        check(
            list(short_edges(bytes((opcode, 126)), addr - 128, addr)) == [addr - 128], "missed rel8 control"
        )
    print("8 synthetic references detected")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--history", action="store_true")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    audit(False, args.negative)
    if args.history:
        audit(True, args.negative)
