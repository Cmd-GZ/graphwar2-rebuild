#!/usr/bin/env python3
"""Run Replay ask_exit_play through the two root dispatchers with synthetic slots.

Use campaign_commands' Godot and backend substitutes with or without video.
A mode write inside switch_to is an artificial control.
"""
import argparse
from itertools import product
from pathlib import Path

from campaign_commands import Commands, check

CASES = list(product((None, 1, 2), (False, True), (False, True), (False, True)))


class ReplayExit(Commands):
    def __init__(self, path):
        super().__init__(path)
        if self.orig:
            self.trace(0x3B41B0, "video")

    def show(self, u):
        super().show(u)
        # The inlined stop has no disconnect call for a missing client.
        self.watch_empty = self.m.rq(self.be + 0x1F8) == 0

    def sample(self, case, trace, previous=False):
        flip, client, audio, replay = case
        actions, end = self.invoke_button("ask_exit_play", 4, flip, client, audio, replay)
        check(self.view == ("ReplayLobby", 4) and end == (4 if flip is None else flip), (self.view, end))
        expected = ["show"] + ["unmute"] * int(audio) + [f"key.{self.none}", "client", "server"]
        if self.video:
            expected.append("video")
        if self.orig:
            expected.append("end")
            check(self.borrows == [("0x3b4126", -1), ("0x3b41b8", 0)], self.borrows)
        check(actions == expected, (case, actions))
        common = []
        for event, held, prev, counts in self.log:
            check(not held and prev == 1)
            check(counts[1:] == (0, 0, 0, -int(event == "unmute"), 0), counts)
            if self.orig:
                check(counts[0] == -int(event not in ("show", "end")), (case, event, counts))
            if event == "video":
                check(counts[0] == (0 if previous else -1), (case, event, counts))
            if event not in ("video", "end"):
                common.append(("clear" if event.startswith("key.") else event, counts[0]))
        if trace:
            print(case, "borrow writes", self.borrows, "actions", list(zip(self.where, self.log)))
        return tuple(common), tuple(word for _, word in self.borrows)


def run(path, trace, *, previous=False):
    root = ReplayExit(path)
    return {case: root.sample(case, trace, previous) for case in CASES}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--player", type=Path)
    parser.add_argument("--previous", type=Path)
    parser.add_argument("--trace", action="store_true")
    args = parser.parse_args()
    ref = run(None, args.trace)
    print("Linux 2.0.60", len(ref), "cases", ref[(None, True, True, True)])
    if args.previous:
        old = run(args.previous, args.trace, previous=True)
        for case, (actions, writes) in old.items():
            check(writes == (-1, 0, -1, 0), (case, writes))
            check(actions == tuple((event, 0 if event in ("unmute", "clear") else count)
                                   for event, count in ref[case][0]), (case, actions))
        print("previous", len(old), "differences", old[(None, True, True, True)])
    if args.player:
        current = run(args.player, args.trace)
        for case in ref:
            check(ref[case] == current[case], (case, ref[case], current[case]))
        print("player", len(current), "matches")


if __name__ == "__main__":
    main()
