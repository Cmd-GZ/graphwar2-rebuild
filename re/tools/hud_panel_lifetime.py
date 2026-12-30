#!/usr/bin/env python3
"""Compare the history overlay across screenshot expiry and client absence.

The screenshot prefix and panel caller run separately on the same objects
in one Unicorn guest per ELF. Use real client startup, remote event dispatch,
panel formatting and dirty stores. Godot, timing and client gaps are synthetic.
No client ticks, queued commands, renderer, sockets or output files.
Requires the sibling screenshot_lifetime.py and the Linux x86-64 release
layout. Reject unfamiliar root call blocks instead of copying dirty flags.
"""

import argparse
from collections import Counter
from itertools import repeat
import json
from pathlib import Path
from struct import pack
from typing import NamedTuple
from unittest.mock import patch

from unicorn import UC_HOOK_CODE, x86_const
from unicorn.x86_const import UC_X86_REG_RBX as BX
from player_node_misses import calls
from player_client_machine import PLAYER_CLIENT_CTOR, REPLAY_ENDPOINT, PlayerRoom
from player_machine import Machine, DI, SI, DX, SP, IP, XMM0, backend_process_entry
import screenshot_lifetime as media
from screenshot_lifetime import Probe, equal, words, MASK
from play_screen_process_oracle import events


class Guest(PlayerRoom):
    """Keep PlayerRoom's deterministic TLS, entropy and clock services."""

    def __init__(self, path, *, reference):
        Machine.__init__(self, path, reference=reference)
        self.seed = 77


class Overlay(Probe):
    def __init__(self, path=None):
        with patch.object(media, "Machine", Guest):
            super().__init__(path)
        self.reset()
        self.times = repeat((100, 0))
        self.calls = []
        self.backend = self.m.alloc(0x400)
        self.loader = self.m.alloc(0x400)
        self.play = self.panel + 24
        self.client = self.backend + 0x1F8
        self.process = self.site(0x3DCBB0, "::GraphwarPlayScreenControl>::process")
        self.bind_caller()
        self.stores = set()
        self.timer_forms = Counter()
        self.start_client()
        self.bind_label()
        self.m.uc.ctl_flush_tb()
        self.checking_root = not self.original
        if self.checking_root:
            # With both receivers absent, verify the live root before resuming
            # any partial frame at the backend borrow.
            m = self.m
            m.wr(self.root + 0x90, words(self.rx_none & MASK, 0, self.rx_none & MASK, 0))
            m.uc.reg_write(self.root_reg, 0)
            m.uc.reg_write(SP, m.STACK_BASE + m.STACK_SIZE - 0x2008)
            m.uc.reg_write(DI, self.root)
            m.uc.emu_start(self.frame, self.entry, timeout=2_000_000)
            equal(m.uc.reg_read(IP), self.entry, "backend entry")
            equal(m.uc.reg_read(self.root_reg), self.root, "root receiver")
            self.checking_root = False

    def stop(self, u, *args):
        if not self.checking_root:
            super().stop(u, *args)

    def site(self, linux, suffix):
        return linux if self.original else self.m.pick(suffix)

    def bind_caller(self):
        """Run the panel call and borrow releases from INode::process."""
        m = self.m
        self.root_reg = BX
        if self.original:
            self.entry, self.exit = 0x3A6A60, 0x3A6ABC
            pc = 0x3A6AAF
            equal(m.rd(pc, 5), b"\xe8" + pack("<i", self.process - pc - 5), "panel call")
        else:
            ((ops, i),) = calls(m, self.frame, self.process)
            pc = ops[i][0]
            # Resume at the backend borrow, before the panel Option check.
            # Suppress the backend pump itself to keep all manager inputs frozen.
            def root_load(offset, end):
                field = self.hi - self.root + offset
                for k in reversed(range(end)):
                    _, _, op, arg = ops[k]
                    for base, reg in (
                        ("rbx", BX),
                        ("rbp", x86_const.UC_X86_REG_RBP),
                        ("r12", x86_const.UC_X86_REG_R12),
                        ("r13", x86_const.UC_X86_REG_R13),
                    ):
                        if op == "mov" and arg.endswith(f", qword ptr [{base} + {field:#x}]"):
                            return k, reg
                raise AssertionError(("missing root load", hex(field), hex(ops[end][0])))

            panel, self.root_reg = root_load(0x1C8, i)
            # With the pump inlined, unrelated callback blocks can lie
            # between the pump entry and the final panel call.
            before = panel
            # A single outlined backend call can also end in an immediate RefMut release.
            backend = backend_process_entry(m)
            direct = [] if backend is None else [
                j for _, j in calls(m, self.frame, backend) if j < panel
            ]
            if not direct and ops[panel - 1][2] == "inc":
                target = m.pick("::GraphwarReplayPlayer>::process")
                [before] = [j for _, j in calls(m, self.frame, target) if j < panel]
            start, backend_reg = root_load(0x168, before)
            equal(backend_reg, self.root_reg, "shared root for backend and panel")
            assert all(op != "call" for _, _, op, _ in ops[panel:i]), "unexpected panel prelude"
            targets = [j for j in range(start, i) if ops[j][2] == "call"]
            if len(targets) == 1:
                equal(direct, targets, "backend call before panel")
                self.hook(backend, lambda u: self.freeze(u.reg_read(DI)))
                check_from = start
            else:
                self.bind_inline_backend(ops, start, panel, i)
                check_from = panel
            self.entry = ops[start][0]
            [self.exit] = [int(target, 16) for _, _, op, target in ops[check_from:i] if op == "je"]
            equal(self.exit, ops[i + 3][0], "panel branch join")
        print("root panel call", hex(pc), "target", hex(self.process))

        def enter(u, *_):
            equal((u.reg_read(DI), u.reg_read(SI)), (self.play, self.backend + 24), "panel arguments")
            equal((m.rq(self.backend + 16), m.rq(self.panel + 16)), (1, MASK), "panel borrows")
            self.visits += 1

        m.uc.hook_add(UC_HOOK_CODE, enter, begin=self.process, end=self.process)

    def freeze(self, receiver):
        equal(receiver, self.backend + 24, "frozen backend")
        equal((self.m.rq(self.backend + 16), self.m.rq(self.panel + 16)), (MASK, 0), "backend borrow")
        self.pumps += 1

    def bind_inline_backend(self, ops, start, panel, call):
        """Skip just the inlined pump, retaining the root's RefMut and release."""
        m = self.m
        cell = ops[start][3].split(",")[0]
        borrow = f"qword ptr [{cell} + 0x10]"
        equal(ops[start + 1][2:], ("cmp", borrow + ", 0"), "backend borrow check")
        equal(ops[start + 2][2], "jne", "backend borrow failure")
        delayed = ops[start + 3][2] != "movabs"
        take = start + (3 if delayed else 4)
        equal(ops[take][2:], ("mov", borrow + f", {MASK:#x}"), "backend RefMut")
        receiver = ops[take + 1][3].split(",")[0]
        equal(ops[take + 1][2:], ("lea", f"{receiver}, [{cell} + 0x18]"), "backend receiver")
        equal(ops[call - 1][2:], ("mov", f"rsi, {receiver}"), "panel backend argument")
        register = getattr(x86_const, f"UC_X86_REG_{receiver.upper()}")
        first = take + 2
        equal(ops[first][2:], ("cmp", f"qword ptr [{cell} + 0x1f8], 0"), "backend client")
        limits = [start + 3]
        stops = [first]
        if delayed:
            # rustc 1.96 loads the borrow limit separately in both arms.
            # Execute the original load on each path before freezing it.
            equal(ops[first + 1][2], "je", "missing client branch")
            absent = int(ops[first + 1][3], 16)
            [arm] = [j for j in range(first + 2, panel) if ops[j][0] == absent]
            limits = [first + 4, arm + 2]
            stops = [j + 1 for j in limits]
            equal(ops[first + 2][2:], ("lea", f"r15, [{cell} + 0x1f8]"), "client receiver")
            equal(ops[first + 3][2:], ("cmp", f"dword ptr [{receiver}], 2"), "replay test")
            equal(ops[arm][2:], ("lea", f"r15, [{cell} + 0x128]"), "directory receiver")
            equal(ops[arm + 1][2:], ("mov", f"rax, qword ptr [{cell} + 0x128]"), "directory tag")
        limit = ops[limits[0]][3].split(",")[0]
        for j in limits:
            equal(ops[j][2:], ("movabs", f"{limit}, {MASK >> 1:#x}"), "borrow limit")
        equal(ops[call - 6][2:], ("cmp", f"rax, {limit}"), "panel borrow limit")
        release = panel - 1
        equal(ops[release][2:], ("inc", borrow), "backend release")
        steps = []
        for owner in (
            "GraphwarReplayPlayer",
            "GraphwarGameClient",
            "GraphwarLanBroadcasterV6",
            "GraphwarServerBrokerHandler",
        ):
            target = m.pick(f"::{owner}>::process")
            [index] = [j for _, j in calls(m, self.frame, target) if first < j < release]
            steps.append(index)
        equal(steps, sorted(steps), "inlined pump order")
        equal(steps[-1] + 1, release, "broker before release")

        def skip(u, *_):
            self.freeze(u.reg_read(register))
            u.reg_write(IP, ops[release][0])

        for j in stops:
            pc = ops[j][0]
            m.uc.hook_add(UC_HOOK_CODE, skip, begin=pc, end=pc)

    def start_client(self):
        m = self.m
        if self.original:
            self.hook(0x418170, lambda u: u.reg_write(DX, 0xFFFFFFFF) or 0)
        addr = m.alloc(64)
        m.wr(addr, REPLAY_ENDPOINT)
        m.invoke(self.site(0x517690, PLAYER_CLIENT_CTOR), self.client, addr, 0, 0, 0)
        self.queue = m.rq(self.client)
        self.modules = m.rq(self.client + 64)
        equal(m.rq(self.modules + 48), 22, "registered modules")
        equal(m.rq(self.queue), 24, "client queue references")
        decode = self.site(0x5041B0, "::GraphwarEvent>::deserialize")
        remote = self.site(0x3E2830, "::GraphwarRemoteEventHandler>::handle_server_remote_event")
        pump = self.site(0x3D3630, "::GraphwarEventHandler>::process_events")
        m.invoke(pump, self.client + 8)
        for key, body in events():
            raw = json.dumps({key: body}, separators=(",", ":")).encode()
            data, out = m.alloc(len(raw)), m.alloc(72)
            m.wr(data, raw)
            m.invoke(decode, out, data, len(raw))
            assert 0 <= m.rq(out) - (1 << 63) < 74, key
            m.invoke(remote, out, self.client, self.client + 64)
            m.invoke(pump, self.client + 8)
            equal((m.rq(self.queue + 48), m.rq(self.queue + 72)), (0, 0), key)

        def lookup(linux, name):
            getter = self.site(linux, "::get_module_wk::<gw2_rebuild::" + name + ">")
            rc = m.invoke(getter, self.client + 64)
            equal(m.rq(rc), 2, name)
            m.wr(rc, words(1))
            return rc + 24

        self.gsm = lookup(0x46C7C0, "graphwar_game_state_manager::GraphwarGameStateManager")
        self.tick = lookup(0x46D040, "graphwar_tick_handler::GraphwarTickHandler")
        equal((m.rd(self.gsm + 0x120, 1), m.u32(self.tick + 64)), (b"\x02", 0), "state, tick")
        print("panel", hex(self.process), "modules", m.rq(self.modules + 48))
        assert m.rq(self.client) == self.queue and self.queue
        m.wr(self.backend, words(3, 1, 0))
        m.wr(self.loader, words(3, 1, 0))
        for off in (0x258, 0x268):
            m.wr(self.loader + off, words(off, off + 1))

    def bind_label(self):
        m = self.m
        for pc in (0x4061A0, 0x407630, 0x407580):
            if self.original and pc not in m.hooks:
                self.hook(pc, lambda _: 0)

        # Run both texture clones in the guest, whether inlined or not.
        # Only the first copy holds the loader borrow on this unpaused path.
        def icon(u, op, reg=DI):
            if self.in_panel:
                if op != "get":
                    equal(m.rd(u.reg_read(reg), 16), words(0x268, 0x269), op)
                self.icons.append((op, m.rq(self.loader + 16)))

        def get_icon(u):
            icon(u, "get")
            m.wr(u.reg_read(DI), words(0, 0, 0))

        unref = self.site(m.rq(0x9BA8B8) if self.original else 0, "::RefCounted>::unreference")
        release = m.hooks[unref]
        m.hooks[unref] = lambda u: icon(u, "drop") or release(u)
        if self.original:
            equal(m.rq(0x9BB2F8), 0x88DCC0, "init_ref slot")
        self.hook(self.site(0x88DCC0, "::RefCounted>::init_ref"), lambda u: icon(u, "ref") or 1)
        for slot, name, callback in (
            (0x9BAFE8, "<std::time::Instant>::elapsed", lambda u: u.reg_write(DX, 0) or 0),
            (0x9BAD68, "::InstanceId>::lookup_validity", lambda u: 1),
            (0x9BB040, "::Button>::get_button_icon", get_icon),
            (0x9BB048, "::BaseButton>::is_disabled", lambda u: 1),
            (0x9BB050, "::BaseButton>::set_disabled", lambda u: 0),
        ):
            self.hook(self.site(m.rq(slot) if self.original else 0, name), callback)
        btn = "::Button>::set_button_icon::<&godot_core::obj::gd::Gd<godot_core::gen::classes::texture_2d::re_export::Texture2D>>"
        self.hook(self.site(0x3EC6F0, btn), lambda u: icon(u, "set", SI) or 0)

        def timer(u, form, value):
            equal(u.reg_read(DI), self.play + 0x28, "timer label handle")
            equal(m.rq(self.panel + 16), MASK, "timer borrow")
            self.timer_forms[form] += 1
            self.timer.append(value)

        self.hook(
            self.site(0x3EC410, "::Label>::set_text::<&str>"),
            lambda u: timer(u, "&str", self.arg(u, SI, DX)),
        )
        string = "::Label>::set_text::<&alloc::string::String>"
        if self.original or any(n.endswith(string) for _, n in m.symbols):
            self.hook(
                self.site(0x3EC130, string),
                lambda u: timer(u, "&String", self.rust(u.reg_read(SI))),
            )
        rt = "::RichTextLabel>::"
        clear = self.site(0x8B2F10, rt + "clear")
        assert clear in m.hooks
        m.hooks[clear] = lambda u: self.label(u, "clear")
        # Let the guest execute its String formatting and releases.
        del m.hooks[self.site(0x3D93C0, "::GraphwarPlayScreenControl>::append_debug_text")]
        for pc, name in (
            (0x8B21A0, "push_color"),
            (0x8B2450, "push_font_size"),
            (0x8B2720, "push_outline_size"),
            (0x8B29D0, "push_outline_color"),
            (0x8B2C80, "pop"),
        ):
            self.hook(self.site(pc, rt + name), lambda u: 0)
        self.hook(self.site(0x8925F0, "::Control>::get_size"), lambda u: u.reg_write(XMM0, 0x43F00000))
        string = rt + "append_text::<&alloc::string::String>"
        if self.original or any(n.endswith(string) for _, n in m.symbols):
            self.hook(
                self.site(0x3EB2F0, string),
                lambda u: self.label(u, "append", self.rust(u.reg_read(SI))),
            )
        self.hook(
            self.site(0x3EB5D0, rt + "append_text::<&str>"),
            lambda u: self.label(u, "append", self.arg(u, SI, DX)),
        )

    def label(self, u, action, value=""):
        equal(u.reg_read(DI), self.play + 0x38, "label handle")
        equal(self.m.rq(self.panel + 16), MASK, "label borrow")
        self.actions.append((action, value) if action == "append" else (action,))
        self.text = self.text + value if action == "append" else ""

    def refresh(self, u, access, addr, size, value, data):
        self.stores.add(("consume" if self.in_panel else "request", hex(u.reg_read(IP))))
        if self.in_panel:
            equal((addr, size, value), (self.panel + 0xA2, 2, 0), "consume flags")
            self.actions.append(("consume",))
        else:
            super().refresh(u, access, addr, size, value, data)
            equal(self.m.rq(self.panel + 16), 0, "request after clearing borrow")
            self.actions.append(("request",))

    def flags(self):
        return tuple(self.m.rd(self.play + 0x88, 5))

    def prepare(self, case):
        self.reset(mode=case.view)
        m = self.m
        m.wr(self.hi + 0x168, words(self.backend))
        m.wr(self.play + 16, words(self.loader))
        # Freeze the state and tick. Set only the function event bit to seed the label.
        m.wr(self.gsm + 0x120, bytes([case.state]))
        m.wr(self.play + 0x8B, bytes([1, case.state]))
        self.schedule = pack("<II", int(case.tick is not None), case.tick or 0)
        m.wr(self.play, self.schedule)
        self.text = ""
        self.in_panel = False
        self.actions = []
        self.client_present(True)
        self.panel_step(True)
        equal(self.actions[:2], [("consume",), ("clear",)], "seed")
        equal(self.flags(), (case.view, 1, 0, 0, case.state), "seed flags")
        equal(self.text, case.history(), "seed text")
        self.history_ops = tuple(self.actions)

    def client_present(self, present):
        # Only the Option niche changes. The same client returns, with no game tick.
        self.m.wr(self.client, words(self.queue if present else 0))

    def panel_step(self, present):
        m = self.m
        self.timer = []
        self.icons = []
        self.in_panel = True
        self.times = repeat((100, 0))
        self.visits = 0
        self.pumps = 0
        m.uc.reg_write(SP, m.STACK_BASE + m.STACK_SIZE - 0x2000)
        m.uc.reg_write(self.root_reg, self.root)
        try:
            m.uc.emu_start(self.entry, self.exit, timeout=5_000_000)
        except Exception:
            print("panel fault", hex(m.uc.reg_read(IP)), "stack", hex(m.uc.reg_read(SP)), self.actions)
            raise
        self.in_panel = False
        equal(self.pumps, int(not self.original), "backend pump skips")
        equal(len(self.timer), int(present), "panel timer")
        order = [("ref", 1), ("get", 0), ("ref", 0), ("drop", 0), ("set", 0), ("drop", 0)]
        equal(self.icons, order if present else [], "panel icon calls and loader borrow")
        equal((m.uc.reg_read(IP), self.visits), (self.exit, 1), "panel caller")
        equal((m.rq(self.backend + 16), m.rq(self.panel + 16)), (0, 0), "caller releases")
        equal((m.rq(self.modules + 16), m.rq(self.loader + 16)), (0, 0), "panel borrows")
        equal(m.rd(self.play, 8), self.schedule, "refresh_tick")

    def direct_clear(self):
        """Isolate the named Linux clear_state body from the inlined expiry path."""
        assert self.original
        m = self.m
        for toggle, event in ((0, 0), (1, 0), (0, 1), (1, 1)):
            case = Case("direct", tick=1)
            self.prepare(case)
            m.wr(self.play + 0x8A, bytes([toggle, event]))
            self.actions = []
            before = m.rd(self.play, 144)
            m.wr(self.panel + 16, words(MASK))
            m.invoke(0x3D8FD0, self.play)
            equal(m.rq(self.panel + 16), MASK, "clear borrow")
            m.wr(self.panel + 16, words(0))
            equal(m.rd(self.play, 144), before, "clear_state retained control")
            equal((self.actions, self.text), ([("clear",)], ""), "clear only")
            for i, present in enumerate((False, True, True)):
                self.actions = []
                self.client_present(present)
                self.panel_step(present)
                expected = self.history_ops if i == 1 and (toggle or event) else ()
                equal(tuple(self.actions), expected, ("clear_state + process", i))
                equal(self.text, case.history() if i and (toggle or event) else "", "clear result")
                equal(self.flags()[2:4], (0, 0) if present else (toggle, event), "after direct clear")
        print("reference clear_state 0x3d8fd0: 4 flag pairs x 3 panel calls")

    def exercise(self, case, previous):
        self.prepare(case)
        # Start at Some(0), just before saving. Command routing has its own probe.
        self.m.wr(self.hi + 0xC8, pack("<II", 1, 0))
        for index, now in enumerate(((100, 1), (103, 1), (103, 2), (103, 3), (103, 4), (103, 5))):
            where = case.name, now
            present = not 2 <= index < 2 + case.gap
            self.client_present(present)
            if case.event and index == 2:
                self.m.wr(self.play + 0x8B, b"\x01")
            self.actions = []
            before = self.flags()
            row = self.step(now)
            after_media = self.text
            media_ops = tuple(self.actions)
            self.actions = []
            self.panel_step(present)
            panel_ops = tuple(self.actions)
            after = self.flags()
            request = index == 2 and not previous
            wanted = ()
            if index == 0:
                wanted = (("clear",), ("append", PATH), ("append", "\n"))
            elif index == 2:
                wanted = (("clear",),) + ((("request",),) if request else ())
            equal(media_ops, wanted, (where, "media"))
            equal(row.after.deadline, (103, 1) if index < 2 else None, (where, "deadline"))
            expected = (case.view, 1, int(request or before[2]), before[3], case.state)
            equal(row.flags, expected, (where, "before panel"))
            draw = present and (any(expected[2:4]) or case.tick == 0)
            equal(panel_ops, self.history_ops if draw else (), (where, "panel"))
            clean = (case.view, 1, 0, 0, case.state)
            equal(after, clean if present else expected, (where, "after panel"))
            if index == 0:
                equal(after_media, PATH + "\n", (where, "save"))
            if index == 2:
                equal(after_media, "", (where, "expiry"))
            if index < 2:
                expected_text = case.history() if case.tick == 0 else PATH + "\n"
            elif index < 2 + case.gap or (previous and not case.event and case.tick != 0):
                expected_text = ""
            else:
                expected_text = case.history()
            equal(self.text, expected_text, (where, "label"))
            yield dict(
                case=case.name,
                time=now,
                client=present,
                before=before,
                media=media_ops,
                mid=row.flags,
                message=after_media,
                panel=panel_ops,
                timer=tuple(self.timer),
                after=after,
                text=self.text,
            )


PATH = "/synthetic/图/Graphwar/graphwar_1735689600.png"


class Case(NamedTuple):
    name: str
    view: int = 1
    state: int = 4
    gap: int = 0
    tick: int | None = None
    event: bool = False

    def history(self):
        if not self.view:
            return ""
        current = "P7: f(x) = x7\nP11: f(x) = x11\n" if self.state == 2 else ""
        return current + "P11: f(x) = x\u200b+\u200b11\nP7: f(x) = x\u200b+\u200b7\n"


CASES = (
    Case("all"),
    Case("recent", view=0),
    Case("all-gap", gap=2),
    Case("recent-gap", view=0, gap=2),
    Case("waiting", state=2),
    Case("event-gap", gap=2, event=True),
    Case("future-tick", tick=1),
    Case("due-tick", tick=0),
)


def run(path, trace, *, previous=False, require_timer_string=False):
    probe = Overlay(path)
    if path is None:
        probe.direct_clear()
    probe.timer_forms.clear()
    rows = []
    for case in CASES:
        series = list(probe.exercise(case, previous))
        rows.extend(series)
        print(
            case.name,
            "toggle before/after",
            " ".join(f"{r['mid'][2]}/{r['after'][2]}" for r in series),
            "panel clears",
            sum(("clear",) in r["panel"] for r in series),
            "final lines",
            series[-1]["text"].count("\n"),
        )
        if trace:
            for row in series:
                print(json.dumps(row, ensure_ascii=False).replace("\u200b", r"\u200b"))
    print(len(CASES), "sequences,", len(rows), "paired frames, stores", sorted(probe.stores))
    # Include the eight history seeds as well as the paired frames.
    print("timer calls including seeds", dict(probe.timer_forms))
    if path is None or require_timer_string:
        equal(dict(probe.timer_forms), {"&String": 50}, "timer argument form")
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path, help="unstripped Linux release player")
    parser.add_argument("--previous", type=Path, help="negative control without expiry refresh")
    parser.add_argument("--trace", action="store_true")
    parser.add_argument(
        "--require-timer-string", action="store_true", help="require the reference &String overload"
    )
    args = parser.parse_args()
    if args.require_timer_string and not args.player:
        parser.error("--require-timer-string needs --player")
    if not __debug__:
        parser.error("asserts required")
    reference = run(None, args.trace)
    if args.previous:
        old = run(args.previous, args.trace, previous=True)
        different = [a for a, b in zip(reference, old, strict=True) if a["text"] != b["text"]]
        equal(
            {r["case"] for r in different},
            {"all", "all-gap", "waiting", "future-tick"},
            "negative cases",
        )
        print("previous player:", len(different), "different post-panel text snapshots")
    if args.player:
        player = run(args.player, args.trace, require_timer_string=args.require_timer_string)
        for r, p in zip(reference, player, strict=True):
            equal(p, r, (r["case"], r["time"]))
        print("player matches reference for control flags, timer text, panel actions and text")


if __name__ == "__main__":
    main()
