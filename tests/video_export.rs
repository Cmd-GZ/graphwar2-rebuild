//! Real-file verification independent of writer metadata: parse ISO BMFF sample
//! tables, reconstruct Annex B packets and decode them with OpenH264's decoder.
//! Original Windows rules: 60fps, even black-padded dimensions, one clip frame
//! per snapshot, 30 summary frames per checkpoint, no audio track.

use std::path::PathBuf;

#[path = "../src/graphwar_video_writer.rs"]
mod graphwar_video_writer;
use graphwar_video_writer::{FrameFormat, GraphwarVideoWriter};
use openh264::decoder::Decoder;
use openh264::formats::YUVSource;
use openh264_sys2::API;

#[test]
fn native_codec_version_matches_the_original_windows_version_data() {
    let api = openh264::OpenH264API::from_source();
    // SAFETY: the bundled API exposes a read-only version query.
    let version = unsafe { api.WelsGetCodecVersion() };
    assert_eq!(
        (
            version.uMajor,
            version.uMinor,
            version.uRevision,
            version.uReserved
        ),
        (2, 4, 1, 2401)
    );
}

fn u32be(bytes: &[u8], offset: usize) -> u32 {
    u32::from_be_bytes(bytes[offset..offset + 4].try_into().unwrap())
}

fn boxes(mut bytes: &[u8]) -> Vec<([u8; 4], &[u8])> {
    let mut output = Vec::new();
    while !bytes.is_empty() {
        let size = u32be(bytes, 0) as usize;
        assert!(
            size >= 8 && size <= bytes.len(),
            "invalid MP4 box size {size}"
        );
        output.push((bytes[4..8].try_into().unwrap(), &bytes[8..size]));
        bytes = &bytes[size..];
    }
    output
}

fn child<'a>(bytes: &'a [u8], name: &[u8; 4]) -> &'a [u8] {
    boxes(bytes)
        .into_iter()
        .find(|(kind, _)| kind == name)
        .unwrap()
        .1
}

struct Movie<'a> {
    width: usize,
    height: usize,
    timescale: u32,
    duration: u32,
    handler: String,
    parameter_sets: Vec<u8>,
    samples: Vec<&'a [u8]>,
}

fn movie(bytes: &[u8]) -> Movie<'_> {
    assert_eq!(&bytes[4..8], b"ftyp");
    let moov = child(bytes, b"moov");
    let tracks: Vec<_> = boxes(moov)
        .into_iter()
        .filter(|(kind, _)| kind == b"trak")
        .collect();
    assert_eq!(
        tracks.len(),
        1,
        "original media export has only one video track"
    );
    let track = tracks[0].1;
    let tkhd = child(track, b"tkhd");
    let width = (u32be(tkhd, tkhd.len() - 8) >> 16) as usize;
    let height = (u32be(tkhd, tkhd.len() - 4) >> 16) as usize;
    let mdia = child(track, b"mdia");
    let hdlr = child(mdia, b"hdlr");
    assert_eq!(&hdlr[8..12], b"vide");
    let handler = String::from_utf8_lossy(&hdlr[24..])
        .trim_end_matches('\0')
        .to_string();
    // Original fixed minimp4.h uses this name; its Rust track_name argument is unused.
    assert_eq!(handler, "VideoHandler");
    let mdhd = child(mdia, b"mdhd");
    assert_eq!(mdhd[0], 0, "expected minimp4 version-zero media header");
    let timescale = u32be(mdhd, 12);
    let duration = u32be(mdhd, 16);
    let stbl = child(child(mdia, b"minf"), b"stbl");
    let stsd = child(stbl, b"stsd");
    assert_eq!(u32be(stsd, 4), 1);
    let avc1 = child(&stsd[8..], b"avc1");
    let avcc = child(&avc1[78..], b"avcC");
    assert_eq!(avcc[4] & 3, 3, "four-byte NAL lengths");
    let mut parameter_sets = Vec::new();
    let mut offset = 6;
    for _ in 0..avcc[5] & 31 {
        let size = u16::from_be_bytes(avcc[offset..offset + 2].try_into().unwrap()) as usize;
        offset += 2;
        parameter_sets.extend_from_slice(&[0, 0, 0, 1]);
        parameter_sets.extend_from_slice(&avcc[offset..offset + size]);
        offset += size;
    }
    let pps_count = avcc[offset];
    offset += 1;
    for _ in 0..pps_count {
        let size = u16::from_be_bytes(avcc[offset..offset + 2].try_into().unwrap()) as usize;
        offset += 2;
        parameter_sets.extend_from_slice(&[0, 0, 0, 1]);
        parameter_sets.extend_from_slice(&avcc[offset..offset + size]);
        offset += size;
    }
    let stsz = child(stbl, b"stsz");
    let fixed_size = u32be(stsz, 4) as usize;
    let count = u32be(stsz, 8) as usize;
    let sizes: Vec<_> = (0..count)
        .map(|index| {
            if fixed_size == 0 {
                u32be(stsz, 12 + index * 4) as usize
            } else {
                fixed_size
            }
        })
        .collect();
    let stts = child(stbl, b"stts");
    let mut timed_samples = 0;
    for index in 0..u32be(stts, 4) as usize {
        let samples = u32be(stts, 8 + index * 8);
        assert_eq!(u32be(stts, 12 + index * 8), timescale / 60);
        timed_samples += samples;
    }
    assert_eq!(timed_samples as usize, count);
    assert_eq!(duration, count as u32 * timescale / 60);
    let stsc = child(stbl, b"stsc");
    let rules: Vec<_> = (0..u32be(stsc, 4) as usize)
        .map(|index| (u32be(stsc, 8 + index * 12), u32be(stsc, 12 + index * 12)))
        .collect();
    let stco = child(stbl, b"stco");
    let mut samples = Vec::new();
    for chunk in 0..u32be(stco, 4) as usize {
        let mut offset = u32be(stco, 8 + chunk * 4) as usize;
        let per_chunk = rules
            .iter()
            .rev()
            .find(|(first, _)| *first <= chunk as u32 + 1)
            .unwrap()
            .1;
        for _ in 0..per_chunk {
            let size = sizes[samples.len()];
            samples.push(&bytes[offset..offset + size]);
            offset += size;
        }
    }
    assert_eq!(samples.len(), count);
    Movie {
        width,
        height,
        timescale,
        duration,
        handler,
        parameter_sets,
        samples,
    }
}

fn decode_frames(
    movie: &Movie<'_>,
    mut frame: impl FnMut(&openh264::decoder::DecodedYUV<'_>),
) -> usize {
    let mut decoder = Decoder::new().unwrap();
    let mut count = 0;
    for (index, sample) in movie.samples.iter().enumerate() {
        let mut annex_b = if index == 0 {
            movie.parameter_sets.clone()
        } else {
            Vec::new()
        };
        let mut offset = 0;
        while offset < sample.len() {
            let size = u32be(sample, offset) as usize;
            offset += 4;
            annex_b.extend_from_slice(&[0, 0, 0, 1]);
            annex_b.extend_from_slice(&sample[offset..offset + size]);
            offset += size;
        }
        let image = decoder
            .decode(&annex_b)
            .unwrap()
            .expect("MP4 sample must decode into a frame");
        assert_eq!(image.dimensions(), (movie.width, movie.height));
        frame(&image);
        count += 1;
    }
    count
}

fn decode(movie: &Movie<'_>) -> Vec<Vec<u8>> {
    let mut frames = Vec::new();
    decode_frames(movie, |image| {
        let mut rgb = vec![0; movie.width * movie.height * 3];
        image.write_rgb8(&mut rgb);
        frames.push(rgb);
    });
    frames
}

fn export_path(name: &str) -> PathBuf {
    let directory = std::env::var_os("GW_MEDIA_TEST_DIR")
        .map(PathBuf::from)
        .unwrap_or_else(|| {
            std::env::temp_dir().join(format!("gw2_media_exports_{}", std::process::id()))
        });
    std::fs::create_dir_all(&directory).unwrap();
    directory.join(name)
}

fn rgb(width: usize, height: usize, color: [u8; 3]) -> Vec<u8> {
    color.repeat(width * height)
}

#[test]
fn clip_is_a_decodable_mp4_with_real_pixels_and_60fps_timing() {
    let mut writer = GraphwarVideoWriter::new(65, 33, false);
    for color in [[220, 40, 40], [40, 220, 40], [40, 40, 220], [220, 220, 220]] {
        writer
            .add_frame(FrameFormat::Rgb, 65, 33, &rgb(65, 33, color))
            .unwrap();
    }
    let path = export_path("clip.mp4");
    let receipt = writer.write_video(path.to_str().unwrap()).unwrap();
    assert_eq!(receipt.timestamps_ms, [0, 16, 32, 48]);
    let bytes = std::fs::read(&path).unwrap();
    let movie = movie(&bytes);
    assert_eq!((movie.width, movie.height), (66, 34));
    assert_eq!(movie.samples.len(), 4);
    assert_eq!(movie.timescale, 90_000);
    assert_eq!(movie.duration, 6_000);
    let decoded = decode(&movie);
    assert_eq!(decoded.len(), 4);
    for (frame, channel) in decoded[..3].iter().zip(0..3) {
        let body = (10 * movie.width + 10) * 3;
        assert!(frame[body + channel] > 150, "encoded color was lost");
        assert!(frame[body + (channel + 1) % 3] < 100);
    }
    // Odd-size black padding is real video content, not just container metadata.
    let last = decoded.last().unwrap();
    let black_edge = (10 * movie.width + movie.width - 1) * 3;
    assert!(last[black_edge..black_edge + 3]
        .iter()
        .all(|value| *value < 70));
    eprintln!(
        "CLIP {} bytes={} frames=4 dimensions=66x34 handler={:?}",
        path.display(),
        bytes.len(),
        movie.handler
    );
}

#[test]
fn summary_repeats_checkpoints_thirty_times_with_the_original_encoder_timestamps() {
    let mut writer = GraphwarVideoWriter::new(64, 32, true);
    writer
        .add_frame(FrameFormat::Rgb, 64, 32, &rgb(64, 32, [220, 40, 40]))
        .unwrap();
    let rgba = [40, 40, 220, 255].repeat(64 * 32);
    writer.add_frame(FrameFormat::Rgba, 64, 32, &rgba).unwrap();
    let path = export_path("summary.mp4");
    let receipt = writer.write_video(path.to_str().unwrap()).unwrap();
    assert_eq!(receipt.frame_count, 60);
    assert_eq!(
        receipt.timestamps_ms,
        (0..60).map(|index| index * 500).collect::<Vec<_>>()
    );
    let bytes = std::fs::read(&path).unwrap();
    let movie = movie(&bytes);
    assert_eq!(movie.samples.len(), 60);
    assert_eq!(movie.duration, movie.timescale);
    let decoded = decode(&movie);
    assert_eq!(decoded.len(), 60);
    let body = (10 * movie.width + 10) * 3;
    assert!(decoded[0][body] > 150 && decoded[29][body] > 150);
    assert!(decoded[30][body + 2] > 150 && decoded[59][body + 2] > 150);
    eprintln!(
        "SUMMARY {} bytes={} frames=60 duration=1s handler={:?}",
        path.display(),
        bytes.len(),
        movie.handler
    );
}

#[test]
#[ignore = "run after video_export_driver.gd with GW_MEDIA_RUNTIME_DIR set to its output directory"]
fn renderer_outputs_have_decodable_frames_and_matching_container_metadata() {
    let directory =
        PathBuf::from(std::env::var_os("GW_MEDIA_RUNTIME_DIR").expect("set GW_MEDIA_RUNTIME_DIR"));
    let report: serde_json::Value =
        serde_json::from_slice(&std::fs::read(directory.join("report.json")).unwrap()).unwrap();
    assert_eq!(report["failures"], 0);
    for name in ["clip", "summary"] {
        assert_eq!(report[name]["ok"], true);
        let path = report[name]["path"].as_str().unwrap();
        let bytes = std::fs::read(path).unwrap();
        let movie = movie(&bytes);
        assert_eq!(movie.width as u64, report[name]["width"].as_u64().unwrap());
        assert_eq!(
            movie.height as u64,
            report[name]["height"].as_u64().unwrap()
        );
        assert_eq!(
            movie.samples.len() as u64,
            report[name]["frames"].as_u64().unwrap()
        );
        let attempts = report[name]["encoding_attempts"].as_u64().unwrap();
        let timestamps = report[name]["timestamps_ms"].as_array().unwrap();
        let emitted = report[name]["encoded_timestamps_ms"].as_array().unwrap();
        assert_eq!(timestamps.len() as u64, attempts);
        assert_eq!(emitted.len(), movie.samples.len());
        let step = if name == "summary" { 500 } else { 16 };
        for (index, timestamp) in timestamps.iter().enumerate() {
            assert_eq!(timestamp.as_u64().unwrap(), index as u64 * step);
        }
        assert!(emitted.iter().all(|timestamp| timestamps.contains(timestamp)));
        let mut has_visible_content = false;
        let decoded = decode_frames(&movie, |frame| {
            let min = *frame.y().iter().min().unwrap();
            let max = *frame.y().iter().max().unwrap();
            has_visible_content |= max.saturating_sub(min) > 30;
        });
        assert_eq!(decoded, movie.samples.len());
        assert!(has_visible_content, "renderer video has no visible content");
        eprintln!(
            "RENDERER {name} frames={decoded} dimensions={}x{} duration={}/{} handler={:?}",
            movie.width, movie.height, movie.duration, movie.timescale, movie.handler
        );
    }
    let png = std::fs::read(report["screenshot"]["path"].as_str().unwrap()).unwrap();
    assert_eq!(&png[..8], b"\x89PNG\r\n\x1a\n");
    assert_eq!(&png[12..16], b"IHDR");
    assert_eq!(
        u32be(&png, 16) as u64,
        report["screenshot"]["width"].as_u64().unwrap()
    );
    assert_eq!(
        u32be(&png, 20) as u64,
        report["screenshot"]["height"].as_u64().unwrap()
    );
}
