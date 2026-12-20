"""The CLI probe must identify a single mapped build even on Btrfs subvolumes."""
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import broker_cli_probe as probe


class LoadedLibrary(unittest.TestCase):
    def test_verify_single_executable_mapping_including_spaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            library = Path(tmp).resolve() / "with spaces" / "libgw2_rebuild.so"
            library.parent.mkdir()
            library.write_bytes(b"player")
            sha = hashlib.sha256(b"player").hexdigest()
            inode = library.stat().st_ino
            row = f"1000-2000 r-xp 00000000 00:24 {inode} {library}\n"
            other = row.replace("libgw2_rebuild.so", "libgraphwarrust.so")
            with patch.object(Path, "read_text", return_value=row + row):
                probe.verify_mapped_library(19, library, sha)
                with self.assertRaisesRegex(ValueError, "unexpected game library"):
                    probe.verify_mapped_library(19, library, "0" * 64)
            cases = [
                "", row + other, other, row.replace("r-xp", "r--p"),
                row.replace(f" {inode} ", f" {inode + 1} "), row.strip() + " (deleted)\n",
            ]
            for value in cases:
                with self.subTest(maps=value), patch.object(Path, "read_text", return_value=value):
                    with self.assertRaisesRegex(ValueError, "game library"):
                        probe.verify_mapped_library(19, library, sha)


if __name__ == "__main__":
    unittest.main()
