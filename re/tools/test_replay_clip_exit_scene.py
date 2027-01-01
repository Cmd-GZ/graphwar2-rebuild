"""Negative controls for the offline parts of the Linux clip probe."""

import unittest
from unittest.mock import patch

from replay_clip_exit_scene import (
    check_master,
    current_tick_slot,
    late_receivers,
    mute_fields,
    process_receivers,
    switch_edges,
    video_receiver,
)


class ClipTraceTests(unittest.TestCase):
    def test_late_reload_requires_all_incoming_paths(self):
        rows = [
            "mov rbx,QWORD PTR [rsp+0x8]",
            "mov rdx,rbx",
            "nop",
            "mov rax,QWORD PTR [rdx+0xc8]",
            "cmp rax,0xffffffffffffffff",
            "movzx eax,BYTE PTR [rbx+0x105]",
            "cmp BYTE PTR [rbx+0x105],0xff",
            "jmp rcx",
            "cmp BYTE PTR [rbx+0x104],0x4",
            "movzx eax,BYTE PTR [rbx+0x104]",
            "cmp BYTE PTR [rbx+0x105],0x6",
        ]

        def inspect(body, targets):
            return late_receivers(
                list(enumerate(body)), {0: "rbx"}, {7: targets}, 0x104, 0xC8, "0xffffffffffffffff",
            )

        self.assertEqual(inspect(rows, [8, 9]), ("rbx", "rbx", "rbx", "rdx"))
        for j, op in (
            (1, "mov rdx,rdi"),
            (2, "call 420000"),
            (2, "xor edx,edx"),
            (2, "mov dl,0x0"),
            (2, "sub rsp,0x8"),
            (3, "mov rax,QWORD PTR [rdx+0xc0]"),
            (4, "cmp rax,0x0"),
            (8, "cmp BYTE PTR [rbx+0x104],0x5"),
            (9, "movzx eax,BYTE PTR [rcx+0x104]"),
            (10, "cmp BYTE PTR [rbx+0x105],0x7"),
        ):
            with self.subTest(replacement=op), self.assertRaises(ValueError):
                inspect(rows[:j] + [op] + rows[j + 1 :], [8, 9])
        for edges in ([], [8, 99], [9], [8, 3]):
            with self.subTest(edges=edges), self.assertRaises(ValueError):
                inspect(rows, edges)

    def test_root_saved_after_signal_loop(self):
        rows = [
            "push r13", "push rbx", "sub rsp,0x28", "mov r13,rdi",
            "je d", "xchg QWORD PTR [rip+0x10],rbx # a471c0 <pending>",
            "xor eax,eax", "bt rbx,r14", "setb al", "mov edi,DWORD PTR [r15+rax*4]",
            "call 400000", "add r14d,0xffffffff", "jb 6",
            "mov QWORD PTR [rsp+0x8],r13", "mov r13,QWORD PTR [rsp+0x8]",
            "mov rax,QWORD PTR [r13+0xc8]", "cmp rax,0xffffffffffffffff",
            "mov rbx,QWORD PTR [rsp+0x8]", "nop",
            "movzx eax,BYTE PTR [rbx+0x105]", "cmp BYTE PTR [rbx+0x105],0xff",
            "cmp BYTE PTR [rbx+0x104],0x4", "movzx eax,BYTE PTR [rbx+0x104]",
            "cmp BYTE PTR [rbx+0x105],0x6",
        ]

        def inspect(body):
            with patch("replay_clip_exit_scene.switch_edges", return_value={}):
                return process_receivers(
                    list(enumerate(body)), 0x104, "fake.so", 0xC8, "0xffffffffffffffff",
                )

        self.assertEqual(inspect(rows), ("rbx", "rbx", "rbx", "r13"))
        args = ["push r11", "push r10", "push rax", "push rbx", "call 500000", "add rsp,0x20"]
        self.assertEqual(inspect(rows[:17] + args + rows[17:]), ("rbx", "rbx", "rbx", "r13"))
        for extra in (
            args[1:], args[:-1], ["je 13", "push rax"], ["mov BYTE PTR [rsp+0xf],al"],
            ["mov DWORD PTR [rsp+0x7],eax"],
        ):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                inspect(rows[:17] + extra + rows[17:])
        for j, op in (
            (2, "sub rsp,0x8"),
            (4, "je e"),  # Reach the first reload without the spill.
            (4, "je 11"),  # Bypass the spill only for the late state reads.
            (5, "xchg QWORD PTR [rip+0x10],r13 # a471c0 <pending>"),
            (5, "mov r13d,0x0"),
            (8, "setb r13b"),
            (9, "mov edi,DWORD PTR [r15+rax*8]"),
            (12, "jb 7"),
            (13, "mov QWORD PTR [rsp+0x8],rbx"),
            (14, "mov QWORD PTR [rsp+0x8],rax"),
            (17, "mov rbx,QWORD PTR [rsp+0x10]"),
            (18, "xor ebx,ebx"),
        ):
            with self.subTest(replacement=op), self.assertRaises(ValueError):
                inspect(rows[:j] + [op] + rows[j + 1 :])

    def test_inlined_capture_borrows_both_targets_from_the_spilled_root(self):
        prefix = [
            "push r13", "push rbx", "sub rsp,0x48", "mov r13,rdi",
            "mov QWORD PTR [rsp+0x28],r13", "movups XMMWORD PTR [rsp+0x10],xmm0",
        ]
        arm = [
            "mov r13,QWORD PTR [rsp+0x28]", "cmp QWORD PTR [r13+0xc8],0xffffffffffffffff",
            "je {end}", "add r13,0xec", "call 400000", "cmp eax,DWORD PTR [r13+0x0]", "jae {end}",
        ]
        rows = prefix.copy()
        for _ in range(2):
            end = f"{len(rows) + len(arm):x}"
            rows.extend(op.format(end=end) for op in arm)
        rows.extend([
            "mov rbx,QWORD PTR [rsp+0x28]", "movzx eax,BYTE PTR [rbx+0x105]",
            "cmp BYTE PTR [rbx+0x105],0xff", "cmp BYTE PTR [rbx+0x104],0x4",
            "movzx eax,BYTE PTR [rbx+0x104]", "cmp BYTE PTR [rbx+0x105],0x6",
        ])

        def inspect(body):
            with patch("replay_clip_exit_scene.switch_edges", return_value={}):
                return process_receivers(
                    list(enumerate(body)), 0x104, "fake.so", 0xC8, "0xffffffffffffffff", 0xEC,
                )

        self.assertEqual(inspect(rows), ("rbx", "rbx", "rbx", "r13"))
        for j, op in (
            (5, "movups XMMWORD PTR [rsp+0x20],xmm0"),  # Cross the spill without naming it.
            (7, "cmp QWORD PTR [r13+0xc0],0xffffffffffffffff"),
            (8, "je a"),  # One edge bypasses the first addition.
            (9, "add r13,0xf0"),
            (11, "cmp eax,DWORD PTR [r13+0x4]"),
            (13, "nop"),  # Stale end-tick pointer in the second arm.
            (15, "jne 14"),
            (16, "xor r13d,r13d"),
            (17, "nop"),
            (19, "jl 14"),
        ):
            with self.subTest(replacement=op), self.assertRaises(ValueError):
                inspect(rows[:j] + [op] + rows[j + 1 :])

    def test_spilled_root_reused_for_state_after_both_borrows(self):
        rows = [
            "push r13", "push rbx", "sub rsp,0x48", "mov r13,rdi", "je 6", "nop",
            "mov QWORD PTR [rsp+0x28],r13",
        ]
        for _ in range(2):
            start = len(rows)
            rows.extend([
                "cmp QWORD PTR [r13+0xc8],0xffffffffffffffff", f"je {start + 10:x}",
                "add r13,0xec", "mov QWORD PTR [rsp+0x18],r13",
                f"call QWORD PTR [rip+{0x100 - start - 5:#x}] # 100",
                "cmp eax,DWORD PTR [r13+0x0]", f"jae {start + 8:x}", "nop",
                "mov r13,QWORD PTR [rsp+0x28]", "nop",
            ])
        rows.extend([
            "movzx eax,BYTE PTR [r13+0x105]", "cmp BYTE PTR [r13+0x105],0xff",
            "cmp BYTE PTR [r13+0x104],0x4", "movzx eax,BYTE PTR [r13+0x104]",
            "cmp BYTE PTR [r13+0x105],0x6",
        ])

        def inspect(body):
            with patch("replay_clip_exit_scene.switch_edges", return_value={}), \
                    patch("replay_clip_exit_scene.current_tick_slot", return_value=0x100):
                return process_receivers(
                    list(enumerate(body)), 0x104, "fake.so", 0xC8, "0xffffffffffffffff", 0xEC,
                )

        self.assertEqual(inspect(rows), ("r13",) * 4)
        for j, op in (
            (0, "push rax"), (3, "mov r13,rsi"), (4, "je 3"), (4, "je 7"),
            (5, "xor r13d,r13d"), (6, "mov QWORD PTR [rsp+0x28],rbx"),
            (8, "je b"), (9, "add r13,0xf0"), (10, "movups XMMWORD PTR [rsp+0x20],xmm0"),
            (11, "call QWORD PTR [rip+0xf3] # 100"), (13, "jae 10"),
            (15, "mov r13,QWORD PTR [rsp+0x18]"), (16, "mov r13b,0x1"),
            (17, "cmp QWORD PTR [r13+0xc0],0xffffffffffffffff"),
            (18, "je 15"), (19, "nop"), (21, "call QWORD PTR [rip+0xea] # 110"),
            (23, "jae 1b"), (25, "mov rbx,QWORD PTR [rsp+0x28]"), (26, "pop r13"),
            (27, "movzx eax,BYTE PTR [rbx+0x105]"), (29, "cmp BYTE PTR [rbx+0x104],0x4"),
        ):
            with self.subTest(index=j, replacement=op), self.assertRaises(ValueError):
                inspect(rows[:j] + [op] + rows[j + 1:])

    def test_spilled_root_and_distinct_end_tick_registers(self):
        rows = [
            "push rbp", "push r15", "push r14", "push rbx", "sub rsp,0x48",
            "mov rbp,rdi", "mov QWORD PTR [rsp+0x28],rbp",
        ]
        for reg in ("r15", "r14"):
            start = len(rows)
            rows.extend([
                "cmp QWORD PTR [rbp+0xc8],0xffffffffffffffff", f"je {start + 10:x}",
                "mov rax,rbp", "add rbp,0x180", f"lea {reg},[rax+0xec]", "nop",
                f"call QWORD PTR [rip+{0x100 - start - 7:#x}] # 100",
                f"cmp eax,DWORD PTR [{reg}]", f"jae {start + 9:x}",
                "mov rbp,QWORD PTR [rsp+0x28]",
            ])
        rows.extend([
            "mov rbx,QWORD PTR [rsp+0x28]", "movzx eax,BYTE PTR [rbx+0x105]",
            "cmp BYTE PTR [rbp+0x105],0xff", "mov rax,QWORD PTR [rsp+0x28]",
            "cmp BYTE PTR [rax+0x104],0x4", "movzx eax,BYTE PTR [rbx+0x104]",
            "cmp BYTE PTR [rbx+0x105],0x6",
        ])

        def inspect(body):
            with patch("replay_clip_exit_scene.switch_edges", return_value={}), \
                    patch("replay_clip_exit_scene.current_tick_slot", return_value=0x100):
                return process_receivers(
                    list(enumerate(body)), 0x104, "fake.so", 0xC8, "0xffffffffffffffff", 0xEC,
                )

        self.assertEqual(inspect(rows), ("rbx", "rbp", "rax", "rbp"))
        for j, op in (
            (0, "push rax"), (2, "push rdx"), (5, "mov rbp,rsi"),
            (6, "mov QWORD PTR [rsp+0x28],r13"), (8, "je b"),
            (9, "mov rax,rdi"), (10, "call 200"), (11, "lea r15,[rax+0xf0]"),
            (12, "mov r15d,0x1"), (13, "call QWORD PTR [rip+0xe3] # 100"),
            (14, "cmp eax,DWORD PTR [r14]"), (16, "nop"),
            (17, "cmp QWORD PTR [rbp+0xc0],0xffffffffffffffff"),
            (19, "mov rax,rbx"), (21, "lea r14,[rbp+0xec]"),
            (22, "movups XMMWORD PTR [rsp+0x20],xmm0"), (23, "call 200"),
            (24, "cmp eax,DWORD PTR [r15]"), (26, "mov rbp,QWORD PTR [rsp+0x30]"),
            (27, "mov rbx,QWORD PTR [rsp+0x18]"), (30, "mov rax,QWORD PTR [rsp+0x20]"),
        ):
            with self.subTest(index=j, replacement=op), self.assertRaises(ValueError):
                inspect(rows[:j] + [op] + rows[j + 1:])

    def test_recording_clock_must_have_one_relocated_slot(self):
        symbol = ("00008000 l F .text\t00000011 <app::VideoFrame as app::RecordingFrame>::current_tick\n")
        slot = "0000a000 R_X86_64_RELATIVE  *ABS*+0x00008000\n"

        def inspect(dump):
            with patch("replay_clip_exit_scene.subprocess.check_output", return_value=dump):
                return current_tick_slot("fake.so")

        self.assertEqual(inspect(symbol + slot), 0xA000)
        for dump in (slot, symbol, symbol + slot.replace("8000", "8100"),
                     symbol + slot + slot.replace("a000", "a008"), symbol + symbol.replace("8000", "8100") + slot):
            with self.subTest(dump=dump), self.assertRaises(ValueError):
                inspect(dump)

    def test_inline_capture_keeps_root_and_end_tick_in_separate_registers(self):
        rows = [
            "push r13", "push rbx", "sub rsp,0x48", "mov rbx,rdi",
            "je 7", "call 400000", "jb 5",
        ]
        for _ in range(2):
            end = f"{len(rows) + 8:x}"
            rows.extend([
                "cmp QWORD PTR [rbx+0xc8],0xffffffffffffffff", f"je {end}",
                "lea r13,[rbx+0xec]", "mov QWORD PTR [rsp+0x20],r13",
                f"call QWORD PTR [rip+{0x100 - len(rows) - 5:#x}] # 100",
                "cmp eax,DWORD PTR [r13+0x0]", f"jae {end}", "nop",
            ])
        rows.extend([
            "movzx eax,BYTE PTR [rbx+0x105]", "cmp BYTE PTR [rbx+0x105],0xff",
            "cmp BYTE PTR [rbx+0x104],0x4", "movzx eax,BYTE PTR [rbx+0x104]",
            "cmp BYTE PTR [rbx+0x105],0x6", "pop rbx", "ret", "mov rbx,rax",
        ])

        def inspect(body):
            with patch("replay_clip_exit_scene.switch_edges", return_value={}), \
                    patch("replay_clip_exit_scene.current_tick_slot", return_value=0x100):
                return process_receivers(
                    list(enumerate(body)), 0x104, "fake.so", 0xC8, "0xffffffffffffffff", 0xEC,
                )

        self.assertEqual(inspect(rows), ("rbx",) * 4)
        for j, op in (
            (0, "push rbp"), (1, "push rax"), (3, "mov rbx,rsi"),
            (4, "je 9"), (5, "xor ebx,ebx"), (6, "jb 3"), (7, "cmp QWORD PTR [rbx+0xc0],0xffffffffffffffff"),
            (8, "je b"), (8, "je 9"), (9, "lea r13,[rbx+0xf0]"), (10, "mov r13d,0x0"),
            (11, "call QWORD PTR [rip+0xf4] # 110"), (11, "call QWORD PTR [rip+0xf0] # 100"),
            (12, "cmp eax,DWORD PTR [r13+0x4]"), (14, "mov bl,0x0"),
            (15, "nop"), (16, "je 14"), (17, "nop"), (18, "xchg rbx,rax"),
            (19, "call 100"), (21, "jl 17"), (22, "pop rbx"), (25, "cmp BYTE PTR [r13+0x104],0x4"),
        ):
            with self.subTest(index=j, replacement=op), self.assertRaises(ValueError):
                inspect(rows[:j] + [op] + rows[j + 1:])

    def test_rbx_root_with_different_end_tick_registers(self):
        rows = ["push r15", "push r14", "push r13", "push rbx", "sub rsp,0x48", "mov rbx,rdi"]
        for reg in ("r15", "r14"):
            start = len(rows)
            end = f"{start + 8:x}"
            rows.extend([
                "cmp QWORD PTR [rbx+0xc8],0xffffffffffffffff", f"je {end}",
                f"lea {reg},[rbx+0xec]", f"mov QWORD PTR [rsp+0x20],{reg}",
                f"call QWORD PTR [rip+{0x100 - start - 5:#x}] # 100",
                f"cmp eax,DWORD PTR [{reg}]", f"jae {end}", "nop",
            ])
        rows.extend([
            "movzx eax,BYTE PTR [rbx+0x105]", "cmp BYTE PTR [rbx+0x105],0xff",
            "cmp BYTE PTR [rbx+0x104],0x4", "movzx eax,BYTE PTR [rbx+0x104]",
            "cmp BYTE PTR [rbx+0x105],0x6", "pop rbx", "ret",
        ])

        def inspect(body):
            with patch("replay_clip_exit_scene.switch_edges", return_value={}), \
                    patch("replay_clip_exit_scene.current_tick_slot", return_value=0x100):
                return process_receivers(
                    list(enumerate(body)), 0x104, "fake.so", 0xC8, "0xffffffffffffffff", 0xEC,
                )

        self.assertEqual(inspect(rows), ("rbx",) * 4)
        for j, op in (
            (0, "push r12"), (1, "push rbp"), (7, "je 9"), (8, "lea r14,[rbx+0xec]"),
            (9, "mov r15w,0x1"), (10, "call QWORD PTR [rip+0xf4] # 100"),
            (11, "cmp eax,DWORD PTR [r14]"), (12, "jb e"), (13, "mov ebx,edi"),
            (14, "nop"), (15, "je 11"), (16, "lea r14,[rbx+0xf0]"), (17, "xor r14b,r14b"),
            (19, "cmp eax,DWORD PTR [r13+0x0]"), (20, "jbe 16"),
        ):
            with self.subTest(index=j, replacement=op), self.assertRaises(ValueError):
                inspect(rows[:j] + [op] + rows[j + 1:])

    def test_signed_dispatch_needs_two_complete_tables(self):
        rows = []
        for base in (0x100, 0x200):
            rows.extend((
                f"lea rax,[rip+0x10] # {base:x} <table>",
                "movsxd rcx,DWORD PTR [rax+rcx*4]",
                "add rcx,rax",
                "jmp rcx",
            ))
        first = "100 fcffffff 04000000 08000000 0c000000\n110 fcffffff fcffffff fcffffff fcffffff"
        second = "200 fcffffff 04000000 08000000 0c000000\n210 10000000"

        def inspect(frame, a, b):
            with patch("replay_clip_exit_scene.subprocess.check_output", side_effect=[a, b]):
                return switch_edges(list(enumerate(frame)), "fake.so")

        self.assertEqual(inspect(rows, first, second), {
            3: [252, 260, 264, 268] + [252] * 4,
            7: [508, 516, 520, 524, 528],
        })
        for frame, a, b in (
            (rows[:-4], first, second),
            (rows, first, second.splitlines()[0]),
            (rows, first.replace("110 ", "114 "), second),
            (rows, first, second[:-1]),
            (rows[:2] + ["add rcx,rdx"] + rows[3:], first, second),
        ):
            with self.subTest(case=(frame, a, b)), self.assertRaises(ValueError):
                inspect(frame, a, b)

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

    def test_outlined_mute_checks_both_inputs_and_call(self):
        host = [
            "mov rbx,QWORD PTR [rdi+0x98]",
            "mov QWORD PTR [rbx+0x10],0xffffffffffffffff",
            "mov BYTE PTR [rbx+0x69],sil",
            "mov edi,DWORD PTR [rbx+0x68]",
            "movzx esi,sil",
            "call 123 <update_muted>",
            "inc QWORD PTR [rbx+0x10]",
        ]
        helper = [
            "mov ebx,esi", "mov ebp,edi",
            "mov DWORD PTR [rsp],ebp", "mov DWORD PTR [rsp+0x4],ebx",
            "mov ebp,DWORD PTR [rsp+0x4]", "mov r12d,DWORD PTR [rsp]",
            "xor r15d,r15d", "or bpl,r12b", "setne r15b",
            "mov esi,r14d", "mov edx,r15d", "call 900",
        ]

        def fields(h, u):
            return mute_fields(enumerate(h), list(enumerate(u, 0x123)))

        self.assertEqual(fields(host, helper), dict(audio=0x98, hidden=0x69))
        for rows in (host, helper):
            for i in range(len(rows)):
                bad = rows[:i] + rows[i + 1:]
                with self.subTest(row=rows[i]), self.assertRaises(ValueError):
                    fields(bad, helper) if rows is host else fields(host, bad)
        for index, value in ((3, "mov edi,DWORD PTR [rbx+0x67]"), (5, "call 124")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                fields(host[:index] + [value] + host[index + 1:], helper)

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
