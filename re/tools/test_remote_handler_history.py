"""Negative controls for the cross-release dispatch table. No binary required."""

import csv
from collections import Counter
from unittest import TestCase

from remote_dispatch_vm import Q, REF, MANAGER, routes
from remote_handler_history import (
    TABLE,
    beyond,
    check_initial,
    check_progress,
    check_route,
    record,
    remaining,
    render,
)
from remote_room_name import COPY, validate


def group(early):
    stops = {}
    extra = []
    with TABLE.open(encoding="utf-8") as f:
        for r in csv.DictReader(f, delimiter="\t"):
            value = r["through_50" if early else "from_53"]
            if value == "-":
                continue
            point = tuple(map(int, value.split(":")))
            if r["side"] == "file":
                extra.append(point)
                continue
            key = (
                r["side"],
                int(r["tag"]),
                r["event"],
                r["case"],
                r["stop"],
                r["manager"],
            )
            record(stops, key, point)
    return stops, extra


class History(TestCase):
    def test_table_accounts_for_all_sites(self):
        groups = {early: group(early) for early in (True, False)}
        self.assertEqual(render(groups), TABLE.read_text(encoding="utf-8"))
        self.assertEqual(
            Counter(k[0] for k in routes()), Counter(up=25, down=41, leader=1)
        )
        for early, (stops, extra) in groups.items():
            sites = [*stops.values(), *extra]
            entry = {k: v for k, v in stops.items() if k[3] == "entry"}
            check_initial(entry, sites, early)
            self.assertEqual({k[:2] for k in entry}, routes().keys())
            self.assertEqual(
                {
                    (side, tag, case, mode, role)
                    for side, tag, _, case, mode, role in stops
                    if case != "entry"
                },
                set(beyond(early)),
            )
            self.assertEqual(remaining(stops, sites, early), extra)
            with self.assertRaises(ValueError):
                check_initial(entry, sites[:-1], early)
            with self.assertRaises(ValueError):
                remaining(stops, sites + [(999, 1)], early)

    def test_matching_columns_across_generations(self):
        old, new = (group(b)[0] for b in (True, False))
        pairs = [(old[k], new[k]) for k in old.keys() & new.keys()]
        self.assertTrue(all(a[1] == b[1] for a, b in pairs))
        self.assertEqual(
            Counter(b[0] - a[0] for a, b in pairs), {1: 4, -1: 1, 3: 36, 4: 41, 2: 84}
        )
        self.assertEqual({(k[0], k[1]) for k in old.keys() ^ new.keys()}, {("up", 4)})

    def test_shared_read_does_not_replace_mutable_access(self):
        stops, extra = group(False)
        sites = [*stops.values(), *extra]
        entry = {k: v for k, v in stops.items() if k[3] == "entry"}
        key = "down", 60, "NameInfo", "entry", "mutable", "name"
        pair = key[:4] + ("unwrap", "name")
        self.assertEqual((entry[pair], entry[key]), ((844, 99), (845, 22)))
        with self.assertRaises(ValueError):
            record(entry, key, entry[pair])
        with self.assertRaises(ValueError):
            check_initial({**entry, key: entry[pair]}, sites, False)
        entry[(*key[:4], "shared", "name")] = entry.pop(key)
        with self.assertRaises(ValueError):
            check_initial(entry, sites, False)
        with self.assertRaises(ValueError):
            remaining(stops, [*stops.values(), (305, 22)], False)

    def test_order_of_tick_and_state_accesses(self):
        def route(missing, n, flags):
            return check_route("down", 2, "tick", False, missing, [1] * n, flags)

        self.assertEqual(route(1, 1, []), ["tick"])
        self.assertEqual(route(2, 2, []), ["tick", "state"])
        self.assertEqual(route(0, 2, [MANAGER + 0x800]), ["tick", "state"])
        for args in ((2, 1, []), (3, 2, []), (0, 2, [MANAGER]), (1, 1, [MANAGER])):
            with self.assertRaises(ValueError):
                route(*args)
        check_progress(2, "tick", 0, [MANAGER + 0x800, MANAGER])
        with self.assertRaises(ValueError):
            check_progress(2, "tick", 0, [MANAGER, MANAGER + 0x800])

    def test_queue_and_guard_are_independent(self):
        self.assertEqual(check_route("up", 4, "ban", False, 0, [], [Q], True), [])
        with self.assertRaises(ValueError):
            check_route("up", 4, "ban", False, 0, [], [Q])
        with self.assertRaises(ValueError):
            check_route("up", 22, "state", False, 1, [1], [])
        check_progress(9, "added", 3, [MANAGER, REF], direct=True)
        for calls, flags in (
            (2, [MANAGER, REF]),
            (3, [MANAGER, Q]),
            (3, [REF, MANAGER]),
        ):
            with self.assertRaises(ValueError):
                check_progress(9, "added", calls, flags, direct=True)

    def test_truncation_preserves_storage_and_utf8_boundary(self):
        name = "a" * 11 + "🎯b"
        raw = name.encode()
        size = len(raw) - 1
        checks = [(0x3E19CD, size), (0x3E19F6, size)]

        def passed(cap, n):
            return MANAGER + 24, cap, COPY, n, raw[:n]

        validate(name, checks, passed(len(raw), size))
        for args in (
            (checks, passed(size, size)),
            (checks, passed(len(raw), 12)),
            (checks[:-1], passed(len(raw), size)),
        ):
            with self.assertRaises(ValueError):
                validate(name, *args)
