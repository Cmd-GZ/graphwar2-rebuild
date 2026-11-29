#!/usr/bin/env python3
"""Create an independent source/resource bundle with vendored Rust dependencies.

Run only after the working tree is ready. --verify builds from an empty local
Cargo home/target, imports the project, runs a packet-fed UI check and renders
three real frames. It never copies an existing project DLL or original binary.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_client as launcher

REPO = launcher.REPO
SOURCE_DIRS = ("src", "client", "tools", "tests", "examples", "fixtures", "docs", "recovered-src", ".github")
EXCLUDED_DIRS = {".git", ".agent-work", ".reference", ".godot", "target", "vendor", "__pycache__",
                 ".godot-data", ".godot-cache", ".godot-config", "gw2", "node_modules"}
EXCLUDED_SUFFIXES = {".dll", ".exe", ".so", ".dylib", ".pck", ".zip", ".7z", ".apk", ".aab",
                     ".apks", ".pyc", ".pdb", ".exp", ".lib", ".uid"}
ORIGINAL_BINARIES = {"graphwar.exe", "graphwarrust.dll", "libgraphwarrust.so", "graphwar.pck"}
BUILD_TOOL_SOURCES = (
    {"name": "libclang", "version": "18.1.1",
     "url": "https://files.pythonhosted.org/packages/0b/2d/3f480b1e1d31eb3d6de5e3ef641954e5c67430d5ac93b7fa7e07589576c7/libclang-18.1.1-py2.py3-none-win_amd64.whl",
     "archive_sha256": "4dd2d3b82fab35e2bf9ca717d7b63ac990a3519c7e312f19fa8e86dcc712f7fb",
     "binary": "libclang/libclang.dll",
     "members": {"libclang-18.1.1.data/platlib/clang/native/libclang.dll": "libclang/libclang.dll",
                 "libclang-18.1.1.dist-info/LICENSE.TXT": "licenses/libclang-LICENSE.TXT",
                 "libclang-18.1.1.dist-info/METADATA": "licenses/libclang-METADATA"},
     "license_file": "licenses/libclang-LICENSE.TXT",
     "license": "Apache-2.0 WITH LLVM-exception; legacy NCSA terms also retained"},
    {"name": "nasm", "version": "3.01",
     "url": "https://www.nasm.us/pub/nasm/releasebuilds/3.01/win64/nasm-3.01-win64.zip",
     "archive_sha256": "e0ba5157007abc7b1a65118a96657a961ddf55f7e3f632ee035366dfce039ca4",
     "binary": "nasm/nasm.exe",
     "members": {"nasm-3.01/nasm.exe": "nasm/nasm.exe", "nasm-3.01/ndisasm.exe": "nasm/ndisasm.exe",
                 "nasm-3.01/LICENSE": "licenses/NASM-LICENSE"},
     "license_file": "licenses/NASM-LICENSE", "license": "BSD-2-Clause"},
)

RESOURCE_NOTICE = """RESOURCE AND RECOVERED-MATERIAL NOTICE

This bundle includes Graphwar II assets extracted from a local game sample and
recovered original scripts, scenes, themes and associated observations/fixtures.
These materials are supplied separately from the original reconstruction code's
MIT license. They are not relicensed under MIT or represented as OSI-licensed.
The original materials' ownership and redistribution terms remain with their
respective rightsholders; complete rights information is not established here.
Packaging and technical independence do not grant redistribution permission.

client/assets/MANIFEST.tsv and sounds/AUDIO_MANIFEST.tsv retain original resource
paths and extracted-byte SHA256 values. recovered-src/MANIFEST.tsv retains the
recovered-source inventory. The original game executable and game native library
are excluded. The running client library is built from this bundle's Rust source.

The repository LICENSE describes the scope of the reconstruction license.
The Windows math compatibility code retains its own ZPL-2.1 notice in source.
Vendored crates retain their distributed license and copyright files; see
licenses/DEPENDENCIES.tsv. A bundled Godot engine has separate complete license
texts and component copyright data under licenses/GODOT-*.
"""

ENGINE_LICENSE_SCRIPT = '''extends SceneTree
func _initialize() -> void:
	var destination := OS.get_cmdline_user_args()[0]
	var text := Engine.get_license_text() + "\\n"
	var licenses := Engine.get_license_info()
	var names := licenses.keys()
	names.sort()
	for license_name in names:
		text += "\\n===== " + String(license_name) + " =====\\n" + String(licenses[license_name]) + "\\n"
	var file := FileAccess.open(destination.path_join("GODOT-LICENSES.txt"), FileAccess.WRITE)
	if file == null:
		quit(1)
		return
	file.store_string(text)
	file.close()
	file = FileAccess.open(destination.path_join("GODOT-COPYRIGHT.json"), FileAccess.WRITE)
	if file == null:
		quit(1)
		return
	file.store_string(JSON.stringify(Engine.get_copyright_info(), "\\t") + "\\n")
	file.close()
	quit(0)
'''


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def run_logged(command, root, env, name, godot=False):
    log = root / "build-info" / (name + ".log")
    log.parent.mkdir(parents=True, exist_ok=True)
    command = [str(part) for part in command]
    print("+ " + subprocess.list2cmdline(command), flush=True)
    with log.open("w", encoding="utf-8") as stream:
        stream.write("command: " + subprocess.list2cmdline(command) + "\n")
        stream.flush()
        result = subprocess.run(command, cwd=root, env=env, stdout=stream, stderr=subprocess.STDOUT)
    output = log.read_text(encoding="utf-8", errors="replace")
    if result.returncode or (godot and ("ERROR:" in output or "SCRIPT ERROR:" in output)):
        raise ValueError("%s failed (exit %d); see %s\n%s" % (name, result.returncode, log, output[-8000:]))
    print("%s: exit 0, log %s" % (name, log), flush=True)
    return log


def bootstrap_build_tools(destination, local_archives):
    destination = Path(destination).expanduser().resolve()
    if destination.exists():
        raise ValueError("Build-tool bootstrap requires a new directory: " + str(destination))
    destination.mkdir(parents=True)
    sources = []
    for definition in BUILD_TOOL_SOURCES:
        name = definition["name"]
        archive = destination / "downloads" / name / definition["url"].rsplit("/", 1)[1]
        archive.parent.mkdir(parents=True)
        local = local_archives.get(name)
        if local is not None:
            shutil.copy2(local, archive)
        else:
            print("Downloading fixed public build tool: " + definition["url"], flush=True)
            with urllib.request.urlopen(definition["url"], timeout=60) as response, archive.open("wb") as output:
                shutil.copyfileobj(response, output)
        if launcher.sha256(archive) != definition["archive_sha256"]:
            raise ValueError("Build-tool archive SHA256 mismatch: " + str(archive))
        # Extract only fixed data members after authenticating the complete archive.
        with zipfile.ZipFile(archive) as package:
            for member, relative in definition["members"].items():
                target = destination / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(package.read(member))
        record = {key: value for key, value in definition.items() if key != "members"}
        record["binary_sha256"] = launcher.sha256(destination / definition["binary"])
        record["license_sha256"] = launcher.sha256(destination / definition["license_file"])
        sources.append(record)
    write(destination / "BUILD_TOOLS.json", json.dumps({"platform": "windows-x86_64",
          "libclang_path": "libclang", "nasm_directory": "nasm", "sources": sources,
          "system_prerequisites": ["Windows 10/11 x64", "Visual C++ Build Tools and Windows SDK",
                                    "Microsoft Visual C++ 2015-2022 or compatible later x64 runtime for libclang"]}, indent=2) + "\n")
    write(destination / "BOOTSTRAP.txt", """Native source-build tools, independent of the original game

Reproduce these fixed public tools from any source checkout with Python 3.10+:
  python -I -X utf8 tools/package_open.py --bootstrap-build-tools NEW_DIRECTORY

The bootstrap verifies complete archives against fixed SHA256 values before
reading their fixed DLL/executable/license members. BUILD_TOOLS.json retains
source URLs, versions, archive hashes, binary hashes and full-license paths.
The libclang wheel is the PyPI libclang 18.1.1 Windows amd64 distribution, not
an installation of the full LLVM toolchain. NASM is the official 3.01 win64
binary distribution. Download archives are not included in the final bundle.

Bundled libclang requires the Microsoft Visual C++ 2015-2022 or compatible
later x64 runtime: MSVCP140.dll, VCRUNTIME140.dll and VCRUNTIME140_1.dll.
Obtain the runtime/Build Tools from Microsoft; they are build prerequisites.
No Microsoft runtime DLL is copied from System32 or Python into this kit.
NASM only imports Windows system/UCRT components. Neither tool comes from
Graphwar. Full libclang Apache/LLVM/NCSA and NASM BSD-2-Clause texts are in
licenses/. The source launcher sets LIBCLANG_PATH and prepends the bundled
NASM directory to PATH, resolving both relative to the relocated bundle.
""")
    print("Prepared public native build tools: " + str(destination), flush=True)


def copy_build_tools(root, source):
    shutil.copytree(source, root / "build-tools", ignore=shutil.ignore_patterns("downloads", "__pycache__", "*.pyc"))
    descriptor = root / "build-tools" / "BUILD_TOOLS.json"
    info = json.loads(descriptor.read_text(encoding="utf-8"))
    for record in info["sources"]:
        for path_key, hash_key in (("binary", "binary_sha256"), ("license_file", "license_sha256")):
            path = (descriptor.parent / record[path_key]).resolve()
            if not path.is_relative_to(descriptor.parent) or launcher.sha256(path) != record[hash_key]:
                raise ValueError("Build-tool binary/license integrity mismatch: " + str(path))
    launcher.configure_build_tools({}, root)
    return info


def copy_source(destination):
    def ignore(folder, names):
        return [name for name in names if name in EXCLUDED_DIRS
                or Path(name).suffix.lower() in EXCLUDED_SUFFIXES]

    for folder in SOURCE_DIRS:
        source = REPO / folder
        if source.is_dir():
            shutil.copytree(source, destination / folder, ignore=ignore)
    for source in REPO.iterdir():
        if (source.is_file() and source.suffix.lower() not in EXCLUDED_SUFFIXES
                and (not source.name.startswith(".") or source.name in (".gitattributes", ".gitignore"))):
            shutil.copy2(source, destination / source.name)
    resource_inventory = REPO / "rsc" / "MANIFEST.tsv"
    if resource_inventory.is_file():
        (destination / "rsc").mkdir()
        shutil.copy2(resource_inventory, destination / "rsc" / "MANIFEST.tsv")
    # Preserve a project build configuration, never user credentials or a user Cargo home.
    for name in ("config.toml", "config"):
        config = REPO / ".cargo" / name
        if config.is_file():
            target = destination / ".cargo" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(config, target)
    if not (destination / "Cargo.lock").is_file() or not (destination / "LICENSE").is_file():
        raise ValueError("Source bundle requires Cargo.lock and the project LICENSE")
    # Raw FontFile.data exports are forensic copies, not duplicate runtime fonts.
    # The client uses the original .fontdata containers; do not reimport raw copies.
    raw_fonts = destination / "client" / "assets" / "recovered-fonts"
    if raw_fonts.is_dir():
        write(raw_fonts / ".gdignore", "")
    launcher.validate_assets(destination / "client" / "assets")
    assert_no_originals(destination)


def assert_no_originals(root):
    found = [str(path.relative_to(root)) for path in root.rglob("*")
             if path.name.lower() in ORIGINAL_BINARIES or path.name in ("gw2", ".reference")]
    if found:
        raise ValueError("Original/private inputs unexpectedly included: " + ", ".join(found))


def vendor_dependencies(root, cargo, env, offline):
    print("Vendoring locked dependencies into the independent source directory...", flush=True)
    command = [cargo, "vendor", "--locked", "--versioned-dirs"]
    if offline:
        command.append("--offline")
    command.append("vendor")  # Relative path keeps the generated config relocatable.
    log = root / "build-info" / "vendor.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    with log.open("w", encoding="utf-8") as stream:
        result = subprocess.run(command, cwd=root, env=env, stdout=subprocess.PIPE,
                                stderr=stream, text=True, encoding="utf-8")
    if result.returncode:
        raise ValueError("cargo vendor failed; see " + str(log))
    config = root / ".cargo" / "config.toml"
    existing = config.read_text(encoding="utf-8") if config.exists() else ""
    legacy = root / ".cargo" / "config"
    if legacy.exists():
        existing += "\n" + legacy.read_text(encoding="utf-8")
        legacy.unlink()
    if "[source." in existing:
        raise ValueError("Project Cargo source overrides require an explicit merge with vendoring configuration")
    write(config, existing.rstrip() + "\n\n" + result.stdout.strip() + "\n")


def dependency_notices(root, cargo, env):
    result = subprocess.run([cargo, "metadata", "--locked", "--offline", "--all-features",
                             "--format-version", "1"], cwd=root, env=env,
                            capture_output=True, text=True, encoding="utf-8")
    if result.returncode:
        raise ValueError("Vendored dependency metadata failed:\n" + result.stderr)
    metadata = json.loads(result.stdout)
    rows = ["name\tversion\tlicense\tmanifest\tlicense_files"]
    for package in sorted(metadata["packages"], key=lambda item: (item["name"], item["version"])):
        manifest = Path(package["manifest_path"]).resolve()
        if not manifest.is_relative_to(root):
            raise ValueError("Dependency escaped the standalone tree: " + str(manifest))
        if package["source"] is not None and not manifest.is_relative_to(root / "vendor"):
            raise ValueError("Dependency was not resolved from vendor: " + str(manifest))
        candidates = manifest.parent.rglob("*") if package["source"] is not None else manifest.parent.iterdir()
        licenses = [path.relative_to(root).as_posix() for path in candidates
                    if path.is_file() and path.name.upper().startswith(("LICENSE", "LICENCE", "COPYING", "NOTICE", "COPYRIGHT"))]
        declared = package.get("license_file")
        if declared:
            path = (manifest.parent / declared).resolve()
            if not path.is_file() or not path.is_relative_to(root):
                raise ValueError("Missing declared crate license: " + str(path))
            licenses.append(path.relative_to(root).as_posix())
        rows.append("\t".join((package["name"], package["version"], package.get("license") or "UNKNOWN",
                                manifest.relative_to(root).as_posix(), ";".join(sorted(set(licenses))))))
    write(root / "licenses" / "DEPENDENCIES.tsv", "\n".join(rows) + "\n")
    return len(metadata["packages"])


def copy_engine(root, executable, env):
    source = Path(executable).resolve()
    version = subprocess.check_output([str(source), "--version"], env=env, text=True).strip()
    if not version.startswith("4.7.2."):
        raise ValueError("This bundle requires the tested public Godot 4.7.2 engine: " + version)
    files = [source]
    if source.name.endswith("_console.exe"):
        sibling = source.with_name(source.name.replace("_console.exe", ".exe"))
        if not sibling.is_file():
            raise ValueError("Godot console launcher requires its engine executable: " + str(sibling))
        files.append(sibling)
    elif source.suffix == ".exe":
        sibling = source.with_name(source.stem + "_console.exe")
        if sibling.is_file():
            files.append(sibling)
    directory = root / "runtime" / "godot"
    directory.mkdir(parents=True)
    for path in files:
        shutil.copy2(path, directory / path.name)
    console = next((directory / path.name for path in files if path.name.endswith("_console.exe")), directory / source.name)
    gui = next((directory / path.name for path in files if not path.name.endswith("_console.exe")), console)
    (root / "licenses").mkdir(exist_ok=True)
    # Run the public engine without a project or native game library loaded.
    with tempfile.TemporaryDirectory(prefix="gw2-engine-license-") as temporary:
        script = Path(temporary) / "licenses.gd"
        write(script, ENGINE_LICENSE_SCRIPT)
        run_logged([console, "--headless", "--path", temporary, "--script", script,
                    "--", root / "licenses"], root, env, "godot-licenses", godot=True)
    return console, gui, version


def write_launchers(root, engine_gui):
    if sys.platform != "win32":
        return
    gui = engine_gui.relative_to(root).as_posix().replace("/", "\\")
    console = next((root / "runtime" / "godot").glob("*_console.exe"), engine_gui)
    console_name = console.relative_to(root).as_posix().replace("/", "\\")
    write(root / "run.cmd", '@echo off\nsetlocal\ncd /d "%~dp0"\n'
          + 'if not exist "%~dp0build-info" mkdir "%~dp0build-info"\n'
          + '"%~dp0' + console_name + '" --headless --path "%~dp0client" --import > "%~dp0build-info\\launch-import.log" 2>&1\n'
          + 'set "IMPORT_EXIT=%errorlevel%"\n'
          + 'type "%~dp0build-info\\launch-import.log"\n'
          + 'if not "%IMPORT_EXIT%"=="0" exit /b %IMPORT_EXIT%\n'
          + 'findstr /b /c:"ERROR:" /c:"SCRIPT ERROR:" "%~dp0build-info\\launch-import.log" > nul\n'
          + 'if not errorlevel 1 exit /b 1\n'
          + '"%~dp0' + gui + '" --path "%~dp0client" %*\n')
    write(root / "build-offline.cmd", '@echo off\nsetlocal\ncd /d "%~dp0"\n'
          + 'set "CARGO_HOME=%~dp0.build\\cargo-home"\n'
          + 'set "CARGO_TARGET_DIR=%~dp0.build\\target"\n'
          + 'set "CARGO_NET_OFFLINE=true"\n'
          + 'python -I -X utf8 tools\\run_client.py prepare --offline --godot "%~dp0'
          + console_name + '" %*\n')


def verify_standalone(root, cargo, engine, env):
    assert_no_originals(root)
    isolated = env.copy()
    isolated["CARGO_HOME"] = str(root / ".build" / "cargo-home")
    isolated["CARGO_TARGET_DIR"] = str(root / ".build" / "target")
    isolated["CARGO_NET_OFFLINE"] = "true"
    isolated["GW2_BROKER_ADDR"] = ""
    for key in ("CARGO_BUILD_TARGET", "CARGO_ENCODED_RUSTFLAGS", "RUSTFLAGS", "GW2_NET_SERVER",
                "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER", "CARGO_BUILD_RUSTC_WRAPPER",
                "CARGO_BUILD_RUSTC_WORKSPACE_WRAPPER", "LIBCLANG_PATH", "NASM"):
        isolated.pop(key, None)
    launcher.configure_build_tools(isolated, root)
    if Path(isolated["CARGO_HOME"]).exists() or Path(isolated["CARGO_TARGET_DIR"]).exists():
        raise ValueError("Independent verification must start with an empty Cargo home and target")
    Path(isolated["CARGO_HOME"]).mkdir(parents=True)
    command = [sys.executable, "-I", "-X", "utf8", root / "tools" / "run_client.py",
               "prepare", "--offline", "--cargo", cargo, "--godot", engine]
    run_logged(command, root, isolated, "offline-build-and-import")
    run_logged([sys.executable, "-I", "-X", "utf8", root / "tools" / "run_client.py", "assets"],
               root, isolated, "assets-without-original")
    run_logged([engine, "--headless", "--path", root / "client", "--script", "res://tools/setup_check.gd"],
               root, isolated, "standalone-setup-check", godot=True)
    frames = root / "build-info" / "frames"
    frames.mkdir()
    run_logged([engine, "--path", root / "client", "--rendering-method", "gl_compatibility",
                "--write-movie", frames / "mainmenu.png", "--fixed-fps", "60", "--quit-after", "3"],
               root, isolated, "standalone-render", godot=True)
    if not list(frames.glob("*.png")):
        raise ValueError("The standalone renderer did not write a PNG frame")
    library = root / "client" / ("gw2_rebuild.dll" if sys.platform == "win32" else
                                 "libgw2_rebuild.dylib" if sys.platform == "darwin" else "libgw2_rebuild.so")
    if not library.is_file():
        raise ValueError("Source build did not produce the client library: " + str(library))
    return {"cargo_home": isolated["CARGO_HOME"], "cargo_target_dir": isolated["CARGO_TARGET_DIR"],
            "libclang_path": isolated.get("LIBCLANG_PATH"), "nasm": isolated.get("NASM"),
            "offline": True, "original_binaries_present": False,
            "library": library.relative_to(root).as_posix(), "library_sha256": launcher.sha256(library)}


def bundle_files(root):
    for path in root.rglob("*"):
        relative = path.relative_to(root)
        if (path.is_file() and relative.as_posix() != "PACKAGE_MANIFEST.tsv"
                and not any(part in (".build", ".godot", "__pycache__") for part in relative.parts)):
            yield path


def manifest(root):
    rows = ["# file\tkind\tbytes\tsha256"]
    for path in sorted(bundle_files(root)):
        relative = path.relative_to(root)
        kind = "dependency" if relative.parts[0] == "vendor" else "bundle"
        rows.append("%s\t%s\t%d\t%s" % (relative.as_posix(), kind, path.stat().st_size, launcher.sha256(path)))
    write(root / "PACKAGE_MANIFEST.tsv", "\n".join(rows) + "\n")
    return len(rows) - 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="New independent directory outside this repository")
    parser.add_argument("--check", type=Path, help="Verify an existing bundle's complete byte manifest")
    parser.add_argument("--cargo", help="Cargo executable used to vendor/build")
    parser.add_argument("--build-tools", type=Path, help="Prepared public libclang/NASM kit with BUILD_TOOLS.json")
    parser.add_argument("--bootstrap-build-tools", type=Path, help="Create a new fixed, hash-checked Windows native SDK kit")
    parser.add_argument("--libclang-wheel", type=Path, help="Use this local pinned wheel instead of downloading during bootstrap")
    parser.add_argument("--nasm-archive", type=Path, help="Use this local pinned NASM archive instead of downloading during bootstrap")
    parser.add_argument("--godot", help="Public Godot 4.7.2 executable to bundle, with its complete embedded licenses")
    parser.add_argument("--without-engine", action="store_true", help="Source/resource bundle; Godot remains a prerequisite")
    parser.add_argument("--offline", action="store_true", help="Vendor only crates already cached; verification is always offline")
    parser.add_argument("--verify", action="store_true", help="Build/import/check/render with independent empty Cargo directories")
    parser.add_argument("--keep-build-cache", action="store_true", help="Retain the independent verification cache for diagnosis")
    args = parser.parse_args()
    if args.bootstrap_build_tools:
        bootstrap_build_tools(args.bootstrap_build_tools,
                              {"libclang": args.libclang_wheel, "nasm": args.nasm_archive})
        return 0
    if args.check:
        root = args.check.expanduser().resolve()
        listed = launcher.verify_manifest(root, "PACKAGE_MANIFEST.tsv", 0)
        actual = {path.resolve() for path in bundle_files(root)}
        unexpected = sorted(path.relative_to(root).as_posix() for path in actual - listed)
        if unexpected:
            raise ValueError("Unlisted bundle files: " + ", ".join(unexpected))
        assert_no_originals(root)
        print("Verified %d bundle files; no unlisted files." % len(listed))
        return 0
    if args.out is None:
        parser.error("--out is required unless --check is used")
    root = args.out.expanduser().resolve()
    if root.is_relative_to(REPO) or root.exists():
        raise ValueError("--out must be a new directory outside the source repository: " + str(root))
    launcher.validate_assets()
    cargo = launcher.executable(args.cargo, "CARGO", "cargo", [Path.home() / ".cargo" / "bin" / "cargo.exe"])
    engine = launcher.godot_executable(args.godot) if not args.without_engine else None
    if args.verify and engine is None:
        raise ValueError("--verify requires the bundled engine; omit --without-engine")
    build_tools = args.build_tools
    if build_tools is None and (REPO / "build-tools" / "BUILD_TOOLS.json").is_file():
        build_tools = REPO / "build-tools"
    if args.verify and sys.platform == "win32" and build_tools is None:
        raise ValueError("Windows --verify requires --build-tools KIT; prepare it with --bootstrap-build-tools first")
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    root.mkdir(parents=True)
    copy_source(root)
    tools_info = copy_build_tools(root, build_tools) if build_tools is not None else None
    write(root / "RESOURCE_NOTICE.txt", RESOURCE_NOTICE)
    vendor_dependencies(root, cargo, env, args.offline)
    dependencies = dependency_notices(root, cargo, env)
    engine_version = None
    if engine:
        engine, gui, engine_version = copy_engine(root, engine, env)
        write_launchers(root, gui)
    verification = verify_standalone(root, cargo, engine, env) if args.verify else None
    write(root / "PACKAGE_INFO.json", json.dumps({"source": "complete selected working-tree directories, including untracked files",
          "dependency_packages": dependencies, "engine_version": engine_version,
          "native_build_tools": tools_info,
          "resource_rights": "Original/recovered materials retain their own rights; not represented as MIT/OSI licensed",
          "verification": verification}, ensure_ascii=False, indent=2) + "\n")
    if args.verify and not args.keep_build_cache:
        shutil.rmtree(root / ".build")
    files = manifest(root)
    print("Standalone bundle: %s (%d inventoried files, %d Rust packages)" % (root, files, dependencies))
    print("Offline build/import/run: " + ("verified" if verification else
          "not performed; build before launching (build-offline.cmd or tools/run_client.py prepare --offline)"))
    print("Original game binaries are absent. Resource rights are described in RESOURCE_NOTICE.txt.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print("[package_open] " + str(error), file=sys.stderr)
        sys.exit(1)
