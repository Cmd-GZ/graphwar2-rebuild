"""Compare an unbuilt player export with the complete tree of one Git commit."""
from __future__ import annotations

import argparse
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


def _manifest(repo: Path, commit: str):
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", commit):
        raise ValueError("a full commit ID is required")

    def git(*args, data=None):
        return subprocess.check_output(["git", "--no-replace-objects", *args], cwd=repo, input=data)

    if git("cat-file", "-t", commit).strip() != b"commit":
        raise ValueError("expected a Git commit")
    # Work from the complement of research-only paths. No git archive, glob of
    # the checkout, or copy of the exporter's selected paths.
    objects = {}
    for row in git("ls-tree", "-rz", "--full-tree", commit).split(b"\0")[:-1]:
        info, path = row.split(b"\t", 1)
        mode, kind, oid = info.split()
        name = path.decode("utf-8")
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


def _check_view_aliases(files):
    """The source scene and the launcher must select the same desktop scripts."""
    expected = {
        f"client/{p.name}": (stat.S_IFLNK, p.relative_to("client").as_posix().encode())
        for p in map(PurePosixPath, files)
        if p.parent == PurePosixPath("client/src/views") and p.suffix == ".gd"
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
