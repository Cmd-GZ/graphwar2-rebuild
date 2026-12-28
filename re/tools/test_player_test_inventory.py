"""Exercise the boundary between usable suites and broken inventory input."""

import json
import tempfile
import unittest
from pathlib import Path

from player_test_inventory import inventory

TARGET = "x86_64-unknown-linux-gnu"


class Inventory(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        for source in ("src/lib.rs", "re/src/lib.rs", "re/tests/rows.rs", "re/tests/host.rs"):
            path = self.root / source
            path.parent.mkdir(exist_ok=True, parents=True)
            path.touch()

    def unit(self, name, kind="test"):
        source = {"gw2_rebuild": "src/lib.rs", "gw2_re": "re/src/lib.rs"}.get(name, f"re/tests/{name}.rs")
        return dict(name=name, kind=[kind], src_path=str(self.root / source))

    def artifact(self, name, kind="test"):
        return dict(
            reason="compiler-artifact",
            target=self.unit(name, kind),
            features=["gdext-bindings", "player-build"],
            profile=dict(test=kind == "test", opt_level="3"),
            filenames=[str(self.root / TARGET / "release" / "deps" / f"lib{name}-a.rmeta")],
        )

    def report(self):
        return [
            self.artifact("gw2_rebuild", "rlib"),
            self.artifact("gw2_re", "lib"),
            self.artifact("rows"),
            dict(reason="compiler-message", target=self.unit("host"),
                 message=dict(level="error", code=dict(code="E0432"))),
            dict(reason="build-finished", success=False),
        ]

    def parse(self, rows):
        return inventory(map(json.dumps, rows), self.root, TARGET)

    def test_compile_failures_are_separate(self):
        rows = self.report()
        self.assertEqual(self.parse(rows), (["rows"], {"host": ["E0432"]}))
        note = dict(reason="compiler-message", target=self.unit("host"), message=dict(level="failure-note"))
        self.assertEqual(self.parse(rows[:-1] + [note, rows[-1]]), self.parse(rows))
        # Older player libraries exposed aliases with private imports.
        rows[-2]["message"]["code"]["code"] = "E0603"
        self.assertEqual(self.parse(rows), (["rows"], {"host": ["E0603"]}))
        rows[-2] = self.artifact("host")
        rows[-1]["success"] = True
        self.assertEqual(self.parse(rows), (["host", "rows"], {}))

    def test_incomplete_or_mixed_reports_fail(self):
        rows = self.report()
        for i in range(len(rows)):
            with self.subTest(missing=i), self.assertRaises(ValueError):
                self.parse(rows[:i] + rows[i + 1:])
        for extra in [rows[2], self.artifact("host"), self.artifact("extra")]:
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                self.parse(rows[:-1] + [extra, rows[-1]])
        with self.assertRaises(ValueError):
            self.parse(rows + rows)

    def test_wrong_player_build_or_target_fails(self):
        for index in (0, 1, 2):
            for key, value in (
                ("features", ["gdext-bindings"]),
                ("filenames", ["/wrong/target/release/deps/test.rmeta"]),
                ("filenames", [f"/other/{TARGET}/release/deps/test.rlib"]),
                ("filenames", [f"/other/{TARGET}/release/deps/lib{self.report()[index]['target']['name']}-a.rmeta"]),
                ("filenames", [str(self.root / TARGET / "release/deps/libother-a.rmeta")]),
                ("profile", {"test": index == 2, "opt_level": "0"}),
            ):
                with self.subTest(index=index, key=key, value=value), self.assertRaises(ValueError):
                    rows = self.report()
                    rows[index][key] = value
                    self.parse(rows)
        rows = self.report()
        rows[2]["target"]["src_path"] = str(self.root / "other/re/tests/rows.rs")
        with self.assertRaises(ValueError):
            self.parse(rows)

    def test_broken_toolchain_cannot_remove_a_suite(self):
        for level, code in (("error", "E0460"), ("error", "E0463"), ("error", None),
                            ("error", "E0514"), ("ice", None), ("ice", "E0432"), ("failure-note", None)):
            with self.subTest(level=level, code=code), self.assertRaises(ValueError):
                rows = self.report()
                rows[-2]["message"] = dict(level=level, code=dict(code=code))
                self.parse(rows)
        rows = self.report()
        rows[-2]["target"] = self.unit("dependency", "lib")
        with self.assertRaises(ValueError):
            self.parse(rows)


if __name__ == "__main__":
    unittest.main()
