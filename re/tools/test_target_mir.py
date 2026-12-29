#!/usr/bin/env python3
"""Negative controls for the one-time target-manager MIR comparison."""

from hashlib import sha256
from pathlib import Path
import sys
from unittest import TestCase, main
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import target_mir as mir  # noqa: E402


class TargetMirTests(TestCase):
    def test_aliasing_and_order(self):
        base = b"alloc1; alloc20; alloc1; alloc20;"
        same = b"alloc12; alloc8; alloc12; alloc8;"
        other = b"alloc12; alloc8; alloc8; alloc12;"
        mapped, order = mir.allocations(base)
        self.assertEqual(order, [b"1", b"20"])
        self.assertEqual(mapped, mir.allocations(same)[0])
        self.assertNotEqual(mapped, mir.allocations(other)[0])

    def test_literals_and_names_are_not_allocation_ids(self):
        prefix = rb'fn alloc32_fn() { xxalloc1; "a\" alloc3 \\"; b"alloc8"; '
        self.assertEqual(
            mir.allocations(prefix + b"alloc5"), (prefix + b"alloc0", [b"5"])
        )

    def test_retirement_requires_exactly_one_complete_definition(self):
        snippet = b"const XYZ: u16 = {\n    4\n}\n\n"
        data = b"header\n" + snippet + mir.LONG
        with patch.dict(
            mir.REMOVED, {b"const XYZ:": sha256(snippet).hexdigest()}, clear=True
        ):
            self.assertEqual(mir.retire(data), b"header\n" + mir.SHORT)
            for bad in (
                data.replace(b"4", b"7"),
                data.replace(snippet, b""),
                data.replace(snippet, snippet * 2),
                data.replace(mir.LONG, mir.SHORT),
                data + mir.SHORT,
                data + mir.LONG,
            ):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    mir.retire(bad)


if __name__ == "__main__":
    main()
