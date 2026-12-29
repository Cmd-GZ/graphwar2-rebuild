"""Guard the live replay timing checks with synthetic, offline rows."""

import unittest

from replay_tick_scene import CUTS, state, title, validate


FUNCTIONS = [{"FunctionInfo": {"owner_id": 92, "function": text}} for text in ("x", "2*x")]


def rows(a, b):
    events = [
        state("Connecting"),
        state("Setup"),
        title("test"),
        state("WaitingForFunctions"),
        *FUNCTIONS,
        state("EndingGame"),
    ]
    return [{"event": e, "tick": t} for e, t in zip(events, (1, 9, 9, 50, a, b, b + 7), strict=True)]


class StreamTiming(unittest.TestCase):
    def test_complete_replies_on_each_side_of_a_split(self):
        requested = [[27, 450]]
        valid = {74: (61, 61), 75: (82, 61), 109: (78, 61), 110: (61, 68), 186: (61, 70), 187: (61, 61)}
        self.assertEqual(set(valid), set(CUTS))
        for cut, (a, b) in valid.items():
            with self.subTest(cut=cut):
                self.assertEqual(validate(cut, requested, rows(a, b), FUNCTIONS), (a, b, b + 7))
                for x, y in [(61, 61), (76, 61), (61, 72), (76, 77), (61, 60)]:
                    if (a == 61, b == 61) != (x == 61, y == 61) or y < 61:
                        with self.assertRaises(AssertionError):
                            validate(cut, requested, rows(x, y), FUNCTIONS)

    def test_owner_id_is_an_integer(self):
        records = rows(80, 61)
        records[4] = {"tick": 80, "event": {"FunctionInfo": {"owner_id": 92.0, "function": "x"}}}
        with self.assertRaises(AssertionError):
            validate(75, [[1, 3]], records, FUNCTIONS)

    def test_keep_both_payloads_and_one_request(self):
        expected = rows(80, 61)
        for requests in ([], [[1, 3], [2, 4]]):
            with self.assertRaises(AssertionError):
                validate(75, requests, expected, FUNCTIONS)
        for bad in (
            sorted(expected, key=lambda r: r["tick"]),
            expected[:-1],
            expected[:4] + expected[5:],
            expected[:5] + [{"event": {"TickReply": {"current_tick": 61}}, "tick": 61}] + expected[5:],
        ):
            with self.assertRaises(AssertionError):
                validate(75, [[1, 3]], bad, FUNCTIONS)
        with self.assertRaises(AssertionError):
            validate(75, [[1, 3]], expected, FUNCTIONS[::-1])

    def test_second_request_at_the_unsplit_boundary(self):
        ticks = [1, 8, 8, 50, 61, 61, 77]
        entries = rows(61, 61)
        for row, tick in zip(entries, ticks, strict=True):
            row["tick"] = tick
        requests = [[30, 2117], [66, 2758]]
        self.assertEqual(validate(187, requests[:1], entries, FUNCTIONS), (61, 61, 77))
        for sample in (entries, [{"tick": tick} for tick in ticks]):
            with self.assertRaises(AssertionError) as raised:
                validate(187, requests, sample, FUNCTIONS)
            self.assertEqual(raised.exception.args, (("TickRequest count", 187, 1, requests, ticks),))

    def test_clock_periods_between_replies(self):
        from replay_tick_window import CASES

        for (first, second, tail), sends in CASES.items():
            with self.subTest(first=first, second=second, tail=tail):
                before = first // 60
                between = (50 + second - first) // 60
                after = (77 + tail) // 60 - 1
                self.assertEqual(len(sends), before + between + after)
