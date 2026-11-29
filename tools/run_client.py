#!/usr/bin/env python3
"""Build and run the source client, including assets from a local PCK or EXE."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

REPO = Path(__file__).resolve().parent.parent
CLIENT = REPO / "client"


def executable(value, env_key, name, candidates):
    choice = value or os.environ.get(env_key) or shutil.which(name)
    if choice:
        found = shutil.which(choice) or str(Path(choice).expanduser().resolve())
        if Path(found).is_file():
            return str(Path(found).resolve())
        raise ValueError("%s executable does not exist: %s" % (name, choice))
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    raise ValueError("Set %s or pass --%s to select the %s executable" % (env_key, name, name))


def negative_probe_policy(driver):
    """Exact diagnostics for existing deliberate probes, scoped by originating script."""
    if driver == "signal_classes_check.gd":
        return [
            (r"ERROR: \[panic [^\r\n]+[\\/]godot-core-0\.5\.5[\\/]src[\\/]storage[\\/]mod\.rs:38\]",
             r"Gd<T>::bind_mut\(\) failed, already bound; T = gw2_rebuild::graphwar_button::node_class::GraphwarButton\.(?s:.*?)_check_button \(res://tools/signal_classes_check\.gd:216\)", 1),
            (re.escape("SCRIPT ERROR: Invalid call. Nonexistent function '_gui_input (via call)' in base 'GraphwarFunctionInput'."),
             r"at: _probe_virtual_call \(res://tools/signal_classes_check\.gd:\d+\)", 1),
        ]
    if driver != "recovered_view_check.gd":
        return []
    rules = []
    def exact(message, origin, count=1):
        rules.append((re.escape(message), re.escape("res://tools/recovered/" + origin + ")"), count))
    for message, line in (
            ('Could not find type "AdView" in the current scope.', 4),
            ('Identifier "MobileAds" not declared in the current scope.', 13),
            ('Identifier "AdSize" not declared in the current scope.', 27),
            ('Identifier "AdPosition" not declared in the current scope.', 27),
            ('Identifier "AdView" not declared in the current scope.', 27),
            ('Identifier "AdRequest" not declared in the current scope.', 31),
            ('Cannot infer the type of "ad_request" variable because the value doesn\'t have a set type.', 31),
            ('Identifier "AdListener" not declared in the current scope.', 47),
            ('Cannot infer the type of "ad_listener" variable because the value doesn\'t have a set type.', 47),
            ('Could not find type "LoadAdError" in the current scope.', 49)):
        exact("SCRIPT ERROR: Parse Error: " + message, "Ad_holder.gd:%d" % line)
    rules.append((re.escape('ERROR: Failed to load script "res://tools/recovered/Ad_holder.gd" with error "Parse error".'),
                  r"at: load \(modules/gdscript/gdscript_resource_format\.cpp:\d+\)", 1))
    for node, origin, count in (
            ("/root/GraphwarRootNode/Ad_holder", "AdContainer.gd:7", 2),
            ("/root/GraphwarRootNode", "Android_mediastore_holder.gd:8", 1),
            ("../../../LeftControls/LeftTopButtonsContainer", "ExtraOptionsHBox.gd:7", 1),
            ("/root/GraphwarRootNode", "IAP_IOS.gd:18", 1),
            ("IAP_Android", "IAP_holder.gd:9", 1),
            ("/root/GraphwarRootNode", "IOS_album_holder.gd:8", 1),
            ("../../../../PlaneContainer", "ShowExtraButtons.gd:8", 1),
            ("/root/GraphwarRootNode", "android_iap.gd:47", 1)):
        qualifier = "absolute path attempted from" if node.startswith("/") else "relative to"
        message = re.escape('ERROR: Node not found: "%s" (%s "' % (node, qualifier))
        message += r'/root/(?:@[A-Za-z0-9_]+@\d+/)*@[A-Za-z0-9_]+@\d+"\)\.'
        rules.append((message, re.escape("res://tools/recovered/" + origin + ")"), count))
    for message, origin, count in (
            ("Invalid access to property or key 'ad_loaded' on a base object of type 'null instance'.", "AdContainer.gd:8", 2),
            ("Cannot call method 'get_node' on a null value.", "ExtraOptionPad.gd:4", 1),
            ("Invalid access to property or key 'item_rect_changed' on a base object of type 'null instance'.", "ExtraOptionsHBox.gd:8", 1),
            ("Attempt to call function 'log' in base 'null instance' on a null instance.", "IAP_IOS.gd:36", 1),
            ("Invalid access to property or key 'purchase_confirmed' on a base object of type 'null instance'.", "IAP_holder.gd:9", 1),
            ("Invalid access to property or key 'item_rect_changed' on a base object of type 'null instance'.", "ShowExtraButtons.gd:9", 1),
            ("Cannot call method 'get_node' on a null value.", "ViewFunctionPad.gd:4", 1),
            ("Invalid access to property or key 'ad_loaded' on a base object of type 'GraphwarAdSwitch'.", "AdContainer.gd:8", 1),
            ("Attempt to call function 'log' in base 'null instance' on a null instance.", "android_iap.gd:116", 1)):
        exact("SCRIPT ERROR: " + message, origin, count)
    for line in (6, 7, 8):
        exact('ERROR: Parameter "child" is null.', "PlayerTabContainer.gd:%d" % line)
    return rules


def check_engine_errors(blocks, driver=None):
    rules = negative_probe_policy(driver)
    counts = [0] * len(rules)
    unexpected = []
    for block in blocks:
        for index, (header, origin, limit) in enumerate(rules):
            if re.fullmatch(header, block[0].strip()) and re.search(origin, "".join(block[1:])) and counts[index] < limit:
                counts[index] += 1
                break
        else:
            unexpected.append("".join(block).strip())
    missing = ["Expected %d occurrence(s) of %s, observed %d" % (limit, header, counts[index])
               for index, (header, _origin, limit) in enumerate(rules) if counts[index] != limit]
    if unexpected or missing:
        raise ValueError("Godot diagnostic verification failed:\n" + "\n".join(unexpected + missing))
    if rules:
        print("CHECK_DRIVER %s: matched %d exact expected diagnostics; no unexpected errors." %
              (driver, sum(counts)), flush=True)


def run(command, env, godot=False, negative_driver=None):
    command = [str(part) for part in command]
    print("+ " + subprocess.list2cmdline(command), flush=True)
    engine_errors = []
    current_error = []
    with subprocess.Popen(command, cwd=REPO, env=env, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                          errors="replace", bufsize=1) as process:
        for line in process.stdout:
            print(line, end="", flush=True)
            if godot and re.match(r"^(?:SCRIPT )?ERROR:", line):
                if current_error:
                    engine_errors.append(current_error)
                current_error = [line]
            elif current_error:
                if not line.strip() or line[:1].isspace():
                    current_error.append(line)
                else:
                    engine_errors.append(current_error)
                    current_error = []
        status = process.wait()
    if current_error:
        engine_errors.append(current_error)
    if status:
        raise subprocess.CalledProcessError(status, command)
    if godot:
        check_engine_errors(engine_errors, negative_driver)


def run_check_driver(godot, driver, env, client=None):
    driver = Path(driver)
    run([godot, "--headless", "--path", CLIENT if client is None else client,
         "--script", "res://tools/" + driver.name], env,
        godot=True, negative_driver=driver.name)


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_manifest(root, name, file_column):
    """Verify extracted bytes using the extractor's existing manifest format."""
    root = Path(root).resolve()
    manifest = root / name
    if not manifest.is_file():
        raise ValueError("Missing asset manifest: " + str(manifest))
    files = set()
    for number, line in enumerate(manifest.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip() or line.startswith("#"):
            continue
        columns = line.split("\t")
        if len(columns) != 4:
            raise ValueError("Malformed asset manifest: %s:%d" % (manifest, number))
        relative = Path(columns[file_column])
        path = (root / relative).resolve()
        if relative.is_absolute() or not path.is_relative_to(root) or path in files:
            raise ValueError("Invalid/duplicate asset path: %s:%d" % (manifest, number))
        try:
            size = int(columns[2])
            int(columns[3], 16)
        except ValueError as error:
            raise ValueError("Invalid size/SHA256: %s:%d" % (manifest, number)) from error
        if size < 0 or len(columns[3]) != 64:
            raise ValueError("Invalid size/SHA256: %s:%d" % (manifest, number))
        if not path.is_file():
            raise ValueError("Missing asset: " + str(path))
        if path.stat().st_size != size or sha256(path) != columns[3].lower():
            raise ValueError("Asset size/SHA256 mismatch: " + str(path))
        files.add(path)
    if not files:
        raise ValueError("Empty asset manifest: " + str(manifest))
    return files


def validate_assets(asset_dir=None):
    """Check completeness and both manifests without opening an original sample."""
    assets = Path(asset_dir) if asset_dir is not None else CLIENT / "assets"
    problems = []
    for script, folder in ((REPO / "tools" / "extract_assets.py", assets),
                           (CLIENT / "src" / "audio" / "extract_audio.py", assets / "sounds")):
        result = subprocess.run([sys.executable, "-I", "-X", "utf8", str(script), "--check",
                                 "--out", str(folder)], cwd=REPO, capture_output=True,
                                text=True, encoding="utf-8")
        if result.returncode:
            problems.append((result.stdout + result.stderr).strip())
    count = 0
    for folder, manifest, column in ((assets, "MANIFEST.tsv", 1),
                                     (assets / "sounds", "AUDIO_MANIFEST.tsv", 0)):
        try:
            count += len(verify_manifest(folder, manifest, column))
        except (ValueError, OSError) as error:
            problems.append(str(error))
    settings = assets / "original_project_settings.json"
    try:
        data = json.loads(settings.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or not data:
            problems.append("Invalid original project settings: " + str(settings))
    except (ValueError, OSError) as error:
        problems.append("Cannot read original project settings %s: %s" % (settings, error))
    if problems:
        raise ValueError("Extracted assets are not ready:\n" + "\n".join(problems))
    return count


def prepare_assets(sample, env):
    if sample is None:
        try:
            count = validate_assets()
        except ValueError as error:
            sample = REPO / "gw2" / "Graphwar.exe"
            if not sample.is_file():
                raise ValueError(str(error) + "\nDefault sample is absent: " + str(sample)
                                 + "\nProvide --sample PATH once to extract assets, or restore the verified asset files.") from error
        else:
            print("Verified %d extracted assets; no original sample is required." % count, flush=True)
            return
    sample = Path(sample).expanduser().resolve()
    if not sample.is_file():
        raise ValueError("Requested extraction sample does not exist: " + str(sample))
    run([sys.executable, "-I", "-X", "utf8", REPO / "tools" / "extract_assets.py",
         "--pck", sample], env)
    count = validate_assets()
    print("Verified %d extracted assets after extraction." % count, flush=True)


def godot_executable(value=None):
    engines = []
    for folder in (REPO / "runtime" / "godot", REPO / ".reference" / "godot"):
        engines.extend(sorted(folder.glob("Godot*"),
                              key=lambda path: (not path.name.endswith("_console.exe"), path.name)))
    engines = [path for path in engines if path.is_file() and
               (path.suffix == ".exe" if sys.platform == "win32" else path.suffix not in (".zip", ".exe"))]
    if not value and not os.environ.get("GODOT") and engines:
        value = str(engines[0])
    return executable(value, "GODOT", "godot", engines)


def configure_build_tools(env, repo=None, tools_dir=None):
    """Use the redistributable native SDK kit when it accompanies the source."""
    tools = Path(tools_dir) if tools_dir is not None else (Path(repo) if repo is not None else REPO) / "build-tools"
    descriptor = tools / "BUILD_TOOLS.json"
    if not descriptor.is_file():
        if tools_dir is not None:
            raise ValueError("Native build toolkit descriptor is missing: " + str(descriptor))
        return
    info = json.loads(descriptor.read_text(encoding="utf-8"))
    for key, binary in (("libclang_path", "libclang.dll"), ("nasm_directory", "nasm.exe")):
        folder = (tools / info.get(key, "")).resolve()
        if not folder.is_relative_to(tools.resolve()) or not (folder / binary).is_file():
            raise ValueError("Native build toolkit is incomplete: %s (%s)" % (descriptor, binary))
        if key == "libclang_path":
            env["LIBCLANG_PATH"] = str(folder)
        else:
            env["NASM"] = str(folder / binary)
            env["PATH"] = str(folder) + os.pathsep + env.get("PATH", "")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", nargs="?", default="run",
                        choices=("assets", "build", "prepare", "run", "check", "selftest", "shots"))
    parser.add_argument("--sample", type=Path,
                        help="Explicitly re-extract this PCK/EXE, even when assets are already verified")
    parser.add_argument("--godot", help="Godot 4.7.x executable (or GODOT)")
    parser.add_argument("--cargo", help="cargo executable (or CARGO)")
    parser.add_argument("--build-tools", type=Path, help="Public native SDK kit; defaults to this source tree's build-tools/")
    parser.add_argument("--debug", action="store_true", help="Use the faster development build")
    parser.add_argument("--offline", action="store_true", help="Use cached Cargo dependencies only")
    parser.add_argument("--out", type=Path, default=REPO / ".agent-work" / "client" / "shots")
    args = parser.parse_args()
    env = os.environ.copy()
    env["PYTHONUTF8"] = "1"
    env["GW2_PYTHON"] = sys.executable

    if args.mode != "build" or args.sample is not None:
        prepare_assets(args.sample, env)
    if args.mode == "assets":
        return 0

    configure_build_tools(env, tools_dir=args.build_tools)
    cargo = executable(args.cargo, "CARGO", "cargo", [Path.home() / ".cargo" / "bin" / "cargo.exe",
                                                      Path.home() / ".cargo" / "bin" / "cargo"])
    # A release MSVC DLL should run on a machine without a separate VC runtime install.
    if sys.platform == "win32" and not args.debug:
        env["RUSTFLAGS"] = env.get("RUSTFLAGS", "") + " -C target-feature=+crt-static"
    command = [cargo, "build", "--locked", "--features", "gdext-bindings", "--lib",
               "--example", "serve_match"]
    if not args.debug:
        command.append("--release")
    if args.offline:
        command.append("--offline")
    run(command, env)
    target = Path(env.get("CARGO_TARGET_DIR", "target"))
    if not target.is_absolute():
        target = REPO / target
    profile = target.resolve() / ("debug" if args.debug else "release")
    library = ("gw2_rebuild.dll" if sys.platform == "win32" else
               "libgw2_rebuild.dylib" if sys.platform == "darwin" else "libgw2_rebuild.so")
    shutil.copy2(profile / library, CLIENT / library)
    env["GW2_NET_SERVER"] = str(profile / "examples" / ("serve_match.exe" if sys.platform == "win32"
                                                       else "serve_match"))
    if args.mode == "build":
        return 0

    godot = godot_executable(args.godot)
    version = subprocess.check_output([godot, "--version"], env=env, text=True).strip()
    if not version.startswith("4.7."):
        raise ValueError("This resource pack requires Godot 4.7.x; selected " + version)
    run([godot, "--headless", "--path", CLIENT, "--import"], env, godot=True)
    if args.mode == "prepare":
        return 0
    if args.mode == "check":
        for driver in sorted((CLIENT / "tools").glob("*_check.gd")):
            if driver.stem == "official_flow_check":
                continue  # Official room interaction is an explicit separate --live check.
            run_check_driver(godot, driver, env)
    elif args.mode == "shots":
        args.out.mkdir(parents=True, exist_ok=True)
        run([godot, "--path", CLIENT, "--rendering-method", "gl_compatibility", "--",
             "--shots=" + str(args.out.resolve())], env, godot=True)
    elif args.mode == "selftest":
        run([godot, "--headless", "--path", CLIENT, "--", "--selftest"], env, godot=True)
    else:
        run([godot, "--path", CLIENT], env, godot=True)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print("[run_client] " + str(error), file=sys.stderr)
        sys.exit(1)
