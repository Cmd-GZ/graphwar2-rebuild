#!/usr/bin/env python3
"""Compare the root's mode writes at screen switches and exit_play decisions.

Use synthetic backend slots. Stop at network, media and recording boundaries.
Changing the mode inside show_screen tests when the command reads it again.
"""

import argparse
from itertools import product
from pathlib import Path

from campaign_root import Trial, check, words
from exit_play_oracle import SCREENS
from player_machine import DI, DX, SI
from unicorn import UC_HOOK_MEM_READ, UC_HOOK_MEM_WRITE

# Command, resulting mode and screen, original mode store.
CHANGES = (
    ("player_settings", 3, "PlayerScreen", 0x3B08AC),
    ("exit_player_settings", 0, "MainMenu", 0x3B0931),
    ("campaign", 1, "Campaign", 0x3B0996),
    ("replay", 4, "ReplayLobby", 0x3B237F),
    ("exit_replay_lobby", 0, "MainMenu", 0x3B2CAA),
    ("exit_campaign", 0, "MainMenu", 0x3B2E24),
    ("multiplayer", 2, "LanLobby", 0x3B3168),
    ("exit_lan_lobby", 0, "MainMenu", 0x3B3416),
)


class Commands(Trial):
    def __init__(self, path):
        super().__init__(path)
        m = self.m
        self.cmd = m.alloc(64)
        self.mode_ptr = self.root + self.mode
        self.client_word = m.rq(self.be + 0x1F8)
        if not self.orig and self.inline_stop:
            slot = self.be + 0x1F8
            m.uc.hook_add(UC_HOOK_MEM_READ, self.empty_client, begin=slot, end=slot)
        self.audio_ptr = self.root + (0x16F0 if self.orig else 0x1F0)
        m.uc.hook_add(UC_HOOK_MEM_WRITE, self.store, begin=self.mode_ptr - 15, end=self.mode_ptr)
        for pc, name in [
            (0x514EA0, "start_lan_broadcaster"),
            (0x515500, "start_server_broker_handler"),
            (0x514D20, "stop_lan_broadcaster"),
            (0x5151B0, "stop_server_broker_handler"),
        ]:
            wrapper = "::CommandBusHost>::on_" + name
            if self.orig:
                self.hook(pc, name)
            elif any(symbol.endswith(wrapper) for _, symbol in m.symbols):
                self.hook(m.pick(wrapper), name)
            elif name == "stop_lan_broadcaster":
                # With both stop methods inlined, observe the actual Option write.
                slot = self.be + 0x128
                m.wr(slot, words(0))
                m.wr(self.be + 0x1E0, words(0xFFFFFFFF))
                m.uc.hook_add(UC_HOOK_MEM_WRITE, self.lan_stop, begin=slot, end=slot)
            else:
                check(name == "stop_server_broker_handler", name)
                self.trace(m.pick("::GraphwarBackend>::stop_server_broker_handler"), name, self.broker_stop)
        if self.orig:
            self.entry = 0x3B0830
            # Supply a successful setup-node lookup for the replay play-chat toggle.
            for pc in (
                0x3A0810,
                0x41D110,
                0x447D10,
                0x3BB810,
                0x47FB90,
                0x409FB0,
                0x47FA50,
                0x4C5E10,
                0x47F890,
            ):
                m.hook_funcs[pc] = lambda u: 0
            m.hook_funcs[0x3AB0A0] = lambda u: m.wr(u.reg_read(DI), words(1, 0xA0, 0xB0, 0xC0))
        else:
            self.replace(m.pick("::CommandBusHost>::on_enable_play_chat_button"), lambda u: None)
            # The multiplayer button may inline the command-bus adapter.
            self.replace(m.pick("::GraphwarBackend>::start_lan_broadcaster"), self.lan)

    def empty_client(self, u, kind, addr, size, value, *_):
        # With no client there is no disconnect call. Watch the inlined
        # stop's Option test after the campaign key is cleared.
        if self.watch_empty and self.log and self.log[-1][0].startswith("key."):
            check(size == 8 and self.m.rq(addr) == 0)
            self.snap("client")

    def lan_stop(self, u, kind, addr, size, value, *_):
        check(size == 8 and self.m.rq(addr) == 0 and value & ((1 << 64) - 1) == (1 << 64) - 2)
        check(self.m.rq(self.be + 16) == (1 << 64) - 1)
        self.snap("stop_lan_broadcaster")

    def broker_stop(self, u):
        check(u.reg_read(DI) == self.be + 24 and self.m.rq(self.be + 16) == (1 << 64) - 1)
        check(self.m.rq(self.be + 0x240) == 0)

    def lan(self, u):
        dst = u.reg_read(DI)
        self.m.wr(dst, bytes(32))
        return dst

    def store(self, u, kind, p, size, value, *args):
        if p <= self.mode_ptr < p + size:
            self.snap("mode." + str((value >> ((self.mode_ptr - p) * 8)) & 255))

    def show(self, u):
        m = self.m
        self.view = (m.rd(u.reg_read(SI), u.reg_read(DX)).decode(), m.rd(self.mode_ptr, 1)[0])
        if self.flip is not None:
            m.wr(self.mode_ptr, bytes([self.flip]))

    def invoke_button(self, cmd, mode, flip=None, client=False, audio=False, replay=False):
        m = self.m
        self.previous = 1
        self.route = "exit"
        self.log, self.where, self.access, self.borrows = [], [], [], []
        self.view = None
        self.watch_empty = cmd == "exit_play" and not client
        self.disconnected = self.dropped = False
        self.mod_borrows = []
        self.bus_calls = []
        self.flip = flip
        self.initial = words(self.none, 0, 0)
        m.wr(self.slot, self.initial)
        m.wr(self.mode_ptr, bytes([mode, self.previous]))
        m.wr(self.audio_ptr, words(self.audio if audio else 0))
        if not self.orig:
            m.wr(self.audio + 0xE9, b"\1")
        m.wr(self.be + 0x1F8, words(self.client_word if client else 0))
        m.wr(self.be + 24, words(0 if replay else 2))
        m.wr(self.cmd, cmd.encode())
        invoke = m.invoke_sparse if self.orig else m.invoke

        invoke(self.entry, self.root, self.cmd, len(cmd))
        check(m.rd(self.prev, 1) == b"\1" and m.rq(self.slot) == self.none)
        check(m.rq(self.be + 16) == 0 and m.rq(self.rec) == self.rec_count)
        if not self.orig and self.inline_stop:
            check(self.disconnected == self.dropped == client)
            check(m.rq(self.be + 0x1F8) == 0)
        mode_end = m.rd(self.mode_ptr, 1)[0]
        return [item[0] for item in self.log], mode_end

    def change(self, cmd, mode, screen, pc):
        actions, end = self.invoke_button(cmd, (mode + 1) % 5)
        stamp = "mode." + str(mode)
        check(
            actions.count(stamp) == actions.count("show") == 1
            and actions.index(stamp) < actions.index("show"),
            (cmd, actions),
        )
        check(self.view == (screen, mode) and end == mode, (cmd, self.view, end))
        if cmd == "exit_lan_lobby":
            expected = ["stop_lan_broadcaster", "stop_server_broker_handler", stamp, "show"]
            check(actions == expected + (["end"] if self.orig else []), actions)
        if self.orig:
            check(self.where[actions.index(stamp)] == hex(pc), (cmd, self.where))
        return self.view

    def exit(self, mode, flip, client, audio, replay):
        actions, end = self.invoke_button("exit_play", mode, flip, client, audio, replay)
        check(self.view == (SCREENS[mode], mode), (mode, self.view))
        check(end == flip, (mode, end, flip))
        start = (
            ["gate"]
            if mode == 1
            else ["start_lan_broadcaster", "start_server_broker_handler"]
            if mode == 2
            else []
        )
        expected = start + ["show"]
        if client and flip in (1, 2):
            expected.extend(["recorder", "replay"])
        if audio:
            expected.append("unmute")
        expected.extend(["key." + str(self.none), "client", "server"])
        if self.orig:
            expected.extend(["video", "end"])
        check(actions == expected, (mode, flip, client, audio, replay, actions))
        common = self.log[actions.index("show") + 1 :]
        for name, held, prev, counts in common:
            check(not held and prev == 1)
            check(
                counts
                == (
                    -int(name != "end"),
                    int(name == "recorder"),
                    0,
                    0,
                    -int(name == "unmute"),
                    -int(name == "replay"),
                ),
                (name, counts),
            )
        return [
            ("clear" if event.startswith("key.") else event, counts)
            for event, _, _, counts in common
            if event not in ("video", "end")
        ]


def run(path):
    vm = Commands(path)
    results = {}
    for change in CHANGES:
        results[change] = vm.change(*change)
    for case in product(range(5), range(5), *([(False, True)] * 3)):
        results[case] = vm.exit(*case)
    check(len(results) == 208)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path)
    options = parser.parse_args()
    reference = run(None)
    if options.player:
        check(run(options.player) == reference)
    print("8 mode writes before show, 200 exit_play screen and save cases")


if __name__ == "__main__":
    main()
