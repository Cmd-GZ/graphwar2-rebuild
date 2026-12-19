"""Regression tests for the size-limited, lossless annotation archive."""
from pathlib import Path
import re
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import extract_annotations as archive


class AnnotationPages(unittest.TestCase):
    def test_small_module_keeps_exact_bytes_and_url(self):
        text = "# Example\n\n```rust\n// Δ\n```\n"
        self.assertEqual(archive.module_pages("a.md", text, len(text.encode())), {"a.md": text})
        with self.assertRaisesRegex(ValueError, "comment block"):
            archive.module_pages("a.md", text, len(text.encode()) - 1)

    def test_multibyte_pages_preserve_all_comment_blocks_including_duplicates(self):
        parts = [f"### `L{n}`\n\n```rust\n// 重复\n// 重复\n```\n" for n in range(15)]
        text = "# Probe\n\n" + "\n".join(parts)
        pages = archive.module_pages("a.md", text, 168)
        self.assertGreater(len(pages), 2)
        self.assertEqual(next(iter(pages)), "a.md")
        blocks = []
        for name, page in pages.items():
            self.assertLessEqual(len(page.encode()), 168, name)
            self.assertEqual(page.count("```") % 2, 0)
            blocks.extend(re.findall(r"### .*?\n```\n", page, re.S))
            for link in re.findall(r"\]\((.*?)\)", page):
                self.assertIn(link, pages)
        self.assertEqual(blocks, parts)


if __name__ == "__main__":
    unittest.main()
