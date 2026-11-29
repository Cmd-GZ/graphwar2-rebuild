//! Original Graphwar video exporter: OpenH264 Annex B frames muxed into MP4.
//!
//! Observed in Windows graphwarrust.dll SHA256
//! ab490af6686122487656966997c4bae396098dd18fb4af67213d4f5236b69fb8:
//! `new` RVA 0x343f0; `add_frame` 0x34640; `write_video` 0x33e20.
//! The earlier Linux anchors are 0x4f0bb0 / 0x4f0e20 / 0x4f0610.
//!
//! The original embeds openh264 0.6.1 source paths and minimp4.rs checkout
//! f528d5d (full revision f528d5dba523f926b575c1f1f60274233890d0c7).
//! Original WelsGetCodecVersionEx (0x1382c10, data 0x15ae360) reports Cisco
//! 2.4.1/2401. The selected sys2 0.6.0 ships that version; the original sys2 crate
//! release is unknown. Matching versions does not establish bitstream parity.
//! These dependencies perform real encoding and muxing here. OpenH264 is
//! BSD-2-Clause; minimp4's Rust binding is MPL-2.0; their upstream notices remain
//! with the dependencies. No external encoder executable is used.
//!
//! Width/height round up to even. Odd edges are padded black before RGB(A) to
//! YUV420 conversion. `flag=false` encodes once, advancing Timestamp by 16 ms;
//! `flag=true` encodes the same image 30 times, advancing by 500 ms each time
//! (0x34458..0x3446e, 0x34798..0x34834). The MP4 clock is independently 60 FPS
//! (0x33efe), including summary exports. The bool is not an encoder quality flag.
//!
//! The muxer's `init_video` receives "Graphwar Clip" (RVA 0x14c9670). At this
//! upstream revision that argument is retained internally, but it does not set
//! MP4 track metadata; the native muxer supplies its own handler name. We retain
//! the original call rather than inventing additional metadata.
//!
//! The original Godot caller creates the Pictures/Graphwar directory and passes
//! a filename. This module accepts filesystem paths; the Godot adapter handles
//! `user://` and `res://`. Returned metadata is produced only after actual I/O.

use std::fmt;
use std::io::Cursor;

use openh264::encoder::{Encoder, FrameType};
use openh264::formats::{RgbSliceU8, RgbaSliceU8, YUVBuffer};
use openh264::Timestamp;

pub const TRACK_NAME: &str = "Graphwar Clip";
pub const FPS: u32 = 60;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum FrameFormat {
    Rgb,
    Rgba,
}

impl FrameFormat {
    pub const fn bytes_per_pixel(self) -> usize {
        match self {
            Self::Rgb => 3,
            Self::Rgba => 4,
        }
    }
}

/// Metadata for an encoder invocation. Raw screenshots are not retained after
/// conversion; keeping a whole clip's uncompressed pixels would exhaust memory.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Frame {
    pub format: FrameFormat,
    pub width: usize,
    pub height: usize,
    pub timestamp_ms: u64,
    /// false when the original default OpenH264 frame-skip setting emits no frame.
    pub encoded: bool,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum FrameError {
    SizeMismatch,
    Empty,
    Encode(String),
}

impl fmt::Display for FrameError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::SizeMismatch => f.write_str("image size or pixel count changed during recording"),
            Self::Empty => f.write_str("cannot encode an empty image"),
            Self::Encode(message) => write!(f, "OpenH264 encoding failed: {message}"),
        }
    }
}

impl std::error::Error for FrameError {}

#[derive(Debug)]
pub enum VideoError {
    InvalidDimensions,
    NoFrames,
    Codec(String),
    Io(std::io::Error),
}

impl fmt::Display for VideoError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::InvalidDimensions => {
                f.write_str("video dimensions must be positive and representable")
            }
            Self::NoFrames => f.write_str("no video frames have been encoded"),
            Self::Codec(message) => write!(f, "OpenH264 initialization failed: {message}"),
            Self::Io(error) => write!(f, "cannot write video: {error}"),
        }
    }
}

impl std::error::Error for VideoError {}

/// Receipt for a real MP4 write, including the original encoder timestamps.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Mp4Job {
    pub path: String,
    pub width: i32,
    pub height: i32,
    pub fps: u32,
    pub track_name: &'static str,
    /// Actual video frames emitted into Annex B (skipped invocations excluded).
    pub frame_count: usize,
    pub encoding_attempts: usize,
    /// Every original encode_at timestamp, including skipped invocations.
    pub timestamps_ms: Vec<u64>,
    pub encoded_timestamps_ms: Vec<u64>,
}

pub struct GraphwarVideoWriter {
    pub width: i32,
    pub height: i32,
    pub frame_width: i32,
    pub frame_height: i32,
    /// true = summary: 30 encodes per checkpoint image, 500 ms timestamp steps.
    pub flag: bool,
    encoder: Encoder,
    yuv: YUVBuffer,
    padding: Vec<u8>,
    bitstream: Vec<u8>,
    frames: Vec<Frame>,
    next_timestamp_ms: u64,
}

impl GraphwarVideoWriter {
    pub fn new(width: i32, height: i32, flag: bool) -> Self {
        Self::try_new(width, height, flag).expect("cannot initialize GraphwarVideoWriter")
    }

    /// Fallible entry for the Godot/FFI boundary; the original constructor unwraps.
    pub fn try_new(width: i32, height: i32, flag: bool) -> Result<Self, VideoError> {
        // OpenH264 0.6.1 Encoder::reinit rejects dimensions above 3840x2160.
        // Check before allocating the RGB/YUV buffers at this public boundary.
        if width <= 0 || height <= 0 || width > 3840 || height > 2160 {
            return Err(VideoError::InvalidDimensions);
        }
        let (frame_width, frame_height) = Self::even_dims(width, height);
        let encoder = Encoder::new().map_err(|error| VideoError::Codec(error.to_string()))?;
        Ok(Self {
            width,
            height,
            frame_width,
            frame_height,
            flag,
            encoder,
            yuv: YUVBuffer::new(frame_width as usize, frame_height as usize),
            padding: Vec::new(),
            bitstream: Vec::new(),
            frames: Vec::new(),
            next_timestamp_ms: 0,
        })
    }

    pub fn even_dims(width: i32, height: i32) -> (i32, i32) {
        (width + (width & 1), height + (height & 1))
    }

    /// Number of successful encoder invocations, including summary repetitions.
    pub fn len(&self) -> usize {
        self.frames.len()
    }

    pub fn is_empty(&self) -> bool {
        self.frames.is_empty()
    }

    pub fn frames(&self) -> &[Frame] {
        &self.frames
    }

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
        let channels = format.bytes_per_pixel();
        if width != self.width as usize
            || height != self.height as usize
            || width
                .checked_mul(height)
                .and_then(|n| n.checked_mul(channels))
                != Some(pixels.len())
        {
            return Err(FrameError::SizeMismatch);
        }
        let encoded_width = self.frame_width as usize;
        let encoded_height = self.frame_height as usize;
        let source = if width == encoded_width && height == encoded_height {
            pixels
        } else {
            self.padding
                .resize(encoded_width * encoded_height * channels, 0);
            self.padding.fill(0);
            let row_len = width * channels;
            for row in 0..height {
                let destination = row * encoded_width * channels;
                self.padding[destination..destination + row_len]
                    .copy_from_slice(&pixels[row * row_len..(row + 1) * row_len]);
            }
            self.padding.as_slice()
        };
        let dimensions = (encoded_width, encoded_height);
        match format {
            FrameFormat::Rgb => self.yuv.read_rgb(RgbSliceU8::new(source, dimensions)),
            FrameFormat::Rgba => self.yuv.read_rgb(RgbaSliceU8::new(source, dimensions)),
        }
        let (repetitions, step_ms) = if self.flag { (30, 500) } else { (1, 16) };
        for _ in 0..repetitions {
            let packet = self
                .encoder
                .encode_at(&self.yuv, Timestamp::from_millis(self.next_timestamp_ms))
                .map_err(|error| FrameError::Encode(error.to_string()))?;
            let encoded = matches!(
                packet.frame_type(),
                FrameType::IDR | FrameType::I | FrameType::P | FrameType::IPMixed
            );
            packet.write_vec(&mut self.bitstream);
            self.frames.push(Frame {
                format,
                width,
                height,
                timestamp_ms: self.next_timestamp_ms,
                encoded,
            });
            self.next_timestamp_ms += step_ms;
        }
        Ok(())
    }

    /// Actual minimp4 container bytes, finalized before returning.
    pub fn encode_mp4(&self) -> Result<Vec<u8>, VideoError> {
        if self.bitstream.is_empty() {
            return Err(VideoError::NoFrames);
        }
        let mut output = Cursor::new(Vec::new());
        {
            let mut muxer = minimp4::Mp4Muxer::new(&mut output);
            muxer.init_video(self.frame_width, self.frame_height, false, TRACK_NAME);
            muxer.write_video_with_fps(&self.bitstream, FPS);
            muxer.close();
        }
        Ok(output.into_inner())
    }

    /// Encode/mux all collected frames and write a playable MP4 to a real path.
    /// A receipt is returned only after the filesystem write succeeds.
    pub fn write_video(&self, path: &str) -> Result<Mp4Job, VideoError> {
        let bytes = self.encode_mp4()?;
        std::fs::write(path, bytes).map_err(VideoError::Io)?;
        Ok(Mp4Job {
            path: path.to_string(),
            width: self.frame_width,
            height: self.frame_height,
            fps: FPS,
            track_name: TRACK_NAME,
            frame_count: self.frames.iter().filter(|frame| frame.encoded).count(),
            encoding_attempts: self.frames.len(),
            timestamps_ms: self.frames.iter().map(|frame| frame.timestamp_ms).collect(),
            encoded_timestamps_ms: self
                .frames
                .iter()
                .filter(|frame| frame.encoded)
                .map(|frame| frame.timestamp_ms)
                .collect(),
        })
    }
}
