"""Run original startup on synthetic cases and challenge two field boundaries."""
import unittest

from crash_startup_oracle import BROKER, DI, OUT, V4, Startup, rows
from linux_oracle import jsonl


class Swapped(Startup):
    def before_sender(self, u, pc):
        self.wr(u.reg_read(DI), self.rd(self.root + 0x15e0, 32))
        super().before_sender(u, pc)


class Truncated(Startup):
    def worker_entry(self, u, pc):
        self.wq(u.reg_read(DI) + 16, 3)
        super().worker_entry(u, pc)


class StartupTests(unittest.TestCase):
    def test_original_startup(self):
        actual = list(rows())
        self.assertEqual(len(actual), 19)
        self.assertEqual(len({row["case"] for row in actual}), 19)
        jsonl(OUT, actual, write=False)

    def test_swapped_address(self):
        with self.assertRaisesRegex(AssertionError, "^ready address$"):
            Swapped("negative", args=[BROKER, V4]).run()

    def test_truncated_text(self):
        with self.assertRaisesRegex(AssertionError, "^worker argument$"):
            Truncated("negative", args=[BROKER, V4]).run()


if __name__ == "__main__":
    unittest.main()
