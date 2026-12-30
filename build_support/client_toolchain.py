"""Local tools for the desktop player, with pinned downloads and no installers."""
from contextlib import contextmanager
import hashlib
from http.client import HTTPException
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from time import monotonic
from urllib.request import urlopen
from zipfile import ZipFile

WINDOWS = sys.platform == "win32"
SUPPORT = Path(__file__).resolve().parent
ROOT = SUPPORT.parent
WORK = ROOT / ".gw2-build"
CACHE = WORK / "downloads"
TOOLS = WORK / "tools"
RUST = "1.99.0"
TRIPLE = "x86_64-pc-windows-gnu"
# Portable Rust downloads dated archives directly, without rustup. Each
# mirror has a separate sparse index with its own crate download endpoint.
RUST_SOURCES = {
    "direct": ("https://static.rust-lang.org", None),
    "rsproxy": ("https://rsproxy.cn", "https://rsproxy.cn/index/"),
    "ustc": ("https://mirrors.ustc.edu.cn/rust-static", "https://mirrors.ustc.edu.cn/crates.io-index/"),
    "sjtu": ("https://mirrors.sjtug.sjtu.edu.cn/rust-static",
             "https://mirrors.sjtug.sjtu.edu.cn/crates.io-index/"),
}
# https://static.rust-lang.org/dist/channel-rust-1.99.0.toml, minimal GNU host
RUST_COMPONENTS = {
    "llvm-tools": "977aad42852c34b4d0489a8a3fbd997b5f3e71d907fd4d256daea8f5ecba70e7",
    "cargo": "36dc7cba4be341c5a6cb3e10f660c4565b6f87f318d3cb87519b2cfe8c630bca",
    "rustc": "015f770c3ca0b3226a24fe159f30b03782a91679ba16159f7d83550f768fb795",
    "rust-std": "a2382bf189d5621e09db647da419a8e1d4c604d60941cb116da00ce34042b1dd",
    "rust-mingw": "ad2b4b41362a99a86e20a8dbcec4be81b99f2d507f6408a72c7a139bc1919080",
}
# https://github.com/godotengine/godot-builds/releases/download/4.7.2-stable/SHA512-SUMS.txt
GODOT = "4.7.2"
GITHUB_PROXY = "https://gh-proxy.org/"
GIT_SOURCES = (
    "https://github.com/darkskygit/minimp4.rs?rev=f528d5dba523f926b575c1f1f60274233890d0c7",
    "https://github.com/godot-rust/gdext?rev=477501f5318e9a46535dd5a187a9dd7eb1fc9d36",
    "https://github.com/godot-rust/godot4-prebuilt?branch=release-v0.5",
)
PREBUILT_COMMIT = "3a0f8c3db2157974b18e14acb1d082ea4b6dcf5c"
CARGO_PROXY = SUPPORT / "cargo-github-proxy.toml"
GODOT_BUILDS = {
    "win32": ("win64.exe",
              "83decd58fdf67b9d657958a1ae6bf1929c20785315a81effe245874cdc57acb7"
              "09bf868e00778a96984338c1b29dafdb453c6847747694621c6ecf5da2259993"),
    "linux": ("linux.x86_64",
              "9aa00f7a605200940bce3027a567b782f49bd8e940dd06ae9e987bd65aee1b14"
              "67edd56ed84fcdcbdd44354bf613bdbb4e5d2913e925850368e150c59ed54c65"),
    "darwin": ("macos.universal",
               "38aa16e5bba2083941fc5b3e54be0089bd4cc35e32415f5b9fd9a8a6a7b98182"
               "55d44532ea8ef94b5aef56c4b407c2d634fa4f657e4ebe681ebbf59b7bac69ca"),
}
ENGINE_SUFFIX, ENGINE_SHA = GODOT_BUILDS.get(sys.platform, GODOT_BUILDS["linux"])
ENGINE = f"Godot_v{GODOT}-stable_{ENGINE_SUFFIX}"
MAC_EXECUTABLE = Path("Contents/MacOS/Godot")
MAC_HOSTS = {"x86_64": "x86_64-apple-darwin", "arm64": "aarch64-apple-darwin"}


def github_mode():
    mode = os.environ.get("GW2_GITHUB", "auto").strip().lower()
    if mode not in ("auto", "direct", "proxy"):
        raise ValueError("GW2_GITHUB 仅支持 auto、direct 或 proxy")
    return mode


def rust_sources():
    mode = os.environ.get("GW2_RUST", "auto").strip().lower()
    if mode == "auto":
        return list(RUST_SOURCES)
    if mode == "mirror":
        return [key for key in RUST_SOURCES if key != "direct"]
    if mode in RUST_SOURCES:
        return [mode]
    raise ValueError("GW2_RUST 仅支持 auto、mirror、direct、rsproxy、ustc 或 sjtu")


def download(url, digest, offline, *, github_release=False, rust_servers=None, cache=None):
    """Only publish a complete archive whose digest matches a pinned release."""
    cache = CACHE if cache is None else cache
    dest = cache / url.rsplit("/", 1)[-1]
    cache.mkdir(parents=True, exist_ok=True)

    def valid(path):
        h = hashlib.sha256() if len(digest) == 64 else hashlib.sha512()
        with path.open("rb") as src:
            for block in iter(lambda: src.read(1024 * 1024), b""):
                h.update(block)
        return h.hexdigest() == digest

    if dest.is_file() and valid(dest):
        return dest
    if offline:
        raise ValueError(f"离线缓存缺失或损坏，请先联网运行一次或校验 {dest}")
    sources = [url]
    if rust_servers is not None:
        sources = [f"{server}/{url}" for server in rust_servers]
    elif github_release:
        mode = github_mode()
        if mode != "direct":
            sources = ([url] if mode == "auto" else []) + [GITHUB_PROXY + url]
    errors = []
    with TemporaryDirectory(dir=cache) as tmp:
        partial = Path(tmp) / dest.name
        for index, source in enumerate(sources):
            print(f"下载并校验 {source}", flush=True)
            try:
                started = monotonic()
                report = started + 3
                with urlopen(source, timeout=15) as src, partial.open("wb") as out:
                    while block := src.read1(256 * 1024):
                        out.write(block)
                        now = monotonic()
                        if now - started >= 600:
                            raise TimeoutError("单站下载超过 10 分钟")
                        if now >= report:
                            print(f"  已下载 {out.tell() / 1048576:.1f} MiB", flush=True)
                            report = now + 3
                if not valid(partial):
                    raise ValueError(f"{dest.name} 校验失败，未使用下载内容")
            except (OSError, HTTPException, ValueError) as error:
                errors.append(f"{source} 下载失败。{error}")
                if source != sources[-1]:
                    print(f"{errors[-1]}，尝试下一个站点。", flush=True)
                continue
            partial.replace(dest)
            if rust_servers is not None and index:
                # Keep the successful server first for the remaining components.
                rust_servers[:] = rust_servers[index:] + rust_servers[:index]
            return dest
    raise ValueError("\n".join(errors) + f"\n也可手动将 {sources[0]} 保存到 {dest} 再重试。")


def supplied_godot(explicit):
    """Only command strings may search PATH. A Path already identifies a local file."""
    if explicit is None:
        explicit = os.environ.get("GODOT")
        if not explicit:
            return None
    if explicit == "":
        raise ValueError("--godot 不能为空")
    if isinstance(explicit, str):
        # Do not replace a missing explicit *.exe with *.exe.exe via PATHEXT.
        if not os.path.dirname(explicit) or (WINDOWS and not Path(explicit).suffix):
            explicit = shutil.which(explicit) or explicit
    source = Path(explicit).expanduser()
    engine = source.resolve()
    # A bundle link and its target need not have the same extension.
    if sys.platform == "darwin" and engine.is_dir() and (
        source.suffix.lower() == ".app" or engine.suffix.lower() == ".app"
    ):
        engine /= MAC_EXECUTABLE
    return engine


def engine_file():
    if sys.platform == "darwin" and not WINDOWS:
        return Path("Godot.app") / MAC_EXECUTABLE
    return Path(ENGINE)


def godot_path(explicit, offline, *, work=None):
    supplied = supplied_godot(explicit)
    macos = sys.platform == "darwin" and not WINDOWS
    relative = engine_file()
    tools = TOOLS if work is None else work / "tools"
    install = tools / ENGINE
    engine = install / relative
    if supplied is not None:
        engine = supplied
    elif not engine.is_file():
        existing = ROOT / ".reference/godot" / relative
        if existing.is_file():
            engine = existing
        else:
            url = f"https://github.com/godotengine/godot-builds/releases/download/{GODOT}-stable/{ENGINE}.zip"
            cache = CACHE if work is None else work / "downloads"
            package = download(url, ENGINE_SHA, offline, github_release=True, cache=cache)
            tools.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=tools) as tmp:
                root = Path(tmp) / "godot"
                if macos:
                    # Keep the signed bundle, including resources and framework links.
                    subprocess.run(["/usr/bin/ditto", "-x", "-k", package, root], check=True)
                    if not (root / relative).is_file() or not (root / "Godot.app/Contents/Info.plist").is_file():
                        raise ValueError(f"{package} 缺少完整的 Godot.app")
                    (root / relative).chmod(0o755)
                else:
                    with ZipFile(package) as archive:
                        archive.extract(ENGINE, root)
                        if WINDOWS:
                            archive.extract(ENGINE[:-4] + "_console.exe", root)
                        else:
                            (root / ENGINE).chmod(0o755)
                root.rename(install)
    if not engine.is_file():
        raise ValueError(f"找不到 Godot {GODOT} 可执行文件 {engine}")
    console = engine.with_name(engine.stem + "_console.exe")
    check = console if WINDOWS and console.is_file() else engine
    # The Windows console wrapper can hang after printing the version.
    # Reserve part of the original minute for a direct, independently checked launch.
    try:
        version = subprocess.check_output([check, "--headless", "--version"],
                                          timeout=15 if check != engine else 60)
    except subprocess.TimeoutExpired:
        if check == engine:
            raise
        print("Godot 控制台启动器查询版本超时，改用引擎主程序重新检查。", flush=True)
        check = engine
        version = subprocess.check_output([check, "--headless", "--version"], timeout=45)
    if not version.strip().startswith(f"{GODOT}.stable.".encode()):
        raise ValueError(f"需要 Godot {GODOT} stable，请检查 --godot 指定的文件 {engine}")
    return engine, check


# Hash the installed paths and their contents after the five pinned overlays.
RUST_TREE_SHA256 = "e49950b5291007eb62529b29b8d1d1c4a1cd54f778c11dc1d2c2d63323bf51ab"


def verify_portable_rust(root):
    entries = []
    pending = [root]
    while pending:
        path = pending.pop()
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise ValueError(f"便携 Rust 工具链含链接或重解析点 {path}")
        if stat.S_ISDIR(info.st_mode):
            pending.extend(path.iterdir())
            continue
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"便携 Rust 工具链含非常规文件 {path}")
        digest = hashlib.sha256()
        with path.open("rb") as src:
            for block in iter(lambda: src.read(1024 * 1024), b""):
                digest.update(block)
        entries.append((path.relative_to(root).as_posix(), digest.hexdigest()))
    manifest = "".join(f"{digest}  {name}\n" for name, digest in sorted(entries))
    if hashlib.sha256(manifest.encode()).hexdigest() != RUST_TREE_SHA256:
        raise ValueError(f"便携 Rust 文件校验失败，请将 {root} 移到别处再重新构建。")


def default_mingw_link(env):
    """Leave customized Cargo setups on the existing Windows math adapter."""
    for key, value in env.items():
        key = key.upper()
        if not value or key == "CARGO_BUILD_JOBS":
            continue
        if (key in {"RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS", "LIB", "LIBPATH", "LIBRARY_PATH",
                    "LDFLAGS", "RUSTC_WRAPPER", "RUSTC_WORKSPACE_WRAPPER"}
                or key.startswith(("CARGO_BUILD_", "CARGO_PROFILE_", "CARGO_TARGET_"))):
            return False
    # Cargo runs in ROOT and treats an empty CARGO_HOME as the user default.
    # Leave ambiguous drive-relative paths to Cargo without opting into direct linking.
    if not env.get("CARGO_HOME"):
        return False
    home = Path(env["CARGO_HOME"])
    if home.drive and not home.is_absolute():
        return False
    home = ROOT / home
    for directory in (home, *(p / ".cargo" for p in (ROOT, *ROOT.parents))):
        for name in ("config.toml", "config"):
            try:
                (directory / name).lstat()
            except FileNotFoundError:
                continue
            except OSError:
                return False
            return False
    return True


def install_rust(offline):
    """Overlay the official component directories into one private sysroot."""
    dest = TOOLS / f"rust-{RUST}-{TRIPLE}"
    required = ("cargo.exe", "rustc.exe", "dlltool.exe")
    if os.path.lexists(dest):
        verify_portable_rust(dest)
        return dest / "bin"
    servers = [RUST_SOURCES[key][0] for key in rust_sources()]
    TOOLS.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=TOOLS) as tmp:
        root = Path(tmp) / "rust"
        for name, digest in RUST_COMPONENTS.items():
            base = f"{name}-{RUST}-{TRIPLE}"
            package = download(f"dist/2026-10-01/{base}.tar.xz", digest, offline, rust_servers=servers)
            component = {"rust-std": f"rust-std-{TRIPLE}", "llvm-tools": "llvm-tools-preview"}.get(name, name)
            prefix = f"{base}/{component}/"
            with tarfile.open(package, "r|xz") as archive:
                for entry in archive:
                    if not entry.isfile() or not entry.name.startswith(prefix):
                        continue
                    rel = entry.name[len(prefix):]
                    if rel == "manifest.in":
                        continue
                    if name == "llvm-tools":
                        # LLVM's llvm-ar binary also implements dlltool, selected
                        # by argv[0]. GNU dlltool needs an external assembler.
                        if rel != f"lib/rustlib/{TRIPLE}/bin/llvm-ar.exe":
                            continue
                        rel = "bin/dlltool.exe"
                    target = root / rel
                    if "\\" in rel or ":" in rel or ".." in rel.split("/") or not target.is_relative_to(root):
                        raise ValueError(f"异常的 Rust 组件路径 {rel}")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with archive.extractfile(entry) as src, target.open("wb") as out:
                        shutil.copyfileobj(src, out)
        for name in required:
            if not (root / "bin" / name).is_file():
                raise ValueError(f"Rust 工具链缺少 {name}")
        verify_portable_rust(root)
        root.rename(dest)
    return dest / "bin"


def local_rust(env=None):
    macos = sys.platform == "darwin" and not WINDOWS
    rustc = (env or os.environ).get("RUSTC", "rustc") if macos else "rustc"
    if not shutil.which(rustc) or not shutil.which("cargo"):
        return None
    try:
        version = subprocess.check_output([rustc, "-vV"], text=True, stderr=subprocess.DEVNULL,
                                          cwd=ROOT if macos else None, env=env, timeout=15)
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired):
        return None
    if macos:
        match = re.search(r"^release: (\d+)\.(\d+)\.\d+$", version, re.M)
        host = MAC_HOSTS.get(platform.machine())
        hosts = (host,) if host else ()
    else:
        match = re.search(r"^release: (\d+)\.(\d+)", version, re.M)
        hosts = ("x86_64-pc-windows-msvc", TRIPLE) if WINDOWS else ("x86_64-unknown-linux-gnu",)
    if match and tuple(map(int, match.groups())) >= (1, 94):
        return next((host for host in hosts if "host: " + host in version.splitlines()), None)
    return None


def git_pin(selector):
    url, query = selector.split("?")
    kind, value = query.split("=")
    return url, kind, value, value if kind == "rev" else PREBUILT_COMMIT


def cargo_sources(registry, proxies, alias=None):
    """Limit source replacement to the current Cargo invocation."""
    flags = []
    if len(proxies) == len(GIT_SOURCES):
        flags = ["--config", CARGO_PROXY]
    elif proxies:
        # Cargo has separate checkouts per Git URL. Keep working sources
        # and replace only the missing repositories, using the same pins.
        for i, selector in enumerate(GIT_SOURCES):
            if selector not in proxies:
                continue
            url, kind, value, rev = git_pin(selector)
            name = f"gw2-git-{i}"
            for key, setting in ((f"{name}.git", url), (f"{name}.{kind}", value),
                                 (f"{name}.replace-with", name + "-cn"),
                                 (f"{name}-cn.git", GITHUB_PROXY + url), (f"{name}-cn.rev", rev)):
                flags += ["--config", f'source.{key}="{setting}"']
    index = RUST_SOURCES[registry][1]
    if alias:
        flags += ["--config", f'source.crates-io.replace-with="{alias}"']
    elif index:
        flags += ["--config", f'source.crates-io.replace-with="gw2-{registry}"',
                  "--config", f'source.gw2-{registry}.registry="sparse+{index}"']
    return flags


def configured_registry(stderr, registry):
    """Reuse a mirror name only if offline Cargo identifies the same source twice."""
    if registry == "direct":
        return None
    own = f"gw2-{registry}"
    for line in stderr.splitlines():
        message = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
        match = re.fullmatch(
            r"error: source `([\w.-]+)` defines source registry `[^`]+`, "
            r"but that source is already defined by `([\w.-]+)`", message)
        if match and own in match.groups():
            other = match[2] if match[1] == own else match[1]
            if other not in (own, "crates-io"):
                return other
    return None


def failed_git_source(stderr):
    for line in stderr.splitlines():
        line = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
        if line.startswith("unable to update "):
            selector, marker, suffix = line.removeprefix("unable to update ").partition("#")
            if selector in GIT_SOURCES:
                if not marker or (len(suffix) >= 7 and git_pin(selector)[-1].startswith(suffix)):
                    return selector
    return None


def cargo_attempt(command, env, registry):
    """Stream errors. Only switch the dependency source implicated by Cargo."""
    failure = None
    blocked = False
    with subprocess.Popen(command, cwd=ROOT, env=env, stderr=subprocess.PIPE,
                          encoding="utf-8", errors="replace") as proc:
        for line in proc.stderr:
            print(line, end="", file=sys.stderr, flush=True)
            message = re.sub(r"\x1b\[[0-9;]*m", "", line).strip()
            if message.startswith("warning:"):
                continue
            if ("checksum" in message or "could not compile" in message
                    or "failed to run custom build command" in message):
                blocked = True
            if selector := failed_git_source(message):
                failure = selector
            elif failure in GIT_SOURCES:
                continue
            elif ("unable to update registry `crates-io`" in message
                  or "failed to query replaced source registry `crates-io`" in message
                  or "download of config.json failed" in message
                  or (("failed to download from `https://" in message or
                       "failed to get successful HTTP response from `https://" in message)
                      and (registry != "direct" or ".crates.io/" in message
                           or "https://crates.io/" in message))):
                failure = "registry"
    return proc.returncode, None if blocked else failure


def player_manifest(text):
    """Keep the package and pins intact when the research member is absent."""
    # Python 3.9 has no tomllib. Only accept the two declarations used by
    # this workspace. Never silently discard new resolver or patch settings.
    package = re.search(r"(?m)^\[package\][ \t]*(?:#.*)?$", text)
    header = re.sub(r"(?m)#.*", "", text[:package.start()]) if package else ""
    line = r"""(?:members|default-members)\s*=\s*\[\s*(?:"\."|'\.')\s*,\s*(?:"re"|'re')\s*,?\s*\]"""
    entries = re.findall(line, header)
    keys = {entry.partition("=")[0].strip() for entry in entries}
    if (not package or re.sub(line, "", header).strip() != "[workspace]"
            or (entries and (len(entries) != 2 or len(keys) != 2))):
        raise ValueError("Unrecognized workspace in Cargo.toml. Check the player build tools.")
    return "[workspace]\n\n" + text[package.start():]


@contextmanager
def cargo_workspace(root, work):
    """Never edit the checkout, even when the full workspace is unavailable."""
    if (root / "re" / "Cargo.toml").is_file():
        yield None
        return
    manifest = (root / "Cargo.toml").read_text(encoding="utf-8")
    standalone = player_manifest(manifest)
    if standalone == manifest:
        yield None
        return
    work.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="player-", dir=work) as directory:
        stage = Path(directory)
        (stage / "Cargo.toml").write_text(standalone, encoding="utf-8")
        shutil.copyfile(root / "Cargo.lock", stage / "Cargo.lock")
        for name in ("src", "compat"):
            for path in (root / name).rglob("*.rs"):
                dest = stage / path.relative_to(root)
                dest.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(path, dest)
        yield stage / "Cargo.toml"


def run_cargo(cargo, host, env, offline, video_codecs=False, *, portable_mingw=False):
    with cargo_workspace(ROOT, WORK) as manifest:
        return _run_cargo(cargo, host, env, offline, video_codecs, manifest, portable_mingw)


def _run_cargo(cargo, host, env, offline, video_codecs, manifest, portable_mingw):
    """Reuse cached sources and retry registry and Git failures independently."""
    features = "player-build,video-codecs" if video_codecs else "player-build"
    common = ["-p", "gw2-rebuild", "--locked", "--target", host, "--no-default-features", "--features", features]
    if manifest is not None:
        common.extend(["--manifest-path", manifest])
    # Keep the private cfg on the final crate. Registry flags belong to Cargo.
    if portable_mingw and (host != TRIPLE or video_codecs or not WINDOWS):
        raise ValueError("便携 MinGW 数学调用只适用于 Windows GNU 普通玩家库")
    action = "rustc" if portable_mingw else "build"
    command = [cargo, action, "--release", "--lib", "--target-dir", WORK / "target", *common]
    if offline:
        command.append("--offline")
    suffix = ["--", "--cfg", "gw2_portable_mingw", "-Clink-self-contained=yes"] if portable_mingw else []
    mode = github_mode()
    registries = rust_sources()
    proxies = set(GIT_SOURCES) if mode == "proxy" else set()
    if registries == ["direct"] and mode != "auto":
        flags = cargo_sources(registries[0], proxies)
        return subprocess.run([*command, *flags, *suffix], cwd=ROOT, env=env).returncode

    # Cargo uses distinct caches for each registry and Git URL. An offline
    # mirror build must work again even if the player unsets both variables.
    aliases = {}
    for registry in registries:
        cached = set(GIT_SOURCES) if mode == "auto" else proxies
        while True:
            flags = cargo_sources(registry, cached, aliases.get(registry))
            probe = [cargo, "tree", "--offline", "--depth", "0", *common, *flags]
            result = subprocess.run(probe, cwd=ROOT, env=env, capture_output=True,
                                    encoding="utf-8", errors="replace")
            if not result.returncode:
                return subprocess.run([*command, *flags, *suffix], cwd=ROOT, env=env).returncode
            if registry not in aliases:
                alias = configured_registry(result.stderr or "", registry)
                if alias:
                    aliases[registry] = alias
                    continue
            if mode != "auto":
                break
            # Probe all mirrors first, then direct. Each missing Git checkout
            # adds one replacement, without trying every possible subset.
            if len(cached) == len(GIT_SOURCES):
                cached = set()
                continue
            missing = failed_git_source(result.stderr or "")
            if not missing or missing in cached or len(cached) + 1 == len(GIT_SOURCES):
                break
            cached.add(missing)

    env = env.copy()
    env.setdefault("CARGO_HTTP_TIMEOUT", env.get("HTTP_TIMEOUT", "15"))
    env.setdefault("CARGO_NET_RETRY", "1")
    while True:
        registry = registries[0]
        flags = cargo_sources(registry, proxies, aliases.get(registry))
        if registry != "direct":
            print(f"使用 Cargo 镜像 {RUST_SOURCES[registry][1]}，按 Cargo.lock 校验依赖。", flush=True)
        can_proxy = mode == "auto" and len(proxies) < len(GIT_SOURCES)
        if offline or (not can_proxy and len(registries) == 1):
            return subprocess.run([*command, *flags, *suffix], cwd=ROOT, env=env).returncode
        code, failure = cargo_attempt([*command, *flags, *suffix], env, registry)
        if not code:
            return 0
        if can_proxy and failure in GIT_SOURCES and failure not in proxies:
            print(f"切换至 gh-proxy.org 获取 Cargo.lock 锁定的 {failure}。", flush=True)
            proxies.add(failure)
        elif failure == "registry" and len(registries) > 1:
            print("Cargo 索引或依赖包下载失败，尝试下一个站点。", flush=True)
            registries.pop(0)
        else:
            return code


def compile_library(offline, portable, video_codecs=False):
    env = os.environ.copy()
    if offline:
        # Rustup proxies run before Cargo can apply --offline.
        env["RUSTUP_AUTO_INSTALL"] = "0"
    portable_mingw = False
    host = None if portable else local_rust(env)
    if host == TRIPLE and not all(shutil.which(t) for t in ("dlltool", "as", "gcc")):
        host = None
    if not host:
        if not WINDOWS:
            if sys.platform == "darwin":
                raise ValueError("macOS 需要与本机架构匹配的 Rust stable 1.94 或更新版本和 Cargo，"
                                 f"预期宿主为 {MAC_HOSTS.get(platform.machine(), platform.machine())}")
            raise ValueError("Linux 需要 x86_64 GNU 版 Rust 1.94 或更新版本和 Cargo，见 client/README.md")
        if video_codecs:
            raise ValueError("--video-codecs 需要已安装的 Windows Rust、C/C++ 工具链和 libclang。"
                             "普通试玩请去掉此选项。")
        tools = install_rust(offline)
        host = TRIPLE
        # Use Unicode-safe LLVM tools for both the DLL and host build scripts.
        env["PATH"] = str(tools) + os.pathsep + env["PATH"]
        env.setdefault("CARGO_HOME", str(WORK / "cargo-home"))
        portable_mingw = default_mingw_link(env)
        linker = tools.parent / "lib" / "rustlib" / TRIPLE / "bin" / "rust-lld.exe"
        env["CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER"] = str(linker)
        env["RUSTC"] = str(tools / "rustc.exe")
        if portable_mingw:
            print("使用便携工具链自带的 MinGW 数学函数。", flush=True)
        else:
            print("检测到自定义编译环境，保留 Windows 数学适配。", flush=True)
        cargo = tools / "cargo.exe"
    else:
        cargo = "cargo"
    if not WINDOWS and not shutil.which("cc"):
        if sys.platform == "darwin":
            raise ValueError("缺少链接器 cc，请安装 Xcode Command Line Tools（xcode-select --install）")
        raise ValueError("缺少链接器 cc，请安装系统构建工具，例如 Debian 的 build-essential")
    print(f"编译 {host}，首次构建可能需要几分钟", flush=True)
    if video_codecs:
        print("启用回放视频导出，需要本机 C/C++ 工具链与 libclang", flush=True)
    if run_cargo(cargo, host, env, offline, video_codecs, portable_mingw=portable_mingw):
        hint = "。本机工具链缺少组件时可加 --portable" if WINDOWS and cargo == "cargo" else ""
        if video_codecs:
            hint = "。请检查 C/C++ 工具链和 libclang，或去掉 --video-codecs"
        raise ValueError("Cargo 构建失败，请检查上面的错误" + hint)
    name = "gw2_rebuild.dll" if WINDOWS else "libgw2_rebuild.so"
    if host.endswith("-apple-darwin"):
        name = "libgw2_rebuild.dylib"
    lib = WORK / "target" / host / "release" / name
    if not lib.is_file():
        raise ValueError(f"编译未生成预期的库 {lib}")
    return lib
