#!/usr/bin/env python3
"""Observe the profile loan through actual game-client construction.

Run with --check [--negative] [--previous ELF] [--player ELF].
For each original, also enter three backend methods. Stop after the real
constructor returns, before recorder setup, a connection attempt or playback.
The harness provides the server port, mock profile storage and OS primitives.
"""

import argparse
from pathlib import Path
from struct import pack
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_WRITE, UC_HOOK_MEM_READ
from unicorn import arm64_const as arm, x86_const as x86

from backend_connect_paths import PORT, SITES as CONNECT
from history_recording_pair import LinuxRoom, ArmRoom, MAGIC
from linux_oracle import LinuxOracle, _require as check
from macos_closures import direct_calls
from macos_machine import MachMachine, mac_imports
from macos_symbols import images
from player_client_machine import REPLAY_ENDPOINT
from player_machine import player_elf_machines
from replay_launch import SITES as REPLAY
from room_lookup_oracle import socket, V4, V6
from windows_machine import WindowsMachine
from windows_pe_check import IMAGE_BASE as B

# Windows RVAs, otherwise image addresses.
# Remote start, subscribe, loan, return.
ORIGINAL = {
    "Linux": (0x5159A0, 0x3D38F0, 0x51790B, 0x517F2C),
    "Android": (0x407B9C, 0x486BC8, 0x409E98, 0x40A624),
    "Windows": (0x12FBE0, 0x134960, 0x132863, 0x132ECB),
    "macOS x86_64": (0x31590, 0x33040, 0x91101, 0x91613),
    "macOS arm64": (0x149968, 0xEDE7C, 0xB9DD0, 0xBA454),
}
MASK = (1 << 64) - 1


def valid_addr(data, expected):
    if expected[:2] == bytes(2):
        check(data[:8] == expected[:8], "IPv4 address")
    else:
        check((data[:2], data[4:30]) == (expected[:2], expected[4:30]), "IPv6 address")


class Returned(Exception):
    """Stop just after GameClient::new returns to the backend."""


class Windows(WindowsMachine):
    ARENA = 16 << 20


def platform(label, image=None, path=None):
    if label == "Windows":
        m = Windows()
        m.memory_imports()
        tls = m.alloc(16)
        m.hook(B + 0xE2700, lambda *_: tls)
        m.hook(B + 0x12F2D10, lambda *_: (321, 654321))
        return m
    if image is None:
        return ArmRoom(path) if label == "Android" else LinuxRoom(path)
    m = MachMachine(image, lse=True)
    pc = 0x486F04 if m.arm else 0x54A18D

    def clock(u, p, n, _):
        check(u.reg_read(m.args[0]) == 8, "clock ID")
        m.wr(u.reg_read(m.args[1]), pack("<QQ", 1234, 5678))
        u.reg_write(m.result, 0)
        u.reg_write(m.pc, p + n)

    m.uc.hook_add(UC_HOOK_CODE, clock, begin=pc, end=pc)
    mac_imports(m, random_bytes=bytes(range(16)), mutexes={})
    return m


class Client:
    def __init__(self, label, image=None, path=None, previous=False):
        self.label = label
        self.path = path
        self.previous = previous
        self.m = m = platform(label, image, path)
        self.a64 = a64 = label in ("Android", "macOS arm64")
        self.win = win = label == "Windows"
        self.base = base = B if win else 0
        self.pc = arm.UC_ARM64_REG_PC if a64 else x86.UC_X86_REG_RIP
        self.args = (
            (
                arm.UC_ARM64_REG_X0,
                arm.UC_ARM64_REG_X1,
                arm.UC_ARM64_REG_X2,
                arm.UC_ARM64_REG_X3,
            )
            if a64
            else m.ARGS[:4]
            if win
            else (
                x86.UC_X86_REG_RDI,
                x86.UC_X86_REG_RSI,
                x86.UC_X86_REG_RDX,
                x86.UC_X86_REG_RCX,
            )
        )
        remote, sub, _, _ = ORIGINAL[label]
        local, port, ctor = CONNECT[label][:3]
        replay = REPLAY[label][0]
        check(ctor == REPLAY[label][1], "constructor role")
        self.ctor = m.ctor if path else base + ctor
        self.entries = {
            "replay": base + replay,
            "local": base + local,
            "v4": base + remote,
            "v6": base + remote,
        }
        if path:
            sub = m.pick("::GraphwarEventHandler>::subscribe_to_event")
        else:
            sub += base
            self.watch(base + port, self.port)
            if label in ("Linux", "Android"):
                check(m.ctor == self.ctor)
            if win:
                check(
                    self.ctor
                    == m.method(
                        ("graphwar_game_client", "GraphwarGameClient"), "new", ctor
                    )
                )
            if image:
                check(
                    self.ctor
                    == image.one(
                        "<graphwarrust::graphwar_game_client::GraphwarGameClient>::new"
                    )
                )
        self.cfg = m.alloc(224)
        self.be = m.alloc(0x500)
        self.addr = m.alloc(32)
        self.cfg_slot = self.be + (0x1D8 if win else 0x1D0)
        self.watch(self.ctor, self.enter)
        self.watch(sub, self.subscribe)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.write, begin=self.cfg, end=self.cfg + 223)
        m.uc.hook_add(
            UC_HOOK_MEM_READ, self.read_payload, begin=self.cfg + 16, end=self.cfg + 223
        )
        self.exits = set()
        self.callers = {}

    def watch(self, pc, f):
        self.m.uc.hook_add(UC_HOOK_CODE, f, begin=pc, end=pc)

    def ret(self, u):
        return (
            u.reg_read(arm.UC_ARM64_REG_X30)
            if self.a64
            else self.m.rq(u.reg_read(x86.UC_X86_REG_RSP))
        )

    def port(self, u, *_):
        check(self.route == "local" and not self.got_port)
        check(u.reg_read(self.args[0]) == self.be + 0x60)
        self.got_port = True
        ret = self.ret(u)
        if not self.a64:
            u.reg_write(x86.UC_X86_REG_RSP, u.reg_read(x86.UC_X86_REG_RSP) + 8)
        u.reg_write(self.args[0] if self.a64 else x86.UC_X86_REG_RAX, 1)
        u.reg_write(self.args[1] if self.a64 else x86.UC_X86_REG_RDX, PORT)
        u.reg_write(self.pc, ret)

    def enter(self, u, *_):
        check(not self.client)
        a, b, c = (u.reg_read(r) for r in self.args[:3])
        self.client, ptr, cfg = (
            (u.reg_read(arm.UC_ARM64_REG_X8), a, b) if self.a64 else (a, b, c)
        )
        check(self.client and cfg == self.profile, "incoming profile")
        valid_addr(self.m.rd(ptr, 32), self.endpoint)
        if self.route:
            check(self.m.rq(self.cfg) == self.initial + 1, "backend clone")
            ret = self.ret(u)
            self.callers[self.route] = ret - self.base
            if ret not in self.exits:
                self.watch(ret, self.exit)
                self.exits.add(ret)

    def exit(self, u, pc, *_):
        check(self.client and self.callers[self.route] == pc - self.base)
        raise Returned

    def subscribe(self, u, *_):
        _, ptr, n, obj = (u.reg_read(r) for r in self.args)
        check(0 < n < 128, "event name")
        name = self.m.rd(ptr, n)
        self.counts.append(self.m.rq(self.cfg))
        if name == b"connected_to_server_event":
            self.connected.append((len(self.subs), self.m.rq(obj)))
            # The second callback belongs to TCP. Confirm its Rc and registry after return.
            if len(self.subs) == 1:
                self.reg = self.m.rq(self.m.rq(obj) + 88)
        self.subs.append(name)

    def read_payload(self, *_):
        raise AssertionError("accessed dummy profile payload")

    def write(self, u, k, p, n, v, _):
        check((p, n) == (self.cfg, 8), "unexpected profile field")
        # Rc<RefCell<Container>>: registry length and the borrow word.
        snap = (
            (self.m.rq(self.reg + 48), self.m.rq(self.reg + 16)) if self.reg else None
        )
        self.log.append((len(self.subs), v, u.reg_read(self.pc) - self.base, snap))

    def run(self, route=None, initial=3):
        m = self.m
        self.route = route
        self.initial = initial
        self.profile = self.cfg if initial else 0
        self.log = []
        self.reg = 0
        self.counts = []
        self.subs = []
        self.connected = []
        self.client = 0
        self.got_port = False
        self.endpoint = {
            None: REPLAY_ENDPOINT,
            "replay": REPLAY_ENDPOINT,
            "v4": V4,
            "v6": V6,
            "local": socket("::1", PORT),
        }[route]
        m.wr(self.cfg, pack("<3Q", initial or 17, 7, 0))
        m.wr(self.addr, self.endpoint)
        if route:
            m.wr(self.be, bytes(0x500))
            m.wr(self.cfg_slot, pack("<Q", self.cfg))
            target = self.entries[route]
            try:
                if self.label == "Android":
                    m.call(target, (self.be, self.addr), max_steps=4000000)
                else:
                    m.invoke(target, self.be, self.addr)
            except Returned:
                pass
            else:
                raise AssertionError("no constructor return")
            check(m.rq(self.cfg_slot) == self.cfg)
        else:
            out = m.alloc(72)
            if self.label == "Android":
                m.call(
                    self.ctor,
                    (self.addr, self.profile, 0, 0),
                    sret=out,
                    max_steps=4000000,
                )
                check(m.uc.reg_read(self.pc) == MAGIC)
            elif self.a64:
                m.uc.reg_write(arm.UC_ARM64_REG_X8, out)
                m.invoke(self.ctor, self.addr, self.profile, 0, 0)
            elif self.win:
                m.invoke(self.ctor, out, self.addr, self.profile, 0)
            else:
                m.invoke(self.ctor, out, self.addr, self.profile, 0, 0)
            check(self.client == out)
        check(self.got_port == (route == "local"))
        self.verify()

    def verify(self):
        m = self.m
        queue = m.rq(self.client)
        registry = m.rq(self.client + 64)
        owners = {}
        for b in LinuxOracle.buckets(m, self.client + 16, 56):
            for v in LinuxOracle.buckets(m, b + 8, 24):
                rc = m.rq(m.rq(v + 8))
                owners.setdefault(rc, []).append(m.rq(b))
        (tcp,) = [r for r, t in owners.items() if 7 in t and 0 in t]
        (loc,) = [r for r, t in owners.items() if sorted(t) == [7, 13, 14]]
        check(len(owners[tcp]) == 26)
        check(
            len(self.connected) == 3
            and self.connected[1][1] == tcp
            and self.connected[2][1] == loc,
            "connected owners",
        )
        check(self.reg == registry, "registry identity")
        check(
            m.rq(tcp + 64) == tcp
            and m.rq(tcp + 80) == queue
            and m.rq(tcp + 88) == registry
        )
        check(
            m.rq(loc + 56) == loc
            and m.rq(loc + 64) == queue
            and m.rq(loc + 72) == registry
        )
        check(m.rq(loc + 80) == self.profile, "stored profile")
        registered = [m.rq(b + 16) for b in LinuxOracle.buckets(m, registry + 24, 32)]
        check(tcp in registered and loc in registered)
        valid_addr(m.rd(tcp + 32, 32), self.endpoint)
        check(
            [i for i, _ in self.connected] == [0, 1, 27],
            "connected registration order",
        )
        check(m.rq(self.cfg + 8) == 7, "weak count")
        check(
            m.rq(self.cfg) == (self.initial or 17) + int(bool(self.route)),
            "final strong count",
        )
        check(m.rq(registry + 16) == 0 and m.rq(registry + 48) == 22, "final registry")
        self.timeline(self.log, self.counts)
        if not self.path and self.initial:
            check(
                tuple(s for _, _, s, _ in self.log[-2:]) == ORIGINAL[self.label][-2:],
                "loan instruction addresses",
            )

    def timeline(self, log, counts):
        incoming = (self.initial or 17) + int(bool(self.route))
        loan = bool(self.initial) and not self.previous
        changes = [(0, incoming, None)] if self.route else []
        if loan:
            changes.extend([(27, incoming + 1, (2, MASK)), (69, incoming, (22, 0))])
        seen = [(i, v, snap) for i, v, _, snap in log]
        check(
            seen == changes,
            f"strong writes after N subscriptions: {seen}, expected {changes}",
        )
        check(
            counts == [incoming] * 27 + [incoming + int(loan)] * 42,
            "strong count during subscriptions",
        )

    def negative(self):
        check(not self.previous and not self.route and self.initial == 3)
        (i, v, p, s), (j, w, q, t) = self.log
        bad = self.counts.copy()
        bad[28] -= 1
        cases = [
            ([], [3] * 69),  # final count unchanged
            ([(i - 1, v, p, s), self.log[1]], self.counts),  # too early
            ([(i, v, p, (2, 0)), self.log[1]], self.counts),  # registry not borrowed
            (
                [self.log[0], (j - 1, w, q, t)],
                self.counts,
            ),  # drop before last registration
            ([self.log[0], (j, w, q, (21, 0))], self.counts),  # incomplete registry
            (self.log, bad),  # short loan
        ]
        for log, counts in cases:
            try:
                self.timeline(log, counts)
            except AssertionError as e:
                check(str(e).startswith("strong "), str(e))
            else:
                raise AssertionError("negative timeline accepted")
        return len(cases)


def check_mac(im):
    def fn(module, name, method):
        return im.one(f"<graphwarrust::graphwar_{module}::Graphwar{name}>::{method}")

    def edge(caller, target, n=1):
        sites = [a for a, p in direct_calls(im, caller) if p == target]
        check(len(sites) == n, f"unexpected calls {caller:x} -> {target:x}, {sites}")
        return ",".join(hex(s) for s in sites)

    ctor = fn("game_client", "GameClient", "new")

    def client(method):
        return fn("client_connection_handler", "ClientConnectionHandler", method)

    def remote(method):
        return fn("remote_event_handler", "RemoteEventHandler", method)

    down = remote("handle_server_remote_event")
    up = remote("handle_client_remote_event")
    sites = [
        edge(fn("backend", "Backend", "start_client_to_" + route), ctor)
        for route in ("local_server", "remote_server", "replay")
    ]
    tcp = client("new")
    inject = fn("replay_player", "ReplayPlayer", "inject_events")
    server = fn("server_connection_handler", "ServerConnectionHandler", "tick")
    print(
        f"Mac local/remote/replay {','.join(sites)} -> {ctor:#x}, {edge(ctor, tcp)} -> {tcp:#x}. tick {edge(client('tick'), down, 2)} + replay {edge(inject, down)} -> {down:#x}. server {edge(server, up, 2)} -> {up:#x}"
    )


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--negative", action="store_true")
    ap.add_argument(
        "--player",
        type=Path,
        action="append",
        default=[],
        help="ELF expected to reproduce the original profile lifetime",
    )
    ap.add_argument(
        "--previous",
        type=Path,
        action="append",
        default=[],
        help="ELF expected to move the profile immediately",
    )
    args = ap.parse_args()
    check(__debug__, "Run without -O: upstream emulators require assertions")
    machines = player_elf_machines(args.player, args.previous)
    mac = images()
    check(set(mac) == {"x86_64", "arm64"})

    def test(c):
        c.run()
        if c.path:
            print(c.path)
        writes = " ".join(f"{i}/{v}@{site:#x}" for i, v, site, _ in c.log)
        neg = c.negative() if args.negative and not c.previous else 0
        c.run(initial=1)
        c.run(initial=0)
        routes = []
        if not c.path:
            c = Client(c.label, mac.get(c.label.removeprefix("macOS ")))
            for k in ["replay", "local", "v4", "v6"]:
                c.run(k, 2)
                routes.append(f"{k}@{c.callers[k]:#x}")
        print(
            c.label,
            "ctor",
            hex(c.ctor - c.base),
            "strong=3,1,None",
            writes or "no clone",
            "negative",
            neg,
            " ".join(routes),
        )

    for label in ("Linux", "Android", "Windows"):
        test(Client(label))
    for arch, im in mac.items():
        check_mac(im)
        test(Client("macOS " + arch, im))
    for path, machine in machines.items():
        test(
            Client(
                "Linux" if machine == 62 else "Android",
                path=path,
                previous=path in args.previous,
            )
        )


if __name__ == "__main__":
    main()
