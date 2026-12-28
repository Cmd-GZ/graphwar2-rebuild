"""Synthetic ELF checks. No downloaded game or compiler is required."""

from pathlib import Path
import pickle
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import naming_android as na


class Image:
    def __init__(self, machine, code, relocations=()):
        self.em = machine
        self.code = code
        self.data = b"".join(
            struct.pack("<QQq", slot, sym << 32 | (1026 if machine == 183 else 7), 0)
            for slot, sym in relocations
        )

    def sec(self, name):
        if name == ".plt":
            return dict(addr=0x4000, size=len(self.code))
        if name == ".rela.plt":
            return dict(offset=0, size=len(self.data), entsize=24)

    def read(self, va, size):
        start = va - 0x4000
        return self.code[start:start + size]


def arm_stub(offset):
    # Page 0x3000, one before the stub. ldr scales the offset and add does not.
    return struct.pack("<4I", 0xf0fffff0, 0xf9400211 | offset // 8 << 10,
                       0x91000210 | offset << 10, 0xd61f0220)


class Plt(unittest.TestCase):
    names = ["", "one", "two"]
    slots = [(0x3020, 1), (0x3028, 2)]

    def test_resolver_size_and_reordered_slots(self):
        code = bytes(32) + arm_stub(40) + arm_stub(32)
        arm = Image(183, code, self.slots)
        self.assertEqual(na.plt_imports(arm, self.names), {0x4020: "two", 0x4030: "one"})
        x86 = bytes(16) + struct.pack("<2si10x", b"\xff\x25", 0x3020 - 0x4016)
        self.assertEqual(na.plt_imports(Image(62, x86, self.slots[:1]), self.names), {0x4010: "one"})

    def test_inconsistent_stubs_fail_closed(self):
        bad_add = bytearray(arm_stub(32))
        bad_add[9] ^= 0x20
        for bad in (arm_stub(40), arm_stub(48), bad_add, arm_stub(32)[:-1], bytes(16)):
            with self.subTest(stub=bad), self.assertRaises(ValueError):
                na.plt_imports(Image(183, bytes(32) + arm_stub(40) + bad, self.slots), self.names)
        for slots in (self.slots * 2, [(0x3020, 0)], [(0x3020, 3)]):
            with self.subTest(slots=slots), self.assertRaises(ValueError):
                na.plt_imports(Image(183, bytes(32) + arm_stub(32), slots), self.names)


class PageReferences(unittest.TestCase):
    @staticmethod
    def refs(*words):
        code = struct.pack(f"<{len(words)}I", *words)
        refs, _, _, n = na._collect_arm64(na.capstone_or_die(), Image(183, code), 0x4000, 0x4000 + len(code))
        if n != len(words):
            raise ValueError("incomplete disassembly")
        return refs

    def test_pc_relative_lands_once(self):
        # adr x0, .+8 / adr x0, .-8 / ldr x0, .+8
        self.assertEqual(self.refs(0x10000040, 0x10ffffc0, 0x58000040), {0x4008, 0x3ffc, 0x4010})

    def test_use_before_clobber(self):
        page = 0x90000000  # adrp x0, current page
        read = 0xf9400801  # ldr x1, [x0, #16]
        self.assertEqual(self.refs(page, 0xf9400400, read), {0x4008})  # ldr x0, [x0, #8]
        self.assertEqual(self.refs(page, 0x91400400, read), {0x5000})  # add x0, x0, #1, lsl #12
        self.assertEqual(self.refs(page, 0x52800000, read), set())  # mov w0, #0
        self.assertEqual(self.refs(page, 0x94000020, read), set())  # bl
        self.assertEqual(self.refs(page, 0xd63f0020, read), set())  # blr x1
        self.assertEqual(self.refs(page, 0xf8626801), set())  # ldr x1, [x0, x2]
        self.assertEqual(self.refs(page, read), {0x4010})


class FeatureCache(unittest.TestCase):
    def test_stale_and_truncated_entries(self):
        with TemporaryDirectory() as root, patch.object(na, "build_cache") as rebuild:
            path = Path(root) / "features.pkl"
            with patch.object(na, "CACHE", path), patch.object(na, "cache_key", return_value=("new",)):
                for raw in (b"", pickle.dumps({}), pickle.dumps({"cache_key": ("old",)})):
                    path.write_bytes(raw)
                    self.assertIs(na.load_cache(), rebuild.return_value)
                data = {"cache_key": ("new",)}
                path.write_bytes(pickle.dumps(data))
                self.assertEqual(na.load_cache(), data)
                self.assertEqual(rebuild.call_count, 3)


class DenominatorReport(unittest.TestCase):
    def test_show_changed_evidence_and_non_row_drift(self):
        import argparse
        from contextlib import redirect_stdout
        import io

        import global_triage as triage

        old = "android_addr\tverdict\tgame_loc\tlinux_pair\n0x5abc\tna:other\t" + "a," * 80 + "end\tK1\n"
        changed = old.replace("end\tK1", "next\tK2")
        with TemporaryDirectory() as root:
            path = Path(root) / "denom.tsv"
            path.write_text(old, encoding="utf-8")
            cases = (
                (old, 0, ("无需更新",)),
                (changed, 2, ("差异字段 2 处", "verdict 变化 0 条", "0x5abc", "game_loc", "next", "linux_pair")),
                (old.rstrip(), 2, ("文本", "差异行 1 条")),
            )
            for text, status, fields in cases:
                def render(args):
                    args.out_path.write(text)
                    return 0

                log = io.StringIO()
                with patch.object(triage, "DENOM_TSV", path), patch.object(triage, "cmd_denom_outside", render):
                    with redirect_stdout(log):
                        self.assertEqual(triage.cmd_denom_check_ledger(argparse.Namespace()), status)
                for field in fields:
                    self.assertIn(field, log.getvalue())
                self.assertEqual(path.read_text(encoding="utf-8"), old)
