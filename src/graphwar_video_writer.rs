//! 回放导出。Linux 2.0.60 的三个入口在 Android 上也有同名函数。
//!
//! | 方法 | Linux x86_64 | Android arm64 | 原始行号 |
//! |---|---|---|---|
//! | `new` | `0x4f0bb0` | `0x449964` | 61 |
//! | `add_frame` | `0x4f0e20` | `0x449b74` | 125 |
//! | `write_video` | `0x4f0610` | `0x4494e4` | 154 |
//!
//! 〔观测〕编码器、色彩转换、时间戳和 MP4 的调用链见 `tools/video_writer_oracle.py`。
//! 〔逐位〕原版 Linux 与本机输出的比较限于合成像素样本。Godot 文件系统交给调用方。

use minimp4::Mp4Muxer;
use openh264::encoder::Encoder;
use openh264::formats::{RgbSliceU8, RgbaSliceU8, YUVBuffer};
use openh264::Timestamp;
use std::borrow::Cow;
use std::io::Cursor;
use std::time::Duration;

pub const TRACK_NAME: &str = "Graphwar Clip";
pub const FPS: u32 = 60;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FrameFormat {
    Rgb = 4,
    Rgba = 5,
}

impl FrameFormat {
    pub fn from_godot(format: i32) -> Option<Self> {
        match format {
            4 => Some(Self::Rgb),
            5 => Some(Self::Rgba),
            _ => None,
        }
    }

    pub const fn bytes_per_pixel(self) -> usize {
        match self {
            Self::Rgb => 3,
            Self::Rgba => 4,
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FrameError {
    Empty,
    SizeMismatch,
    Encoder,
}

pub struct GraphwarVideoWriter {
    // 〔观测〕Linux 0x3b7860 先关闭编码器，再释放 Annex-B 与 YUV。
    // Rust 按字段声明顺序析构。原版三个字段的物理偏移依次为 +0x40、+0、+0x18。
    encoder: Encoder,
    stream: Vec<u8>,
    yuv: YUVBuffer,
    duration: Duration,
    timestamp: Timestamp,
    width: i32,
    height: i32,
    frame_width: i32,
    frame_height: i32,
    summary: bool,
}

impl GraphwarVideoWriter {
    /// `0x4f0bb0`。第三个参数来自普通片段和摘要两个按键分支。
    pub fn new(width: i32, height: i32, summary: bool) -> Result<Self, FrameError> {
        if width <= 0 || height <= 0 {
            return Err(FrameError::Empty);
        }
        // 对视口以外的错误尺寸提前返回，避免取偶溢出或将负数转换为 usize。
        let (frame_width, frame_height) = Self::even_dims(width, height);
        if frame_width <= 0 || frame_height <= 0 {
            return Err(FrameError::SizeMismatch);
        }
        let encoder = Encoder::new().map_err(|_| FrameError::Encoder)?;
        Ok(Self {
            encoder,
            stream: Vec::new(),
            yuv: YUVBuffer::new(frame_width as usize, frame_height as usize),
            duration: if summary {
                Duration::from_millis(500)
            } else {
                Duration::from_secs_f64(1.0 / f64::from(FPS))
            },
            timestamp: Timestamp::ZERO,
            width,
            height,
            frame_width,
            frame_height,
            summary,
        })
    }

    pub fn even_dims(w: i32, h: i32) -> (i32, i32) {
        (w.wrapping_add(w & 1), h.wrapping_add(h & 1))
    }

    pub fn timestamp_ms(&self) -> u64 {
        self.timestamp.as_millis()
    }

    pub fn bitstream(&self) -> &[u8] {
        &self.stream
    }

    /// `0x4f10a3..0x4f12e7`。奇数宽度每行右侧补一个全零像素，奇数高度底部补一行。
    fn padded<'a>(
        &self,
        format: FrameFormat,
        pixels: &'a [u8],
    ) -> Result<Cow<'a, [u8]>, FrameError> {
        let stride = self.width as usize * format.bytes_per_pixel();
        if stride.checked_mul(self.height as usize) != Some(pixels.len()) {
            return Err(FrameError::SizeMismatch);
        }
        if self.frame_width == self.width && self.frame_height == self.height {
            return Ok(Cow::Borrowed(pixels));
        }
        let padded_stride = self.frame_width as usize * format.bytes_per_pixel();
        let mut padded = vec![0; padded_stride * self.frame_height as usize];
        for (dst, src) in padded
            .chunks_exact_mut(padded_stride)
            .zip(pixels.chunks_exact(stride))
        {
            dst[..stride].copy_from_slice(src);
        }
        Ok(Cow::Owned(padded))
    }

    /// `0x4f0e20`。遇到编码失败该次不写入，也不推进时间戳。摘要仍尝试后面的次数。
    pub fn add_frame(
        &mut self,
        format: FrameFormat,
        width: usize,
        height: usize,
        pixels: &[u8],
    ) -> Result<(), FrameError> {
        if width == 0 || height == 0 {
            return Err(FrameError::Empty);
        }
        if (width, height) != (self.width as usize, self.height as usize) {
            return Err(FrameError::SizeMismatch);
        }
        let data = self.padded(format, pixels)?;
        let dims = (self.frame_width as usize, self.frame_height as usize);
        match format {
            FrameFormat::Rgb => self.yuv.read_rgb(RgbSliceU8::new(&data, dims)),
            FrameFormat::Rgba => self.yuv.read_rgb(RgbaSliceU8::new(&data, dims)),
        }
        // `0x4f0f76` 分派。30 次 encode_at 与封装器的 60 fps 是两套独立参数。
        for _ in 0..if self.summary { 30 } else { 1 } {
            if let Ok(bits) = self.encoder.encode_at(&self.yuv, self.timestamp) {
                bits.write_vec(&mut self.stream);
                self.timestamp = self.timestamp + self.duration;
            }
        }
        Ok(())
    }

    /// `0x4f0610`。全部封装完成后才打开文件，交给 Godot 一次写入。
    /// 空码流也会走到 `MP4E_close` 和 `FileAccess::open`。
    pub fn write_video(
        &self,
        path: &str,
        store: impl FnOnce(&str, &[u8]) -> Result<(), String>,
    ) -> Result<(), String> {
        let mut cursor = Cursor::new(Vec::new());
        {
            // init_video 把 muxer 的地址交给回调。到 close 前保持原位。
            let mut muxer = Mp4Muxer::new(&mut cursor);
            muxer.init_video(self.frame_width, self.frame_height, false, TRACK_NAME);
            muxer.write_video_with_fps(&self.stream, FPS);
            muxer.close();
        }
        store(path, cursor.get_ref())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use openh264::formats::YUVSource;

    #[test]
    fn duration_padding_and_yuv_match_linux_before_encoding() {
        for line in include_str!("../re/fixtures/video_writer_truth.jsonl").lines() {
            let row: serde_json::Value = serde_json::from_str(line).unwrap();
            let w = row["width"].as_u64().unwrap() as usize;
            let h = row["height"].as_u64().unwrap() as usize;
            let mut writer =
                GraphwarVideoWriter::new(w as i32, h as i32, row["summary"].as_bool().unwrap())
                    .unwrap();
            assert_eq!(writer.duration.as_nanos() as u64, row["duration_ns"]);
            for (i, fmt) in row["formats"].as_array().unwrap().iter().enumerate() {
                let Some(format) = FrameFormat::from_godot(fmt.as_i64().unwrap() as i32) else {
                    assert!(row["encode_at"].as_array().unwrap().is_empty());
                    continue;
                };
                let pixels: Vec<_> = (0..w * h * format.bytes_per_pixel())
                    .map(|n| (n * 37 + 11 + i * 17) as u8)
                    .collect();
                let padded = writer.padded(format, &pixels).unwrap();
                let mut crc = flate2::Crc::new();
                crc.update(&padded);
                assert_eq!(padded.len(), row["padded"][i][2]);
                assert_eq!(crc.sum(), row["padded"][i][3]);
                writer.add_frame(format, w, h, &pixels).unwrap();
                let mut yuv = flate2::Crc::new();
                yuv.update(writer.yuv.y());
                yuv.update(writer.yuv.u());
                yuv.update(writer.yuv.v());
                assert_eq!(yuv.sum(), row["yuv"][i][1]);
            }
        }
    }
}
