"""Inspect only existing player-library symbols and object relocations."""

import argparse
from hashlib import sha256
from pathlib import Path
import re
import subprocess

from impl_groups import check_producer
from itch_reference import require

methods = [
    "update_transform",
    "remove_function",
    "update_function",
    "update_function_fade",
    "draw",
]
plane = "GraphwarPlane::draw"
markers = {
    "update_transform": ["set_position", "set_width", "set_scale", "set_joint_mode"],
    "remove_function": ["queue_free", "remove_entry"],
    "update_function": ["set_default_color", "add_point_full"],
    "update_function_fade": ["set_default_color"],
    "draw": ["get_point_count"] + ["get_point_position", "draw_circle_full"] * 5,
}


def run(*cmd, data=None):
    p = subprocess.run(cmd, input=data, capture_output=True, check=True)
    return p.stdout


def kind(raw):
    if re.fullmatch(
        r"_RNvX\w+14graphwar_plane\w+13GraphwarPlane\w+8IControl4draw", raw
    ):
        return plane
    if "15function_drawer" in raw and "14FunctionDrawer" in raw:
        for method in methods:
            if ("14FunctionDrawer" + str(len(method)) + method) in raw:
                require(
                    re.fullmatch(
                        r"_RNvMNtCs\w+_11gw2_rebuild15function_drawerNtB2_14FunctionDrawer"
                        + str(len(method))
                        + method,
                        raw,
                    ),
                    raw,
                )
                return method
    return None


def syms(path, archive=False):
    found = {}
    for row in (
        run(
            "llvm-nm",
            "-A" if archive else "--defined-only",
            "--format=posix",
            "--print-size",
            path,
        )
        .decode()
        .splitlines()
    ):
        obj, sep, payload = row.partition("]: ") if archive else ("", " ", row)
        if (
            not sep
            or "GraphwarPlane" not in payload
            and "FunctionDrawer" not in payload
        ):
            continue
        raw, typ, loc, length = payload.split()
        method = kind(raw)
        if method and typ != "U":
            require(typ in ("T", "t") and method not in found, row)
            found[method] = (raw, obj.split("[")[-1], int(loc, 16), int(length, 16))
    return found


def check_file(so):
    ar = so.with_suffix(".rlib")
    nm, obj = syms(so), syms(ar, True)
    print(so.name, "linked and archived", len(obj))
    require(plane in nm and set(nm) in [{plane}, {plane, *methods}], sorted(nm))
    require(nm.keys() == obj.keys(), [nm.keys(), obj.keys()])
    refs = {key: [] for key in nm}
    for name in sorted({parts[1] for parts in obj.values()}):
        body = run("llvm-ar", "p", ar, name)
        reloc = run("llvm-objdump", "-r", "-C", "-", data=body).decode()
        keys = {
            ".text." + raw: key
            for key, (raw, unit, *_rest) in obj.items()
            if unit == name
        }
        key = None
        for line in reloc.splitlines():
            if line.startswith("RELOCATION RECORDS FOR ["):
                key = keys.get(
                    line.removeprefix("RELOCATION RECORDS FOR [").removesuffix("]:")
                )
            elif key and re.match(r"^[0-9a-f]{16} ", line):
                off, typ, target = line.split(None, 2)
                if "FunctionDrawer>::" in target and "closure" not in target:
                    t = target.split("FunctionDrawer>::")[1].split("-")[0]
                    require(t in methods and typ == "R_X86_64_PLT32", line)
                    refs[key].append((int(off, 16), "call." + t))
                elif "function_drawer::FunctionData)>>::remove_entry::" in target:
                    refs[key].append((int(off, 16), "remove_entry"))
                elif "godot_core::" in target:
                    tail = target.rsplit("::", 1)[-1].split("-")[0]
                    if tail in sum(markers.values(), []):
                        refs[key].append((int(off, 16), tail))
    for key in [plane, *methods]:
        if key not in obj:
            continue
        raw, unit, _, size = obj[key]
        linked, _, loc, length = nm[key]
        require((raw, size) == (linked, length), key)
        cgu = unit.split("-cgu.")[1].split(".")[0]
        print(
            f"  {key} CGU={cgu} VA={loc:x} len={length:x}",
            " ".join(f"{x}@{i:x}" for i, x in refs[key]),
        )
    seen = [x for _, x in refs[plane]]
    if len(nm) == 1:
        require(
            seen
            == sum(list(markers.values())[:-1], []) + ["queue_free"] + markers["draw"],
            seen,
        )
    else:
        require(
            [x for x in seen if x.startswith("call.")]
            == ["call." + m for m in methods],
            seen,
        )
        require([x for x in seen if not x.startswith("call.")] == ["queue_free"], seen)
        for key in methods:
            require([x for _, x in refs[key]] == markers[key], refs[key])
    return len(nm) - 1


def main():
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--check", action="store_true", required=True)
    cli.add_argument("--linux96v0", required=True, type=Path)
    cli.add_argument("--linux99", required=True, type=Path)
    args = cli.parse_args()
    for profile, root in (("linux96v0", args.linux96v0), ("linux99", args.linux99)):
        print(profile)
        for file, digest in {
            "function_drawer.rs": "09cc81d334c74b341f89a121df8fcf05f956dcafc40d797b55564952c6a55617",
            "graphwar_plane.rs": "2258223742b3f655d8390d17f8af5804e966e582210c75537799ca768b297923",
        }.items():
            path = root / "source" / "src" / file
            require(sha256(path.read_bytes()).hexdigest() == digest, file)
        for stage in ("baseline", "client", "candidate"):
            so = root / (stage + ".so")
            check_producer(profile, so.read_bytes())
            expected = (
                0 if stage == "baseline" and profile == "linux96v0" else len(methods)
            )
            require(check_file(so) == expected, (profile, stage, expected))


if __name__ == "__main__":
    main()
