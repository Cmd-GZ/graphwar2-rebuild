#!/usr/bin/env python3
"""统一客户端资源准备入口：支持原版 2.0.60 直通（路线 A）与自定义 GW2 Asset Pack v1（路线 B）。

    python3 build_support/extract_assets.py --pck /path/to/Graphwar.pck
    python3 build_support/extract_assets.py --exe /path/to/Graphwar.exe --also-dump-rsc
    python3 build_support/extract_assets.py --pack /path/to/my-pack[.zip]
    python3 build_support/extract_assets.py --pck /path/to/Graphwar.pck --overlay /path/to/skin-patch
    python3 build_support/extract_assets.py --fill-missing
    python3 build_support/extract_assets.py --export-pack /path/to/gw2-ref-pack
    python3 build_support/extract_assets.py --init-pack /path/to/my-starter-pack
    python3 build_support/extract_assets.py --validate-pack /path/to/my-pack
    python3 build_support/extract_assets.py --check

原版路径只读输入并与仓库 rsc/MANIFEST.tsv 逐条核对；自定义包经 Godot 4.7 原生 --import 编译。
运行时加载的图片、字体和音频均不入库。
"""

import argparse
import json
import os
from pathlib import Path
import struct
import sys

# The Windows embeddable Python omits the script directory from sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import asset_pack
from client_assets import (DEFAULT_PCK, GRAPHICS, ROOT, SETTINGS, SOUNDS, PackError,
                           dump_raw_rsc, import_map, output_file, read_entry, verified_pack,
                           verify_client, write_assets)

DEFAULT_OUT = ROOT / "client/assets"

# 我们需要的资源：原版 `res://` 路径（不含扩展名）由这三类规则决定。
TEXTURE_DIRS = ("faces/", "hats/", "skins/", "ranks/")
TEXTURE_ROOT_EXTRA = ("basic_soldier", "empty_soldier", "empty_set")
# `button_font.tres` 是一个**自带字形缓存**的 FontFile（2.8 MB），能独立加载；
# 其余 21 个 `.res`（主题 / StyleBox）在导出包里靠 `res://xxx.tres` 的路径互相引用，
# 单独解出来加载会失败（实测：`Failed loading resource: res://graphwar_theme.res`），
# 所以默认不解 —— 见 docs/17-resources.md §1。
RESOURCE_ALLOW = ("button_font",)


# ------------------------------------------------------- project.binary

def parse_project_binary(blob):
    """解 Godot 的 `project.binary`（ECFG）。

    逐位观测到的布局（1346 字节、21 条记录、解完恰好到 EOF）：

        u32 magic 'ECFG' | u32 count |
        count × ( u32 key_len | key | u32 value_len | value_len 字节的 Variant )

    Variant = `u32 type` + 载荷；本项目里出现的 type 有
    `1=BOOL(4) 2=INT(4) 3=FLOAT(8) 4=STRING(4+len) 5=VECTOR2(8) 20=COLOR(16) 21=STRING_NAME(4+len) 28=ARRAY`。
    未知类型只保留长度、不猜内容（`value_len` 让跳过永远安全）。
    """
    if len(blob) < 8 or blob[:4] != b"ECFG":
        raise PackError("project.binary 不是 ECFG（magic=%r）" % blob[:4])
    o = 4
    count, = struct.unpack_from("<I", blob, o)
    o += 4
    out = {}
    for _ in range(count):
        klen, = struct.unpack_from("<I", blob, o)
        o += 4
        key = blob[o:o + klen].decode("utf-8", "replace")
        o += klen
        vlen, = struct.unpack_from("<I", blob, o)
        o += 4
        body = blob[o:o + vlen]
        o += vlen
        out[key] = _decode_variant(body)
    return out


def _decode_variant(body):
    t, = struct.unpack_from("<I", body, 0)
    p = 4
    if t == 1:
        return bool(struct.unpack_from("<I", body, p)[0])
    if t == 2:
        return struct.unpack_from("<i", body, p)[0]
    if t == 3:
        return struct.unpack_from("<d", body, p)[0]
    if t in (4, 21):
        n, = struct.unpack_from("<I", body, p)
        return body[p + 4:p + 4 + n].decode("utf-8", "replace")
    if t == 5:
        return list(struct.unpack_from("<2f", body, p))
    if t == 6:
        return list(struct.unpack_from("<2i", body, p))
    if t == 20:
        return [round(x, 6) for x in struct.unpack_from("<4f", body, p)]
    if t == 28:
        et, n = struct.unpack_from("<II", body, p)
        return {"_array_elem_type": et, "_array_len": n}
    return {"_unknown_variant_type": t, "_bytes": len(body) - 4}


# ------------------------------------------------------------------ 计划

def plan(entries):
    """决定要解哪些文件。返回 [(源路径, 落盘相对路径, 条目)]。

    落盘规则：**原版 `res://` 路径 + 实际容器扩展名**。这样客户端按原版名字找，
    同一个查找路径既能命中 `.ctex`（从 pck 解出来的），也能命中真 `.svg`
    （手上有完整工程的人放进去即可，代码不用改）。

    同一个源路径若同时有 `.svg` 与 `.png` 的导入产物（`basic_soldier` 就是这样），
    取 `.svg` 那份 —— 与恢复出的 `.tscn` 引用的是同一张图，且不是 png 的二次光栅化。
    """
    imap = import_map(entries)
    prefer = (".svg", ".png", ".webp", ".jpg")
    best = {}
    for e in entries:
        name = e[0]
        ext = name.rsplit(".", 1)[-1] if "." in name else ""
        if ext not in ("ctex", "fontdata", "res"):
            continue
        src = imap.get(name)
        if src is None or src.startswith("addons/"):
            continue
        stem, sext = src.rsplit(".", 1) if "." in src else (src, "")
        keep = False
        if ext == "ctex":
            keep = (src.startswith(TEXTURE_DIRS) or stem in TEXTURE_ROOT_EXTRA
                    or (os.path.dirname(src) == "" and sext in ("svg", "png")))
        elif ext == "fontdata":
            keep = sext in ("ttf", "otf")
        elif ext == "res":
            keep = os.path.basename(stem) in RESOURCE_ALLOW
        if not keep:
            continue
        rank = prefer.index("." + sext) if "." + sext in prefer else len(prefer)
        cur = best.get(stem)
        if cur is None or rank < cur[0]:
            best[stem] = (rank, src, stem + "." + ext, e)
    todo = [(src, dst, e) for _, src, dst, e in best.values()]
    todo.sort(key=lambda t: t[1])
    return todo


def prepare_assets(source, directory, *, also_dump_rsc=False):
    entries = verified_pack(source)
    project = next(e for e in entries if e[0] == "project.binary")
    settings = parse_project_binary(read_entry(project))
    if (settings.get("application/config/name"), settings.get("application/config/version")) != ("Graphwar", "2.0.60"):
        raise PackError("需要 Graphwar II 2.0.60 的安装包")

    # Complete both plans before writing. A missing decoder or audio resource
    # is a build error and cannot be mistaken for a successful extraction.
    sys.path.insert(0, str(ROOT / "client/src/audio"))
    import extract_audio
    sounds = extract_audio.decode(entries)
    files = {dest: ("res://" + src, read_entry(e)) for src, dest, e in plan(entries)}
    sounds_dir = output_file(directory, "sounds")
    stale_marker = output_file(directory, asset_pack.STAGED_MARKER_NAME)
    if stale_marker.is_file():
        stale_marker.unlink()
    write_assets(directory, files, GRAPHICS)
    write_assets(sounds_dir, sounds, SOUNDS)
    data = json.dumps(settings, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    output_file(directory, SETTINGS).write_bytes(data.encode("utf-8"))
    verify_client(directory, strict_original=True)
    if also_dump_rsc:
        count, manifest_path = dump_raw_rsc(entries)
        print(f"已同步写出原始 rsc/ 解包文件 {count} 个，清单 {manifest_path}")


def main(argv):
    ap = argparse.ArgumentParser(
        description="准备客户端资源：支持原版 2.0.60 PCK/EXE/ZIP（路线 A）与自定义 GW2 Asset Pack v1（路线 B）"
    )
    ap.add_argument("--pck", "--exe", "--zip", dest="pck", default=None,
                    help="原版 Graphwar.pck / Graphwar.exe / ZIP 路径")
    ap.add_argument("--pack", type=Path, default=None,
                    help="路线 B：自定义 GW2 Asset Pack v1 目录或 .zip")
    ap.add_argument("--overlay", type=Path, action="append", default=[],
                    help="叠加自定义资源包（可重复指定，后叠加的优先生效）")
    ap.add_argument("--fill-missing", action="store_true",
                    help="为缺失的必需槽位自动生成程序化占位贴图、占位音频与系统备用字体")
    ap.add_argument("--fallback-font", type=Path, default=None,
                    help="配合 --fill-missing 或 --init-pack 指定备用 TTF/OTF 字体")
    ap.add_argument("--godot", default=None,
                    help="路线 B 编译所需 Godot 4.7 可执行文件路径（默认自动探测）")
    ap.add_argument("--also-dump-rsc", action="store_true",
                    help="路线 A 可选：顺带将原版全部 692 个原始文件解包至 rsc/")
    ap.add_argument("--checked-mode", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--strict-original", action="store_true",
                    help="配合 --check：强制按原版 2.0.60 SHA-256 校验，拒绝自定义资源包")
    ap.add_argument("--required-only", action="store_true",
                    help="配合 --export-pack：仅导出必需槽位，跳过孤儿音频与参考图")
    ap.add_argument("--empty", action="store_true",
                    help="配合 --init-pack：仅生成 pack.json 与说明，不生成占位模板文件")
    ap.add_argument("--include-optional", action="store_true",
                    help="配合 --init-pack：同时生成可选槽位的占位模板")
    ap.add_argument("--partial", action="store_true",
                    help="配合 --validate-pack：按局部叠加包（overlay）模式校验，允许缺少必需槽位")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true", help="列出原版包中的图形与字体，不写文件")
    mode.add_argument("--check", action="store_true", help="校验目标目录资源清单、大小与 SHA-256")
    mode.add_argument("--export-pack", type=Path, default=None,
                      help="将原版 2.0.60 安装包导出为符合 GW2 Asset Pack v1 规范的目录或 .zip")
    mode.add_argument("--init-pack", type=Path, default=None,
                      help="生成含程序化占位素材的 GW2 Asset Pack v1 创作者模板目录或 .zip")
    mode.add_argument("--validate-pack", type=Path, default=None,
                      help="仅校验指定 GW2 Asset Pack v1 的格式与完整性，不写文件")
    args = ap.parse_args(argv)
    if (args.check or args.list or args.export_pack or args.init_pack or args.validate_pack) and (
            args.pack or args.overlay or args.fill_missing):
        ap.error("检查、列举、导出或初始化命令不能与资源准备参数 --pack / --overlay / --fill-missing 混用")
    if args.checked_mode and not args.check:
        ap.error("--checked-mode requires --check")
    if args.strict_original and not args.check:
        ap.error("--strict-original 需要配合 --check")
    if args.pck and (args.check or args.init_pack or args.validate_pack):
        ap.error("--pck 仅用于读取原包，不能与 --check / --init-pack / --validate-pack 混用")
    try:
        if args.check:
            marker = verify_client(args.out, strict_original=args.strict_original)
            if args.checked_mode:
                print("original" if marker is None else marker["mode"])
                return 0
            if marker is None:
                print(f"资源校验通过（原版 2.0.60），图形与字体 {GRAPHICS[2]} 个，音频 {SOUNDS[2]} 个，位于 {args.out}")
            else:
                c = marker["counts"]
                print(
                    f"资源校验通过（GW2 Asset Pack v1 / {marker['mode']}），"
                    f"贴图 {c['textures']}、字体 {c['fonts']}、资源 {c['resources']}、音频 {c['sounds']}"
                    f"（占位 {c['placeholders']}），位于 {args.out}"
                )
            return 0
        if args.list:
            todo = plan(verified_pack(args.pck or DEFAULT_PCK))
            for src, dest, entry in todo:
                print(f"{dest} <- res://{src} ({entry[2]} B)")
            print(f"共 {len(todo)} 个")
            return 0
        if args.export_pack is not None:
            meta = asset_pack.export_original_as_pack(
                args.pck or DEFAULT_PCK, args.export_pack, required_only=args.required_only
            )
            c = meta["counts"]
            print(
                f"已导出 GW2 Asset Pack v1 至 {args.export_pack}："
                f"贴图 {c['textures']}、字体 {c['fonts']}、音频 {c['sounds']}"
                f"（{'仅必需项' if args.required_only else '含游戏内可选项'}）"
            )
            return 0
        if args.init_pack is not None:
            counts = asset_pack.init_starter_pack(
                args.init_pack,
                empty=args.empty,
                include_optional=args.include_optional,
                fallback_font=args.fallback_font,
            )
            print(
                f"已生成 GW2 Asset Pack v1 创作者脚手架于 {args.init_pack}："
                f"贴图模板 {counts['textures']}、字体 {counts['fonts']}、音频模板 {counts['sounds']}"
            )
            return 0
        if args.validate_pack is not None:
            report = asset_pack.validate_pack(args.validate_pack, partial=args.partial)
            c = report["counts"]
            print(
                f"包结构统计：贴图 {c['textures']}、字体 {c['fonts']}、音频 {c['sounds']}、未识别 {c['unknown']}"
            )
            for w in report["warnings"]:
                print(f"[WARN] {w}")
            for e in report["errors"]:
                print(f"[ERROR] {e}", file=sys.stderr)
            if not report["ok"]:
                return 1
            print(f"GW2 Asset Pack v1 校验通过：{args.validate_pack}")
            return 0

        if args.pack is not None and args.pck is not None:
            ap.error("--pck 与 --pack 不能同时使用；若需在原版之上局部替换，请用 --pck 配合 --overlay")

        use_custom = bool(args.pack is not None or args.overlay or args.fill_missing)
        if not use_custom:
            prepare_assets(args.pck or DEFAULT_PCK, args.out, also_dump_rsc=args.also_dump_rsc)
            print(f"资源校验通过（原版 2.0.60），图形与字体 {GRAPHICS[2]} 个，音频 {SOUNDS[2]} 个，位于 {args.out}")
            return 0

        if args.also_dump_rsc and args.pck is None:
            ap.error("--also-dump-rsc 仅适用于配合原版 --pck/--exe/--zip")

        pck_base = args.pck
        if pck_base is None and args.pack is None and not args.fill_missing:
            # Pure `--overlay` without `--pack` or `--fill-missing` layers onto the default original PCK.
            pck_base = DEFAULT_PCK
        marker = asset_pack.stage_asset_pack(
            args.out,
            pck_source=pck_base,
            pack_source=args.pack,
            overlays=args.overlay,
            fill_missing=args.fill_missing,
            fallback_font=args.fallback_font,
            godot=args.godot,
        )
        if args.also_dump_rsc and pck_base is not None:
            count, manifest_path = dump_raw_rsc(verified_pack(pck_base))
            print(f"已同步写出原始 rsc/ 解包文件 {count} 个，清单 {manifest_path}")
        c = marker["counts"]
        print(
            f"资源准备与校验通过（GW2 Asset Pack v1 / {marker['mode']}），"
            f"贴图 {c['textures']}、字体 {c['fonts']}、资源 {c['resources']}、音频 {c['sounds']}"
            f"（占位 {c['placeholders']}），位于 {args.out}"
        )
        return 0
    except (OSError, ImportError, ValueError, struct.error) as error:
        ap.error(str(error))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
