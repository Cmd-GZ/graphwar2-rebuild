"""Offline player startup and verification using only self-supplied or synthetic assets."""

from __future__ import annotations

import configparser
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys

from player_checks import (
    DESKTOP_TARGETS, check_binary, check_video_variant, direct_player_inputs,
    player_input_errors, source_modules,
)


def make_test_font(path: Path):
    """Draw tiny synthetic glyphs. Only this CI check needs fontTools."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.ttGlyphPen import TTGlyphPen

    font = FontBuilder(1000, isTTF=True)
    font.font.recalcTimestamp = False
    font.font["head"].created = font.font["head"].modified = 3_800_000_000
    outline = TTGlyphPen(None)
    outline.moveTo((50, 0))
    outline.lineTo((50, 700))
    outline.lineTo((550, 700))
    outline.lineTo((550, 0))
    outline.closePath()
    block = outline.glyph()
    glyphs = {".notdef": block, "space": TTGlyphPen(None).glyph(), "box": block}
    font.setupGlyphOrder(list(glyphs))
    font.setupCharacterMap({32: "space", **dict.fromkeys(range(33, 127), "box")})
    font.setupGlyf(glyphs)
    font.setupHorizontalMetrics(
        {name: (600, 0 if name == "space" else 50) for name in glyphs}
    )
    font.setupHorizontalHeader(ascent=800, descent=-200)
    font.setupNameTable(
        {
            "familyName": "CI Boxes",
            "styleName": "Regular",
            "fullName": "CI Boxes Regular",
            "psName": "CIBoxes-Regular",
        }
    )
    font.setupOS2(
        sTypoAscender=800, sTypoDescender=-200, usWinAscent=800, usWinDescent=200
    )
    font.setupPost()
    font.save(str(path))


def unlinked(path: Path) -> Path:
    """Only follow real directories and files inside the fresh build."""
    if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
        raise ValueError(f"unexpected build link: {path}")
    return path


def verify_placeholders(assets: Path):
    """Check the input mode in addition to the builder's manifest validation."""
    marker = json.loads(
        unlinked(assets / "ASSET_PACK.json").read_text(encoding="utf-8")
    )
    if (
        marker["mode"] != "placeholder"
        or marker["base"] is not None
        or marker["overlays"] != []
        or marker["fill_missing"] is not True
        or marker["counts"]
        != {
            "textures": 142,
            "fonts": 2,
            "resources": 1,
            "sounds": 6,
            "placeholders": 148,
        }
    ):
        raise ValueError("expected a purely synthetic asset pack")
    from asset_pack import TEXTURE_SLOTS

    def origins(path, filename):
        rows = unlinked(path).read_text(encoding="utf-8").splitlines()
        header = "# source\tfile" if filename == 1 else "# file\tsource"
        if not rows or rows[0] != header + "\tbytes\tsha256":
            raise ValueError(f"invalid manifest header: {path.name}")
        result = []
        for row in rows[1:]:
            fields = row.split("\t")
            if len(fields) != 4:
                raise ValueError(f"invalid manifest row: {path.name}")
            result.append((fields[filename], fields[1 - filename]))
        return sorted(result)

    font = "placeholder:system-font:CIBoxes.ttf"
    graphics = {
        slot["staged"]: "placeholder:svg" if slot["required"] else "placeholder:transparent"
        for slot in TEXTURE_SLOTS.values()
    }
    graphics.update({
        "ComicRelief-Bold.fontdata": font, "EraserRegular.fontdata": font,
        "button_font.res": font + " (button_font)",
    })
    audio = {f"{key}.mp3": "placeholder:silent-mp3" for key in ("explosion", "squash", "spark", "pop", "unpop")}
    audio["humm.wav"] = "placeholder:humm-pcm16-16k"
    if (origins(assets / "MANIFEST.tsv", 1) != sorted(graphics.items())
            or origins(unlinked(assets / "sounds") / "AUDIO_MANIFEST.tsv", 0) != sorted(audio.items())):
        raise ValueError("expected generated CI textures, fonts and sounds")
    if unlinked(assets / "button_font.res").read_bytes() != unlinked(assets / "ComicRelief-Bold.fontdata").read_bytes():
        raise ValueError("expected generated CI button font")


def verify_imported_audio(client: Path):
    """Check the clean project's runtime copies and the actual import outputs."""
    from client_assets import verify_sounds

    verify_sounds(client)
    sounds = unlinked(client / "sounds")
    imported = unlinked(unlinked(client / ".godot") / "imported")
    effects = {"explosion", "squash", "spark", "pop", "unpop"}
    if {f.stem for f in sounds.glob("*.mp3")} != effects:
        raise ValueError("unexpected runtime sound slots")
    for name in effects:
        resource = f"{name}.mp3"
        meta = unlinked(sounds / (resource + ".import")).read_text(encoding="utf-8").splitlines()
        caches = list(imported.glob(f"{resource}-*.mp3str"))
        if (len(caches) != 1 or f'path="res://.godot/imported/{caches[0].name}"' not in meta
                or f'source_file="res://sounds/{resource}"' not in meta):
            raise ValueError(f"missing or duplicate audio import: {resource}")
        with unlinked(caches[0]).open("rb") as file:
            if file.read(4) != b"RSRC":
                raise ValueError(f"invalid imported audio: {resource}")


_SGR = re.compile(r"\x1b\[[0-9;]*m")


def engine_errors(text, *, smoke=False):
    # Wine can report exit code zero even after Godot logs a crash at shutdown.
    lines = _SGR.sub("", text).splitlines()
    errors = ("ERROR:", "panicked at", "CrashHandlerException:", "Program crashed with signal")
    fatal = ("handle_crash:", "FATAL:", "fatal runtime error:", "terminate called", "Stack overflow")
    issues = [line for line in lines
              if line.lstrip().startswith(fatal) or any(reason in line for reason in errors)]
    if not any(line.strip() for line in lines):
        issues.append("Godot 未输出日志")
    elif lines.count("GW2_CLIENT_READY") != (1 if smoke else 0):
        issues.append("Godot 就绪标记缺失、重复或阶段不符")
    return issues


def check_engine_output(name, log, rc, text):
    issues = engine_errors(text, smoke=name == "smoke")
    if rc or issues:
        lines = issues or text.splitlines()[-4:]
        raise ValueError(f"Godot {name} 失败，详见 {log}\n" + "\n".join(lines[:4]))


def verify_import(client: Path):
    """Use the editor's outputs, independent of localized progress and version banners."""
    config = unlinked(unlinked(client / ".godot") / "extension_list.cfg")
    if not config.is_file():
        raise ValueError("missing Godot import registration")
    entries = [line.strip() for line in config.read_text(encoding="utf-8-sig").splitlines()
               if line.strip() and not line.lstrip().startswith(("#", ";"))]
    if entries != ["res://gw2rebuild.gdextension"]:
        raise ValueError("unexpected Godot import registration")
    verify_imported_audio(client)


def verify_views(stage: Path, *, source: Path):
    """Verify staged desktop resources before import and on the published client."""
    views = unlinked(unlinked(source / "src") / "views")
    scripts = {f.name: f for f in views.glob("*.gd")}
    scripts["Ad_holder.gd"] = unlinked(source / "tools") / "recovered_ad_holder_stub.gd"
    scenes = unlinked(source / "scenes")
    resources = [source / "name_label.tscn", *scenes.rglob("*.tscn"), *scenes.rglob("*.tres")]
    remaps = {"button_font.tres.remap": "assets/button_font.res"}
    referenced = set()
    for original in resources:
        name = original.relative_to(source)
        target = stage
        for part in name.parts:
            target = unlinked(target / part)
        data = target.read_bytes() if target.is_file() else None
        if data is None or data != unlinked(original).read_bytes():
            raise ValueError(f"unexpected staged file: {name}")
        if name.parent in (Path("scenes/screens"), Path("scenes/aliases")):
            logical = "GameSetup.tscn" if name.name == "game_setup.tscn" else name.name
            remaps[logical + ".remap"] = name.as_posix()
        # Recovered resources have one ext_resource per line. Resolve the
        # published basename even when Git checked out the aliases as text.
        for line in data.decode("utf-8").splitlines():
            if not re.match(r"\s*\[ext_resource\b", line):
                continue
            fields = dict(re.findall(r'\b(type|path)\s*=\s*"([^"]*)"', line))
            path = fields.get("path", "")
            if fields.get("type") == "Script":
                if not path.startswith("res://") or path[6:] not in scripts:
                    raise ValueError(f"missing desktop script in {name}: {path}")
            else:
                referenced.add(path)
    available = {"res://" + p.relative_to(source).as_posix() for p in resources}
    available.update("res://" + name.removesuffix(".remap") for name in remaps)
    # No Godot import cache or artwork is required to follow the resource names.
    for folder in ("", "faces", "skins", "hats", "ranks"):
        for src in unlinked(source / folder).glob("*.import"):
            logical = src.relative_to(source).with_suffix("")
            if logical.suffix not in (".svg", ".ttf"):
                raise ValueError(f"unexpected desktop import: {logical}")
            suffix = ".ctex" if logical.suffix == ".svg" else ".fontdata"
            target = "res://assets/" + logical.with_suffix(suffix).as_posix()
            staged = unlinked(unlinked(stage / folder) / src.name)
            for path in (unlinked(src), staged):
                lines = path.read_text(encoding="utf-8").splitlines()
                if [line for line in lines if re.match(r"\s*path\s*=", line)] != [f'path="{target}"']:
                    raise ValueError(f"wrong desktop import: {logical}")
            available.update(("res://" + logical.as_posix(), target))
    if missing := referenced - available:
        raise ValueError(f"missing desktop resource: {min(missing)}")
    for folder in (source, stage):
        if {p.name for p in folder.glob("*.remap")} != remaps.keys():
            raise ValueError("unexpected desktop remap list")
        for name, path in remaps.items():
            lines = unlinked(folder / name).read_text(encoding="utf-8").splitlines()
            if lines != ["[remap]", "", f'path="res://{path}"']:
                raise ValueError(f"wrong desktop remap: {name}")
    for name, canonical in scripts.items():
        staged = unlinked(stage / name)
        if not staged.is_file() or staged.read_bytes() != unlinked(canonical).read_bytes():
            raise ValueError(f"unexpected staged script: {name}")


def verify_launch_files(client: Path, *, source: Path):
    """Tie the checked library and scene to this project's desktop selectors."""
    def config(name):
        path = unlinked(client / name)
        if not path.is_file():
            raise ValueError(f"missing Godot {name}")
        cfg = configparser.ConfigParser(delimiters=("=",), interpolation=None)
        cfg.optionxform = str
        # project.godot starts with config_version before the first named section.
        cfg.read_string("[header]\n" + path.read_text(encoding="utf-8-sig"))
        return cfg

    app = config("project.godot")["application"]
    if {k: v for k, v in app.items() if k.split(".")[0] == "run/main_scene"} != {
        "run/main_scene": '"res://scenes/main.tscn"'
    }:
        raise ValueError("smoke scene differs from the player entry")
    ext = config("gw2rebuild.gdextension")
    expected = {}
    for system, arch, file in DESKTOP_TARGETS.values():
        for mode in ("debug", "release"):
            key = f"macos.{mode}" if system == "Darwin" else f"{system.lower()}.{mode}.{arch}"
            expected[key] = f'"res://{file}"'
    desktop = {k: v for k, v in ext["libraries"].items() if not k.startswith("android.")}
    if desktop != expected or ext["configuration"]["entry_symbol"] != '"gdext_rust_init"':
        raise ValueError("unexpected desktop GDExtension mapping")
    actual = unlinked(client / "smoke.gd")
    expected = unlinked(unlinked(source / "build_support") / "client_smoke.gd")
    if not actual.is_file() or not expected.is_file() or actual.read_bytes() != expected.read_bytes():
        raise ValueError("unexpected staged file: smoke.gd")
    views = unlinked(source / "client")
    if not (views / "scenes/main.tscn").is_file():
        raise ValueError("missing scenes/main.tscn")
    verify_views(client, source=views)


_WINDOWS_GNU = "x86_64-pc-windows-gnu"


def _portable_target(windows, video, expected_target):
    if not windows or video or expected_target not in (None, _WINDOWS_GNU):
        raise ValueError("portable MinGW requires Windows x64 GNU without video codecs")
    return _WINDOWS_GNU


def verify_build(
    root: Path,
    *,
    windows: bool,
    video: bool,
    placeholder: bool = False,
    macos: bool = False,
    expected_target: str | None = None,
    portable_mingw: bool = False,
):
    if windows and macos:
        raise ValueError("conflicting platform selections")
    if portable_mingw:
        expected_target = _portable_target(windows, video, expected_target)
    work = unlinked(root / ".gw2-build")
    client = unlinked(work / "client")
    if os.path.lexists(root / "re") or list(work.glob("player-*")):
        raise ValueError("research member or leftover build staging tree")
    expected = "asset-pack-v1" if placeholder else "2.0.60"
    if unlinked(client / ".gw2-ready").read_text(encoding="ascii").splitlines() != [expected, "sounds-v1"]:
        raise ValueError(f"expected {expected} resources")
    verify_import(client)
    verify_launch_files(client, source=root)
    if placeholder:
        verify_placeholders(unlinked(client / "assets"))

    for name in ("import", "smoke"):
        log = unlinked(work / f"{name}.log")
        if not log.is_file():
            raise ValueError(f"missing Godot {name} log")
        check_engine_output(name, log, 0, log.read_text(encoding="utf-8", errors="replace"))
    name = "gw2_rebuild.dll" if windows else "libgw2_rebuild.so"
    if macos:
        name = "libgw2_rebuild.dylib"
    libraries = []
    for directory in unlinked(work / "target").glob("*"):
        if unlinked(directory).is_dir():
            release = unlinked(directory / "release")
            candidate = unlinked(release / name)
            if candidate.is_file():
                libraries.append(candidate)
    if len(libraries) != 1:
        raise ValueError(f"expected one fresh release library, found {len(libraries)}")
    library = libraries[0]
    target = library.parent.parent.name
    if expected_target is not None and target != expected_target:
        raise ValueError(f"expected smoke target {expected_target}, found {target}")
    if macos:
        if DESKTOP_TARGETS.get(target) != ("Darwin", platform.machine().lower(), name):
            raise ValueError(f"expected a native macOS release target, found {target}")
    elif windows:
        if target not in ("x86_64-pc-windows-msvc", _WINDOWS_GNU):
            raise ValueError(f"expected a Windows x64 target, found {target}")
    elif target != "x86_64-unknown-linux-gnu":
        raise ValueError(f"expected a Linux x86-64 target, found {target}")
    # Both Windows toolchains produce PE32+ for the same processor.
    check_binary(library, "x86_64-pc-windows-msvc" if windows else target)
    binary = library.read_bytes()
    if not binary or unlinked(client / name).read_bytes() != binary:
        raise ValueError("installed client does not contain the newly built extension")
    check_video_variant(binary, video=video)
    files = direct_player_inputs(root.resolve(), library)
    errors = player_input_errors(
        files, source_modules(root), windows=windows, macos=macos, video_codecs=video,
        portable_mingw=portable_mingw,
    )
    if errors:
        raise ValueError("\n".join(errors))
    counts = {
        key: sum(p.startswith(key + "/") for p in files)
        for key in ("src", "compat", "re")
    }
    print(
        f"{target}/{name} sha256={hashlib.sha256(binary).hexdigest()} "
        f"inputs={counts} GW2_CLIENT_READY"
    )
    return counts


def run_smoke(
    root: Path, scratch: Path, package: Path | None, godot: Path, video: bool,
    *, expected_target: str | None = None, portable_mingw: bool = False,
):
    """Run the real offline entry in a fresh source directory and private home."""
    from client_toolchain import supplied_godot

    windows = sys.platform == "win32"
    if portable_mingw:
        expected_target = _portable_target(windows, video, expected_target)
    if package is not None:
        package = package.resolve(strict=True)
    godot = supplied_godot(godot).resolve(strict=True)
    inputs = {
        name: (root / name).read_bytes() for name in ("Cargo.toml", "Cargo.lock")
    }
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith("GW2_") or k in ("GW2_GITHUB", "GW2_RUST")
    }
    for key in (
        "PYTHONPATH",
        "PYTHONHOME",
        "BASH_ENV",
        "CARGO_TARGET_DIR",
        "CARGO_BUILD_TARGET_DIR",
        "CARGO_BUILD_BUILD_DIR",
        "RUSTC_WRAPPER",
        "RUSTC_WORKSPACE_WRAPPER",
    ):
        env.pop(key, None)
    # Keep the offline compiler and dependency caches when moving HOME.
    # Godot on macOS also uses ~/Library, independently of the XDG paths.
    for key, folder in (("CARGO_HOME", ".cargo"), ("RUSTUP_HOME", ".rustup")):
        cache = (
            Path(env[key]).expanduser() if env.get(key) else Path.home() / folder
        )
        env[key] = str(cache.absolute())
    home = scratch / "home"
    home.mkdir()
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),
        CFFIXED_USER_HOME=str(home),
        CARGO_NET_OFFLINE="true",
        GODOT=str(godot),
        GW2_BROKER_ADDR="off",
        GW2_PCK=str(package or scratch / "disabled.pck"),
        GW2_PYTHON=sys.executable,
        PYTHONNOUSERSITE="1",
        PYTHONDONTWRITEBYTECODE="1",
    )
    for key in (
        "XDG_CACHE_HOME",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
        "APPDATA",
        "LOCALAPPDATA",
    ):
        path = scratch / key.lower()
        path.mkdir()
        env[key] = str(path)
    command = [str(root / "build.cmd")] if windows else ["./build.sh"]
    if package is None:
        font = scratch / "CIBoxes.ttf"
        make_test_font(font)
        command += ["--fill-missing", "--fallback-font", str(font)]
    else:
        command.append(str(package))
    command += ["--godot", str(godot), "--offline", "--build-only"]
    if portable_mingw:
        command.append("--portable")
    if video:
        command.append("--video-codecs")
    subprocess.run(command, cwd=root, env=env, check=True)
    work = unlinked(root / ".gw2-build")
    client = unlinked(work / "client")
    assets = unlinked(client / "assets")
    validate = [
        sys.executable,
        "-E",
        "-s",
        "-B",
        "-X",
        "utf8",
        "build_support/extract_assets.py",
        "--check",
        "--checked-mode",
        "--out",
        str(assets),
    ]
    if package is not None:
        validate.append("--strict-original")
    verified = subprocess.run(validate, cwd=root, env=env, check=True, stdout=subprocess.PIPE)
    expected = b"original" if package is not None else b"placeholder"
    if (verified.stdout or b"").splitlines() != [expected]:
        raise ValueError("missing or wrong asset check result")
    for name, data in inputs.items():
        if unlinked(root / name).read_bytes() != data:
            raise ValueError(f"build modified {name}")
    return verify_build(
        root,
        windows=windows,
        macos=sys.platform == "darwin",
        video=video,
        placeholder=package is None,
        expected_target=expected_target,
        portable_mingw=portable_mingw,
    )
