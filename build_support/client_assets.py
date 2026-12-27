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


# Godot imports the five effects. The player reads the flight sound as raw PCM.
_KEEP_WAV = b'[remap]\n\nimporter="keep"\n'


def _sound_paths(client):
    import asset_pack

    for slot in sorted(asset_pack.REQUIRED_AUDIO_SLOTS):
        name = asset_pack.AUDIO_SLOTS[slot]["staged"]
        yield output_file(client, f"assets/sounds/{name}"), output_file(client, f"sounds/{name}")


def stage_sounds(client):
    """Populate res://sounds/ in a fresh project from its verified asset cache."""
    paths = list(_sound_paths(client))
    for source, _ in paths:
        if not source.is_file() or not source.stat().st_size:
            raise PackError(f"音频缓存缺失或为空 {source}")
    skip = output_file(client, "assets/sounds/.gdignore")
    output_file(client, "sounds").mkdir()
    skip.touch(exist_ok=False)
    for source, target in paths:
        with source.open("rb") as src, target.open("xb") as dst:
            shutil.copyfileobj(src, dst)
    with output_file(client, "sounds/humm.wav.import").open("xb") as f:
        f.write(_KEEP_WAV)


def verify_sounds(client):
    """Check the playable copies separately from the reusable pack manifests."""
    skip = output_file(client, "assets/sounds/.gdignore")
    keep = output_file(client, "sounds/humm.wav.import")
    if (not skip.is_file() or not keep.is_file()
            or keep.stat().st_size != len(_KEEP_WAV) or keep.read_bytes() != _KEEP_WAV):
        raise PackError("音频导入设置已损坏，请重新构建客户端")
    for source, target in _sound_paths(client):
        if source.is_file() and target.is_file() and 0 < source.stat().st_size == target.stat().st_size:
            with source.open("rb") as src, target.open("rb") as dst:
                if all(dst.read(len(block)) == block for block in iter(lambda: src.read(1 << 20), b"")):
                    continue
        raise PackError(f"运行目录的音频与缓存不符，请重新构建客户端 {target}")
