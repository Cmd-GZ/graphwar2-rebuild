    use super::*;
    use openh264::formats::YUVSource;

    #[test]
    fn duration_padding_and_yuv_match_linux_before_encoding() {
        for line in include_str!("../../fixtures/video_writer_truth.jsonl").lines() {
            let row: serde_json::Value = serde_json::from_str(line).unwrap();
            let w = row["width"].as_u64().unwrap() as usize;
            let h = row["height"].as_u64().unwrap() as usize;
            let mut writer =
                GraphwarVideoWriter::new(w as i32, h as i32, row["summary"].as_bool().unwrap());
            assert_eq!(writer.duration.as_nanos() as u64, row["duration_ns"]);
            for (i, fmt) in row["formats"].as_array().unwrap().iter().enumerate() {
                let format = fmt.as_i64().unwrap() as i32;
                let channels = if format == 5 { 4 } else { 3 };
                let pixels: Vec<_> = (0..w * h * channels)
                    .map(|n| (n * 37 + 11 + i * 17) as u8)
                    .collect();
                if !matches!(format, 4 | 5) {
                    assert!(row["encode_at"].as_array().unwrap().is_empty());
                    writer.add_frame(pixels, format);
                    assert_eq!(writer.timestamp_ms(), row["after_ms"][i]);
                    continue;
                }
                let (padded, (fw, fh)) = writer.padded(pixels.clone(), format);
                assert_eq!(row["dims"], serde_json::json!([fw, fh]));
                let mut crc = flate2::Crc::new();
                crc.update(&padded);
                assert_eq!(padded.len(), row["padded"][i][2]);
                assert_eq!(crc.sum(), row["padded"][i][3]);
                writer.add_frame(pixels, format);
                let mut yuv = flate2::Crc::new();
                yuv.update(writer.yuv.y());
                yuv.update(writer.yuv.u());
                yuv.update(writer.yuv.v());
                assert_eq!(yuv.sum(), row["yuv"][i][1]);
            }
        }
    }
