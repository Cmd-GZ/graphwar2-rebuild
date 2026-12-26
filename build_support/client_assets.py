"""Shared checks for the Graphwar II 2.0.60 player build. Standard library only."""
import hashlib
from pathlib import Path
import shutil

from pck_extract import DEFAULT_PCK as DEFAULT_PCK
from pck_extract import dump_raw_rsc as dump_raw_rsc
from pck_extract import (DESKTOP_MANIFEST, MACOS_MANIFEST, ROOT, PackError, iter_pck,
                         output_file, pack_manifest, read_entry, safe_name)

# SHA-256 of the generated UTF-8 manifests (LF). Verify the lists themselves so
# deleting an entry from the list cannot turn a partial install into a pass.
GRAPHICS = ("MANIFEST.tsv", 1, 148, "b77cba17dfef5c917d9f7481b41965e884a700b4335f7b2496eedc35cc283764")
# The macOS container for button_font.res differs from Linux and Windows.
MACOS_GRAPHICS_SHA = "b9df7d25c2bb098ae4ad855e22b384a5cd14f14d21630d4244d9e54b4b216753"
SOUNDS = ("AUDIO_MANIFEST.tsv", 0, 10, "50d022cac415dbb925a66a9f04b3e7a1585406f3629fc24a186a54b0da2c0a01")
SETTINGS = "original_project_settings.json"
SETTINGS_SHA = "bd86afaca74d1a125c90637745417c1280ea34f512c49e43653b62d04410b24d"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def verified_pack(source):
    """Check every path, size and SHA-256 before parsing any resource."""
    entries = list(iter_pck(source))
    manifest = (ROOT / "rsc/MANIFEST.tsv").read_text(encoding="utf-8")
    if sha(manifest.encode("utf-8")) != DESKTOP_MANIFEST:
        raise PackError("仓库 rsc/MANIFEST.tsv 与 2.0.60 不匹配，请重新检出")
    found = pack_manifest(entries)
    if found != manifest and sha(found.encode("utf-8")) != MACOS_MANIFEST:
        raise PackError("所选包与 Graphwar II 2.0.60 的 Linux/Windows 或 macOS 完整清单均不匹配")
    return entries


def import_map(entries):
    """Map the exported product back to the original res:// path."""
    result = {}
    for entry in entries:
        name = entry[0]
        if not name.endswith((".import", ".remap")):
            continue
        src, dest = name.rsplit(".", 1)[0], None
        for line in read_entry(entry).decode("utf-8").splitlines():
            key, _, value = line.strip().partition("=")
            if key == "source_file":
                src = value.strip().strip('"').removeprefix("res://")
            elif key == "path":
                dest = value.strip().strip('"').removeprefix("res://")
        if dest:
            result[safe_name(dest)] = safe_name(src)
    return result


def _validate_list(text, spec):
    name, index, count, digest = spec
    lines = text.splitlines()
    digests = (digest, MACOS_GRAPHICS_SHA) if spec == GRAPHICS else (digest,)
    if len(lines) != count + 1 or sha(text.encode("utf-8")) not in digests:
        raise PackError(f"{name} 与 2.0.60 不匹配，应有 {count} 个文件")
    return [line.split("\t") for line in lines[1:]]


def write_assets(directory, files, spec):
    """files maps output path to (source path, bytes), already decoded."""
    name, index, _, _ = spec
    text = "# source\tfile\tbytes\tsha256\n" if index else "# file\tsource\tbytes\tsha256\n"
    for filename, (source, data) in sorted(files.items()):
        pair = (source, filename) if index else (filename, source)
        text += "\t".join((*pair, str(len(data)), sha(data))) + "\n"
    _validate_list(text, spec)
    for filename, (_, data) in files.items():
        dest = output_file(directory, filename)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    output_file(directory, name).write_bytes(text.encode("utf-8"))


def check_assets(directory, spec, copy_to=None):
    name, index, _, _ = spec
    text = output_file(directory, name).read_text(encoding="utf-8")
    for row in _validate_list(text, spec):
        dest = output_file(directory, row[index])
        if dest.stat().st_size != int(row[2]) or sha(dest.read_bytes()) != row[3]:
            raise PackError(f"资源大小或 SHA-256 校验失败 {dest}")
        if copy_to is not None:
            out = output_file(copy_to, row[index])
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(dest, out)
    if copy_to is not None:
        output_file(copy_to, name).write_bytes(text.encode("utf-8"))


def verify_client(directory, copy_to=None, strict_original=False):
    # Only copy verified resources, never stale import caches or extra scripts.
    marker = output_file(directory, "ASSET_PACK.json")
    if not strict_original and marker.is_file():
        import asset_pack
        return asset_pack.verify_staged_pack(directory, copy_to=copy_to)
    sounds = output_file(directory, "sounds")
    sounds_copy = None if copy_to is None else output_file(copy_to, "sounds")
    check_assets(directory, GRAPHICS, copy_to)
    check_assets(sounds, SOUNDS, sounds_copy)
    settings = output_file(directory, SETTINGS).read_text(encoding="utf-8")
    if sha(settings.encode("utf-8")) != SETTINGS_SHA:
        raise PackError(f"{SETTINGS} 与 2.0.60 不匹配")
    if copy_to is not None:
        output_file(copy_to, SETTINGS).write_bytes(settings.encode("utf-8"))
    return None
