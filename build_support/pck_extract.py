#!/usr/bin/env python3
"""Read a standalone Godot 4.7 PCK v4 or the embedded pack in Graphwar.exe.

Directory and data offsets are relative to the pack start. The Windows footer
is a little-endian u64 length followed by GDPC. Never execute the input.
Use tools/extract_assets.py for the playable client, which also checks the
reference manifest and converts the imported audio containers.
"""

from contextlib import contextmanager
import argparse
import hashlib
import ntpath
import os
from pathlib import Path, PureWindowsPath
import struct
import sys
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_PCK = os.environ.get("GW2_PCK") or next(
    (str(p) for p in (ROOT / ".reference/game/Graphwar.pck", ROOT / "Graphwar.pck",
                      ROOT.parent / "Graphwar.pck") if p.is_file()),
    str(ROOT / "Graphwar.pck"))
HEADER = struct.Struct("<4s5I2Q")
RECORD = struct.Struct("<QQ16sI")
FOOTER = struct.Struct("<Q4s")
# Whole sorted manifests of path, size and SHA-256, including the header and final LF.
DESKTOP_MANIFEST = "7c70fb9a7764698e7fa38cb5acb4bb8432354c21698ebc66d67b059508055de2"
MACOS_MANIFEST = "5173d07617e561da2734fe2a237aafe760f03ed5e890b12be157c8b5ca31a88b"


class PackError(ValueError):
    """Input format or integrity error that can be reported without a traceback."""


@contextmanager
def _source(path):
    # A player may still have the download archive. Read one named member
    # directly, never extract paths or load DLLs from the archive.
    if Path(path).suffix.lower() != ".zip":
        with open(path, "rb") as stream:
            yield stream
        return
    try:
        with zipfile.ZipFile(path) as archive:
            candidates = [i for i in archive.infolist() if not i.is_dir()
                          and PureWindowsPath(i.filename).name.lower() in ("graphwar.exe", "graphwar.pck")]
            if len(candidates) != 1:
                raise PackError("ZIP 中应当只有一个 Graphwar.exe 或 Graphwar.pck，请直接选择游戏文件")
            entry = candidates[0]
            # Bound decompression by the largest supported 2.0.60 input.
            if entry.file_size > 129_610_560 or entry.flag_bits & 1:
                raise PackError("请选择未加密的 Graphwar II 2.0.60 原版 ZIP")
            with archive.open(entry) as stream:
                yield stream
    except (zipfile.BadZipFile, NotImplementedError) as error:
        raise PackError(f"无法读取游戏 ZIP，{error}") from error


def _read_pack(path):
    with _source(path) as stream:
        magic = stream.read(4)
        end = stream.seek(0, os.SEEK_END)
        if magic == b"GDPC":
            start, size = 0, end
        elif magic[:2] == b"MZ" and end >= FOOTER.size:
            stream.seek(-FOOTER.size, os.SEEK_END)
            size, tag = FOOTER.unpack(stream.read(FOOTER.size))
            start = end - FOOTER.size - size
            if tag != b"GDPC" or start < 2 or size < HEADER.size:
                raise PackError("EXE 末尾没有有效的内嵌 PCK，请选择 Graphwar.exe 或独立的 Graphwar.pck")
        else:
            raise PackError("请选择原版 Graphwar.exe 或 Graphwar.pck")
        stream.seek(start)
        data = stream.read(size)
    if len(data) < HEADER.size or len(data) != size or data[:4] != b"GDPC":
        raise PackError("PCK 文件头缺失或文件已截断")
    return data, start


def safe_name(name):
    # Reject Windows devices, drive paths and alternate streams even on Linux.
    for part in name.split("/"):
        if (not part or part in (".", "..") or part.endswith((" ", "."))
                or any(c in '\\:*?"<>|' or ord(c) < 32 for c in part)
                or (ntpath.isreserved(part) if hasattr(ntpath, "isreserved")
                    else PureWindowsPath(part).is_reserved())):
            raise PackError(f"非法资源路径 {name!r}")
    return name


def output_file(directory, name):
    base = Path(directory).resolve()
    dest = base / safe_name(name)
    # A pre-existing symlink must not redirect a write out of the destination.
    if dest.resolve() != dest:
        raise PackError(f"输出路径经过链接 {dest}")
    return dest


def parse_pck(path):
    data, start = _read_pack(path)
    _, version, major, minor, patch, flags, base, directory = HEADER.unpack_from(data)
    if version != 4 or flags & ~2:
        raise PackError(f"不支持的 PCK 格式 v{version} flags={flags}，需要未加密的 v4 完整包")
    if not (HEADER.size <= base <= directory <= len(data) - 4):
        raise PackError("PCK 数据或目录偏移超出文件范围")
    count, = struct.unpack_from("<I", data, directory)
    pos = directory + 4
    if not count or count > (len(data) - pos) // (4 + RECORD.size):
        raise PackError("PCK 目录条目数无效")
    files, names = [], set()
    for i in range(count):
        if pos + 4 > len(data):
            raise PackError(f"PCK 目录截断于第 {i + 1} 项")
        length, = struct.unpack_from("<I", data, pos)
        pos += 4
        record = pos + ((length + 3) & ~3)
        if not length or record + RECORD.size > len(data):
            raise PackError(f"PCK 第 {i + 1} 项路径长度无效")
        name = data[pos:pos + length].rstrip(b"\0").decode("utf-8")
        name = safe_name(name.removeprefix("res://"))
        if name.casefold() in names:
            raise PackError(f"PCK 重复路径 {name}")
        names.add(name.casefold())
        off, size, md5, file_flags = RECORD.unpack_from(data, record)
        pos = record + RECORD.size
        if file_flags or base + off + size > directory:
            raise PackError(f"PCK 条目越界或有不支持的标志 {name}")
        files.append(dict(path=name, offset=off, size=size, md5=md5.hex(), flags=file_flags))
    return data, files, dict(pack_version=version, godot=f"{major}.{minor}.{patch}",
                             flags=flags, file_base=base, dir_offset=directory,
                             base=base, embedded_offset=start)


def iter_pck(path, verify=True):
    """Yield (name, offset in pack, size, MD5 bytes, pack bytes)."""
    data, files, meta = parse_pck(path)
    for item in files:
        name, size, off = item["path"], item["size"], meta["base"] + item["offset"]
        digest = bytes.fromhex(item["md5"])
        if verify and hashlib.md5(memoryview(data)[off:off + size], usedforsecurity=False).digest() != digest:
            raise PackError(f"PCK 条目 MD5 不符，文件可能已损坏 {name}")
        yield name, off, size, digest, data


def read_entry(entry):
    _, off, size, _, data = entry
    return data[off:off + size]


def pack_manifest(entries):
    rows = sorted((e[0], e[2], hashlib.sha256(read_entry(e)).hexdigest()) for e in entries)
    return "path\tsize\tsha256\n" + "".join(
        f"{name}\t{size}\t{digest}\n" for name, size, digest in rows
    )


def dump_raw_rsc(entries, directory=None):
    """Keep the tracked desktop inventory intact when inspecting a different export."""
    out = (ROOT / "rsc" if directory is None else Path(directory)).resolve()
    text = pack_manifest(entries)
    if out == (ROOT / "rsc").resolve():
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if digest == MACOS_MANIFEST:
            out = output_file(out, "macos")
        elif digest != DESKTOP_MANIFEST:
            raise PackError("该包与仓库的 2.0.60 清单不符，请用 --out 指定独立目录")
    path = output_file(out, "MANIFEST.tsv")
    for entry in entries:
        dest = output_file(out, entry[0])
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(read_entry(entry))
    if not path.is_file() or path.read_text(encoding="utf-8") != text:
        path.write_bytes(text.encode("utf-8"))
    return len(entries), path


def main(argv):
    ap = argparse.ArgumentParser(description="按原始路径解包，默认输出到 rsc/，macOS 版输出到 rsc/macos/")
    ap.add_argument("--pck", "--exe", "--zip", default=DEFAULT_PCK)
    ap.add_argument("--out", type=Path, default=ROOT / "rsc")
    ap.add_argument("--verify", action="store_true", help="先校验所有条目的 MD5")
    args = ap.parse_args(argv)
    try:
        entries = list(iter_pck(args.pck, args.verify))
        count, path = dump_raw_rsc(entries, args.out)
        print(f"写出 {count} 个文件，清单 {path}")
        return 0
    except (OSError, ValueError) as error:
        ap.error(str(error))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
