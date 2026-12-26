#!/usr/bin/env python3
"""Broker connections only. In-memory Windows execution and static Mach-O checks."""

import argparse
import re
import struct
import subprocess

import capstone as cs
from unicorn import UC_HOOK_CODE
from unicorn.x86_const import UC_X86_REG_RSP as SP
from windows_broker_oracle import B, Broker, HANDLER, PORT, Peer, address, info, version, frame
from windows_providers_oracle import Providers, SECOND
from room_provider_oracle import Provider
from macos_symbols import images, MAC, DYLIB
from linux_oracle import _require as require
from stream_lifetime_oracle import CLIENT, BUFFER, RAW_DROP, DROP, TCP


def trace(vm, rva, callback):
    vm.uc.hook_add(UC_HOOK_CODE, lambda u, *args: callback(u), begin=B + rva, end=B + rva)


def frames(obj):
    # Check the actual register passed at the GraphwarStreamBuffer entry, and
    # the actual pointer received by each emulated stream primitive.
    vm = obj.vm
    expected = {}
    activity = []

    def observe(op, p):
        fd = vm.rq(p)
        require(expected[fd] == p, (op, fd, hex(p), hex(expected[fd])))
        activity.append((op, fd))

    trace(vm, 0xE7860, lambda u: observe("R", u.reg_read(vm.ARGS[1])))
    trace(vm, 0xE7C40, lambda u: observe("W", u.reg_read(vm.ARGS[0])))
    inner = obj.operation

    def handle(op, p, *rest):
        observe(op, p)
        return inner(op, p, *rest)

    obj.operation = handle
    return expected, activity


class Requests(Broker):
    def close(self, fd, *args):
        vm = self.vm
        ret = vm.rq(vm.uc.reg_read(SP)) - B
        if hasattr(self, "arc"):
            self.closes.append((fd, ret, vm.rd(self.arc + 16, 1)[0], self.u32(self.arc + 72)))
        else:
            ids = [self.u32(p) for p in self.entries(self.obj + 8, 64)]
            versions = [self.u32(p) for p in self.entries(self.obj + 56, 56)]
            self.closes.append((fd, ret, ids, versions))
        return super().close(fd, *args)


def requests():
    p = Requests()
    vm = p.vm
    p.closes = []
    addresses, events = frames(p)
    hello = version("windows")
    p.peers[71] = Peer(address(4100), frame(hello.encode()))
    obj = p.build_client(p.request, 71)
    addresses[71] = obj + 32
    require(vm.invoke(B + 0x1AB0B0, obj, p.deserialize(hello))[0] == 0, "write")
    vm.invoke(p.process_client, vm.alloc(24), obj)
    require([op for op, _ in events if len(op) == 1] == ["W", "R", "R"], events)
    # Install the actual created connection into a synthetic, unlocked Arc box.
    owner, p.arc = vm.alloc(56), vm.alloc(80)
    vm.wq(owner, p.arc)
    vm.wr(p.arc, struct.pack("<3Q", 1, 1, 0) + vm.rd(obj, 56))
    for _ in range(2):
        vm.invoke(B + 0x17F7F0, owner)
        require(p.u32(p.arc + 72) == 10**9 and vm.rd(p.arc + 16, 1) == b"\0", "unlock")
    require(p.closes == [(71, 0x17F839, 1, p.time[1])], p.closes)
    print("RequestClient +32 R/W, stop twice, close before None while locked", p.closes)
    p = Requests()
    vm = p.vm
    p.closes = []
    p.obj = p.initialize(HANDLER, 0x1ABF30, PORT)
    addresses, events = frames(p)
    for ordinal, mode in enumerate(("eof", "broadcast", "unicast"), 1):
        fd = 71 + ordinal
        cid = p.u32(B + 0x14B7A70)
        peer = p.peers[fd] = Peer(address(4000 + fd), frame(hello.encode()))
        p.accepts = [fd]
        vm.invoke(B + 0x1AB660, vm.alloc(24), p.obj)
        (pair,) = p.entries(p.obj + 8, 64)
        addresses[fd] = pair + 8 + 32
        require(vm.rq(addresses[fd]) == fd and p.u32(pair) == cid, mode)
        vm.invoke(B + 0x1AC120, p.obj)
        require(len(p.entries(p.obj + 56, 56)) == 1, "version missing")
        if mode == "eof":
            peer.end = "EOF"
            vm.invoke(B + 0x1AC120, p.obj)
        else:
            peer.writes = ["WouldBlock"]
            msg = p.deserialize(info("A"))
            if mode == "broadcast":
                vm.invoke(B + 0x1AB650, p.obj, msg)
            else:
                vm.invoke(B + 0x1ABC80, p.obj, cid, msg)
        require(
            peer.closed and not p.entries(p.obj + 8, 64) and not p.entries(p.obj + 56, 56), "not removed"
        )
    require(
        p.closes == [(72, 0xF9662, [], []), (73, 0xF90FA, [], []), (74, 0x1ABE68, [], [3])], p.closes
    )
    print("RequestServer +32 R/W, close snapshots (fd, return, clients, versions)", p.closes)


class Listen(Providers):
    def close(self, fd, *args):
        vm = self.vm
        self.timeline.append(
            ("close", fd, vm.rq(vm.uc.reg_read(SP)) - B, len(self.entries(self.obj + 8, 136)))
        )
        return super().close(fd, *args)


def providers():
    p = Listen()
    vm = p.vm
    p.timeline = []
    addresses, events = frames(p)
    p.step(accept={72: "192.0.2.1"})
    (pair,) = p.entries(p.obj + 8, 136)
    addresses[72] = pair + 8 + 48
    room = info("A", "[::1]:4101")
    p.step(feed={72: frame(room.encode()).hex()})
    trace(vm, 0x81090, lambda u: p.timeline.append(("pair", u.reg_read(vm.ARGS[0]) == pair)))
    trace(vm, 0x80FA0, lambda u: p.timeline.append(("drop-room",)))
    row = p.step(end={72: "EOF"})
    require(len(row["delta"]) == 1 and "GameRemoved" in row["delta"][0], row["delta"])
    require(p.timeline == [("pair", True), ("close", 72, 0x810A8, 0), ("drop-room",)], p.timeline)
    print("ProviderServer +48 R, EOF", p.timeline)
    p = Provider()
    vm = p.vm
    addresses, events = frames(p)
    p.peers[71] = Peer(address(4100))
    x = p.build_client(p.provider, 71)
    addresses[71] = x + 32
    require(vm.invoke(B + 0x19E840, x, p.deserialize(version("windows")))[0] == 0, "client send")
    require(any(op == "W" and fd == 71 for op, fd in events), "client send not seen")
    addresses[75] = p.obj + 96
    require(
        any(
            "RoomServerRoomProvider$u20$as$u20$core..ops..drop..Drop" in s for s in vm.text[B + 0xE5BB0]
        ),
        "Drop symbol",
    )
    entered = []
    trace(vm, 0x170070, lambda u: entered.append(u.reg_read(vm.ARGS[0])))
    for count in (0, 1, 3):
        p.construct(count, count, "Probe")
        events.clear()
        p.tick(advance=11 * SECOND)
        rooms = p.servers()
        require(len(rooms) == count and any(op == "W" and fd == 75 for op, fd in events), "room write")
        entered.clear()
        p.actions.clear()
        require(all(vm.rq(addr + 88) == 0 for addr in rooms), "no native worker threads")
        vm.invoke(B + 0xE5BB0, p.obj)
        require(rooms == entered and not p.peer.closed, "stop pointers")
        require(p.actions == [["stop", f"Probe {i + 1}"] for i in range(count)], p.actions)
        print("ProviderClient +32 W, owner +96 W, Drop", p.actions)


def game_streams(machs):
    out = []
    for arch, image in machs.items():
        arm = arch == "arm64"
        d = (
            cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_LITTLE_ENDIAN)
            if arm
            else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        )
        drop = DROP.format("graphwarrust::" + CLIENT)
        targets = [f"<graphwarrust::{BUFFER}>::{action}_event" for action in ("read", "write")]
        targets.append(RAW_DROP.format(TCP))
        by_addr = {image.one(n): n for n in targets}
        require(len(by_addr) == 3, "unexpected folding")
        # Include aliases that lack a literal graphwarrust in their paths.
        raw = subprocess.check_output(
            ["llvm-nm", "--arch=" + arch, "--defined-only", "--no-demangle", str(MAC / DYLIB)],
            text=True,
        )
        for k in by_addr:
            require(len(re.findall(rf"^{k:016x} ", raw, re.M)) == 1, ("alias", arch, k))
        fns = {
            drop: "drop_slow",
            f"<graphwarrust::{CLIENT}>::forward_event": "write_event",
            f"<graphwarrust::{CLIENT}>::disconnect": "write_event",
            f"<graphwarrust::{CLIENT}>::tick": "read_event",
            "<graphwarrust::graphwar_server_connection_handler::GraphwarServerConnectionHandler>::tick": "read_event",
            "<graphwarrust::graphwar_server_connection_handler::GraphwarServerConnectionHandler>::forward_event": "write_event",
            "<graphwarrust::graphwar_server_connection_handler::GraphwarServerConnectionHandler>::forward_connection_specific_event": "write_event",
            "<graphwarrust::graphwar_remote_event_handler::GraphwarRemoteEventHandler>::handle_client_remote_event": "write_event",
            "<graphwarrust::server_broker_request_connection::ServerBrokerRequestConnectionClient>::process": "read_event",
        }
        sites = {}
        for fn, expected in fns.items():
            start = image.one(fn)
            code = list(d.disasm_lite(image.span(start), start))
            found = []
            for a, _, op, val in code:
                sites[a] = op + " " + val
                if op not in ("call", "bl") or not val.lstrip("#").startswith("0x"):
                    continue
                target = int(val.lstrip("#"), 16)
                if target in by_addr:
                    found.append(by_addr[target].rsplit("::", 1)[1])
                    out.append([arch, fn, hex(start), hex(a), hex(target), by_addr[target]])
            require(found == [expected], (fn, found))
        probes = (
            {
                0x2B6B4: "ldr x8, [x0, #0x38]!",
                0x14CEF0: "ldr x23, [x0, #0x30]",
                0x14CF28: "ldr w8, [x0, #0x1c]!",
            }
            if arm
            else {
                0x775F4: "lea rdi, [rbx + 0x38]",
                0x36B17: "mov r13, qword ptr [rdi + 0x30]",
                0x36B5E: "lea rdi, [r13 + 0x1c]",
            }
        )
        require(probes.items() <= sites.items(), probes)
    require(len(out) == 18, "expected nine calls per architecture")
    print("Mac game and request stream calls", len(out))


def mac(machs):
    request = (
        "<graphwarrust::server_broker_request_connection::ServerBrokerRequestConnectionClient>::process"
    )
    handler = "<graphwarrust::graphwar_server_broker_handler::GraphwarServerBrokerHandler>::"
    stream = "<graphwarrust::graphwar_stream_buffer::GraphwarStreamBuffer>::"
    targets = {
        "x86_64": (0xD8250, 0x1089C0, 0x108BB0, 0x5B2150, "_close$NOCANCEL"),
        "arm64": (0x10DA5C, 0xAA97C, 0xAAB78, 0x4E304C, "_close"),
    }
    for arch, m in machs.items():
        arm = arch == "arm64"
        d = (
            cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_LITTLE_ENDIAN)
            if arm
            else cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
        )

        def instructions(name):
            pc = m.one(name)
            return {a: f"{op} {v}" for a, _, op, v in d.disasm_lite(m.span(pc), pc)}

        request_pc, read, write, close, name = targets[arch]
        require(
            (m.one(request), m.one(stream + "read_event"), m.one(stream + "write_event"))
            == (request_pc, read, write),
            "methods",
        )
        for ty in (
            "ServerBrokerRequestConnectionServer",
            "ServerBrokerProviderConnectionClient",
            "ServerBrokerProviderConnectionServer",
        ):
            require(not any(ty in n for n in m.names), "check previously unnamed role " + ty)
        imports = subprocess.check_output(
            ["llvm-objdump", "--macho", "--arch=" + arch, "--indirect-symbols", str(MAC / DYLIB)],
            text=True,
        )
        require(
            any(
                row.startswith(f"0x{close:016x} ") and row.split()[-1] == name
                for row in imports.splitlines()
            ),
            "close target",
        )
        worker = (
            "std::sys::backtrace::__rust_begin_short_backtrace::<" + handler + "start::{closure#0}, ()>"
        )
        (arc,) = [
            n
            for n in m.names
            if "ServerBrokerRequestConnectionClient" in n and n.endswith("::drop_slow")
        ]
        sites = {}
        for item in (request, handler + "process", handler + "stop", worker, arc):
            sites.update(instructions(item))
        want = (
            {
                0x10DA78: "mov x20, x0",
                0x10DAD8: "add x0, x20, #0x30",
                0x10DADC: "bl #0xaa97c",
                0x143BF0: "add x8, sp, #0x40",
                0x143C30: "add x0, x8, #0x30",
                0x143C38: "bl #0xaab78",
                0x14C474: "add x0, x25, #0x20",
                0x14C478: "bl #0x10da5c",
                0x14C22C: "ldr w0, [x20, #0x50]",
                0x14C230: "bl #0x4e304c",
                0x14C238: "str w8, [x20, #0x28]",
                0x143CDC: "bl #0x4e304c",
                0x143CE0: "str x24, [x20, #0x20]",
                0x14C7BC: "bl #0x4e304c",
                0x14C7C4: "str w8, [x21, #0x28]",
                0xDE03C: "ldr w0, [x19, #0x50]",
                0xDE040: "bl #0x4e304c",
            }
            if arm
            else {
                0xD8264: "mov r15, rsi",
                0xD8283: "add r15, 0x30",
                0xD82C5: "mov rsi, r15",
                0xD82C8: "call 0x1089c0",
                0x29D1A: "mov dword ptr [rbp - 0x230], r15d",
                0x29D8C: "lea rdi, [rbp - 0x230]",
                0x29DF7: "call 0x108bb0",
                0x35DD2: "lea rsi, [rbx + 0x20]",
                0x35DDD: "call 0xd8250",
                0x35B1A: "mov edi, dword ptr [r15 + 0x50]",
                0x35B1E: "call 0x5b2150",
                0x35B23: "mov dword ptr [r15 + 0x28], 0xffffffff",
                0x29EF4: "call 0x5b2150",
                0x29EF9: "mov qword ptr [r13 + 0x20], r15",
                0x362F4: "call 0x5b2150",
                0x362F9: "mov dword ptr [rbx + 0x28], 0xffffffff",
                0xC26DB: "mov edi, dword ptr [rbx + 0x50]",
                0xC26DE: "call 0x5b2150",
            }
        )
        require(want.items() <= sites.items(), (arch, want.items() - sites.items()))
        print("Mac", arch, "RequestClient +48 R/W, arc +80 close; other three roles unnamed")


def static_win():
    from windows_pe_check import load_dll, DEFAULT_DLL

    pe = load_dll(DEFAULT_DLL)
    d = cs.Cs(cs.CS_ARCH_X86, cs.CS_MODE_64)
    require(pe.read(0x1373E18, 2) == bytes.fromhex("ff25"), "close thunk")
    slot = 0x1373E1E + struct.unpack("<i", pe.read(0x1373E1A, 4))[0]
    require(("ws2_32.dll", "closesocket", slot) in pe.imports(), "close import")
    for va, op, dst in [
        (0x1AB0B4, "jmp", 0xE7C40),
        (0x19E844, "jmp", 0xE7C40),
        (0x1AB237, "call", 0xE7860),
        (0x1AB4E2, "call", 0xE7860),
        (0x19EC0E, "call", 0xE7860),
        (0xF9146, "call", 0xE7C40),
        (0x1ABD56, "call", 0xE7C40),
        (0xE8C90, "call", 0xE7C40),
        (0xE90FC, "call", 0xE7C40),
        (0xE9151, "call", 0xE7C40),
        (0x1AB7CD, "call", 0x12F36A0),
        (0x1AB7DB, "call", 0x12F2D10),
        (0x1AB815, "call", 0xF0D00),
        (0xF8AF4, "call", 0x81090),
        (0x810A3, "call", 0x1373E18),
        (0x810F8, "call", 0x80FA0),
        (0xE5BD7, "call", 0x170070),
        (0xE8CAC, "call", 0x170070),
    ]:
        (x,) = d.disasm_lite(pe.read(va, 5), va)
        require(x[2:] == (op, hex(dst)), x)
    print("Windows", pe.sha256, "frame targets and closesocket confirmed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Run all checks (default)")
    parser.parse_args()
    static_win()
    machs = images()
    game_streams(machs)
    mac(machs)
    requests()
    providers()
