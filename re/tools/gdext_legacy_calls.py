"""Resolve legacy Rust 1.96 Godot specializations through actual x86-64 calls."""

from linux_oracle import _require as check
from player_machine import rustc_196


class LegacyCalls:
    def __init__(self, m):
        check(rustc_196(m.binary_file), "unverified legacy compiler")
        self.m = m
        self._targets = {}
        self._matches = {}

    def targets(self, pc):
        """Direct and relocated call destinations, retaining unknown slots in order."""
        if pc not in self._targets:
            from campaign_dispatch import calls

            self._targets[pc] = [t for _, _, t in calls(self.m, pc)]
        return self._targets[pc]

    def matching(self, end):
        if end not in self._matches:
            self._matches[end] = {p for p, n in self.m.symbols if n.endswith(end)}
        return self._matches[end]

    def hits(self, pc, end):
        sites = self.matching(end)
        return [t for t in self.targets(pc) if t in sites]

    def called(self, pc, end, count=1):
        sites = self.hits(pc, end)
        check(len(sites) == count and len(set(sites)) == 1, (hex(pc), end, sites))
        return sites[0]

    def class_id(self, pc, count=1):
        """Read the class from the GodotClass implementation called by this site."""
        suffix = " as godot_core::obj::traits::GodotClass>::class_id"
        target = self.called(pc, suffix, count)
        names = {n for p, n in self.m.symbols if p == target and n.endswith(suffix)}
        check(len(names) == 1, ("ambiguous Godot class", hex(target), names))
        return names.pop().removesuffix(suffix).split("::")[-1]
