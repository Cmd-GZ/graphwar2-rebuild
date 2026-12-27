"""Offline original 2.0.60 and rebuilt Linux setup_level and wait_for_players control-flow checks."""

import argparse
from pathlib import Path
from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from player_machine import Machine, TCP_HANDLER, rustc_196
import struct
from unicorn import UC_HOOK_CODE, UC_HOOK_MEM_READ, arm64_const as a, x86_const as x
from client_wait_oracle import HANDLER, PLAYERS, Wait, cases, elf_targets, mach_targets
from linux_oracle import LinuxOracle
from macos_module_check import Modules
from macos_machine import mac_imports
from macos_symbols import images
from windows_machine import WindowsMachine


class Win(WindowsMachine):
    rc = LinuxOracle.rc
    add_module = LinuxOracle.add_module
    module_container = Modules.module_container


def windows():
    e = Win()
    e.live = e.memory_imports()
    B = e.pe.image_base
    C = ("graphwar_game_client", "GraphwarGameClient")
    pcs = (
        e.method(C, "wait_for_players", 0x131AD0),
        e.method(C, "process", 0x133390),
        B + 0x1314E60,
        e.method(
            ("graphwar_player_manager", PLAYERS),
            "get_players_from_connection",
            0x11CA70,
        ),
    )
    add = {HANDLER: B + 0x4EAB0, PLAYERS: B + 0x4F370}
    get = {HANDLER: B + 0x4FD60, PLAYERS: B + 0x518B0}
    for pc, suffix in [
        *((pc, "10add_module17h") for pc in add.values()),
        *((pc, "10get_module17h") for pc in get.values()),
        (pcs[2], "3std6thread9functions5sleep"),
        (B + 0x104920, "4mpmc15Sender$LT$T$GT$4send17h"),
    ]:
        assert any(suffix in alias for alias in e.text[pc])
    w = Wait(e, False, pcs, add, get, None)
    w.regs = e.ARGS[:2]
    return w


class Player(Machine):
    rc = LinuxOracle.rc
    module_container = Modules.module_container
    add_module = LinuxOracle.add_module

    def wq(self, pc, x):
        self.wr(pc, struct.pack("<Q", x))

    def code(self, start):
        end = min(pc for pc, _ in self.symbols if pc > start)
        return list(
            Cs(CS_ARCH_X86, CS_MODE_64).disasm(self.rd(start, end - start), start)
        )

    def inline_calls(self, wait, server):
        # Do not silently skip an unknown layout. Prove the two adjacent
        # calls in CommandBusHost::on_start_level before counting only waits.
        module = "gw2_rebuild::graphwar_root_node::"
        site = self.one(
            f"<{module}GraphwarRootNode as {module}CommandBusHost>::on_start_level"
        )
        calls = []
        for i in self.code(site):
            if i.mnemonic != "call":
                continue
            if i.bytes[:2] == b"\xff\x15":
                addr = i.address + i.size + struct.unpack("<i", i.bytes[2:])[0]
                target = self.relative_slots[addr]
                assert self.rq(addr) == target
            elif i.bytes[0] == 0xE8:
                target = int(i.op_str, 16)
            else:
                target = None
            calls.append((i.address, target))
        [(a, b)] = [
            (a, b)
            for (a, t), (b, v) in zip(calls, calls[1:])
            if (t, v) == (wait, server)
        ]
        print(f"inline calls {a:#x} -> {wait:#x}, {b:#x} -> {server:#x} (static only)")


def player(path, require_setup, mutant):
    e = Player(path)
    game = "<gw2_rebuild::graphwar_game_client::GraphwarGameClient>::"
    back = "<gw2_rebuild::graphwar_backend::GraphwarBackend>::setup_level"
    assert not any(
        n.startswith((back + "::<", game + "wait_for_players::<")) for _, n in e.symbols
    )
    wait = e.one(game + "wait_for_players")
    send = e.one(
        "<std::sync::mpmc::Sender<gw2_rebuild::graphwar_game_server::RxTxData>>::send"
    )
    server = e.one(
        "<gw2_rebuild::graphwar_game_server::GraphwarGameServer>::setup_level"
    )
    backend = (
        e.one(back) if require_setup or any(n == back for _, n in e.symbols) else None
    )
    if backend is None:
        e.inline_calls(wait, server)
    cname = "gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager"
    [collect] = [
        pc
        for pc, s in e.symbols
        if "Filter<std::collections::hash::map::Iter<u32, u32>" in s
        and all(
            f"<{cname}>::get_players_from_connection::{{closure#{j}}}" in s
            for j in (0, 1)
        )
        and s.endswith("::from_iter")
    ]

    def index(method):
        return {
            k: e.one(
                f"<gw2_rebuild::graphwar_module_container::GraphwarModuleContainer>::{method}::<{v}>"
            )
            for k, v in [(HANDLER, TCP_HANDLER), (PLAYERS, cname)]
        }

    # Mutation tests change only the private emulator's code bytes.
    if mutant == "sleep":
        [ins] = [
            i
            for i in e.code(wait)
            if i.mnemonic == "mov" and i.op_str == "esi, 0xf4240"
        ]
        assert ins.bytes == b"\xbe" + struct.pack("<I", 1000000)
        e.wr(ins.address + 1, struct.pack("<I", 1000001))
        print(f"mutant: sleep 1,000,001 ns at {ins.address:#x}")
    elif mutant == "server":
        assert backend, "server mutant needs a standalone setup_level"
        [ins] = [
            i
            for i in e.code(backend)
            if i.mnemonic == "cmp" and i.op_str.startswith("dword ptr [rdi + 0x60],")
        ]
        assert ins.bytes[-1] == 0xFE
        e.wr(ins.address + ins.size - 1, b"\xfd")
        print(f"mutant: unrecognized missing server at {ins.address:#x}")
    pcs = wait, e.one(game + "process"), e.one("std::thread::functions::sleep"), collect
    w = Wait(e, False, pcs, index("add_module"), index("get_module"), None)
    assert not e.blocks
    return str(path), w, backend, server, send, e.blocks


def targets():
    yield "linux", Wait(*elf_targets(False)), 0x5147B0, 0x44F1F0, 0x3F3890, None
    yield "android", Wait(*elf_targets(True)), 0x406B4C, 0x48297C, 0x426798, None
    w = windows()
    yield (
        "windows",
        w,
        w.e.method(("graphwar_backend", "GraphwarBackend"), "setup_level", 0x12E3F0),
        w.e.method(
            ("graphwar_game_server", "GraphwarGameServer"), "setup_level", 0x16F730
        ),
        w.e.pe.image_base + 0x104920,
        w.e.live,
    )
    for arch, im in images().items():
        t = mach_targets(im)
        live = mac_imports(t[0])
        yield (
            "mac-" + arch,
            Wait(*t[:-1], None),
            im.one("<graphwarrust::graphwar_backend::GraphwarBackend>::setup_level"),
            None,
            im.one("<std::sync::mpmc::Sender<alloc::string::String>>::send"),
            live,
        )


def check(name, w, backend, handoff, send, live, negative):
    e, arm, win, mac = w.e, w.arm, name == "windows", name.startswith("mac")
    args = (
        (a.UC_ARM64_REG_X0, a.UC_ARM64_REG_X1, a.UC_ARM64_REG_X2)
        if arm
        else (
            e.ARGS[:3]
            if win
            else (x.UC_X86_REG_RDI, x.UC_X86_REG_RSI, x.UC_X86_REG_RDX)
        )
    )
    trace = {k: w.run(k, s)["events"] for k, s in cases()}
    assert len(trace) == 12
    if live is not None:
        assert not live, live
    if backend is None:
        print(name, hex(w.wait), len(trace), "controlled waits; setup SKIP (inlined)")
        return trace
    orig = e.alloc(0x300)
    server = orig + 0x60
    w.client = orig + (0x1E8 if win else 0x1E0)
    e.wq(w.client + 64, w.modules)
    text = e.alloc(32)
    raw = "关卡\x00X".encode()
    missing, unsent = (
        (2**64 - 2, 2**64 - 1)
        if mac or (isinstance(e, Player) and not rustc_196(e.binary_file))
        else (4, 3)
    )
    seen = []
    # Neither path with a missing sender promises an ABI result. Probe
    # whether a boolean is explicitly materialized on these Linux builds.
    poison = 0xBEEFC0FFEE7856A5
    linux = name == "linux" or isinstance(e, Player)

    def mem(_, access, address, size, value, label):
        assert size == (8 if arm or label == "client" else 4), (name, label, size)
        if label == "server" and seen:
            assert w.events == trace[case]
        seen.append(label)

    def call(u, pc, size, label):
        arg0, arg1, arg2 = map(u.reg_read, args)
        seen.append(label)
        if pc == w.wait:
            assert arg0 == w.client
        elif pc == handoff:
            assert w.events == trace[case]
            assert (arg0, arg1, arg2) == (server, text, len(payload))
            if linux and state == unsent:
                u.reg_write(x.UC_X86_REG_RAX, poison)
        elif pc == send:
            out, chan, string = (
                (u.reg_read(a.UC_ARM64_REG_X8), arg0, arg1)
                if arm
                else (arg0, arg1, arg2)
            )
            assert chan == server
            v = e.rd(string, 24)
            cap, p, n = struct.unpack("<3Q", v)
            assert n == cap == len(payload) and (
                not n or p != text and e.rd(p, n) == payload
            )
            e.wr(out, v)  # return ownership with Err, exercise genuine cleanup
            w.ret(out)
        else:
            raise AssertionError((name, hex(pc)))

    for address, label in [(server, "server"), (w.client, "client")]:
        e.uc.hook_add(UC_HOOK_MEM_READ, mem, label, address, address + 7)
    for address, label in [(w.wait, "wait"), (handoff, "handoff"), (send, "send")]:
        if address:
            e.uc.hook_add(UC_HOOK_CODE, call, label, address, address)
    e.uc.ctl_flush_tb()
    by_name = dict(cases())
    data = [
        (missing, 0, "present", raw),
        (missing, 1, "present", raw),
        (1, 0, "present", raw),
        (unsent, 1, "late", raw),
        (1, 1, "present", b""),
        (1, 1, "late", raw),
    ]
    for state, client, case, payload in data:
        seen.clear()
        e.wq(server, state)
        e.wq(w.client, client)
        e.wr(text, payload or b"!")
        w.i, w.events, w.states = 0, [], by_name[case]
        w.state(*w.states[0])
        e.invoke(backend, orig, text, len(payload))
        expected = ["server"]
        if state != missing or (arm and mac):
            expected.append("client")
        go = state != missing and client
        if go:
            expected += (
                ["wait"]
                + (["handoff"] if handoff else [])
                + ["server"]
                + (["send"] if state != unsent else [])
            )
        if negative and go:
            expected[:2] = ["client", "server"]
        assert seen == expected, (name, case, seen, expected)
        assert w.events == (trace[case] if go else [])
        if linux and state == unsent:
            actual = e.uc.reg_read(x.UC_X86_REG_RAX)
            assert actual == poison, (
                "no-sender return register changed",
                hex(actual),
                hex(poison),
            )
        if live is not None:
            assert not live, live
    print(
        name,
        hex(backend),
        hex(w.wait),
        len(trace),
        "controlled waits",
        len(data),
        "setup cases",
    )
    return trace


def main():
    if not __debug__:
        raise SystemExit("Use python without -O")
    ap = argparse.ArgumentParser()
    m = ap.add_mutually_exclusive_group(required=True)
    m.add_argument("--check", action="store_true")
    m.add_argument(
        "--negative",
        action="store_true",
        help="expect client before server, should fail",
    )
    ap.add_argument("--player", action="append", type=Path, default=[])
    ap.add_argument(
        "--require-setup", action="store_true", help="fail on inlined setup_level"
    )
    m.add_argument(
        "--mutant",
        choices=["sleep", "server"],
        help="alter Linux candidate in memory; should fail",
    )
    args = ap.parse_args()
    if args.mutant and len(args.player) != 1:
        ap.error("--mutant requires one --player")
    if args.require_setup and not args.player:
        ap.error("--require-setup needs --player")
    if args.negative and args.player:
        ap.error("--negative tests original order; use --mutant with --player")
    traces = [check(*t, args.negative) for t in targets()]
    assert len(traces) == 5 and all(t == traces[0] for t in traces)
    for path in args.player:
        t = check(*player(path, args.require_setup, args.mutant), False)
        assert t == traces[0], path
    if args.mutant:
        ap.error("mutant survived")


if __name__ == "__main__":
    main()
