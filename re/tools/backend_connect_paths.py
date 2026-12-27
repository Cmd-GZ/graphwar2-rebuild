#!/usr/bin/env python3
"""Compare the supplied 2.0.60 backend connection paths with optional Linux players.

Each client is a synthetic 72-byte value. Record its users and replacements,
including a counterfactual removal at resubscribe. No socket or scene is used.
"""

import argparse
import struct
import subprocess
from pathlib import Path

from unicorn import UC_HOOK_CODE, arm64_const as arm, x86_const as x86

from gdext_layout import player_layout
from join_buttons import machines
from macos_closures import direct_calls
from owner_drop_oracle import player_image
from player_machine import Machine, rustc_196
from v2_task_d12_calls import MiniEmu
from room_lookup_oracle import V4, V6, socket

MASK = (1 << 64) - 1
PORT = 0xA57C
NAME = b"Graphwar Game"
MISSING = b"Server failed to start, cannot connect client."
PREFIX = b"] src/graphwar_backend.rs:142 - "
OWNED = b"\x01[\xc0 " + PREFIX + b"\xc0\x01\n\x00"
ROLES = "port new recorder install connect drop refresh guard alloc free send now print".split()

# Windows addresses are RVAs. The wrappers for the other images use VAs.
# fmt: off
SITES = {
    "Linux": (0x515590, 0x44F2B0, 0x517690, 0x3D5260, 0x469C70, 0x518320, 0x5215A0,
              0x514D80, 0x5280A0, 0x528060, 0x528070, 0x3D3530, 0x74B510, 0x906630),
    "Windows": (0x12F7B0, 0x16FAC0, 0x1325D0, 0x18CE30, 0x4ED30, 0x1332B0, 0x13DF20,
                0x12ED70, 0x1E3190, 0x1E3150, 0x1E3160, 0x18C9C0, 0x48B850, 0x1313150),
    "Android": (0x407848, 0x482A5C, 0x409C70, 0x3D7E3C, 0x49F5B0, 0x40AAE0, 0x417758,
                0x407114, 0x4D9400, 0x4D93F0, 0x4D93F4, 0x3D7A40, 0x6C30F8, 0x81A7FC),
    "macOS arm64": (0x149628, 0x14A228, 0xB9BB4, 0xEF8C4, 0x21EE4, 0xBA854, 0x1421A4,
                    0x149054, 0x174080, 0x174070, 0x174074, 0xEDB20, 0x353E88, 0x494A78),
    "macOS x86_64": (0x311C0, 0x31EA0, 0x90E80, 0x4C760, 0x6E960, 0x91940, 0x27C80,
                     0x30B60, 0x196400, 0x1963C0, 0x1963D0, 0x4C520, 0x3CDBC0, 0x55B230),
}
# fmt: on


def words(*xs):
    return struct.pack(f"<{len(xs)}Q", *xs)


class Player(MiniEmu):
    """Index non-generic methods by exact demangled name. Only emulate mapped guest memory."""

    def __init__(self, path):
        image, self.symbols = player_image(path)
        layout = player_layout(image.data, arch="x86_64")
        print(f"Player {path} {layout.sha256}")
        super().__init__(image, dispatch_all=False)
        old = rustc_196(path)
        self.empty = 4 if old else MASK - 1
        drop = "drop_in_place" if old else "drop_glue"
        owner = "<gw2_rebuild::graphwar_backend::GraphwarBackend>::"
        self.local, self.remote = [
            self.entry(owner + f"start_client_to_{route}_server", optional=route == "local")
            for route in ("local", "remote")
        ]
        assert not any(n.startswith(owner + "network_client") for _, n in self.symbols)
        targets = (
            "<gw2_rebuild::graphwar_game_server::GraphwarGameServer>::get_server_port",
            "<gw2_rebuild::graphwar_game_client::GraphwarGameClient>::new",
            "<gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder>::new",
            "<gw2_rebuild::graphwar_module_container::GraphwarModuleContainer>::add_module::"
            "<gw2_rebuild::graphwar_game_recorder::GraphwarGameRecorder>",
            "<gw2_rebuild::graphwar_game_client::GraphwarGameClient>::connect",
            f"core::ptr::{drop}::<gw2_rebuild::graphwar_game_client::GraphwarGameClient>",
            owner + "resubscribe_to_events",
            "__rustc::__rust_no_alloc_shim_is_unstable_v2",
            "__rustc::__rust_alloc",
            "__rustc::__rust_dealloc",
            "<gw2_rebuild::graphwar_event_queue::GraphwarEventQueue>::add_event",
            "<chrono::offset::utc::Utc>::now",
            "std::io::stdio::_print",
        )
        self.sites = {self.entry(t): key for key, t in zip(ROLES, targets, strict=True)}

        client = "<gw2_rebuild::graphwar_game_client::GraphwarGameClient>::"
        self.rec = self.entry(client + "start_game_recorder", optional=True)
        self.rename = self.entry(client + "request_game_name_change", optional=True)
        # Only the room-name copy may reach this imported function. Do not bind libc globally.
        self.copy = self.alloc(16)
        for line in subprocess.check_output(["readelf", "-rW", path], text=True).splitlines():
            fields = line.split()
            if len(fields) >= 5 and fields[2] == "R_X86_64_GLOB_DAT" and fields[4].split("@")[0] == "memcpy":
                got = int(fields[0], 16)
                assert self.rq(got) == 0
                self.wq(got, self.copy)

    def contains(self, method, ret):
        return method is not None and method < ret < min(pc for pc, _ in self.symbols if pc > method)

    def entry(self, name, optional=False):
        hits = {pc for pc, n in self.symbols if n == name}
        assert not any(n.startswith(name + "::<") for _, n in self.symbols), ("generic", name)
        if optional and not hits:
            return None
        assert len(hits) == 1, (name, hits)
        return hits.pop()

    rd, wr, rq = Machine.rd, Machine.wr, Machine.rq

    def wq(self, ptr, val):
        self.wr(ptr, words(val))


def require_order(name, kind, observed, expected):
    if observed != expected:
        raise AssertionError((name, kind, observed, expected))


def probe(name, m, remote, reference=None):
    player = isinstance(m, Player)
    traces = {}
    forwarding, logs = set(), set()
    win = name == "Windows"
    mac = name.startswith("macOS")
    a64 = name == "Android" or name.endswith("arm64")
    if a64:
        pc, sp, result, second = (
            arm.UC_ARM64_REG_PC,
            arm.UC_ARM64_REG_SP,
            arm.UC_ARM64_REG_X0,
            arm.UC_ARM64_REG_X1,
        )
        args = (result, second, arm.UC_ARM64_REG_X2)
    else:
        pc, sp, result, second = (
            x86.UC_X86_REG_RIP,
            x86.UC_X86_REG_RSP,
            x86.UC_X86_REG_RAX,
            x86.UC_X86_REG_RDX,
        )
        args = m.ARGS[:3] if win else (x86.UC_X86_REG_RDI, x86.UC_X86_REG_RSI, second)
    u = m.uc
    base = m.pe.image_base if win else 0
    if player:
        local, sites = m.local, m.sites
    else:
        local, *locations = [base + x for x in SITES[name]]
        sites = dict(zip(locations, ROLES, strict=True))
    assert len(sites) == len(ROLES)
    if name == "Linux":
        assert m.rq(0x9BAA90) == local and m.rq(0x9BAAB0) == remote
        for record, where in [(0x9622C0, (84, 22)), (0x962320, (222, 26))]:
            filename, count, line, col = struct.unpack("<QQII", m.rd(record, 24))
            assert m.rd(filename, count) == b"src/graphwar_game_client.rs"
            assert (line, col) == where
    if win:
        assert local == m.method(
            ("graphwar_backend", "GraphwarBackend"), "start_client_to_local_server", 0x12F7B0
        )
    if mac:
        owner = "<graphwarrust::graphwar_backend::GraphwarBackend>::"
        assert m.image.one(owner + "start_client_to_local_server") == local
        assert m.image.one(owner + "start_client_to_remote_server") == remote
        assert not any("::network_client" in n for n in m.image.names)
        root = m.image.one("<graphwarrust::graphwar_root_node::GraphwarRootNode>::process_button_pressed")
        assert [dst for _, dst in direct_calls(m.image, root) if dst in {local, remote}] == [
            local,
            remote,
            local,
        ]
        client = "<graphwarrust::graphwar_game_client::GraphwarGameClient>::"
        for key in ("new", "connect"):
            assert sites[m.image.one(client + key)] == key
    be, cfg, q, container, recorder, addr, old = [m.alloc(n) for n in (0x500, 48, 88, 96, 80, 32, 16)]
    stack = (m.alloc(0x8000) + 0x4000) & -16
    stop = m.alloc(16)
    slot = be + (0x1E8 if win else 0x1E0)
    new_client = words(q, *range(1, 8), container)
    old_client = bytes(range(1, 73))
    witness = 0x35A9E
    callsites = {"local": {}, "remote": {}}
    frame = None

    def enter_rec(uc, ip, *_):
        nonlocal outer
        assert outer is None and events[-1] == "new"
        assert uc.reg_read(args[0]) == frame and m.rd(frame, 72) == new_client
        rsp = uc.reg_read(sp)
        outer = rsp, m.rq(rsp)
        assert m.contains(remote if address else local, outer[1])

    def copy_room(uc, ip, *_):
        nonlocal copied
        assert not copied and kind in ("local", "replace") and events[-1] == "alloc"
        a, b, c = [uc.reg_read(r) for r in args]
        rsp = uc.reg_read(sp)
        end = m.rq(rsp)
        assert m.contains(m.rename, end)
        assert len(allocated) == 2 and (a, b, c) == (allocated[1], allocated[0], len(NAME))
        assert m.rd(b, c) == NAME and m.rq(q + 16) == MASK
        m.wr(a, m.rd(b, c))
        uc.reg_write(result, a)
        uc.reg_write(sp, rsp + 8)
        uc.reg_write(pc, end)
        copied = True

    if player:
        u.hook_add(UC_HOOK_CODE, copy_room, begin=m.copy, end=m.copy)
        if m.rec is not None:
            u.hook_add(UC_HOOK_CODE, enter_rec, begin=m.rec, end=m.rec)

    def at(uc, ip, *_):
        nonlocal frame
        key = sites[ip]
        events.append(key)
        a, b, c = [uc.reg_read(r) for r in args]
        rsp = uc.reg_read(sp)
        end = uc.reg_read(arm.UC_ARM64_REG_LR) if a64 else m.rq(rsp)
        # Both routes can call one out-of-line recorder wrapper. Keep executing
        # its body, and compare the two outer call sites in the backend.
        site = end - base
        if outer is not None and key in ("recorder", "install"):
            assert m.contains(m.rec, end) and rsp < outer[0] and m.rq(outer[0]) == outer[1]
            site = outer[1]
        if player and key in ("new", "recorder", "install", "connect", "drop", "refresh"):
            assert m.contains(remote if address else local, site), (name, key, hex(site))
        callsites["remote" if address else "local"][key] = site
        rc = witness
        if key == "port":
            assert not address and a == be + 0x60
            uc.reg_write(second, PORT)
            rc = int(kind != "no-port")
        elif key == "new":
            target, supplied, config = (uc.reg_read(arm.UC_ARM64_REG_X8), a, b) if a64 else (a, b, c)
            assert config == cfg and m.rq(cfg) == 3
            if address:
                assert m.rd(supplied, 32) == address and m.rd(addr, 32) == address
                forwarding.add("forwarded" if supplied == addr else "copied")
            else:
                value = m.rd(supplied, 32)
                expect = socket("::1", PORT)
                assert value[:2] == expect[:2] and value[4:30] == expect[4:30], (value, expect)
            frame = target
            m.wr(target, new_client)
        elif key == "recorder":
            assert (a, b, c) == (frame + 8, q, container)
            assert (m.rq(q), m.rq(container + 8), m.rq(container + 16)) == (3, 4, MASK)
            rc = recorder
        elif key == "install":
            assert (a, b, m.rq(container + 16)) == (container + 24, recorder, MASK)
        elif key == "connect":
            assert a == frame and m.rd(a, 72) == new_client and not m.rq(container + 16)
            assert m.rd(slot, 72) == initial
        elif key == "drop":
            assert a == slot and m.rd(a, 72) == old_client
        elif key == "refresh":
            assert a == be and m.rd(slot, 72) == new_client
            assert m.rd(be + 0xF8, 24) == words(16, old, 3)
            if kind == "clear":
                m.wq(slot, 0)
        elif key == "alloc":
            assert b == 1 and a == (len(MISSING) if kind == "no-port" else len(NAME))
            assert m.rq(q + 16) == (MASK if allocated else 0)
            rc = m.alloc(a)
            allocated.append(rc)
        elif key == "free":
            if kind == "no-port":
                assert (a, b, c) == (allocated[0], len(MISSING), 1)
                assert m.rd(a, b) == MISSING
            else:
                assert (a, b, c) == (old, 16, 1)
                assert m.rd(allocated[0], len(NAME)) == NAME and not m.rq(q + 16)
        elif key == "send":
            assert a == q + 24 and m.rq(q + 16) == MASK
            assert m.rq(b) == (1 << 63) + 22
            assert m.rd(b + 8, 24) == words(len(NAME), allocated[1], len(NAME))
            assert allocated[0] != allocated[1] and m.rd(allocated[1], len(NAME)) == NAME
        elif key == "print":
            assert len(allocated) == 1, f"{name} expected a separately allocated error message"
            assert m.rd(allocated[0], len(MISSING)) == MISSING
            if player or name == "Linux":
                assert m.rd(m.rq(b + 16), 24) == words(len(MISSING), allocated[0], len(MISSING))
                assert m.rd(a, len(OWNED)) == OWNED
            logs.add("owned")
        else:
            assert key in ("now", "guard")
        uc.reg_write(result, rc)
        if not a64:
            uc.reg_write(sp, rsp + 8)
        uc.reg_write(pc, end)

    for site in sites:
        u.hook_add(UC_HOOK_CODE, at, begin=site, end=site)

    rows = []
    for kind, address in [
        ("missing", None),
        ("no-port", None),
        ("local", None),
        ("replace", None),
        ("clear", None),
        ("v4", V4),
        ("v6", V6),
    ]:
        if not address and local is None:
            continue
        events, allocated = [], []
        outer, copied = None, False
        m.wr(be, bytes(0x500))
        if kind == "missing":
            m.wq(be + 0x60, m.empty if player else MASK - 1 if mac else 4)
        initial = bytes(72) if kind in ("local", "v4") else old_client
        m.wr(slot, initial)
        m.wq(slot - 16, cfg)
        m.wr(be + 0xF8, words(16, old, 3))
        m.wr(cfg, words(2, 1))
        m.wr(q, words(2, 1, 0))
        m.wr(container, words(2, 3, 0))
        m.wr(addr, address or bytes(32))
        u.reg_write(result, 0x5A5A5A5A)
        u.reg_write(args[0], be)
        u.reg_write(args[1], addr if address else 0xDEAD)
        if a64:
            u.reg_write(arm.UC_ARM64_REG_LR, stop)
            u.reg_write(sp, stack)
        else:
            u.reg_write(sp, stack - 8)
            m.wq(stack - 8, stop)
        u.emu_start(remote if address else local, stop, count=800)
        assert u.reg_read(pc) == stop and u.reg_read(sp) == stack
        got = u.reg_read(result)
        # Witness is a callee-clobbered register. Neither method normalizes it.
        if kind == "missing":
            assert got == (be + 0x60 if a64 else 0x5A5A5A5A)
        else:
            assert got == witness
        if kind in ("missing", "no-port"):
            expected = [] if kind == "missing" else "port now guard alloc print free".split()
            assert m.rd(slot, 72) == initial and m.rq(cfg) == 2
        else:
            expected = [] if address else ["port"]
            expected += "new recorder install connect".split()
            if initial == old_client:
                expected.append("drop")
            expected.append("refresh")
            if not address:
                expected.extend("guard alloc free".split())
                if kind != "clear":
                    expected.extend("guard alloc send".split())
                assert m.rd(be + 0xF8, 24) == words(13, allocated[0], 13)
            if kind == "clear":
                assert not m.rq(slot)
            else:
                assert m.rd(slot, 72) == new_client
        if reference is not None:
            expected = reference[kind]
        require_order(name, kind, events, expected)
        traces[kind] = events
        if address or kind in ("missing", "no-port"):
            assert m.rd(be + 0xF8, 24) == words(16, old, 3)
        assert not m.rq(q + 16)
        rows.append((kind, hex(got)))
    shared = "new recorder install connect drop refresh".split()
    if local is not None:
        assert all(callsites["local"][key] != callsites["remote"][key] for key in shared)
    assert len(forwarding) == 1
    if player:
        # Swap connect and drop in the observed trace and require the same check to reject it.
        wrong = traces["v6"].copy()
        i, j = wrong.index("connect"), wrong.index("drop")
        wrong[i], wrong[j] = wrong[j], wrong[i]
        try:
            require_order(name, "v6", wrong, reference["v6"])
        except AssertionError:
            pass
        else:
            raise AssertionError("accepted replacement before connect")
        entry = hex(local) if local is not None else "MISSING (5 local cases NOT RUN)"
        print(
            f"local={entry} remote={remote:#x} address={next(iter(forwarding))} "
            f"log={next(iter(logs), 'NOT RUN')} swapped connect/drop rejected"
        )
    print(name, len(rows), "cases", rows)
    return traces, forwarding, logs


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--player", type=Path, action="append", default=[], help="unstripped x86_64 player ELF")
    opts = p.parse_args()
    if not __debug__:
        raise RuntimeError("Assertions are required")
    seen, reference = [], None
    for name, m, remote, *_ in machines():
        traces, forwarding, logs = probe(name, m, remote)
        assert forwarding == {"forwarded"} and logs == {"owned"}, (name, forwarding, logs)
        if name == "Linux":
            reference = traces
        seen.append(name)
    assert sorted(seen) == sorted(SITES) and reference
    failures = []
    for path in opts.player:
        m = Player(path)
        traces, forwarding, logs = probe("Player", m, m.remote, reference)
        if m.local is None:
            failures.append((str(path), "no independent local symbol"))
        elif logs != {"owned"}:
            failures.append((str(path), "missing dynamic error text"))
        if forwarding != {"forwarded"}:
            failures.append((str(path), "remote SocketAddr passed by copy"))
    if failures:
        raise SystemExit(f"Checks incomplete or divergent: {failures}")
