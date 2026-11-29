//! Godot image/filesystem adapter, not an original game module.
//! Encoding and timestamp rules live in graphwar_video_writer; playback stays
//! with PlayScreen's public replay interface. Windows root-button evidence:
//! screenshot PNG, summary/clip MP4; Pictures/Graphwar/graphwar_<epoch seconds>.
//! Original root RVAs 0x1d1800 / 0x1d1f90, process RVA 0x1c5cb0.

use std::path::Path;
use std::time::{SystemTime, UNIX_EPOCH};

use godot::classes::{image::Format, os::SystemDir, Image, Os, ProjectSettings, RefCounted};
use godot::prelude::*;

use crate::graphwar_video_writer::{FrameFormat, GraphwarVideoWriter};

#[derive(GodotClass)]
#[class(base = RefCounted)]
pub struct GwMediaExport {
    base: Base<RefCounted>,
    writer: Option<GraphwarVideoWriter>,
    last_error: String,
}

#[godot_api]
impl IRefCounted for GwMediaExport {
    fn init(base: Base<RefCounted>) -> Self {
        Self {
            base,
            writer: None,
            last_error: String::new(),
        }
    }
}

fn output_path(path: &GString) -> Result<String, String> {
    let path = ProjectSettings::singleton()
        .globalize_path(path)
        .to_string();
    if let Some(parent) = Path::new(&path).parent() {
        std::fs::create_dir_all(parent).map_err(|error| error.to_string())?;
    }
    Ok(path)
}

fn failure(message: &str) -> VarDictionary {
    let mut result = VarDictionary::new();
    result.set("ok", false);
    result.set("error", &GString::from(message));
    result
}

#[godot_api]
impl GwMediaExport {
    #[func]
    fn media_path(extension: GString) -> GString {
        let os = Os::singleton();
        let directory = if os.get_name().to_string() == "iOS" {
            ProjectSettings::singleton()
                .globalize_path("user://graphwar_media/")
                .to_string()
        } else {
            let pictures = os
                .get_system_dir_ex(SystemDir::PICTURES)
                .shared_storage(false)
                .done();
            format!("{pictures}/Graphwar")
        };
        let epoch = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .expect("system time before Unix epoch")
            .as_secs();
        GString::from(&format!(
            "{}/graphwar_{epoch}.{extension}",
            directory.trim_end_matches('/')
        ))
    }

    #[func]
    fn start_video(&mut self, width: i32, height: i32, summary: bool) -> bool {
        self.writer = None;
        match GraphwarVideoWriter::try_new(width, height, summary) {
            Ok(writer) => {
                self.writer = Some(writer);
                self.last_error.clear();
                true
            }
            Err(error) => {
                self.last_error = error.to_string();
                false
            }
        }
    }

    #[func]
    fn add_frame(&mut self, image: Gd<Image>) -> bool {
        let format = match image.get_format() {
            Format::RGB8 => FrameFormat::Rgb,
            Format::RGBA8 => FrameFormat::Rgba,
            _ => {
                self.last_error = "video frames must use RGB8 or RGBA8 pixels".to_string();
                return false;
            }
        };
        let Some(writer) = self.writer.as_mut() else {
            self.last_error = "video recording has not started".to_string();
            return false;
        };
        let pixels = image.get_data();
        match writer.add_frame(
            format,
            image.get_width() as usize,
            image.get_height() as usize,
            pixels.as_slice(),
        ) {
            Ok(()) => true,
            Err(error) => {
                self.last_error = error.to_string();
                false
            }
        }
    }

    #[func]
    fn write_video(&mut self, path: GString) -> VarDictionary {
        let path = match output_path(&path) {
            Ok(path) => path,
            Err(error) => return failure(&error),
        };
        let Some(writer) = self.writer.take() else {
            return failure("video recording has not started");
        };
        match writer.write_video(&path) {
            Ok(receipt) => {
                let mut result = VarDictionary::new();
                result.set("ok", true);
                result.set("path", &GString::from(receipt.path.as_str()));
                result.set("width", receipt.width);
                result.set("height", receipt.height);
                result.set("fps", receipt.fps as i64);
                result.set("frames", receipt.frame_count as i64);
                result.set("encoding_attempts", receipt.encoding_attempts as i64);
                let timestamps: PackedInt64Array = receipt
                    .timestamps_ms
                    .iter()
                    .map(|timestamp| *timestamp as i64)
                    .collect();
                let encoded_timestamps: PackedInt64Array = receipt
                    .encoded_timestamps_ms
                    .iter()
                    .map(|timestamp| *timestamp as i64)
                    .collect();
                result.set("timestamps_ms", &timestamps);
                result.set("encoded_timestamps_ms", &encoded_timestamps);
                result.set("track_name", &GString::from(receipt.track_name));
                result
            }
            Err(error) => {
                self.last_error = error.to_string();
                failure(&self.last_error)
            }
        }
    }

    #[func]
    fn save_screenshot(&mut self, image: Gd<Image>, path: GString) -> VarDictionary {
        let path = match output_path(&path) {
            Ok(path) => path,
            Err(error) => return failure(&error),
        };
        let error = image.save_png(&GString::from(path.as_str()));
        if error != godot::global::Error::OK {
            self.last_error = format!("cannot save PNG: {error:?}");
            return failure(&self.last_error);
        }
        let mut result = VarDictionary::new();
        result.set("ok", true);
        result.set("path", &GString::from(path.as_str()));
        result.set("width", image.get_width());
        result.set("height", image.get_height());
        result
    }

    #[func]
    fn error(&self) -> GString {
        GString::from(self.last_error.as_str())
    }
}
