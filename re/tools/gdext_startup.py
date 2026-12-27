#!/usr/bin/env python3
"""Measure the P5 main-thread binding prefix without changing the normal player ledger.

Supply the four unstripped Linux release libraries and one imported client.
A fresh snapshot of that client is made for every comparison.
"""

import argparse
import shutil
from collections import Counter
from hashlib import sha256
from pathlib import Path

from godot_pair import pair
from hashmap_order_analysis import (
    FOLDED_DYN_TRAIT,
    FOLDED_METHOD_LOAD,
    expand_canonical,
    summarize_pair,
)
from hashmap_order_runner import run_traced
from hashmap_order_scenarios import resolve_selected_scenarios
from hashmap_order_static import static_check
from hashmap_order_truth import PLAYER_PREFIX

SCENARIO = "p5_client_screens"
PREFIX = {**PLAYER_PREFIX, "lazy": 33, "old-eager": 26}
STRING_CACHE = "<godot_ffi::string_cache::StringCache>::new"
STARTUP_SET = "<godot_ffi::StartupMessages as core::default::Default>::default"

CLASS_CACHE = "<godot_core::meta::class_id::ClassIdCache>::new"
REGISTER = "godot_core::registry::class::auto_register_classes"
SHARDS = f"godot_core::private::iterate_shards::<{REGISTER}::{{closure#0}}>"
LOADED_CLASS = (
    "<std::collections::hash::map::HashMap<godot_ffi::init_level::InitLevel, "
    "alloc::vec::Vec<godot_core::registry::class::LoadedClass>> "
    "as core::default::Default>::default"
)

# Names denote positions in the two traces. Folded symbols cannot establish
# the Rust type of an individual original call.
ORIGINAL = {
    "0x8bbfc2": "cache0",
    "0x8bc07b": "cache1",
    "0x8d3d16": "initialize",
    "0x8cc8e7": "load0",
    "0x8cc943": "load1",
    "0x8bdfed": "register",
    "0x8c61b8": "registry",
    "0x8be2da": "shard",
}
RELEASE = {
    (CLASS_CACHE, 0): "cache0",
    (CLASS_CACHE, 1): "cache1",
    ("godot_ffi::initialize", 0): "initialize",
    (FOLDED_METHOD_LOAD, 0): "load0",
    (FOLDED_METHOD_LOAD, 1): "load1",
    (REGISTER, 0): "register",
    (LOADED_CLASS, 0): "registry",
    (FOLDED_DYN_TRAIT, 0): "registry",
    (REGISTER, 1): "shard",
    (SHARDS, 0): "shard",
    (STRING_CACHE, 0): "string",
    (STARTUP_SET, 0): "messages",
}


def need(value, reason):
    if not value:
        raise ValueError(reason)


def player_profile(path):
    """Select the measured release from one image, never from the observed count."""
    from gdext_layout import cast_location, player_layout

    image = path.read_bytes()
    layout = player_layout(image, arch="x86_64")
    _, line = cast_location(image)
    profile = ("old-" if line == 449 else "") + layout.mode
    need(profile in PLAYER_PREFIX, f"unsupported strict player {profile} ({layout.sha256})")
    return profile


def binding_order(mode):
    lazy = mode.endswith("lazy")
    initial = ["load0", "load1"] * 2 if lazy else ["string"]
    table = (["load0", "load1"] if lazy else ["string"]) + ["register"]
    return (
        ["cache0", "cache1", "initialize"]
        + initial
        + ["register"]
        + ["registry"] * 3
        + table * 2
        + ["shard"] * 12
        + table
        + ([] if mode.startswith("old-") else ["messages"])
    )


def check_raw_prefix(events, release, mode):
    expected = binding_order(mode)
    seen = 0
    for e in events:
        if seen == len(expected):
            break
        need(
            e["ordinal"] == seen
            and e["phase"] == "pre_dlopen"
            and e["release"] == release
            and not e["polling_rx"]
            and e["ev"] is None
            and not e["resub"],
            "binding context",
        )
        # LLVM may coalesce the two TLS advances for one method table.
        need(
            e["delta"] == 1
            or (
                release
                and e["label"] == FOLDED_METHOD_LOAD
                and e["site_rank"] == 0
                and e["delta"] == 2
            ),
            "unexpected binding delta",
        )
        for sub in range(e["delta"]):
            lookup = (e["label"], e["site_rank"] + sub) if release else e["site"]
            tag = (RELEASE if release else ORIGINAL).get(lookup)
            need(
                seen < len(expected) and tag == expected[seen],
                f"binding site {seen}: {lookup}",
            )
            seen += 1
    need(seen == PREFIX[mode], "missing binding prefix")


def prefix_events(side, raw, count):
    expanded = expand_canonical(side, raw)
    need([n for n, *_ in expanded] == list(range(count + 212)), f"{side} TLS ordinals")
    need(
        [n for n, tag, _, _ in expanded if tag == "gdext_internal"]
        == list(range(count)),
        f"{side} binding prefix",
    )
    return expanded


def check_business(items):
    # The one iteration over the 19 subscriptions is unordered. All other
    # records, including the phase and polling flag, must match in sequence.
    block = [i for i, (_, tag, _, _) in enumerate(items) if tag.startswith("resub:")]
    need(block == list(range(120, 139)), f"unexpected resubscriptions {block}")
    return [item[1:] for item in items]


def check_pair(mode, original, rebuilt):
    row = summarize_pair(SCENARIO, original, rebuilt, strict_main=True)
    need(
        row["main_non_regex_biz"] == 140 and row["dev_diag_count"] == 0,
        "P5 business coverage",
    )
    o = original["ledgers"]["main"]["events"]
    r = rebuilt["ledgers"]["main"]["events"]
    check_raw_prefix(o, False, "old-lazy")
    check_raw_prefix(r, True, mode)
    count = PREFIX[mode]
    left = prefix_events("original", o, 32)
    right = prefix_events("rebuilt", r, count)
    if count == 32:
        need(left[:32] == right[:32], "startup phase drift")
    return compare_business(left[32:], right[count:])


def compare_business(left, right):
    a, b = check_business(left), check_business(right)
    need(a[:120] == b[:120] and a[139:] == b[139:], "ordered P5 business operations")
    need(Counter(a[120:139]) == Counter(b[120:139]), "P5 subscription set")
    return sum(x != y for x, y in zip(a[120:139], b[120:139], strict=True))


def measure(mode, spec, client, library):
    with pair(client, snapshot_client=True) as (stage, _, launch):
        root = launch[-1]
        binary = root / "libgw2_rebuild.so"
        shutil.copyfile(library, binary)
        digest = sha256(binary.read_bytes()).hexdigest()
        runs = [
            run_traced(
                side,
                spec.driver_cfg,
                root,
                stage,
                scenario_name=spec.name,
                pin_hash=spec.seed,
                pin_chacha=spec.chacha,
                bot_test=None,
                seed_campaign_save=spec.seed_campaign_save,
                seed_replay=spec.seed_replay,
                timeout_s=spec.timeout_s,
            )
            for side in ("original", "rebuilt")
        ]
        changed = check_pair(mode, *runs)
        print(
            f"{mode} {digest} binding=32/{PREFIX[mode]} ordered=193 resub=19 "
            f"permuted_positions={changed}",
            flush=True,
        )


def main():
    ap = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    ap.add_argument("--client", required=True, type=Path)
    for key in PREFIX:
        ap.add_argument("--" + key, required=True, action="append", type=Path)
    args = ap.parse_args()
    if not __debug__:
        ap.error("run without -O")
    static_check()
    (spec,) = resolve_selected_scenarios(SCENARIO)
    need(not spec.bot_inputs and not spec.allowed_polling_phases, "unexpected P5 setup")
    for mode in PREFIX:
        for library in getattr(args, mode.replace("-", "_")):
            measure(mode, spec, args.client, library)


if __name__ == "__main__":
    main()
