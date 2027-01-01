"""Whole-section references must keep working past the thousandth entry."""

from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import docsec


class SectionNumbers(unittest.TestCase):
    def test_four_digits(self):
        with TemporaryDirectory() as tmp:
            file = Path(tmp) / "notes.md"
            file.write_text(
                "## 999. Source\n§1000 §1001 §1002.1 §1003\n\n"
                "## 1000. Target\n§999 §1001\n",
                encoding="utf-8",
            )
            out = StringIO()
            with redirect_stdout(out):
                self.assertEqual(docsec.report(file), 0)
            text = out.getvalue()
            self.assertIn("§1001(2处)", text)
            self.assertIn("§1003(1处)", text)
            for n in (100, 999, 1000, 1002):
                self.assertNotIn(f"§{n}(", text)
