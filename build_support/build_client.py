#!/usr/bin/env python3
"""Build a private, playable client from a user's own Graphwar II package."""
import argparse
import ctypes
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from tarfile import TarError
from zipfile import BadZipFile

# Embeddable Python on Windows omits the script directory from sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import asset_pack
from client_assets import (DEFAULT_PCK, dump_raw_rsc, stage_sounds, verified_pack,
                           verify_client, verify_sounds)
from client_toolchain import MAC_HOSTS, ROOT, WINDOWS, WORK, compile_library, godot_path
from extract_assets import prepare_assets

CLIENT = WORK / "client"
MARKER = ".gw2-ready"


def choose_windows_file():
    from ctypes import wintypes as w

    class OpenFileName(ctypes.Structure):
        _fields_ = [
            ("size", w.DWORD), ("owner", w.HWND), ("instance", w.HINSTANCE),
            ("filter", w.LPCWSTR), ("custom", w.LPWSTR), ("max_custom", w.DWORD),
            ("filter_index", w.DWORD), ("file", w.LPWSTR), ("max_file", w.DWORD),
            ("file_title", w.LPWSTR), ("max_title", w.DWORD), ("directory", w.LPCWSTR),
            ("title", w.LPCWSTR), ("flags", w.DWORD), ("offset", w.WORD),
            ("ext_offset", w.WORD), ("extension", w.LPCWSTR), ("user", w.LPARAM),
            ("hook", w.LPVOID), ("template", w.LPCWSTR), ("reserved", w.LPVOID),
            ("reserved_flags", w.DWORD), ("flags_ex", w.DWORD),
        ]

    buf = ctypes.create_unicode_buffer(32768)
    dialog = OpenFileName()
    dialog.size = ctypes.sizeof(dialog)
    dialog.title = "请选择正版 Graphwar II 的 Graphwar.exe、Graphwar.pck 或 ZIP"
    dialog.filter = "Graphwar II 2.0.60\0Graphwar.exe;Graphwar.pck;*.zip\0All files\0*.*\0\0"
    dialog.filter_index = 1
    dialog.file = ctypes.cast(buf, w.LPWSTR)
    dialog.max_file = len(buf)
    dialog.flags = 0x1000 | 0x0800 | 0x0008 | 0x0004  # existing file/path, keep cwd, hide read-only
    api = ctypes.windll.comdlg32
    if api.GetOpenFileNameW(ctypes.byref(dialog)):
        return Path(buf.value)
    code = api.CommDlgExtendedError()
    if code:
        raise ValueError(f"打开文件选择框失败 ({code})，请将 Graphwar.exe 拖到 build.cmd 上")
    raise KeyboardInterrupt


def choose_source(args):
    if getattr(args, "pack", None):
        return None
    if getattr(args, "fill_missing", False) and not args.source and not args.select:
        return None
    if args.source:
        return args.source.expanduser()
    if not args.select and not getattr(args, "overlay", None):
        if os.environ.get("GW2_PCK"):
            return Path(os.environ["GW2_PCK"]).expanduser()
        if (CLIENT / MARKER).is_file():
            try:
                verify_client(CLIENT / "assets")
                return None
            except (OSError, ValueError) as error:
                print(f"已生成的资源需要重建，{error}")
    elif not args.select and os.environ.get("GW2_PCK"):
        return Path(os.environ["GW2_PCK"]).expanduser()
    if WINDOWS:
        return choose_windows_file()
    steam = (Path.home() / "Library/Application Support/Steam/steamapps/common/Graphwar II/"
             "Graphwar.app/Contents/Resources/Graphwar.pck" if sys.platform == "darwin" else
             Path.home() / ".local/share/Steam/steamapps/common/Graphwar II/Graphwar.pck")
    for source in (Path(DEFAULT_PCK), steam):
        if not args.select and source.is_file():
            return source
    if sys.stdin.isatty():
        name = input("请输入正版 Graphwar.pck、Graphwar.exe、Graphwar.app、ZIP 或自定义资源包路径 > ").strip().strip('"')
        if name:
            return Path(name).expanduser()
        raise KeyboardInterrupt
    raise ValueError("请运行 ./build.sh /path/to/Graphwar.pck，或使用 --pack / --fill-missing")


def stage_views(client, stage):
    """Use canonical sources even when Git checked out the aliases as text."""
    files = [client / s for s in ("project.godot", "gw2rebuild.gdextension",
                                 "gw2rebuild.gdextension.uid", "name_label.tscn")]
    for pattern in ("*.remap", "*.import", "skins/*.import", "faces/*.import", "hats/*.import",
                    "ranks/*.import", "scenes/**/*.tscn", "scenes/**/*.tres"):
        files.extend(client.glob(pattern))
    for src in files:
        dest = stage / src.relative_to(client)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(src, dest)
    aliases = {p.name: p for p in (client / "src/views").glob("*.gd")}
    aliases["Ad_holder.gd"] = client / "tools/recovered_ad_holder_stub.gd"
    if aliases.keys() != {p.name for p in client.glob("*.gd")}:
        raise ValueError("客户端脚本与 src/views 不匹配，请检查 Git 检出是否完整")
    for name, src in aliases.items():
        shutil.copyfile(src, stage / name)


def check_engine(engine, stage):
    # Keep first-run checks independent of the player's settings and saves.
    env = os.environ.copy()
    if sys.platform == "darwin":
        home = stage.parent / "home"
        home.mkdir(exist_ok=True)
        env["HOME"] = env["CFFIXED_USER_HOME"] = str(home)
    for key in ("APPDATA", "LOCALAPPDATA", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
        scratch = stage.parent / key
        scratch.mkdir(exist_ok=True)
        env[key] = str(scratch)
    for name, mode in (("import", ["--import"]), ("smoke", ["--script", "res://smoke.gd"])):
        log = WORK / f"{name}.log"
        command = [engine, "--headless", "--path", stage, *mode]
        with log.open("wb") as output:
            rc = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT,
                                env=env, timeout=300).returncode
        text = log.read_text(encoding="utf-8", errors="replace")
        check_engine_output(name, log, rc, text)


def check_engine_output(name, log, rc, text):
    # Wine can report exit code zero even after Godot logs a crash at shutdown.
    errors = ("ERROR:", "CrashHandlerException:", "Program crashed with signal")
    lines = [line for line in text.splitlines() if any(reason in line for reason in errors)]
    if rc or lines or (name == "smoke" and "GW2_CLIENT_READY" not in text.splitlines()):
        lines = lines or text.splitlines()[-4:]
        raise ValueError(f"Godot {name} 失败，详见 {log}\n" + "\n".join(lines[:4]))


def publish(stage):
    """Swap only a verified player build. Preserve the previous build on failure."""
    backup = stage.parent / "previous"
    if CLIENT.exists():
        if not (CLIENT / MARKER).is_file() or CLIENT.is_symlink():
            raise ValueError(f"已有其他内容，为防止覆盖，请检查 {CLIENT}")
        CLIENT.rename(backup)
    try:
        stage.rename(CLIENT)
    except OSError:
        if backup.exists():
            backup.rename(CLIENT)
        raise


def build(args):
    pack_source = getattr(args, "pack", None)
    overlays = getattr(args, "overlay", []) or []
    fill_missing = bool(getattr(args, "fill_missing", False))
    fallback_font = getattr(args, "fallback_font", None)
    also_dump_rsc = bool(getattr(args, "also_dump_rsc", False))

    source = choose_source(args)
    if source and source.suffix.lower() == ".app" and source.is_dir():
        source = source / "Contents/Resources/Graphwar.pck"
    if pack_source is None and source is not None and asset_pack.is_asset_pack_source(source):
        pack_source = source
        source = None

    use_custom = bool(pack_source is not None or overlays or fill_missing)
    if also_dump_rsc and source is None:
        raise ValueError("--also-dump-rsc 仅适用于输入原版 Graphwar.pck / Graphwar.exe / Graphwar.app / ZIP 时使用")

    WORK.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="build-", dir=WORK) as tmp:
        stage = Path(tmp) / "client"
        stage_views(ROOT / "client", stage)
        if use_custom:
            print("[1/4] 准备 Godot 4.7.2（用于编译自定义资源包与首次导入）")
            engine, console = godot_path(args.godot, args.offline)
            desc = str(pack_source or source or "placeholder")
            if overlays:
                desc += " + overlay(" + ", ".join(str(o) for o in overlays) + ")"
            print(f"[2/4] 准备并校验自定义资源：{desc}")
            asset_pack.stage_asset_pack(
                stage / "assets",
                pck_source=source,
                pack_source=pack_source,
                overlays=overlays,
                fill_missing=fill_missing,
                fallback_font=fallback_font,
                godot=console,
            )
            if also_dump_rsc and source is not None:
                count, manifest_path = dump_raw_rsc(verified_pack(source))
                print(f"已同步写出原始 rsc/ 解包文件 {count} 个，清单 {manifest_path}")
        else:
            if source is None:
                print("[1/4] 使用已校验的本地资源")
                use_custom = verify_client(CLIENT / "assets", copy_to=stage / "assets") is not None
            else:
                print(f"[1/4] 读取并校验 {source}")
                prepare_assets(source, stage / "assets", also_dump_rsc=also_dump_rsc)
            print("[2/4] 准备 Godot 4.7.2")
            engine, console = godot_path(args.godot, args.offline)
        stage_sounds(stage)
        print("[3/4] 构建 Rust 扩展")
        library = compile_library(args.offline, args.portable, args.video_codecs)
        shutil.copyfile(library, stage / library.name)
        print("[4/4] 首次导入并加载主场景、字体、图形和音频")
        shutil.copyfile(Path(__file__).with_name("client_smoke.gd"), stage / "smoke.gd")
        check_engine(console, stage)
        verify_sounds(stage)
        kind = "asset-pack-v1" if use_custom else "2.0.60"
        (stage / MARKER).write_text(f"{kind}\nsounds-v1\n", encoding="ascii")
        publish(stage)
    print(f"构建完成，客户端位于 {CLIENT}")
    return engine


def main(argv=None):
    parser = argparse.ArgumentParser(
        description=__doc__,
        epilog="分隔符 -- 后的参数原样交给游戏。例如 --play -- --server-port=35245",
    )
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument("source", type=Path, nargs="?",
                        help="原版 Graphwar.exe / Graphwar.pck / Graphwar.app / ZIP，或自定义 GW2 Asset Pack v1 目录/ZIP")
    inputs.add_argument("--pack", type=Path, default=None,
                        help="显式指定自定义 GW2 Asset Pack v1 目录或 .zip（路线 B）")
    inputs.add_argument("--select", action="store_true", help="重新选择资源包")
    inputs.add_argument("--play", action="store_true", help="直接启动上一次已验证的客户端")
    parser.add_argument("--overlay", type=Path, action="append", default=[],
                        help="在底包之上叠加自定义资源包（可重复指定）")
    parser.add_argument("--fill-missing", action="store_true",
                        help="为缺失的必需槽位生成程序化占位贴图、占位音频与系统备用字体")
    parser.add_argument("--fallback-font", type=Path, default=None,
                        help="配合 --fill-missing 指定备用 TTF/OTF 字体")
    parser.add_argument("--also-dump-rsc", action="store_true",
                        help="路线 A 可选：顺带将原版 692 个原始文件解包至 rsc/")
    parser.add_argument("--build-only", action="store_true", help="完成构建和检查后退出")
    parser.add_argument("--offline", action="store_true", help="仅使用本地工具与 Cargo 缓存")
    parser.add_argument("--godot", help="指定本机 Godot 4.7.2 可执行文件，macOS 也可指定 Godot.app")
    parser.add_argument("--portable", action="store_true", help="Windows 强制使用独立 GNU 工具链")
    parser.add_argument("--video-codecs", action="store_true", help="编入回放 MP4 导出，需要本机 C/C++ 和 libclang")
    argv = sys.argv[1:] if argv is None else argv
    separator = argv.index("--") if "--" in argv else len(argv)
    args = parser.parse_args(argv[:separator])
    game_args = argv[separator + 1:]
    if args.build_only and game_args:
        parser.error("--build-only 不会启动游戏，不能同时传入游戏参数")
    if args.play and args.build_only:
        parser.error("--play 与 --build-only 不能同时使用")
    if args.play and (args.overlay or args.fill_missing or args.also_dump_rsc):
        parser.error("--play 不能与 --overlay、--fill-missing 或 --also-dump-rsc 合用")
    if args.video_codecs and (args.play or args.portable):
        parser.error("--video-codecs 用于本机编译，不能与 --play 或 --portable 合用")
    if args.portable and not WINDOWS:
        parser.error("--portable 只适用于 Windows")
    if not WINDOWS:
        machines = {"linux": ("x86_64", "amd64"), "darwin": MAC_HOSTS}
        if platform.machine() not in machines.get(sys.platform, ()):
            parser.error("仅支持 Windows x64、Linux x86_64 和 macOS x86_64 / arm64")
    if args.play:
        if not (CLIENT / MARKER).is_file():
            raise ValueError("请先运行 build.cmd 或 ./build.sh 完成首次构建")
        custom = verify_client(CLIENT / "assets") is not None
        kind = "asset-pack-v1" if custom else "2.0.60"
        marker = (CLIENT / MARKER).read_text(encoding="ascii").splitlines()
        # Older verified builds load directly from the cache.
        if marker == [kind, "sounds-v1"]:
            verify_sounds(CLIENT)
        elif (marker != [kind] or os.path.lexists(CLIENT / "sounds")
              or os.path.lexists(CLIENT / "assets/sounds/.gdignore")):
            raise ValueError("无法识别本地客户端的资源布局，请重新构建")
        engine, _ = godot_path(args.godot, True)
    else:
        engine = build(args)
    if args.build_only:
        return 0
    print("启动 Graphwar II 复原端", flush=True)
    command = [engine, "--path", CLIENT]
    if game_args:
        command.extend(["--", *game_args])
    if WINDOWS:
        subprocess.Popen(command, cwd=CLIENT)
        return 0
    os.execv(engine, command)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit("已取消。")
    except (OSError, ValueError, ImportError, subprocess.SubprocessError, BadZipFile, TarError) as error:
        sys.exit(f"构建或启动失败，{error}")
