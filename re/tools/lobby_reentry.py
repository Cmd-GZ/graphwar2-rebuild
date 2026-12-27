#!/usr/bin/env python3
"""Exercise cached lobby rows across exit, hidden frames, re-entry and source changes.

Run the real Linux event loop entries and closures with synthetic directory
entries. Supply scene objects, worker boundaries and network operations.
"""

import argparse
from hashlib import sha256
from pathlib import Path

from player_machine import Machine, DI, SI, DX, R8, SP, IP, rustc_196
from lobby_control_oracle import words, SCOPE
from plane_state_oracle import GodotCalls
from room_list_oracle import Rooms, room, KEY6, LAN, GLOBAL, label
from vbox_update import Original, Player
from remote_route import ROW, hook_remote, inline_root_borrow
from linux_oracle import emu, SHA256, REF_DIR
from unicorn import UC_HOOK_CODE

PREVIOUS = "e4c9135a27dbe819ae1cc0c9e843039ac0b51f42920158425730d8397e9972e0"
WRITER = "<gw2_rebuild::graphwar_video_writer::GraphwarVideoWriter>::new"


def root_bias(machine, original):
    return 0x1500 if original or any(n == WRITER for _, n in machine.symbols) else 0


def exit_tab(path, original, retained):
    m = Machine(Path(path), reference=original)
    table = GodotCalls(m).table

    def hook(pc, fn):
        m.hooks[pc] = fn
        m.uc.hook_add(UC_HOOK_CODE, m._dispatch, begin=pc, end=pc)

    def write(ptr, *values):
        m.wr(ptr, words(*values))

    root, backend, lobby, box, store = [
        m.alloc(n) for n in (0x1800, 0x400, 120, 176, 48)
    ]
    offset = root_bias(m, original)
    write(root + offset + 0x168, backend)
    write(root + offset + 0x1D8, lobby)
    write(backend, 4, 1, 0)
    write(lobby, 1, 4, 0, lobby, *SCOPE, 1, 11, 111, 2, 22, 222, 3, 33, store)
    write(store, box + 112)
    write(box + 112, 0, box, 0, 0, 0)
    weak = m.alloc(8)
    write(weak, lobby)
    cmd = m.alloc(16)
    m.wr(cmd, b"exit_lan_lobby")
    modeslot = root + offset + 0x204
    # Use the actual screen walk with a two-screen synthetic map.
    for n, (slot, name) in enumerate(
        zip(table(root + offset + 0x138, 40, [1, 17]), [b"LanLobby", b"MainMenu"])
    ):
        text = m.alloc(16)
        m.wr(text, name)
        write(slot, len(name), text, len(name), n + 1, n + 10)

    events = []

    def visible(u):
        events.append(
            ("visible", m.rq(u.reg_read(DI)), u.reg_read(SI) & 255, m.rq(box + 80))
        )

    def free(u):
        events.append(("queue_free", m.rq(u.reg_read(DI)), m.rq(box + 80)))

    if original:
        assert [m.rq(i) for i in (0x9BAC98, 0x9BAAB8, 0x9BA988, 0x9BAD70)] == [
            0x3C2530,
            0x514D20,
            0x5151B0,
            0x8AEA80,
        ]
        entry, tabs = 0x3B0830, [0x3F0090, 0x3F0070]
        hook(0x8AB200, visible)
        hook(0x8AEA80, free)
        for pc in [0x406250, 0x4066C0, 0x406020, 0x4071D0, 0x89A570]:
            hook(pc, lambda _: 0)
    else:
        entry = m.pick("::GraphwarRootNode>::process_button_pressed")
        tabs = [
            m.pick("::GraphwarLobbyControl>::new::{closure#%d}" % i) for i in (1, 2)
        ]
        hook(m.pick("::CanvasItem>::set_visible"), visible)
        hook(m.pick("::Node>::queue_free"), free)
        hook(m.pick("::BaseButton>::set_pressed"), lambda _: 0)
        for pc in {p for p, n in m.symbols if n.endswith(">>::check_rtti")}:
            hook(pc, lambda _: 0)
    # Model a broker worker with another owner. Only the thread shutdown call is replaced.
    hook(
        m.rq(0x9BBD60) if original else m.pick("::GraphwarServerBrokerHandler>::stop"),
        lambda _: 0,
    )
    empty_lan = (1 << 63) + 1 if original or rustc_196(path) else (1 << 64) - 2
    for glob in [0, 1]:
        for handlers in [0, 1]:
            events.clear()
            write(backend + 0x128, 0 if handlers else empty_lan)
            write(backend + 0x1E0, 0xFFFFFFFF)
            arc = m.alloc(128)
            write(arc, 2, 1)
            write(backend + 0x240, arc if handlers else 0)
            m.wr(modeslot, b"\x02")
            m.wr(box + 104, bytes([glob]))
            for i, p in enumerate(table(box + 56, 48, [2, 21])):
                write(p, (i + 1) << 16, 0, 0, 0, 100 + i, 200 + i)
            try:
                m.invoke(entry, root, cmd, 14)
                assert m.rd(modeslot, 1) == b"\x00"
                assert m.rq(backend + 0x128) == empty_lan and not m.rq(backend + 0x240)
                assert m.rq(arc) == 2 - handlers
                assert m.rq(backend + 16) == m.rq(lobby + 16) == 0
                queues = [("queue_free", 100, 2), ("queue_free", 101, 1)]
                kept = 2 if retained else 0
                assert events == ([] if retained else queues) + [
                    ("visible", 1, 0, kept),
                    ("visible", 2, 1, kept),
                ], events
                assert m.rq(box + 80) == kept
                print(
                    ("Global" if glob else "Local"),
                    "handlers",
                    handlers,
                    "exit",
                    events,
                    end=" ",
                )
                events.clear()
                m.invoke(tabs[1 - glob], weak, weak, 0)
                assert events == (queues if retained else []) and m.rq(box + 80) == 0, (
                    events
                )
                print("opposite tab", events)
            except Exception:
                print(hex(m.uc.reg_read(IP)), hex(m.rq(m.uc.reg_read(SP))), events)
                raise


def reentry(path, o, kept_on_exit):
    m = Original(False) if o else Player(path, False, False)
    m.root = root = m.alloc(0x1800)
    backend, box = m.backend, m.box
    table = GodotCalls(m).table
    lobby, store, guard, weak, cmd = [m.alloc(n) for n in (120, 48, 64, 8, 24)]
    offset = root_bias(m, o)

    def write(ptr, *vals):
        m.wr(ptr, words(*vals))

    write(root + offset + 0x168, backend)
    write(root + offset + 0x1A0, m.loader)
    write(root + offset + 0x1D8, lobby)
    write(lobby, 1, 4, 0, lobby, *SCOPE, 1, 11, 111, 2, 22, 222, 3, 33, store)
    write(store, guard)
    write(guard, 0, box, 0, 0, 0)
    write(weak, lobby)
    mode = root + offset + 0x204
    m.wr(mode, b"\x02")
    for n, (slot, name) in enumerate(
        zip(table(root + offset + 0x138, 40, [1, 17]), [b"LanLobby", b"MainMenu"])
    ):
        text = m.alloc(16)
        m.wr(text, name)
        write(slot, len(name), text, len(name), n + 1, n + 10)
    events = []
    strings = {}
    m.log, m.sent, m.steps = [], [], []

    def visible(u):
        handle, v = m.rq(u.reg_read(DI)), u.reg_read(SI) & 255
        if handle == 1:
            m.visible = bool(v)
        events.append(("visible", handle, v, m.rows()))

    def free(u):
        events.append(("queue_free", m.rq(u.reg_read(DI)), m.rows()))

    def shown(u):
        events.append(("shown", m.visible))
        return int(m.visible)

    def make_str(u):
        i = 5000 + len(strings)
        strings[i] = m.rd(u.reg_read(DI), u.reg_read(SI)).decode()
        return i

    def text(u, rust_string=o):
        p = u.reg_read(SI)
        events.append(
            (
                "text",
                m.rd(m.rq(p + 8), m.rq(p + 16)).decode()
                if rust_string
                else strings[m.rq(p)],
            )
        )

    def disabled(u):
        events.append(("disabled", u.reg_read(SI) & 255, callback(m.rows()[0])[0]))

    def sent(u, *_):
        assert m.rq(backend + 16) == 0
        data = m.rd(u.reg_read(DX), 32)
        if not o:
            # Rooms already queues its own copy on the reference trace.
            if direct_channel:
                assert u.reg_read(SI) == m.channel
                assert u.reg_read(R8) & 0xFFFFFFFF == no_deadline
            else:
                assert m.rd(u.reg_read(SI), 16) == words(1, m.channel)
            m.sent.append(data)
        events.append(("send", label(data)))

    def connect(u, receiver=None):
        address = m.rd(u.reg_read(SI), 32)
        events.append(("connect", label(address)))
        if receiver is None:
            Rooms.connect(m, u)
        else:
            assert receiver == backend + 24 and m.rq(backend + 16) == 2**64 - 1
            assert m.sent.pop(0) == address

    def callback(i):
        button = m.buttons[i]
        assert m.rq(button + 72) == 1
        vec = m.rq(button + 64)
        env = m.rq(vec)
        return i, env, m.rq(m.rq(vec + 8) + 32)

    def tab(i):
        invoke(tabs[i], weak, weak, 0)
        assert m.rd(box + 104, 1) == bytes([i])

    def command(name):
        m.wr(cmd, name)
        invoke(entry, root, cmd, len(name))

    def invoke(pc, *args):
        try:
            (m.invoke_sparse if o else m.invoke)(pc, *args)
        except Exception:
            print(hex(pc), hex(m.uc.reg_read(IP)), hex(m.rq(m.uc.reg_read(SP))), events)
            raise
        assert m.rq(backend + 16) == m.rq(lobby + 16) == 0

    if o:
        entry, tabs, process = 0x3B0830, [0x3F0090, 0x3F0070], 0x4F90B0
        m.hook(0x8AB200, visible)
        m.hook(0x8AEA80, free)
        m.hook(0x8AD040, shown)
        m.hook(0x3EC130, text)
        m.hook(0x89A820, disabled)
        m.trace(0x3F4970, sent)
        m.hook(0x5159A0, connect)
        m.hook(0x409E90, lambda u: m.bind(u, box))
        m.traces.pop(0x8CA920, None)
        for pc in [0x406250, 0x406020, 0x89A570]:
            m.hook(pc, lambda _: 0)
        m.hook(0x514EA0, lambda _: events.append(("start", "Local")))
        m.hook(0x515500, lambda _: events.append(("start", "Global")))
        m.hook(m.rq(0x9BBD60), lambda _: 0)
        m.trace(0x4098F0, lambda u, _: events.append(("bind", m.rq(u.reg_read(SI)))))
    else:
        entry, process = (
            m.pick("::GraphwarRootNode>::process_button_pressed"),
            m.process,
        )
        tabs = [
            m.pick("::GraphwarLobbyControl>::new::{closure#%d}" % i) for i in (1, 2)
        ]
        m.hook("::CanvasItem>::set_visible", visible)
        m.hook("::Node>::queue_free", free)
        m.hook("::CanvasItem>::is_visible_in_tree", shown)
        m.hook("::BaseButton>::set_pressed", lambda _: 0)
        if not kept_on_exit:
            m.hook("::GString as core::convert::From<&str>>::from", make_str)
            m.hook(
                "::Label>::set_text::<&godot_core::builtin::strings::gstring::GString>",
                text,
            )
        rust_label = "::Label>::set_text::<&alloc::string::String>"
        if kept_on_exit or any(n.endswith(rust_label) for _, n in m.symbols):
            m.hook(rust_label, lambda u: text(u, True))
        m.hook("::BaseButton>::set_disabled", disabled)
        bind = "::GraphwarRootNode>>::bind_mut"
        if any(n.endswith(bind) for _, n in m.symbols):
            m.hook(bind, lambda u: m.result(u, m.guard, root, 0))
        else:
            # A merged GdCellInner::borrow_mut can survive an inlined bind_mut.
            site = inline_root_borrow(m, process)
            cached = m.alloc(8)
            m.wq(cached, m.guard)
            m.hook(
                "::GraphwarNodes>::get_node_by_name::<gw2_rebuild::graphwar_root_node::GraphwarRootNode>",
                lambda u: m.result(u, 1, 21, 22, cached),
            )

            def borrow(u):
                assert u.reg_read(SI) == m.guard
                return m.result(u, m.guard, root, 0)

            m.hook(site, borrow)

        m.hook("::GraphwarLanVBox>>::bind_mut", lambda u: m.result(u, m.guard, box, 0))
        # Only the previous exit handler read the active tab on departure.
        if not kept_on_exit:
            m.hook("::GraphwarLanVBox>>::bind", lambda _: m.pair(m.guard, box))
        m.hook("::BorrowState>::decrement_mut", lambda u: m.result(u, m.ok_tag, 0, 0))
        m.hook("::GraphwarServerBrokerHandler>::stop", lambda _: 0)
        m.hook(
            "::CommandBusHost>::on_start_server_broker_handler",
            lambda _: events.append(("start", "Global")),
        )

        def launch(u):
            events.append(("start", "Local"))
            return m.result(u, 0, 0, 0, 0, 0)

        m.hook("::GraphwarBackend>::start_lan_broadcaster", launch)
        m.watch(
            m.pick("::GraphwarButton>>::bind_mut"),
            lambda u, *_: events.append(("bind", m.rq(u.reg_read(SI)))),
        )
        # The unbounded channel call survives when rustc inlines Sender::send.
        sender = "::mpmc::Sender<core::net::socket_addr::SocketAddr>>::send"
        channel = "::mpmc::list::Channel<core::net::socket_addr::SocketAddr>>::send"
        no_deadline = 1_000_000_000 if rustc_196(path) else 0xFFFFFFFF
        direct_channel = not any(n.endswith(sender) for _, n in m.symbols)
        assert m.rd(box, 16) == words(1, m.channel)
        m.watch(m.pick(channel if direct_channel else sender), sent)
        hook_remote(m, ROW, backend, connect)

    def expect(vals, rows):
        assert events == vals, (glob, kind, events, vals)
        assert m.rows() == rows, (glob, kind, m.rows(), rows)
        events.clear()

    def source(lan, broker):
        m.source("lan", lan)
        if not o and lan is None:
            m.wq(m.lookup.lan, m.lan_absent)
        m.source("global", broker)

    def frame():
        invoke(process, box)
        assert not m.sent

    def click(cb):
        i, env, pc = cb
        assert callback(i) == cb
        invoke(pc, env, 1, 0)

    def freed(i):
        return [("queue_free", i, [i])]

    def edited(i, title, count, locked, new):
        return (
            [("shown", True)]
            + ([("bind", i)] if new else [])
            + [
                ("disabled", int(locked), i),
                ("text", title),
                ("text", "  %d  " % count),
            ]
        )

    m.visible = True
    for glob in (0, 1):
        for kind in ("direct", "same", "empty", "absent", "switch"):
            tab(glob)
            expect([], [])
            source(room(title="Local"), room(title="Global", address=GLOBAL))
            frame()
            old = callback(m.rows()[0])
            i = old[0]
            expect(edited(i, ["Local", "Global"][glob], 2, False, True), [i])
            click(old)
            expect([("send", LAN)], [i])
            # Worker lifetimes are outside this test. Start with stopped workers
            # and leave the click queued on the real channel across the exit.
            source(None, None)
            command(b"exit_lan_lobby")
            assert not m.visible and m.rd(mode, 1) == b"\0"
            kept = [i] if kept_on_exit else []
            expect(
                ([] if kept else freed(i))
                + [("visible", 1, 0, kept), ("visible", 2, 1, kept)],
                kept,
            )
            frame()
            expect([("connect", LAN), ("shown", False)], kept)
            source({}, {})
            frame()
            expect([("shown", False)], kept)
            source(None, None)
            command(b"multiplayer")
            assert (
                m.visible
                and m.rd(mode, 1) == b"\x02"
                and m.rd(box + 104, 1) == bytes([glob])
            )
            expect(
                [
                    ("start", "Local"),
                    ("start", "Global"),
                    ("visible", 1, 1, kept),
                    ("visible", 2, 0, kept),
                ],
                kept,
            )
            if kind == "same":
                tab(glob)
                expect([], kept)
            if kind == "absent":
                source(room() if glob else None, None if glob else room(address=GLOBAL))
                frame()
                expect([("shown", True)], kept)
            if kind == "switch":
                tab(1 - glob)
                expect(freed(i) if kept else [], [])
            if kind in ("empty", "absent"):
                source(room() if glob else {}, {} if glob else room(address=GLOBAL))
                frame()
                expect([("shown", True)] + (freed(i) if kept else []), [])
            selected = glob ^ (kind == "switch")
            reuse = bool(kept and kind in ("direct", "same"))
            source(
                room(title="Local 2", count=5, locked=True),
                room(title="Global 2", count=7, locked=True, address=GLOBAL),
            )
            frame()
            new = callback(m.rows()[0])
            j = new[0]
            assert (
                (old == new) == reuse
                and (i == j) == reuse
                and (old[1] == new[1]) == reuse
            )
            view = edited(
                j, ["Local 2", "Global 2"][selected], [5, 7][selected], True, not reuse
            )
            expect(view, [j])
            frame()
            expect(
                edited(
                    j, ["Local 2", "Global 2"][selected], [5, 7][selected], True, False
                ),
                [j],
            )
            source(
                room(title="Local 3", count=8),
                room(title="Global 3", count=11, address=GLOBAL),
            )
            frame()
            expect(
                edited(
                    j,
                    ["Local 3", "Global 3"][selected],
                    [8, 11][selected],
                    False,
                    False,
                ),
                [j],
            )
            assert callback(j) == new
            # Change the directory *without* a frame and invoke the exact stored closure.
            target = "192.0.2.2:45678"
            source(room(address=target), room(address=GLOBAL))
            click(new)
            expect([("send", target)], [j])
            source(room(KEY6), room(address=GLOBAL))
            click(new)
            expect([("send", GLOBAL)], [j])
            source({}, {})
            click(new)
            expect([], [j])
            frame()
            expect(
                [("connect", target), ("connect", GLOBAL), ("shown", True)] + freed(j),
                [],
            )
            print(
                "reference" if o else "player",
                ["Local", "Global"][glob],
                kind,
                "old",
                i,
                "after exit",
                kept,
                "after refresh",
                j,
                "reused",
                reuse,
                "ok",
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument(
        "--previous",
        type=Path,
        help="Also verify the early release in the previous build",
    )
    args = parser.parse_args()
    if not __debug__:
        parser.error("Assertions required")
    emu.SO = str(REF_DIR / "game/libgraphwarrust.so")
    assert sha256(Path(emu.SO).read_bytes()).hexdigest() == SHA256
    paths = [
        ("Linux reference", Path(emu.SO), True, True),
        ("Current", args.player, False, True),
    ]
    if args.previous:
        assert sha256(args.previous.read_bytes()).hexdigest() == PREVIOUS
        paths.append(("Previous", args.previous, False, False))
    for name, path, ref, retained in paths:
        print(name, sha256(path.read_bytes()).hexdigest())
        exit_tab(path, ref, retained)
        reentry(path, ref, retained)
        print(name, "verified 4 exits, 10 re-entry sequences, retained", retained)


if __name__ == "__main__":
    main()
