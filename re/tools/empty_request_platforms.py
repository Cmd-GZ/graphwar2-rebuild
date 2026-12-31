#!/usr/bin/env python3
"""Exercise empty upstream requests with a real module table and an in-memory stream.

The directly invoked handler sees a fresh client's managers and no leader.
Use --windows-previous or --windows-player for a Rust 1.96 split-handler DLL.
The ELF options are independent and continue to cover Linux and Android.
server_empty_requests exercises the accepted and rejected paths in Linux rooms.
"""

import argparse
import gc
from hashlib import sha256
from pathlib import Path
from struct import pack

from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE, UC_MEM_READ
from unicorn import arm64_const as arm, x86_const as x86

from connection_removed_ingress import B, CALLER, Dispatch, HIGH
from linux_oracle import LinuxOracle
from macos_symbols import Mach, slices
from player_machine import player_elf_machines
from server_connection_oracle import frame

# Windows PCs are RVAs. The other four use image addresses.
READ = {
    "linux": 0x3DEE29,
    "android": 0x3E3AF0,
    "windows": 0x1976A2,
    "x86_64": 0x188E44,
    "arm64": 0x8EB74,
}
STAMP = bytes.fromhex("1a40fd00 00000000 c0d45407")
# Maximum accepted bytes for consecutive send calls, then accept all.
# Each failed write is followed by another request on the same stream.
WRITES = (
    (0, ()),
    (12345, (1, 1, 3, 2)),
    (7, (0,)),
    (42, (1, 0)),
    (100, (2, 0)),
    (999, (2, 3, 0)),
    (0xFFFFFFFF, ()),
)


class WindowsPlayer(Dispatch):
    """A release DLL with a split request dispatcher and a client-local registry."""

    def __init__(self, path):
        from pending_state_history import check_producer
        from windows_room_text import Player

        self.windows, self.android, self.mac = True, False, False
        self.vm = m = Player(path, "direct-chat")
        check_producer("win96", m.pe.data)
        assert m.pe.image_base == B
        m.open_client()
        self.client, self.q = m.client, m.queue
        self.pc = x86.UC_X86_REG_RIP
        self.up, self.down = m.up, m.remote
        self.event, self.stream = m.alloc(72), m.alloc(16)
        (self.send,) = [pc for pc, names in m.text.items() if "send" in names]
        print("windows player", m.pe.sha256, "up", hex(self.up), "down", hex(self.down))

    def watch_drop(self, trace):
        from unicorn import UC_HOOK_CODE

        def drop(u, pc, *_):
            if u.reg_read(self.vm.ARGS[0]) == self.event:
                trace.append("drop")

        prefix = "_ZN4core3ptr63drop_in_place$LT$gw2_rebuild..graphwar_event..GraphwarEvent$GT$17h"
        targets = [
            pc
            for pc, names in self.vm.text.items()
            if any(n.startswith(prefix) for n in names)
        ]
        assert targets
        for pc in targets:
            self.vm.uc.hook_add(UC_HOOK_CODE, drop, begin=pc, end=pc)


def install(d, send):
    """Replace only the guest send operation. Do not bypass write_all."""
    m = d.vm
    if d.windows:
        addr = d.send if isinstance(d, WindowsPlayer) else B + 0x1373E78
        assert "send" in m.text[addr]
        m.hook(addr, send)
    elif d.mac:
        m.send_packet = send
    elif d.android:
        original = m._do_import

        def external(name):
            if name == "send":
                return send(*(m.uc.reg_read(arm.UC_ARM64_REG_X0 + i) for i in range(4)))
            return original(name)

        m._do_import = external
    else:
        host = m.host

        def external(u, name):
            if name == "send":
                return send(*(u.reg_read(r) for r in (
                    x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI,
                    x86.UC_X86_REG_RDX, x86.UC_X86_REG_RCX,
                )))
            return host(u, name)

        m.host = external


def expected_chunks(tick, limits):
    raw = frame("TickReply", current_tick=tick)
    calls = []
    for chunk in (raw[:2], raw[2:]):
        while chunk:
            n = len(chunk)
            if len(calls) < len(limits):
                n = min(n, limits[len(calls)])
            calls.append((chunk, n))
            if not n:
                return calls
            chunk = chunk[n:]
    return calls


def run(arch, *, path=None, image=None, previous=False):
    if arch == "windows" and path:
        d = WindowsPlayer(path)
    else:
        d = Dispatch(arch, STAMP, path=path, image=image)
    m = d.vm
    registry = m.rq(d.client + 64)
    entries = {m.rq(p + 16) for p in LinuxOracle.buckets(m, registry + 24, 32)}
    assert len(entries) == 22
    sites = set()
    # Identify the clock from the writer in the downlink, independently
    # of the strong reference held by the upstream dispatcher.
    stores = []

    def counts():
        return {p: (m.rq(p), m.rq(p + 16)) for p in entries}

    def clock_write(u, kind, addr, size, value, owner):
        assert size == 4 and addr == owner + 0x58
        stores.append((owner, value & 0xFFFFFFFF))

    # Ref counts and borrow word occupy 24 bytes. The tick value is
    # another 64 bytes into the clock. Inlined borrows can elide stores.
    for ptr in entries:
        m.uc.hook_add(UC_HOOK_MEM_WRITE, clock_write, ptr, begin=ptr + 0x58, end=ptr + 0x5B)
    before = counts()
    assert all(borrow == 0 for _, borrow in before.values())
    clock = None
    trace, writes = [], []
    calls = []

    def access(u, kind, addr, n, value, _):
        assert (kind, addr, n) == (UC_MEM_READ, d.event, 8)
        pc = u.reg_read(d.pc) - (B if d.windows else 0)
        if path is None:
            assert pc == READ[arch]
        sites.add(pc)
        trace.append("read")

    def send(fd, ptr, n, flags, *_):
        assert fd == 42 and flags == (0x4000 if arch in ("linux", "android") else 0)
        assert len(writes) < len(calls) and 0 < n <= 64
        assert clock is not None and before[clock] == (1, 0)
        assert counts() == {**before, clock: (2, 0)}
        want, accepted = calls[len(writes)]
        assert m.rd(ptr, n) == want
        writes.append((want, accepted))
        trace.append("send")
        return accepted

    if isinstance(d, WindowsPlayer):
        d.watch_drop(trace)
        tail = ["drop", "read"] if previous else []
    else:
        tail = ["read"] if previous else []
    install(d, send)
    m.wr(d.stream, pack("<Q", 42))
    m.uc.hook_add(UC_HOOK_MEM_READ | UC_HOOK_MEM_WRITE, access, begin=d.event, end=d.event + 71)
    m.uc.ctl_flush_tb()
    observed = []
    for tag, tick, limits in ([(t, None, ()) for t in (18, 19, 20, 21, 31, 38)]
                              + [(1, *case) for case in WRITES]):
        if tag == 1:
            # Set the tick through the real reply handler.
            stores.clear()
            incoming = m.alloc(72)
            m.wr(incoming, pack("<QI60x", HIGH + 2, tick))
            m.invoke(d.down, incoming, d.client, d.client + 64)
            if clock is None:
                ((clock, _),) = stores
            assert stores == [(clock, tick)] and counts() == before
            calls = expected_chunks(tick, limits)
        stores.clear()
        trace.clear()
        writes.clear()
        request = pack("<Q", HIGH + tag) + b"\xa5" * 64
        m.wr(d.event, request)
        m.invoke(d.up, CALLER, d.event, d.stream, d.client, d.client + 64)
        assert trace == ["read"] + ["send"] * len(calls) + tail, (arch, tag, trace)
        assert not stores and writes == calls and d.queues() == ([], []) and counts() == before
        assert m.rd(d.event, 72) == request and m.rq(d.stream) == 42
        observed.append((tag, tick, tuple(writes)))
    assert len(sites) == 1 + previous
    print(arch, "requests", len(observed), "read sites", sorted(map(hex, sites)),
          "send calls", sum(len(c) for _, _, c in observed))
    return observed


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, action="append", default=[])
    parser.add_argument("--previous", type=Path, action="append", default=[])
    parser.add_argument("--windows-player", type=Path, action="append", default=[])
    parser.add_argument("--windows-previous", type=Path, action="append", default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    machines = player_elf_machines(args.player, args.previous)
    truth = run("linux")
    for arch in ("android", "windows"):
        assert run(arch) == truth
    extra = [b"panic_already", b"__rust_dealloc", b"3Utc3now", b"5stdio6__print",
             b"5alloc3fmt6format12format_inner"]
    images = slices()
    assert set(images) == {"x86_64", "arm64"}
    for arch, data in images.items():
        assert run(arch, image=Mach(arch, data, extra_crates=extra)) == truth
        gc.collect()
    for path, machine in machines.items():
        arch = "android" if machine == 183 else "linux"
        assert run(arch, path=path, previous=path in args.previous) == truth
        gc.collect()
    seen = set()
    for path in args.windows_previous + args.windows_player:
        digest = sha256(path.read_bytes()).digest()
        assert digest not in seen, "duplicate Windows DLL"
        seen.add(digest)
        assert run("windows", path=path, previous=path in args.windows_previous) == truth
        gc.collect()
    if not machines and not seen:
        print("Reference only. Player comparison not run.")


if __name__ == "__main__":
    main()
