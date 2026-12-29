use crate::graphwar_plane::{CANVAS_H, CANVAS_W};
use crate::obstacle_drawer::{
    BYTES_PER_PIXEL, IMAGE_FORMAT_LA8, ObstacleUpdateData, fill_pixels, sprite_transform,
    update_alpha,
};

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
        let updated = update_alpha(mask, &mut self.pixels, &rect);
        self.upload(size, flip_x, host);
        updated
    }

    fn upload(&mut self, size: (f32, f32), flip_x: bool, host: &mut dyn ObstacleDrawerHost) {
        let (position, scale) = sprite_transform(size, flip_x);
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
        let updated = update_alpha(&mask.cells, &mut self.pixels, &rect);
        self.upload(size, flip_x, host);
        updated
    }
}
