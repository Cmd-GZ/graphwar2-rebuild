#!/usr/bin/env python3
"""从 Graphwar.pck 还原游戏资源到 rsc/，并生成清单。

只做"按原始路径解包 + 校验"，不做格式转换：
`.ctex`（压缩纹理）、`.scn`（二进制场景）、`.gdc`（GDScript 字节码）、
`.res` 等**本身就是 Godot 可加载的资源**，转成 PNG/文本反而会丢信息。

Godot 4 PCK（v2）布局：
    u32 magic 'GDPC' | u32 pack_version | u32 ver_major | u32 ver_minor | u32 ver_patch
    u32 pack_flags | u64 file_base | 16 * u32 reserved
    u32 file_count | [ u32 path_len | path(padded 4) | u64 offset | u64 size |
                       u8 md5[16] | u32 flags ] * file_count
偏移以 `file_base` 为基准（除非设置了相对标志，这里按实际取值处理）。

用法：
    ../.venv/bin/python tools/pck_extract.py                 # 解到 ./rsc
    ../.venv/bin/python tools/pck_extract.py --out rsc --verify
"""

import argparse
import hashlib
import os
import struct
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SUB = os.path.dirname(HERE)
ROOT = os.path.dirname(SUB)
DEFAULT_PCK = os.path.join(ROOT, "Graphwar.pck")

MAGIC = 0x43504447  # 'GDPC'


def parse_pck(path):
    """Read standalone/embedded Godot PCK v2–v4 without executing its contents.

    Offset rules follow Godot 4.7 core/io/file_access_pack.cpp::try_open_pack:
    v3/v4 file_base and directory_offset are relative to the PCK header;
    v2 file_base is relative only when PACK_REL_FILEBASE (2) is set.
    """
    with open(path, "rb") as source:
        data = source.read()
    start, end = 0, len(data)
    if data[:4] != b"GDPC":
        if len(data) < 12 or data[-4:] != b"GDPC":
            raise ValueError("No standalone PCK header or embedded PCK footer: %s" % path)
        pack_size, = struct.unpack_from("<Q", data, len(data) - 12)
        end = len(data) - 12
        start = end - pack_size
    if start < 0 or end - start < 96 or data[start:start + 4] != b"GDPC":
        raise ValueError("Invalid/truncated PCK header: %s" % path)
    _, pack_ver, vmaj, vmin, vpat, flags, stored_base = struct.unpack_from(
        "<6IQ", data, start)
    if pack_ver not in (2, 3, 4):
        raise ValueError("Unsupported PCK version: %d" % pack_ver)
    if flags & ~2:
        raise ValueError("Encrypted/sparse PCK is unsupported (flags=%d)" % flags)
    base = stored_base + (start if pack_ver >= 3 or flags & 2 else 0)
    if pack_ver >= 3:
        directory, = struct.unpack_from("<Q", data, start + 32)
        off = start + directory
    else:
        off = start + 96
    dir_offset = off
    if not start <= off <= end - 4:
        raise ValueError("PCK directory outside pack")
    count, = struct.unpack_from("<I", data, off)
    off += 4
    files = []
    for _ in range(count):
        if off + 4 > end:
            raise ValueError("Truncated PCK directory")
        plen, = struct.unpack_from("<I", data, off)
        off += 4
        if off + plen + 36 > end:
            raise ValueError("Truncated PCK entry")
        name = data[off:off + plen].rstrip(b"\x00").decode("utf-8")
        off += plen
        foff, fsize = struct.unpack_from("<QQ", data, off)
        md5 = data[off + 16:off + 32]
        fflags, = struct.unpack_from("<I", data, off + 32)
        off += 36
        name = name.removeprefix("res://")
        if (not name or "\\" in name or ":" in name
                or any(part in ("", ".", "..") for part in name.split("/"))):
            raise ValueError("Invalid resource path: %r" % name)
        if fflags:
            raise ValueError("Unsupported PCK entry flags for %s: %d" % (name, fflags))
        if base + foff < start or base + foff + fsize > end:
            raise ValueError("PCK file outside pack: %s" % name)
        files.append({"path": name, "offset": foff, "size": fsize,
                      "md5": md5.hex(), "flags": fflags})
    return data, files, {"pack_version": pack_ver,
                         "godot": "%d.%d.%d" % (vmaj, vmin, vpat),
                         "flags": flags, "file_base": stored_base,
                         "dir_offset": dir_offset, "base": base,
                         "pack_start": start, "pack_end": end}


def iter_pck(path):
    """Shared, MD5-verified entries for the media and audio extractors."""
    data, files, meta = parse_pck(path)
    for entry in files:
        offset = meta["base"] + entry["offset"]
        size = entry["size"]
        digest = bytes.fromhex(entry["md5"])
        if hashlib.md5(data[offset:offset + size]).digest() != digest:
            raise ValueError("PCK MD5 mismatch: %s" % entry["path"])
        yield entry["path"], offset, size, digest, data


def main(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--pck", default=DEFAULT_PCK)
    ap.add_argument("--out", default=os.path.join(SUB, "rsc"))
    ap.add_argument("--verify", action="store_true", help="按 md5 校验每个文件")
    a = ap.parse_args(argv)

    data, files, meta = parse_pck(a.pck)
    print("PCK: %s  godot %s  pack v%d  文件 %d 个  file_base=0x%x"
          % (os.path.basename(a.pck), meta["godot"], meta["pack_version"],
             len(files), meta["base"]))

    written = 0
    total = 0
    bad = 0
    manifest = []
    for f in files:
        dst = os.path.join(a.out, f["path"])
        os.makedirs(os.path.dirname(dst) or a.out, exist_ok=True)
        start = meta["base"] + f["offset"]
        blob = data[start:start + f["size"]]
        if len(blob) != f["size"]:
            print("  截断:", f["path"], len(blob), "!=", f["size"])
            bad += 1
            continue
        if a.verify:
            got = hashlib.md5(blob).hexdigest()
            if got != f["md5"]:
                print("  md5 不符:", f["path"], got, "!=", f["md5"])
                bad += 1
                continue
        with open(dst, "wb") as fh:
            fh.write(blob)
        manifest.append((f["path"], f["size"], hashlib.sha256(blob).hexdigest()))
        written += 1
        total += f["size"]

    man = os.path.join(a.out, "MANIFEST.tsv")
    with open(man, "w", encoding="utf-8") as fh:
        fh.write("path\tsize\tsha256\n")
        for p, s, h in sorted(manifest):
            fh.write("%s\t%d\t%s\n" % (p, s, h))
    print("写出 %d 个文件, 共 %.1f MiB, 清单 %s" % (written, total / 1048576, man))
    if bad:
        print("失败 %d 个" % bad)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
