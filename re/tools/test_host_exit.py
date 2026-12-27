"""Synthetic control-flow and result checks. No inferior or debugger is started."""

import json
from pathlib import Path
import unittest

from host_exit import command, validate
from host_exit_watch import (
    ABSENT,
    CALLBACK,
    CLOSE,
    DEINIT,
    EVENTS,
    START,
    FINISH,
    Search,
    start_time,
    POST,
    PRESENT,
    Sequence,
    page_state,
)

BASE = 0x770000000000
HOST = "/test dir/Graphwar.x86_64", 111, "00:35"
LIB = "/test dir/libgraphwarrust.so", 112, "00:35"
PREFIX = "00407000-03a25000 r-xp 00007000 00:35 111 /test dir/Graphwar.x86_64\n"
RX = "77000037b000-770000950000 r-xp 0037a000 00:35 112 /test dir/libgraphwarrust.so\n"
SUFFIX = (
    "7ffd00000000-7ffd00020000 rw-p 00000000 00:00 0 [stack]\n"
    "7ffd00030000-7ffd00032000 r-xp 00000000 00:00 0 [vdso]\n"
)
BANNER = "Godot Engine v4.7.stable.official.123456789\n"


def sample(after=ABSENT, change=-1, **override):
    seq = Sequence(BASE)
    for i in range(8):
        reg = dict(rbx=100, rdi=200, esi=2 - i // 2, rax=BASE + CALLBACK, rsp=0x800 - (i % 2) * 8)
        if i < 6:
            pc = BASE + CALLBACK if i % 2 else DEINIT
            ret = {0x7F8: DEINIT + 2}
        else:
            pc = POST if i == 7 else CLOSE
            reg.update(r12=100, rbx=300, rdi=400, rsi=400, eax=0, rsp=0x1000)
            ret = {0x1008: 0x312514B, 0x1018: 0x2FE3F7A}
        if i == change:
            reg.update(override)
        seq.hit(pc, reg.__getitem__, ret.get, lambda: after if i == 7 else PRESENT)
    return (
        BANNER
        + "".join("HOST_MARK " + key + "\n" for key in seq.summary["events"])
        + "HOST_EXIT "
        + json.dumps(dict(seq.summary, exit=0))
        + "\n"
    )


class ExitControls(unittest.TestCase):
    def test_same_game_arguments(self):
        exe = Path("/test dir/Graphwar.x86_64")
        plain = command(exe, False)
        debug = command(exe, True)
        self.assertEqual(plain, debug[debug.index("--args") + 1 :])
        self.assertIn("--headless", plain)
        self.assertEqual(plain[plain.index("--quit-after") + 1], "120")
        self.assertIn("--return-child-result", debug)
        self.assertFalse({"--script", "--main-pack", "--path"} & set(plain))

    def test_gui_arguments(self):
        exe = Path("/own/Graphwar.x86_64")
        plain = command(exe, False, True)
        debug = command(exe, True, True)
        self.assertEqual(plain, debug[debug.index("--args") + 1 :])
        self.assertFalse(set(plain) & {"--quit-after", "--headless", "--main-pack", "--script"})
        self.assertIn("--windowed", plain)
        self.assertIn("--broker-address=127.0.0.1:9", plain)

    def test_task_id(self):
        row = "234 (name ) ) tail) S " + "0 " * 18 + "7123 456\n"
        self.assertEqual(start_time(row, 234), 7123)
        for broken in (row.replace("234", "111"), row.replace("7123", "0"), row[:25]):
            with self.assertRaises(ValueError):
                start_time(broken, 234)

    def test_worker(self):
        def search():
            w = Search(111, BASE)
            self.assertEqual(w.hit(BASE + START, task, 0x800, ret.get), "search")
            return w

        task = (10, 234, 7123)
        ret = {0x800: BASE + FINISH}
        w = search()
        self.assertFalse(w.exit(9))
        with self.assertRaises(ValueError):
            w.exit(10)
        self.assertEqual(w.hit(BASE + FINISH, task, 0x808, ret.get), "returned")
        with self.assertRaises(ValueError):
            w.complete(lambda _: None)
        self.assertTrue(w.exit(10))
        for found in (7123, 7124):
            with self.assertRaises(ValueError):
                w.complete(lambda _: found)
        self.assertEqual(w.complete(lambda _: None), "task-gone")
        with self.assertRaises(ValueError):
            w.exit(10)
        for other in ((20, 234, 7123), (10, 235, 7123), (10, 234, 7124)):
            with self.subTest(other=other), self.assertRaises(ValueError):
                search().hit(BASE + FINISH, other, 0x808, ret.get)
        for pc, sp in ((START, 0x800), (FINISH, 0x800), (FINISH + 1, 0x808)):
            with self.assertRaises(ValueError):
                search().hit(BASE + pc, task, sp, ret.get)
        for other, sp in (((10, 111, 7123), 0x800), (task, 0x808)):
            with self.assertRaises(ValueError):
                Search(111, BASE).hit(BASE + START, other, sp, ret.get)

    def test_missing_worker(self):
        line = "Game server thread stopping normally (self.running set to false).\n"
        marks = [
            "HOST_WORKER " + word + "\n" for word in ("search", "returned", "exited", "task-gone")
        ]
        log = line + "".join(marks) + sample()
        self.assertEqual(validate(log, 0, True, True)["worker"][-1], "task-gone")
        self.assertEqual(validate(line + BANNER, 0, False, True), {"exit": 0})
        for missing in (line, *marks):
            with self.assertRaises(ValueError):
                validate(log.replace(missing, ""), 0, True, True)
        for wrong in (
            sample() + line + "".join(marks),
            line + "".join(marks[::-1]) + sample(),
            log + marks[0],
        ):
            with self.assertRaises(ValueError):
                validate(wrong, 0, True, True)
        with self.assertRaises(ValueError):
            validate(log, 0, True)

    def test_states(self):
        self.assertEqual(validate(BANNER, 0, False), {"exit": 0})
        for state in (PRESENT, ABSENT):
            trace = validate(sample(state), 0, True)
            self.assertEqual(trace["events"], EVENTS)
            self.assertEqual(trace["after"], state)
        self.assertEqual(page_state(PREFIX + RX + SUFFIX, HOST, LIB, BASE), PRESENT)
        self.assertEqual(page_state(PREFIX + SUFFIX, HOST, LIB, BASE), ABSENT)
        for bad in ("00:36", "00:37"):
            with self.assertRaises(ValueError):
                page_state(PREFIX + RX.replace("00:35", bad) + SUFFIX, HOST, LIB, BASE)

    def test_incomplete_or_replaced_maps(self):
        good = PREFIX + RX + SUFFIX
        for bad in (
            good.replace("950000", "94f000"),
            good.replace("37a000", "379000"),
            good.replace("r-xp 0037", "r--p 0037"),
            good.replace("libgraphwarrust.so", "other.so"),
            good.replace(".so\n", ".so (deleted)\n"),
            good.replace(" 112 ", " 122 "),
            good.replace(" 111 ", " 112 "),
            good.replace("[stack]", "[other]"),
            good.replace("[vdso]", "[other]"),
            good.rstrip(),
            PREFIX + RX + RX + SUFFIX,
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                page_state(bad, HOST, LIB, BASE)

    def test_wrong_target(self):
        for index, fields in (
            (0, dict(esi=1)),
            (1, dict(rsp=200)),
            (2, dict(rax=0)),
            (3, dict(rdi=0)),
            (4, dict(rbx=999)),
            (5, dict(esi=1)),
            (6, dict(rsi=0)),
            (6, dict(rsp=0x1100)),
            (6, dict(r12=1)),
            (7, dict(rbx=123)),
            (7, dict(rsp=200)),
        ):
            with self.subTest(index=index, fields=fields), self.assertRaises(ValueError):
                sample(change=index, **fields)

    def test_fail_closed(self):
        log = sample()
        for text in (
            log.replace("HOST_MARK enter2\n", ""),
            log + log,
            log.replace('"exit": 0', '"exit": 1'),
            log.replace(BANNER, ""),
            log + "ERROR: test\n",
            log + "Program received signal SIGTERM\n",
            sample(change=7, eax=1),
            sample("partial"),
            BANNER,
        ):
            with self.subTest(text=text[:48]), self.assertRaises(ValueError):
                validate(text, 0, True)
        for rc in (-9, 124, 255):
            with self.assertRaises(ValueError):
                validate(log, rc, True)


if __name__ == "__main__":
    unittest.main()
