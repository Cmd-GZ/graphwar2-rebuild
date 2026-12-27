"""Negative controls for the offline parts of the Linux clip probe."""

import unittest

from replay_clip_exit_scene import check_master, mute_fields, process_receivers, video_receiver


class ClipTraceTests(unittest.TestCase):
    def test_repeated_clear_still_writes_master(self):
        write = [0, 0, 0, 0]
        check_master({"calls": ["add", "hidden0"], "mutes": [write]}, 0, "clip+1")
        check_master({"calls": ["hidden0"], "mutes": [write]}, 0, "exit")
        check_master({"calls": [], "mutes": []}, None, "exit+1")
        for calls, mutes, expected in (
            ([], [], 0),
            (["hidden0"], [], 0),
            ([], [write], 0),
            (["hidden0"], [write], None),
            (["hidden0", "hidden0"], [write, write], 0),
            (["hidden0"], [[0, 1, 1, 0]], 0),
            (["hidden1"], [[0, 1, 1, 1]], 1),
            (["hidden1"], [[1, 1, 0, 1]], 1),
        ):
            with self.subTest(calls=calls, mutes=mutes), self.assertRaises(ValueError):
                check_master({"calls": calls, "mutes": mutes}, expected, "changed")

    def test_adjacent_mute_bits_during_borrow(self):
        rows = [
            "mov r14,QWORD PTR [rdi+0x16f0]",
            "mov QWORD PTR [r14+0x10],0xffffffffffffffff",
            "mov BYTE PTR [r14+0xe9],bl",
            "or bl,BYTE PTR [r14+0xe8]",
        ]
        self.assertEqual(mute_fields(enumerate(rows)), dict(audio=0x16F0, hidden=0xE9))
        for i in range(len(rows)):
            with self.subTest(omitted=i), self.assertRaises(ValueError):
                mute_fields(enumerate(rows[:i] + rows[i + 1 :]))

    def test_process_reloads_one_receiver(self):
        def receivers(body):
            return process_receivers(list(enumerate(body)), 0x104)

        direct = ["mov rbx,rdi", "call 400000"]
        self.assertEqual(receivers(direct), ("rbx",) * 4)
        with self.assertRaises(ValueError):
            receivers(["mov r12,rdi", *direct])
        body = [
            "push rbp", "push r12", "push rbx", "sub rsp,0x28",
            "mov QWORD PTR [rsp+0x10],rdi",
            "mov r12,QWORD PTR [rsp+0x10]",
            "call 400000",
            "mov rbp,QWORD PTR [rsp+0x10]",
            "cmp BYTE PTR [rbp+0x105],0xff",
            "mov rbx,rbp",
            "mov rbx,QWORD PTR [rsp+0x10]",
            "movzx eax,BYTE PTR [rbx+0x105]",
            "mov rax,QWORD PTR [rsp+0x10]",
            "cmp BYTE PTR [rax+0x104],0x4",
        ]
        self.assertEqual(receivers(body), ("rbx", "rbp", "rax", "r12"))
        for i in (4, 5, 7, 10, 12):
            with self.subTest(wrong_slot=i), self.assertRaises(ValueError):
                receivers(body[:i] + [body[i].replace("0x10", "0x18")] + body[i + 1:])
        for ins in ("mov QWORD PTR [rsp+0x10],rax", "mov r15,rdi", "mov rbx,QWORD PTR [rsp+0x10]"):
            with self.subTest(extra=ins), self.assertRaises(ValueError):
                receivers(body[:5] + [ins] + body[5:])

    def test_image_return_is_not_the_host(self):
        def receiver(*payload):
            rows = [
                "mov r14,rsi",
                "mov rbx,rdi",
                "call 420000",
                "mov QWORD PTR [rbx],0x0",
                *payload,
                "mov QWORD PTR [rbx],0x1",
                "mov rax,rbx",
            ]
            return video_receiver(list(enumerate(rows)))

        load = "movups xmm0,XMMWORD PTR [rsp+0x18]"
        store = "movups XMMWORD PTR [rbx+0x8],xmm0"
        first = "mov QWORD PTR [rbx+0x8],rbp"
        last = "mov QWORD PTR [rbx+0x10],rax"
        self.assertEqual(receiver(first, "mov rax,QWORD PTR [rsp+0x20]", last), "r14")
        self.assertEqual(receiver(load, store), "r14")
        self.assertEqual(video_receiver([(0, "mov rbx,rdi"), (1, "call 420000")]), "rbx")
        for pair in (
            (first,),
            (last,),
            (store,),
            (load, store.replace("xmm0", "xmm1")),
            (load, store.replace("0x8", "0x10")),
        ):
            with self.subTest(pair=pair), self.assertRaises(ValueError):
                receiver(*pair)


if __name__ == "__main__":
    unittest.main()
