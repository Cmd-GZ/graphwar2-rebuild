"""Unit and negative-tamper tests for G01 3,385 L5-region family audit (-O safe)."""

from __future__ import annotations

from pathlib import Path
import sys
import unittest

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import g01_region_family_audit as audit


class G01RegionFamilyAuditTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ref_dir = audit.resolve_originals(None)
        cls.result = audit.scan_binary(cls.ref_dir)
        cls.rendered = audit.render_registry(cls.result["family_rows"])

    def test_positive_audit_and_registry_match(self) -> None:
        audit.verify_audit(self.result)
        self.assertTrue(audit.REGISTRY_PATH.is_file())
        audit.verify_registry_bytes(
            self.rendered, audit.REGISTRY_PATH.read_text(encoding="utf-8")
        )
        rows = self.result["family_rows"]
        self.assertEqual(len(rows), 10)
        self.assertEqual(sum(int(r["total_screened"]) for r in rows), 3385)
        self.assertEqual(sum(int(r["risk_medium"]) for r in rows), 1188)
        self.assertEqual(sum(int(r["risk_low"]) for r in rows), 2197)
        self.assertEqual(sum(int(r["unexplained_exceptions"]) for r in rows), 0)
        self.assertEqual(self.result["out_to_game"], [])
        self.assertEqual(self.result["out_to_low"], [])
        self.assertEqual(self.result["shared_writes"], [])
        self.assertEqual(self.result["unbounded_game_strings"], [])
        self.assertEqual(len(self.result["in_from_impl"]), 77)

    def test_all_eight_negative_controls_rejected(self) -> None:
        count = audit.run_negative_controls(self.result, self.rendered)
        self.assertEqual(count, 8)

    def test_extra_tamper_mutations(self) -> None:
        # Dropping a family row must fail.
        dropped = dict(self.result, family_rows=self.result["family_rows"][:-1])
        with self.assertRaisesRegex(ValueError, "10 families"):
            audit.verify_audit(dropped)

        # Adding an unexpected implemented->third-party callee must fail.
        extra_impl = dict(self.result["in_from_impl"])
        extra_impl[0x540530] = [0x3C2530]
        with self.assertRaisesRegex(ValueError, "implemented->third-party"):
            audit.verify_audit(dict(self.result, in_from_impl=extra_impl))

        # Unbounded adjacent literal (bounded=False) must fail.
        bad_adj = list(self.result["adjacent_literal_sites"])
        bad_adj[0] = (bad_adj[0][0], bad_adj[0][1], False)
        with self.assertRaisesRegex(ValueError, "adjacent literal"):
            audit.verify_audit(dict(self.result, adjacent_literal_sites=bad_adj))

        # Relocation pointing directly to an FDE interior must fail.
        with self.assertRaisesRegex(ValueError, "relocation to FDE interior"):
            audit.verify_audit(dict(self.result, interior_reloc_hits=[0x548314]))

        # Corrupting a member SHA-256 in the TSV must fail.
        first_sha = self.result["family_rows"][0]["member_sha256"]
        flipped_sha = ("0" if first_sha[0] != "0" else "1") + first_sha[1:]
        tampered = self.rendered.replace(first_sha, flipped_sha, 1)
        self.assertNotEqual(tampered, self.rendered)
        with self.assertRaisesRegex(ValueError, "does not match"):
            audit.verify_registry_bytes(self.rendered, tampered)


if __name__ == "__main__":
    unittest.main()
