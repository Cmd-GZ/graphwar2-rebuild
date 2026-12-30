"""Read archived Godot 4.2.2 and 4.7 packs for local comparisons only."""

from hashlib import md5
from struct import unpack_from

from itch_reference import require
from pck_extract import HEADER, RECORD, safe_name


def unpack_files(data, engine, count, offset=0):
    """v2 stores its directory before the payloads. v4 puts it last."""
    require(engine in ((4, 2, 2), (4, 7, 0), (4, 7, 1)), "historical engine")
    require(len(data) >= 112 and offset >= 0, "header size or offset")
    old = engine == (4, 2, 2)
    *head, base, table = HEADER.unpack_from(data)
    if old:
        require(head == [b"GDPC", 2, 4, 2, 2, 0] and not any(data[32:96]), "v2 header")
        # v2 stores an absolute payload base even inside a Windows EXE.
        # v4 uses pack-relative offsets on all three desktop platforms.
        base -= offset
        require(96 <= base <= len(data) and base % 16 == 0, "v2 payload base")
        table = 96
    else:
        require(
            head == [b"GDPC", 4, *engine, 2] and base == 112 and not any(data[40:112]),
            "v4 header",
        )
    require(96 <= table <= len(data) - 4, "table position")
    require(
        0 < count <= 692 and unpack_from("<I", data, table) == (count,), "file count"
    )
    pos = table + 4
    files, spans, seen = {}, [], set()
    for _ in range(count):
        require(pos + 4 <= len(data), "short table")
        (n,) = unpack_from("<I", data, pos)
        pos += 4
        require(0 < n <= 1024 and n % 4 == 0, "path length")
        require(pos + n + RECORD.size <= len(data), "short entry")
        raw = data[pos : pos + n].rstrip(b"\0").decode()
        require(raw.startswith("res://") == old, "path prefix")
        key = safe_name(raw.removeprefix("res://"))
        pos += n
        off, size, digest, flags = RECORD.unpack_from(data, pos)
        pos += RECORD.size
        start, end = base + off, base + off + size
        require(
            not flags
            and base <= start < end <= len(data)
            and key.casefold() not in seen,
            "pack entry",
        )
        seen.add(key.casefold())
        payload = data[start:end]
        require(
            md5(payload, usedforsecurity=False).digest() == digest, "entry checksum"
        )
        files[key] = payload
        spans.append((start, end))
    require((pos <= base if old else pos == len(data)), "directory end")
    cursor, limit = (pos, len(data)) if old else (base, table)
    for a, b in sorted(spans) + [(limit, limit)]:
        require(0 <= a - cursor < 16 and not any(data[cursor:a]), "overlap or padding")
        cursor = b
    return files
