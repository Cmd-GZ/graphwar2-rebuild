#!/usr/bin/env python3
"""Observe the client-side installation of FunctionHistoryRecorder.

Run with --check [--negative] [--previous OLD] [--player NEW]. Use Linux or Android libraries
with v0 or legacy symbols. No profile, replay input, network, clock or engine is used.
Only for the old helper, a second and third construction exercise its offline
parameter combinations. No code is patched and no event is pumped.
"""

import argparse
import hashlib
import re
import subprocess
from pathlib import Path
from struct import pack, unpack

from unicorn import UC_HOOK_CODE
from crossarch_emu import MAGIC, a64c
from history_recording_pair import REGISTRY, ArmRoom, LinuxRoom, arm_owner, module_type
from linux_oracle import _require as check
from client_subscriptions import ClientSubscriptions, ROWS, RECORD, ORDER
from player_client_machine import PLAYER_CLIENT_CTOR, REPLAY_ENDPOINT
from player_machine import CX, DI, DX, R8, SI, SP, player_elf_machines
from player_transport_names import HANDLER, TCP_HANDLER

HELPER = "gw2_rebuild::graphwar_game_client::register_game_modules"
MASK = (1 << 64) - 1


def limits(path, pc):
    table = subprocess.check_output(["nm", "-S", "--defined-only", path], text=True)
    # On ARM the mapping symbol $x can share the entry but has no size.
    sizes = {
        int(row[1], 16)
        for line in table.splitlines()
        if len(row := line.split(maxsplit=3)) == 4
        and row[2] in ("t", "T")
        and row[0] == f"{pc:016x}"
    }
    check(len(sizes) == 1 and min(sizes) > 0, ("constructor range", hex(pc), sizes))
    size = sizes.pop()
    return range(pc, pc + size)


def check_legacy_names(g, arm):
    from unittest.mock import patch

    new = "::GraphwarGameClient>::new" if arm else PLAYER_CLIENT_CTOR
    owner = arm_owner("GraphwarGameClient")
    ctor = owner + "::new"
    check((g.ctor, ctor) in g.names, "legacy constructor")
    shuffled = list(reversed(g.names))
    with patch.object(g, "names", shuffled):
        check(g.pick(new) == g.ctor, "symbol order")
        types = g.legacy_module_types()
    check(types == g.legacy_module_types(), "module identity depends on symbol order")

    def reject(symbols, probe, why):
        with patch.object(g, "names", symbols):
            try:
                probe()
            except AssertionError as error:
                check(error.args[0][0] == why, (why, error))
                return error.args[0]
        raise AssertionError(("accepted wrong legacy mapping", why))

    for spelling in (
        "other::" + ctor,
        ctor.replace("::graphwar_game_client::", "::bad::"),
    ):
        reject([(g.ctor, spelling)], lambda: g.pick(new), "missing or mixed room names")
    reject(shuffled + [(g.pump, ctor)], lambda: g.pick(new), "ambiguous room method")
    reject(
        shuffled + [(g.pump, f"<{owner}>::new")],
        lambda: g.pick(new),
        "missing or mixed room names",
    )

    rank, player = (arm_owner(f"Graphwar{x}Manager") for x in ("Rank", "Player"))
    duplicate = reject(
        [(pc, name.replace(rank, player)) for pc, name in shuffled],
        g.legacy_module_types,
        "registry",
    )
    expected = sorted("GraphwarPlayerManager" if name == "GraphwarRankManager" else name for name in ORDER)
    check(duplicate == ("registry", len(ORDER), expected), ("wrong duplicate", duplicate))
    # Keep the drop targets and change only the name of the callback on
    # the very same Rc. Even a shared destructor must not mask that change.
    callback = rank + "::subscribe_to_events_event_handler::{{closure}}"
    reject(
        [
            (
                pc,
                name.replace(rank, arm_owner("GraphwarModeManager"))
                if name == callback
                else name,
            )
            for pc, name in shuffled
        ],
        g.legacy_module_types,
        "registry owner",
    )
    # Corrupt the RefCell destructor alone, leaving the tick identity intact.
    actual = module_type("GraphwarClientConnectionHandler", shuffled)
    wrong = TCP_HANDLER if actual == HANDLER else HANDLER
    drop = f"core::ptr::drop_in_place<core::cell::RefCell<{actual}>>"
    reject(
        [(pc, name.replace(actual, wrong) if name == drop else name) for pc, name in shuffled],
        g.legacy_module_types,
        "registry owner",
    )
    print("rejected 7 legacy name controls")
    if not arm:
        transport = owner + "::with_transport"
        tcp = "<" + owner + ">::with_transport::<std::net::tcp::TcpStream>"
        with patch.object(g, "names", [(g.ctor, tcp)]):
            check(g.pick(new) == g.ctor, "typed TCP wrapper")
        for spelling in (transport, tcp.replace("TcpStream", "UdpSocket")):
            reject(
                [(g.ctor, spelling)], lambda: g.pick(new), "missing or mixed room names"
            )
        reject(
            shuffled + [(g.pump, tcp)],
            lambda: g.pick(new),
            "missing or mixed room names",
        )
        print("rejected 3 Linux constructor controls")


def legacy_adds(path, arm, negative):
    # Resolve the additions on a separate instance before checking the entire
    # constructor, including its independently recorded order and subscriptions.
    g = ArmRoom(path) if arm else LinuxRoom(path)
    additions = {}

    def add(uc, pc, *_):
        rc = uc.reg_read(a64c.UC_ARM64_REG_X1 if arm else SI)
        check(rc not in additions, "duplicate module handle")
        additions[rc] = pc

    for pc, name in g.names:
        if name == REGISTRY + "::add_module":
            g.uc.hook_add(UC_HOOK_CODE, add, begin=pc, end=pc)
    g.open_client()
    types = g.legacy_module_types()
    if negative:
        check_legacy_names(g, arm)
    check(additions.keys() == types.keys(), "unbound registration")
    return {pc: types[rc] for rc, pc in additions.items()}


class Installation:
    def __init__(self, arm=False, path=None, old=False, negative=False):
        self.arm, self.old, self.reference = arm, old, path is None
        self.g = g = ArmRoom(path) if arm else LinuxRoom(path)
        self.ctor = g.ctor
        if path:
            self.outer = limits(path, self.ctor)
            names = g.names
            helpers = [pc for pc, name in names if name == HELPER]
            check(
                len(helpers) == int(old),
                ("unexpected registration helper", path, helpers),
            )
            if old:
                self.inner = limits(path, helpers[0])
                self.watch(helpers[0], self.switches)
            adds = {}
            for pc, name in names:
                match = re.search(r"::add_module::<gw2_rebuild::\w+::(\w+)", name)
                if match and match[1] in ORDER:
                    check(
                        name == f"<{REGISTRY}>::add_module::<{module_type(match[1], names)}>",
                        ("wrong registration owner", name),
                    )
                    adds[pc] = match[1]
            if any(name == REGISTRY + "::add_module" for _, name in names):
                check(not adds, "mixed registration names")
                adds = legacy_adds(path, arm, negative)
            self.state = g.pick("::GraphwarGameStateManager>::new")
            self.history = g.pick("::FunctionHistoryRecorder>::new")
            self.sub = g.pick("::GraphwarEventHandler>::subscribe_to_event")
        else:
            arch = "arm64" if arm else "linux"
            adds = {row[arch]["add"][1]: row["name"] for row in ROWS}
            self.state, self.history = (ROWS[i][arch]["ctor"][1] for i in (6, 18))
            self.outer = range(*((0x409C70, 0x40A5EC) if arm else (0x517690, 0x517EEB)))
            self.sub = 0x486BC8 if arm else 0x3D38F0
            first = 0x852D28 if arm else 0x962578
            for i in range(22):
                p, n, line, col = unpack("<QQII", g.rd(first - 24 * i, 24))
                check(
                    g.rd(p, n) == b"src/graphwar_game_client.rs"
                    and (line, col) == (53 + i, 17)
                )
            print(f"  Location slots: 53..74:17 history={first - 24 * 18:#x} 71:17")
            if arm:
                print("Android reference", hashlib.sha256(g.data).hexdigest())
            else:
                check(g.rq(0x9BAC98) == 0x3C2530, "Linux positive GOT control")
        check(len(adds) == len(ORDER) == 22 and ORDER[18] == RECORD)
        self.adds = adds
        for pc in adds:
            self.watch(pc, self.add)
        self.watch(self.state, self.start)
        self.watch(self.history, self.start)
        self.first_id = 1
        self.watch(self.sub, self.subscribe)
        g.uc.ctl_flush_tb()

    def watch(self, pc, method):
        self.g.uc.hook_add(UC_HOOK_CODE, method, begin=pc, end=pc)

    def arg(self, index):
        reg = a64c.UC_ARM64_REG_X0 + index if self.arm else (DI, SI, DX, CX, R8)[index]
        return self.g.uc.reg_read(reg)

    def site(self, target, outer):
        g = self.g
        if self.arm:
            pc = g.uc.reg_read(a64c.UC_ARM64_REG_X30) - 4
            word = unpack("<I", g.rd(pc, 4))[0]
            check(word >> 26 == 0x25, "BL")
            actual = pc + (((word & 0x3FFFFFF) ^ 0x2000000) - 0x2000000) * 4
        else:
            ret = g.rq(g.uc.reg_read(SP))
            disp = unpack("<i", g.rd(ret - 4, 4))[0]
            if g.rd(ret - 6, 2) == b"\xff\x15":
                pc, actual = ret - 6, g.rq(ret + disp)
            else:
                check(g.rd(ret - 5, 1) == b"\xe8", hex(ret))
                pc, actual = ret - 5, ret + disp
        check(actual == target, ("call target", hex(pc), hex(actual), hex(target)))
        area = self.outer if outer or not self.old else self.inner
        check(pc in area, ("wrong caller", hex(pc), area))
        return pc

    def switches(self, uc, pc, *_):
        check(len(self.names) == 3 and not self.helper_site)
        self.helper_site = self.site(pc, True)
        check((self.arg(3) & 255, self.arg(4) & 255) == (1, 0), "client flags")
        if not self.enabled:
            uc.reg_write(a64c.UC_ARM64_REG_X3 if self.arm else CX, 0)
            uc.reg_write(a64c.UC_ARM64_REG_X4 if self.arm else R8, self.role)

    def start(self, uc, pc, *_):
        site = self.site(pc, False)
        check(self.g.rq(self.arg(2) + 16) == MASK, "registry already borrowed")
        if pc == self.state:
            check(
                len(self.names) == 6 and (self.arg(3) & 255) == self.role,
                "server switch",
            )
            self.state_sites.append(site)
        else:
            check(len(self.names) == 18 and not self.hsite and self.enabled)
            self.hsite = site
            self.args = tuple(self.arg(i) for i in range(3))

    def subscribe(self, uc, pc, *_):
        g = self.g
        tag = self.table.subscribe(self.arg(1), self.arg(2), self.arg(3), self.arg(4))
        if tag != 35:
            return
        check(self.hsite and len(self.names) == 18 and not self.recorder)
        obj = self.arg(3)
        rc = g.rq(obj)
        handler, queue, modules = self.args
        check(self.arg(0) == handler and g.rq(handler) == queue)
        check(g.rd(rc, 72) == pack("<9Q", 1, 3, MASK, 0, 8, 0, rc, queue, modules))
        self.recorder = rc

    def add(self, uc, pc, *_):
        site = self.site(pc, len(self.names) < 3)
        name = self.adds[pc]
        g = self.g
        check(g.rq(self.arg(0) - 8) == MASK and g.rq(self.arg(1)) == 1)
        if name == RECORD:
            check(self.arg(1) == self.recorder and self.arg(0) == self.args[2] + 24)
            check(g.rq(self.recorder + 16) == 0)
            self.hadd = site
        self.table.add(name, self.arg(1))
        self.names.append(name)

    def run(self, enabled=1, role=0, negative=False):
        g = self.g
        self.names, self.state_sites = [], []
        self.enabled, self.role = enabled, role
        self.table = ClientSubscriptions(g, self.first_id, enabled)
        self.hsite = self.hadd = self.recorder = self.helper_site = 0
        client, addr = g.alloc(72), g.alloc(64)
        g.wr(addr, REPLAY_ENDPOINT)
        if self.arm:
            g.call(self.ctor, (addr, 0, 0, 0), sret=client, max_steps=4_000_000)
            check(g.uc.reg_read(a64c.UC_ARM64_REG_PC) == MAGIC)
        else:
            g.invoke(self.ctor, client, addr, 0, 0, 0)
        expected = [n for n in ORDER if enabled or n != RECORD]
        check(self.names == expected and len(self.state_sites) == 1)
        check(bool(self.helper_site) == self.old)
        reg, queue = g.rq(client + 64), g.rq(client)
        check(g.rq(reg + 16) == 0 and g.rq(reg + 48) == len(expected))
        check(g.rq(queue) == 23 + enabled and g.rq(reg + 8) == 19 + enabled)
        callback = self.table.verify(client, self.recorder, negative)
        self.first_id = self.table.next_id
        if self.reference:
            source = "arm64" if self.arm else "linux"
            expected_fn = ROWS[18][source]["callbacks"][0]
            check(callback == (expected_fn if self.arm else expected_fn[0]), "callback")
        if enabled:
            check(self.args[1:] == (queue, reg) and self.hadd)
        if self.reference:
            check(
                (self.hsite, self.hadd)
                == ((0x40A4E0, 0x40A4EC) if self.arm else (0x517E27, 0x517E32))
            )
        print(
            f"  client={self.ctor:#x} helper_call={self.helper_site:#x} history_call={self.hsite:#x} "
            f"add={self.hadd:#x} role={role} modules={len(self.names)} subscriptions={len(self.table.observed)} "
            f"tag35={enabled} queue_strong={g.rq(queue)} registry_weak={g.rq(reg + 8)}"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true")
    parser.add_argument("--previous", action="append", type=Path, default=[])
    parser.add_argument("--player", action="append", type=Path, default=[])
    args = parser.parse_args()
    if not __debug__:
        parser.error("run without -O")
    targets = player_elf_machines(args.previous, args.player)
    for arm in (False, True):
        Installation(arm).run(negative=args.negative)
    for path in args.previous + args.player:
        print(path)
        old = path in args.previous
        probe = Installation(targets[path] == 183, path, old, args.negative)
        probe.run(negative=args.negative)
        if old:
            probe.run(0, 0)
            probe.run(0, 1)


if __name__ == "__main__":
    main()
