#!/usr/bin/env python3
"""Exercise clip_mp4.gd against a synthetic GW2_VIDEO_DUMP and ffprobe.

Only files matching video_writer_truth.jsonl are decoded. The app-side
inspector checks framing, not the contents of compressed pictures.
"""

import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zlib

HERE = Path(__file__).resolve().parent
TRUTH = HERE.parent / "fixtures/video_writer_truth.jsonl"
DRIVER = """extends SceneTree
const Clip = preload("res://clip_mp4.gd")

func _initialize() -> void:
    for i in int(OS.get_cmdline_user_args()[0]):
        var data := FileAccess.get_file_as_bytes("res://%d.mp4" % i)
        var result := Clip.inspect(data)
        var rejected := 0
        if result.ok:
            for n in data.size():
                var short := Clip.inspect(data.slice(0, n))
                if short.get("ok", true) or short.get("reason", "") == "":
                    printerr("accepted prefix ", n, " of case ", i)
                    quit(2)
                    return
                rejected += 1
        print("GW2_MP4 ", JSON.stringify([i, data.size(), rejected, result]))
    print("GW2_MP4_DONE")
    quit()
"""


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def expected(path, case):
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-count_frames", "-show_entries",
         "stream=codec_name,width,height,nb_read_frames:frame=key_frame", "-of", "json", path],
        capture_output=True, check=True, timeout=20,
    )
    require(not proc.stderr, f"ffprobe errors in {case['name']}")
    info = json.loads(proc.stdout)
    frames = info.get("frames", [])
    if not case["h264"][0]:
        require(not info["streams"] and not frames, "unexpected video track")
        return None
    (stream,) = info["streams"]
    width, height = case["dims"]
    require(stream["codec_name"] == "h264" and [stream["width"], stream["height"]] == case["dims"]
            and int(stream["nb_read_frames"]) == len(frames) == len(case["encode_at"])
            and frames and frames[0]["key_frame"] == 1, f"unexpected frames in {case['name']}")
    return dict(ok=True, size=case["mp4"][0], width=width, height=height, samples=len(frames),
                idr=sum(f["key_frame"] for f in frames))


def negatives(d):
    # Offsets below belong only to the fingerprinted 60-frame summary.
    yield "trailer", d + b"\0"
    yield "names", b"ftypmdatmoovtrakmdiaminfstblstsdavc1avcCstszstco"
    yield "empty boxes", b"".join(b"\0\0\0\x08" + t for t in (b"ftyp", b"free", b"mdat", b"moov"))
    tags = ("ftyp free mdat moov mvhd trak tkhd mdia mdhd hdlr minf vmhd dinf dref stbl "
            "stsd avc1 avcC stts stsc stsz stco stss").split() + ["url "]
    box = {name: d.index(name.encode()) - 4 for name in tags}
    for name, p in box.items():
        for n in (0, 7, 0xffffffff):
            yield f"{name} length {n}", d[:p] + n.to_bytes(4, "big") + d[p + 4:]
        yield f"{name} type", d[:p + 4] + b"????" + d[p + 8:]
    # Data references, parameter sets, timing, sample tables and slice headers.
    for tag, fields in {
        "dref": [(12, 2)], "url ": [(8, 0)], "ftyp": [(8, 0)], "hdlr": [(16, 0)],
        "avc1": [(14, 2, 2), (32, 0, 2)], "tkhd": [(88, 1)], "stsd": [(12, 0)],
        "avcC": [(13, 224, 1), (29, 0, 1), (14, 65535, 2), (16, 5, 1), (32, 3, 1)],
        "stsz": [(16, 0), (20, 0), (20, 0xffffffff)], "stco": [(12, 1), (20, 40)],
        "mdhd": [(24, 0), (20, 42)], "stts": [(20, 1), (16, 8)], "stsc": [(20, 0)],
        "mdat": [(8, 0), (8, 0xffffffff), (12, 5, 1), (12, 0x67, 1), (12, 0x61, 1),
                 (12, 0xe5, 1), (13, 0, 1)],
        "stss": [(12, 1), (20, 30)],
    }.items():
        for offset, value, *width in fields:
            p = box[tag] + offset
            replacement = value.to_bytes(width[0] if width else 4, "big")
            yield f"{tag}+{offset}={value}", d[:p] + replacement + d[p + len(replacement):]


def run(godot, folder, work):
    cases = [json.loads(line) for line in TRUTH.read_text(encoding="utf-8").splitlines()]
    clips = [c for c in cases if c["mp4"] is not None]
    names = "rgb odd right bottom mixed summary tiny empty unsupported write_error".split()
    require([c["name"] for c in clips] == names, "incomplete video fixture")
    require({p.name for p in folder.glob("*.mp4")} == {n + ".mp4" for n in names},
            "unexpected or missing MP4 samples")
    checks = []
    for case in clips:
        name = case["name"]
        src = folder / (name + ".mp4")
        require(src.is_file() and not src.is_symlink() and src.stat().st_size == case["mp4"][0],
                f"invalid {name}")
        d = src.read_bytes()
        require([len(d), zlib.crc32(d), sha256(d).hexdigest()] == case["mp4"], f"wrong bytes in {name}")
        path = work / f"{len(checks)}.mp4"
        path.write_bytes(d)
        checks.append((name, len(d), expected(path, case)))
    summary = (work / f"{names.index('summary')}.mp4").read_bytes()
    for label, bad in negatives(summary):
        require(bad != summary, label)
        (work / f"{len(checks)}.mp4").write_bytes(bad)
        checks.append((label, len(bad), None))

    (work / "project.godot").write_text("config_version=5\n", encoding="utf-8")
    (work / "clip_mp4.gd").write_bytes((HERE / "clip_mp4.gd").read_bytes())
    (work / "verify.gd").write_text(DRIVER, encoding="utf-8")
    proc = subprocess.run(
        [godot, "--headless", "--path", work, "--script", "res://verify.gd", "--", str(len(checks))],
        env=dict(os.environ, HOME=str(work), XDG_CONFIG_HOME=str(work), XDG_CACHE_HOME=str(work),
                 XDG_DATA_HOME=str(work), GODOT_SILENCE_ROOT_WARNING="1"),
        text=True, capture_output=True, check=True, timeout=90,
    )
    require(not proc.stderr and "ERROR:" not in proc.stdout, f"Godot errors {proc.stderr[:200]}")
    markers = [s for s in proc.stdout.splitlines() if s.startswith("GW2_MP4")]
    require(len(markers) == len(checks) + 1 and markers.pop() == "GW2_MP4_DONE", "missing probe output")
    videos = []
    for i, (label, length, want) in enumerate(checks):
        line = markers[i]
        require(line.startswith("GW2_MP4 "), label)
        index, size, prefixes, result = json.loads(line.removeprefix("GW2_MP4 "))
        require(all(type(x) is int for x in (index, size, prefixes)), label)
        require([index, size, prefixes] == [i, length, length if want else 0], label)
        if want:
            require(json.dumps(result, sort_keys=True) == json.dumps(want, sort_keys=True), label)
            videos.append(want)
        else:
            require(result["ok"] is False and isinstance(result["reason"], str) and result["reason"], label)
    print("streams", len(videos), "frames", sum(v["samples"] for v in videos),
          "IDR", sum(v["idr"] for v in videos), "no track", len(names) - len(videos),
          "truncated", sum(v["size"] for v in videos), "mutations", len(checks) - len(names))


def main():
    p = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    p.add_argument("--check", action="store_true", required=True)
    p.add_argument("--dump", required=True, type=Path, help="synthetic GW2_VIDEO_DUMP directory")
    p.add_argument("--godot", required=True, type=Path, help="path to the Godot executable")
    args = p.parse_args()
    try:
        with tempfile.TemporaryDirectory() as tmp:
            run(args.godot.resolve(strict=True), args.dump, Path(tmp).resolve())
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        p.exit(1, f"Clip verification failed: {exc}\n")


if __name__ == "__main__":
    main()
