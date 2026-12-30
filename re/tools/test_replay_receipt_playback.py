"""Receipt stamps at dispatch, saved-frame identity and complete playback boundaries."""

from collections import Counter
from copy import deepcopy
import gzip
from hashlib import sha256
import json
from pathlib import Path
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import replay_joint_schedule as schedule
import replay_receipt_guest as guest
import replay_receipt_playback as receipt
import replay_receipt_prefix as prefix

X = ["state", "ExecutingResults"]
END = ["state", "EndingGame"]
DEAD = ["life", 7, False]
REMOVE = ["remove", 7]
HOLE = ["hole", 0, 1 << 63, 0x3FE0000000000000]
ROWS = [[5, X], [7, DEAD], [7, DEAD], [8, REMOVE], [8, HOLE], [9, END]]
PROJECTION = dict(decoded=ROWS, step=[7, 7], seek=[5, 7])


class RecorderPrefixTests(unittest.TestCase):
    @staticmethod
    def saved(*rows):
        return gzip.compress(b"".join(row + b"\n" for row in rows), mtime=0)

    def setUp(self):
        self.setup = b'{"tick":4,"event":{"GameStateInfo":{"game_state":"Setup"}}}'
        self.live = b'{"tick":4,"event":{"LifeInfo":{"entity_id":2,"alive":true}}}'
        self.go = (
            b'{"tick":5,"event":{"GameStateInfo":{"game_state":"ExecutingResults"}}}'
        )
        self.end = b'{"tick":7,"event":{"GameStateInfo":{"game_state":"EndingGame"}}}'

    def test_initial_and_reused_offsets(self):
        for rows, expected in [
            ([self.go, self.end], ("executing", 4)),
            ([self.live, self.go, self.end], ("alive", 0)),
        ]:
            with self.subTest(expected=expected):
                fresh = self.saved(self.setup, *rows)
                old = self.saved(*rows)
                self.assertEqual(prefix.contrast(fresh, fresh, 5, True), ("setup", 0))
                self.assertEqual(prefix.contrast(old, fresh, 5, False), expected)
                with self.assertRaises(ValueError):
                    prefix.contrast(fresh, fresh, 5, False)
                with self.assertRaises(ValueError):
                    prefix.contrast(old, fresh, 5, True)

    def test_only_one_row_can_change(self):
        after = self.saved(self.setup, self.live, self.go, self.end)
        for other in [
            self.saved(self.live, self.end),
            self.saved(self.go, self.end),
            self.saved(self.live, self.go, self.end + b" "),
            self.saved(self.live, self.go, self.end, self.end),
        ]:
            with self.assertRaises(ValueError):
                prefix.contrast(other, after, 5, False)

    def test_first_row_controls_the_clock(self):
        for first in [
            self.live.replace(b"true", b"false"),
            self.live.replace(b"true", b"1"),
            self.live.replace(b"4", b"5"),
            self.go.replace(b"5", b"4"),
            self.go.replace(b"ExecutingResults", b"Setup"),
            self.go.replace(b'"tick":5', b'"tick":0,"tick":5'),
        ]:
            with self.assertRaises(ValueError):
                prefix.contrast(
                    self.saved(first, self.end),
                    self.saved(self.setup, first, self.end),
                    5,
                    False,
                )
        for first in (self.live, self.setup.replace(b"4", b"3")):
            with self.assertRaises(ValueError):
                prefix.contrast(
                    self.saved(self.go, self.end),
                    self.saved(first, self.go, self.end),
                    5,
                    False,
                )

    def test_pair_in_execution_order_after_filtering(self):
        # Window b starts a new batch between a cut and window a.
        a, b, cut = (SimpleNamespace(start=5, raw=[]) for _ in range(3))
        first = self.saved(self.setup, self.go, self.end)
        next_record = self.saved(self.go, self.end)
        stamps = dict(step=[], seek=[])
        before = [(0, first, stamps), (1, first, stamps), (2, next_record, stamps)]
        after = [(0, first, stamps), (1, first, stamps)]
        with (
            patch(
                "replay_confirmation_guest.batches",
                return_value=[(0, [cut]), (1, [b, a])],
            ),
            patch.object(prefix.iv, "solve", return_value=[("sample", [a, b], {}, 1)]),
        ):
            counts = prefix.pair_windows({}, before, after)["counts"]
            self.assertEqual((counts["setup"], counts["executing"]), (1, 1))
            with self.assertRaises(ValueError):
                prefix.pair_windows({}, before, after[:-1])
            for name in stamps:
                changed = dict(stamps, **{name: [1]})
                with self.assertRaisesRegex(ValueError, "changed death stamp"):
                    prefix.pair_windows({}, before, [after[0], (1, first, changed)])


class RecorderTests(unittest.TestCase):
    def test_capture_is_private_and_never_replaces(self):
        with tempfile.TemporaryDirectory() as temp:
            snapshot = Path(temp) / "snapshot"
            snapshot.mkdir()
            dest = Path(temp) / "saved"
            digest = sha256(b"correct").hexdigest()
            for path, block in [(snapshot / "x", b"correct"), (dest, b"partial")]:
                with self.assertRaises(ValueError):
                    schedule.store_stream(path, snapshot, block, digest)
                self.assertFalse(path.exists())
            schedule.store_stream(dest, snapshot, b"correct", digest)
            self.assertEqual(dest.read_bytes(), b"correct")
            self.assertEqual(dest.stat().st_mode & 0o077, 0)
            with self.assertRaises(FileExistsError):
                schedule.store_stream(
                    dest, snapshot, b"new", sha256(b"new").hexdigest()
                )
            self.assertEqual(dest.read_bytes(), b"correct")
            self.assertEqual(set(Path(temp).iterdir()), {snapshot, dest})

    def test_frame_order_and_length(self):
        wire = struct.pack("<I2sI1s", 2, b"ab", 1, b"c")
        expected = dict(
            counts=dict(windows=2, gzips=2), saves_sha256=sha256(wire).hexdigest()
        )
        self.assertEqual(receipt.unpack(wire, expected), [b"ab", b"c"])
        for bad in [
            wire[6:] + wire[:6],
            wire + b"Z",
            wire[:-1],
            wire[:6],
            bytes(4),
            b"",
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                receipt.unpack(bad, expected)

    def test_skipping_changes_only_the_first_of_two_stamps(self):
        counts, first = Counter(), {}
        self.assertEqual(receipt.project(ROWS, counts, first, 1), PROJECTION)
        self.assertEqual(first, dict(stamp=[1, 1, 7, 7, 5]))
        self.assertEqual(counts["same_tick_repeated_deaths"], 1)
        self.assertEqual(counts["retained"], 0)
        self.assertEqual(counts["holes"], 1)
        self.assertEqual(counts["removed_stamp"], 1)
        self.assertEqual(counts["hole_clock_changed"], 0)
        self.assertEqual(counts["either_clock_windows"], 1)
        self.assertEqual(counts["death_changed"], 1)
        prefix = [[4, ["state", "Setup"]], [4, ["life", 7, True]]]
        for rows in [prefix + ROWS, prefix[1:] + ROWS, [[5, X], [5, DEAD], [6, END]]]:
            with self.subTest(rows=rows):
                step = receipt.project(rows, Counter(), {}, 1)["step"]
                self.assertEqual(step, [7, 7] if rows[0][0] == 4 else [5])

    def test_equal_tick_repeat_does_not_change_hole_clock_twice(self):
        counts = Counter()
        receipt.project([[5, X], [8, HOLE], [8, HOLE], [9, END]], counts, {}, 1)
        self.assertEqual(counts["same_tick_repeated_holes"], 1)
        self.assertEqual(counts["hole_clock_changed"], 1)
        self.assertEqual(counts["hole_clock_windows"], 1)
        self.assertEqual(counts["stamp_windows"], 0)
        self.assertEqual(counts["either_clock_windows"], 1)

    def test_crater_bits_and_reader_projection(self):
        def line(tick, tag, **data):
            return json.dumps(dict(tick=tick, event={tag: data})).encode()

        crater = line(8, "DestroyObstacle", pos_x=0.0, pos_y=-0.0, radius=0.5)
        self.assertEqual(receipt.source(crater), [8, HOLE])
        dead = line(7, "LifeInfo", entity_id=7, alive=False)
        lines = [
            line(5, "GameStateInfo", game_state=X[1]),
            dead,
            dead,
            line(8, "EntityRemoved", entity_id=7),
            crater,
            line(9, "GameStateInfo", game_state=END[1]),
        ]
        blob = gzip.compress(b"\n".join(lines))
        report = dict(counts=dict(rows=3), saves_sha256="test")
        raw = receipt.encoded(PROJECTION)
        receipts, _ = receipt.compare([blob], raw, report)
        self.assertEqual(receipts, [(1, blob, PROJECTION)])
        for bad in [
            b"",
            raw + b"\n" + raw,
            raw.replace(b"false", b"0"),
            raw.replace(b"[5,7]", b"[7,7]"),
            raw.replace(str(1 << 63).encode(), b"0"),
            b'{"seek":[5,7],' + raw[1:],
        ]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                receipt.compare([blob], bad, report)
        with self.assertRaises(ValueError):
            receipt.source(dead.replace(b"false", b"0"))

    def test_missing_samples_cannot_match(self):
        pair = [(9, "walk"), (5, "jump")]
        windows = [(1, None, PROJECTION)]
        seen = {None: {1: pair}, "client": {1: pair}}

        def collect(data):
            return receipt.summarize(data, windows, ["client"])

        self.assertEqual(collect(seen)["snapshots_step"], 9)
        for data in [
            {None: seen[None]},
            {None: seen[None], "client": {}},
            {k: {1: pair[:1]} for k in seen},
            {None: seen[None], "client": {1: [(9, "other"), pair[1]]}},
        ]:
            with self.subTest(data=data), self.assertRaises(ValueError):
                collect(data)


def observations(seek):
    """Hand-written event windows. The first seek stamp is erased twice before the next sample."""

    def sample(op, tick, clock, cursor, events, queues=0, first=False):
        frozen = seek or not trace or len(trace) == 1
        done = cursor == 5
        alive = [(7, 0)] if cursor == 2 else []
        trace.append(
            dict(
                op=op,
                clock=clock,
                tick=tick,
                cursor=cursor,
                ranges={"open": [(0, 5)], "next": [(1, 9)]}.get(op, []),
                calls={
                    "open": ["next", "I"],
                    "next": ["next", "I"],
                    "toggle": ["toggle"],
                }.get(op, ["P", "C"]),
                frozen=0 if frozen else None,
                elapsed=clock * guest.T,
                base=-(clock if frozen else 5) * guest.T,
                ns=0 if frozen else (clock - 5) * (guest.T + 1),
                events=events,
                queues=[queues, 0],
                life=alive,
                death={7: 7} if alive else {},
                turn=0,
                team=[],
                winner=2 if done else None,
                state=0 if op == "open" else 6 if done else 5,
                decisions=[("alive", [], [], 1), ("result", 2)] if first else [],
            )
        )

    trace = []
    sample("open", 5, 5, None, [])
    sample("frame", 5, 5, 0, [(0, 30, 5)], 1)
    if seek:
        sample("next", 9, 9, 4, [(1, 27, 5), (2, 27, 7), (3, 14, 7), (4, 41, 8)])
    else:
        sample("toggle", 5, 5, 0, [], 1)
        sample("frame", 5, 6, 0, [])
        sample("frame", 6, 7, 0, [])
        sample("frame", 7, 8, 2, [(1, 27, 6), (2, 27, 6)])
        sample("frame", 8, 9, 4, [(3, 14, 7), (4, 41, 7)])
    sample("frame", 9, 9, 5, [(5, 30, 9 if seek else 8)], 1, first=True)
    sample("frame", 9, 9, 5, [], 1)
    return trace, [(5 if seek else 7, DEAD), (7, DEAD), (8, HOLE)]


class PlaybackTests(unittest.TestCase):
    def test_every_boundary(self):
        for seek in (True, False):
            logs, applied = observations(seek)
            guest.verify(logs, applied, PROJECTION, seek)
            for i, row in enumerate(logs):
                for key in row:
                    with (
                        self.subTest(seek=seek, index=i, key=key),
                        self.assertRaises(AssertionError),
                    ):
                        edit = deepcopy(logs)
                        edit[i][key] = object()
                        guest.verify(edit, applied, PROJECTION, seek)
            with self.assertRaises(AssertionError):
                guest.verify(logs[:2] + logs[3:], applied, PROJECTION, seek)
            with self.assertRaises(AssertionError):
                guest.verify(logs, applied[1:], PROJECTION, seek)
            with self.assertRaises(AssertionError):
                guest.verify(logs, applied, dict(PROJECTION, step=[7], seek=[7]), seek)

    def test_commit_before_overwrite(self):
        sample = SimpleNamespace(m=None, life=None)
        for ts, live, stamps, pending, valid in [
            (5, {7: 0}, {7: 5}, [], True),
            (5, {7: 0}, {7: 7}, [], False),
            (5, {7: 1}, {7: 5}, [], False),
            (5, {7: 0}, {7: 5}, [7], False),
        ]:
            sample.pending_receipt = (0, DEAD)
            sample.applied = [(ts, DEAD)]
            with patch.object(guest, "state", return_value=(live, stamps, pending)):
                if valid:
                    guest.Sample.finish_payload(sample)
                    self.assertIsNone(sample.pending_receipt)
                else:
                    with self.assertRaises(AssertionError):
                        guest.Sample.finish_payload(sample)
