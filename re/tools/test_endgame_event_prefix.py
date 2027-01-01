"""Synthetic counterexamples below the file-digest checks. Never save a replay."""

from hashlib import sha256
import gzip
import json
from pathlib import Path
from unittest import TestCase, main
from unittest.mock import Mock

import endgame_event_prefix as ref


def framed(seq, width=2):
    return b"".join(len(x).to_bytes(width, "big") + x for x in seq)


class Controls(TestCase):
    def setUp(self):
        rows = [b'{"Test":{"n":%d,"v":0}}' % i for i in range(1, 105)]
        rows[91] = rows[90]  # Equal bytes at #91 and #92, different ticks.
        packed = gzip.compress(
            b"".join(b'{"event":' + x + b',"tick":%d}\n' % i for i, x in enumerate(rows, 1))
        )
        self.rows, ticks = ref.unpack(packed)
        self.assertEqual((self.rows, ticks), (rows, list(range(1, 105))))
        first = [
            ref.NEW,
            rows[6],
            *rows[4:6],
            *rows[1:4],
            *rows[7:26],
            *rows[28:34],
            *rows[35:38],
            *rows[56:63],
        ]
        self.phases = [
            ("match_ready", first),
            ("match_play", rows[76:84]),
            ("endgame_popup", rows[84:]),
        ]
        ref.compare(self.rows, self.phases)

    def test_connection_missing_or_changed(self):
        for bad in (self.rows[0], ref.NEW.replace(b"228", b"227")):
            self.phases[0][1][0] = bad
            with self.assertRaisesRegex(ValueError, "phase 1 event 1 bytes"):
                ref.compare(self.rows, self.phases)

    def test_wrong_phase_or_handshake_order(self):
        with self.assertRaisesRegex(ValueError, "phase order"):
            ref.compare(self.rows, self.phases[::-1])
        self.phases[0][1][1:7] = self.rows[1:7]
        with self.assertRaisesRegex(ValueError, "phase 1 event 2 bytes"):
            ref.compare(self.rows, self.phases)

    def test_equal_json_is_insufficient(self):
        for bad in (b'{"Test":{"n":90,"v":0.0}}', b'{"Test":{"v":0,"n":90}}'):
            self.assertEqual(json.loads(bad), json.loads(self.rows[89]))
            self.phases[2][1][5] = bad
            with self.assertRaisesRegex(ValueError, "phase 3 event 6 bytes"):
                ref.compare(self.rows, self.phases)

    def test_wrong_window_or_sequence(self):
        self.phases[1][1][:] = self.rows[75:83]
        with self.assertRaisesRegex(ValueError, "phase 2 event 1 bytes"):
            ref.compare(self.rows, self.phases)
        self.phases[1][1][:] = self.rows[76:84]
        self.phases[2][1][5:7] = self.rows[89:91][::-1]
        with self.assertRaisesRegex(ValueError, "phase 3 event 6 bytes"):
            ref.compare(self.rows, self.phases)

    def test_dropped_duplicate_and_incomplete_evidence(self):
        self.phases[2][1].pop(7)
        with self.assertRaisesRegex(ValueError, "phase 3 length"):
            ref.compare(self.rows, self.phases)
        with self.assertRaisesRegex(ValueError, "replay length"):
            ref.compare(self.rows[:-1], self.phases)
        with self.assertRaisesRegex(ValueError, "replay length"):
            ref.unpack(gzip.compress(b""))
        lost = Mock(spec=Path)
        lost.read_bytes.side_effect = FileNotFoundError()
        with self.assertRaises(FileNotFoundError):
            ref.source(replay=lost)
        bad = Mock(spec=Path)
        bad.read_bytes.return_value = gzip.compress(b"")
        with self.assertRaisesRegex(ValueError, "replay digest"):
            ref.source(replay=bad)

    def test_prefix_requires_exact_framing_and_complete_source(self):
        tail = self.phases[2][1]
        for n in range(4, 12):
            digest = sha256(framed(tail[:n])).hexdigest()
            ref.check_prefix(self.rows, n, digest)
            for bad in (
                framed(tail[: n - 1]),
                framed(tail[: n + 1]),
                framed(tail[1 : n + 1]),
                framed(tail[:n], 4),
                b"".join(tail[:n]),
            ):
                with self.assertRaisesRegex(ValueError, "prefix bytes"):
                    ref.check_prefix(self.rows, n, sha256(bad).hexdigest())
            with self.assertRaisesRegex(ValueError, "prefix bytes"):
                ref.check_prefix(self.rows, n, None)
            with self.assertRaisesRegex(ValueError, "replay length"):
                ref.check_prefix(self.rows[:-1], n, digest)
        for n in (None, True, 6.0, 3, 12, 90):
            with self.assertRaisesRegex(ValueError, "prefix count"):
                ref.check_prefix(self.rows, n, digest)


if __name__ == "__main__":
    main(verbosity=2)
