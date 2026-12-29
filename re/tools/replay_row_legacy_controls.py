"""Reject ambiguous or wrong generic targets in a copy of the legacy call graph."""

import argparse
from pathlib import Path
from unittest.mock import patch

import replay_row_legacy as legacy
from player_machine import Machine


def controls(m):
    sites = legacy.LegacyReplay(m, row=True)
    process = m.one(legacy.SCREEN + "process")
    original = legacy.calls

    def reject(scope, expected):
        with scope:
            try:
                legacy.LegacyReplay(m, row=True)
            except AssertionError as error:
                if expected not in str(error):
                    raise
                print("rejected", expected)
                return
            raise AssertionError(("mutation accepted", expected))

    def redirect(old, new, caller=process):
        def calls(vm, pc):
            for src, after, dest in original(vm, pc):
                yield src, after, new if (pc, dest) == (caller, old) else dest

        return patch.object(legacy, "calls", calls)

    reject(patch.object(legacy, "rustc_196", return_value=False), "unverified legacy replay compiler")
    (label,) = [p for p, ty in sites.rtti.items() if ty == "Label"]
    reject(redirect(sites.node, label, sites.cyclic), "Node RTTI")
    reject(redirect(sites.lookup, None, sites.cyclic), legacy.LOOKUP)
    edges = {t for _, _, t in original(m, sites.lookup)}
    (convert,) = {pc for pc, name in m.symbols if pc in edges and name.endswith("::FromGodot::from_variant")}
    (raw,) = [pc for key, pc in sites.methods.items() if key.endswith("::ffi_from_variant")]
    reject(redirect(raw, None, convert), "::ffi_from_variant")
    reject(redirect(sites.modes[0], None), "row hash positions")
    setter = sites.methods["::Label>::set_text"]
    (other,) = {p for p, n in m.symbols if n.endswith("::Label::set_text")} - {setter}
    reject(redirect(setter, other), "expected &String setter")
    key = "::GraphwarButton" + legacy.CLASS + "::CLASS_ID"
    (wrong,) = {p for p, n in m.symbols if n.endswith("::Label" + legacy.CLASS + "::CLASS_ID")}
    shifted = [(wrong if n.endswith(key) else p, n) for p, n in m.symbols]
    reject(patch.object(m, "symbols", shifted), "GraphwarButton class")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", required=True, action="store_true")
    parser.add_argument("--player", required=True, type=Path)
    args = parser.parse_args()
    if not __debug__:
        parser.error("enable assertions")
    controls(Machine(args.player))
