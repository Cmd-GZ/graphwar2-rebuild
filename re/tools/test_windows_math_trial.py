"""Synthetic Cargo and rustc dependency rules. These tests do not run Windows."""

from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import windows_math_trial as trial


def escape(path):
    return str(path).replace(" ", r"\ ")


class WindowsTrialTests(unittest.TestCase):
    def tree(self, mode):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = base / "clean player"
        self.mode, self.stamp = mode, base / "build.stamp"
        self.work = self.root / ".gw2-build"
        self.release = self.work / "target" / trial.GNU / "release"
        self.library = self.release / trial.DLL
        self.deps = self.release / "deps" / trial.DLL
        self.client = self.work / "client" / trial.DLL
        self.cargo, self.rustc = (
            path.with_suffix(".d") for path in (self.library, self.deps)
        )
        modules = sorted(
            p.name for p in (Path(__file__).resolve().parents[2] / "src").glob("*.rs")
        )
        sources = ["src/" + name for name in modules]
        support = sorted(trial.pc.REQUIRED_COMPAT_WINDOWS)
        for name in sources + support + ["Cargo.toml", "Cargo.lock"]:
            path = self.root / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(
                trial.EDITS[name][int(mode == "f64")] if name in trial.EDITS else b""
            )
        self.module = self.root / "compat/math/mod.rs"
        self.current_module = (Path(__file__).resolve().parents[2] / "compat/math/mod.rs").read_bytes()
        self.module.write_bytes(self.current_module.replace(b"pow as powf", b"pow"))
        sources.remove(trial.pc.VIDEO_WRITER)
        self.names = sources + (
            support if mode == "adapter" else ["compat/runtime/bot_workers.rs"]
        )

    def check(self, phase="both", mode=None):
        out = StringIO()
        with redirect_stdout(out):
            trial.check(self.root, mode or self.mode, self.stamp, phase)
        return out.getvalue()

    def artifacts(self):
        for path in (self.library, self.deps, self.client):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"synthetic data")
        inputs = " ".join(escape(self.root / name) for name in self.names)
        self.cargo.write_text(f"{escape(self.library)}: {inputs}\n", encoding="utf-8")
        self.rustc.write_text(
            f"{escape(self.deps)}: {' '.join(self.names)}\n\nsrc/lib.rs:\n",
            encoding="utf-8",
        )

    def test_preserve_two_profiles(self):
        for mode, counts in (("adapter", "(82, 3, 0)"), ("f64", "(82, 1, 0)")):
            with self.subTest(mode=mode):
                self.tree(mode)
                with self.assertRaisesRegex(ValueError, "unexpected .* source"):
                    self.check("before", "f64" if mode == "adapter" else "adapter")
                self.check("before")
                self.artifacts()
                self.assertIn(counts, self.check())
                self.assertIn(counts, self.check("cargo"))
                with self.assertRaisesRegex(ValueError, "prior target"):
                    self.check("before")
                self.rustc.write_text("unrelated.dll: src/lib.rs\n", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "rustc DLL rule"):
                    self.check()

    def test_missing_source_or_changed_deployment(self):
        self.tree("adapter")
        self.check("before")
        self.artifacts()
        original = self.cargo.read_bytes()
        self.cargo.write_bytes(
            original.replace(escape(self.root / "compat/math/mod.rs").encode(), b"")
        )
        with self.assertRaisesRegex(ValueError, "missing player-build"):
            self.check()
        self.cargo.write_bytes(original)
        self.client.write_bytes(b"old")
        with self.assertRaisesRegex(ValueError, "deployment mismatch"):
            self.check()

    def test_stale_or_cross_profile_inputs(self):
        self.tree("f64")
        self.check("before")
        self.artifacts()
        self.names.append("compat/math/windows_math.rs")
        with self.rustc.open("w", encoding="utf-8") as stream:
            stream.write(f"{escape(self.deps)}: {' '.join(self.names)}\n")
        with self.assertRaisesRegex(ValueError, "rustc/Cargo input mismatch"):
            self.check()
        self.artifacts()
        with self.assertRaisesRegex(ValueError, "unexpected f64 inputs"):
            self.check()
        self.names.pop()
        self.artifacts()
        os.utime(self.cargo, (1, 1))
        with self.assertRaisesRegex(ValueError, "stale"):
            self.check()

    def test_reject_source_drift_and_research_tree(self):
        self.tree("adapter")
        self.check("before")
        self.artifacts()
        (self.root / "Cargo.lock").write_bytes(b"changed")
        with self.assertRaisesRegex(ValueError, "source, directory or profile changed"):
            self.check()
        (self.root / "re").mkdir()
        with self.assertRaisesRegex(ValueError, "not clean"):
            self.check()

    def test_no_new_module_for_old_call(self):
        self.tree("adapter")
        self.module.write_bytes(self.current_module)
        with self.assertRaisesRegex(ValueError, "unexpected adapter export"):
            self.check("before")

    def test_conditional_adapter_and_old_layout(self):
        self.tree("adapter")
        lib, math = "src/lib.rs", "src/math_function.rs"
        self.assertIs(trial.math_edits(trial.EDITS[lib][0]), trial.EDITS)
        edits = trial.math_edits(trial.GUARDED)
        for name, (old, new) in edits.items():
            data = b"start" + old + b"end"
            (self.root / name).write_bytes(data)
            self.assertEqual(trial.variant(name, data, edits), b"start" + new + b"end")
            for duplicate in (*trial.EDITS[name], old):
                with self.assertRaisesRegex(ValueError, "unexpected math binding"):
                    trial.variant(name, data + duplicate, edits)
        self.assertEqual(edits[math][0], edits[math][1])
        with self.assertRaisesRegex(ValueError, "unexpected f64 source"):
            self.check("before", "f64")
        with self.assertRaisesRegex(ValueError, "unexpected adapter export"):
            self.check("before")
        self.module.write_bytes(self.current_module)
        self.check("before")
        self.artifacts()
        self.assertIn("(82, 3, 0)", self.check())

    def test_only_edit_known_math_bindings(self):
        for name, (old, new) in trial.EDITS.items():
            self.assertEqual(
                trial.variant(name, b"start" + old + b"end"), b"start" + new + b"end"
            )
            for bad in (old + old, new, old + new):
                with self.assertRaisesRegex(ValueError, "unexpected math binding"):
                    trial.variant(name, bad)
        self.assertEqual(trial.variant("src/other.rs", old), old)


if __name__ == "__main__":
    unittest.main()
