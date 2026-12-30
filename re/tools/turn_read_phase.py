#!/usr/bin/env python3
"""Make WaitingForFunctions readable at a controlled point within a Tick.

Compare several client table keys with the same third-Tick intervention.
The observers do not change guest instructions, queues, or worker state.
"""

import argparse
from collections import Counter
from copy import deepcopy
import gc
from pathlib import Path
import turn_input_cut as cut
from turn_callback_order import Capture, Notices, inspect
from turn_registration_scene import load_profiles
from player_machine import player_elf_machines


class Stream(Notices):
    """Record the first receive attempt of each Tick, even if it sees no data."""

    def __init__(self, trial):
        super().__init__(trial)
        self.attempts = {}

    def record(self, fd):
        assert fd == cut.FD
        if self.trial.n not in self.attempts:
            self.attempts[self.trial.n] = len(self[fd])
            self.trial.mark("Q")

    def get(self, fd, default=None):
        self.record(fd)
        return super().get(fd, default)

    def setdefault(self, fd, default=None):
        self.record(fd)
        return super().setdefault(fd, default)


class DuringTick(Capture):
    # Ordinary replay cuts deliver all data between ticks.
    trigger = None

    def mark(self, s):
        super().mark(s)
        if self.n == 3 and s == self.trigger:
            # One external delivery, after the recorded partial prefix.
            assert self.m.bufs[cut.FD] == cut.WAIT[: self.prefix]
            self.m.bufs[cut.FD] += cut.WAIT[self.prefix :]
            super().mark("V")

    def run(self, trigger, prefix):
        self.trigger, self.prefix = trigger, prefix
        self.wait = 3
        self.m.bufs = stream = Stream(self)
        turns = []
        for i in range(1, 6):
            if i == 4:
                self.result()
            data = cut.FIRST + cut.WAIT[:prefix] if i == 1 else b""
            if i == 3 and trigger == "before":
                data += cut.WAIT[prefix:]
            response = self.turn(data, i == self.wait + 1)
            turns.append(response)
            if i == 3:
                if trigger == "after":
                    stream[cut.FD] += cut.WAIT[prefix:]
                if stream[cut.FD]:
                    assert stream[cut.FD] == cut.WAIT
                    self.wait = 4
            else:
                assert stream[cut.FD] == (cut.WAIT[:prefix] if i < 3 else b"")
            self.ui(i == self.wait)
        assert self.polls == [2, 3, 4] and self.ops == [(1, "spawn"), (4, "join")]
        assert self.refresh == [0, self.wait]
        assert self.remote == [(1, 58), (1, 43), (1, 43), (1, 49), (self.wait, 30)]
        assert set(stream.attempts) == set(range(1, 6))
        turns, steps, chunks = self.finish(turns)
        inspect(steps, turns, self.frames)
        group = [k for n, k in steps if n == 3]
        order = "".join(s for s in group if s in ("P", "Q", "T"))
        assert sorted(order) == list("PQT")
        if trigger in ("P", "T"):
            assert (
                group.count("V") == 1 and group.index("V") == group.index(trigger) + 1
            )
            early = group.index("V") < group.index("Q")
        else:
            early = trigger == "before"
        assert self.wait == (3 if early else 4)
        assert stream.attempts[3] == (len(cut.WAIT) if early else prefix)
        assert stream.attempts[4] == (0 if early else len(cut.WAIT))
        expected = [b""] * 3 + ([cut.A + cut.BC, b""] if early else [cut.BC, cut.A])
        assert turns == expected
        return (order, turns, steps, chunks, self.ids, self.echo, stream.attempts)


def trials(path, reg, profile, seeds, verbose, vary_ui):
    all_writes = {}
    counts = Counter()
    for seed in seeds:
        for prefix in (0, 1, len(cut.WAIT) - 1):
            for trigger in ("before", "after", "P", "T"):
                c = DuringTick(reg, path, seed, profile=profile)
                row = c.run(trigger, prefix)
                label = "ABC" if row[1][-1] == b"" else "BCA"
                counts[(trigger, label)] += 1
                if verbose:
                    print(seed, prefix, trigger, row[0], label, row[-1], flush=True)
                all_writes[seed, prefix, trigger] = row
                del c
                gc.collect()
    assert counts[("P", "ABC")] and counts[("P", "BCA")]
    print(dict(sorted(counts.items())), flush=True)
    if vary_ui:
        # Hold all other names in order. This is a sensitivity test, not an
        # enumeration of the registration orders that occur in a live room.
        last = len(cut.WAIT) - 1
        for slot, sub in enumerate(profile["ids"]["resubscribe"]):
            control = deepcopy(profile)
            labels = control["labels"]["resubscribe"]
            labels.insert(slot, labels.pop(labels.index("tick_event")))
            for seed in seeds:
                c = DuringTick(reg, path, seed, profile=control)
                assert c.extra_tick == sub
                row = c.run("P", last)
                assert row[1] == all_writes[seed, last, "P"][1]
                all_writes[seed, last, sub] = row
                del c
                gc.collect()
    return all_writes


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--check", action="store_true", required=True)
    ap.add_argument("--observed", type=Path, required=True)
    ap.add_argument("--player", type=Path, nargs="+", required=True)
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument(
        "--vary-ui",
        action="store_true",
        help="also move the UI Tick label across the 19 resubscription slots",
    )
    args = ap.parse_args()
    if not __debug__ or set(player_elf_machines(args.player).values()) != {62}:
        ap.error("requires assertions and Linux x86-64 players")
    profile = load_profiles(args.observed)[0]
    reg = cut.registrations()
    seeds = (1, 3, 4, 7)
    control = trials(None, reg, profile, seeds, args.verbose, args.vary_ui)
    for path in args.player:
        assert trials(path, reg, profile, seeds, False, args.vary_ui) == control
        print("PASS", len(control), path.name, flush=True)
