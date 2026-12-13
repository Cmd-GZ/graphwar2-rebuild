"""Local tools for the desktop player, with pinned downloads and no installers."""
import hashlib
from http.client import HTTPException
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
from urllib.request import urlopen
from zipfile import ZipFile

WINDOWS = sys.platform == "win32"
ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / ".gw2-build"
CACHE = WORK / "downloads"
TOOLS = WORK / "tools"
RUST = "1.99.0"
TRIPLE = "x86_64-pc-windows-gnu"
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
ENGINE = f"Godot_v{GODOT}-stable_" + ("win64.exe" if WINDOWS else "linux.x86_64")
ENGINE_SHA = (
    "83decd58fdf67b9d657958a1ae6bf1929c20785315a81effe245874cdc57acb7"
    "09bf868e00778a96984338c1b29dafdb453c6847747694621c6ecf5da2259993" if WINDOWS else
    "9aa00f7a605200940bce3027a567b782f49bd8e940dd06ae9e987bd65aee1b14"
    "67edd56ed84fcdcbdd44354bf613bdbb4e5d2913e925850368e150c59ed54c65"
)


def download(url, digest, offline):
    """Only publish a complete archive whose digest matches a pinned release."""
    dest = CACHE / url.rsplit("/", 1)[-1]
    CACHE.mkdir(parents=True, exist_ok=True)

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
    print(f"下载并校验 {url}", flush=True)
    with TemporaryDirectory(dir=CACHE) as tmp:
        partial = Path(tmp) / dest.name
        try:
            with urlopen(url, timeout=90) as src, partial.open("wb") as out:
                shutil.copyfileobj(src, out, 1024 * 1024)
        except (OSError, HTTPException) as error:
            raise ValueError(f"下载失败。也可手动将 {url} 保存到 {dest} 再重试。\n{error}") from error
        if not valid(partial):
            raise ValueError(f"{dest.name} 校验失败，未使用下载内容")
        partial.replace(dest)
    return dest


def godot_path(explicit, offline):
    supplied = explicit or os.environ.get("GODOT")
    engine = TOOLS / ENGINE / ENGINE
    if supplied:
        engine = Path(shutil.which(str(supplied)) or supplied).resolve()
    elif not engine.is_file():
        existing = ROOT / ".reference/godot" / ENGINE
        if existing.is_file():
            engine = existing
        else:
            url = f"https://github.com/godotengine/godot-builds/releases/download/{GODOT}-stable/{ENGINE}.zip"
            package = download(url, ENGINE_SHA, offline)
            TOOLS.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=TOOLS) as tmp, ZipFile(package) as archive:
                root = Path(tmp) / "godot"
                archive.extract(ENGINE, root)
                if WINDOWS:
                    archive.extract(ENGINE[:-4] + "_console.exe", root)
                else:
                    (root / ENGINE).chmod(0o755)
                root.rename(engine.parent)
    if not engine.is_file():
        raise ValueError(f"找不到 Godot {GODOT} 可执行文件 {engine}")
    console = engine.with_name(engine.stem + "_console.exe")
    check = console if WINDOWS and console.is_file() else engine
    version = subprocess.check_output([check, "--headless", "--version"], timeout=60)
    if not version.strip().startswith(f"{GODOT}.stable.".encode()):
        raise ValueError(f"需要 Godot {GODOT} stable，请检查 --godot 指定的文件 {engine}")
    return engine, check


def install_rust(offline):
    """Overlay the official component directories into one private sysroot."""
    dest = TOOLS / f"rust-{RUST}-{TRIPLE}"
    required = ("cargo.exe", "rustc.exe", "dlltool.exe")
    if all((dest / "bin" / name).is_file() for name in required):
        return dest / "bin"
    TOOLS.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=TOOLS) as tmp:
        root = Path(tmp) / "rust"
        for name, digest in RUST_COMPONENTS.items():
            base = f"{name}-{RUST}-{TRIPLE}"
            package = download(f"https://static.rust-lang.org/dist/2026-10-01/{base}.tar.xz", digest, offline)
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
        root.rename(dest)
    return dest / "bin"


def local_rust():
    if not shutil.which("rustc") or not shutil.which("cargo"):
        return None
    try:
        version = subprocess.check_output(["rustc", "-vV"], text=True, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.CalledProcessError):
        return None
    match = re.search(r"^release: (\d+)\.(\d+)", version, re.M)
    hosts = ("x86_64-pc-windows-msvc", TRIPLE) if WINDOWS else ("x86_64-unknown-linux-gnu",)
    if match and tuple(map(int, match.groups())) >= (1, 94):
        return next((host for host in hosts if "host: " + host in version), None)
    return None


def compile_library(offline, portable):
    host = None if portable else local_rust()
    if host == TRIPLE and not all(shutil.which(t) for t in ("dlltool", "as", "gcc")):
        host = None
    env = os.environ.copy()
    if not host:
        if not WINDOWS:
            raise ValueError("Linux 需要 x86_64 GNU 版 Rust 1.94 或更新版本和 Cargo，见 client/README.md")
        tools = install_rust(offline)
        host = TRIPLE
        # Use Unicode-safe LLVM tools for both the DLL and host build scripts.
        env["PATH"] = str(tools) + os.pathsep + env["PATH"]
        env["CARGO_TARGET_X86_64_PC_WINDOWS_GNU_LINKER"] = "rust-lld.exe"
        env["RUSTC"] = str(tools / "rustc.exe")
        env.setdefault("CARGO_HOME", str(WORK / "cargo-home"))
        cargo = tools / "cargo.exe"
    else:
        cargo = "cargo"
    if not WINDOWS and not shutil.which("cc"):
        raise ValueError("缺少链接器 cc，请安装系统构建工具，例如 Debian 的 build-essential")
    target = WORK / "target"
    command = [cargo, "build", "--locked", "--release", "--lib", "--target", host,
               "--target-dir", target, "--no-default-features", "--features", "gdext-bindings"]
    if offline:
        command.append("--offline")
    print(f"编译 {host}，首次构建可能需要几分钟", flush=True)
    if subprocess.run(command, cwd=ROOT, env=env).returncode:
        hint = "。本机工具链缺少组件时可加 --portable" if WINDOWS and cargo == "cargo" else ""
        raise ValueError("Cargo 构建失败，请检查上面的错误" + hint)
    lib = target / host / "release" / ("gw2_rebuild.dll" if WINDOWS else "libgw2_rebuild.so")
    if not lib.is_file():
        raise ValueError(f"编译未生成预期的库 {lib}")
    return lib
