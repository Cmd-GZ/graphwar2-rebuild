"""Check that room and table comparisons distinguish the seeded order cases."""

from csv import DictReader
from pathlib import Path
from unittest import TestCase
from copy import deepcopy
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from soldier_order_history import check_pair, OUTPUT, STATIC, owner_rows, COUNTS
from soldier_order_room import normalized, OUT


class RemovalOrder(TestCase):
    def rows(self):
        with OUTPUT.open(encoding="ascii") as f:
            return list(DictReader(f, delimiter="\t"))

    def test_real_order_and_multiplicity(self):
        rows = self.rows()
        self.assertEqual(len(rows), 164)
        keys = set()
        for r in rows:
            seed = int(r["seed_0"])
            keys.add((r["build"], r["arch"], seed))
            self.assertEqual(r["seed_1"], "22")
            self.assertEqual(int(r["count"]), COUNTS[seed])
            matched = list(map(int, r["vector"].split(",")))
            self.assertEqual(
                sorted(matched),
                [k for k, v in owner_rows(COUNTS[seed]).items() if v == 99],
            )
            self.assertEqual(int(r["removed"]), matched[-1])
            slots = list(map(int, r["match_buckets"].split(",")))
            self.assertEqual(slots, sorted(slots))
            self.assertEqual(slots[matched.index(max(matched))], int(r["last_bucket"]))
        self.assertEqual(len(keys), 164)

    def test_prefix_or_choice_tamper(self):
        groups = {}
        for row in self.rows():
            groups.setdefault(row["arch"], {})[int(row["seed_0"])] = (
                row["prefix_sha256"],
                row["final_sha256"],
                int(row["removed"]),
            )
        check_pair(groups)
        for seed in STATIC:
            for column in range(3):
                bad = deepcopy(groups)
                entry = list(bad["arm64"][seed])
                other = groups["x86_64"][seed][column]
                entry[column] = other if entry[column] != other else "changed"
                bad["arm64"][seed] = entry
                with self.assertRaises(ValueError):
                    check_pair(bad)

    def test_normalization_keeps_packet_fields_and_effect_order(self):
        rows = [r.split("\t") for r in OUT.read_text(encoding="ascii").splitlines()[1:]]
        self.assertEqual(len(rows), 6)
        row = rows[1]
        ref = normalized(row)
        alternate = row.copy()
        alternate[11] = alternate[11].rsplit(" ", 1)[0]
        self.assertEqual(normalized(alternate), ref)
        for k in (5, 6, 8, 9, 10, 11, 12, 13):
            changed = row.copy()
            changed[k] = (
                changed[k].replace("host/collect", "host/last")
                if k == 11
                else changed[k] + "9"
            )
            self.assertNotEqual(normalized(changed), ref, k)

    def test_room_last_vector_and_surviving_rows(self):
        import json

        with OUT.open(encoding="ascii") as f:
            rows = list(DictReader(f, delimiter="\t"))
        self.assertEqual([int(r["requests"]) for r in rows], [72] * 3 + [48] * 3)
        for r in rows:
            before = json.loads(r["before"])
            self.assertEqual(json.loads(r["after"]), before[:-1])
            self.assertEqual(json.loads(r["collected"]), [k for _, k in before])
            self.assertEqual(
                json.loads(r["packet"]), {"EntityRemoved": {"entity_id": before[-1][1]}}
            )
