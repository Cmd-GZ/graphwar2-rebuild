"""Controls for the Windows path probe's token adapter and Cargo paths."""
import contextlib
import hashlib
from io import StringIO
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import windows_path_probe as probe
from windows_path_probe import cargo_search_paths, exported_tokens


class CargoPaths(unittest.TestCase):
    def test_explicit_target_also_needs_host_proc_macros(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "test build"
            profile = root / "x86_64-pc-windows-gnu/release"
            build = profile / "build/windows_x86_64_gnu-1234"
            build.mkdir(parents=True)
            lib = profile / "libgw2_rebuild.rlib"
            deps = f"dependency={profile / 'deps'}"
            self.assertEqual(list(cargo_search_paths(lib)), [deps])
            host = root / "release/deps"
            host.mkdir(parents=True)
            imports = root / "cargo home/lib"
            imports.mkdir(parents=True)
            (build / "output").write_text(
                f"cargo:rustc-link-search=native={imports}\n"
                f"cargo::rustc-link-search=native={imports}\n"
                f"cargo:rustc-link-search=native={root / 'missing'}\n"
                "cargo:rustc-link-search=native=.\ncargo:rerun-if-changed=file\n",
                encoding="utf-8")
            self.assertEqual(list(cargo_search_paths(lib)), [deps, f"dependency={host}", f"native={imports}"])
            self.assertEqual(list(cargo_search_paths(root / "release/libgw2_rebuild.rlib")),
                             [f"dependency={host}"])


class EvalCursor(unittest.TestCase):
    def test_cursor_is_not_the_input_length(self):
        original, candidate = Mock(), Mock()
        candidate.eval.return_value = original.eval.return_value = (probe.bits(3.0), 2)
        probe.check_cursor(original, candidate)
        for bad, name in ((candidate, "candidate"), (original, "original")):
            with self.subTest(name=name):
                bad.eval.return_value = (probe.bits(3.0), 3)
                with self.assertRaisesRegex(RuntimeError, name):
                    probe.check_cursor(original, candidate)
                bad.eval.return_value = (probe.bits(3.0), 2)

    def test_corpus_checks_inputs_separately_from_outputs(self):
        fixture = (1, 2, hashlib.sha256(b"x\ny\n").hexdigest())
        with patch.dict(probe.INPUTS, eval=fixture), patch.object(Path, "read_text") as read:
            read.return_value = "# header\r\nx\tfirst\r\ny\tsecond\r\n"
            self.assertEqual(len(probe.fixture_lines("eval")), 3)
            for data in ("", "x\ta\n", "x\ta\nx\tb\n", "y\ta\nx\tb\n"):
                with self.subTest(data=data), self.assertRaisesRegex(ValueError, "input corpus"):
                    read.return_value = data
                    probe.fixture_lines("eval")

    def test_check_fields_reads_the_candidate_cursor(self):
        # Deliberately leave a trailing token. The consumed length is one.
        line = "x\t0:0;1:0\t0\t0\t0\t0\n"
        with TemporaryDirectory() as folder:
            root = Path(folder)
            fixtures = root / "fixtures"
            fixtures.mkdir()
            for prefix in ("", "windows_"):
                for name in ("eval", "simplify_truth", "path"):
                    (fixtures / f"{prefix}{name}.tsv").write_text(line if name == "eval" else "", encoding="utf8")
            report = root / "out.json"
            argv = ["probe", "--candidate", __file__, "--check-fields", "--report", str(report)]
            with patch.object(probe, "ROOT", root), patch.object(probe, "Oracle") as oracle, \
                    patch.object(probe.C, "CDLL") as dll, patch.object(sys, "argv", argv), \
                    patch.object(probe, "check_cursor"), \
                    patch.object(probe, "fixture_lines", side_effect=lambda n: [line.strip()] if n == "eval" else []), \
                    contextlib.redirect_stdout(StringIO()):
                oracle.return_value.eval.return_value = (0, 1)
                library = dll.return_value
                library.probe_eval.return_value = 0

                def recursive(_tokens, _length, _x, _y, _dy, cursor):
                    probe.C.cast(cursor, probe.C.POINTER(probe.C.c_size_t))[0] = end
                    return bits

                library.probe_eval_cursor.side_effect = recursive
                bits = 0
                for end, expected in ((1, 0), (0, 1), (2, 1)):
                    with self.subTest(end=end):
                        self.assertEqual(probe.main(), expected)
                        row = json.loads(report.read_text(encoding="utf8"))["cases"][0]
                        self.assertEqual((row["original_cursor"], row["candidate_cursor"]), (1, end))
                bits = 1
                with self.assertRaisesRegex(RuntimeError, "wrapper"):
                    probe.main()
                del library.probe_eval_cursor
                with self.assertRaisesRegex(AttributeError, "probe_eval_cursor"):
                    probe.main()


class TokenExport(unittest.TestCase):
    def test_only_const_has_a_payload(self):
        raw = (4, [(5, 0), (8, 4), (0, 4), (17, 0x4000000000000000)])
        self.assertEqual(exported_tokens(raw), (4, [(5, 0), (8, 0), (0, 0), (17, 0x4000000000000000)]))
        self.assertEqual(raw[1][1], (8, 4))

    def test_discriminants_length_cursor_and_payloads_are_observable(self):
        for bits in (0, 1 << 63, 0x7ff8000000000001, 0xbfe52ec076f4df9b):
            expected = exported_tokens((2, [(14, 7), (17, bits)]))
            self.assertEqual(expected, (2, [(14, 0), (17, bits)]))
            self.assertNotEqual(expected, (2, [(14, 0), (17, bits ^ 1)]))
            self.assertNotEqual(expected, (2, [(14, 0), (17, bits ^ (1 << 63))]))
            self.assertNotEqual(expected, (2, [(15, 0), (17, bits)]))
            self.assertNotEqual(expected, (2, [(14, 7), (17, bits)]))
            self.assertNotEqual(expected, (1, expected[1]))
            self.assertNotEqual(expected, (2, expected[1][1:]))

    def test_invalid_tag_is_rejected(self):
        with self.assertRaises(ValueError):
            exported_tokens((1, [(20, 123)]))


if __name__ == '__main__':
    unittest.main()
