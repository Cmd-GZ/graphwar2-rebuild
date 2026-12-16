#!/usr/bin/env python3
"""从本机 Graphwar II 2.0.60 的独立或内嵌 PCK 准备客户端资源。

    python3 tools/extract_assets.py --pck /path/to/Graphwar.pck
    python3 tools/extract_assets.py --exe /path/to/Graphwar.exe
    python3 tools/extract_assets.py --check

只读输入并与仓库 rsc/MANIFEST.tsv 逐条核对。运行时加载的图片、字体和音频不入库。
"""

import argparse
import json
import os
from pathlib import Path
import struct
import sys

# The Windows embeddable Python omits the script directory from sys.path.
sys.path.insert(0, str(Path(__file__).resolve().parent))
from client_assets import (DEFAULT_PCK, GRAPHICS, ROOT, SETTINGS, SOUNDS, PackError,
                           import_map, output_file, read_entry, verified_pack,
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


def prepare_assets(source, directory):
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
    write_assets(directory, files, GRAPHICS)
    write_assets(Path(directory) / "sounds", sounds, SOUNDS)
    data = json.dumps(settings, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    output_file(directory, SETTINGS).write_bytes(data.encode("utf-8"))
    verify_client(directory)


def main(argv):
    ap = argparse.ArgumentParser(description="从 Graphwar.exe 或 Graphwar.pck 准备本地资源")
    ap.add_argument("--pck", "--exe", "--zip", default=DEFAULT_PCK)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--list", action="store_true", help="列出图形与字体，不写文件")
    mode.add_argument("--check", action="store_true", help="只校验两份清单、设置、大小与 SHA-256")
    args = ap.parse_args(argv)
    try:
        if args.check:
            verify_client(args.out)
        elif args.list:
            todo = plan(verified_pack(args.pck))
            for src, dest, entry in todo:
                print(f"{dest} <- res://{src} ({entry[2]} B)")
            print(f"共 {len(todo)} 个")
            return 0
        else:
            prepare_assets(args.pck, args.out)
        print(f"资源校验通过，图形与字体 {GRAPHICS[2]} 个，音频 {SOUNDS[2]} 个，位于 {args.out}")
        return 0
    except (OSError, ImportError, ValueError, struct.error) as error:
        ap.error(str(error))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
