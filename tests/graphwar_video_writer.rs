//! Real OpenH264/minimp4 export regression tests.
//! Original Windows RVAs new=0x343f0, add_frame=0x34640, write_video=0x33e20.
//! Container sample counts, dimensions, duration and decoded pixels are checked
//! independently in video_export.rs. Pure Rust accepts filesystem paths; Godot
//! user:// paths are resolved by the media adapter before reaching this module.
#![allow(dead_code)]

#[path = "../src/graphwar_video_writer.rs"]
mod graphwar_video_writer;

use graphwar_video_writer::*;

#[test]
fn track_is_graphwar_clip_at_60fps() {
    assert_eq!(TRACK_NAME, "Graphwar Clip");
    assert_eq!(TRACK_NAME.len(), 13, "init_video 的第 5 个参数长度立即数");
    assert_eq!(FPS, 60);
}

#[test]
fn dimensions_round_up_to_even() {
    assert_eq!(GraphwarVideoWriter::even_dims(1280, 720), (1280, 720));
    assert_eq!(GraphwarVideoWriter::even_dims(1281, 721), (1282, 722));
    // 奇数 +1，偶数不动
    for w in 0..20i32 {
        let (ew, eh) = GraphwarVideoWriter::even_dims(w, w + 1);
        assert_eq!(ew % 2, 0, "width {}", w);
        assert_eq!(eh % 2, 0, "height {}", w);
        assert!(ew >= w && ew <= w + 1);
        assert!(eh >= w + 1 && eh <= w + 2);
    }

    let vw = GraphwarVideoWriter::new(1281, 721, true);
    assert_eq!(vw.width, 1281);
    assert_eq!(vw.height, 721);
    assert_eq!(vw.frame_width, 1282);
    assert_eq!(vw.frame_height, 722);
    assert!(vw.flag);
}

#[test]
fn add_frame_validates_pixel_count() {
    let mut w = GraphwarVideoWriter::new(32, 32, false);

    assert_eq!(
        w.add_frame(FrameFormat::Rgb, 32, 32, &[0u8; 32 * 32 * 3]),
        Ok(())
    );
    assert_eq!(
        w.add_frame(FrameFormat::Rgba, 32, 32, &[0u8; 32 * 32 * 4]),
        Ok(())
    );
    assert_eq!(w.len(), 2);

    assert_eq!(
        w.add_frame(FrameFormat::Rgb, 32, 32, &[0u8; 32 * 32 * 3 - 1]),
        Err(FrameError::SizeMismatch)
    );
    assert_eq!(
        w.add_frame(FrameFormat::Rgba, 0, 4, &[]),
        Err(FrameError::Empty)
    );
    assert_eq!(w.len(), 2);

    assert_eq!(FrameFormat::Rgb.bytes_per_pixel(), 3);
    assert_eq!(FrameFormat::Rgba.bytes_per_pixel(), 4);
}

/// These exact old model inputs are now exercised against the real codec.
/// Cisco 2.4.1 rejects them with native error 5 instead of accepting dummy frames.
#[test]
fn formerly_accepted_tiny_frames_surface_the_native_encoder_error() {
    for (width, height) in [(2, 2), (4, 4), (9, 7)] {
        let mut writer = GraphwarVideoWriter::new(width, height, false);
        let pixels = vec![0; width as usize * height as usize * 3];
        match writer.add_frame(FrameFormat::Rgb, width as usize, height as usize, &pixels) {
            Err(FrameError::Encode(message)) => assert!(message.contains("Native:5"), "{message}"),
            other => panic!("expected the observed native dimension rejection, got {other:?}"),
        }
        assert!(writer.is_empty());
    }
}

#[test]
fn timestamps_step_by_one_frame() {
    let mut w = GraphwarVideoWriter::new(32, 32, false);
    for _ in 0..3 {
        w.add_frame(FrameFormat::Rgb, 32, 32, &[1u8; 32 * 32 * 3])
            .unwrap();
    }
    let ts: Vec<u64> = w.frames().iter().map(|f| f.timestamp_ms).collect();
    assert_eq!(ts, vec![0, 16, 32]);
}

#[test]
fn write_video_needs_frames() {
    let w = GraphwarVideoWriter::new(8, 8, false);
    let path = std::env::temp_dir().join(format!("gw2_empty_video_{}.mp4", std::process::id()));
    assert!(matches!(
        w.write_video(path.to_str().unwrap()),
        Err(VideoError::NoFrames)
    ));
    assert!(!path.exists());
}

#[test]
fn write_video_describes_the_muxer_input() {
    let mut w = GraphwarVideoWriter::new(33, 31, false); // -> 34 x 32
    w.add_frame(FrameFormat::Rgb, 33, 31, &[0u8; 33 * 31 * 3])
        .unwrap();
    w.add_frame(FrameFormat::Rgb, 33, 31, &[0u8; 33 * 31 * 3])
        .unwrap();

    let path = std::env::temp_dir().join(format!("gw2_writer_receipt_{}.mp4", std::process::id()));
    let job = w.write_video(path.to_str().unwrap()).unwrap();
    assert_eq!(job.path, path.to_str().unwrap());
    let actual_mp4 = std::fs::read(&path).unwrap();
    assert_eq!(&actual_mp4[4..8], b"ftyp");
    std::fs::remove_file(&path).unwrap();
    assert_eq!(job.width, 34);
    assert_eq!(job.height, 32);
    assert_eq!(job.fps, 60);
    assert_eq!(job.track_name, "Graphwar Clip");
    assert_eq!(job.frame_count, 2);
    assert_eq!(job.timestamps_ms, vec![0, 16]);
}
