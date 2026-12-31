"""Boundary cases for owner_table_history that need no local game installation."""

from csv import DictReader
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import owner_table_history as o


class OwnerTable(unittest.TestCase):
    rows = {3: (o.UNIT, 0), 9: (8, 0), 63: (0, o.LAST)}

    def project(
        self,
        key,
        rows=None,
        busy=0,
        inject=False,
        wrong=False,
        reserve=False,
        **options,
    ):
        return o.expected(
            self.rows if rows is None else rows,
            key,
            busy,
            inject,
            wrong,
            reserve,
            **options,
        )

    def test_source_slices(self):
        with o.TABLE.open(encoding="ascii") as f:
            rows = list(DictReader(f, delimiter="\t"))
        self.assertEqual(len(rows), 41)
        self.assertEqual(len({(r["build"], r["arch"]) for r in rows}), 41)
        self.assertEqual(
            {r["build"] for r in rows if r["collector"] == "getter"}, {"w60"}
        )
        self.assertEqual(sum(r["form"] == "closure" for r in rows), 5)
        self.assertEqual(len({r["logical_sha256"] for r in rows}), 1)
        self.assertEqual(len({r["trace_sha256"] for r in rows}), 2)
        self.assertEqual(
            {
                (r["returns"], r["stops"], r["player_info"], r["disconnect"])
                for r in rows
            },
            {("52", "38", "128", "10")},
        )
        self.assertEqual(len(list(o.cases())), 45)

    def test_failed_send_does_not_read_the_row(self):
        for busy in [1, o.MASK]:
            self.assertEqual(
                self.project(None, busy=busy),
                ("send", (("get", "check", "fail"), (), (), ())),
            )
            self.assertEqual(
                self.project(None, rows={}, busy=busy), (None, ((), (), (), ()))
            )

    def test_reborrow_can_stop_at_second_row(self):
        for closure in [False, True]:
            reason, (trace, events, *_) = self.project(
                None, inject=True, closure=closure
            )
            self.assertEqual((reason, events), ("send", ((13, o.UNIT, 0),)))
            self.assertEqual(
                trace[0:7], ("get", "check", "+", "row", "emit", "length", "-")
            )
            self.assertEqual(
                trace[7:], ("get", "check", "fail") if closure else ("check", "fail")
            )

    def test_only_last_removal_borrows(self):
        reason, (trace, events, other, erased) = self.project(o.UNIT, busy=1)
        self.assertEqual((reason, events, other, erased), (None, (), (8,), (3,)))
        self.assertEqual(trace[-4:], ("collect", "alloc", "vector", "free"))
        reason, (trace, events, other, erased) = self.project(0, busy=1)
        self.assertEqual((reason, events, other, erased), ("remove", (), (), (63,)))
        self.assertEqual(trace[-5:], ("collect", "vector", "get", "check", "fail"))
        self.assertEqual(self.project(0)[1][1], ((6, o.LAST),))

    def test_wrong_tag_and_missing_key(self):
        self.assertEqual(
            self.project(0, wrong=True), ("bad", (("tag", "fail"), (), (), ()))
        )
        self.assertEqual(self.project(55), (None, (("tag", "id", "hash"), (), (), ())))

    def test_three_counterexamples_can_keep_the_same_packets(self):
        for mode, key, options in [
            ("short", 0, {"reserve": True}),
            ("key", 8, {}),
            ("value", None, {}),
        ]:
            _, old = self.project(key, **options)
            _, new = self.project(key, mode=mode, **options)
            self.assertEqual(old[1:], new[1:])
            self.assertNotEqual(old[0], new[0])
        self.assertEqual(self.project(0, reserve=True)[1][0][-2:], ("-", "free"))
        self.assertEqual(
            self.project(0, reserve=True, mode="short")[1][0][6:8],
            ("vector", "reserve"),
        )

    def test_growing_vector_is_not_a_count_only_query(self):
        rows = {k: (k, 0) for k in range(50)}
        tr, ev, vec, removed = self.project(30, rows)[1]
        self.assertEqual(tr.count("grow"), 4)
        self.assertEqual(vec, tuple(k for k in rows if k != 30))
        self.assertEqual((ev, removed), ((), (30,)))


if __name__ == "__main__":
    unittest.main()
