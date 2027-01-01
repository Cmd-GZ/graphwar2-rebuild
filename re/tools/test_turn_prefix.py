"""Check the endgame timing intervention against the original scripted events."""

from argparse import Namespace
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import frame_capture as fc
from frame_flow import server_receipt
import match_serve as ms


class TurnPrefix(unittest.TestCase):
    def setUp(self):
        fixture = Path(fc.FIXTURES) / "frame_endgame_events.txt"
        _, self.phases, digest = ms.load_fixture(fixture)
        self.assertEqual(digest, ms.ENDGAME_SHA)
        self.assertEqual([len(p) for _, p in self.phases], [42, 8, 20])
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.d = Path(self.directory.name)

    def simulate(self, prefix):
        info = {"fixture_sha256": ms.ENDGAME_SHA}
        if prefix is not None:
            info.update(turn_prefix=prefix)
        manifest = {"side": "ours", "flow": "endgame", "match": info}
        events = [
            dict(
                type="config",
                fixture_sha256=ms.ENDGAME_SHA,
                side="ours",
                phases=[dict(name=n, frames=len(p)) for n, p in self.phases],
            ),
            dict(type="listening"),
            dict(type="accepted"),
        ]
        wires = []
        elapsed = 0.0

        def delay(seconds):
            nonlocal elapsed
            elapsed += seconds

        def emit(row):
            events.append(dict(row, t=round(elapsed, 3)))

        args = Namespace(turn_prefix=prefix, frame_gap=0.02)
        with patch.object(ms, "log", emit), patch.object(ms.time, "sleep", delay):
            for i, (name, payloads) in enumerate(self.phases):
                if i:
                    emit(dict(type="trigger_seen"))
                parts = []
                ms.send_phase(
                    Namespace(sendall=parts.append), name, payloads, args, dict(sent=[])
                )
                framed = [ms.enc(p) for p in payloads]
                self.assertEqual(b"".join(parts), b"".join(framed))
                if prefix is not None and i == 2:
                    self.assertEqual(
                        parts, [b"".join(framed[:prefix]), *framed[prefix:]]
                    )
                else:
                    self.assertEqual(parts, framed)
                wires.extend(parts)
        return manifest, events, b"".join(wires)

    def receipt(self, m, events):
        (self.d / "serve.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in events)
        )
        return server_receipt(self.d, m, ["endgame_popup"])

    def test_stream_unchanged_and_intervention_recorded(self):
        m, rows, baseline = self.simulate(None)
        default = self.receipt(m, rows)
        self.assertIsNone(default["turn_prefix"])
        for n in range(4, 12):
            with self.subTest(n=n):
                data, events, wire = self.simulate(n)
                self.assertEqual(wire, baseline)
                observed = self.receipt(data, events)
                self.assertEqual(observed["sent"], default["sent"])
                self.assertEqual(observed["turn_prefix"], n)
                sends = [
                    r
                    for r in events
                    if r["type"] == "send" and r["phase"] == "endgame_popup"
                ]
                self.assertEqual(len({r["t"] for r in sends[:n]}), 1)
                self.assertAlmostEqual(sends[n]["t"] - sends[n - 1]["t"], 0.85)

    def test_lost_or_wrong_marker_and_timing(self):
        m, events, _ = self.simulate(6)
        marker = next(i for i, r in enumerate(events) if r["type"] == "turn_prefix")
        for bad in (None, True, 6.0, 4, 12):
            trial = deepcopy(m)
            trial["match"]["turn_prefix"] = bad
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.receipt(trial, events)
        for change in (
            lambda x: x.pop(marker),
            lambda x: x.append(x[marker]),
            lambda x: x[marker].update(sha256="c" * 64),
            lambda x: x[marker].update(count=5),
            lambda x: x[marker + 7].update(t=x[marker + 6]["t"] + 0.8),
            lambda x: x[marker + 2].update(bytes=True),
        ):
            trial = deepcopy(events)
            change(trial)
            with self.assertRaises(ValueError):
                self.receipt(m, trial)


if __name__ == "__main__":
    unittest.main()
