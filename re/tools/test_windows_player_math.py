"""Offline tests only. Use synthetic Python callables and a local integer."""

import contextlib
import ctypes as C
import io
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import windows_player_math as wm


SAMPLES = {
    (11, 1.5, 0.0): (1.0, None),
    (11, 0.0, 0.0): (wm.number(0xFFF0000000000000), 34),
    (8, 1.5, 1.25): (2.0, None),
    (8, -1.5, 1.25): (wm.number(0xFFF8000000000000), 33),
    (12, 1.5, 0.0): (3.0, None),
    (12, 720.0, 0.0): (wm.number(0x7FF0000000000000), 34),
}


class WindowsErrnoTests(unittest.TestCase):
    def setUp(self):
        block = patch.object(wm.C, "CDLL", side_effect=AssertionError("no DLL calls"))
        block.start()
        self.addCleanup(block.stop)
        self.cell = (C.c_int * 1)(987)
        self.calls = []
        self.log = io.StringIO()

    def tearDown(self):
        self.assertEqual(self.cell[0], 987)

    def probe(self, mode="match", fault=""):
        def image(side):
            def call(source, x, y, dy, cursor):
                vec = source._obj
                self.assertEqual(dy, 0.0)
                self.assertEqual(vec.cap, vec.len)
                self.assertIn(vec.len, (2, 3))
                self.assertEqual(cursor._obj.value, 0)
                tokens = C.cast(vec.ptr, C.POINTER(wm.Token))[: vec.len]
                tag = tokens[0].tag
                self.assertEqual(
                    [t.tag for t in tokens], [tag, 0] + ([1] if tag == 8 else [])
                )
                self.assertFalse(any(t.bits for t in tokens))
                self.calls.append((side, self.cell[0]))
                value, error = SAMPLES[tag, x, y]
                cursor._obj.value = vec.len
                if error and (side == 0 or mode == "match") and fault != "stale":
                    self.cell[0] = error
                if fault == "no_change" and side == 1 and error:
                    self.cell[0] = self.calls[-1][-1]
                if fault == "changed" and side == 1 and error:
                    self.cell[0] = error
                if fault == "reset" and not error:
                    self.cell[0] = 0
                if fault == "value" and side == 1:
                    return -2.0
                if fault == "nan" and x == -1.5:
                    return wm.number(0x7FF8000000000000)
                if fault == "cursor":
                    cursor._obj.value -= 1
                if fault == "raise":
                    self.cell[0] = 42
                    raise RuntimeError("simulated failure")
                return value

            return call

        reference = SimpleNamespace(recursive=image(0))
        player = SimpleNamespace(function=image(1))
        with contextlib.redirect_stdout(self.log):
            for text in wm.WORDS:
                word = int(text, 16)
                adapter = SimpleNamespace(
                    x87_select=lambda w: w,
                    x87_control_word=lambda: word + (fault == "cw"),
                )
                wm.errno_cases(reference, player, adapter, word, mode, self.cell)
        self.assertEqual(self.calls, [(0, 0), (1, 0), (1, 0x4531), (0, 0x4531)] * 12)
        for text in ("027f", "037f"):
            self.assertEqual(self.log.getvalue().count(f"SELF errno cw={text} "), 12)

    def test_match(self):
        self.probe()

    def test_unchanged(self):
        self.probe("unchanged")

    def test_reject_faults(self):
        for name in ("stale", "no_change", "reset", "nan", "value", "cursor", "cw"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.probe(fault=name)
            self.assertEqual(self.cell[0], 987)
        with self.assertRaises(ValueError):
            self.probe("unchanged", "changed")

    def test_restore(self):
        with self.assertRaisesRegex(RuntimeError, "simulated failure"):
            self.probe(fault="raise")

    def test_reject_invalid_args(self):
        for args, reason in [
            (["--inspect"], "requires --check"),
            (["--check", "--negative"], "incompatible"),
            (["--check"], "Vec player"),
        ]:
            output = io.StringIO()
            argv = ["probe", "--player", "none", "--errno", "match", *args]
            with (
                patch.object(wm, "entry", return_value=(0, "slice")),
                patch.object(sys, "argv", argv),
            ):
                with (
                    contextlib.redirect_stderr(output),
                    self.assertRaises(SystemExit) as exit_code,
                ):
                    wm.main()
            self.assertEqual(exit_code.exception.code, 2)
            self.assertIn(reason, output.getvalue())


if __name__ == "__main__":
    unittest.main()
