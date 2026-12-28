extends RefCounted
## Checks the single AVC track written by minimp4 for the synthetic clip.
## It verifies sample boundaries and slice headers, without decoding pixels.


static func _bad(reason: String) -> Dictionary:
	return {"ok": false, "reason": reason}


static func _u16(data: PackedByteArray, p: int) -> int:
	return (data[p] << 8) | data[p + 1]


static func _u32(data: PackedByteArray, p: int) -> int:
	return (_u16(data, p) << 16) | _u16(data, p + 2)


# Accept only complete, non-overlapping boxes in the writer's observed order.
static func _boxes(d: PackedByteArray, parent: int, names: Array, skip := 8) -> Dictionary:
	var pos := 0 if parent < 0 else parent + skip
	var end := d.size() if parent < 0 else parent + _u32(d, parent)
	var found := {}
	for name in names:
		if name == "stss" and pos == end:
			break
		if pos + 8 > end or d.slice(pos + 4, pos + 8) != name.to_ascii_buffer():
			return {}
		var length := _u32(d, pos)
		if length < 8 or pos + length > end:
			return {}
		found[name] = pos
		pos += length
	return found if pos == end else {}


static func _config(d: PackedByteArray, box: int) -> bool:
	var p := box + 8
	var end := box + _u32(d, box)
	# One SPS, one PPS and four-byte sample length prefixes.
	if p + 8 > end or d[p] != 1 or _u16(d, p + 4) != 0xffe1:
		return false
	var sps := _u16(d, p + 6)
	var q := p + 8 + sps
	if sps < 5 or q + 3 > end or d[p + 8] != 0x67 or d[q] != 1:
		return false
	var pps := _u16(d, q + 1)
	return pps >= 2 and q + 3 + pps == end and d[q + 3] == 0x68 \
		and d.slice(p + 1, p + 4) == d.slice(p + 9, p + 12)


# The first slice starts at macroblock zero. Later slices share its sample.
static func _slice_type(d: PackedByteArray, pos: int, end: int) -> int:
	var kind := 0
	while pos + 7 <= end:
		var size := _u32(d, pos)
		var header := d[pos + 4]
		var nal := header & 31
		if size < 3 or pos + 4 + size > end or (header & 128) != 0 or nal not in [1, 5]:
			return 0
		if nal == 5 and (header & 96) == 0:
			return 0
		if ((d[pos + 5] & 128) != 0) != (kind == 0) or (kind != 0 and kind != nal):
			return 0
		kind = nal
		pos += 4 + size
	return kind if pos == end else 0


static func inspect(data: PackedByteArray) -> Dictionary:
	var top := _boxes(data, -1, ["ftyp", "free", "mdat", "moov"])
	if top.is_empty() or top.free != 24 or top.mdat != 32 or _u32(data, 8) != 0x6d703432:
		return _bad("mp42")
	var movie := _boxes(data, top.moov, ["mvhd", "trak"])
	if movie.is_empty() or _u32(data, movie.mvhd) != 108:
		return _bad("movie")
	var track := _boxes(data, movie.trak, ["tkhd", "mdia"])
	if track.is_empty() or _u32(data, track.tkhd) != 92:
		return _bad("track")
	var media := _boxes(data, track.mdia, ["mdhd", "hdlr", "minf"])
	if media.is_empty() or _u32(data, media.mdhd) != 32 or _u32(data, media.hdlr) < 20 \
			or _u32(data, media.hdlr + 16) != 0x76696465:
		return _bad("video")
	var info := _boxes(data, media.minf, ["vmhd", "dinf", "stbl"])
	if info.is_empty() or _u32(data, info.vmhd) != 20:
		return _bad("media info")
	# Only a single self-contained data reference is valid for this writer.
	var refs := _boxes(data, info.dinf, ["dref"])
	if refs.is_empty() or _u32(data, refs.dref) != 28 or _u32(data, refs.dref + 12) != 1:
		return _bad("data reference")
	var local := _boxes(data, refs.dref, ["url "], 16)
	if local.is_empty() or _u32(data, local["url "] + 8) != 1:
		return _bad("external media")
	var t := _boxes(data, info.stbl, ["stsd", "stts", "stsc", "stsz", "stco", "stss"])
	if t.is_empty():
		return _bad("sample table")
	var desc := _boxes(data, t.stsd, ["avc1"], 16)
	if desc.is_empty() or _u32(data, t.stsd + 12) != 1:
		return _bad("avc1")
	var codec := _boxes(data, desc.avc1, ["avcC"], 86)
	if codec.is_empty() or _u16(data, desc.avc1 + 14) != 1 or not _config(data, codec.avcC):
		return _bad("avcC")
	var width := _u16(data, desc.avc1 + 32)
	var height := _u16(data, desc.avc1 + 34)
	if width == 0 or height == 0 or ((width | height) & 1) != 0 \
			or _u32(data, track.tkhd + 84) != width << 16 or _u32(data, track.tkhd + 88) != height << 16:
		return _bad("dimensions")
	if _u32(data, t.stsz) < 24 or _u32(data, t.stsz + 12) != 0:
		return _bad("sample sizes")
	var count := _u32(data, t.stsz + 16)
	if count < 1 or _u32(data, t.stsz) != 20 + 4 * count \
			or _u32(data, t.stco) != 16 + 4 * count or _u32(data, t.stco + 12) != count:
		return _bad("sample count")
	if _u32(data, t.stsc) != 28:
		return _bad("chunk table")
	for i in [12, 16, 20, 24]:
		if _u32(data, t.stsc + i) != 1:
			return _bad("chunk map")
	if _u32(data, t.stts) != 24 or _u32(data, t.stts + 12) != 1 or _u32(data, t.stts + 16) != count \
			or _u32(data, t.stts + 20) != 1500 or _u32(data, media.mdhd + 20) != 90000 \
			or _u32(data, media.mdhd + 24) != count * 1500:
		return _bad("timing")
	var sync: int = t.get("stss", -1)
	var idr := 0
	var pos: int = top.mdat + 8
	for i in count:
		var end := pos + _u32(data, t.stsz + 20 + 4 * i)
		if _u32(data, t.stco + 16 + 4 * i) != pos or end > top.moov:
			return _bad("sample bounds")
		var kind := _slice_type(data, pos, end)
		if kind == 0 or (i == 0 and kind != 5):
			return _bad("slice")
		if kind == 5:
			if sync >= 0 and (_u32(data, sync) < 20 + 4 * idr or _u32(data, sync + 16 + 4 * idr) != i + 1):
				return _bad("sync index")
			idr += 1
		pos = end
	if pos != top.moov:
		return _bad("unused media bytes")
	if (sync < 0 and idr != count) or (sync >= 0 and \
			(_u32(data, sync) != 16 + 4 * idr or _u32(data, sync + 12) != idr)):
		return _bad("sync count")
	return {"ok": true, "size": data.size(), "width": width, "height": height,
		"samples": count, "idr": idr}
