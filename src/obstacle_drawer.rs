//! Obstacle mask rasterizer and `Sprite2D` texture updater (`ObstacleDrawer`) embedded
//! in `GraphwarPlane`, encoding the `1000 x 600` obstacle mask into an `LA8` texture.

#[cfg(not(feature = "player-build"))]
#[doc(hidden)]
pub use crate::_scaffold::re_meta::obstacle_drawer::*;

/// Godot 4 `Image::Format::LA8` discriminant (`L8 = 0`, `LA8 = 1`).
pub const IMAGE_FORMAT_LA8: i64 = 1;

/// Luminance byte for solid obstacle pixels (black).
pub const OBSTACLE_LUMA: u8 = 0;

/// Luminance byte for empty pixels.
pub const EMPTY_LUMA: u8 = 0;

/// Maps an obstacle mask byte to its `LA8` alpha channel via bitwise inversion (`!mask_byte`),
/// turning solid mask byte `0` into opaque `255` and empty mask byte `255` into transparent `0`.
#[inline]
pub fn alpha_of(mask_byte: u8) -> u8 {
    !mask_byte
}

/// Center position factor placing the obstacle `Sprite2D` at half the board control size.
pub const SPRITE_POSITION_FACTOR: f32 = 0.5;

/// Horizontal canvas pixel divisor used to compute `Sprite2D` scale (`size.x / 1000.0`).
pub const SCALE_DIVISOR: f32 = 1000.0;

/// Number of bytes per `LA8` pixel (luminance + alpha).
pub const BYTES_PER_PIXEL: usize = 2;

/// Total byte count of a full `1000 x 600` `LA8` obstacle image (`1,200,000` bytes).
pub const IMAGE_BYTES: usize =
    crate::plane::CANVAS_W as usize * crate::plane::CANVAS_H as usize * BYTES_PER_PIXEL;

/// Encodes an entire obstacle mask into an `LA8` byte buffer where every pixel is `(0, !m)`.
pub fn fill_pixels(mask: &[u8], out: &mut Vec<u8>) {
    out.clear();
    out.reserve(mask.len() * BYTES_PER_PIXEL);
    for &m in mask {
        out.push(OBSTACLE_LUMA);
        out.push(alpha_of(m));
    }
}

/// Updates only the alpha channel bytes within the inclusive intersection of `rect` and the
/// `1000 x 600` canvas, leaving luminance and out-of-rect bytes untouched.
pub fn update_alpha(
    mask: &[u8],
    pixels: &mut [u8],
    rect: crate::graphwar_plane::PixelRect,
) -> usize {
    let w = crate::plane::CANVAS_W as i32;
    let h = crate::plane::CANVAS_H as i32;
    let x0 = rect.min_x.max(0);
    let x1 = rect.max_x.min(w - 1);
    let mut count = 0;
    for y in rect.min_y.max(0)..=rect.max_y.min(h - 1) {
        for x in x0..=x1 {
            let i = (y * w + x) as usize;
            pixels[2 * i + 1] = alpha_of(mask[i]);
            count += 1;
        }
    }
    count
}

/// Computes the `(position, scale)` transform for the obstacle `Sprite2D` given the board
/// control `size` and horizontal mirror flag `flip_x`.
pub fn sprite_transform(size: (f32, f32), flip_x: bool) -> ((f32, f32), (f32, f32)) {
    let k = size.0 / SCALE_DIVISOR;
    let position = (
        size.0 * SPRITE_POSITION_FACTOR,
        size.1 * SPRITE_POSITION_FACTOR,
    );
    let scale = (if flip_x { -k } else { k }, -k);
    (position, scale)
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
        if !self.initialized || px >= crate::plane::CANVAS_W || py >= crate::plane::CANVAS_H {
            return None;
        }
        let idx = (py as usize * crate::plane::CANVAS_W as usize + px as usize) * BYTES_PER_PIXEL
            + 1;
        self.pixels.get(idx).copied()
    }

    /// Runs one `ObstacleDrawer::update` step: builds the full image on first call, or updates
    /// alpha within `rect` and uploads on subsequent calls. Returns the number of pixels written.
    pub fn update_rect(
        &mut self,
        size: (f32, f32),
        mask: &[u8],
        rect: crate::graphwar_plane::PixelRect,
        flip_x: bool,
        host: &mut dyn ObstacleDrawerHost,
    ) -> usize {
        if !self.initialized {
            self.last_position = (0.0, 0.0);
            self.last_scale = (1.0, 1.0);
            fill_pixels(mask, &mut self.pixels);
            self.initialized = true;
            host.create_texture_and_sprite(
                crate::plane::CANVAS_W,
                crate::plane::CANVAS_H,
                IMAGE_FORMAT_LA8,
                &self.pixels,
            );
            return mask.len();
        }
        let updated = update_alpha(mask, &mut self.pixels, rect);
        self.upload(size, flip_x, host);
        updated
    }

    fn upload(&mut self, size: (f32, f32), flip_x: bool, host: &mut dyn ObstacleDrawerHost) {
        let (position, scale) = sprite_transform(size, flip_x);
        self.last_position = position;
        self.last_scale = scale;
        host.update_texture_and_sprite(
            crate::plane::CANVAS_W,
            crate::plane::CANVAS_H,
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
        rect: crate::graphwar_plane::PixelRect,
        flip_x: bool,
        host: &mut dyn ObstacleDrawerHost,
    ) -> usize {
        if !self.initialized {
            return self.update_rect(size, &table.get_image(), rect, flip_x, host);
        }
        let updated = update_alpha(&table.data.lock().unwrap().cells, &mut self.pixels, rect);
        self.upload(size, flip_x, host);
        updated
    }
}

#[cfg(feature = "gdext-bindings")]
mod live {
    use godot::classes::image::Format;
    use godot::classes::{Control, Image, ImageTexture, Sprite2D};
    use godot::prelude::*;

    use crate::graphwar_game_client::GraphwarGameClient;
    use crate::graphwar_obstacle_manager::GraphwarObstacleManager;
    use std::cell::RefCell;
    use std::rc::Rc;
    use crate::graphwar_plane::PixelRect;
    use crate::obstacle_drawer::{self as od, sprite_transform};
    #[cfg(all(test, not(feature = "player-build")))]
    use crate::obstacle_drawer::{
        alpha_of, fill_pixels, BYTES_PER_PIXEL, EMPTY_LUMA, IMAGE_BYTES, IMAGE_FORMAT_LA8,
        OBSTACLE_LUMA,
    };
    #[cfg(all(test, not(feature = "player-build")))]
    use crate::plane::EMPTY;
    use crate::plane::{CANVAS_H, CANVAS_W};

    pub const IMAGE_FORMAT: Format = Format::LA8;

    /// Obstacle texture, `Sprite2D`, and backing `LA8` byte buffer embedded in `GraphwarPlane`.
    pub struct ObstacleDrawer {
        pub(crate) texture: Option<Gd<ImageTexture>>,
        pub(crate) sprite: Option<Gd<Sprite2D>>,
        pub(crate) pixels: PackedByteArray,
        pub(crate) image: Gd<Image>,
    }

    impl ObstacleDrawer {
        #[allow(deprecated)] // Image::create matches the Godot 4 binding call used by the game.
        pub(crate) fn new() -> Self {
            let pixels = PackedByteArray::new();
            let image = Image::create(CANVAS_W as i32, CANVAS_H as i32, false, IMAGE_FORMAT)
                .expect("ObstacleDrawer: create initial LA8 image");
            Self {
                texture: None,
                sprite: None,
                pixels,
                image,
            }
        }

        /// Builds the initial `ImageTexture` and child `Sprite2D` on first call, or updates the
        /// `Sprite2D` transform and uploads modified alpha bytes within `rect` on subsequent calls.
        pub(crate) fn update(
            &mut self,
            plane: &mut Gd<Control>,
            client: &GraphwarGameClient,
            rect: PixelRect,
            flip_x: bool,
        ) -> bool {
            self.update_with(plane, rect, flip_x, || client.get_module::<GraphwarObstacleManager>())
        }

        pub(crate) fn update_with(
            &mut self,
            plane: &mut Gd<Control>,
            rect: PixelRect,
            flip_x: bool,
            obstacles: impl FnOnce() -> Rc<RefCell<GraphwarObstacleManager>>,
        ) -> bool {
            if let Some(texture) = self.texture.as_mut() {
                if let Some(sprite) = self.sprite.as_mut() {
                    let size = plane.get_size();
                    let (position, _) = sprite_transform((size.x, size.y), flip_x);
                    sprite.set_position(Vector2::new(position.0, position.1));
                    let size = plane.get_size();
                    let (_, scale) = sprite_transform((size.x, size.y), flip_x);
                    sprite.set_scale(Vector2::new(scale.0, scale.1));
                }
                let manager = obstacles();
                let manager = manager.borrow();
                let mask = manager.data.lock().expect("obstacle data mutex poisoned");
                od::update_alpha(&mask.cells, self.pixels.as_mut_slice(), rect);
                let image = Image::create_from_data(
                    CANVAS_W as i32,
                    CANVAS_H as i32,
                    false,
                    IMAGE_FORMAT,
                    &self.pixels,
                )
                .unwrap();
                texture.update(&image);
            } else {
                let manager = obstacles();
                let manager = manager.borrow();
                let mask = manager.get_image();
                self.pixels.resize(mask.len() * od::BYTES_PER_PIXEL);
                for (pixel, cell) in self.pixels.as_mut_slice().chunks_exact_mut(2).zip(mask) {
                    pixel.copy_from_slice(&[od::OBSTACLE_LUMA, od::alpha_of(cell)]);
                }
                self.image = Image::create_from_data(
                    CANVAS_W as i32,
                    CANVAS_H as i32,
                    false,
                    IMAGE_FORMAT,
                    &self.pixels,
                )
                .unwrap();
                self.texture = ImageTexture::create_from_image(&self.image);
                let Some(texture) = self.texture.as_ref() else {
                    return false;
                };
                let sprite = self.sprite.insert(Sprite2D::new_alloc());
                sprite.set_texture(texture);
                plane.add_child(&*sprite);
            }
            true
        }
    }

    #[cfg(all(test, not(feature = "player-build")))]
    mod tests {
        include!("../re/scaffold/unit_tests/obstacle_drawer__d1_tests.rs");
    }
}

#[cfg(feature = "gdext-bindings")]
pub use live::*;
