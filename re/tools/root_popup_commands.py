#!/usr/bin/env python3
"""Compare Linux 2.0.60 popup commands with a symbolized player or video build.

Start at process_button_pressed after running ready's child loop. Hook Godot,
the leadership answer, bot requests and both service starts. Visibility persists
between commands. The non-scene tables and extra borrows are stress inputs.
The probe does not demonstrate re-entry or a visible failure in a live game.
"""

import argparse
from collections import Counter
from pathlib import Path

from campaign_dispatch import empty_level, empty_store
from campaign_join import function_insns
from capstone.x86_const import X86_OP_MEM
from linux_oracle import ROOT, SHA256
from player_machine import DI, DX, IP, SI, SP
from screen_lifetime import (
    Original,
    Player,
    Registration,
    check,
    eq,
    q,
    scene_children,
    screen_plan,
)
from unicorn import UC_HOOK_MEM_WRITE

POPUP = "AddBotPopUp"
CONFIRM = "ConfirmPlayExitPopUp"
JOIN = "JoinIpPopUp"
STRENGTHS = (3, 10, 25, 100, 250, 1000)
MASK = (1 << 64) - 1


def empty_lan(vm):
    """Read the broadcaster's None value before the inlined is_none guard."""
    if isinstance(vm, Original):
        return (1 << 63) + 1  # 0x514eaa
    return empty_store(vm, "::GraphwarBackend>::new", 0x110, "r15", "rax")


class PopupPlayer(Player):
    """Supply time only inside the inlined LAN setup, before its start stub."""

    creating = None

    def host(self, u, name):
        if name == "clock_gettime" and self.creating is not None:
            eq(u.reg_read(DI), 1)
            self.wr(u.reg_read(SI), q(100, 0))
            return 0
        return super().host(u, name)


class Commands(Registration):
    def install(self, vm):
        if not isinstance(vm, Original):
            return super().install(vm)
        # Enter the full command, not Registration's MainMenu tail. Leave the
        # real query at 0x3b4257 and the stack teardown at 0x3b425c intact.
        vm.hook(0x406250, vm.rtti("CanvasItem"))
        for pc, fn in [
            (0x8AB200, self.write),
            (0x8AAC90, self.read),
            (0x39FE10, self.defer),
            (0x8AA2C0, self.drop),
        ]:
            vm.hook(pc, lambda _, fn=fn: fn())

    def __init__(self, vm, previous):
        super().__init__(vm)
        self.previous = previous
        self.replace_holder = False
        self.orig = isinstance(vm, Original)
        self.entry = (
            0x3B0830
            if self.orig
            else vm.pick("::GraphwarRootNode>::process_button_pressed")
        )
        self.mode = self.table_ptr + 0xCC
        self.selected = vm.root + 0xB0
        self.none = 1 << 63 if self.orig else empty_level(vm)
        self.be = vm.alloc(0x300)
        vm.wr(self.be, q(3, 1, 0))
        self.lan_none = empty_lan(vm)
        vm.wq(self.be + 24 + 0x110, self.lan_none)
        vm.wq(self.table_ptr + 48, self.be)
        self.client = self.be + 0x1F8
        self.active = False
        self.sites = set()
        vm.uc.hook_add(
            UC_HOOK_MEM_WRITE, self.borrow, begin=self.be + 16, end=self.be + 16
        )
        if self.orig:
            # The original calls show_pop_up even on an empty map. In a player
            # it can be inlined, so compare the actual hash / visibility calls.
            vm.watch(self.popup, self.opening)
        for pc, name, fn in [
            (0x4C2B90, "::GraphwarSetupControl>::is_leader_local", self.leader),
            (0x516970, "::GraphwarGameClient>::request_add_bot", self.request),
            (
                0x514EA0,
                "::CommandBusHost>::on_start_lan_broadcaster",
                lambda u: vm.log.append(("lan",)),
            ),
            (
                0x515500,
                "::CommandBusHost>::on_start_server_broker_handler",
                lambda u: vm.log.append(("broker",)),
            ),
        ]:
            vm.hook(pc if self.orig else name, fn)
        if not self.orig:
            # The host hook above is mandatory. Some older callers also enter
            # a separate backend method when the host wrapper is inlined.
            method = "::GraphwarBackend>::start_lan_broadcaster"
            if any(name.endswith(method) for _, name in vm.symbols):
                # The unit-returning player takes self in rdi. Older Result
                # builds receive the result slot first and self in rsi.
                self.unit_lan = any(
                    ins.mnemonic == "cmp"
                    and op.type == X86_OP_MEM
                    and op.size == 8
                    and not op.mem.index
                    and ins.reg_name(op.mem.base) == "rdi"
                    and op.mem.disp == 0x110
                    for ins in function_insns(vm, vm.pick(method))
                    for op in ins.operands
                )
                vm.hook(method, self.lan)
            else:
                vm.watch(vm.pick("::GraphwarLanBroadcasterV6>::new"), self.constructing)
                vm.hook("::GraphwarLanBroadcasterV6>::start", self.starting)

        hashes = (
            [0x47DAA0]
            if self.orig
            else vm.sites(
                "<std::hash::random::RandomState as core::hash::BuildHasher>::hash_one::<&str>"
            )
        )
        for pc in set(hashes):
            vm.watch(pc, self.hashed)

    def opening(self, u, *_):
        eq(u.reg_read(DI), self.table_ptr)
        name = self.e.rd(u.reg_read(SI), u.reg_read(DX)).decode()
        if name == POPUP:
            eq((self.cmd, self.answer), ("add_bot", 1))
            eq(self.e.rq(u.reg_read(SP)), 0x3B2D7C)
            eq(self.e.rq(self.be + 16), self.initial + 1)
        self.opened.append(name)

    def constructing(self, u, *_):
        eq(
            (self.cmd, self.e.creating, self.e.rq(self.be + 16)),
            ("cancel_join_ip", None, MASK),
        )
        self.e.creating = u.reg_read(DI)

    def starting(self, u):
        eq((u.reg_read(DI), self.e.rq(self.be + 16)), (self.e.creating, MASK))
        self.e.creating = None
        self.e.log.append(("lan",))

    def lan(self, u):
        owner = u.reg_read(DI if self.unit_lan else SI)
        eq((owner, self.e.rq(self.be + 16)), (self.be + 24, MASK))
        self.e.log.append(("lan",))
        if self.unit_lan:
            return
        dst = u.reg_read(DI)
        self.e.wr(dst, bytes(32))
        return dst

    def borrow(self, u, kind, addr, size, value, *_):
        if self.active and self.cmd.startswith("add_bot"):
            eq((addr, size), (self.be + 16, 8))
            if self.cmd == "add_bot":
                verb = "release" if value == self.initial else "acquire"
                self.sites.add((verb, hex(u.reg_read(IP))))
            self.e.log.append(("borrow", signed(value)))

    def leader(self, u):
        eq((u.reg_read(DI), self.e.rq(self.be + 16)), (self.client, self.initial + 1))
        self.sites.add(("leader-return", hex(self.e.rq(u.reg_read(SP)))))
        self.e.log.append(("leader", self.answer))
        return self.answer

    def request(self, u):
        eq((u.reg_read(DI), self.e.rq(self.be + 16)), (self.client, MASK))
        self.e.log.append(("request", u.reg_read(SI)))

    def hashed(self, u, *_):
        if self.active:
            eq(u.reg_read(DI), self.table_ptr + 32)
            key = self.e.rd(u.reg_read(SI), u.reg_read(DX)).decode()
            if key == POPUP:
                self.popup_depth()
            self.e.log.append(("hash", key))

    def popup_depth(self):
        eq((self.cmd, self.answer), ("add_bot", 1))
        actual = self.e.rq(self.be + 16)
        expected = self.initial + int(not self.previous)
        check(
            actual == expected,
            (POPUP, "backend borrow", actual, "expected", expected, self.e.log),
        )

    def read(self):
        eq(self.e.rq(self.selected), self.none)
        self.play_visible = self.slots[self.arg(0)] in self.visible
        return super().read()

    def write(self):
        eq(self.e.rq(self.selected), self.none)
        super().write()
        _, name, on = self.e.log[-1]
        if name == POPUP and on:
            self.popup_depth()
        if on:
            self.visible.add(name)
        else:
            self.visible.discard(name)

    def layout(self, seed, items):
        if not self.orig:
            eq(self.e.creating, None)
        # Each layout uses a fresh backend without a broadcaster.
        self.e.wq(self.be + 24 + 0x110, self.lan_none)
        self.zero_capacity(seed)
        _, self.order = self.collect(items)
        self.keys = dict(self.order)
        eq(self.keys, {name: i for i, ty, name in items if ty != "Node"})
        self.visible = self.keys.keys() & {"GameSetup", "background"}
        self.variant = None
        self.ads = False
        self.e.wq(self.selected, self.none)

    def run(self, cmd, mode=2, answer=1, initial=0):
        vm = self.e
        self.cmd, self.answer, self.initial = cmd, answer, initial
        self.opened = []
        vm.log = []
        vm.wq(self.be + 16, initial)
        vm.wq(self.client, 0 if answer is None else 12345)
        vm.wr(self.mode, bytes([mode, 1]))
        if cmd == "cancel_level":
            key = b"level_0"
            p = vm.alloc(len(key)) if self.orig else vm.new(len(key), 1)
            vm.wr(p, key)
            vm.wr(self.selected, q(len(key), p, len(key)))
        present = "PlayScreen" in self.visible
        self.active = True
        try:
            vm.invoke(self.entry, vm.root, *self.string(cmd))
        finally:
            self.active = False
        eq(vm.rq(self.be + 16), initial)
        eq(vm.rd(self.mode, 2), bytes([mode, 1]))
        eq(vm.rq(self.selected), self.none)
        eq(self.variant, None)
        return tuple(vm.log), tuple(sorted(self.visible)), present


def signed(n):
    n &= MASK
    return n if n < (1 << 63) else n - (1 << 64)


def cases():
    setup = (ROOT / "recovered-src/GameSetup.tscn").read_text(encoding="utf-8")
    check('input_text = "add_bot"' in setup)
    yield "scene", scene_children()
    yield (
        "duplicate",
        [
            (31, "Control", POPUP),
            (32, "Node2D", "PlayScreen"),
            (33, "Control", JOIN),
            (34, "Control", "GameSetup"),
            (35, "Control", CONFIRM),
            (36, "Node2D", POPUP),
            (37, "Node", POPUP),
            (38, "Control", "background"),
        ],
    )
    yield "missing", [(39, "Control", "AddBotPopup"), (40, "Control", "PlayScreen")]
    yield "empty", []


def steps():
    for initial in (0, 2):
        for answer in (None, 0, 1, 1):
            yield "add_bot", 2, answer, initial
    for cmd in (
        "join_ip",
        "join_ip",
        "ask_exit_play",
        "ask_exit_play",
        "cancel_exit_play",
        "add_bot",
        "cancel_add_bot",
        "cancel_add_bot",
        "join_ip",
        "cancel_join_ip",
        "cancel_level",
    ):
        yield cmd, 2, 1, 0
    for i in range(len(STRENGTHS)):
        for answer in (None, 1):
            yield f"add_bot_{i}", 2, answer, 0
    for mode in (0, 1, 3):
        yield "ask_exit_play", mode, 1, 0


def verify(vm, previous=False, trace=False):
    host = Commands(vm, previous)
    result = {}
    counts = Counter()
    for seed in (3, 23):
        for layout, items in cases():
            host.layout(seed, items)
            visible = host.visible.copy()
            for step, args in enumerate(steps()):
                cmd, mode, answer, initial = args
                key = (seed, layout, step, args)
                events, after, play = host.run(*args)
                expected = []
                popup = None
                screen = None
                if cmd == "add_bot":
                    expected.append(("borrow", initial + 1))
                    if answer is not None:
                        expected.append(("leader", answer))
                    if answer:
                        popup = POPUP
                    if previous:
                        expected.append(("borrow", initial))
                elif cmd.startswith("add_bot_"):
                    expected.append(("borrow", -1))
                    if answer is not None:
                        expected.append(("request", STRENGTHS[int(cmd[-1])]))
                    expected.append(("borrow", 0))
                    screen = "GameSetup"
                elif cmd == "join_ip":
                    popup = JOIN
                elif cmd == "ask_exit_play":
                    if mode in (1, 2):
                        popup = CONFIRM
                else:
                    if cmd == "cancel_join_ip":
                        expected.extend([("lan",), ("broker",)])
                    screen = {
                        "cancel_exit_play": "PlayScreen",
                        "cancel_add_bot": "GameSetup",
                        "cancel_join_ip": "LanLobby",
                        "cancel_level": "Campaign",
                    }[cmd]
                if host.orig:
                    eq(host.opened, [popup] if popup else [])
                if popup and host.keys:
                    expected.append(("hash", popup))
                    expected.extend(screen_plan(host.order, False, True, popup))
                    if popup in host.keys:
                        visible.add(popup)
                if cmd == "add_bot" and not previous:
                    expected.append(("borrow", initial))
                if screen:
                    expected.extend(screen_plan(host.order, False, False, screen, play))
                    visible = (visible & {"background"}) | (host.keys.keys() & {screen})
                check(tuple(expected) == events, (key, expected, events))
                eq(tuple(sorted(visible)), after)
                counts.update(e[0] for e in events)
                result[key] = events, after
                if trace and seed == 3 and layout == "duplicate":
                    print(step, args, events, after)
    eq(len(result), 272)
    eq(
        counts,
        Counter(
            borrow=336,
            leader=56,
            hash=66,
            rtti=894,
            set=792,
            get=102,
            lan=8,
            broker=8,
            request=48,
        ),
    )
    print("entry", hex(host.entry), "add_bot sites", sorted(host.sites))
    print("commands", len(result), dict(counts))
    return result


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument(
        "--previous", type=Path, help="expect early release before AddBotPopUp"
    )
    ap.add_argument("--player", type=Path, help="require the reference event order")
    ap.add_argument("--trace", action="store_true")
    args = ap.parse_args()
    if not __debug__:
        raise SystemExit("Run with assertions enabled")
    print("Linux reference", SHA256)
    ref = verify(Original(), trace=args.trace)
    if args.previous:
        old = verify(PopupPlayer(args.previous), previous=True, trace=args.trace)
        eq(ref.keys(), old.keys())
        diff = Counter()
        for k, (log, visible) in ref.items():
            other, after = old[k]
            eq(visible, after)
            if other != log:
                eq(k[-1][0], "add_bot")
                eq(log[:2] + log[-1:] + log[2:-1], other)
                eq(log[2], ("hash", POPUP))
                diff["hit" if ("set", POPUP, 1) in log else "miss"] += 1
        eq(diff, Counter(hit=20, miss=10))
        print("previous early release", dict(diff), "same final visibility")
    if args.player:
        now = verify(PopupPlayer(args.player), trace=args.trace)
        eq(ref.keys(), now.keys())
        for k, v in ref.items():
            check(v == now[k], (k, v, now[k]))
        print("player matches all popup sequences")


if __name__ == "__main__":
    main()
