#!/usr/bin/env python3
"""Check Godot smoke APK resources against the trusted imported synthetic scene."""

import argparse
import hashlib
import json
from pathlib import Path
import re
from zipfile import BadZipFile, ZipFile

import asset_pack as slots


def alias_paths():
    """Godot needs these literal import paths even when there is no source file."""
    return {
        item["source_ref"].removeprefix("res://") + ".import": "assets/" + item["staged"]
        for item in [
            *slots.TEXTURE_SLOTS.values(),
            *(slots.FONT_SLOTS[k] for k in slots.REQUIRED_FONT_SLOTS),
        ]
    }


def inspect_resources(z: ZipFile, scene: Path) -> dict[str, int]:
    """Check these paths and remaps without extracting the APK or invoking Godot."""
    aliases = alias_paths()
    sounds = {"sounds/" + slots.AUDIO_SLOTS[k]["staged"] for k in slots.REQUIRED_AUDIO_SLOTS}
    wav = "sounds/humm.wav"
    # Godot names the import cache using the MD5 of the canonical resource URI.
    caches = {}
    for src in sorted(sounds - {wav}):
        key = hashlib.md5(f"res://{src}".encode(), usedforsecurity=False).hexdigest()
        caches[src + ".import"] = f".godot/imported/{Path(src).name}-{key}.mp3str"
    if len(aliases) != 144 or len(caches) != 5 or wav not in sounds:
        raise ValueError("unexpected smoke slot catalog")

    expected = set(aliases) | set(caches) | set(caches.values()) | {wav}
    reserved = (
        ".svg.import",
        ".ttf.import",
        ".mp3.import",
        ".wav.import",
        ".mp3",
        ".mp3str",
        ".wav",
        ".sample",
        ".mp3.remap",
        ".wav.remap",
        ".svg.remap",
        ".ttf.remap",
    )
    files = set(z.namelist())
    seen = set()
    for entry in z.infolist():
        name = entry.filename
        if (
            name != entry.orig_filename
            or "\\" in name
            or name.casefold() in seen
            or any(p in ("", ".", "..") for p in name.removesuffix("/").split("/"))
        ):
            raise ValueError("ambiguous APK path")
        seen.add(name.casefold())
        if entry.is_dir():
            continue
        key = name.casefold()
        if key.endswith(reserved) or key.startswith(("assets/sounds/", "assets/assets/sounds/")):
            if not name.startswith("assets/") or name[7:] not in expected:
                raise ValueError(f"unexpected resource: {name}")

    def compare(path, *, mp3=False):
        name = "assets/" + path
        if name not in files:
            raise ValueError(f"missing resource: {path}")
        source = (scene / path).read_bytes()
        if mp3:
            # Godot strips deps/params and terminates the exported remap with NUL.
            source = source.partition(b"[deps]")[0].rstrip() + b"\n\0"
        if not source or z.getinfo(name).file_size != len(source) or z.read(name) != source:
            raise ValueError(f"staged bytes differ: {path}")
        return source

    for alias, target in (aliases | caches).items():
        audio = alias in caches
        data = compare(alias, mp3=audio).removesuffix(b"\0").decode("utf-8")
        if audio:
            header = r'importer="mp3"\ntype="AudioStreamMP3"\nuid="uid://[a-z0-9]+"'
        elif alias.endswith(".svg.import"):
            header = r'importer="texture"\ntype="CompressedTexture2D"'
        else:
            header = r'importer="font_data_dynamic"\ntype="FontFile"'
        pattern = rf'\[remap\]\n+{header}\npath="res://{re.escape(target)}"\n'
        if alias.endswith(".svg.import"):
            pattern += r'(?:metadata=\{\n"vram_texture": false\n\}\n)?'
        if not re.fullmatch(pattern, data):
            raise ValueError(f"unexpected remap: {alias}")
        compare(target)
    compare(wav)
    return dict(
        aliases=len(aliases),
        mp3_remaps=len(caches),
        mp3_caches=len(set(caches.values())),
        raw_wavs=1,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("apk", type=Path)
    parser.add_argument("scene", type=Path)
    args = parser.parse_args()
    try:
        with ZipFile(args.apk) as apk:
            print(json.dumps(inspect_resources(apk, args.scene), sort_keys=True))
    except (BadZipFile, OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"APK resource check failed: {exc}\n")
