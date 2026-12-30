use crate::graphwar_plane::{CANVAS_H, CANVAS_W};
use crate::obstacle_drawer::{
    OBSTACLE_LUMA, ObstacleUpdateData, alpha_of, sprite_transform, update_alpha,
};
use std::ops::{Index, IndexMut};

impl ObstacleUpdateData {
    /// Horizontal endpoint distance. A nonempty inclusive span covers one more pixel.
    pub const fn width(self) -> i32 {
        self.max_x.wrapping_sub(self.min_x)
    }
    /// Vertical endpoint distance, before clipping.
    pub const fn height(self) -> i32 {
        self.max_y.wrapping_sub(self.min_y)
    }
}

pub const IMAGE_FORMAT_LA8: i64 = 1;

/// Number of bytes per `LA8` pixel (luminance + alpha).
pub const BYTES_PER_PIXEL: usize = 2;

/// Total byte count of a full `1000 x 600` `LA8` obstacle image (`1,200,000` bytes).
pub const IMAGE_BYTES: usize = CANVAS_W as usize * CANVAS_H as usize * BYTES_PER_PIXEL;

/// Encodes an entire obstacle mask into an `LA8` byte buffer where every pixel is `(0, !m)`.
pub fn fill_pixels(mask: &[u8], out: &mut Vec<u8>) {
    out.clear();
    out.reserve(mask.len() * BYTES_PER_PIXEL);
    for &m in mask {
        out.push(OBSTACLE_LUMA);
        out.push(alpha_of(m));
    }
}

/// Count actual mutable pixel lookups without instrumenting the player's inner loop.
struct Writes<'a> {
    bytes: &'a mut [u8],
    count: usize,
}

impl Index<usize> for Writes<'_> {
    type Output = u8;

    fn index(&self, index: usize) -> &u8 {
        &self.bytes[index]
    }
}

impl IndexMut<usize> for Writes<'_> {
    fn index_mut(&mut self, index: usize) -> &mut u8 {
        self.count += 1;
        &mut self.bytes[index]
    }
}

fn count_updates(mask: &[u8], bytes: &mut [u8], rect: &ObstacleUpdateData) -> usize {
    let mut pixels = Writes { bytes, count: 0 };
    update_alpha(mask, &mut pixels, rect);
    pixels.count
}

/// Host abstraction bridging [`ObstacleDrawerCore`] to Godot texture/sprite APIs or test recorders.
pub trait ObstacleDrawerHost {
    /// Initial upload: creates the `Image`, `ImageTexture`, and child `Sprite2D` on the plane.
    fn create_texture_and_sprite(
        &mut self,
        width: u32,
        height: u32,
        format_la8: i64,
        pixels: &[u8],
    );

    /// Subsequent update: updates the `Sprite2D` transform and uploads modified `LA8` pixels.
    fn update_texture_and_sprite(
        &mut self,
        width: u32,
        height: u32,
        format_la8: i64,
        pixels: &[u8],
        position: (f32, f32),
        scale: (f32, f32),
    );
}

/// Engine-independent `LA8` pixel buffer and transform state for `ObstacleDrawer`.
#[derive(Clone, Debug, Default)]
pub struct ObstacleDrawerCore {
    initialized: bool,
    pixels: Vec<u8>,
    last_position: (f32, f32),
    last_scale: (f32, f32),
}

impl ObstacleDrawerCore {
    /// Creates an uninitialized [`ObstacleDrawerCore`].
    pub fn new() -> Self {
        Self::default()
    }

    /// Returns whether the initial texture and `Sprite2D` have been created.
    pub fn is_initialized(&self) -> bool {
        self.initialized
    }

    /// Returns the CPU-side `LA8` pixel buffer (`1,200,000` bytes once initialized).
    pub fn pixels(&self) -> &[u8] {
        &self.pixels
    }

    /// Returns the most recently synchronized `(position, scale)` transform.
    pub fn last_transform(&self) -> ((f32, f32), (f32, f32)) {
        (self.last_position, self.last_scale)
    }

    /// Reads the alpha byte at canvas coordinates `(px, py)`, or `None` if uninitialized or out of bounds.
    pub fn pixel_alpha(&self, px: u32, py: u32) -> Option<u8> {
        if !self.initialized || px >= CANVAS_W || py >= CANVAS_H {
            return None;
        }
        let idx = (py as usize * CANVAS_W as usize + px as usize) * BYTES_PER_PIXEL + 1;
        self.pixels.get(idx).copied()
    }

    /// Runs one `ObstacleDrawer::update` step: builds the full image on first call, or updates
    /// alpha within `rect` and uploads on subsequent calls. Returns the number of pixels written.
    pub fn update_rect(
        &mut self,
        size: (f32, f32),
        mask: &[u8],
        rect: ObstacleUpdateData,
        flip_x: bool,
        host: &mut dyn ObstacleDrawerHost,
    ) -> usize {
        if !self.initialized {
            self.last_position = (0.0, 0.0);
            self.last_scale = (1.0, 1.0);
            fill_pixels(mask, &mut self.pixels);
            self.initialized = true;
            host.create_texture_and_sprite(
                CANVAS_W,
                CANVAS_H,
                IMAGE_FORMAT_LA8,
                &self.pixels,
            );
            return mask.len();
        }
        let updated = count_updates(mask, &mut self.pixels, &rect);
        self.upload(size, flip_x, host);
        updated
    }

    fn upload(&mut self, size: (f32, f32), flip_x: bool, host: &mut dyn ObstacleDrawerHost) {
        let (position, scale) = sprite_transform(size, size.0, flip_x);
        self.last_position = position;
        self.last_scale = scale;
        host.update_texture_and_sprite(
            CANVAS_W,
            CANVAS_H,
            IMAGE_FORMAT_LA8,
            &self.pixels,
            position,
            scale,
        );
    }

    /// Reads the obstacle mask directly from `GraphwarObstacleManager` and refreshes `rect`.
    pub fn update_from_table(
        &mut self,
        size: (f32, f32),
        table: &crate::graphwar_obstacle_manager::GraphwarObstacleManager,
        rect: ObstacleUpdateData,
        flip_x: bool,
        host: &mut dyn ObstacleDrawerHost,
    ) -> usize {
        if !self.initialized {
            return self.update_rect(size, &table.get_image(), rect, flip_x, host);
        }
        let data = table.get_data();
        let mask = data.lock().unwrap();
        let updated = count_updates(&mask.cells, &mut self.pixels, &rect);
        self.upload(size, flip_x, host);
        updated
    }
}
