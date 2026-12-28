//! Synthetic inputs from the original Linux 2.0.60 encoder and muxer.
//! Set GW2_VIDEO_DUMP to an empty scratch directory for full byte comparisons
//! with tools/video_writer_oracle.py --check --compare DIR.
#![cfg(feature = "video-codecs")]

use gw2_rebuild::graphwar_video_writer::*;
use serde_json::Value;
use std::path::PathBuf;

#[test]
fn muxer_arguments() {
    assert_eq!(TRACK_NAME, "Graphwar Clip");
    assert_eq!(FPS, 60);
    assert_eq!(GraphwarVideoWriter::even_dims(1280, 720), (1280, 720));
    assert_eq!(GraphwarVideoWriter::even_dims(1281, 721), (1282, 722));
}

#[test]
fn zero_area_starts_with_an_empty_stream() {
    for (w, h) in [(0, 31), (33, 0), (0, 0), (i32::MAX, 0), (0, i32::MAX)] {
        for summary in [false, true] {
            let writer = GraphwarVideoWriter::new(w, h, summary);
            assert!(writer.bitstream().is_empty());
            assert_eq!(writer.timestamp_ms(), 0);
        }
    }
}

#[test]
fn changed_viewport_uses_the_original_shape() {
    let rgba: Vec<_> = (0..64)
        .flat_map(|y| (0..16).flat_map(move |x| [x * 11, y * 3, x ^ y, 255]))
        .collect();
    let rgb = rgba
        .chunks_exact(4)
        .flat_map(|pixel| pixel[..3].iter().copied())
        .collect();
    let mut writer = GraphwarVideoWriter::new(32, 32, false);
    let mut expected = GraphwarVideoWriter::new(32, 32, false);
    let mut resized = GraphwarVideoWriter::new(16, 64, false);
    expected.add_frame(rgb, 4);
    resized.add_frame(rgba.clone(), 5);
    writer.add_frame(rgba, 5);
    assert_eq!(writer.timestamp_ms(), 16);
    assert!(!writer.bitstream().is_empty());
    assert_eq!(writer.bitstream(), expected.bitstream());
    assert_ne!(writer.bitstream(), resized.bitstream());
}

#[test]
fn malformed_frames_reach_the_pixel_or_rgb_check() {
    use std::panic::{catch_unwind, AssertUnwindSafe};

    for (width, height, format, bytes) in [
        (32, 32, 5, 0),
        (32, 32, 5, 32 * 32 * 4 - 1),
        (32, 32, 4, 32 * 32 * 4),
        (31, 32, 5, 31 * 32 * 4 - 1),
        (31, 32, 7, 31 * 32 * 3 - 1),
    ] {
        let mut writer = GraphwarVideoWriter::new(width, height, false);
        let result = catch_unwind(AssertUnwindSafe(|| {
            writer.add_frame(vec![0; bytes], format)
        }));
        assert!(
            result.is_err(),
            "{width}x{height} format {format}, {bytes} bytes"
        );
        assert_eq!(writer.timestamp_ms(), 0);
        assert!(writer.bitstream().is_empty());
    }
}

fn compare(name: &str, ext: &str, bytes: &[u8], expected: &Value) {
    if let Some(dir) = std::env::var_os("GW2_VIDEO_DUMP") {
        std::fs::write(PathBuf::from(dir).join(format!("{name}.{ext}")), bytes).unwrap();
    }
    // Pinned library builds on other targets can have different SIMD choices.
    if cfg!(all(target_os = "linux", target_arch = "x86_64")) {
        let mut crc = flate2::Crc::new();
        crc.update(bytes);
        assert_eq!(bytes.len(), expected[0], "{name}.{ext} len");
        assert_eq!(crc.sum(), expected[1], "{name}.{ext} crc32");
    }
}

#[test]
fn native_encoder_against_linux_machine_code() {
    for line in include_str!("../fixtures/video_writer_truth.jsonl").lines() {
        let row: Value = serde_json::from_str(line).unwrap();
        let name = row["name"].as_str().unwrap();
        let (w, h) = (
            row["width"].as_u64().unwrap() as usize,
            row["height"].as_u64().unwrap() as usize,
        );
        let summary = row["summary"].as_bool().unwrap();
        let mut writer = GraphwarVideoWriter::new(w as i32, h as i32, summary);
        let (fw, fh) = GraphwarVideoWriter::even_dims(w as i32, h as i32);
        assert_eq!(row["dims"], serde_json::json!([fw, fh]));
        for (k, fmt) in row["formats"].as_array().unwrap().iter().enumerate() {
            let format = fmt.as_i64().unwrap() as i32;
            let channels = if format == 5 { 4 } else { 3 };
            let bytes = (0..w * h * channels)
                .map(|i| (i * 37 + 11 + 17 * k) as u8)
                .collect();
            writer.add_frame(bytes, format);
            assert_eq!(
                writer.timestamp_ms(),
                row["after_ms"][k],
                "{name} frame {k}"
            );
        }
        compare(name, "h264", writer.bitstream(), &row["h264"]);
        let mut opened = false;
        let result = writer.write_video_to("user://test.mp4".into(), |path, bytes| {
            assert_eq!(path, "user://test.mp4");
            opened = true;
            if name == "open_error" {
                return Err(std::io::Error::other("ERR_FILE_CANT_OPEN"));
            }
            assert_eq!(&bytes[4..8], b"ftyp");
            compare(name, "mp4", &bytes, &row["mp4"]);
            if name == "write_error" {
                return Err(std::io::Error::other("ERR_FILE_CANT_WRITE"));
            }
            Ok(())
        });
        assert!(opened);
        assert_eq!(
            result.err().map(|e| e.to_string()).as_deref(),
            row["error"].as_str(),
            "{name}"
        );
    }
}
