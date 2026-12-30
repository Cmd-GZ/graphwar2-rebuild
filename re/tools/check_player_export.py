"""Compare an unbuilt player export with the complete tree of one Git commit."""
from __future__ import annotations

import argparse
import csv
from io import BytesIO
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess

WORKFLOW = ".github/workflows/native.yml"


def _public(name: str) -> None:
    """Refuse unknown tracked inputs, including media, before requesting blobs."""
    path = PurePosixPath(name)
    head = path.parts[0]
    if len(path.parts) == 1:
        ok = name in {
            ".gitattributes", ".gitignore", "Cargo.lock", "Cargo.toml", "README.md",
            "build.cmd", "build.sh", "play.cmd",
        }
    elif head == "client":
        ok = (
            path.parts[1] not in {"assets", "sounds", ".godot"}
            and (path.name == ".gitignore" or path.suffix in {
                ".gd", ".gdextension", ".godot", ".import", ".md", ".py",
                ".remap", ".sh", ".tres", ".tscn", ".uid",
            })
        )
    elif head == "build_support":
        ok = path.suffix in {".gd", ".ps1", ".py", ".toml"}
    elif head in {"src", "compat"}:
        ok = path.suffix == ".rs"
    else:
        ok = name in {"rsc/MANIFEST.tsv", WORKFLOW}
    if not ok:
        raise ValueError(f"unreviewed player input in commit: {name}")


def _expected(name: str, raw: bytes) -> bytes:
    """Independently derive the allowed deltas from committed blobs."""
    if name == WORKFLOW:
        # Validate the range by the original command sites, independently of titles.
        start = raw.index(b"\n      - name: Check test accounting and binary validation\n")
        stop = raw.index(b"\n      - name: Build and load a clean player library without re/\n")
        if start >= stop or raw[start:stop].count(b"\n      - ") != 5:
            raise ValueError("review the research jobs in the native workflow")
        data = raw[:start] + raw[stop:]
        commands = b"run: python re/tools/native_ci.py "
        if data.count(commands) != 3:
            raise ValueError("review the standalone player commands")
        data = data.replace(commands, b"run: python -E -s -B -X utf8 build_support/player_ci.py ")
        return data.replace(
            b"a clean player library without re/\n", b"the standalone player library\n", 1
        ).replace(
            b"the library for iPhoneOS without re/\n", b"the standalone library for iPhoneOS\n", 1
        )
    if name in {"build.cmd", "play.cmd"}:
        return raw.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
    if name == "Cargo.toml":
        header = b'[workspace]\nmembers = [".", "re"]\ndefault-members = [".", "re"]\n\n'
        if not raw.startswith(header):
            raise ValueError("review standalone Cargo workspace")
        data = b"[workspace]\n\n" + raw[len(header):]
        default = b'\ndefault = ["video-codecs"]\n'
        player = b'\nplayer-build = ["gdext-bindings"]\n'
        if data.count(default) != 1 or data.count(player) != 1 or b"\nstandalone =" in data:
            raise ValueError("review standalone Cargo features")
        return data.replace(default, b'\ndefault = ["player-build"]\n', 1).replace(
            player,
            b'\nplayer-build = ["gdext-bindings", "standalone"]\nstandalone = []\n', 1
        )
    if name == "Cargo.lock":
        result, n = re.subn(
            rb'(?ms)^\[\[package\]\]\nname = "gw2-re"\n.*?(?=^\[\[package\]\]\n|\Z)', b"", raw
        )
        if n != 1 or b'\nname = "gw2-rebuild"\n' not in result:
            raise ValueError("review research package in Cargo.lock")
        return result
    if name == "README.md":
        # The full notice and all player material must survive unchanged.
        start = raw.index(b"\n## Repository Layout\n")
        stop = raw.index(b"\n## Notice & Licensing\n", start)
        return raw[:start] + raw[stop:]
    if name == "client/README.md":
        stop = raw.index(b"\n## Developer Workflow\n")
        return raw[:stop].rstrip(b"\n") + b"\n"
    return raw


def _check_modules(names, ledger: bytes):
    """Resolve the module census in the selected commit, independently of the checkout."""
    lines = (line for line in ledger.decode("utf-8").splitlines() if not line.startswith("#"))
    rows = csv.DictReader(lines, delimiter="\t")
    modules = [f"src/{row['module']}" for row in rows if row["android"] == "yes"]
    actual = {name for name in names if name.startswith("src/") and name != "src/lib.rs"}
    if (len(modules) != 82 or len(actual) != 82 or actual != set(modules)
            or "src/graphwar_video_writer.rs" not in actual
            or any(not re.fullmatch(r"src/[a-z0-9_]+\.rs", name) for name in actual)):
        raise ValueError("player modules differ from the selected commit's 82 original modules")


def _check_recovered(objects, recovered):
    """Check the original views and scenes without exporting the research copy."""
    excluded = {"function_buttons.tscn", "function_buttons_no_control.tscn", "line_2d.tscn"}
    originals = {n for n in recovered if "/" not in n and n.endswith(".tscn")} - excluded
    scenes = {"client/name_label.tscn": "name_label.tscn", "client/scenes/main.tscn": "main.tscn"}
    for name in originals - set(scenes.values()):
        target = "game_setup.tscn" if name == "GameSetup.tscn" else name
        scenes["client/scenes/screens/" + target] = name
    actual = {n for n in objects if n.startswith("client/") and not n.startswith("client/tools/")
              and n.endswith(".tscn")}
    if len(scenes) != 22 or actual != scenes.keys():
        raise ValueError("expected the 22 desktop scenes")
    views = {n: PurePosixPath(n).name for n in objects if n.startswith("client/src/views/") and n.endswith(".gd")}
    # Two desktop themes load imported fonts supplied at build time.
    shims = {"campaign_button_theme_2.tres", "game_menu_icon_theme.tres"}
    themes = {n: PurePosixPath(n).name for n in objects if n.startswith("client/scenes/aliases/")
              and n.endswith(".tres") and PurePosixPath(n).name not in shims}
    if len(themes) != 15 or any("client/scenes/aliases/" + n not in objects for n in shims):
        raise ValueError("expected 15 recovered resources and two desktop shims")
    for name, base in sorted((scenes | views | themes).items()):
        if objects[name][1] != recovered.get(base):
            raise ValueError(f"desktop file differs from recovered text in the selected commit: {name}")


def _manifest(repo: Path, commit: str):
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit):
        raise ValueError("a full commit ID is required")

    def git(*args, data=None):
        return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=repo, input=data)

    if git("cat-file", "-t", commit).strip() != b"commit":
        raise ValueError("expected a Git commit")
    # Work from the complement of research-only paths. No git archive, glob of
    # the checkout, or copy of the exporter's selected paths.
    objects, recovered = {}, {}
    for row in git("ls-tree", "-rz", "--full-tree", commit).split(b"\0")[:-1]:
        info, path = row.split(b"\t", 1)
        mode, kind, oid = info.split()
        name = path.decode("utf-8")
        if name.startswith("re/recovered-src/") and mode == b"100644":
            recovered[name.removeprefix("re/recovered-src/")] = oid
        if name.startswith("re/") or name == "AGENTS.md":
            continue
        _public(name)
        if kind != b"blob" or mode not in (b"100644", b"100755", b"120000"):
            raise ValueError(f"unsupported Git mode: {name}")
        objects[name] = (int(mode, 8), oid)
    anchors = {
        "src/lib.rs", "Cargo.toml", "Cargo.lock", "client/scenes/main.tscn",
        "client/gw2rebuild.gdextension.uid", "rsc/MANIFEST.tsv", "compat/math/mod.rs",
        "build.sh", "build.cmd", "play.cmd", "build_support/build_client.py",
        "README.md", "client/README.md", ".gitignore", ".gitattributes",
    }
    if "build_support/player_ci.py" in objects:
        anchors.update({WORKFLOW, "build_support/player_checks.py", "build_support/player_smoke.py"})
    else:
        objects.pop(WORKFLOW, None)
    if anchors - objects.keys():
        raise ValueError("incomplete source commit")
    _check_recovered(objects, recovered)
    _check_modules(objects, git("cat-file", "blob", f"{commit}:re/fixtures/module_denom_audit.tsv"))
    query = b"".join(oid + b"\n" for _, oid in objects.values())
    stream = BytesIO(git("cat-file", "--batch", data=query))
    files = {}
    for name, (mode, oid) in objects.items():
        actual, kind, size = stream.readline().split()
        data = stream.read(int(size))
        if actual != oid or kind != b"blob" or stream.read(1) != b"\n":
            raise ValueError(f"bad Git object: {name}")
        files[name] = mode, _expected(name, data)
    return files


def _reparse(st):
    return getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT


def _check_remaps(files):
    """Follow each original resource path to its desktop destination."""
    remaps = {p for p in files if re.fullmatch(r"client/[^/]+\.remap", p)}
    destinations = {n for n in files if re.fullmatch(r"client/scenes/(screens/[^/]+\.tscn|aliases/[^/]+\.tres)", n)}
    destinations.add("client/assets/button_font.res")
    if len(remaps) != 38 or len(destinations) != 38:
        raise ValueError("expected 38 desktop resource remaps")
    for name in sorted(remaps):
        logical = PurePosixPath(name).stem
        target = {"GameSetup.tscn": "game_setup.tscn", "button_font.tres": "button_font.res"}.get(logical, logical)
        match = re.fullmatch(rb'\[remap\]\n\npath="res://([^"]+)"\n', files[name][1])
        path = "client/" + match[1].decode("utf-8") if match else ""
        if path not in destinations or PurePosixPath(path).name != target:
            raise ValueError(f"wrong desktop remap in selected source: {name}")
        destinations.remove(path)


def _check_view_aliases(files):
    """The source scene and the launcher must select the same desktop scripts."""
    views = [PurePosixPath(n) for n in files if n.startswith("client/src/views/") and n.endswith(".gd")]
    if len(views) != 44 or any(p.parent != PurePosixPath("client/src/views") for p in views):
        raise ValueError("expected 44 flat desktop views")
    expected = {
        f"client/{p.name}": (stat.S_IFLNK, p.relative_to("client").as_posix().encode())
        for p in views
    }
    expected["client/Ad_holder.gd"] = (stat.S_IFLNK, b"tools/recovered_ad_holder_stub.gd")
    aliases = {name for name in files if re.fullmatch(r"client/[^/]+[.]gd", name)}
    for name, (mode, _) in files.items():
        # Only the desktop view aliases have a Windows text-link fallback.
        if stat.S_ISLNK(mode) and name not in expected:
            raise ValueError(f"unreviewed player link: {name}")
    for name in sorted(aliases | expected.keys()):
        if files.get(name) != expected.get(name):
            raise ValueError(f"desktop script alias disagrees with staging: {name}")

    # Only check the resources copied by stage_views. Test scenes under
    # client/tools have their own scripts and are never in the player.
    resources = {n for n in files if n == "client/name_label.tscn" or (
        n.startswith("client/scenes/") and n.endswith((".tscn", ".tres"))
    )}
    available = resources | {n.removesuffix(".remap") for n in files if re.fullmatch(r"client/[^/]+\.remap", n)}
    # Use the shipping index, not the files selected by the staging glob.
    index = files["rsc/MANIFEST.tsv"][1].decode("utf-8").splitlines()
    imports = {"client/" + p for row in index if (p := row.split("\t", 1)[0]).endswith(".svg.import")
               and not p.startswith("addons/")}
    imports.update({"client/ComicRelief-Bold.ttf.import", "client/EraserRegular.ttf.import"})
    if len(imports) != 144 or imports != {name for name in files if name.endswith(".import")}:
        raise ValueError("desktop imports differ from the texture index and font list")
    for name in sorted(imports):
        original = name.removesuffix(".import")
        product = PurePosixPath(original.removeprefix("client/")).with_suffix(
            ".fontdata" if original.endswith(".ttf") else ".ctex"
        )
        actual = re.findall(rb'(?m)^\s*path\s*=\s*"([^"]*)"', files[name][1])
        if actual != [f"res://assets/{product}".encode()]:
            raise ValueError(f"wrong desktop import: {name}")
        available.add(original)
        available.add("client/assets/" + str(product))
    referenced = set()
    for name in sorted(resources):
        for row in files[name][1].split(b"\n"):
            if not re.match(rb'\s*\[ext_resource\b', row):
                continue
            paths = re.findall(rb'\bpath\s*=\s*"res://([^"]+)"', row)
            if len(paths) != 1:
                raise ValueError(f"invalid desktop resource in {name}")
            path = "client/" + paths[0].decode("utf-8")
            if re.search(rb'\btype\s*=\s*"Script"', row):
                referenced.add(path)
            elif path not in available:
                raise ValueError(f"missing desktop resource in {name}: {path}")
    if referenced != aliases:
        raise ValueError(f"desktop script references differ from aliases: {sorted(referenced ^ aliases)}")


def _check_tree(root: Path, files, *, windows: bool):
    # A matching checkout can still lack the executable bit required by ./build.sh.
    if "build.sh" not in files or files["build.sh"][0] != 0o100755:
        raise ValueError("expected an executable build.sh in the source commit")
    root_stat = root.lstat()
    if not stat.S_ISDIR(root_stat.st_mode) or _reparse(root_stat):
        raise ValueError("export root must be a real directory")
    directories = {str(d) for name in files for d in PurePosixPath(name).parents}
    missing = set(files)
    counts = dict(files=0, symlinks=0, text_links=0, posix_modes=0)
    todo = [root]
    while todo:
        directory = todo.pop()
        for path in directory.iterdir():
            name = path.relative_to(root).as_posix()
            st = path.lstat()
            if stat.S_ISDIR(st.st_mode) and not _reparse(st) and name in directories:
                todo.append(path)
                continue
            if name not in missing:
                raise ValueError(f"unexpected path: {name}")
            missing.remove(name)
            mode, data = files[name]
            if stat.S_ISLNK(mode):
                # All player aliases point directly to exported regular files.
                target = (PurePosixPath(name).parent / data.decode("utf-8")).as_posix()
                if target not in files or not stat.S_ISREG(files[target][0]):
                    raise ValueError(f"unresolved player link in commit: {name}")
                if not windows:
                    if not stat.S_ISLNK(st.st_mode) or os.fsencode(os.readlink(path)) != data:
                        raise ValueError(f"wrong link: {name}")
                    counts["symlinks"] += 1
                    continue
                counts["text_links"] += 1
            else:
                counts["files"] += 1
            if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or _reparse(st):
                raise ValueError(f"expected a regular file: {name}")
            if not windows:
                if stat.S_IMODE(st.st_mode) != stat.S_IMODE(mode):
                    raise ValueError(f"wrong permissions: {name}")
                counts["posix_modes"] += 1
            if st.st_size != len(data) or path.read_bytes() != data:
                raise ValueError(f"wrong bytes: {name}")
    if missing:
        raise ValueError(f"missing exported file: {min(missing)}")
    _check_view_aliases(files)
    _check_remaps(files)
    return counts


def check_export(repo: Path, commit: str, root: Path):
    """Compare against Git blobs, never the checkout or a second archive."""
    return _check_tree(root, _manifest(repo, commit), windows=os.name == "nt")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("commit")
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    print(args.commit, check_export(Path(__file__).resolve().parents[2], args.commit, args.root))
