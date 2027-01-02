#!/usr/bin/env python3
"""Standalone C-44 impl-block & 5-platform exported method order audit.

Covers two verification targets:
1. C-44 impl-block macro-offset accounting across the five owned modules
   (`effect_drawer`, `entity_drawer`, `graphwar_setup_control`,
   `graphwar_root_node`, `graphwar_button`):
   - Proves exact Rust 1.96/1.99 two-phase disambiguator math:
     all active top-level plain `impl` blocks first, then `#[derive(...)]` and
     `#[godot_api]` proc-macro expansions in source declaration order.
   - Verifies exact 0-shift alignment for `effect_drawer` (`1/1` key:
     `step_effect = Msc_`, `CLASS_ID = Xs1_`, `EffectData::new = Ms0_`),
     `entity_drawer` (`7/7` keys: `Msa_`, `CLASS_ID = Xs_`, `STORAGE = Msc_`),
     and `graphwar_button` (`3/3` keys: `Msc_`, `CLASS_ID = Xs_`).
   - Proves exact structural boundaries for the remaining 16/345 keys:
     `graphwar_setup_control` (10 keys, blocked by 5 cross-module foreign
     inherent impls actively called in `player-build`) and `graphwar_root_node`
     (6 keys, blocked by dual-mode shared-seam trait impls plus Mac 2.0.60's
     pre-class `clap::Parser` `Args` expansion).
2. HANDOVER §1 exported/ClassDB/virtual/inherent method order for
   `GraphwarSetupControl`, `GraphwarRootNode`, and `GraphwarButton` across all
   five original 2.0.60 binaries (Linux x86_64, macOS x86_64, macOS arm64,
   Android arm64, Windows x64) versus source and compiled `player-build` `.so`.

Design invariants:
- Strictly `python3 -O -B`-safe (zero bare `assert` statements).
- Worktree-safe reference resolution via `ref_paths.resolve_reference_dir`.
- Includes `--negative` tamper controls that must reject every injected defect.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path
from typing import Any, Sequence

TOOLS_DIR = Path(__file__).resolve().parent
RE_DIR = TOOLS_DIR.parent
REPO_ROOT = RE_DIR.parent
if str(TOOLS_DIR) not in sys.path:
    sys.path.insert(0, str(TOOLS_DIR))

import arm64_sym  # noqa: E402
import g02_reverse_wrapper_audit as g02  # noqa: E402
import gdext_method_order as gmo  # noqa: E402
import godot_registration_order as gro  # noqa: E402
import impl_groups as ig  # noqa: E402
import macos_symbols  # noqa: E402
import win_names  # noqa: E402
from impl_godot_ordinals import class_marks, ordinal  # noqa: E402
from ref_paths import resolve_reference_dir  # noqa: E402

LINUX_ORIG_SHA256 = "9a53811518e74b7575c1b9dd1f21cdd1f4f015bfdcd8eaeee4dfdf0bcabed187"
ANDROID_ORIG_SHA256 = "8a612e954a030f86184667e88ec25797c9af538c2ab28b63549fe2b46b9554df"
WINDOWS_ORIG_SHA256 = "ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8"

EXPORT_SPECS: dict[str, dict[str, Any]] = {
    "graphwar_setup_control": {
        "class": "GraphwarSetupControl",
        "base_trait": "IControl",
        "exported_methods": (
            "on_text_change",
            "on_visibility_change",
            "force_title_update",
            "on_chat_submitted",
        ),
        "exported_properties": (),
        "exported_accessors": (),
        "virtual_methods": ("init", "ready", "process"),
        "mac_inherent_count": 11,
        "android_inherent_count": 11,
        "windows_inherent_count": 11,
        "rel_method_offset": 11,
        "rel_storage_offset": 13,
    },
    "graphwar_root_node": {
        "class": "GraphwarRootNode",
        "base_trait": "INode",
        "exported_methods": (
            "request_permissions_result",
            "purchase_confirmed",
            "purchase_pending",
            "purchase_denied",
            "log",
        ),
        "exported_properties": (),
        "exported_accessors": (),
        "virtual_methods": ("init", "ready", "process"),
        "mac_inherent_count": 10,
        "android_inherent_count": 10,
        "windows_inherent_count": 13,
        "rel_method_offset": 9,
        "rel_storage_offset": 11,
    },
    "graphwar_button": {
        "class": "GraphwarButton",
        "base_trait": "IButton",
        "exported_methods": ("pressed", "button_up", "button_down"),
        "exported_properties": ("input_text", "long_press_input_text"),
        "exported_accessors": (
            "get_input_text",
            "set_input_text",
            "get_long_press_input_text",
            "set_long_press_input_text",
        ),
        "virtual_methods": ("init", "ready", "process"),
        "mac_inherent_count": 3,
        "android_inherent_count": 3,
        "windows_inherent_count": 4,
        "rel_method_offset": 13,
        "rel_storage_offset": 15,
    },
}

C44_MODULE_SPECS: dict[str, dict[str, Any]] = {
    "effect_drawer": {
        "owner": "EffectDrawer",
        "status": "aligned",
        "keys_in_module": 1,
        "mac_class_ord": 3,
        "mac_class_mark": "Xs1_",
        "mac_method_ord": 14,
        "mac_method_mark": "Msc_",
        "mac_storage_ord": 15,
        "mac_storage_mark": "Msd_",
        "rel_method_offset": 11,
        "expected_plain_impls": 3,
        "expected_pre_derives": 0,
        "expected_between_derives": 0,
        "effect_data_new_ord": 2,
        "effect_data_new_mark": "Ms0_",
    },
    "entity_drawer": {
        "owner": "EntityDrawer",
        "status": "aligned",
        "keys_in_module": 7,
        "mac_class_ord": 1,
        "mac_class_mark": "Xs_",
        "mac_method_ord": 12,
        "mac_method_mark": "Msa_",
        "mac_storage_ord": 14,
        "mac_storage_mark": "Msc_",
        "rel_method_offset": 11,
        "expected_plain_impls": 1,
        "expected_pre_derives": 0,
        "expected_between_derives": 0,
    },
    "graphwar_button": {
        "owner": "GraphwarButton",
        "status": "aligned",
        "keys_in_module": 3,
        "mac_class_ord": 1,
        "mac_class_mark": "Xs_",
        "mac_method_ord": 14,
        "mac_method_mark": "Msc_",
        "mac_storage_ord": 16,
        "mac_storage_mark": "Mse_",
        "rel_method_offset": 13,
        "expected_plain_impls": 1,
        "expected_pre_derives": 0,
        "expected_between_derives": 0,
    },
    "graphwar_setup_control": {
        "owner": "GraphwarSetupControl",
        "status": "bounded-foreign-impls",
        "keys_in_module": 10,
        "mac_class_ord": 1,
        "mac_class_mark": "Xs_",
        "mac_method_ord": 12,
        "mac_method_mark": "Msa_",
        "mac_storage_ord": 14,
        "mac_storage_mark": "Msc_",
        "rel_method_offset": 11,
        "expected_plain_impls": 6,
        "expected_pre_derives": 7,
        "expected_between_derives": 0,
    },
    "graphwar_root_node": {
        "owner": "GraphwarRootNode",
        "status": "bounded-dual-mode-seam",
        "keys_in_module": 6,
        "mac_class_ord": 7,
        "mac_class_mark": "Xs5_",
        "mac_method_ord": 16,
        "mac_method_mark": "Mse_",
        "mac_storage_ord": 18,
        "mac_storage_mark": "Msg_",
        "rel_method_offset": 9,
        "expected_plain_impls": 19,
        "expected_pre_derives": 44,
        "expected_between_derives": 0,
    },
}

SETUP_FOREIGN_IMPL_CALLSITES: tuple[tuple[str, str, str], ...] = (
    ("TimeMode", "src/graphwar_texture_loader.rs", "TimeMode::ALL"),
    ("AxisMode", "src/graphwar_plane.rs", "axis_mode.as_u8()"),
    ("FunctionMode", "src/graphwar_play_screen_control.rs", "function_mode.as_u8()"),
    ("TurnMode", "src/graphwar_texture_loader.rs", "TurnMode::ALL"),
    ("ChatIconState", "src/graphwar_texture_loader.rs", "ChatTextures::ALL"),
)

ROOT_IRREDUCIBLE_SEAM_TRAITS: tuple[str, ...] = (
    "GameStateTransitionHost for GraphwarRootNode",
    "MediaPathHost for Rc<RefCell<GraphwarLogger>>",
    "MediaCaptureHost for GraphwarRootNode",
    "CommandBusHost for GraphwarRootNode",
)


class AuditError(ValueError):
    """Raised whenever a C-44 or exported-method-order invariant fails."""


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AuditError(message)


def _mac_slice_path(ref_dir: Path, arch: str) -> Path:
    path = ref_dir / "macos" / f"libgraphwarrust-{arch}.dylib"
    require(path.is_file(), f"missing macOS 2.0.60 slice: {path}")
    return path


def _nm_defined(path: Path) -> str:
    return subprocess.check_output(["llvm-nm", "--defined-only", str(path)], text=True)


def _extract_mac_v0_methods_and_classes(
    ref_dir: Path,
) -> tuple[dict[tuple[str, str, str], tuple[str, int]], dict[tuple[str, str], tuple[str, str]], dict[str, str]]:
    per_arch_methods: dict[str, dict[tuple[str, str, str], tuple[str, int]]] = {}
    per_arch_classes: dict[str, dict[tuple[str, str], tuple[str, str]]] = {}
    listings: dict[str, str] = {}
    for arch in ("x86_64", "arm64"):
        p = _mac_slice_path(ref_dir, arch)
        listing = _nm_defined(p)
        listings[arch] = listing
        raw = re.findall(r"^([0-9a-fA-F]+) [tT] _?(_R\S*graphwarrust\S*)$", listing, re.M)
        entries = [(int(a, 16), 0, "FUNC", name) for a, name in raw]
        per_arch_methods[arch] = ig.methods(entries, listing, "graphwarrust")
        per_arch_classes[arch] = class_marks(listing, "graphwarrust")
    require(
        per_arch_classes["x86_64"] == per_arch_classes["arm64"],
        "macOS x86_64 and arm64 CLASS_ID/STORAGE anchors disagree",
    )
    common = per_arch_methods["x86_64"].keys() & per_arch_methods["arm64"].keys()
    for key in common:
        require(
            per_arch_methods["x86_64"][key][0] == per_arch_methods["arm64"][key][0],
            f"macOS x86_64/arm64 method mark disagreement for {key}",
        )
    shared_methods = {k: per_arch_methods["x86_64"][k] for k in common}
    return shared_methods, per_arch_classes["x86_64"], listings


def _extract_mac_root_args_ordinals(listing: str) -> dict[str, tuple[int, str]]:
    """Verify Mac 2.0.60 `<Args as clap_builder::derive::*>` ordinals precede GraphwarRootNode."""
    pat = re.compile(
        r"([X](?:s[0-9a-zA-Z]*_)?)NtCs[0-9a-zA-Z]+_12graphwarrust18graphwar_root_node"
        r"NtB[0-9a-zA-Z]*_4ArgsNtNtCs[0-9a-zA-Z]+_12clap_builder6derive(\d+)([A-Za-z]+)"
    )
    found: dict[str, tuple[int, str]] = {}
    for ln in listing.splitlines():
        if "18graphwar_root_node" not in ln or "4Args" not in ln or "clap_builder" not in ln:
            continue
        m = pat.search(ln)
        if m:
            mark, tlen, tname = m.groups()
            if int(tlen) == len(tname):
                found[tname] = (ordinal(mark), mark)
    return found


def _extract_effect_drawer_labels(listing: str, crate: str) -> dict[str, str]:
    """Extract all 8 EffectDrawer + EffectData::new v0 marks from a symbol listing."""
    cls, storage = class_marks(listing, crate)[("effect_drawer", "EffectDrawer")]
    mod_tag = ig.field(crate) + ig.field("effect_drawer")
    out: dict[str, str] = {"class": cls, "storage": storage}
    for ln in listing.splitlines():
        parts = ln.split()
        if len(parts) < 3 or parts[1] not in ("t", "T"):
            continue
        raw = parts[2]
        if raw.startswith("__R"):
            raw = raw[1:]
        if "13effect_drawer" not in raw:
            continue
        if "10EffectData3new" in raw:
            m = re.match(
                r"_RI?Nv(M(?:s[0-9a-zA-Z]*_)?)NtCs[0-9a-zA-Z]+_"
                + mod_tag
                + r"NtB[0-9a-zA-Z]*_10EffectData3new",
                raw,
            )
            if m:
                out["EffectData::new"] = m.group(1)
        elif "22remove_expired_effects" in raw and "9hashbrown3map" in raw:
            m = re.search(
                r"6retainNCNv(M(?:s[0-9a-zA-Z]*_)?)(?:Nt)?(B[0-9a-zA-Z]*_)Nt\2?12EffectDrawer22remove_expired_effects0",
                raw,
            )
            if m:
                out["remove_expired_effects"] = m.group(1)
        else:
            m = re.search(
                r"([MX](?:s[0-9a-zA-Z]*_)?)NtCs[0-9a-zA-Z]+_"
                + mod_tag
                + r"NtB[0-9a-zA-Z]*_12EffectDrawer(.+)",
                raw,
            )
            if not m:
                continue
            mark, tail = m.groups()
            if tail.startswith("11step_effect"):
                out["step_effect"] = mark
            elif tail.startswith("15add_new_effects"):
                out["add_new_effects"] = mark
            elif "22ImplementsGodotVirtual14___virtual_call" in tail:
                out["virtual"] = mark
            elif "8IControl5ready" in tail:
                out["ready"] = mark
    return out


def _extract_entity_drawer_labels(listing: str, crate: str) -> dict[str, str]:
    """Extract EntityDrawer anchor, direct method, and retain-closure v0 marks."""
    cls, storage = class_marks(listing, crate)[("entity_drawer", "EntityDrawer")]
    path = (
        r"([MX](?:s[0-9a-zA-Z]*_)?)NtCs[0-9a-zA-Z]+_"
        + ig.field(crate)
        + ig.field("entity_drawer")
        + r"NtB[0-9a-zA-Z]*_12EntityDrawer"
    )
    direct = re.compile(r"_RNv(Nv)?" + path + r"(.+)")
    retain = re.compile(
        r"_RINv\S*9hashbrown3map\S*6retainNCNv" + path + r"(\w+)0EB[0-9A-Za-z]*_"
    )
    wanted_methods = {
        ig.field(name): name
        for name in (
            "update_sprite",
            "update_name_label",
            "draw_offset_triangle",
            "get_entity_skin_sprite",
            "get_entity_face_sprite",
            "get_entity_hat_sprite",
            "get_entity_name_label",
        )
    }
    wanted_removals = {
        ig.field(name): name
        for name in ("remove_sprites_from_hashmap", "remove_labels_from_hashmap")
    }
    out: dict[str, str] = {"class": cls, "storage": storage}
    for ln in listing.splitlines():
        parts = ln.split()
        if len(parts) < 3 or parts[1] not in ("t", "T"):
            continue
        raw = parts[2]
        if raw.startswith("__R"):
            raw = raw[1:]
        if "13entity_drawer" not in raw:
            continue
        mr = retain.fullmatch(raw)
        if mr and mr.group(2) in wanted_removals:
            out[wanted_removals[mr.group(2)]] = mr.group(1)
            continue
        md = direct.fullmatch(raw)
        if md:
            nested, mark, tail = md.groups()
            if nested and "22ImplementsGodotVirtual14___virtual_call" in tail:
                out["virtual"] = mark
            elif not nested:
                if tail.endswith("8IControl5ready"):
                    out["ready"] = mark
                elif tail in wanted_methods:
                    out[wanted_methods[tail]] = mark
    return out


# ---------------------------------------------------------------------------
# Part 1: C-44 impl-block & macro-offset source + binary audit
# ---------------------------------------------------------------------------

def analyze_c44_module_source(repo_root: Path, mod: str, spec: dict[str, Any]) -> dict[str, Any]:
    src = (repo_root / "src" / f"{mod}.rs").read_text(encoding="utf-8")
    items = g02.parse_module_items(mod, src)
    owner = spec["owner"]

    godot_structs = [
        it
        for it in items
        if it.kind == "struct"
        and it.name == owner
        and it.active_player
        and "GodotClass" in it.derives
    ]
    require(
        len(godot_structs) == 1,
        f"expected 1 player-active #[derive(GodotClass)] struct {owner} in {mod}.rs, found {len(godot_structs)}",
    )
    class_line = godot_structs[0].line

    godot_api_inherent = [
        it
        for it in items
        if it.kind == "impl"
        and it.active_player
        and it.is_godot_api
        and not it.is_trait_impl
        and it.owner == owner
    ]
    require(
        len(godot_api_inherent) == 1,
        f"expected 1 player-active #[godot_api] inherent impl {owner} in {mod}.rs, found {len(godot_api_inherent)}",
    )
    api_line = godot_api_inherent[0].line

    plain_impls = [
        it
        for it in items
        if it.kind == "impl" and it.active_player and not it.is_godot_api
    ]

    pre_class_derives = [
        it
        for it in items
        if it.kind in ("struct", "enum")
        and it.active_player
        and it.line < class_line
        and it.derives
    ]
    between_derives = [
        it
        for it in items
        if it.kind in ("struct", "enum")
        and it.active_player
        and class_line < it.line < api_line
        and it.derives
    ]

    pre_derive_cnt = sum(g02.derive_impl_count_rust196(it.derives) for it in pre_class_derives)
    between_derive_cnt = sum(g02.derive_impl_count_rust196(it.derives) for it in between_derives)
    pred_class_ord = len(plain_impls) + pre_derive_cnt
    pred_method_ord = pred_class_ord + spec["rel_method_offset"] + between_derive_cnt

    result: dict[str, Any] = {
        "module": mod,
        "owner": owner,
        "status": spec["status"],
        "keys_in_module": spec["keys_in_module"],
        "class_line": class_line,
        "godot_api_line": api_line,
        "plain_impl_count": len(plain_impls),
        "plain_impl_labels": [it.name for it in plain_impls],
        "pre_class_derive_impls": pre_derive_cnt,
        "between_class_and_api_derive_impls": between_derive_cnt,
        "predicted_class_ord": pred_class_ord,
        "predicted_method_ord": pred_method_ord,
        "mac_class_ord": spec["mac_class_ord"],
        "mac_method_ord": spec["mac_method_ord"],
        "class_shift_vs_mac": pred_class_ord - spec["mac_class_ord"],
        "method_shift_vs_mac": pred_method_ord - spec["mac_method_ord"],
    }

    if mod == "effect_drawer":
        data_indices = [idx for idx, it in enumerate(plain_impls) if not it.is_trait_impl and it.owner == "EffectData"]
        require(
            data_indices == [spec["effect_data_new_ord"]],
            f"effect_drawer EffectData plain-impl ordinal {data_indices} != expected [{spec['effect_data_new_ord']}]",
        )
        result["effect_data_plain_ord"] = data_indices[0]

    require(
        len(plain_impls) == spec["expected_plain_impls"],
        f"{mod}: plain_impl_count={len(plain_impls)} != expected {spec['expected_plain_impls']} ({[it.name for it in plain_impls]})",
    )
    require(
        pre_derive_cnt == spec["expected_pre_derives"],
        f"{mod}: pre_class_derive_impls={pre_derive_cnt} != expected {spec['expected_pre_derives']}",
    )
    require(
        between_derive_cnt == spec["expected_between_derives"],
        f"{mod}: between_class_and_api_derive_impls={between_derive_cnt} != expected {spec['expected_between_derives']}",
    )
    if spec["status"] == "aligned":
        require(
            pred_class_ord == spec["mac_class_ord"] and pred_method_ord == spec["mac_method_ord"],
            f"{mod}: aligned module drifted (pred_class={pred_class_ord}, pred_method={pred_method_ord})",
        )
    return result


def audit_c44_structural_boundaries(repo_root: Path, mac_x64_listing: str) -> dict[str, Any]:
    """Prove exact structural floors for graphwar_setup_control (10 keys) and graphwar_root_node (6 keys)."""
    # 1. SetupControl: verify all 5 foreign inherent impls are called from outside graphwar_setup_control.rs
    foreign_hits: dict[str, dict[str, str]] = {}
    for ty_name, rel_file, snippet in SETUP_FOREIGN_IMPL_CALLSITES:
        text = (repo_root / rel_file).read_text(encoding="utf-8")
        masked = g02.mask_comments_and_strings(text)
        require(
            snippet in masked,
            f"expected cross-module callsite for {ty_name} ({snippet!r}) missing in {rel_file}",
        )
        foreign_hits[ty_name] = {"file": rel_file, "callsite": snippet}
    require(len(foreign_hits) == 5, f"expected 5 cross-module foreign impl callsites, got {len(foreign_hits)}")

    # 2. RootNode: verify Mac 2.0.60 Args clap::Parser ordinals precede GraphwarRootNode (#7)
    mac_args = _extract_mac_root_args_ordinals(mac_x64_listing)
    require(
        mac_args.get("FromArgMatches") == (2, "Xs0_") and mac_args.get("Args") == (3, "Xs1_"),
        f"unexpected Mac 2.0.60 RootNode Args clap_builder ordinals: {mac_args}",
    )
    root_src = (repo_root / "src/graphwar_root_node.rs").read_text(encoding="utf-8")
    root_items = g02.parse_module_items("graphwar_root_node", root_src)
    active_trait_labels = {
        it.name for it in root_items if it.kind == "impl" and it.active_player and it.is_trait_impl
    }
    for trait_label in ROOT_IRREDUCIBLE_SEAM_TRAITS:
        require(
            trait_label in active_trait_labels,
            f"expected active dual-mode seam trait impl missing in graphwar_root_node.rs: {trait_label}",
        )
    return {
        "setup_control_foreign_impl_floor": len(foreign_hits),
        "setup_control_foreign_callsites": foreign_hits,
        "root_node_mac_args_clap_ordinals": {k: {"ord": v[0], "mark": v[1]} for k, v in mac_args.items()},
        "root_node_active_seam_traits": list(ROOT_IRREDUCIBLE_SEAM_TRAITS),
    }


def audit_c44_compiled_player(
    path: Path,
    profile: str,
    mac_methods: dict[tuple[str, str, str], tuple[str, int]],
    mac_classes: dict[tuple[str, str], tuple[str, str]],
    mac_x64_listing: str,
    source_modules: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    require(path.is_file(), f"missing compiled player library ({profile}): {path}")
    pl_methods = ig.player(path, profile=profile)
    pl_listing = _nm_defined(path)
    pl_classes = class_marks(pl_listing, "gw2_rebuild")

    common = mac_methods.keys() & pl_methods.keys()
    mismatch = sorted(k for k in common if pl_methods[k][0] != mac_methods[k][0])
    mismatch_by_mod = Counter(k[0] for k in mismatch)

    expected_residual = Counter({"graphwar_setup_control": 10, "graphwar_root_node": 6})
    require(
        mismatch_by_mod == expected_residual,
        f"{profile}: unexpected C-44 residual mismatch breakdown {dict(mismatch_by_mod)} != {dict(expected_residual)}",
    )
    require(
        len(mismatch) == 16,
        f"{profile}: expected 16 remaining C-44 keys after closing effect_drawer(1)+entity_drawer(7), got {len(mismatch)}",
    )

    # Verify exact zero-error prediction vs compiled CLASS_ID & method marks for all 5 modules
    per_mod_compiled: dict[str, Any] = {}
    for mod, spec in C44_MODULE_SPECS.items():
        owner = spec["owner"]
        pl_cid, pl_sto = pl_classes[(mod, owner)]
        mac_cid, mac_sto = mac_classes[(mod, owner)]
        src_info = source_modules[mod]
        require(
            ordinal(pl_cid) == src_info["predicted_class_ord"],
            f"{profile} {mod}: compiled CLASS_ID #{ordinal(pl_cid)} ({pl_cid}) != predicted #{src_info['predicted_class_ord']}",
        )
        mod_keys = sorted(k for k in common if k[:2] == (mod, owner))
        require(len(mod_keys) == spec["keys_in_module"], f"{profile} {mod}: expected {spec['keys_in_module']} common keys, got {len(mod_keys)}")
        for k in mod_keys:
            pm = pl_methods[k][0]
            mm = mac_methods[k][0]
            require(
                ordinal(pm) == src_info["predicted_method_ord"],
                f"{profile} {k}: compiled method #{ordinal(pm)} ({pm}) != predicted #{src_info['predicted_method_ord']}",
            )
            require(
                ordinal(pm) - ordinal(pl_cid) == ordinal(mm) - ordinal(mac_cid) == spec["rel_method_offset"],
                f"{profile} {k}: class-relative offset drift",
            )
            if spec["status"] == "aligned":
                require(pm == mm, f"{profile} {k}: aligned key mismatch {pm} != {mm}")
        if spec["status"] == "aligned":
            require(
                (pl_cid, pl_sto) == (mac_cid, mac_sto),
                f"{profile} {mod}: aligned anchors {(pl_cid, pl_sto)} != Mac {(mac_cid, mac_sto)}",
            )
        per_mod_compiled[mod] = {
            "compiled_class_mark": pl_cid,
            "compiled_class_ord": ordinal(pl_cid),
            "compiled_storage_mark": pl_sto,
            "compiled_storage_ord": ordinal(pl_sto),
            "mac_class_mark": mac_cid,
            "mac_storage_mark": mac_sto,
            "common_keys": len(mod_keys),
            "aligned_keys": sum(1 for k in mod_keys if pl_methods[k][0] == mac_methods[k][0]),
        }

    # Verify full 8/8 EffectDrawer labels & 13/13 EntityDrawer labels match Mac 2.0.60
    mac_eff = _extract_effect_drawer_labels(mac_x64_listing, "graphwarrust")
    pl_eff = _extract_effect_drawer_labels(pl_listing, "gw2_rebuild")
    require(
        len(mac_eff) == 8 and pl_eff == mac_eff,
        f"{profile}: EffectDrawer 8-label mismatch: player={pl_eff} mac={mac_eff}",
    )
    mac_ent = _extract_entity_drawer_labels(mac_x64_listing, "graphwarrust")
    pl_ent = _extract_entity_drawer_labels(pl_listing, "gw2_rebuild")
    require(
        len(mac_ent) == 13 and pl_ent == mac_ent,
        f"{profile}: EntityDrawer 13-label mismatch: player={pl_ent} mac={mac_ent}",
    )

    return {
        "profile": profile,
        "sha256": sha256(path.read_bytes()).hexdigest(),
        "common_direct_keys": len(common),
        "aligned_direct_keys": len(common) - len(mismatch),
        "residual_direct_keys": len(mismatch),
        "residual_by_module": dict(sorted(mismatch_by_mod.items())),
        "modules": per_mod_compiled,
        "effect_drawer_8_labels_exact_match": True,
        "entity_drawer_13_labels_exact_match": True,
    }


# ---------------------------------------------------------------------------
# Part 2: 5-platform exported, property, virtual & inherent method order audit
# ---------------------------------------------------------------------------

def _strip_comments_keep_strings(src: str) -> str:
    """Strip Rust // and /* ... */ comments while preserving string literals and newlines."""
    out: list[str] = []
    i = 0
    n = len(src)
    while i < n:
        ch = src[i]
        if ch == "/" and i + 1 < n and src[i + 1] == "/":
            nl = src.find("\n", i + 2)
            end = n if nl < 0 else nl
            out.append(" " * (end - i))
            i = end
            continue
        if ch == "/" and i + 1 < n and src[i + 1] == "*":
            end = g02._skip_block_comment(src, i)
            out.append("".join("\n" if c == "\n" else " " for c in src[i:end]))
            i = end
            continue
        if ch == '"' or (
            ch in ("b", "r")
            and (i == 0 or not (src[i - 1].isalnum() or src[i - 1] == "_"))
            and i + 1 < n
            and src[i + 1] in ('"', "#", "r")
        ):
            end = g02._skip_rust_string(src, i)
            if end > i:
                out.append(src[i:end])
                i = end
                continue
        out.append(ch)
        i += 1
    return "".join(out)


def parse_source_export_order(repo_root: Path, mod: str, spec: dict[str, Any]) -> dict[str, Any]:
    """Parse player-active #[func], #[export], and ITrait virtual method order from src/<mod>.rs."""
    src = (repo_root / "src" / f"{mod}.rs").read_text(encoding="utf-8")
    items = g02.parse_module_items(mod, src)
    cls = spec["class"]
    base_trait = spec["base_trait"]

    # 1. #[func] methods in player-active #[godot_api] inherent impl
    funcs: list[str] = []
    for it in items:
        if (
            it.kind == "method"
            and it.active_player
            and it.is_godot_api
            and not it.is_trait_impl
            and it.owner == cls
            and any(re.match(r"^#\[\s*func\b", a) for a in it.attrs)
        ):
            funcs.append(it.name)

    # 2. Virtual methods in player-active #[godot_api] impl I{Control,Node,Button} for Cls
    virtuals: list[str] = []
    for it in items:
        if (
            it.kind == "method"
            and it.active_player
            and it.is_godot_api
            and it.is_trait_impl
            and it.owner == cls
        ):
            virtuals.append(it.name)

    # 3. #[export] struct fields active in player-build inside `pub struct Cls { ... }`
    masked = g02.mask_comments_and_strings(src)
    m_st = re.search(rf"\bpub\s+struct\s+{re.escape(cls)}\s*\{{", masked)
    require(m_st is not None, f"missing `pub struct {cls}` in src/{mod}.rs")
    brace_start = m_st.end() - 1
    depth = 0
    brace_end = brace_start
    for idx in range(brace_start, len(masked)):
        if masked[idx] == "{":
            depth += 1
        elif masked[idx] == "}":
            depth -= 1
            if depth == 0:
                brace_end = idx
                break
    body_raw = _strip_comments_keep_strings(src[brace_start + 1 : brace_end])
    exports: list[str] = []
    pending_cfgs: list[str] = []
    pending_export = False
    for ln in body_raw.splitlines():
        s = ln.strip()
        if not s:
            continue
        if s.startswith("#[cfg("):
            pending_cfgs.append(s)
            continue
        if re.match(r"^#\[\s*export\b", s):
            pending_export = True
            continue
        if s.startswith("#["):
            continue
        m_field = re.match(r"^(?:pub(?:\([^)]*\))?\s+)?([a-z_][a-z0-9_]*)\s*:", s)
        if m_field:
            if pending_export and g02.eval_cfg_list(pending_cfgs, g02.PLAYER_ENV):
                exports.append(m_field.group(1))
            pending_cfgs = []
            pending_export = False

    require(
        tuple(funcs) == spec["exported_methods"],
        f"{cls} source #[func] order {tuple(funcs)} != original {spec['exported_methods']}",
    )
    require(
        tuple(exports) == spec["exported_properties"],
        f"{cls} source #[export] order {tuple(exports)} != original {spec['exported_properties']}",
    )
    require(
        tuple(virtuals) == spec["virtual_methods"],
        f"{cls} source {base_trait} virtual order {tuple(virtuals)} != original {spec['virtual_methods']}",
    )
    return {
        "class": cls,
        "base_trait": base_trait,
        "source_func_order": funcs,
        "source_export_properties": exports,
        "source_virtual_order": virtuals,
    }


def _collect_four_nonlinux_registration_orders(
    repo_root: Path, ref_dir: Path
) -> dict[str, dict[str, tuple[str, ...]]]:
    """Disassemble Windows x64, Android arm64, macOS x86_64, macOS arm64 ClassDB callbacks."""
    win_path = ref_dir / "windows/graphwarrust-2.0.60.dll"
    and_path = ref_dir / "steam/android-2.0.60/libgraphwarrust.so"
    require(win_path.is_file(), f"missing Windows 2.0.60 DLL: {win_path}")
    require(and_path.is_file(), f"missing Android 2.0.60 .so: {and_path}")

    pe = win_names.PE(str(win_path))
    require(sha256(pe.data).hexdigest() == WINDOWS_ORIG_SHA256, "Windows 2.0.60 SHA-256 mismatch")
    base, text = pe.image_base, pe.sec(".text")
    win_syms = gmo.legacy((n, base + text["vaddr"] + o) for n, o, s, *_ in pe.symbols() if s == text["idx"])
    win_im = gmo.Image("windows", pe.read, {base + a: base + b for a, b in pe.pdata_funcs()}, win_syms)

    elf = arm64_sym.Elf(str(and_path))
    require(sha256(elf.data).hexdigest() == ANDROID_ORIG_SHA256, "Android 2.0.60 SHA-256 mismatch")
    and_syms = gmo.legacy((n, a) for n, a, size in elf.symbols() if size)
    and_im = gmo.Image("android", elf.read, {a: a + size for _, a, size in elf.symbols() if size}, and_syms)

    mac_ims = []
    for arch in ("x86_64", "arm64"):
        blob = _mac_slice_path(ref_dir, arch).read_bytes()
        m = macos_symbols.Mach(arch, blob, extra_crates=(b"godot_core",))
        mac_ims.append(
            gmo.Image(
                "macos-" + arch,
                lambda a, n, d=blob: d[a : a + n],
                dict(zip(m.starts, m.starts[1:])),
                m.names,
            )
        )

    ledger_path = repo_root / "re/fixtures/gdext_registration.tsv"
    require(ledger_path.is_file(), f"missing {ledger_path}")
    with ledger_path.open(encoding="utf-8") as fh:
        rows = gmo.inspect(fh, [win_im, and_im, *mac_ims])

    by_img_cls: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        tag, cls, name = r[0], r[1], r[4]
        by_img_cls[tag][cls].append(name)

    return {
        tag: {cls: tuple(names) for cls, names in cls_map.items()}
        for tag, cls_map in by_img_cls.items()
    }


def _extract_named_inherent_and_virtuals(ref_dir: Path) -> dict[str, dict[str, dict[str, list[str]]]]:
    """Extract inherent & ITrait virtual method lists from Mac x64, Mac arm64, Android arm64, Windows x64."""
    targets = (
        ("macos-x86_64", _mac_slice_path(ref_dir, "x86_64"), True, True),
        ("macos-arm64", _mac_slice_path(ref_dir, "arm64"), True, True),
        ("android", ref_dir / "steam/android-2.0.60/libgraphwarrust.so", False, False),
        ("windows", ref_dir / "windows/graphwarrust-2.0.60.dll", False, False),
    )
    mods = tuple(EXPORT_SPECS.keys())
    out: dict[str, dict[str, dict[str, list[str]]]] = {}
    for label, path, is_v0, macho in targets:
        listing = subprocess.check_output(
            ["llvm-nm", "--no-demangle", "--defined-only", str(path)], text=True
        )
        raws: list[tuple[int, str]] = []
        for ln in listing.splitlines():
            parts = ln.split()
            if len(parts) < 3 or parts[1] not in ("t", "T"):
                continue
            sym = parts[2]
            if not any(m in sym for m in mods):
                continue
            if is_v0 and macho and sym.startswith("__R"):
                sym = sym[1:]
            raws.append((int(parts[0], 16), sym))
        cmd = ["llvm-cxxfilt"] if is_v0 else ["c++filt", "--format=rust"]
        dems = subprocess.check_output(
            cmd, input="\n".join(r[1] for r in raws) + "\n", text=True
        ).splitlines()
        out[label] = {}
        for mod, spec in EXPORT_SPECS.items():
            cls = spec["class"]
            inherent: list[tuple[int, str]] = []
            virtuals: list[tuple[int, str]] = []
            for (addr, _raw), dem in zip(raws, dems, strict=True):
                d_clean = re.sub(r"::h[0-9a-f]{16}$", "", dem)
                d_clean = re.sub(r"\.llvm\.\d+$", "", d_clean)
                if is_v0:
                    needle = f"graphwarrust::{mod}::{cls}>::"
                    if needle in d_clean and "closure" not in d_clean and "::<" not in d_clean:
                        tail = d_clean.split(needle, 1)[1]
                        if "::" not in tail and not tail.startswith("_"):
                            inherent.append((addr, tail))
                else:
                    needle = f"graphwarrust::{mod}::{cls}::"
                    if needle in d_clean and "closure" not in d_clean and "::<" not in d_clean:
                        tail = d_clean.split(needle, 1)[1]
                        if "::" not in tail and not tail.startswith("_"):
                            inherent.append((addr, tail))
                if f"graphwarrust::{mod}::{cls} as godot_core::gen::classes::" in d_clean and "closure" not in d_clean:
                    virtuals.append((addr, d_clean.split(">::", 1)[-1]))
            inh_names = [n for _, n in sorted(inherent)]
            virt_names = [n for _, n in sorted(virtuals)]
            expected_key = (
                "mac_inherent_count"
                if label.startswith("macos-")
                else ("android_inherent_count" if label == "android" else "windows_inherent_count")
            )
            require(
                len(inh_names) == spec[expected_key],
                f"{label} {cls}: inherent method count {len(inh_names)} != {spec[expected_key]} ({inh_names})",
            )
            require(
                set(virt_names) == set(spec["virtual_methods"]),
                f"{label} {cls}: virtual methods {virt_names} != {spec['virtual_methods']}",
            )
            out[label][cls] = {"inherent": inh_names, "virtuals": virt_names}
    return out


def _scan_linux_and_player_registration(
    ref_dir: Path,
    player_96: Path | None,
    player_99: Path | None,
) -> dict[str, Any]:
    linux_so = ref_dir / "game/libgraphwarrust.so"
    require(linux_so.is_file(), f"missing Linux 2.0.60 .so: {linux_so}")
    require(sha256(linux_so.read_bytes()).hexdigest() == LINUX_ORIG_SHA256, "Linux 2.0.60 SHA-256 mismatch")

    saved_orig = gro.ORIG
    try:
        gro.ORIG = linux_so
        orig_src = gro.original()
        orig_seq, _ = gro.scan(*orig_src)
    finally:
        gro.ORIG = saved_orig

    linux_summary: dict[str, Any] = {}
    for mod, spec in EXPORT_SPECS.items():
        cls = spec["class"]
        got_methods = orig_seq[(cls, "methods")]
        got_exports = orig_seq.get((cls, "exports"), ())
        require(
            got_methods == spec["exported_methods"],
            f"Linux 2.0.60 {cls} methods {got_methods} != {spec['exported_methods']}",
        )
        require(
            got_exports == spec["exported_accessors"],
            f"Linux 2.0.60 {cls} exports {got_exports} != {spec['exported_accessors']}",
        )
        linux_summary[cls] = {"methods": list(got_methods), "exports": list(got_exports)}

    compiled_players: dict[str, Any] = {}
    for prof, path in (("linux96v0", player_96), ("linux99", player_99)):
        if path is None:
            continue
        pl_src = gro.candidate(path, prof)
        pl_seq, _ = gro.scan(*pl_src)
        diff = gro.differences(orig_seq, pl_seq)
        require(not diff, f"{prof} ClassDB registration order differs from Linux 2.0.60: {diff}")
        compiled_players[prof] = {
            "all_12_classes_exact_match": True,
            "diff": diff,
            "target_classes": {
                spec["class"]: {
                    "methods": list(pl_seq[(spec["class"], "methods")]),
                    "exports": list(pl_seq.get((spec["class"], "exports"), ())),
                }
                for spec in EXPORT_SPECS.values()
            },
        }
    return {"linux": linux_summary, "compiled_players": compiled_players}


def audit_exported_method_order(
    repo_root: Path,
    ref_dir: Path,
    *,
    player_96: Path | None = None,
    player_99: Path | None = None,
) -> dict[str, Any]:
    source_orders = {
        mod: parse_source_export_order(repo_root, mod, spec)
        for mod, spec in EXPORT_SPECS.items()
    }
    four_orig = _collect_four_nonlinux_registration_orders(repo_root, ref_dir)
    for tag, cls_map in four_orig.items():
        for spec in EXPORT_SPECS.values():
            cls = spec["class"]
            require(
                cls_map.get(cls) == spec["exported_methods"],
                f"{tag} {cls} ClassDB order {cls_map.get(cls)} != {spec['exported_methods']}",
            )
    linux_and_players = _scan_linux_and_player_registration(ref_dir, player_96, player_99)
    named_methods = _extract_named_inherent_and_virtuals(ref_dir)

    return {
        "source_orders": source_orders,
        "five_platform_classdb_order": {
            "linux": linux_and_players["linux"],
            **{
                tag: {cls: list(names) for cls, names in cls_map.items()}
                for tag, cls_map in four_orig.items()
            },
        },
        "named_original_inherent_and_virtual": named_methods,
        "compiled_player_classdb": linux_and_players["compiled_players"],
    }


# ---------------------------------------------------------------------------
# Part 3: Negative tamper self-tests (10 injected defects)
# ---------------------------------------------------------------------------

def _make_shadow_repo(repo_root: Path, dst: Path) -> Path:
    (dst / "src").mkdir(parents=True, exist_ok=True)
    for p in (repo_root / "src").iterdir():
        (dst / "src" / p.name).symlink_to(p)
    (dst / "re" / "fixtures").mkdir(parents=True, exist_ok=True)
    for fname in ("gdext_registration.tsv",):
        (dst / "re" / "fixtures" / fname).symlink_to(repo_root / "re" / "fixtures" / fname)
    return dst


def _replace_shadow(shadow_root: Path, rel_path: str, content: str) -> None:
    target = shadow_root / rel_path
    if target.is_symlink() or target.exists():
        target.unlink()
    target.write_text(content, encoding="utf-8")


def run_negative_controls(
    repo_root: Path,
    mac_x64_listing: str,
) -> list[str]:
    rejected: list[str] = []

    def expect_fail(label: str, fn) -> None:
        try:
            fn()
        except AuditError:
            rejected.append(label)
            return
        raise AuditError(f"negative control FAILED to reject: {label}")

    # 1. Inject pre-class derive before EntityDrawer
    def _neg_entity_pre_derive() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            txt = (repo_root / "src/entity_drawer.rs").read_text(encoding="utf-8")
            tampered = txt.replace(
                "#[derive(GodotClass)]",
                "#[derive(Debug)]\nstruct TamperPre;\n\n#[derive(GodotClass)]",
                1,
            )
            _replace_shadow(sh, "src/entity_drawer.rs", tampered)
            analyze_c44_module_source(sh, "entity_drawer", C44_MODULE_SPECS["entity_drawer"])

    expect_fail("c44_entity_drawer_pre_class_derive", _neg_entity_pre_derive)

    # 2. Inject derive between EntityDrawer struct and #[godot_api] impl EntityDrawer
    def _neg_entity_between_derive() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            txt = (repo_root / "src/entity_drawer.rs").read_text(encoding="utf-8")
            tampered = txt.replace(
                "#[godot_api]\nimpl EntityDrawer {",
                "#[derive(Debug)]\nstruct TamperBetween;\n\n#[godot_api]\nimpl EntityDrawer {",
                1,
            )
            _replace_shadow(sh, "src/entity_drawer.rs", tampered)
            analyze_c44_module_source(sh, "entity_drawer", C44_MODULE_SPECS["entity_drawer"])

    expect_fail("c44_entity_drawer_between_class_and_api_derive", _neg_entity_between_derive)

    # 3. Ungate impl Color in effect_drawer.rs (pushes EffectDrawer CLASS_ID #3 -> #4)
    def _neg_effect_ungate_color() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            txt = (repo_root / "src/effect_drawer.rs").read_text(encoding="utf-8")
            tampered = txt.replace(
                '#[cfg(not(feature = "player-build"))]\nimpl Color {',
                "impl Color {",
                1,
            )
            require(tampered != txt, "expected gated impl Color in effect_drawer.rs")
            _replace_shadow(sh, "src/effect_drawer.rs", tampered)
            analyze_c44_module_source(sh, "effect_drawer", C44_MODULE_SPECS["effect_drawer"])

    expect_fail("c44_effect_drawer_ungate_color_impl", _neg_effect_ungate_color)

    # 4. Reorder EffectData impl before EffectParticle impl (drifts EffectData::new Ms0_ -> Ms_)
    def _neg_effect_data_order() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            txt = (repo_root / "src/effect_drawer.rs").read_text(encoding="utf-8")
            i_part = txt.index("impl EffectParticle {")
            i_data = txt.index("impl EffectData {")
            # Insert a dummy plain impl before EffectData? Better: swap by commenting EffectParticle impl
            tampered = txt[:i_part] + '#[cfg(not(feature = "player-build"))]\n' + txt[i_part:]
            require(i_part < i_data, "EffectParticle must precede EffectData")
            _replace_shadow(sh, "src/effect_drawer.rs", tampered)
            analyze_c44_module_source(sh, "effect_drawer", C44_MODULE_SPECS["effect_drawer"])

    expect_fail("c44_effect_data_ordinal_drift", _neg_effect_data_order)

    # 5. Swap #[func] order in GraphwarSetupControl
    def _neg_swap_setup_funcs() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            txt = (repo_root / "src/graphwar_setup_control.rs").read_text(encoding="utf-8")
            tampered = txt.replace("fn on_text_change(", "fn __TMP_SWAP(", 1)
            tampered = tampered.replace("fn on_visibility_change(", "fn on_text_change(", 1)
            tampered = tampered.replace("fn __TMP_SWAP(", "fn on_visibility_change(", 1)
            _replace_shadow(sh, "src/graphwar_setup_control.rs", tampered)
            parse_source_export_order(sh, "graphwar_setup_control", EXPORT_SPECS["graphwar_setup_control"])

    expect_fail("export_swap_setup_control_func_order", _neg_swap_setup_funcs)

    # 6. Swap #[func] order in GraphwarRootNode
    def _neg_swap_root_funcs() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            txt = (repo_root / "src/graphwar_root_node.rs").read_text(encoding="utf-8")
            tampered = txt.replace("fn purchase_confirmed(", "fn __TMP_SWAP(", 1)
            tampered = tampered.replace("fn purchase_denied(", "fn purchase_confirmed(", 1)
            tampered = tampered.replace("fn __TMP_SWAP(", "fn purchase_denied(", 1)
            _replace_shadow(sh, "src/graphwar_root_node.rs", tampered)
            parse_source_export_order(sh, "graphwar_root_node", EXPORT_SPECS["graphwar_root_node"])

    expect_fail("export_swap_root_node_func_order", _neg_swap_root_funcs)

    # 7. Swap #[func] order in GraphwarButton
    def _neg_swap_button_funcs() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            txt = (repo_root / "src/graphwar_button.rs").read_text(encoding="utf-8")
            tampered = txt.replace("fn pressed(", "fn __TMP_SWAP(", 1)
            tampered = tampered.replace("fn button_down(", "fn pressed(", 1)
            tampered = tampered.replace("fn __TMP_SWAP(", "fn button_down(", 1)
            _replace_shadow(sh, "src/graphwar_button.rs", tampered)
            parse_source_export_order(sh, "graphwar_button", EXPORT_SPECS["graphwar_button"])

    expect_fail("export_swap_button_func_order", _neg_swap_button_funcs)

    # 8. Swap #[export] property order in GraphwarButton
    def _neg_swap_button_exports() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            txt = (repo_root / "src/graphwar_button.rs").read_text(encoding="utf-8")
            tampered = txt.replace(
                "    #[export]\n    input_text: GString,\n    #[export]\n    long_press_input_text: GString,",
                "    #[export]\n    long_press_input_text: GString,\n    #[export]\n    input_text: GString,",
                1,
            )
            require(tampered != txt, "expected GraphwarButton #[export] fields")
            _replace_shadow(sh, "src/graphwar_button.rs", tampered)
            parse_source_export_order(sh, "graphwar_button", EXPORT_SPECS["graphwar_button"])

    expect_fail("export_swap_button_property_order", _neg_swap_button_exports)

    # 9. Drop virtual method from IButton for GraphwarButton
    def _neg_drop_button_virtual() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            txt = (repo_root / "src/graphwar_button.rs").read_text(encoding="utf-8")
            tampered = txt.replace("    fn process(&mut self, _delta: f64)", '    #[cfg(not(feature = "player-build"))]\n    fn process(&mut self, _delta: f64)', 1)
            require(tampered != txt, "expected GraphwarButton IButton::process")
            _replace_shadow(sh, "src/graphwar_button.rs", tampered)
            parse_source_export_order(sh, "graphwar_button", EXPORT_SPECS["graphwar_button"])

    expect_fail("export_drop_button_virtual_method", _neg_drop_button_virtual)

    # 10. Remove cross-module callsite proving SetupControl foreign-impl boundary
    def _neg_setup_foreign_floor() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            txt = (repo_root / "src/graphwar_plane.rs").read_text(encoding="utf-8")
            _replace_shadow(sh, "src/graphwar_plane.rs", txt.replace("axis_mode.as_u8()", "0"))
            audit_c44_structural_boundaries(sh, mac_x64_listing)

    expect_fail("c44_setup_control_foreign_callsite_missing", _neg_setup_foreign_floor)

    # 11. Commented-out cross-module callsite must NOT satisfy SetupControl foreign-impl boundary
    def _neg_setup_foreign_commented() -> None:
        with tempfile.TemporaryDirectory() as td:
            sh = _make_shadow_repo(repo_root, Path(td))
            txt = (repo_root / "src/graphwar_texture_loader.rs").read_text(encoding="utf-8")
            tampered = txt.replace("ChatTextures::ALL", "/* ChatTextures::ALL */ []")
            require(tampered != txt, "expected ChatTextures::ALL in graphwar_texture_loader.rs")
            _replace_shadow(sh, "src/graphwar_texture_loader.rs", tampered)
            audit_c44_structural_boundaries(sh, mac_x64_listing)

    expect_fail("c44_setup_control_foreign_callsite_commented_out", _neg_setup_foreign_commented)

    require(len(rejected) == 11, f"expected 11 rejected negative controls, got {len(rejected)}")
    return rejected


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def run_audit(
    *,
    repo_root: Path = REPO_ROOT,
    ref_dir: Path | None = None,
    player_96: Path | None = None,
    player_99: Path | None = None,
    negative: bool = False,
) -> dict[str, Any]:
    ref = ref_dir.resolve() if ref_dir is not None else resolve_reference_dir(repo_root)
    require(ref.is_dir(), f"missing reference directory: {ref}")

    mac_methods, mac_classes, mac_listings = _extract_mac_v0_methods_and_classes(ref)

    # Cross-check Mac ground truth against C44_MODULE_SPECS
    for mod, spec in C44_MODULE_SPECS.items():
        cid, sto = mac_classes[(mod, spec["owner"])]
        require(
            (ordinal(cid), cid) == (spec["mac_class_ord"], spec["mac_class_mark"]),
            f"Mac CLASS_ID drift for {mod}: got {(ordinal(cid), cid)}",
        )
        require(
            (ordinal(sto), sto) == (spec["mac_storage_ord"], spec["mac_storage_mark"]),
            f"Mac STORAGE drift for {mod}: got {(ordinal(sto), sto)}",
        )

    source_modules = {
        mod: analyze_c44_module_source(repo_root, mod, spec)
        for mod, spec in C44_MODULE_SPECS.items()
    }
    boundaries = audit_c44_structural_boundaries(repo_root, mac_listings["x86_64"])

    compiled_c44: dict[str, Any] = {}
    for prof, path in (("linux96v0", player_96), ("linux99", player_99)):
        if path is not None:
            compiled_c44[prof] = audit_c44_compiled_player(
                path, prof, mac_methods, mac_classes, mac_listings["x86_64"], source_modules
            )

    exports_report = audit_exported_method_order(
        repo_root, ref, player_96=player_96, player_99=player_99
    )

    report: dict[str, Any] = {
        "c44_impl_blocks": {
            "closed_keys_in_wave4": 8,
            "remaining_bounded_keys": 16,
            "modules": source_modules,
            "structural_boundaries": boundaries,
            "compiled": compiled_c44,
        },
        "exported_method_order": exports_report,
    }
    if negative:
        report["negative_controls_rejected"] = run_negative_controls(
            repo_root, mac_listings["x86_64"]
        )
    return report


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--negative", action="store_true", help="run 11 negative tamper controls")
    parser.add_argument("--reference", type=Path, help="override path to read-only reference directory")
    parser.add_argument("--player-96", type=Path, help="compiled rustc 1.96.0 v0 player-build .so")
    parser.add_argument("--player-99", type=Path, help="compiled rustc 1.99.1 player-build .so")
    parser.add_argument("--json-out", type=Path, help="write full JSON audit report")
    args = parser.parse_args(argv)

    report = run_audit(
        ref_dir=args.reference,
        player_96=args.player_96,
        player_99=args.player_99,
        negative=args.negative,
    )
    if args.json_out is not None:
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    c44 = report["c44_impl_blocks"]
    print(
        f"[C44] Closed={c44['closed_keys_in_wave4']}/24 (effect_drawer=1, entity_drawer=7), "
        f"Remaining bounded={c44['remaining_bounded_keys']}/24 "
        f"(graphwar_setup_control=10, graphwar_root_node=6)"
    )
    for mod, info in c44["modules"].items():
        print(
            f"[C44] {mod:24s} [{info['status']:22s}]: "
            f"plain={info['plain_impl_count']:2d} pre_drv={info['pre_class_derive_impls']:2d} "
            f"mid_drv={info['between_class_and_api_derive_impls']:2d} "
            f"class=#{info['predicted_class_ord']:2d}(mac=#{info['mac_class_ord']}, shift={info['class_shift_vs_mac']:+d}) "
            f"method=#{info['predicted_method_ord']:2d}(mac=#{info['mac_method_ord']}, shift={info['method_shift_vs_mac']:+d})"
        )
    for prof, comp in c44["compiled"].items():
        print(
            f"[C44] Compiled {prof:9s}: strict={comp['aligned_direct_keys']}/{comp['common_direct_keys']} "
            f"(residual={comp['residual_direct_keys']} {comp['residual_by_module']}, "
            f"EffectDrawer 8/8=OK, EntityDrawer 13/13=OK)"
        )

    exp = report["exported_method_order"]
    print(
        "[EXPORT] 5-platform ClassDB order (Linux, Mac x86_64/arm64, Android arm64, Windows x64) + src/: "
        "GraphwarSetupControl(4/4), GraphwarRootNode(5/5), GraphwarButton(3/3 + 2 props/4 accessors), "
        "virtuals=(init, ready, process) 3/3 = EXACT MATCH"
    )
    for prof, info in exp["compiled_player_classdb"].items():
        print(
            f"[EXPORT] Compiled {prof:9s} ClassDB registration vs Linux 2.0.60 (all 12 classes): "
            f"diff={info['diff']} (EXACT MATCH)"
        )
    if args.negative:
        print(f"[NEG] Negative controls rejected: {len(report['negative_controls_rejected'])}/11")
    return 0


if __name__ == "__main__":
    sys.exit(main())
