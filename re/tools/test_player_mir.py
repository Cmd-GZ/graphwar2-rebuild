#!/usr/bin/env python3
"""Regressions for the scope of player MIR location translation."""

from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import player_mir as mir  # noqa: E402


def dump(start):
    return (
        f"fn state::<impl at src/lib.rs:{start}:1: {start}:10>::request_add_soldier() {{\n"
        f"    let _1: {{closure@src/lib.rs:{start + 1}:2: {start + 3}:3}};\n"
        "    return;\n}\n"
        "fn client::request_change_team() {\n    return;\n}\n"
    )


class PlayerMirTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        roots = [Path(temp.name) / k for k in ("a", "b")]
        self.a, self.b = [(r, r / "out.mir") for r in roots]
        for (root, file), extra in [(self.a, 1), (self.b, 0)]:
            (root / "src").mkdir(parents=True)
            (root / "src/lib.rs").write_text(
                "// research\n" * extra + "impl Game {\n  || {\n    go();\n  }\n}\n"
            )
            file.write_text(dump(1 + extra))

    def test_same_block(self):
        self.assertEqual(
            dict(mir.compare(self.a, self.b)),
            dict(lines=7, functions=2, impl=1, closure=1, changed_lines=2, files=1),
        )

    def test_span_crosses_change(self):
        p = self.b[0] / "src/lib.rs"
        p.write_text(p.read_text().replace("go();", "skip();"))
        with self.assertRaisesRegex(ValueError, "shared source block"):
            mir.compare(self.a, self.b)

    def test_body_column_path_and_length(self):
        for bad in (
            dump(1).replace("return;", "resume;"),
            dump(1).replace(":10>", ":11>"),
            dump(1).replace("src/lib.rs", "src/absent.rs"),
            dump(1).split("fn client")[0],
            dump(1) + "unexpected\n",
        ):
            with self.subTest(delta=bad), self.assertRaises((ValueError, OSError)):
                self.b[1].write_text(bad)
                mir.compare(self.a, self.b)

    def test_literal_location_is_data(self):
        for (_, file), line in [(self.a, 2), (self.b, 1)]:
            file.write_text(
                dump(line)
                + f'const X: &str = "example \\"<impl at src/lib.rs:{line}:1: {line}:10>";\n'
            )
        with self.assertRaisesRegex(ValueError, "outside mapped spans"):
            mir.compare(self.a, self.b)

    def test_requires_player_inputs(self):
        with self.assertRaisesRegex(ValueError, "separately produced"):
            mir.compare(self.a, self.a)
        for file in (self.a[1], self.b[1]):
            file.write_text("fn main() {}\n")
        with self.assertRaisesRegex(ValueError, "missing player request"):
            mir.compare(self.a, self.b)
        (self.a[0] / "src/lib.rs").unlink()
        with self.assertRaisesRegex(ValueError, "source tree"):
            mir.compare(self.a, self.b)

    def test_check_command(self):
        args = ["--check", "--before", *self.a, "--after", *self.b]
        for argv, status in [
            (args, 0),
            (args[1:], 2),
            (args[:-1], 2),
            (args + ["--unused"], 2),
        ]:
            with self.subTest(flags=argv):
                result = subprocess.run(
                    [sys.executable, "-BO", mir.__file__, *argv],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(result.returncode, status, result.stderr)


if __name__ == "__main__":
    unittest.main()
