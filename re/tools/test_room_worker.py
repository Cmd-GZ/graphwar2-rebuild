"""Portable checks for the room worker projections and the ARM page scanner."""

import csv
import json
from pathlib import Path
import struct
import sys
import unittest

import capstone as cs

sys.path.insert(0, str(Path(__file__).resolve().parent))
import room_worker_arm as arm
import room_worker_sites as sites
from room_writer_sites import operands
from room_registration_history import frame_aliases


class Worker(unittest.TestCase):
    def test_resume_uses_only_frame_aliases_that_reach_the_join(self):
        # Synthetic prologue and branch. Both paths see the same stack base.
        md = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        md.detail = True

        def aliases(branch, change):
            words = (
                0x910003FD,  # mov fp, sp
                0xD10203FF,  # sub sp, sp, #128
                0x9100A3F5,  # add x21, sp, #40
                branch,  # cbnz x0, join
                change,
                0xD503201F,  # join
            )
            ops = list(md.disasm(struct.pack("<6I", *words), 0x1000))
            return frame_aliases(ops, 5)

        same = {"x29": 128, "x21": 40}
        self.assertEqual(aliases(0xB5000040, 0xD503201F), same)
        # Return on the fallthrough arm. Its assignment cannot reach the join.
        self.assertEqual(aliases(0xB5000040, 0xD65F03C0), same)
        # A 32-bit write also invalidates the full register.
        self.assertEqual(aliases(0xB5000040, 0x52800015), {"x29": 128})
        self.assertEqual(aliases(0x14000002, 0x52800015), same)

    def test_page_reuse_stops_at_register_write_or_branch(self):
        md = cs.Cs(cs.CS_ARCH_ARM64, cs.CS_MODE_ARM)
        md.detail = True

        # Synthetic sequence: page in x8; x9 = x8+0x78; ...; x8 += 0x118.
        def refs(gap):
            ops = [
                0x90000008,
                0x91000109 | (0x78 << 10),
                gap,
                0x91000108 | (0x118 << 10),
                0x9100010A,
            ]
            code = struct.pack("<5I", *ops)
            return list(operands(list(md.disasm(code, 0x1000)), True))

        first = (0x1004, 0x1078)
        self.assertEqual(refs(0xD503201F), [first, (0x100C, 0x1118)])
        for gap in (0x52800028, 0x14000002, 0x94000002, 0xD65F03C0):
            self.assertEqual(refs(gap), [first])

    def test_worker_locations_and_strict_mode(self):
        with sites.TABLE.open(encoding="ascii") as f:
            records = list(csv.DictReader(f, delimiter="\t"))
        self.assertEqual(len(records), 41)
        self.assertEqual(len({(r["build"], r["arch"]) for r in records}), 41)
        self.assertEqual(sum(int(r["count"]) for r in records), 2464)
        for r in records:
            expected = sites.expected(r["build"], r["arch"], int(r["build"][1:3]) < 53)
            self.assertEqual(tuple(r["locations"].split()), expected)
            self.assertEqual(int(r["count"]), len(expected))
            self.assertEqual(r["name_check"] == "-", len(expected) == 50)
            self.assertEqual(r["connection_check"] == "-", len(expected) < 66)
        same, delta = sites.compare(sites.TARGET, True)
        self.assertEqual((same, delta), (66, {}))
        other = [sites.DELTAS.get(p, p) for p in sites.TARGET]
        self.assertEqual(sites.compare(other, False)[0], 61)
        with self.assertRaises(ValueError):
            sites.compare(other, True)
        other[0] = "219:18"
        with self.assertRaises(ValueError):
            sites.compare(other, False)

    def test_controlled_checks_are_distinguishable(self):
        rows = list(map(json.loads, arm.TABLE.read_text().splitlines()))
        self.assertEqual(len(rows), 11)
        self.assertEqual(sum(r["controlled"] is not None for r in rows), 3)
        for r, (case, cmd, times) in zip(rows, arm.SAMPLES, strict=True):
            self.assertEqual(
                (r["case"], r["message"].encode(), tuple(r["clock_ns"])),
                (case, cmd, times),
            )
            ops = r["operations"]
            expected_name = cmd.decode()[5:] if cmd.startswith(b"name_") else ""
            self.assertEqual(ops[-2:], [["poll", 0], ["name", 0, expected_name]])
            stop = ops.index(["stop", 0])
            self.assertEqual(
                ops[stop - 1 : stop + 4],
                [
                    ["try_recv", 0],
                    ["stop", 0],
                    ["try_recv", 0],
                    ["try_recv", 0],
                    ["clock", -1],
                ],
            )
            ticks = sum(op[0] == "tick" for op in ops)
            self.assertEqual(ticks, {"due": 1, "two_ticks": 2}.get(case, 0))
            remaining = (ticks + 1) * arm.TICK - times[-1]
            delay = [op for op in ops if op[0] == "delay"]
            sleep = [op for op in ops if op[0] == "sleep"]
            self.assertEqual(
                delay, [["delay", -1, 0, remaining]] if remaining >= 0 else []
            )
            self.assertEqual(
                sleep, [["sleep", -1, 0, remaining]] if remaining > 0 else []
            )
            current = arm.projection(r, "candidate")
            self.assertEqual(
                arm.projection(r, "baseline") != current, cmd.startswith(b"name_")
            )
            self.assertEqual(arm.projection(r, "early") != current, bool(delay))
            if r["controlled"]:
                self.assertEqual(current[1][-4:], [[0, 4], [4, 1]] * 2)
                self.assertEqual(current[2], (392, 75))
                self.assertEqual(arm.projection(r, "prefix")[2], (502, 73))
                self.assertEqual(arm.projection(r, "early")[2], (393, 75))


if __name__ == "__main__":
    unittest.main()
