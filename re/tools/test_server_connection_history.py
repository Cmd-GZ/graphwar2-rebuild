"""Negative controls for room callback identity and connection source sites."""

from unittest import TestCase

from connection_sync_order import callback_return
from method_boundaries import CONNECTION, connection_method
from server_connection_history import (
    CURRENT,
    EARLY,
    LATE_GROUPS,
    PREVIOUS,
    verify_groups,
    verify_keys,
)


class HandlerImage:
    """Tiny synthetic call sites, no game images required."""

    def __init__(self, **methods):
        self.code = {32 * i: data for i, data in enumerate(methods.values())}
        self.symbols = [
            (32 * i, "<test::GraphwarEventHandler>::" + name)
            for i, name in enumerate(methods)
        ]
        self.symbols.append((32 * len(methods), "end"))

    def pick(self, suffix):
        [pc] = [addr for addr, name in self.symbols if name.endswith(suffix)]
        return pc

    def rd(self, pc, size):
        return self.code[pc].ljust(size, b"\x90")


class ConnectionSources(TestCase):
    def test_same_coordinates_at_different_events(self):
        swapped = dict(CURRENT)
        a, b = "expiry.queue", "unicast.queue"
        swapped[a], swapped[b] = swapped[b], swapped[a]
        self.assertEqual(set(swapped.values()), set(CURRENT.values()))
        with self.assertRaises(ValueError):
            verify_keys(swapped, CURRENT)

    def test_coalesced_helper_is_only_the_previous_control(self):
        self.assertEqual(PREVIOUS["expiry.queue"], PREVIOUS["unicast.queue"])
        self.assertNotEqual(CURRENT["expiry.queue"], CURRENT["unicast.queue"])
        collapsed = dict(CURRENT)
        collapsed["unicast.queue"] = collapsed["expiry.queue"]
        with self.assertRaises(ValueError):
            verify_keys(collapsed, CURRENT)
        with self.assertRaises(ValueError):
            verify_keys(EARLY, CURRENT)

    def test_location_on_wrong_body(self):
        hits = {p: [CURRENT[k] for k in keys] for p, keys in LATE_GROUPS.items()}
        verify_groups("l60", CURRENT, LATE_GROUPS, hits)
        a, b = 0x45AAB0, 0x45A560
        hits[a][-1], hits[b][-1] = hits[b][-1], hits[a][-1]
        with self.assertRaises(ValueError):
            verify_groups("l60", CURRENT, LATE_GROUPS, hits)

    def test_relocated_group_does_not_certify_target(self):
        hits = {p + 8: [CURRENT[k] for k in keys] for p, keys in LATE_GROUPS.items()}
        verify_groups("l57", CURRENT, LATE_GROUPS, hits)
        with self.assertRaises(ValueError):
            verify_groups("l60", CURRENT, LATE_GROUPS, hits)

    def test_short_label_is_bound_to_its_module_and_range(self):
        path = "src/graphwar_server_connection_handler.rs"
        for addr, (name, lines) in CONNECTION.items():
            expected = "GraphwarServerConnectionHandler::" + name
            self.assertEqual(connection_method(addr, name, path, lines, "W"), expected)
            for args in [
                (name, "src/graphwar_game_server.rs", lines, "W"),
                (name, path, {min(lines)}, "W"),
                (name, path, lines, "S"),
                ("tick", path, lines, "W"),
            ]:
                with self.assertRaises(AssertionError):
                    connection_method(addr, *args)

    def test_callback_return_both_boundaries(self):
        call = b"\xff\x50\x20"
        current = HandlerImage(process_events=b"\x90" + call)
        old = HandlerImage(process_events=b"\xc3", dispatch=call)
        self.assertEqual(callback_return(current), 4)
        self.assertEqual(callback_return(old), 35)

    def test_missing_ambiguous_or_unexpected_callback(self):
        call = b"\xff\x50\x20"
        for image in (
            HandlerImage(process_events=b"\xff\x50\x18"),
            HandlerImage(process_events=call * 2),
            HandlerImage(process_events=call, dispatch=b"\xc3"),
            HandlerImage(process_events=call, process_events_with=call),
        ):
            with self.assertRaises(ValueError):
                callback_return(image)
