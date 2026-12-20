"""Negative controls for the live audio observer. No engine or recorded audio required."""
import unittest

from audio_frame_scene import RUN, check_callbacks, check_frame, check_ui, compare_pcm, unpack


def moving(tick=101, nanos=RUN):
    calls = []

    def add(name, fm, clock, strong, refs, data=1, lock=0):
        t, n = (tick, nanos) if clock is not None else (None, None)
        calls.append([name, -1, 1, fm, clock, strong, refs, data, lock, t, n, 3])

    add('enter', None, None, None, None, None, None)
    add('fm', 0, None, 2, None)
    add('clock', 1, 0, 2, 3)
    add('no_fade', 1, 1, 2, 3)
    if tick == 101:
        add('play', 1, 1, 2, 3)
    add('fm', 0, 0, 2, 2)
    add('clock', 1, 0, 2, 3)
    add('playback', 1, 0, 2, 3)
    add('available', 1, 0, 2, 3, 2, 1)
    add('push', 1, 0, 2, 3, 2, 1)
    add('clock', 0, 0, 1, 3)
    add('is_playing', 0, 1, 1, 3)
    if tick == 101:
        add('play', 0, 1, 1, 3)
    add('is_playing', 0, 1, 1, 3)
    add('leave', 0, 0, 1, 2)
    return [True, 0, calls]


class AudioFrameTests(unittest.TestCase):
    def test_complete_callback_sequence_and_weak_release(self):
        counts = [[1, 6, 0], [1, 7, 0], [2, 7, -1], [1, 6, 0]]
        states, soldiers, hits = [(3, counts)], [(1, counts)], [(0, counts)]
        events = states * 3 + soldiers * 14 + states * 2 + hits * 3 + [(2, counts)] + states
        check_callbacks(events)
        for bad in (events[1:], events + states, events[:3] + hits + events[4:],
                    [(3, counts[:-1] + [[1, 7, 0]])] + events[1:],
                    [(3, counts[:2] + [[2, 7, 0]] + counts[3:])] + events[1:]):
            with self.assertRaises(AssertionError):
                check_callbacks(bad)

    def test_wrong_locks_owners_or_duplicate_start(self):
        self.assertEqual(check_frame(moving(), 100, end=108), (101, RUN, True, True, True))
        for name, index, wrong in (('playback', 8, 1), ('available', 7, 1), ('push', 8, 0),
                                   ('play', 3, 0), ('fm', 2, -1), ('leave', 1, 0)):
            with self.subTest(name=name):
                frame = moving()
                next(row for row in frame[2] if row[0] == name)[index] = wrong
                with self.assertRaises(AssertionError):
                    check_frame(frame, 100, end=108)
        frame = moving()
        frame[1] = 1
        with self.assertRaises(AssertionError):
            check_frame(frame, 100, end=108)
        frame = moving()
        frame[2].insert(-2, frame[2][-3])
        with self.assertRaises(AssertionError):
            check_frame(frame, 100, end=108)

    def test_no_push_during_pause_or_fade(self):
        check_frame(moving(107), 106, end=108)
        check_frame(moving(108), 107, end=132)
        check_frame(moving(102, 0xffffffff), 101, end=108)
        for tick, nanos in [(108, RUN), (132, RUN), (102, 0), (102, RUN - 1)]:
            with self.subTest(tick=tick, nanos=nanos), self.assertRaises(AssertionError):
                check_frame(moving(tick, nanos), tick - 1, end=108)

    def test_buffer_correspondence(self):
        method = ['method', 12]
        samples = ['pcm', 1, [11, 11]]
        self.assertEqual(unpack([method, samples, moving()])[-1], [11, 11])
        self.assertEqual(unpack([method, ['pcm', 0, []], moving()])[-1], [])
        for bad in ([], [samples, samples], [['pcm', 1, [11, 12]]], [['pcm', 2, [11, 11]]]):
            with self.subTest(bad=bad), self.assertRaises(AssertionError):
                unpack([method, *bad, moving()])

    def test_pcm_prefix_requires_every_bit_including_last_channel(self):
        words = [1] * 4094
        self.assertEqual(compare_pcm(words, words + [2, 2]), 2047)
        for bad in (words[:-2], words[:-1] + [0]):
            with self.assertRaises(AssertionError):
                compare_pcm(words, bad)
        with self.assertRaises(AssertionError):
            compare_pcm([0] * len(words), [0] * len(words))

    def test_nodes_are_not_a_play_count(self):
        states = [[['pop.mp3', 0]], [], [['explosion.mp3', -15], ['humm', True, 16000, 0.1]],
                  [['spark.mp3', -15]], [['unpop.mp3', -5]], []]
        screens = dict(PlayScreen=True, master_mute=False)
        check_ui([True, states, screens])
        check_ui([True, states[:1] + states, screens])
        for bad in (states[1:], [states[0] * 2] + states[1:],
                    states[:2] + [[['squash.mp3', -15]]] + states[2:]):
            with self.assertRaises(AssertionError):
                check_ui([True, bad, screens])


if __name__ == '__main__':
    unittest.main()
