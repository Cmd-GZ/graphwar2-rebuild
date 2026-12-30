"""Synthetic regressions for the indirect call graph. No game images required."""

import collections
from contextlib import redirect_stdout
import importlib.util
from io import StringIO
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import callgraph_indirect as graph
import fingerprint_audit as audit


@unittest.skipUnless(
    importlib.util.find_spec("capstone"), "Capstone is required for x86 decoding"
)
class ShardTests(unittest.TestCase):
    def scan(self, code, offsets):
        base = 0x100
        starts = [base + o for o in offsets]
        end = base + len(code)
        universe = {a: {"end": b} for a, b in zip(starts, starts[1:] + [end])}
        obj = SimpleNamespace(read=lambda a, n: code[a - base : a - base + n])
        ctx = dict(obj=obj, U=universe, rel={}, starts=starts, tex_end=end)
        with patch.dict(graph._CTX, linux=ctx):
            one = graph._scan_x86_shard(("linux", base, end))
            parts = graph._shard_specs("linux", len(starts))
            many = [graph._scan_x86_shard(p) for p in parts]
        self.assertEqual(
            one["kind"], sum((p["kind"] for p in many), collections.Counter())
        )
        for key in ("sites", "stores", "naa"):
            self.assertEqual(one[key], [v for p in many for v in p[key]])
        return parts, one["sites"]

    def test_nominal_start_inside_lea_cannot_hide_following_call(self):
        # Decoding at +3 would read 04 ff (add al, 255) instead of the call.
        code = bytes.fromhex("48 8d 40 04 ff 15 00 00 00 00 c3")
        parts, sites = self.scan(code, [0, 2, 3])
        self.assertEqual(parts, [("linux", 0x100, 0x104), ("linux", 0x104, 0x10B)])
        self.assertEqual(sites, [(0x103, 0x104, "p_rip", "slot", 0x10A)])

    def test_invalid_byte_and_cross_batch_instruction(self):
        # Force a decoder refill and keep the one-byte skip after a failed decode.
        prefix = b"\x90" * 4096 + b"\x06"
        code = prefix + bytes.fromhex("ff 15 00 00 00 00 c3")
        start = len(prefix)
        parts, sites = self.scan(code, [0, 4096, start + 1, start + 6])
        self.assertEqual(len(parts), 3)
        self.assertEqual(sites, [(0x1100, 0x1101, "p_rip", "slot", 0x1107)])


class CacheTests(unittest.TestCase):
    def test_hole_features_must_match_both_ends_of_every_function(self):
        fp = SimpleNamespace(feats={1: {}}, universe={1: {"end": 10}})
        state = dict(tag="win", nfunc=1, feats={1: {}}, ends={1: 10})
        for change in (
            dict(tag="win_old"),
            dict(ends={1: 9}),
            dict(ends={}),
            dict(feats={1: {}, 2: {}}),
            dict(feats={2: {}}),
        ):
            with (
                self.subTest(change=change),
                patch.object(audit, "scan_one", return_value=state | change),
            ):
                with (
                    patch("sys.stderr", new=StringIO()),
                    self.assertRaises(SystemExit) as error,
                ):
                    audit.inject({"win": fp}, ["win"])
                self.assertEqual(error.exception.code, 2)


class FeatureTests(unittest.TestCase):
    def test_count_similarity_uses_counts_not_cross_image_addresses(self):
        def fixture(target, count):
            fields = {"size": 16}
            for side in ("caller", "callee"):
                for suffix in ("", "_a"):
                    fields[side + "s" + suffix] = (target,) * count
                    fields[side + "_sizes" + suffix] = (16,) * count
                    fields[side + "_bsig" + suffix] = (str(target),) * count
                fields["n" + side + "_a"] = count
            return fields

        for n in (0, 1):
            src = SimpleNamespace(feats={1: fixture(0x181000000, n)}, universe={1})
            dst = SimpleNamespace(feats={2: fixture(0x1234, n)})
            pair = SimpleNamespace(testable=[2], truth={2: 1}, src=src, dst=dst)
            with (
                tempfile.TemporaryDirectory() as root,
                patch.object(
                    graph.C, "load_all", return_value={"win": src, "linux": dst}
                ),
                patch.object(graph.C, "Pair", return_value=pair),
                patch.object(graph, "attach"),
                redirect_stdout(StringIO()),
            ):
                out = Path(root) / "result.tsv"
                args = SimpleNamespace(collapse=False, nrand=1, out=out)
                self.assertEqual(graph.cmd_discrim(args), 0)
                rows = [s.split("\t") for s in out.read_text().splitlines()[2:]]
                values = {(r[0], r[1]): tuple(map(float, r[2:])) for r in rows}
            for key in ("ncal", "ncall"):
                self.assertEqual(values[key, "before"], (n,) * 6)
                self.assertEqual(values[key, "after"], (n,) * 6)

    def test_direct_multiplicity_and_indirect_union(self):
        def node(targets):
            return dict(size=16, bsig="test", callees=targets)

        fp = SimpleNamespace(feats={1: node((2, 2)), 2: node(()), 3: node(())})
        graph.attach(fp, {"ptr_out": {1: (2, 3)}, "naa": {}})
        self.assertEqual(fp.feats[1]["callees"], (2, 2))
        self.assertEqual(fp.feats[1]["callees_a"], (2, 3))
        self.assertEqual(fp.feats[2]["callers_a"], (1,))

    def test_grid_labels_show_every_nonzero_weight_without_changing_ties(self):
        grid = [
            dict(size=1, scal=s, callee_a=c, ncal_a=n)
            for s in (0, 0.25, 0.5)
            for c in (0, 0.25, 0.5)
            for n in (0, 0.25, 0.5)
        ]
        self.assertEqual(len({graph.wlabel_icg(w) for w in grid}), 3)
        self.assertEqual(len({graph.report_weights(w) for w in grid}), 27)
        self.assertEqual(
            graph.report_weights(dict(size=1, caller_a=0, ncall_a=0.5)),
            "size1 ncall_a0.5",
        )


if __name__ == "__main__":
    unittest.main()
