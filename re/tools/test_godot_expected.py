"""Offline controls for the two deliberately noisy Godot scripts."""

import unittest

from godot_expected import (
    BIND,
    SIGNAL,
    TRACE,
    VIEW,
    _expected_views,
    verify_godot_diagnostics as verify,
    verify_import,
)


def view_records():
    # The set of signatures has to come from real runs. Build synthetic
    # log records here to exercise ordering, multiplicity and normalization.
    for msg, origin, first, direct in _expected_views().elements():
        record = [msg, f"at: {origin}", TRACE, f"[0] {first}"]
        if direct:
            record += [
                "[1] _attach (res://tools/recovered_view_check.gd:37)",
                "[2] _check_ad_container (res://tools/recovered_view_check.gd:44)",
            ]
        yield ("\n".join(record) + "\n").replace("@#", "@12345").replace(":#)", ":2)")


SIGNAL_LOG = "\n".join(
    [
        "reentrancy_probe() = panic: " + BIND[0],
        *BIND[1:],
        "ERROR: [panic /test/godot-core/src/storage/mod.rs:221]",
        *BIND,
        "in GraphwarButton::reentrancy_probe()",
        "at: godot_core::private::set_gdext_hook::{{closure}} (/test/godot-core/src/private.rs:94)",
        TRACE,
        "[0] _check_button (res://tools/signal_classes_check.gd:217)",
    ]
)


class DiagnosticTest(unittest.TestCase):
    def test_missing_or_extra_view_diagnostic(self):
        rows = list(view_records())
        self.assertEqual(len(rows), 33)
        reverse = "".join(reversed(rows))
        verify(VIEW, reverse)
        for item in set(rows):
            for damaged in (reverse.replace(item, "", 1), reverse + item):
                with self.subTest(message=item[:80]), self.assertRaises(ValueError):
                    verify(VIEW, damaged)
        for old, replacement in (
            ("tools/recovered/AdContainer.gd", "AdContainer.gd"),
            ("Ad_holder.gd:4", "Ad_holder.gd:7"),
            ("_check_ad_container", "_attach"),
            ("_parse_all (", "totally_unrelated ("),
        ):
            self.assertIn(old, reverse)
            with self.subTest(old=old), self.assertRaises(ValueError):
                verify(VIEW, reverse.replace(old, replacement, 1))

    def test_only_expected_caught_error(self):
        verify(SIGNAL, SIGNAL_LOG)
        verify(SIGNAL, SIGNAL_LOG.replace("/test/", "D:\\work space\\"))
        for bad in (
            SIGNAL_LOG + "\n" + SIGNAL_LOG,
            SIGNAL_LOG.replace("already bound", "already freed", 1),
            SIGNAL_LOG.replace("in GraphwarButton", "in GraphwarRootNode"),
            SIGNAL_LOG.replace("storage/mod.rs", "other.rs"),
            SIGNAL_LOG.replace("_check_button", "_other"),
            SIGNAL_LOG.split(TRACE)[0],
        ):
            with self.assertRaises(ValueError):
                verify(SIGNAL, bad)
        with self.assertRaises(ValueError):
            verify("selftest", SIGNAL_LOG)

    def test_import_and_trailing_diagnostics(self):
        ready = "Initialize godot-rust (test)\n[ DONE ] \033[91mfirst_scan_filesystem\033[0m\n"
        verify_import(ready)
        for incomplete in ("(", "()", "(  )", "(test"):
            with self.subTest(incomplete=incomplete), self.assertRaises(ValueError):
                verify_import(ready.replace("(test)", incomplete))
        verify("setup_rows_check.gd", "WARNING: change in a future release")
        for prefix, name in (
            ("".join(view_records()), VIEW),
            (SIGNAL_LOG, SIGNAL),
            ("", "selftest"),
        ):
            for line in (
                "SCRIPT ERROR: wrong",
                "ERROR: bad",
                "thread 'main' panicked",
                "CrashHandlerException: signal 11",
                "Program crashed with signal 11",
                "ERROR: Parse JSON failed. Error at line 0: got 'not'",
            ):
                with self.subTest(name=name, line=line), self.assertRaises(ValueError):
                    verify(name, prefix + "\n" + line)
                with self.assertRaises(ValueError):
                    verify_import(ready + line)
