"""Offline original 2.0.60 and rebuilt Linux setup_level and wait_for_players control-flow checks."""

import argparse
from pathlib import Path
from capstone import Cs, CS_ARCH_X86, CS_MODE_64
from campaign_dispatch import calls, function_insns
from capstone.x86_const import X86_OP_MEM, X86_REG_RIP
from legacy_manager_sites import legacy_manager
from legacy_room import called
from module_registration import INSERT
from player_machine import CX, Machine, rustc_196
from player_transport_names import client_impl, client_type
from result_authority_player import port_payload_register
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

    def add_module(self, container, add, module):
        if isinstance(add, int):
            return LinuxOracle.add_module(self, container, add, module)
        # The 1.96 TCP add is inlined. Use the client's TypeId, vtable and
        # actual HashMap::insert with the same synthetic strong clone.
        insert, key, vtable = add
        strong = self.rq(module)
        self.wq(module, strong + 1)
        previous = self.invoke(insert, container + 24, key, module, vtable)
        assert previous == 0
        assert self.rq(module) == strong + 1 and self.rq(container + 48) == 1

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


def tcp_sites(e, game, wait, cname, legacy):
    """Resolve both registrations and the corresponding lookups inside registry borrows."""
    reg = "gw2_rebuild::graphwar_module_container::GraphwarModuleContainer"
    new = e.one(game + "new")
    sites = list(calls(e, new))

    def registration(constructor):
        ctor = e.one(constructor + "::new")
        [(start, end, target)] = [
            (a[1], b[0], b[2]) for a, b in zip(sites, sites[1:]) if a[2] == ctor
        ]
        return start, end, target

    tcp = client_impl(e.symbols, legacy=legacy)
    if legacy:
        insert_name = "hashbrown::map::HashMap<K,V,S,A>::insert"
        add_name, getter = reg + "::add_module", reg + "::get_module"
        wrapper = game + "get_module"
        hasher = "core::hash::BuildHasher::hash_one"
    else:
        cname = f"<{cname}>"
        insert_name = INSERT
        add_name = f"<{reg}>::add_module::{cname}"
        getter = f"<{reg}>::get_module::{cname}"
        wrapper = game + "get_module::" + tcp
        hasher = (
            "<std::hash::random::RandomState as core::hash::BuildHasher>"
            "::hash_one::<&core::any::TypeId>"
        )
    start, end, insert = registration(tcp)
    _, _, add = registration(cname)
    # Legacy symbols erase the module type. Some builds keep both add and
    # get out of line. Identify the TCP pair from two independent callers.
    if legacy and insert in e.sites(add_name):
        assert add in e.sites(add_name) and insert != add
        handler = called(e, e.one(game + "connect"), getter, 1)
        assert called(e, e.one(game + "disconnect"), getter, 1) == handler
        getters = set(e.sites(getter))
        tcp_get, player_get = (pc for _, _, pc in calls(e, wait) if pc in getters)
        assert tcp_get == handler and player_get != handler
        return (
            {HANDLER: insert, PLAYERS: add},
            {HANDLER: tcp_get, PLAYERS: player_get},
        )
    assert insert in e.sites(insert_name) and add in e.sites(add_name)
    refs = [
        (i.mnemonic, i.reg_name(i.operands[0].reg), i.address + i.size + i.disp)
        for i in function_insns(e, new)
        if start <= i.address < end
        and len(i.operands) == 2
        and i.operands[1].type == X86_OP_MEM
        and i.operands[1].mem.base == X86_REG_RIP
    ]
    [(_, _, key), (_, _, vtable)] = refs
    assert refs == [("movups", "xmm0", key), ("lea", "rcx", vtable)]
    get = called(e, wait, wrapper, 2)
    assert all(
        called(e, e.one(game + name), wrapper, 1) == get
        for name in ("connect", "disconnect")
    )
    # At wrapper entry the registry is still unborrowed. Observe the
    # TypeId hash call inside the borrow so Wait checks the same counts.
    hash_one = called(e, get, hasher, 1)
    [borrow] = [pc for pc, _, target in calls(e, get) if target == hash_one]

    def verify(u, *_):
        assert u.reg_read(x.UC_X86_REG_RSI) == key, "TCP lookup key"

    e.uc.hook_add(UC_HOOK_CODE, verify, begin=borrow, end=borrow)
    return (
        {HANDLER: (insert, key, vtable), PLAYERS: add},
        {HANDLER: borrow, PLAYERS: called(e, wait, getter, 1)},
    )


def player(path, require_setup, mutant):
    e = Player(path)
    old = rustc_196(path)
    game = "<gw2_rebuild::graphwar_game_client::GraphwarGameClient>::"
    back = "<gw2_rebuild::graphwar_backend::GraphwarBackend>::setup_level"
    room = "<gw2_rebuild::graphwar_game_server::GraphwarGameServer>::setup_level"
    assert not any(
        n.startswith((back + "::<", game + "wait_for_players::<")) for _, n in e.symbols
    )
    legacy = legacy_manager(e, "graphwar_game_client::GraphwarGameClient")
    if legacy:
        assert old and not any(n == game + "wait_for_players" for _, n in e.symbols)
        game, back, room = [n[1:].replace(">::", "::") for n in (game, back, room)]
    wait = e.one(game + "wait_for_players")
    server = e.one(room)
    backend = (
        e.one(back) if require_setup or any(n == back for _, n in e.symbols) else None
    )
    if backend is None:
        e.inline_calls(wait, server)
    cname = "gw2_rebuild::graphwar_player_manager::GraphwarPlayerManager"
    if legacy:
        send = called(e, server, "std::sync::mpmc::Sender<T>::send", 1)
        collect = called(
            e,
            wait,
            "<alloc::vec::Vec<T> as alloc::vec::spec_from_iter_nested::"
            "SpecFromIterNested<T,I>>::from_iter",
            1,
        )
    else:
        send = e.one(
            "<std::sync::mpmc::Sender<gw2_rebuild::graphwar_game_server::RxTxData>>::send"
        )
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

    connection = client_type(e.symbols, legacy=legacy)

    def index(method):
        return {
            k: e.one(
                f"<gw2_rebuild::graphwar_module_container::GraphwarModuleContainer>::{method}::<{v}>"
            )
            for k, v in [(HANDLER, connection), (PLAYERS, cname)]
        }

    if legacy or (
        old and any(n == game + f"get_module::<{connection}>" for _, n in e.symbols)
    ):
        add, get = tcp_sites(e, game, wait, cname, legacy)
    else:
        add, get = index("add_module"), index("get_module")

    # Mutations affect only this guest's code or call arguments.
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
        assert ins.bytes[-1] == (4 if old else 0xFE)
        e.wr(ins.address + ins.size - 1, b"\x05" if old else b"\xfd")
        print(f"mutant: unrecognized missing server at {ins.address:#x}")
    elif mutant == "argument":
        if isinstance(add[HANDLER], tuple):
            pc = get[HANDLER]
            assert e.rd(pc - 7, 3) == b"\x48\x8d\x35"
            e.wr(pc - 4, bytes([e.rd(pc - 4, 1)[0] ^ 1]))
            print(f"mutant: wrong lookup TypeId at {pc:#x}")
        else:
            split = port_payload_register(e, send) == CX
            pointer = x.UC_X86_REG_RDX if split else x.UC_X86_REG_RSI

            def corrupt(u, *_):
                u.reg_write(pointer, u.reg_read(pointer) ^ 8)

            e.uc.hook_add(UC_HOOK_CODE, corrupt, begin=send, end=send)
            kind = "channel" if split else "sender"
            print(f"mutant: wrong {kind} pointer at {send:#x}")
    pcs = wait, e.one(game + "process"), e.one("std::thread::functions::sleep"), collect
    w = Wait(e, False, pcs, add, get, None)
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

    # Some players pass (tag, channel, &String) instead of (&Sender, &String).
    # Determine the ABI from the callee before examining any caller reads.
    split = isinstance(e, Player) and port_payload_register(e, send) == CX
    if split:
        channel = e.alloc(16)
        e.wq(server + 8, channel)

    def mem(_, access, address, size, value, label):
        at = {"server": server, "client": w.client, "channel": server + 8}
        assert address == at[label], (name, label, address)
        wide = arm or label == "client" or (split and "handoff" in seen)
        assert size == (8 if wide else 4), (name, label, size)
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
            if split:
                assert (arg1, arg2) == (state, channel), "split sender arguments"
                out, string = arg0, u.reg_read(CX)
            else:
                out, chan, string = (
                    (u.reg_read(a.UC_ARM64_REG_X8), arg0, arg1)
                    if arm
                    else (arg0, arg1, arg2)
                )
                assert chan == server, "sender address"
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
    if split:
        e.uc.hook_add(UC_HOOK_MEM_READ, mem, "channel", server + 8, server + 15)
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
                + (["channel"] if split and state != unsent else [])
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
        choices=["sleep", "server", "argument"],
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
