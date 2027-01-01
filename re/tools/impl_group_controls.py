"""Compile small Rust controls for interpreting the raw symbols in impl_groups.py."""

import argparse
from pathlib import Path
import re
from subprocess import check_output
from tempfile import TemporaryDirectory

from itch_reference import require

FIRST = "impl First { #[inline(never)] pub fn first(&self) -> u8 { 1 } }"
LAST = "impl Last { #[inline(never)] pub fn last(&self) -> u8 { 2 } }"
IMPL = "impl Mid { #[inline(never)] pub fn middle(&self) -> u8 { 3 } }"
TRAIT = "impl Default for Mid { fn default() -> Self { Mid } }"
# How many explicit impls before the next item in this module?
CASES = {
    "structure": ("pub struct Mid;", 0),
    "derive": ("#[derive(Debug, Clone, PartialEq, Eq, Default)] pub struct Mid;", 0),
    "serde": ("#[derive(serde::Serialize, serde::Deserialize)] pub struct Mid;", 0),
    "disabled": ("pub struct Mid; #[cfg(any())] " + IMPL, 0),
    "generated": (
        "pub struct Mid; macro_rules! add { () => {" + IMPL + "} } add!();",
        0,
    ),
    "child": ("pub mod child { pub struct Mid; " + IMPL + " }", 0),
    "direct": ("pub struct Mid; " + IMPL, 1),
    "trait": ("pub struct Mid; " + TRAIT, 1),
    "empty": ("pub struct Mid; impl Mid {}", 1),
    "disabled_method": ("pub struct Mid; impl Mid { #[cfg(any())] fn unused() {} }", 1),
    "generic": ("pub struct Mid<T>(T); impl<T> Mid<T> {}", 1),
    "two": ("pub struct Mid; " + TRAIT + IMPL, 2),
}
MARKS = ("M", "Ms_", "Ms0_", "Ms1_")
METHOD = re.compile(
    r"^_RNv(M(?:s[0-9A-Za-z]*_)?)NtCs[0-9A-Za-z]+_6sample7case(\d{3})"
    r"NtB[0-9A-Za-z]*_(5First5first|4Last4last|3Mid6middle)$"
)


def examples():
    text = []
    expected = {}
    for label, (snippet, shift) in CASES.items():
        for position in range(3):
            items = [FIRST, LAST]
            items.insert(position, snippet)
            i = len(text)
            text.append(
                f"pub mod case{i:03} {{ pub struct First; pub struct Last; "
                + "\n".join(items)
                + " }"
            )
            expected[i, "5First5first"] = MARKS[shift if position == 0 else 0]
            expected[i, "4Last4last"] = MARKS[1 + (shift if position < 2 else 0)]
            if label == "generated":
                expected[i, "3Mid6middle"] = MARKS[2]
            if label in ("direct", "two"):
                expected[i, "3Mid6middle"] = MARKS[position + shift - 1]
    return "\n".join(text), expected


def godot_examples():
    """Minimal GodotClass, #[godot_api], derive, and clap::Parser ordering controls."""
    source = r"""
pub mod g_plain_node {
    use godot::classes::{INode, Node};
    use godot::prelude::*;
    #[derive(GodotClass)]
    #[class(base = Node)]
    pub struct Target { base: Base<Node> }
    #[godot_api]
    impl Target {
        #[func]
        #[inline(never)]
        pub fn hit(&mut self) {}
    }
    #[godot_api]
    impl INode for Target {
        fn init(base: Base<Node>) -> Self { Self { base } }
    }
}

pub mod g_plain_control {
    use godot::classes::{Control, IControl};
    use godot::prelude::*;
    #[derive(GodotClass)]
    #[class(base = Control)]
    pub struct Target { base: Base<Control> }
    #[godot_api]
    impl Target {
        #[func]
        #[inline(never)]
        pub fn hit(&mut self) {}
    }
    #[godot_api]
    impl IControl for Target {
        fn init(base: Base<Control>) -> Self { Self { base } }
    }
}

pub mod g_plain_line_edit {
    use godot::classes::{ILineEdit, LineEdit};
    use godot::prelude::*;
    #[derive(GodotClass)]
    #[class(base = LineEdit)]
    pub struct Target { base: Base<LineEdit> }
    #[godot_api]
    impl Target {
        #[func]
        #[inline(never)]
        pub fn hit(&mut self) {}
    }
    #[godot_api]
    impl ILineEdit for Target {
        fn init(base: Base<LineEdit>) -> Self { Self { base } }
    }
}

pub mod g_button_two_exports {
    use godot::classes::{Button, IButton};
    use godot::prelude::*;
    #[derive(GodotClass)]
    #[class(base = Button)]
    pub struct Target {
        base: Base<Button>,
        #[export]
        a: GString,
        #[export]
        b: GString,
    }
    #[godot_api]
    impl Target {
        #[func]
        #[inline(never)]
        pub fn hit(&mut self) {}
    }
    #[godot_api]
    impl IButton for Target {
        fn init(base: Base<Button>) -> Self {
            Self { base, a: GString::new(), b: GString::new() }
        }
    }
}

pub mod g_control_no_func {
    use godot::classes::{Control, IControl};
    use godot::prelude::*;
    #[derive(GodotClass)]
    #[class(base = Control)]
    pub struct Target { base: Base<Control> }
    #[godot_api]
    impl Target {
        #[inline(never)]
        pub fn hit(&mut self) -> u32 { 1 }
    }
    #[godot_api]
    impl IControl for Target {
        fn init(base: Base<Control>) -> Self { Self { base } }
    }
}

pub mod g_debug_before_godot {
    use godot::classes::{Control, IControl};
    use godot::prelude::*;
    #[derive(Debug, GodotClass)]
    #[class(base = Control)]
    pub struct Target { base: Base<Control> }
    #[godot_api]
    impl Target {
        #[func]
        #[inline(never)]
        pub fn hit(&mut self) {}
    }
    #[godot_api]
    impl IControl for Target {
        fn init(base: Base<Control>) -> Self { Self { base } }
    }
}

pub mod g_explicit_after_godot {
    use godot::classes::{Control, IControl};
    use godot::prelude::*;
    #[derive(GodotClass)]
    #[class(base = Control)]
    pub struct Target { base: Base<Control> }
    #[godot_api]
    impl Target {
        #[func]
        #[inline(never)]
        pub fn hit(&mut self) {}
    }
    #[godot_api]
    impl IControl for Target {
        fn init(base: Base<Control>) -> Self { Self { base } }
    }
    pub struct Helper;
    impl Helper {
        #[inline(never)]
        pub fn helper(&self) -> u32 { 1 }
    }
}

pub mod g_helper_derive_before {
    use godot::classes::{Control, IControl};
    use godot::prelude::*;
    #[derive(Debug, Clone, Copy, PartialEq, Eq)]
    pub struct Helper(pub u32);
    #[derive(GodotClass)]
    #[class(base = Control)]
    pub struct Target { base: Base<Control> }
    #[godot_api]
    impl Target {
        #[func]
        #[inline(never)]
        pub fn hit(&mut self) {}
    }
    #[godot_api]
    impl IControl for Target {
        fn init(base: Base<Control>) -> Self { Self { base } }
    }
}

pub mod g_helper_derive_after {
    use godot::classes::{Control, IControl};
    use godot::prelude::*;
    #[derive(GodotClass)]
    #[class(base = Control)]
    pub struct Target { base: Base<Control> }
    #[godot_api]
    impl Target {
        #[func]
        #[inline(never)]
        pub fn hit(&mut self) {}
    }
    #[godot_api]
    impl IControl for Target {
        fn init(base: Base<Control>) -> Self { Self { base } }
    }
    #[derive(Debug, Clone, Copy, PartialEq, Eq)]
    pub struct Helper(pub u32);
}
"""
    parser = r"""
    use clap::Parser;
    #[derive(Parser, Debug)]
    pub struct Args {
        #[arg(long)]
        pub flag: bool,
    }
"""
    node = r"""
    use godot::classes::{INode, Node};
    use godot::prelude::*;
    #[derive(GodotClass)]
    #[class(base = Node)]
    pub struct Target { base: Base<Node> }
    #[godot_api]
    impl Target {
        #[func]
        #[inline(never)]
        pub fn hit(&mut self) {}
    }
    #[godot_api]
    impl INode for Target {
        fn init(base: Base<Node>) -> Self { Self { base } }
    }
"""
    # Expected (class_id, hit, storage, from_arg_matches_or_helper) marks per module.
    expected = {
        "g_plain_node": {"class_id": "X", "hit": "Ms7_", "storage": "Ms9_"},
        "g_plain_control": {"class_id": "X", "hit": "Ms9_", "storage": "Msb_"},
        "g_plain_line_edit": {"class_id": "X", "hit": "Msa_", "storage": "Msc_"},
        "g_button_two_exports": {"class_id": "X", "hit": "Msb_", "storage": "Msd_"},
        "g_control_no_func": {"class_id": "X", "hit": "Ms9_", "storage": "Msa_"},
        "g_debug_before_godot": {"class_id": "Xs_", "hit": "Msa_", "storage": "Msc_"},
        "g_explicit_after_godot": {
            "class_id": "Xs_",
            "hit": "Msa_",
            "storage": "Msc_",
            "helper": "M",
        },
        "g_helper_derive_before": {
            "class_id": "Xs5_",
            "hit": "Msg_",
            "storage": "Msi_",
        },
        "g_helper_derive_after": {"class_id": "X", "hit": "Ms9_", "storage": "Msb_"},
    }
    # A preceding derive can shift clap even without a handwritten impl.
    direct = "pub struct A; impl A { pub fn foo() {} }"
    derive = "#[derive(Debug)] pub struct A;"
    disabled = "pub struct A; #[cfg(any())] impl A { pub fn foo() {} }"
    for mod, before, after, shifted in (
        ("g_clap_then_node", "", "", False),
        ("g_clap_impl_before", direct, "", True),
        ("g_clap_impl_after", "", direct, True),
        ("g_clap_derive_before", derive, "", True),
        ("g_clap_derive_after", "", derive, False),
        ("g_clap_disabled", disabled, "", False),
    ):
        source += f"pub mod {mod} {{{before}{parser}{node}{after}}}\n"
        source += f"pub mod {mod}_only {{{before}{parser}{after}}}\n"
        expected[mod] = {
            "class_id": "Xs4_" if shifted else "Xs3_",
            "hit": "Msd_" if shifted else "Msc_",
            "storage": "Msf_" if shifted else "Mse_",
            "clap_from": "Xs1_" if shifted else "Xs0_",
        }
        expected[mod + "_only"] = {"clap_from": expected[mod]["clap_from"]}
    return source, expected


def godot_marks(syms, expected):
    found = {mod: {} for mod in expected}
    for mod in expected:
        mhead = f"{len(mod)}{mod}"
        pat = re.compile(
            rf"([MX](?:s[0-9A-Za-z]*_)?)NtCs[0-9A-Za-z]+_5gctrl{mhead}(?![a-z0-9_])"
        )
        for raw in syms:
            m = pat.search(raw)
            if not m:
                continue
            mark = m[1]
            if "10GodotClass8class_id" in raw:
                key = "class_id"
            elif raw.endswith("6Target3hit"):
                key = "hit"
            elif "22___registration_storage7STORAGE" in raw:
                key = "storage"
            elif raw.endswith("6Helper6helper"):
                key = "helper"
            elif raw.endswith("14FromArgMatches16from_arg_matches"):
                key = "clap_from"
            else:
                continue
            previous = found[mod].setdefault(key, mark)
            require(
                previous == mark,
                ("contradictory godot/clap marks", mod, key, previous, mark),
            )
    return found


def check_godot(rustc, deps):
    godots = sorted(deps.glob("libgodot-*.rlib"))
    claps = sorted(deps.glob("libclap-*.rlib"))
    require(godots and claps, "missing matching godot or clap rlib")
    source, expected = godot_examples()
    print("Godot/clap controls:", godots[0].name, claps[0].name)
    with TemporaryDirectory() as tmp:
        obj = Path(tmp) / "godot_controls.o"
        for level in (0, 3):
            check_output(
                [
                    rustc,
                    "--crate-name",
                    "gctrl",
                    "--edition=2021",
                    "--crate-type=lib",
                    "-Csymbol-mangling-version=v0",
                    "-Ccodegen-units=1",
                    f"-Copt-level={level}",
                    "-L",
                    f"dependency={deps}",
                    "--extern",
                    f"godot={godots[0]}",
                    "--extern",
                    f"clap={claps[0]}",
                    "--emit=obj",
                    "-o",
                    obj,
                    "-",
                ],
                input=source,
                text=True,
            )
            nm = check_output(["nm", "--defined-only", "-P", obj], text=True)
            syms = [line.split()[0] for line in nm.splitlines()]
            found = godot_marks(syms, expected)
            require(
                found == expected,
                ("unexpected godot/clap impl order", level, found, expected),
            )
            for mod, suffix, mark, other in (
                ("g_plain_control", "6Target3hit", "Ms9_", "Ms8_"),
                ("g_clap_derive_before_only", "16from_arg_matches", "Xs1_", "Xs0_"),
            ):
                hit = next(s for s in syms if mod in s and s.endswith(suffix))
                wrong = hit.replace(mark + "NtCs", other + "NtCs", 1)
                require(wrong != hit, ("missing control method", mod))
                for altered in ([wrong, *syms], [*syms, wrong]):
                    try:
                        godot_marks(altered, expected)
                    except ValueError as exc:
                        require("contradictory godot/clap marks" in str(exc), str(exc))
                    else:
                        raise ValueError(("accepted contradictory method", mod))
            print(
                level,
                len(expected),
                "godot/clap cases",
                sum(len(v) for v in found.values()),
                "verified marks",
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--check", action="store_true", required=True)
    parser.add_argument("--rustc", type=Path, required=True)
    parser.add_argument(
        "--deps", type=Path, required=True, help="matching player target/release/deps"
    )
    parser.add_argument(
        "--godot",
        action="store_true",
        help="also verify GodotClass, #[godot_api], derive, and clap::Parser controls",
    )
    args = parser.parse_args()
    libs = sorted(args.deps.glob("libserde-*.rlib"))
    require(libs, "missing matching serde rlib")
    source, expected = examples()
    print(check_output([args.rustc, "--version"], text=True).strip(), libs[0].name)
    with TemporaryDirectory() as tmp:
        obj = Path(tmp) / "symbols.o"
        for level in (0, 3):
            check_output(
                [
                    args.rustc,
                    "--crate-name",
                    "sample",
                    "--edition=2021",
                    "--crate-type=lib",
                    "-Csymbol-mangling-version=v0",
                    "-Ccodegen-units=1",
                    f"-Copt-level={level}",
                    "-Dwarnings",
                    "-L",
                    f"dependency={args.deps}",
                    "--extern",
                    f"serde={libs[0]}",
                    "--emit=obj",
                    "-o",
                    obj,
                    "-",
                ],
                input=source,
                text=True,
            )
            found = {}
            for line in check_output(
                ["nm", "--defined-only", "-P", obj], text=True
            ).splitlines():
                match = METHOD.fullmatch(line.split()[0])
                if match:
                    key = int(match[2]), match[3]
                    require(key not in found, ("duplicate", key))
                    found[key] = match[1]
            require(
                found == expected,
                ("unexpected impl order", level, found.items() ^ expected.items()),
            )
            print(level, len(CASES) * 3, "placements", len(found), "method marks")
    if args.godot:
        check_godot(args.rustc, args.deps)


if __name__ == "__main__":
    main()
