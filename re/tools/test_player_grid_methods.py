"""Production grid names, including the old explicit host and closure types."""

import unittest

import player_grid_methods as gm


class PlayerGridNames(unittest.TestCase):
    def test_direct(self):
        for method in sorted(gm.HOST_METHODS | {gm.INSERT}):
            prefix = gm.OWNER + method
            args = f"{gm.CONTROL}, {gm.VBOX}" if method == gm.INSERT else gm.HOST
            for name in (prefix, f"{prefix}::<{args}>"):
                for extra in ("", ".llvm.92", " (.llvm.12)"):
                    self.assertTrue(gm.matches(name + extra, method))
                for extra in (
                    "_inner",
                    ".llvm.12a",
                    ".llvm.92.llvm.18",
                    "::{closure#0}",
                ):
                    self.assertFalse(gm.matches(name + extra, method))
                self.assertFalse(gm.matches("foreign::" + name, method))
            self.assertFalse(gm.matches(prefix + "::<Other>", method))
        self.assertFalse(gm.matches(gm.OWNER + "new", "new"))
        self.assertFalse(
            gm.matches(f"{gm.OWNER}{gm.INSERT}::<{gm.VBOX}, {gm.CONTROL}>", gm.INSERT)
        )

    def test_closure_and_connect(self):
        for method in gm.GRID_CALLBACKS:
            prefix = gm.OWNER + method
            caller = f"<{gm.HOST} as {gm.SCREEN}::PlayerScreenHost>::connect::<"
            end = "::{closure#0}"
            for old in (False, True):
                direct = prefix + (f"::<{gm.HOST}>" if old else "") + end
                nested = caller + prefix + (f"<{gm.HOST}>" if old else "") + end + ">"
                self.assertTrue(gm.matches(direct, method, closure=True))
                self.assertTrue(gm.connect(nested, method))
                self.assertFalse(gm.matches(nested, method, closure=True))
                self.assertFalse(gm.connect(direct, method))
                self.assertFalse(
                    gm.matches(direct.replace("#0", "#1"), method, closure=True)
                )
                self.assertFalse(gm.connect(nested.replace("#0", "#1"), method))
                self.assertFalse(
                    gm.connect(nested.replace(gm.HOST, "Wrong", 1), method)
                )
                self.assertFalse(gm.connect(nested + ">", method))
            self.assertFalse(gm.connect(f"{caller}{prefix}::<{gm.HOST}>{end}>", method))
        self.assertFalse(
            gm.matches(gm.OWNER + "lock::{closure#0}", "lock", closure=True)
        )
        self.assertFalse(gm.connect(gm.OWNER + "lock::{closure#0}", "lock"))
