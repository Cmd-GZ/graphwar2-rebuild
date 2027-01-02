"""Unit and negative-tamper tests for R04 per-key disposition audit (-O safe)."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import g01_r04_per_key_audit as audit


class G01R04PerKeyAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ref_dir = audit.resolve_originals(None)
        cls.res = audit.audit_all(cls.ref_dir)

    def test_positive_per_key_invariants(self) -> None:
        audit.verify_all(self.res)
        self.assertEqual(self.res["c23"]["slice_bytes"], b"text")
        self.assertEqual(self.res["c23"]["refs_9600a0"], {0x4DEC00, 0x5005B0})
        self.assertEqual(
            self.res["c23"]["refs_9600b0"],
            {0x4DEC00, 0x4F01C0, 0x500070, 0x5005B0},
        )
        self.assertEqual(self.res["shared"]["pin_count"], 32)
        self.assertEqual(self.res["shared"]["row_count"], 148)
        self.assertEqual(len(self.res["shared"]["vtable_checks"]), 39)
        self.assertEqual(len(self.res["file_structure"]["out_of_order"]), 12)
        kinds = [v["kind"] for v in self.res["file_structure"]["out_of_order"].values()]
        self.assertEqual(kinds.count("span-overlap-inline"), 10)
        self.assertEqual(kinds.count("true-source-order-diff"), 2)
        self.assertEqual(self.res["low_fde"]["count"], 682)
        self.assertEqual(self.res["low_fde"]["out_to_low"], [])
        self.assertEqual(self.res["low_fde"]["in_from_impl"], [])
        self.assertEqual(self.res["low_fde"]["data_writes"], [])

    def test_all_eight_negative_controls_rejected(self) -> None:
        count = audit.run_negative_controls(self.res)
        self.assertEqual(count, 8)

    def test_extra_negative_controls(self) -> None:
        # Missing positive GOT control must fail.
        with self.assertRaisesRegex(ValueError, "GOT control"):
            audit.verify_all(dict(self.res, got_control_ok=False))

        # Implemented caller into a low-FDE interval must fail.
        bad_lf = dict(self.res["low_fde"], in_from_impl=[(0x3C2530, 0x3C2540, "call", 0x5A4D20)])
        with self.assertRaisesRegex(ValueError, "implemented caller"):
            audit.verify_all(dict(self.res, low_fde=bad_lf))

        # Removing C-23 conflict marker on 0x5005b0 must fail.
        bad_sh = dict(self.res["shared"], c23_conflicts=[(0x4DEC00, "registration", "C-23")])
        with self.assertRaisesRegex(ValueError, "C-23 conflict"):
            audit.verify_all(dict(self.res, shared=bad_sh))

        # Dropping 0x4dec00 from graphwar_lan_vbox.rs:59 G4 group must fail.
        bad_fs = dict(self.res["file_structure"], lan_g4_59_addrs={0x4F01C0, 0x500070, 0x5005B0})
        with self.assertRaisesRegex(ValueError, "G4 set"):
            audit.verify_all(dict(self.res, file_structure=bad_fs))

        # Corrupting the 28-byte borrow-error control at 0x8cb1d0 must fail.
        bad_lf2 = dict(self.res["low_fde"], bounded_borrow_err_8cb1d0=False)
        with self.assertRaisesRegex(ValueError, "0x8cb1d0"):
            audit.verify_all(dict(self.res, low_fde=bad_lf2))


if __name__ == "__main__":
    unittest.main()
