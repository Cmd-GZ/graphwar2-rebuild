"""Negative controls for the sparse cross-CPU comparison. No private DLL needed."""
from collections import Counter
import unittest

import compare_windows_math as logs


def sample(high):
    source = logs.archive()
    initial = "037f"
    result = [
        f"IMAGE variant=slice original_sha256={logs.ORIGINAL_SHA256} fixture_sha256={logs.FIXTURE_HASH}",
        f"CONTROL variant=slice incoming={initial} after_load={initial}",
    ]
    for word in logs.WORDS:
        affected = {}
        mid = 0x3ffbd988ac7125d69bff + high
        saved = source[17729][2]
        actual = f"{int(saved, 16) + high:016x}"
        result.append(f"LOG80 cw={word} ext={mid:020x} delta={high-1} f64={actual} archive={saved}")
        if high:
            affected[17729] = actual
        # Equal per-op counts can still hide a different value on the same row.
        affected[27992] = f"{int(source[27992][2], 16) + 1 + high:016x}"
        for i, v in affected.items():
            op, x, raw, y = source[i]
            result.append(f"DETAIL variant=slice cw={word} op={op} line={i} x={x} y={y} "
                          f"original={v} candidate={v} archive={raw}")
        totals = Counter(row[0] for row in source.values())
        counts = Counter(source[i][0] for i in affected)
        totals["ALL"] = len(source)
        counts["ALL"] = len(affected)
        for op, n in totals.items():
            result.append(f"SUMMARY variant=slice cw={word} op={op} n={n} candidate_diff=0 "
                          f"both_finite_diff=0 original_vs_archive={counts[op]}")
    result.append("DONE variant=slice restored=037f candidate_diff=0 pass=true")
    return source, result


class Compare(unittest.TestCase):
    def test_same_counts(self):
        data, left = sample(1)
        _, right = sample(0)
        a, _ = logs.parse(left, data)
        b, _ = logs.parse(right, data)
        self.assertEqual([(word, i) for word, i, *_ in logs.differences(a, b, data)],
                         [(cw, i) for cw in logs.WORDS for i in (17729, 27992)])

    def test_incomplete_duplicate_bad_control_and_wrong_sign(self):
        data, rows = sample(1)
        i = next(i for i, line in enumerate(rows) if line.startswith("DETAIL"))
        for case in [rows[:-1], rows[:i] + rows[i+1:], rows[:i] + rows[i-1:],
                     rows[:i] + rows[i:i+1] + rows[i:],
                     [s.replace("delta=0", "delta=-1") for s in rows],
                     [s.replace("x=3ff1", "x=bff1") for s in rows],
                     [s.replace("restored=037f", "restored=027f") for s in rows]]:
            with self.assertRaises(ValueError):
                logs.parse(case, data)
