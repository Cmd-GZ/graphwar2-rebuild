"""Negative controls for the live audio observer. No engine or recorded audio required."""
import unittest
from unittest.mock import patch

from audio_frame_scene import (
    RUN, install_audio, check_callbacks, check_effects, check_frame, check_trace, check_ui, compare_pcm, traced_scene, unpack,
)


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
    add('is_playing', 0, 1, 1, 3)
    add('leave', 0, 0, 1, 2)
    for call in calls:
        call[-1] = 3 if tick == 101 and call[0] != 'leave' else 2
    return [True, 0, calls]


def frame(ordinal, data, tid=23):
    return ['frame', ordinal, tid, *data]


def empty():
    calls = [[key, -1, 1] + [None] * 8 + [0] for key in ('enter', 'leave')]
    return [False, 0, calls]


class AudioFrameTests(unittest.TestCase):
    def test_hooks_must_acknowledge_installation(self):
        class Trace:
            def on(self, event, callback):
                self.receive = callback

            def load(self):
                for row in events:
                    self.receive(row, None)

        start = dict(type='send', payload=['installing'])
        ready = dict(type='send', payload=['installed'])
        method = dict(type='send', payload=['method', 12])
        error = dict(type='error', description='mock failure')
        for events in ([start, ready], [start, method, ready]):
            rows = []
            install_audio(Trace(), rows)
            self.assertEqual(rows, events[1:-1])
        with patch('threading.Event.wait', return_value=False):
            for events in ([], [start], [ready], [start, error], [error], [start, method],
                           [start, dict(type='send', payload=['frame']), ready]):
                with self.assertRaises(RuntimeError):
                    install_audio(Trace(), [])

    def test_hook_installation_does_not_advance_frames(self):
        wait = '    while not FileAccess.file_exists(go):\n        await process_frame\n'
        ready = 'stage\n' + wait + '    # selected\n'
        gate = traced_scene(ready).split('# selected')[0]
        self.assertNotIn('await process_frame', gate)
        self.assertIn('Time.get_ticks_msec() >= deadline', gate)
        self.assertIn('quit(6)', gate)
        for invalid in ('stage\n', ready + ready):
            with self.assertRaises(ValueError):
                traced_scene(invalid)

    def test_scene_clock_counts_click_pause_resume_and_cleanup(self):
        # Use per-frame results here. The engine supplies the five frame
        # numbers independently of how many hook messages were delivered.
        rows = [None] * 3 + [(20, RUN, False, False, True), (101, RUN, True, True, True)]
        rows += [(102, 0, False, False, False)] * 9
        rows += [(t, RUN, False, False, t != 211) for t in (150, 176, 211)]
        window = [12, 15, 17, 26, 28]
        with patch('audio_frame_scene.check_frame', side_effect=lambda frame, *a, **kw: frame):
            self.assertEqual(check_trace(rows, window, end=132)[0], 101)
            for bad in (rows[1:], rows[:-1], rows[:2] + rows[3:] + rows[-1:],
                        rows[:6] + [(102, RUN, False, True, False)] + rows[6:13] + rows[14:],
                        rows[:4] + [(101, 0, True, False, True)] + rows[5:]):
                with self.subTest(bad=bad), self.assertRaises(AssertionError):
                    check_trace(bad, window, end=132)
            for i in range(len(window)):
                wrong = list(window)
                wrong[i] += 1
                with self.subTest(window=wrong), self.assertRaises(AssertionError):
                    check_trace(rows, wrong, end=132)

    def test_empty_pump_has_no_module_or_sound(self):
        self.assertIsNone(check_frame(empty(), None, end=132))
        for field in range(3, 12):
            bad = empty()
            for call in bad[2]:
                call[field] = 1
            with self.subTest(field=field), self.assertRaises(AssertionError):
                check_frame(bad, None, end=132)

    def test_entire_root_frames_are_counted_on_one_thread(self):
        first, second = frame(1, empty()), frame(2, empty())
        method = ['method', 12]
        self.assertEqual(unpack([method, first, second])[1], [empty(), empty()])
        for rows in ([second], [first, first], [first, frame(3, empty())],
                     [first, frame(2, empty(), 7)], [frame(1, empty(), 0)], [frame(True, empty())]):
            with self.subTest(rows=rows), self.assertRaises(AssertionError):
                unpack([method, *rows])

    def test_complete_callback_sequence_and_weak_release(self):
        counts = [[1, 6, 0], [1, 7, 0], [2, 7, -1], [1, 6, 0]]
        def ready(tick, before, after):
            return [True, 0, [['enter', before], ['leave'] + [None] * 8 + [tick, RUN, after]]]

        frames = [empty(), empty(), empty(), ready(20, 14, 1), ready(20, 1, 1),
                  ready(21, 1, 0), ready(22, 3, 3), ready(101, 3, 2),
                  ready(150, 2, 2), ready(176, 3, 3), ready(211, 3, 0)]
        events = [(4, i, counts) for i in [3] * 3 + [1] * 14 + [3]]
        events += [(6, 3, counts)] + [(7, 0, counts)] * 3 + [(10, 2, counts), (11, 3, counts)]
        check_callbacks(events, frames)
        for bad in (events[1:], events + events[-1:], events[:3] + events[19:20] + events[4:],
                    events[:16] + [(5, 1, counts)] + events[17:],
                    [(4, 3, counts[:-1] + [[1, 7, 0]])] + events[1:],
                    [(4, 3, counts[:2] + [[2, 7, 0]] + counts[3:])] + events[1:]):
            with self.assertRaises(AssertionError):
                check_callbacks(bad, frames)
        with self.assertRaises(AssertionError):
            check_callbacks(events, frames[:7] + [ready(101, 2, 2)] + frames[8:])

    def test_every_eligible_player_checked_and_only_one_started(self):
        playing = ['is_playing']
        start = ['play', 'stream', 'volume']
        expected = playing + start + playing * 2
        calls = [['enter', 3], ['play', 3], ['leave', 2]]
        self.assertTrue(check_effects(101, 100, calls, expected, True))
        self.assertFalse(check_effects(100, 99, [calls[0], ['leave', 3]], [], True))
        for bad in (expected[:-1], playing * 2 + start + playing, start + playing * 3,
                    playing + ['play'] + playing + start[1:] + playing):
            with self.subTest(bad=bad), self.assertRaises(AssertionError):
                check_effects(101, 100, calls, bad, True)
        for bad in (calls[:2] + [['leave', 3]], [calls[0], ['play', 1], calls[2]]):
            with self.assertRaises(AssertionError):
                check_effects(101, 100, bad, expected, True)
        with self.assertRaises(AssertionError):
            check_effects(102, 101, [['enter', 2], ['leave', 1]], [], True)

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
        samples = ['pcm', 1, 1, [11, 11]]
        self.assertEqual(unpack([method, samples, frame(1, moving())])[-1], [11, 11])
        self.assertEqual(unpack([method, ['pcm', 1, 0, []], frame(1, moving())])[-1], [])
        for bad in ([], [samples, samples], [['pcm', 1, 1, [11, 12]]],
                    [['pcm', 1, 2, [11, 11]]], [['pcm', 2, 1, [11, 11]]],
                    [['pcm', 1, 1, [-1, -1]]], [['pcm', 1, 1, [False, False]]]):
            with self.subTest(bad=bad), self.assertRaises(AssertionError):
                unpack([method, *bad, frame(1, moving())])

    def test_trace_order_and_finite_samples(self):
        method = ['method', 12]
        sample = ['pcm', 1, 1, [1, 1]]
        callback = ['callback', 1, 0, []]
        first = frame(1, moving())
        events = []
        unpack([callback, method, sample, first], events)
        self.assertEqual(events, [callback[1:]])
        # The original can resolve its method lazily after an empty buffer.
        unpack([['pcm', 1, 0, []], first, method, ['pcm', 2, 1, [1, 1]], frame(2, moving())])
        for bad in ([sample, first, method], [method, sample, first, callback],
                    [method, sample, callback, first]):
            with self.assertRaises(AssertionError):
                unpack(bad, [])
        for bits in (0x7f800000, 0x7fc00000, 0xff800000):
            with self.assertRaises(AssertionError):
                unpack([method, ['pcm', 1, 1, [bits, bits]], first])
        with self.assertRaises(AssertionError):
            compare_pcm([0x80000000] * 4094, [0x80000000] * 4094)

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
        with self.assertRaises(AssertionError):
            check_ui(['ok', states, screens])
        for bad in (states[1:], [states[0] * 2] + states[1:],
                    states[:2] + [[states[2][0], states[2][1] + ['extra']]] + states[3:],
                    states[:2] + [[['squash.mp3', -15]]] + states[2:]):
            with self.assertRaises(AssertionError):
                check_ui([True, bad, screens])


if __name__ == '__main__':
    unittest.main()
