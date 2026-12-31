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
