#!/usr/bin/env python3
"""GW2 Asset Pack v1: slot catalog, validation, codec, placeholders, and Godot staging.

Standard library only (optional `ffmpeg` for non-MP3 SFX transcoding; Python 3.14+
`compression.zstd`, `zstandard`, or `zstd` CLI for `--export-pack` font extraction).

This module keeps Route A (verified Graphwar II 2.0.60 passthrough) untouched and
provides Route B (custom GW2 Asset Pack v1), `--overlay`, `--fill-missing`,
`--export-pack`, `--init-pack`, and `--validate-pack` on top of the shared
`pck_extract.py` / `client_assets.py` primitives.
"""

from dataclasses import dataclass, field
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import shutil
import stat
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import zipfile
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
from pck_extract import ROOT, PackError, output_file, read_entry, safe_name

PACK_FORMAT = "gw2-asset-pack/v1"
STAGED_FORMAT = "gw2-asset-pack-staged/v1"
PACK_MANIFEST_NAME = "pack.json"
STAGED_MARKER_NAME = "ASSET_PACK.json"

TEXTURE_EXTS = (".svg", ".png", ".webp")
FONT_EXTS = (".ttf", ".otf")
AUDIO_EXTS = (".mp3", ".wav", ".ogg")
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_PACK_BYTES = 512 * 1024 * 1024

# ------------------------------------------------------------------ Canonical Slot Catalog
# Exact 142 texture slots matching tracked `client/**/*.svg.import`, with 2.0.60 reference
# dimensions (width, height), required flag, and transparent-placeholder flag.

_ROOT_UI_128 = (
    "add_bot_option",
    "arrow_left",
    "arrow_left_bar",
    "arrow_right",
    "arrow_right_bar",
    "axis_option_0",
    "axis_option_1",
    "axis_option_2",
    "axis_option_3",
    "basic_soldier",
    "delete_left",
    "delete_right",
    "dx_dy_option",
    "empty_soldier",
    "fx_option",
    "hide_extra_buttons",
    "hide_names",
    "lock",
    "minus",
    "mute",
    "no_chat",
    "no_chat_new_chat",
    "pause_option",
    "play_option",
    "plus",
    "return",
    "show_extra_buttons",
    "skip_backward_option",
    "skip_forward_option",
    "turn_1m",
    "turn_2m",
    "turn_30s",
    "turn_3m",
    "turn_5m",
    "turn_inf",
    "turns_sequential",
    "turns_simultaneous",
    "unlock",
    "unmute",
    "view_all_functions",
    "view_chat",
    "view_names",
    "view_recent_functions",
    "view_single_function",
    "x",
)

_ROOT_SHARE_256X110 = (
    "share_screenshot",
    "share_summary",
    "share_video",
)

_FACES_512 = (
    "faces/alien_eyes",
    "faces/anime_eyes",
    "faces/asian",
    "faces/aviator_glare",
    "faces/baby_eyes",
    "faces/baggy_eyes",
    "faces/blue_eyes",
    "faces/bot_0",
    "faces/cat_eyes",
    "faces/cute_eyes",
    "faces/eye_patch",
    "faces/green_eyes",
    "faces/mustache",
    "faces/nerd_glasses",
    "faces/purple_eyes",
    "faces/reference",
    "faces/regular_eyes",
)

_HATS_512 = (
    "hats/anime_hair",
    "hats/antenna_0",
    "hats/asian_hat",
    "hats/baseball_cap",
    "hats/blonde_boy",
    "hats/blonde_girl",
    "hats/brown_boy",
    "hats/brunette_girl",
    "hats/cat_ears",
    "hats/chef_hat",
    "hats/cowboy",
    "hats/crown",
    "hats/hair_band",
    "hats/hood",
    "hats/horned_helmet",
    "hats/mad_hair",
    "hats/mohawk",
    "hats/mohawk_red",
    "hats/no_hat",
    "hats/ponytail",
    "hats/powdered_wig",
    "hats/roman_helmet",
    "hats/soldier_helmet",
    "hats/straw_hat",
    "hats/top_hat",
    "hats/tricone",
    "hats/unicorn",
    "hats/witch_hat",
)

_SKINS_512 = (
    "skins/arrow",
    "skins/blue",
    "skins/bot_0",
    "skins/bot_1",
    "skins/bot_2",
    "skins/bot_3",
    "skins/bot_4",
    "skins/bot_5",
    "skins/brown",
    "skins/calico",
    "skins/cyan",
    "skins/face_paint_1",
    "skins/face_paint_2",
    "skins/gray",
    "skins/green",
    "skins/light_green",
    "skins/pink",
    "skins/purple",
    "skins/red",
    "skins/reference",
    "skins/target",
    "skins/true_purple",
    "skins/wargod",
    "skins/white_skin",
    "skins/yellow",
)

_RANKS_128 = tuple(f"ranks/rank_{i}" for i in range(22))

_OPTIONAL_TEXTURES = frozenset(("faces/reference", "skins/reference"))
_TRANSPARENT_TEXTURES = frozenset(("faces/no_face", "hats/no_hat", "faces/reference", "skins/reference"))


def _build_texture_slots():
    raw = {}
    for name in _ROOT_UI_128:
        raw[name] = (128, 128, "ui")
    raw["empty_set"] = (512, 512, "ui")
    for name in _ROOT_SHARE_256X110:
        raw[name] = (256, 110, "ui")
    raw["faces/no_face"] = (128, 128, "faces")
    for name in _FACES_512:
        raw[name] = (512, 512, "faces")
    for name in _HATS_512:
        raw[name] = (512, 512, "hats")
    for name in _SKINS_512:
        raw[name] = (512, 512, "skins")
    for name in _RANKS_128:
        raw[name] = (128, 128, "ranks")
    slots = {}
    for name in sorted(raw):
        w, h, cat = raw[name]
        slots[name] = {
            "width": w,
            "height": h,
            "category": cat,
            "required": name not in _OPTIONAL_TEXTURES,
            "transparent": name in _TRANSPARENT_TEXTURES,
            "staged": f"{name}.ctex",
            "source_ref": f"res://{name}.svg",
        }
    return slots


TEXTURE_SLOTS = _build_texture_slots()
assert len(TEXTURE_SLOTS) == 142

FONT_SLOTS = {
    "ComicRelief-Bold": {
        "required": True,
        "staged": "ComicRelief-Bold.fontdata",
        "source_ref": "res://ComicRelief-Bold.ttf",
        "role": "Primary UI / buttons / labels bold font",
    },
    "EraserRegular": {
        "required": True,
        "staged": "EraserRegular.fontdata",
        "source_ref": "res://EraserRegular.ttf",
        "role": "Title / chalkboard display font",
    },
    "button_font": {
        "required": False,
        "staged": "button_font.res",
        "source_ref": "res://button_font.tres",
        "role": "Optional override for button_font.res (defaults to ComicRelief-Bold)",
    },
    "ComicRelief": {
        "required": False,
        "staged": "ComicRelief.fontdata",
        "source_ref": "res://ComicRelief.ttf",
        "role": "Optional original auxiliary font",
    },
    "CrayonLibre": {
        "required": False,
        "staged": "CrayonLibre.fontdata",
        "source_ref": "res://CrayonLibre.ttf",
        "role": "Optional original auxiliary font",
    },
    "EraserDust": {
        "required": False,
        "staged": "EraserDust.fontdata",
        "source_ref": "res://EraserDust.ttf",
        "role": "Optional original auxiliary font",
    },
}

AUDIO_SLOTS = {
    "explosion": {"required": True, "staged": "explosion.mp3", "kind": "sfx", "role": "Explosion impact SFX (-15 dB)"},
    "squash": {"required": True, "staged": "squash.mp3", "kind": "sfx", "role": "Soldier death SFX (-15 dB)"},
    "spark": {"required": True, "staged": "spark.mp3", "kind": "sfx", "role": "Spark / ash SFX (-15 dB)"},
    "pop": {"required": True, "staged": "pop.mp3", "kind": "sfx", "role": "Soldier spawn SFX (0 dB)"},
    "unpop": {"required": True, "staged": "unpop.mp3", "kind": "sfx", "role": "Entity removed SFX (-5 dB)"},
    "humm": {"required": True, "staged": "humm.wav", "kind": "humm", "role": "Continuous flight hum (16-bit mono 16 kHz PCM WAV)"},
    "tear": {"required": False, "staged": "tear.mp3", "kind": "sfx", "role": "Optional original orphan audio"},
    "humm_2": {"required": False, "staged": "humm_2.wav", "kind": "wav", "role": "Optional original orphan audio"},
    "humm_b": {"required": False, "staged": "humm_b.wav", "kind": "wav", "role": "Optional original orphan audio"},
    "shepard_2": {"required": False, "staged": "shepard_2.wav", "kind": "wav", "role": "Optional original orphan audio"},
}

REQUIRED_TEXTURE_SLOTS = frozenset(k for k, v in TEXTURE_SLOTS.items() if v["required"])
REQUIRED_FONT_SLOTS = frozenset(k for k, v in FONT_SLOTS.items() if v["required"])
REQUIRED_AUDIO_SLOTS = frozenset(k for k, v in AUDIO_SLOTS.items() if v["required"])


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def default_custom_project_settings():
    """Minimal runtime metadata matching client expectations."""
    return {
        "application/boot_splash/bg_color": [0.054902, 0.145098, 0.109804, 1.0],
        "application/boot_splash/show_image": False,
        "application/config/name": "Graphwar",
        "application/config/version": "2.0.60",
        "application/run/main_scene": "res://main.tscn",
        "display/window/size/viewport_height": 900,
        "display/window/size/viewport_width": 1600,
        "rendering/anti_aliasing/quality/msaa_2d": 2,
        "rendering/environment/defaults/default_clear_color": [0.054902, 0.145098, 0.109804, 1.0],
        "rendering/textures/canvas_textures/default_texture_filter": 2,
    }


# ------------------------------------------------------------------ Pack Inspection & Reader

@dataclass
class AssetPack:
    source: str
    meta: dict = field(default_factory=dict)
    textures: dict = field(default_factory=dict)  # stem -> (ext, relpath, bytes)
    fonts: dict = field(default_factory=dict)     # stem -> (ext, relpath, bytes)
    sounds: dict = field(default_factory=dict)    # stem -> (ext, relpath, bytes)
    unknown: list = field(default_factory=list)


def _ignore_member(parts):
    if not parts:
        return True
    if parts[0] == "__MACOSX":
        return True
    if any(p in (".", "..") for p in parts):
        return False
    return any(p.startswith(".") or p in ("Thumbs.db", "desktop.ini") for p in parts)


def _strip_single_zip_root(entries):
    """If every non-ignored ZIP member lives under one wrapper folder, strip it."""
    top_dirs = set()
    has_root_file = False
    for name in entries:
        parts = PurePosixPath(name).parts
        if len(parts) == 1:
            has_root_file = True
            break
        top_dirs.add(parts[0])
    if not has_root_file and len(top_dirs) == 1:
        prefix = next(iter(top_dirs)) + "/"
        if next(iter(top_dirs)) not in ("textures", "fonts", "sounds"):
            return {k[len(prefix):]: v for k, v in entries.items()}
    return entries


def is_asset_pack_source(path):
    """Return True if path is a directory or a ZIP containing a GW2 Asset Pack v1."""
    p = Path(path)
    if p.is_dir():
        return True
    if not p.is_file() or p.suffix.lower() != ".zip":
        return False
    try:
        with zipfile.ZipFile(p) as zf:
            raw_names = [i.filename.replace("\\", "/") for i in zf.infolist() if not i.is_dir()]
    except (zipfile.BadZipFile, OSError):
        return False
    for name in raw_names:
        if PurePosixPath(name).name.lower() in ("graphwar.exe", "graphwar.pck"):
            return False
    kept = {}
    for name in raw_names:
        parts = PurePosixPath(name).parts
        if not _ignore_member(parts):
            kept[name] = True
    kept = _strip_single_zip_root(kept)
    for rel in kept:
        if rel == PACK_MANIFEST_NAME or rel.startswith(("textures/", "fonts/", "sounds/")):
            return True
    return False


def _raw_slot(rel):
    kind, _, sub = rel.partition("/")
    stem, ext = _split_stem_ext(sub)
    if ((kind == "textures" and stem in TEXTURE_SLOTS and ext in TEXTURE_EXTS)
            or (kind == "fonts" and stem in FONT_SLOTS and ext in FONT_EXTS)
            or (kind == "sounds" and stem in AUDIO_SLOTS and ext in AUDIO_EXTS)):
        return kind, stem, ext
    return None


def _load_raw_pack_files(path):
    p = Path(path)
    if not p.exists():
        raise PackError(f"资源包路径不存在：{p}")
    seen = set()
    total_bytes = 0

    def check_member(rel, size):
        nonlocal total_bytes
        safe_name(rel)
        if rel.casefold() in seen:
            raise PackError(f"资源包存在重复路径：{rel}")
        seen.add(rel.casefold())
        if size > MAX_FILE_BYTES:
            raise PackError(f"资源包条目过大（>64 MB）：{rel}")
        total_bytes += size
        if total_bytes > MAX_PACK_BYTES:
            raise PackError("资源包总大小超过 512 MB 上限")

    # Unknown files count as warnings, but their contents are never needed.
    def wanted(rel):
        return rel == PACK_MANIFEST_NAME or _raw_slot(rel) is not None

    raw = {}
    if p.is_dir():
        base = p.resolve()
        for root_dir, dirnames, filenames in os.walk(base):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and d != "__MACOSX")
            for name in dirnames:
                folder = Path(root_dir) / name
                if folder.is_symlink() or folder.resolve() != folder:
                    raise PackError(f"资源包包含目录链接：{folder.relative_to(base)}")
            for fname in sorted(filenames):
                full = Path(root_dir) / fname
                rel = full.relative_to(base).as_posix()
                parts = PurePosixPath(rel).parts
                if _ignore_member(parts):
                    continue
                if full.is_symlink() or not full.is_file() or not full.resolve().is_relative_to(base):
                    raise PackError(f"资源包包含链接或非常规文件：{rel}")
                check_member(rel, full.stat().st_size)
                raw[rel] = full.read_bytes() if wanted(rel) else None
        return raw
    if p.suffix.lower() != ".zip":
        raise PackError(f"资源包必须是目录或 .zip 归档：{p}")
    try:
        with zipfile.ZipFile(p) as zf:
            members = {}
            for info in zf.infolist():
                if info.is_dir():
                    continue
                if info.flag_bits & 1:
                    raise PackError(f"不支持加密的资源包 ZIP：{p}")
                rel = info.filename.replace("\\", "/")
                parts = PurePosixPath(rel).parts
                if _ignore_member(parts):
                    continue
                if stat.S_ISLNK(info.external_attr >> 16):
                    raise PackError(f"资源包 ZIP 包含符号链接：{rel}")
                check_member(rel, info.file_size)
                members[rel] = info
            return {rel: zf.read(info) if wanted(rel) else None
                    for rel, info in _strip_single_zip_root(members).items()}
    except (zipfile.BadZipFile, NotImplementedError, zlib.error) as err:
        raise PackError(f"无法读取资源包 ZIP：{err}") from err


def _split_stem_ext(rel):
    p = PurePosixPath(rel)
    ext = p.suffix.lower()
    stem = rel[:-len(ext)] if ext else rel
    return stem, ext


def read_pack(path):
    """Read a GW2 Asset Pack v1 folder or ZIP into an AssetPack structure."""
    raw = _load_raw_pack_files(path)
    pack = AssetPack(source=str(path))
    if PACK_MANIFEST_NAME in raw:
        try:
            meta = json.loads(raw[PACK_MANIFEST_NAME].decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as err:
            raise PackError(f"pack.json 解析失败：{err}") from err
        if not isinstance(meta, dict):
            raise PackError("pack.json 根节点必须是 JSON 对象")
        fmt = meta.get("format")
        if fmt is not None and fmt != PACK_FORMAT:
            raise PackError(f"不支持的资源包格式 {fmt!r}（需要 {PACK_FORMAT!r}）")
        pack.meta = meta

    for rel, blob in sorted(raw.items()):
        if rel in (PACK_MANIFEST_NAME, "README.txt", "README.md", "LICENSE", "LICENSE.txt"):
            continue
        slot = _raw_slot(rel)
        if slot is None:
            pack.unknown.append(rel)
            continue
        kind, stem, ext = slot
        group = getattr(pack, kind)
        if stem in group:
            raise PackError(f"同一槽位存在多个文件：{group[stem][1]} 与 {rel}")
        group[stem] = (ext, rel, blob)
    return pack


# ------------------------------------------------------------------ Magic & Format Validators

def _validate_texture_blob(ext, blob, rel):
    if not blob:
        raise PackError(f"贴图文件为空：{rel}")
    if ext == ".png":
        if not blob.startswith(b"\x89PNG\r\n\x1a\n"):
            raise PackError(f"PNG 文件头无效：{rel}")
    elif ext == ".webp":
        if len(blob) < 12 or blob[:4] != b"RIFF" or blob[8:12] != b"WEBP":
            raise PackError(f"WebP 文件头无效：{rel}")
    elif ext == ".svg":
        head = blob[:4096].decode("utf-8", errors="ignore").lower()
        if "<svg" not in head:
            raise PackError(f"SVG 文件缺少 <svg> 根元素：{rel}")
    else:
        raise PackError(f"不支持的贴图扩展名 {ext}：{rel}")


def _validate_font_blob(ext, blob, rel):
    if ext not in FONT_EXTS:
        raise PackError(f"字体文件须为 TTF 或 OTF：{rel}")
    if len(blob) < 12:
        raise PackError(f"字体文件过小：{rel}")
    magic = blob[:4]
    if magic not in (b"\x00\x01\x00\x00", b"OTTO", b"true", b"ttcf"):
        raise PackError(f"字体文件不是有效的 TTF/OTF（magic={magic!r}）：{rel}")


def _validate_audio_blob(ext, blob, rel):
    if len(blob) < 16:
        raise PackError(f"音频文件过小：{rel}")
    if ext == ".mp3":
        if not (blob.startswith(b"ID3") or (blob[0] == 0xFF and (blob[1] & 0xE0) == 0xE0)):
            raise PackError(f"MP3 文件头无效：{rel}")
    elif ext == ".wav":
        if blob[:4] != b"RIFF" or blob[8:12] != b"WAVE":
            raise PackError(f"WAV 文件不是 RIFF/WAVE：{rel}")
    elif ext == ".ogg":
        if blob[:4] != b"OggS":
            raise PackError(f"OGG 文件头无效：{rel}")
    else:
        raise PackError(f"不支持的音频扩展名 {ext}：{rel}")


def parse_wav_chunks(blob, *, for_hound=False):
    """Parse RIFF/WAVE chunks -> (fmt_tag, channels, sample_rate, bits_per_sample, data_bytes)."""
    if len(blob) < 44 or blob[:4] != b"RIFF" or blob[8:12] != b"WAVE":
        raise PackError("不是有效的 RIFF/WAVE 文件")
    pos = 12
    fmt = None
    pcm = None
    while pos + 8 <= len(blob):
        cid = blob[pos:pos + 4]
        csz, = struct.unpack_from("<I", blob, pos + 4)
        pos += 8
        if pos + csz > len(blob):
            raise PackError(f"WAV 块 {cid!r} 长度越界")
        chunk = blob[pos:pos + csz]
        pos += csz + (csz & 1)
        if cid == b"fmt ":
            if csz < 16 or (for_hound and csz not in (16, 18, 40)):
                raise PackError("WAV fmt 块长度无效")
            fmt = struct.unpack_from("<HHIIHH", chunk, 0)
        elif cid == b"data":
            pcm = chunk
            break  # The player reads only the first data chunk.
        elif for_hound and (csz & 1 or (cid == b"fact" and csz != 4)):
            raise PackError("WAV 附加块需要重新封装")
    if fmt is None or pcm is None:
        raise PackError("WAV 缺少 fmt 或 data 块")
    fmt_tag, channels, sample_rate, byte_rate, block_align, bits = fmt
    if fmt_tag == 1 and (not channels or not sample_rate or not bits
                         or block_align != channels * ((bits + 7) // 8)
                         or byte_rate != sample_rate * block_align
                         or not pcm or len(pcm) % block_align):
        raise PackError("WAV PCM 块对齐、字节率或数据长度无效")
    return fmt_tag, channels, sample_rate, bits, pcm


def validate_humm_wav(blob):
    """Verify strict Graphwar II `humm.wav` requirement: 16-bit signed mono 16 kHz PCM."""
    fmt_tag, channels, sample_rate, bits, pcm = parse_wav_chunks(blob, for_hound=True)
    if fmt_tag != 1 or channels != 1 or sample_rate != 16000 or bits != 16:
        raise PackError(
            f"sounds/humm.wav 必须是 16-bit 单声道 16000 Hz PCM WAV"
            f"（实测 format={fmt_tag}, ch={channels}, rate={sample_rate}, bits={bits}）"
        )


def _pcm16_wav(pcm, sample_rate=16000):
    hdr = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVE"
    hdr += b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, sample_rate, sample_rate * 2, 2, 16)
    hdr += b"data" + struct.pack("<I", len(pcm))
    return hdr + pcm


def _resampled_length(n_frames, sample_rate):
    out_len = max(1, round(n_frames * 16000 / sample_rate))
    if 44 + out_len * 2 > MAX_FILE_BYTES:
        raise PackError("重采样后的 humm.wav 将超过 64 MB 上限")
    return out_len


def _pcm_to_mono_16k(channels, sample_rate, bits, pcm):
    """Pure-Python downmix + linear resample for 8/16/24/32-bit PCM WAV -> 16-bit mono 16 kHz."""
    if channels <= 0 or sample_rate <= 0:
        raise PackError(f"无效的 WAV 参数：channels={channels}, rate={sample_rate}")
    bytes_per_sample = bits // 8
    frame_size = bytes_per_sample * channels
    if bits not in (8, 16, 24, 32) or frame_size == 0 or len(pcm) < frame_size:
        raise PackError(f"不支持的 PCM 位深 {bits}-bit 或空音频")
    n_frames = len(pcm) // frame_size
    out_len = _resampled_length(n_frames, sample_rate)

    @lru_cache(maxsize=2)
    def mono(i):
        base = i * frame_size
        acc = 0.0
        for ch in range(channels):
            off = base + ch * bytes_per_sample
            if bits == 8:
                s = (pcm[off] - 128) / 128.0
            elif bits == 16:
                s = struct.unpack_from("<h", pcm, off)[0] / 32768.0
            elif bits == 24:
                b0, b1, b2 = pcm[off], pcm[off + 1], pcm[off + 2]
                v = b0 | (b1 << 8) | (b2 << 16)
                if v & 0x800000:
                    v -= 0x1000000
                s = v / 8388608.0
            else:
                s = struct.unpack_from("<i", pcm, off)[0] / 2147483648.0
            acc += s
        return acc / channels

    ratio = sample_rate / 16000
    out = bytearray(out_len * 2)
    for idx in range(out_len):
        pos = idx * ratio
        i = min(int(pos), n_frames - 1)
        v = mono(i)
        if i < n_frames - 1:
            frac = pos - i
            v = v * (1.0 - frac) + mono(i + 1) * frac
        struct.pack_into("<h", out, idx * 2, max(-32768, min(32767, round(v * 32767.0))))
    return _pcm16_wav(out)


def _run_ffmpeg_convert(blob, src_ext, out_ext, extra_args):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    with TemporaryDirectory(prefix="gw2-audio-") as td:
        inp = Path(td) / f"in{src_ext}"
        out = Path(td) / f"out{out_ext}"
        inp.write_bytes(blob)
        cmd = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-f", src_ext[1:],
               "-i", str(inp), "-vn", *extra_args, "-fs", str(MAX_FILE_BYTES + 1), str(out)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        except subprocess.TimeoutExpired as err:
            raise PackError("ffmpeg 转码超时") from err
        if proc.returncode != 0 or not out.is_file():
            raise PackError(f"ffmpeg 转码失败（{src_ext} -> {out_ext}）：{proc.stderr.strip()}")
        if out.stat().st_size > MAX_FILE_BYTES:
            raise PackError("ffmpeg 转码后文件超过 64 MB 上限")
        return out.read_bytes()


def normalize_humm_wav(blob, ext, rel="sounds/humm"):
    """Ensure `humm.wav` is 16-bit mono 16 kHz PCM WAV (stdlib PCM resampler + ffmpeg fallback)."""
    _validate_audio_blob(ext, blob, rel)
    if ext == ".wav":
        try:
            validate_humm_wav(blob)
            return blob
        except PackError:
            pass
        fmt_tag, channels, sample_rate, bits, pcm = parse_wav_chunks(blob)
        if (fmt_tag, channels, sample_rate, bits) == (1, 1, 16000, 16):
            return _pcm16_wav(pcm)
        if fmt_tag == 1 and bits in (8, 16, 24, 32):
            converted = _pcm_to_mono_16k(channels, sample_rate, bits, pcm)
            validate_humm_wav(converted)
            return converted
    converted = _run_ffmpeg_convert(blob, ext, ".wav", ["-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le"])
    if converted is None:
        raise PackError(
            f"{rel} 需要 16-bit 单声道 16000 Hz PCM WAV；若输入为 {ext} 或压缩 WAV，请安装 ffmpeg 或预先转码"
        )
    validate_humm_wav(converted)
    return converted


def prepare_sfx_mp3(blob, ext, rel):
    """Return valid MP3 bytes (pass through .mp3; transcode .wav/.ogg via ffmpeg if available)."""
    _validate_audio_blob(ext, blob, rel)
    if ext == ".mp3":
        return blob
    converted = _run_ffmpeg_convert(blob, ext, ".mp3", ["-codec:a", "libmp3lame", "-q:a", "4"])
    if converted is None:
        raise PackError(f"{rel} 为 {ext} 格式，转换为游戏所需 .mp3 需要本机安装 ffmpeg（或直接提供 .mp3）")
    _validate_audio_blob(".mp3", converted, rel)
    return converted


def prepare_optional_wav(blob, ext, rel):
    """Return valid WAV bytes for optional WAV slots."""
    _validate_audio_blob(ext, blob, rel)
    if ext == ".wav":
        parse_wav_chunks(blob)
        return blob
    converted = _run_ffmpeg_convert(blob, ext, ".wav", ["-c:a", "pcm_s16le"])
    if converted is None:
        raise PackError(f"{rel} 为 {ext} 格式，转换为 .wav 需要本机安装 ffmpeg（或直接提供 .wav）")
    parse_wav_chunks(converted)
    return converted


def validate_pack(path, partial=False):
    """Validate a GW2 Asset Pack v1 directory or ZIP. Returns a report dict."""
    pack = read_pack(path)
    errors = []
    warnings = []

    for stem, (ext, rel, blob) in pack.textures.items():
        try:
            _validate_texture_blob(ext, blob, rel)
        except PackError as err:
            errors.append(str(err))
    for stem, (ext, rel, blob) in pack.fonts.items():
        try:
            _validate_font_blob(ext, blob, rel)
        except PackError as err:
            errors.append(str(err))
    for stem, (ext, rel, blob) in pack.sounds.items():
        try:
            _validate_audio_blob(ext, blob, rel)
            if stem == "humm" and ext == ".wav":
                fmt_tag, ch, rate, bits, pcm = parse_wav_chunks(blob)
                if fmt_tag == 1 and bits in (8, 16, 24, 32):
                    _resampled_length(len(pcm) // (ch * (bits // 8)), rate)
                if (fmt_tag, ch, rate, bits) != (1, 1, 16000, 16):
                    warnings.append(
                        f"{rel} 当前为 {bits}-bit {ch}ch {rate} Hz（构建时将自动重采样为 16-bit mono 16 kHz PCM）"
                    )
            elif AUDIO_SLOTS[stem]["kind"] == "sfx" and ext != ".mp3":
                warnings.append(f"{rel} 为 {ext}，构建时需要 ffmpeg 自动转码为 .mp3")
        except PackError as err:
            errors.append(str(err))

    missing_textures = sorted(REQUIRED_TEXTURE_SLOTS - pack.textures.keys())
    missing_fonts = sorted(REQUIRED_FONT_SLOTS - pack.fonts.keys())
    missing_sounds = sorted(REQUIRED_AUDIO_SLOTS - pack.sounds.keys())
    if not partial:
        if missing_textures:
            errors.append(f"缺少 {len(missing_textures)} 个必需贴图槽位（示例：{', '.join(missing_textures[:5])}）")
        if missing_fonts:
            errors.append(f"缺少必需字体槽位：{', '.join(missing_fonts)}")
        if missing_sounds:
            errors.append(f"缺少必需音频槽位：{', '.join(missing_sounds)}")

    if pack.unknown:
        warnings.append(f"存在 {len(pack.unknown)} 个未识别/非槽位文件（示例：{', '.join(pack.unknown[:5])}）")

    return {
        "ok": len(errors) == 0,
        "pack": pack,
        "errors": errors,
        "warnings": warnings,
        "missing": {
            "textures": missing_textures,
            "fonts": missing_fonts,
            "sounds": missing_sounds,
        },
        "counts": {
            "textures": len(pack.textures),
            "fonts": len(pack.fonts),
            "sounds": len(pack.sounds),
            "unknown": len(pack.unknown),
        },
    }


# ------------------------------------------------------------------ Original Container Codecs

def decode_ctex_to_image(blob, label="texture"):
    """Extract embedded WebP or PNG payload from a Godot 4 GST2 `.ctex` file."""
    if len(blob) < 60 or blob[:4] != b"GST2":
        raise PackError(f"{label} 不是 Godot 4 GST2 .ctex 文件")
    _ver, width, height, _flags = struct.unpack_from("<4I", blob, 4)
    # Godot 4 GST2 header for single-mipmap WebP/PNG is 56 bytes (magic..data_format..mipmap_size).
    if blob[56:60] == b"RIFF" and blob[64:68] == b"WEBP":
        riff_len, = struct.unpack_from("<I", blob, 60)
        payload = blob[56:56 + 8 + riff_len]
        if len(payload) != 8 + riff_len:
            raise PackError(f"{label} 的 WebP 载荷长度不匹配")
        return ".webp", payload, width, height
    if blob[56:64] == b"\x89PNG\r\n\x1a\n":
        return ".png", blob[56:], width, height
    raise PackError(f"{label} 的 .ctex 不含标准 WebP/PNG 载荷（暂不支持裸像素格式）")


def _decompress_zstd_block(chunk):
    try:
        from compression import zstd as stdlib_zstd  # Python 3.14+
        return stdlib_zstd.decompress(chunk)
    except ImportError:
        pass
    try:
        import zstandard  # optional third-party
        return zstandard.ZstdDecompressor().decompress(chunk)
    except ImportError:
        pass
    zstd_cli = shutil.which("zstd")
    if zstd_cli:
        proc = subprocess.run([zstd_cli, "-d", "-c"], input=chunk, capture_output=True)
        if proc.returncode != 0:
            raise PackError(f"zstd 解压失败：{proc.stderr.decode('utf-8', 'replace').strip()}")
        return proc.stdout
    raise PackError("解压原版 RSCC .fontdata 需要 Python 3.14+、zstandard 模块或系统 zstd 命令")


def decompress_rscc(blob, label="resource"):
    """Decompress a Godot 4 `RSCC` resource into (rsrc_body_bytes, header_prefix_len).

    For uncompressed `RSRC`, offsets are relative to byte 0 (prefix 4 = 'RSRC').
    For compressed `RSCC`, Godot compresses the stream starting after the 4-byte magic,
    so internal resource offsets are relative to byte 0 of the decompressed payload
    (prefix 0), and the payload ends with the trailing 4-byte `RSRC` sentinel.
    """
    if blob[:4] == b"RSRC":
        return blob, 4
    if len(blob) < 16 or blob[:4] != b"RSCC":
        raise PackError(f"{label} 不是 RSRC/RSCC 二进制资源")
    mode, block_size, total = struct.unpack_from("<3I", blob, 4)
    if block_size == 0 or total == 0:
        raise PackError(f"{label} 的 RSCC 头无效")
    nblocks = (total + block_size - 1) // block_size
    if 16 + 4 * nblocks > len(blob):
        raise PackError(f"{label} 的 RSCC 块表截断")
    sizes = struct.unpack_from(f"<{nblocks}I", blob, 16)
    off = 16 + 4 * nblocks
    out = bytearray()
    for sz in sizes:
        chunk = blob[off:off + sz]
        off += sz
        if len(chunk) != sz:
            raise PackError(f"{label} 的 RSCC 数据块截断")
        if mode == 2:  # COMPRESSION_ZSTD
            out.extend(_decompress_zstd_block(chunk))
        elif mode == 1:  # COMPRESSION_DEFLATE
            out.extend(zlib.decompress(chunk))
        elif mode == 3:  # COMPRESSION_GZIP
            out.extend(zlib.decompress(chunk, 16 + zlib.MAX_WBITS))
        else:
            raise PackError(f"{label} 使用了不支持的 RSCC 压缩模式 {mode}")
    if len(out) != total or out[-4:] != b"RSRC":
        raise PackError(f"{label} 解压后不是有效的 RSRC（got {len(out)}/{total} B）")
    return bytes(out), 0


def decode_fontdata_to_ttf(blob, label="fontdata"):
    """Extract original embedded TTF/OTF bytes from a Godot 4 `.fontdata` resource."""
    body, start_pos = decompress_rscc(blob, label)
    sys.path.insert(0, str(ROOT / "client/src/audio"))
    import extract_audio

    b = extract_audio.Blob(body)
    b.p = start_pos
    if b.u32("big_endian"):
        raise PackError(f"{label} 为大端资源，不支持")
    real64 = bool(b.u32("use_real64"))
    b.u32("ver_major")
    b.u32("ver_minor")
    b.u32("ver_format")
    header_type = b.ustring("type")
    if header_type != "FontFile":
        raise PackError(f"{label} 期望 FontFile，实际 {header_type}")
    b.u64("importmd_ofs")
    flags = b.u32("flags")
    if flags & 2:
        b.u64("uid")
    if flags & 8:
        b.ustring("script_class")
    for _ in range(11):
        b.u32("reserved")
    strings = [b.ustring("strtab") for _ in range(b.u32("string_count"))]
    for _ in range(b.u32("ext_count")):
        b.ustring("ext.type")
        b.ustring("ext.path")
        b.u64("ext.uid")
    internal = [(b.ustring("int.path"), b.u64("int.offset")) for _ in range(b.u32("int_count"))]
    if not internal:
        raise PackError(f"{label} 没有内部资源")

    font_bytes = None
    end_pos = 0
    for _ipath, offset in internal:
        b.p = offset
        b.ustring("res.type")
        prop_count = b.u32("res.prop_count")
        for _ in range(prop_count):
            name_id = b.u32("prop.name_id")
            if name_id & 0x80000000:
                name = b.take(name_id & 0x7FFFFFFF, "prop.name").rstrip(b"\x00").decode("utf-8", "replace")
            else:
                name = strings[name_id]
            pos = b.p
            tag = b.u32("variant.tag")
            if tag == 18:  # VARIANT_TRANSFORM2D (6 floats / 6 doubles)
                b.take(48 if real64 else 24, "transform2d")
                val = None
            else:
                b.p = pos
                _, val = extract_audio.read_variant(b, real64)
            if name == "data" and isinstance(val, (bytes, bytearray)) and font_bytes is None:
                font_bytes = bytes(val)
        end_pos = b.p

    if body[end_pos:end_pos + 4] != b"RSRC" or end_pos + 4 != len(body):
        raise PackError(f"{label} 的 RSRC 尾部校验失败（end={end_pos}/{len(body)}）")
    if not font_bytes or len(font_bytes) < 12:
        raise PackError(f"{label} 缺少嵌入的字体 data 属性")
    magic = font_bytes[:4]
    if magic not in (b"\x00\x01\x00\x00", b"OTTO", b"true", b"ttcf"):
        raise PackError(f"{label} 提取出的字体头无效：{magic!r}")
    ext = ".otf" if magic == b"OTTO" else ".ttf"
    return ext, font_bytes


# ------------------------------------------------------------------ Procedural Placeholders

_SKIN_COLORS = {
    "skins/red": "#d94a4a",
    "skins/blue": "#4378d9",
    "skins/yellow": "#e5c33c",
    "skins/green": "#44a65a",
    "skins/light_green": "#88d167",
    "skins/pink": "#e67ab8",
    "skins/purple": "#8d5ad9",
    "skins/true_purple": "#6d32b8",
    "skins/cyan": "#3ec4cf",
    "skins/brown": "#8f5c38",
    "skins/gray": "#879199",
    "skins/white_skin": "#e8ecef",
    "skins/calico": "#d9924c",
    "skins/wargod": "#b83232",
    "skins/target": "#d93b3b",
    "skins/arrow": "#3cc7a0",
    "skins/face_paint_1": "#4ea17c",
    "skins/face_paint_2": "#6b82d6",
}


def _short_label(slot):
    leaf = slot.split("/")[-1]
    if len(leaf) <= 10:
        return leaf
    parts = leaf.split("_")
    if len(parts) >= 2:
        return (parts[0][:5] + " " + parts[1][:5]).strip()
    return leaf[:10]


def make_placeholder_svg(slot):
    """Generate an SVG placeholder at the reference dimensions."""
    info = TEXTURE_SLOTS[slot]
    w, h = info["width"], info["height"]
    if info["transparent"]:
        return f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}"/>\n'.encode("utf-8")

    cat = info["category"]
    label = _short_label(slot)
    if cat == "skins":
        fill = _SKIN_COLORS.get(slot, "#5b89a6")
        if slot == "skins/target":
            body = (
                '<circle cx="256" cy="256" r="220" fill="#f5f5f5" stroke="#222" stroke-width="14"/>'
                '<circle cx="256" cy="256" r="150" fill="#d93b3b"/>'
                '<circle cx="256" cy="256" r="80" fill="#f5f5f5"/>'
                '<circle cx="256" cy="256" r="32" fill="#d93b3b"/>'
            )
        elif slot == "skins/arrow":
            body = '<polygon points="64,256 384,96 384,416" fill="#3cc7a0" stroke="#18382e" stroke-width="14"/>'
        else:
            body = (
                f'<circle cx="256" cy="256" r="210" fill="{fill}" stroke="#1c2429" stroke-width="18"/>'
                f'<text x="256" y="420" text-anchor="middle" font-family="sans-serif" font-size="44" '
                f'font-weight="bold" fill="#101417" opacity="0.85">{label}</text>'
            )
    elif cat == "faces":
        body = (
            '<circle cx="192" cy="240" r="28" fill="#1b2226"/>'
            '<circle cx="320" cy="240" r="28" fill="#1b2226"/>'
            '<path d="M 192 325 Q 256 365 320 325" fill="none" stroke="#1b2226" stroke-width="16" stroke-linecap="round"/>'
            f'<text x="256" y="455" text-anchor="middle" font-family="sans-serif" font-size="36" '
            f'fill="#1b2226" opacity="0.7">{label}</text>'
        )
    elif cat == "hats":
        body = (
            '<path d="M 136 165 L 176 70 L 256 120 L 336 70 L 376 165 Z" '
            'fill="#e0a93b" stroke="#241b09" stroke-width="12" stroke-linejoin="round"/>'
            f'<text x="256" y="152" text-anchor="middle" font-family="sans-serif" font-size="30" '
            f'font-weight="bold" fill="#241b09">{label}</text>'
        )
    elif cat == "ranks":
        num = slot.rsplit("_", 1)[-1]
        body = (
            '<polygon points="64,10 112,34 102,94 64,118 26,94 16,34" '
            'fill="#3a6b8c" stroke="#d9e8f2" stroke-width="6"/>'
            f'<text x="64" y="76" text-anchor="middle" font-family="sans-serif" font-size="38" '
            f'font-weight="bold" fill="#ffffff">R{num}</text>'
        )
    else:
        fs = 26 if w >= 256 else 18
        if w == 512:
            fs = 56
        body = (
            f'<rect x="6" y="6" width="{w - 12}" height="{h - 12}" rx="18" '
            f'fill="#2d4c3e" stroke="#d8efe4" stroke-width="5"/>'
            f'<text x="{w // 2}" y="{h // 2 + fs // 3}" text-anchor="middle" font-family="sans-serif" '
            f'font-size="{fs}" font-weight="bold" fill="#eef9f4">{label}</text>'
        )
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">'
        f'{body}</svg>\n'
    ).encode("utf-8")


def make_placeholder_mp3():
    """Return a valid 4-frame (~104 ms) silent MPEG1 Layer 3 44.1 kHz 128 kbps mono MP3."""
    frame = b"\xff\xfb\x90\xc4" + b"\x00" * 413
    return frame * 4


def make_placeholder_humm_wav():
    """Return a valid 0.5 s quiet 16-bit mono 16 kHz PCM WAV."""
    rate = 16000
    n = rate // 2
    samples = [int(round(math.sin(2.0 * math.pi * 220.0 * i / rate) * 600)) for i in range(n)]
    return _pcm16_wav(struct.pack(f"<{len(samples)}h", *samples), rate)


def find_system_font(explicit=None, bold=False):
    """Locate a local TTF/OTF font for `--fill-missing` (never bundled in git)."""
    if explicit is not None:
        p = Path(explicit).expanduser()
        if not p.is_file():
            raise PackError(f"指定的备用字体不存在：{p}")
        blob = p.read_bytes()
        _validate_font_blob(p.suffix.lower() or ".ttf", blob, str(p))
        return p.suffix.lower() or ".ttf", str(p), blob

    search_roots = []
    if os.name == "nt":
        windir = os.environ.get("WINDIR", r"C:\Windows")
        search_roots.append(Path(windir) / "Fonts")
    elif sys.platform == "darwin":
        search_roots.extend((Path("/System/Library/Fonts"), Path("/Library/Fonts")))
    else:
        search_roots.extend((
            Path("/usr/share/fonts"),
            Path("/usr/local/share/fonts"),
            Path.home() / ".local/share/fonts",
        ))

    candidates = []
    for base in search_roots:
        if not base.is_dir():
            continue
        for ext in ("*.ttf", "*.otf"):
            candidates.extend(base.rglob(ext))

    preferred_bold = ("dejavusans-bold", "liberationsans-bold", "notosans-bold", "adwaitasans-bold", "arialbd", "segoeuib")
    preferred_reg = ("dejavusans.", "liberationsans-regular", "notosans-regular", "adwaitasans-regular", "arial.", "segoeui.")
    prefs = preferred_bold if bold else preferred_reg

    def rank(path):
        low = path.name.lower()
        for idx, token in enumerate(prefs):
            if token in low:
                return (0, idx, len(low), low)
        has_sans = 0 if "sans" in low else 1
        has_bold = (0 if "bold" in low else 1) if bold else (1 if "bold" in low else 0)
        has_italic = 1 if ("italic" in low or "oblique" in low) else 0
        return (1, has_italic, has_sans, has_bold, len(low), low)

    for cand in sorted(candidates, key=rank):
        try:
            blob = cand.read_bytes()
            _validate_font_blob(cand.suffix.lower(), blob, str(cand))
            return cand.suffix.lower(), str(cand), blob
        except (OSError, PackError):
            continue
    raise PackError("未找到本机系统 TTF/OTF 字体用于 --fill-missing，请传入 --fallback-font /path/to/font.ttf")


# ------------------------------------------------------------------ Export & Init Commands

def _write_pack_archive_or_dir(dest, files_map):
    dest = Path(dest)
    if dest.is_symlink() or (dest.exists() and (
            dest.suffix.lower() == ".zip" or not dest.is_dir() or any(dest.iterdir()))):
        raise PackError(f"目标已存在，请指定新的 ZIP 或空目录：{dest}")
    if dest.suffix.lower() == ".zip":
        dest.parent.mkdir(parents=True, exist_ok=True)
        stream = dest.open("xb")
        try:
            with stream, zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for rel, data in sorted(files_map.items()):
                    zf.writestr(rel, data)
        except BaseException:
            dest.unlink(missing_ok=True)
            raise
    else:
        dest.mkdir(parents=True, exist_ok=True)
        for rel, data in sorted(files_map.items()):
            target = output_file(dest, rel)
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(data)


def _slot_catalog_json(required_only=False):
    return {
        "textures": {
            k: {"width": v["width"], "height": v["height"], "required": v["required"], "category": v["category"]}
            for k, v in TEXTURE_SLOTS.items()
            if not required_only or v["required"]
        },
        "fonts": {
            k: {"required": v["required"], "role": v["role"]}
            for k, v in FONT_SLOTS.items()
            if not required_only or v["required"]
        },
        "sounds": {
            k: {"required": v["required"], "kind": v["kind"], "role": v["role"]}
            for k, v in AUDIO_SLOTS.items()
            if not required_only or v["required"]
        },
    }


def export_original_as_pack(source, dest, required_only=False):
    """Export a verified original Graphwar II 2.0.60 package into a GW2 Asset Pack v1."""
    from client_assets import verified_pack
    import extract_assets
    sys.path.insert(0, str(ROOT / "client/src/audio"))
    import extract_audio

    entries = verified_pack(source)
    files = {}
    tex_count = font_count = sound_count = 0

    for _src, staged_rel, entry in extract_assets.plan(entries):
        blob = read_entry(entry)
        if staged_rel.endswith(".ctex"):
            stem = staged_rel[:-len(".ctex")]
            if stem not in TEXTURE_SLOTS:
                continue
            if required_only and not TEXTURE_SLOTS[stem]["required"]:
                continue
            ext, img_bytes, _w, _h = decode_ctex_to_image(blob, staged_rel)
            files[f"textures/{stem}{ext}"] = img_bytes
            tex_count += 1
        elif staged_rel.endswith(".fontdata"):
            stem = staged_rel[:-len(".fontdata")]
            if stem not in FONT_SLOTS:
                continue
            if required_only and not FONT_SLOTS[stem]["required"]:
                continue
            ext, font_bytes = decode_fontdata_to_ttf(blob, staged_rel)
            files[f"fonts/{stem}{ext}"] = font_bytes
            font_count += 1

    decoded_sounds = extract_audio.decode(entries)
    for filename, (_src_entry, audio_bytes) in sorted(decoded_sounds.items()):
        stem, ext = _split_stem_ext(filename)
        if stem not in AUDIO_SLOTS:
            continue
        if required_only and not AUDIO_SLOTS[stem]["required"]:
            continue
        files[f"sounds/{stem}{ext}"] = audio_bytes
        sound_count += 1

    meta = {
        "format": PACK_FORMAT,
        "name": "Graphwar II 2.0.60 Reference Export",
        "version": "2.0.60",
        "author": "Exported locally from user-owned Graphwar II 2.0.60 package",
        "license": "Proprietary (DO NOT REDISTRIBUTE — local reference template only)",
        "required_only": bool(required_only),
        "counts": {"textures": tex_count, "fonts": font_count, "sounds": sound_count},
        "slots": _slot_catalog_json(required_only=required_only),
    }
    files[PACK_MANIFEST_NAME] = (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    _write_pack_archive_or_dir(dest, files)
    return meta


def init_starter_pack(dest, empty=False, include_optional=False, fallback_font=None):
    """Create a starter GW2 Asset Pack v1 with optional user-supplied fonts."""
    files = {}
    tex_count = font_count = sound_count = 0

    if not empty:
        for stem, info in TEXTURE_SLOTS.items():
            if not include_optional and not info["required"]:
                continue
            files[f"textures/{stem}.svg"] = make_placeholder_svg(stem)
            tex_count += 1
        for stem, info in AUDIO_SLOTS.items():
            if not include_optional and not info["required"]:
                continue
            if info["kind"] == "humm":
                files[f"sounds/{stem}.wav"] = make_placeholder_humm_wav()
            elif info["kind"] == "wav":
                files[f"sounds/{stem}.wav"] = make_placeholder_humm_wav()
            else:
                files[f"sounds/{stem}.mp3"] = make_placeholder_mp3()
            sound_count += 1
        if fallback_font is not None:
            ext, _src, blob = find_system_font(explicit=fallback_font, bold=True)
            files[f"fonts/ComicRelief-Bold{ext}"] = blob
            files[f"fonts/EraserRegular{ext}"] = blob
            font_count = 2

    meta = {
        "format": PACK_FORMAT,
        "name": "My GW2 Custom Asset Pack",
        "version": "0.1.0",
        "author": "Your Name",
        "license": "Unspecified",
        "description": "Custom replacement assets for Graphwar II (GW2 Asset Pack v1).",
        "slots": _slot_catalog_json(required_only=not include_optional),
    }
    files[PACK_MANIFEST_NAME] = (json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    files["README.txt"] = (
        "GW2 Asset Pack v1 Starter Scaffold\n"
        "==================================\n\n"
        "Check the terms of each asset, including any fonts, before sharing your pack.\n\n"
        "Directories:\n"
        "  textures/  Replace .svg templates with .svg, .png, or .webp images (keep slot names).\n"
        "  fonts/     Place ComicRelief-Bold.ttf (or .otf) and EraserRegular.ttf (or .otf).\n"
        "             Optional: button_font.ttf overrides button_font.res (defaults to ComicRelief-Bold).\n"
        "  sounds/    Replace explosion/squash/spark/pop/unpop (.mp3, or .wav/.ogg with ffmpeg)\n"
        "             and humm.wav (16-bit mono 16 kHz PCM WAV; other PCM WAVs are auto-resampled).\n\n"
        "Test commands:\n"
        "  python3 build_support/extract_assets.py --validate-pack <this-dir>\n"
        "  python3 build_support/extract_assets.py --pack <this-dir> --fill-missing\n"
        "  ./build.sh --pack <this-dir> --fill-missing\n"
    ).encode("utf-8")
    _write_pack_archive_or_dir(dest, files)
    return {"textures": tex_count, "fonts": font_count, "sounds": sound_count}


# ------------------------------------------------------------------ Godot 4.7 Native Compiler

def discover_godot(explicit=None):
    """Locate a local Godot 4.7.x binary for Route B asset compilation."""
    from client_toolchain import ENGINE, MAC_EXECUTABLE

    def version(candidate):
        return subprocess.check_output(
            [str(candidate), "--headless", "--version"],
            stderr=subprocess.STDOUT,
            timeout=20,
        ).decode("utf-8", "replace").strip()

    supplied = explicit or os.environ.get("GODOT")
    if supplied:
        raw = str(supplied)
        # Path("./godot") loses its slash. Never let the subprocess look it up again on PATH.
        cand = Path(shutil.which(raw) or raw).expanduser().resolve()
        if sys.platform == "darwin" and cand.is_dir() and cand.suffix.lower() == ".app":
            cand /= MAC_EXECUTABLE
        if not cand.is_file():
            raise PackError(f"找不到指定的 Godot 4.7 可执行文件：{cand}")
        try:
            ver = version(cand)
        except (OSError, subprocess.SubprocessError) as error:
            raise PackError(f"无法执行指定的 Godot 可执行文件 {cand}：{error}") from error
        if not ver.startswith("4.7."):
            first = ver.splitlines()[0] if ver else "未知"
            raise PackError(f"编译自定义资源包需要 Godot 4.7，但指定的 {cand} 版本为：{first}")
        return str(cand)

    candidates = []
    # Match the platform-specific directory populated by the one-click build.
    cached = ROOT / ".gw2-build/tools" / ENGINE
    if ENGINE.endswith(".exe"):
        candidates.append(cached / (ENGINE[:-4] + "_console.exe"))
    if sys.platform == "darwin":
        relative = Path("Godot.app") / MAC_EXECUTABLE
        candidates.extend((cached / relative, ROOT / ".reference/godot" / relative))
    candidates.extend((
        cached / ENGINE,
        ROOT / ".reference/godot/Godot_v4.7.2-stable_linux.x86_64",
        ROOT / ".gw2-build/tools/godot-4.7.2/Godot_v4.7.2-stable_linux.x86_64",
        ROOT / ".gw2-build/tools/godot-4.7.2/Godot_v4.7.2-stable_win64_console.exe",
        ROOT / ".gw2-build/tools/godot-4.7.2/Godot_v4.7.2-stable_win64.exe",
        ROOT / "tools/Godot_v4.7.2-stable_linux.x86_64",
    ))
    for name in ("godot4", "godot"):
        found = shutil.which(name)
        if found:
            candidates.append(Path(found).resolve())

    seen = set()
    skipped = []
    for cand in candidates:
        key = str(cand)
        if key in seen or not cand.is_file():
            continue
        seen.add(key)
        try:
            ver = version(cand)
        except (OSError, subprocess.SubprocessError):
            continue
        if ver.startswith("4.7."):
            return str(cand)
        first = ver.splitlines()[0] if ver else "未知"
        skipped.append(f"{cand} ({first})")
    detail = f"（已跳过不兼容版本：{'；'.join(skipped)}）" if skipped else ""
    raise PackError(
        f"编译自定义资源包需要 Godot 4.7 可执行文件{detail}；请传入 --godot /path/to/godot 或设置环境变量 GODOT"
    )


def _read_import_product(import_file, stage_dir):
    for line in import_file.read_text(encoding="utf-8", errors="replace").splitlines():
        key, _, val = line.strip().partition("=")
        if key == "path":
            rel = val.strip().strip('"').removeprefix("res://")
            prod = stage_dir / rel
            if prod.is_file():
                return prod.read_bytes()
    raise PackError(f"Godot 未生成预期导入产物：{import_file.name}")


def compile_with_godot(godot_bin, textures_raw, fonts_raw):
    """Compile raw textures (.svg/.png/.webp) and fonts (.ttf/.otf) via Godot 4.7 `--import`.

    textures_raw: {stem: (ext, bytes)}
    fonts_raw:    {stem: (ext, bytes)}
    Returns (compiled_ctex: {stem: bytes}, compiled_fontdata: {stem: bytes}).
    """
    if not textures_raw and not fonts_raw:
        return {}, {}

    godot = discover_godot(godot_bin)
    with TemporaryDirectory(prefix="gw2-pack-import-") as td:
        base = Path(td)
        proj = base / "proj"
        proj.mkdir()
        (proj / "project.godot").write_text(
            'config_version=5\n\n[application]\nconfig/name="GW2AssetPackCompiler"\n',
            encoding="utf-8",
        )
        tex_paths = {}
        for stem, (ext, blob) in sorted(textures_raw.items()):
            dst = output_file(proj / "tex", f"{stem}{ext}")
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(blob)
            tex_paths[stem] = dst

        font_paths = {}
        for stem, (ext, blob) in sorted(fonts_raw.items()):
            dst = output_file(proj / "fnt", f"{stem}{ext}")
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(blob)
            font_paths[stem] = dst

        env = os.environ.copy()
        for var in ("APPDATA", "LOCALAPPDATA", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
            d = base / var
            d.mkdir(exist_ok=True)
            env[var] = str(d)

        proc = subprocess.run(
            [godot, "--headless", "--path", str(proj), "--import"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            env=env,
            timeout=300,
        )
        out_text = proc.stdout.decode("utf-8", "replace")
        bad = [
            line for line in out_text.splitlines()
            if any(tok in line for tok in ("CrashHandlerException:", "Program crashed with signal"))
        ]
        if proc.returncode != 0 or bad:
            tail = "\n".join(out_text.splitlines()[-12:])
            raise PackError(f"Godot --import 编译资源包失败（rc={proc.returncode}）：\n{tail}")

        compiled_tex = {}
        for stem, src_path in tex_paths.items():
            imp = Path(str(src_path) + ".import")
            if not imp.is_file():
                raise PackError(f"Godot 未导入贴图槽位 {stem}")
            compiled_tex[stem] = _read_import_product(imp, proj)

        compiled_fonts = {}
        for stem, src_path in font_paths.items():
            imp = Path(str(src_path) + ".import")
            if not imp.is_file():
                raise PackError(f"Godot 未导入字体槽位 {stem}")
            compiled_fonts[stem] = _read_import_product(imp, proj)

    return compiled_tex, compiled_fonts


# ------------------------------------------------------------------ Unified Staging & Verification

def _build_manifest_text(files, graphics=True):
    header = "# source\tfile\tbytes\tsha256\n" if graphics else "# file\tsource\tbytes\tsha256\n"
    lines = [header]
    for filename, (source, data) in sorted(files.items()):
        if "\t" in source or source.splitlines() != [source]:
            raise PackError(f"资源来源名称包含分隔符：{source!r}")
        pair = (source, filename) if graphics else (filename, source)
        lines.append("\t".join((*pair, str(len(data)), _sha256(data))) + "\n")
    return "".join(lines)


_TEXTURES = frozenset(v["staged"] for v in TEXTURE_SLOTS.values())
_FONTS = frozenset(v["staged"] for v in FONT_SLOTS.values())
_AUDIO = frozenset(v["staged"] for v in AUDIO_SLOTS.values())


def _write_staged_files(directory, files):
    """Check every destination relative to the same root before writing or removing anything."""
    if Path(directory).is_symlink():
        raise PackError(f"资源输出目录不能是链接：{directory}")
    slots = _TEXTURES | _FONTS | {"sounds/" + name for name in _AUDIO}
    paths = {name: output_file(directory, name) for name in slots | files.keys()}
    for path in paths.values():
        if path.exists() and (not path.is_file() or path.stat().st_nlink > 1):
            raise PackError(f"资源输出路径不是独立的普通文件：{path}")
    if paths["MANIFEST.tsv"].is_file():
        for name in slots - files.keys():
            paths[name].unlink(missing_ok=True)
    for name, data in files.items():
        path = paths[name]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def stage_asset_pack(
    directory,
    *,
    pck_source=None,
    pack_source=None,
    overlays=(),
    fill_missing=False,
    fallback_font=None,
    godot=None,
):
    """Stage compiled assets from a custom pack, overlay, and/or placeholder fallback.

    Writes `<directory>/MANIFEST.tsv`, `<directory>/sounds/AUDIO_MANIFEST.tsv`,
    `<directory>/original_project_settings.json`, and `<directory>/ASSET_PACK.json`,
    then verifies the staged output.
    """
    from client_assets import SETTINGS, verified_pack
    import extract_assets
    sys.path.insert(0, str(ROOT / "client/src/audio"))
    import extract_audio

    if pck_source is not None and pack_source is not None:
        raise PackError("--pck 与 --pack 不能同时指定；请在 --pck 上使用 --overlay")
    for source in (pack_source, *overlays):
        if source is not None and Path(source).resolve() == Path(directory).resolve():
            raise PackError(f"请将资源输出目录与输入包分开：{directory}")

    passthrough_tex = {}    # stem -> (source_label, ctex_bytes)
    passthrough_fonts = {}  # stem -> (source_label, fontdata_bytes)
    passthrough_button_font = None  # (source_label, res_bytes)
    raw_tex = {}            # stem -> (ext, source_label, raw_bytes)
    raw_fonts = {}          # stem -> (ext, source_label, raw_bytes)
    sounds_out = {}         # filename -> (source_label, final_bytes)

    settings = default_custom_project_settings()
    base_label = None
    pack_meta = {}
    placeholder_count = 0

    # 1. Base layer (either original 2.0.60 passthrough OR custom pack)
    if pck_source is not None:
        entries = verified_pack(pck_source)
        project = next(e for e in entries if e[0] == "project.binary")
        settings = extract_assets.parse_project_binary(read_entry(project))
        if (settings.get("application/config/name"), settings.get("application/config/version")) != ("Graphwar", "2.0.60"):
            raise PackError("需要 Graphwar II 2.0.60 的安装包")
        for src, staged_rel, entry in extract_assets.plan(entries):
            blob = read_entry(entry)
            if staged_rel.endswith(".ctex"):
                passthrough_tex[staged_rel[:-5]] = ("res://" + src, blob)
            elif staged_rel.endswith(".fontdata"):
                passthrough_fonts[staged_rel[:-9]] = ("res://" + src, blob)
            elif staged_rel == "button_font.res":
                passthrough_button_font = ("res://" + src, blob)
        sounds_out.update(extract_audio.decode(entries))
        base_label = "original-2.0.60"
    elif pack_source is not None:
        base_pack = read_pack(pack_source)
        pack_meta = {k: v for k, v in base_pack.meta.items() if k != "slots"}
        base_label = f"pack:{Path(pack_source).name}"
        _apply_pack_layer(base_pack, raw_tex, raw_fonts, sounds_out, passthrough_tex, passthrough_fonts)

    # 2. Overlay layers (applied in CLI order; later overlays win)
    overlay_names = []
    for ov in overlays:
        ov_pack = read_pack(ov)
        overlay_names.append(Path(ov).name)
        if not pack_meta and ov_pack.meta:
            pack_meta = {k: v for k, v in ov_pack.meta.items() if k != "slots"}
        _apply_pack_layer(ov_pack, raw_tex, raw_fonts, sounds_out, passthrough_tex, passthrough_fonts)

    # 3. Auto-fill optional transparent reference textures (tracked .svg.import stubs exist in client/)
    for opt_tex in sorted(_OPTIONAL_TEXTURES):
        if opt_tex not in passthrough_tex and opt_tex not in raw_tex:
            raw_tex[opt_tex] = (".svg", "placeholder:transparent", make_placeholder_svg(opt_tex))

    # 4. Optional `--fill-missing` placeholders for any still-missing required slots
    if fill_missing:
        for stem in sorted(REQUIRED_TEXTURE_SLOTS):
            if stem not in passthrough_tex and stem not in raw_tex:
                raw_tex[stem] = (".svg", "placeholder:svg", make_placeholder_svg(stem))
                placeholder_count += 1
        for stem in sorted(REQUIRED_FONT_SLOTS):
            if stem not in passthrough_fonts and stem not in raw_fonts:
                ext, font_src, font_blob = find_system_font(
                    explicit=fallback_font, bold=(stem == "ComicRelief-Bold")
                )
                raw_fonts[stem] = (ext, f"placeholder:system-font:{Path(font_src).name}", font_blob)
                placeholder_count += 1
        for stem in sorted(REQUIRED_AUDIO_SLOTS):
            staged_name = AUDIO_SLOTS[stem]["staged"]
            if staged_name not in sounds_out:
                if AUDIO_SLOTS[stem]["kind"] == "humm":
                    sounds_out[staged_name] = ("placeholder:humm-pcm16-16k", make_placeholder_humm_wav())
                else:
                    sounds_out[staged_name] = ("placeholder:silent-mp3", make_placeholder_mp3())
                placeholder_count += 1

    # 5. Enforce all required slots are present before compiling or writing anything
    missing_tex = sorted(REQUIRED_TEXTURE_SLOTS - set(passthrough_tex) - set(raw_tex))
    missing_fnt = sorted(REQUIRED_FONT_SLOTS - set(passthrough_fonts) - set(raw_fonts))
    missing_snd = sorted(
        s for s in REQUIRED_AUDIO_SLOTS if AUDIO_SLOTS[s]["staged"] not in sounds_out
    )
    if missing_tex or missing_fnt or missing_snd:
        parts = []
        if missing_tex:
            parts.append(f"贴图缺 {len(missing_tex)} 个（如 {', '.join(missing_tex[:4])}）")
        if missing_fnt:
            parts.append(f"字体缺 {', '.join(missing_fnt)}")
        if missing_snd:
            parts.append(f"音频缺 {', '.join(missing_snd)}")
        raise PackError("资源包缺少必需槽位：" + "；".join(parts) + "（可加 --fill-missing 自动补齐占位资源）")

    # 6. Compile ONLY raw (non-passthrough) textures and fonts through Godot 4.7
    compiled_tex, compiled_fonts = compile_with_godot(
        godot,
        {k: (ext, blob) for k, (ext, _src, blob) in raw_tex.items()},
        {k: (ext, blob) for k, (ext, _src, blob) in raw_fonts.items()},
    )

    # 7. Assemble final graphics + fonts + button_font.res map
    graphics_out = {}
    for stem, (src_label, blob) in passthrough_tex.items():
        graphics_out[TEXTURE_SLOTS[stem]["staged"]] = (src_label, blob)
    for stem, blob in compiled_tex.items():
        graphics_out[TEXTURE_SLOTS[stem]["staged"]] = (raw_tex[stem][1], blob)

    font_count = 0
    for stem, (src_label, blob) in passthrough_fonts.items():
        graphics_out[FONT_SLOTS[stem]["staged"]] = (src_label, blob)
        font_count += 1
    for stem, blob in compiled_fonts.items():
        if stem == "button_font":
            continue
        graphics_out[FONT_SLOTS[stem]["staged"]] = (raw_fonts[stem][1], blob)
        font_count += 1

    # Resolve button_font.res: explicit button_font > custom ComicRelief-Bold > original passthrough
    if "button_font" in compiled_fonts:
        graphics_out["button_font.res"] = (raw_fonts["button_font"][1], compiled_fonts["button_font"])
    elif "ComicRelief-Bold" in compiled_fonts:
        graphics_out["button_font.res"] = (
            f"{raw_fonts['ComicRelief-Bold'][1]} (button_font)",
            compiled_fonts["ComicRelief-Bold"],
        )
    elif passthrough_button_font is not None:
        graphics_out["button_font.res"] = passthrough_button_font
    else:
        raise PackError("无法确定 button_font.res 来源")

    # 8. Write files, manifests, settings, and ASSET_PACK.json
    g_manifest = _build_manifest_text(graphics_out, graphics=True).encode("utf-8")
    a_manifest = _build_manifest_text(sounds_out, graphics=False).encode("utf-8")
    settings_bytes = (json.dumps(settings, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")

    mode = "overlay" if pck_source else ("custom" if pack_source else "placeholder")
    marker = {
        "format": STAGED_FORMAT,
        "mode": mode,
        "base": base_label,
        "overlays": overlay_names,
        "fill_missing": bool(fill_missing),
        "pack": pack_meta,
        "graphics_manifest_sha256": _sha256(g_manifest),
        "audio_manifest_sha256": _sha256(a_manifest),
        "settings_sha256": _sha256(settings_bytes),
        "counts": {
            "textures": len(TEXTURE_SLOTS),
            "fonts": font_count,
            "resources": 1,
            "sounds": len(sounds_out),
            "placeholders": placeholder_count,
        },
    }
    _write_staged_files(directory, {
        **{name: data for name, (_, data) in graphics_out.items()},
        **{"sounds/" + name: data for name, (_, data) in sounds_out.items()},
        "MANIFEST.tsv": g_manifest,
        "sounds/AUDIO_MANIFEST.tsv": a_manifest,
        SETTINGS: settings_bytes,
        STAGED_MARKER_NAME: (json.dumps(marker, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8"),
    })
    verify_staged_pack(directory)
    return marker


def _apply_pack_layer(pack, raw_tex, raw_fonts, sounds_out, passthrough_tex, passthrough_fonts):
    prefix = f"pack:{Path(pack.source).name}/"
    for stem, (ext, rel, blob) in pack.textures.items():
        _validate_texture_blob(ext, blob, rel)
        passthrough_tex.pop(stem, None)
        raw_tex[stem] = (ext, prefix + rel, blob)
    for stem, (ext, rel, blob) in pack.fonts.items():
        _validate_font_blob(ext, blob, rel)
        passthrough_fonts.pop(stem, None)
        raw_fonts[stem] = (ext, prefix + rel, blob)
    for stem, (ext, rel, blob) in pack.sounds.items():
        info = AUDIO_SLOTS[stem]
        if info["kind"] == "humm":
            final = normalize_humm_wav(blob, ext, rel)
        elif info["kind"] == "sfx":
            final = prepare_sfx_mp3(blob, ext, rel)
        else:
            final = prepare_optional_wav(blob, ext, rel)
        sounds_out[info["staged"]] = (prefix + rel, final)


def _staged_bytes(directory, name):
    path = output_file(directory, name)
    if not path.is_file() or path.stat().st_size > MAX_FILE_BYTES:
        raise PackError(f"资源文件缺失或过大：{path}")
    return path.read_bytes()


def _check_manifest_rows(directory, files, *, graphics, expected_sha):
    prefix = "" if graphics else "sounds/"
    manifest_name = "MANIFEST.tsv" if graphics else "sounds/AUDIO_MANIFEST.tsv"
    allowed = _TEXTURES | _FONTS if graphics else _AUDIO
    manifest = _staged_bytes(directory, manifest_name)
    if _sha256(manifest) != expected_sha:
        raise PackError(f"{manifest_name} 摘要与 {STAGED_MARKER_NAME} 不匹配")
    lines = manifest.decode("utf-8").splitlines()
    if not lines or lines[0] != _build_manifest_text({}, graphics).rstrip("\n"):
        raise PackError(f"{manifest_name} 格式无效")
    files[manifest_name] = manifest
    present = {}
    total_bytes = sum(map(len, files.values()))
    for line in lines[1:]:
        row = line.split("\t")
        if len(row) != 4:
            raise PackError(f"{manifest_name} 行格式无效：{line!r}")
        source, rel = row[:2] if graphics else row[1::-1]
        if rel not in allowed or rel in present:
            raise PackError(f"{manifest_name} 包含未知或重复槽位：{rel!r}")
        data = _staged_bytes(directory, prefix + rel)
        if str(len(data)) != row[2] or _sha256(data) != row[3]:
            raise PackError(f"资源大小或 SHA-256 校验失败：{rel}")
        if not graphics:
            _validate_audio_blob(Path(rel).suffix, data, rel)
            if rel == "humm.wav":
                validate_humm_wav(data)
        elif (rel in _TEXTURES and data[:4] != b"GST2") or (rel in _FONTS and data[:4] not in (b"RSCC", b"RSRC")):
            raise PackError(f"Godot 资源文件头无效：{rel}")
        present[rel] = source
        files[prefix + rel] = data
        total_bytes += len(data)
        if total_bytes > MAX_PACK_BYTES:
            raise PackError("资源包总大小超过 512 MB 上限")
    return present


def verify_staged_pack(directory, copy_to=None):
    """Check all slots and metadata before copying a cached custom build."""
    from client_assets import SETTINGS

    marker_bytes = _staged_bytes(directory, STAGED_MARKER_NAME)
    try:
        marker = json.loads(marker_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        raise PackError(f"{STAGED_MARKER_NAME} 解析失败：{err}") from err
    if (not isinstance(marker, dict) or marker.get("format") != STAGED_FORMAT
            or marker.get("mode") not in ("custom", "placeholder", "overlay")):
        raise PackError(f"不支持的 {STAGED_MARKER_NAME} 格式或模式")

    files = {}
    graphics = _check_manifest_rows(directory, files, graphics=True, expected_sha=marker.get("graphics_manifest_sha256"))
    sounds = _check_manifest_rows(directory, files, graphics=False, expected_sha=marker.get("audio_manifest_sha256"))
    missing_g = sorted((_TEXTURES | {FONT_SLOTS[k]["staged"] for k in REQUIRED_FONT_SLOTS}
                        | {"button_font.res"}) - graphics.keys())
    if missing_g:
        raise PackError(f"自定义资源目录缺少必需图形/字体：{', '.join(missing_g[:5])}")
    missing_a = sorted({AUDIO_SLOTS[k]["staged"] for k in REQUIRED_AUDIO_SLOTS} - sounds.keys())
    if missing_a:
        raise PackError(f"自定义资源目录缺少必需音频：{', '.join(missing_a)}")

    # The two optional reference textures and derived button_font.res do not
    # count towards the number of missing required slots filled by the tool.
    required = ({TEXTURE_SLOTS[k]["staged"] for k in REQUIRED_TEXTURE_SLOTS}
                | {FONT_SLOTS[k]["staged"] for k in REQUIRED_FONT_SLOTS}
                | {AUDIO_SLOTS[k]["staged"] for k in REQUIRED_AUDIO_SLOTS})
    sources = {**graphics, **sounds}
    counts = marker.get("counts")
    expected = {
        "textures": len(_TEXTURES),
        "fonts": len(_FONTS & graphics.keys()) - 1,
        "resources": 1,
        "sounds": len(sounds),
        "placeholders": sum(sources[k].startswith("placeholder:") for k in required),
    }
    if not isinstance(counts, dict) or any(
            type(counts.get(k)) is not int or counts[k] != v for k, v in expected.items()):
        raise PackError(f"{STAGED_MARKER_NAME} 的 counts 与清单不匹配")

    settings_bytes = _staged_bytes(directory, SETTINGS)
    if _sha256(settings_bytes) != marker.get("settings_sha256"):
        raise PackError(f"{SETTINGS} 摘要与 {STAGED_MARKER_NAME} 不匹配")
    settings = json.loads(settings_bytes.decode("utf-8"))
    if (not isinstance(settings, dict) or settings.get("application/config/name") != "Graphwar"
            or settings.get("application/config/version") != "2.0.60"):
        raise PackError(f"{SETTINGS} 中的项目名称或版本不匹配")

    if copy_to is not None:
        files[SETTINGS] = settings_bytes
        files[STAGED_MARKER_NAME] = marker_bytes
        _write_staged_files(copy_to, files)
    return marker
