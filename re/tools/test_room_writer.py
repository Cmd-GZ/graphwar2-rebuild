"""Check the frozen publisher projections and controls without game binaries."""

import csv
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import room_writer_arm as arm
import room_writer_sites as sites


class Publisher(unittest.TestCase):
    def test_labels_and_projections(self):
        with arm.TABLE.open(encoding="ascii") as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        self.assertEqual(len(rows), 92)
        self.assertEqual(sum(int(row["json_bytes"]) for row in rows), 4976)
        pairs = {}
        failures = {}
        for row, (case, dirty, trial) in zip(rows, arm.trials(), strict=True):
            self.assertEqual(
                (row["case"], row["dirty"], row["trial"]), (case[0], str(dirty), trial)
            )
            self.assertRegex(row["projection_sha256"], r"^[a-f0-9]{64}$")
            if trial in ("ok", "shared"):
                self.assertEqual((row["file"], row["location"]), ("-", "-"))
                self.assertRegex(row["json_sha256"], r"^[a-f0-9]{64}$")
                pair = row["projection_sha256"], row["json_sha256"]
                self.assertEqual(pairs.setdefault(case[0], pair), pair)
            else:
                self.assertEqual((row["json_bytes"], row["json_sha256"]), ("0", "-"))
                self.assertEqual(
                    row["file"],
                    "src/graphwar_"
                    + ("turn_manager" if trial == "turn" else "game_server")
                    + ".rs",
                )
                label = "F" if trial == "FI" else trial.replace("sat-", "busy-")
                self.assertEqual(
                    failures.setdefault(label, row["location"]), row["location"]
                )
        self.assertEqual(len(set(pairs.values())), 5)
        self.assertEqual(failures, arm.ORIG_LOCS)

    def test_listener_column_remains_visible(self):
        base = sites.TARGET
        self.assertEqual(sites.compare(base), 19)
        self.assertEqual(sites.compare([(r - 21, c) for r, c in base], early=True), 19)
        observed = list(base)
        observed[8] = (272, 113)
        self.assertEqual(sites.compare(observed, generic=True), 18)
        with self.assertRaisesRegex(ValueError, "writer locations"):
            sites.compare(observed)
        observed[7] = (272, 54)
        with self.assertRaisesRegex(ValueError, "writer locations"):
            sites.compare(observed, generic=True)
        with self.assertRaises(ValueError):
            sites.compare(base[:-1])

    def test_keep_physical_differences(self):
        candidate = [(0, (49, 50, 48), (65, 0, 8, 16, 56))] * 20
        original = [(0, (49, 50, 48), (56, 0, 8, 16, 65))] * 20
        arm.check_profile("a60", original, 0)
        arm.check_profile("candidate", candidate, 86)
        for values, n in (
            (candidate, 0),
            (original, 86),
            (candidate[:-1], 86),
            ([(0, (48, 49, 50), (65, 0, 8, 16, 56))] * 20, 86),
        ):
            with self.assertRaises(ValueError):
                arm.check_profile("candidate", values, n)
        self.assertFalse(arm.redundant(("borrowG", "-", "0,1,0,0,0,0", "", "", 0)))
        self.assertTrue(arm.redundant(("borrowG", "-", "0,0,0,0,0,0", "", "", 0)))
        self.assertFalse(arm.redundant(("borrowT", "-", "0,0,0,0,0,0", "", "", 0)))

    def test_windows_body_families(self):
        with arm.TABLE.with_name("room_writer_win.tsv").open(encoding="ascii") as f:
            rows = list(csv.DictReader(f, delimiter="\t"))
        self.assertEqual(
            [(r["tag"], int(r["size"])) for r in rows],
            list(
                zip(
                    "w45 w47 w48 w50 w53a w53b w54 w56 w57 w60".split(),
                    [1965] * 4 + [2199, 2171, 2171, 2183, 2199, 2199],
                    strict=True,
                )
            ),
        )
        self.assertEqual(
            [r["tag"] for r in rows if r["same_store"] != "-"], ["w53b", "w54"]
        )
        families = {}
        for r in rows:
            self.assertEqual(
                families.setdefault(r["size"], r["normalized"]), r["normalized"]
            )
            self.assertEqual(int(r["holes"]), 85)
            self.assertRegex(r["stops_sha256"], r"^[0-9a-f]{64}$")
            self.assertEqual(len(set(r["lookup_targets"].split(","))), 5)
            self.assertEqual(len(set(r["drops"].split(","))), 5)
        self.assertEqual(len(set(families.values())), 4)

    def test_last_notification(self):
        with arm.TABLE.with_name("server_final_publication.jsonl").open(
            encoding="ascii"
        ) as f:
            rows = [json.loads(line) for line in f]
        self.assertEqual(
            [(r["seed"], r["remaining"]) for r in rows],
            [(s, n) for s in (73, 74) for n in (2, 1, 0)],
        )
        for row in rows:
            first, *events = row["callbacks"]
            self.assertEqual(first, ["publish", None, 1])
            self.assertEqual(len(events), 2 + 2 * row["remaining"])
            order = (
                ["remove", "publish"] if row["seed"] == 73 else ["publish", "remove"]
            )
            for i in range(0, len(events), 2):
                (a, who, x), (b, again, y) = events[i : i + 2]
                self.assertEqual([a, b], order)
                self.assertEqual(who, again)
                self.assertEqual(who == row["player"], i == 0)
                self.assertEqual((x, y), (int(i == 0), int(i == 0 and b == "remove")))
            self.assertEqual(
                row["advertised"],
                next(v for name, _, v in reversed(events) if name == "publish"),
            )


if __name__ == "__main__":
    unittest.main()
