"""Synthetic handoff controls. The desktop images are checked separately."""

from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

import desktop_backend_history as history
from backend_network_history import U64, Frame
from backend_root_history import verify


class Handoff(TestCase):
    def test_same_apple_toolchain_different_exits(self):
        old = Frame("m56-x86_64", False, {}, None, 56)
        new = replace(old, name="m57-x86_64", version=57)
        self.assertTrue(old.ordinary)
        self.assertFalse(new.ordinary)
        self.assertEqual(new.addresses(), old.addresses())
        before = replace(old, name="m50-x86_64", version=50)
        self.assertFalse(before.ordinary)
        self.assertEqual(before.addresses(), {"L": 0xE0, "G": 0x1F8})
        self.assertEqual(before.absent_lan, (1 << 63) + 1)
        self.assertEqual(old.absent_lan, U64 - 1)

    def test_overlapping_windows_history(self):
        for legacy, tag, version in (("Win-old", "w50", 50), ("Win-60", "w60", 60)):
            with self.subTest(tag=tag):
                a = Frame(legacy, False, {}, None)
                b = Frame(tag, False, {}, None, version)
                self.assertEqual(a.early, b.early)
                self.assertEqual(a.addresses(), b.addresses())
                self.assertEqual(a.absent_lan, b.absent_lan)

    def test_panel_boundary_is_per_slice(self):
        for tag, intel, arm in (
            ("m47", True, False),
            ("m50", False, True),
            ("m53b", False, False),
        ):
            self.assertEqual(history.panel_missing(tag, "x86_64"), intel)
            self.assertEqual(history.panel_missing(tag, "arm64"), arm)

    def test_missing_or_additional_panel_entry_is_rejected(self):
        for tag, panel in (("w45", True), ("w50", False)):
            keys = "RBLGP" if panel else "RBLG"
            with self.subTest(tag=tag), self.assertRaises(ValueError):
                history.exercise(
                    tag, "x86_64", SimpleNamespace(methods=dict.fromkeys(keys))
                )

    def test_prefix_cannot_certify_panel_return(self):
        prefix = [
            ("read", 11),
            ("B", U64),
            ("pump", U64),
            ("global", U64),
            ("B", 0),
            ("P", U64),
            ("read", 31),
            ("A", 1),
        ]
        full = prefix + [("panel", 1, U64), ("A", 0), ("P", 0)]
        for partial, order, wrong in ((True, prefix, full), (False, full, prefix)):
            verify(order, 11, 31, True, True, partial=partial)
            for broken in (wrong, order[:4] + order[5:]):
                with self.assertRaises(ValueError):
                    verify(broken, 11, 31, True, True, partial=partial)
            with self.assertRaises(ValueError):
                verify(order, 11, 31, True, False, partial=partial)

    def test_reject_duplicate_qualified_method(self):
        row = SimpleNamespace(name=history.PROC, addr=15)
        with (
            patch.object(history, "demangle", return_value=[row, row]),
            self.assertRaises(ValueError),
        ):
            history.method_addresses([], False)
