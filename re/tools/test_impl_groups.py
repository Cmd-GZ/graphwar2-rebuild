"""Reject ambiguous or indirect symbol shapes without requiring a release."""

import unittest
from unittest.mock import patch

import impl_groups as ig
from linux_history_names import Symbol


class DirectMethods(unittest.TestCase):
    key = ("graphwar_backend", "Owner", "tick")
    name = "<sample::graphwar_backend::Owner>::tick"

    @staticmethod
    def symbol(mark="Ms0_"):
        return f"_RNv{mark}NtCs7_6sample16graphwar_backendNtB4_5Owner4tick"

    def test_full_symbol_required(self):
        for mark in ("M", "Ms_", "Ms0_", "MsA5_"):
            self.assertEqual(ig.mark(self.symbol(mark), "sample", self.key), mark)
        raw = self.symbol()
        for bad in (
            raw + ".llvm.23",
            self.symbol("X"),
            self.symbol("Ms1"),
            raw.replace("16graph", "10graph"),
            raw.replace("NtB", "NtC"),
            raw.replace("Owner", "Other"),
            raw.replace("tick", "tock"),
        ):
            self.assertIsNone(ig.mark(bad, "sample", self.key), bad)

    def parse(self, names, listing):
        items = [(16 * i, 0, "FUNC", self.symbol()) for i, _ in enumerate(names, 1)]
        symbols = [Symbol(*item[:3], name) for item, name in zip(items, names)]
        with (
            patch.object(ig, "demangle", return_value=symbols),
            patch.object(ig.subprocess, "check_output", return_value="\n".join(names)),
        ):
            return ig.methods(items, listing, "sample")

    def test_reject_alias_clone_and_duplicate(self):
        listing = "10 T first\n"
        self.assertEqual(self.parse([self.name], listing), {self.key: ("Ms0_", 16)})
        with self.assertRaisesRegex(ValueError, "no direct"):
            self.parse([self.name], listing + "10 t alias\n")
        for suffix in ("", ".cold", ".llvm.2", "::<u32>"):
            with self.assertRaisesRegex(ValueError, "no direct"):
                self.parse([self.name, self.name + suffix], listing + "20 t second\n")

    def test_no_implicit_orphan_address(self):
        with self.assertRaisesRegex(ValueError, "missing code"):
            self.parse([self.name], "20 T other\n")


class Batch3Plan(unittest.TestCase):
    def build_tables(self):
        before, after, mac = {}, {}, {}
        idx = 1
        for _ in range(ig.BATCH3.retained):
            key = ("kept_mod", "Kept", f"m{idx}")
            before[key] = after[key] = mac[key] = ("M", idx)
            idx += 1
        for _ in range(ig.BATCH3.unmatched):
            key = ("rem_mod", "Rem", f"m{idx}")
            before[key] = after[key] = ("Ms_", idx)
            mac[key] = ("M", idx)
            idx += 1
        for (owner, old, new), count in sorted(ig.BATCH3.changes.items()):
            for j in range(count):
                key = ("chg_mod", owner, f"m{idx}_{j}")
                before[key] = (old, idx)
                after[key] = mac[key] = (new, idx)
                idx += 1
        for (owner, old, new), methods in sorted(ig.BATCH3.extra.items()):
            for method in sorted(methods):
                key = ("ext_mod", owner, method)
                before[key] = (old, idx)
                after[key] = (new, idx)
                idx += 1
        while len(before) < ig.BATCH3.direct:
            key = ("only_mod", "Only", f"m{idx}")
            before[key] = after[key] = ("M", idx)
            idx += 1
        return {("m60", "x86_64"): mac, ("m60", "arm64"): dict(mac)}, before, after

    def test_batch3_compare_and_negative_controls(self):
        refs, before, after = self.build_tables()
        aligned, status = ig.compare(refs, before, after, ig.BATCH3)
        self.assertEqual(aligned, ig.BATCH3.changes)
        self.assertEqual(status, {(True, True): 243, (False, True): 38, (False, False): 39})
        ig.controls(refs, before, after, ig.BATCH3)

    def test_batch3_rejects_extra_drift_and_wrong_totals(self):
        refs, before, after = self.build_tables()
        extra_key = ("ext_mod", "BrokerFailure", "report")
        bad_extra = dict(after)
        bad_extra[extra_key] = before[extra_key]
        with self.assertRaisesRegex(ValueError, "changed groups"):
            ig.compare(refs, before, bad_extra, ig.BATCH3)
        short_before = dict(before)
        short_after = dict(after)
        drop_key = next(k for k in before if k[0] == "only_mod")
        del short_before[drop_key]
        del short_after[drop_key]
        with self.assertRaisesRegex(ValueError, "changed direct method set"):
            ig.compare(refs, short_before, short_after, ig.BATCH3)
