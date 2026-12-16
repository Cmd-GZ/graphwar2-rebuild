//! H.264/MP4 replay clip and summary video exporter.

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
    // Field declaration order preserves drop order: close the encoder before freeing stream and YUV buffers.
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
    /// Creates a video writer for full-rate clips (`summary = false`) or turn-summary slides (`summary = true`).
    pub fn new(width: i32, height: i32, summary: bool) -> Result<Self, FrameError> {
        if width <= 0 || height <= 0 {
            return Err(FrameError::Empty);
        }
        // Reject dimensions that overflow when rounded up to even YUV420 sizes.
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

    /// Pads odd-sized frames with a zeroed right column and/or bottom row to satisfy YUV420 alignment.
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

    /// Converts a frame to YUV and encodes it into the Annex-B buffer.
    /// Failed encode attempts skip writing and leave the timestamp unchanged.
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
        // Summary mode encodes each captured frame 30 times while muxing at 60 FPS.
        for _ in 0..if self.summary { 30 } else { 1 } {
            if let Ok(bits) = self.encoder.encode_at(&self.yuv, self.timestamp) {
                bits.write_vec(&mut self.stream);
                self.timestamp = self.timestamp + self.duration;
            }
        }
        Ok(())
    }

    /// Muxes the accumulated H.264 stream into an in-memory MP4 container and flushes it via `store`.
    pub fn write_video(
        &self,
        path: &str,
        store: impl FnOnce(&str, &[u8]) -> Result<(), String>,
    ) -> Result<(), String> {
        let mut cursor = Cursor::new(Vec::new());
        {
            // Keep `muxer` pinned in place until `close` finishes writing container headers.
            let mut muxer = Mp4Muxer::new(&mut cursor);
            muxer.init_video(self.frame_width, self.frame_height, false, TRACK_NAME);
            muxer.write_video_with_fps(&self.stream, FPS);
            muxer.close();
        }
        store(path, cursor.get_ref())
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_video_writer.rs"]
mod tests;
