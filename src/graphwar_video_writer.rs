//! H.264/MP4 replay clip and summary video exporter.

use minimp4::Mp4Muxer;
use openh264::encoder::Encoder;
use openh264::formats::{RgbSliceU8, RgbaSliceU8, YUVBuffer};
use openh264::Timestamp;
use std::io::{self, Cursor, Read};
use std::time::Duration;

pub const TRACK_NAME: &str = "Graphwar Clip";
pub const FPS: u32 = 60;

pub struct GraphwarVideoWriter {
    // Field declaration order preserves drop order: close the encoder before freeing stream and YUV buffers.
    encoder: Encoder,
    stream: Vec<u8>,
    yuv: YUVBuffer,
    duration: Duration,
    timestamp: Timestamp,
    width: i32,
    height: i32,
    frame_width: u32,
    frame_height: u32,
    summary: bool,
}

impl GraphwarVideoWriter {
    /// Builds the encoder for a viewport image, padding odd dimensions for YUV420.
    pub fn new(width: i32, height: i32, summary: bool) -> Self {
        let (frame_width, frame_height) = Self::even_dims(width, height);
        let interval = if summary { 0.5 } else { 1.0 / f64::from(FPS) };
        let duration = Duration::from_secs_f64(interval);
        let encoder = Encoder::new().unwrap();
        Self {
            encoder,
            stream: Vec::new(),
            yuv: YUVBuffer::new(frame_width as u32 as usize, frame_height as u32 as usize),
            duration,
            timestamp: Timestamp::ZERO,
            width,
            height,
            frame_width: frame_width as u32,
            frame_height: frame_height as u32,
            summary,
        }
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

    fn padded(&self, mut pixels: Vec<u8>, format: i32) -> (Vec<u8>, (usize, usize)) {
        let mut width = self.width as u32 as usize;
        let mut height = self.height as u32 as usize;
        if width % 2 != 0 || height % 2 != 0 {
            let channels = if format == 5 { 4 } else { 3 };
            let mut padded = Vec::new();
            if width % 2 != 0 {
                let stride = width * channels;
                for row in 0..height {
                    for i in 0..stride {
                        padded.push(pixels[row * stride + i]);
                    }
                    for _ in 0..channels {
                        padded.push(0);
                    }
                }
                width += 1;
            } else {
                padded = pixels;
            }
            if height % 2 != 0 {
                for _ in 0..width {
                    for _ in 0..channels {
                        padded.push(0);
                    }
                }
                height += 1;
            }
            pixels = padded;
        }
        (pixels, (width, height))
    }

    /// Takes ownership of the image data and uses the recording's original dimensions.
    pub fn add_frame(&mut self, pixels: Vec<u8>, format: i32) {
        let (data, dims) = self.padded(pixels, format);
        match format {
            4 => self.yuv.read_rgb(RgbSliceU8::new(&data, dims)),
            5 => self.yuv.read_rgb(RgbaSliceU8::new(&data, dims)),
            _ => return,
        }
        // Summary mode encodes each captured frame 30 times while muxing at 60 FPS.
        for _ in 0..if self.summary { 30 } else { 1 } {
            if let Ok(bits) = self.encoder.encode_at(&self.yuv, self.timestamp) {
                bits.write_vec(&mut self.stream);
                self.timestamp = self.timestamp + self.duration;
            }
        }
    }

    #[cfg(feature = "gdext-bindings")]
    pub fn write_video(&self, path: String) -> io::Result<()> {
        use godot::builtin::PackedByteArray;
        use godot::classes::{file_access::ModeFlags, FileAccess};
        use godot::global::Error;

        self.write_video_to(path, |path, data| {
            if let Some(mut file) = FileAccess::open(path, ModeFlags::WRITE) {
                let packed: PackedByteArray = data.into_iter().collect();
                file.store_buffer(&packed);
                let error = file.get_error();
                if error != Error::OK {
                    return Err(io::Error::other(format!("{error:?}")));
                }
            }
            let error = FileAccess::get_open_error();
            if error != Error::OK {
                return Err(io::Error::other(format!("{error:?}")));
            }
            Ok(())
        })
    }

    #[inline]
    pub fn write_video_to(
        &self,
        path: String,
        store: impl FnOnce(&String, Vec<u8>) -> io::Result<()>,
    ) -> io::Result<()> {
        let mut cursor = Cursor::new(Vec::new());
        let mut muxer = Mp4Muxer::new(&mut cursor);
        muxer.init_video(
            self.frame_width.try_into().unwrap(),
            self.frame_height.try_into().unwrap(),
            false,
            TRACK_NAME,
        );
        muxer.write_video_with_fps(&self.stream, FPS);
        muxer.close();
        cursor.set_position(0);
        let mut data = Vec::new();
        cursor.read_to_end(&mut data)?;
        store(&path, data)
    }
}

#[cfg(all(test, not(feature = "player-build")))]
#[path = "../re/scaffold/unit_tests/graphwar_video_writer.rs"]
mod tests;
