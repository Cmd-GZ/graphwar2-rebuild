"""Check that legacy call resolution rejects mismatched profile and level operations."""

import argparse
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import campaign_dispatch as dispatch
from campaign_lifetime import LegacyCampaign
from gdext_legacy_calls import LegacyCalls
from linux_oracle import _require as check
from player_config_lifetime import CONFIG, LEGACY, legacy_profile
from player_machine import Machine, player_elf_machines


@contextmanager
def reject(label, expected):
    try:
        yield
    except AssertionError as e:
        if expected not in str(e):
            raise
        print("rejected", label)
        return
    raise AssertionError(("accepted", label))


def configuration(m):
    sites = legacy_profile(m)
    with patch.object(m, "symbols", list(reversed(m.symbols))):
        assert legacy_profile(m) == sites
    print(
        "accepted reversed names",
        {k: hex(v) for k, v in sites.items() if k != "rtti"},
        {k: hex(v) for k, v in sites["rtti"].items()},
    )
    with patch.object(m, "symbols", [*m.symbols, (sites["new"], CONFIG + "new")]):
        with reject("mixed name families", "mixed config symbols"):
            legacy_profile(m)
    with patch.object(m, "symbols", [s for s in m.symbols if s[1] != LEGACY + "new"]):
        with reject("missing constructor", "missing symbol"):
            legacy_profile(m)

    def other(key, suffix):
        [dst] = {p for p, n in m.symbols if n.endswith(suffix) and p != sites[key]}
        return dst

    calls = dispatch.calls

    def swapped(a, b):
        def alt(m, pc):
            for start, after, dst in calls(m, pc):
                yield start, after, b if dst == a else a if dst == b else dst

        return patch.object(dispatch, "calls", alt)

    for key, suffix in (
        ("open", "::FileAccess::open"),
        ("store", "::FileAccess::store_string"),
    ):
        with swapped(sites[key], other(key, suffix)):
            with reject("wrong AsArg for " + key, "legacy config argument"):
                legacy_profile(m)
    for key in ("Os", "RefCounted"):
        with swapped(sites["rtti"][key], sites["rtti"]["FileAccess"]):
            with reject(
                "wrong FileAccess RTTI for " + key, "legacy config RTTI owners"
            ):
                legacy_profile(m)

    with swapped(sites["load"], 0):
        with reject("constructor lost load", LEGACY + "load"):
            legacy_profile(m)
    with swapped(sites["reserve"], 0):
        with reject("lost growth", "reserve::do_reserve_and_handle"):
            legacy_profile(m)
    print("PASS 8 rejected controls")


def campaign(m):
    view = LegacyCampaign(m)
    sites = LegacyCalls(m)
    get = m.pick("::GraphwarCampaignControl::get_current_level")
    save = m.pick("::GraphwarCampaignControl::save_current_level")
    show = m.pick("::GraphwarCampaignControl::show_hide_campaign_levels")
    parse = m.pick("::GraphwarCampaignControl::get_level_as_int")
    open_ = sites.called(get, "::FileAccess::open")
    store = sites.called(save, "::FileAccess::store_string")
    (other_open,) = sites.matching("::FileAccess::open") - {open_}
    (other_store,) = sites.matching("::FileAccess::store_string") - {store}
    lookup = sites.called(show, "::GraphwarNodes::get_node_by_name")
    rec = sites.called(lookup, "::GraphwarNodes::get_node_by_name_rec")
    cast = sites.called(rec, "::Gd<T>::owned_cast")
    file_check = view.pick("::FileAccess>>::check_rtti")
    release = view.pick("::RefCounted>>::check_rtti")
    button_check = view.pick("::Button>>::check_rtti")
    node = view.pick("::Node>>::check_rtti")
    suffix = " as godot_core::obj::traits::GodotClass>::class_id"
    node_id = sites.called(node, suffix)
    button = sites.called(cast, suffix)
    check(button == sites.called(button_check, suffix))
    check(len(m.symbols) < len(view.symbols))
    print(
        "entries",
        *map(hex, [get, save, show, parse, open_, store, lookup, rec, cast, release]),
    )
    targets = sites.targets
    for pc, old, new, reason in [
        (save, parse, None, "campaign parse"),
        (save, show, None, "campaign show"),
        (get, open_, other_open, "campaign open"),
        (save, store, other_store, "campaign argument"),
        (get, file_check, release, "campaign RTTI type"),
        (save, release, file_check, "campaign RTTI type"),
        (cast, button, node_id, "campaign lookup cast"),
        (rec, rec, None, "campaign node recursion"),
        (show, button_check, None, "missing campaign RTTI"),
    ]:

        def mutate(self, at):
            out = targets(at)
            return [new if t == old else t for t in out] if at == pc else out

        with (
            patch.object(LegacyCalls, "targets", mutate),
            reject((hex(pc), reason), reason),
        ):
            LegacyCampaign(m)
    LegacyCampaign(m)
    print("PASS 9 legacy controls")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--check", required=True, action="store_true")
    ap.add_argument("--player", type=Path, action="append", required=True)
    opts = ap.parse_args()
    if not __debug__ or set(player_elf_machines(opts.player).values()) != {62}:
        ap.error("legacy x86-64 Linux libraries and assertions required")
    for path in opts.player:
        image = Machine(path)
        configuration(image)
        campaign(image)
