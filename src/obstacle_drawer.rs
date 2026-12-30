//! Obstacle mask rasterizer and `Sprite2D` texture updater (`ObstacleDrawer`) embedded
//! in `GraphwarPlane`, encoding the `1000 x 600` obstacle mask into an `LA8` texture.

use crate::graphwar_plane::{CANVAS_H, CANVAS_W};

/// Dirty rectangle in pixel space stored as corner coordinates `(min_x, min_y, max_x, max_y)`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ObstacleUpdateData {
    pub min_x: i32,
    pub min_y: i32,
    pub max_x: i32,
    pub max_y: i32,
}

/// Luminance byte for solid obstacle pixels (black).
pub const OBSTACLE_LUMA: u8 = 0;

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

/// Updates only the alpha channel bytes within the inclusive intersection of `rect` and the
/// `1000 x 600` canvas, leaving luminance and out-of-rect bytes untouched.
pub fn update_alpha<P: std::ops::IndexMut<usize, Output = u8> + ?Sized>(
    mask: &[u8],
    pixels: &mut P,
    rect: &ObstacleUpdateData,
) {
    let w = CANVAS_W as i32;
    let h = CANVAS_H as i32;
    let x0 = rect.min_x.max(0);
    let x1 = rect.max_x.min(w - 1);
    for y in rect.min_y.max(0)..=rect.max_y.min(h - 1) {
        for x in x0..=x1 {
            let i = (y * w + x) as usize;
            pixels[2 * i + 1] = alpha_of(mask[i]);
        }
    }
}

/// Position uses the first size read. Scale uses the width of the second.
pub fn sprite_transform(
    size: (f32, f32),
    width: f32,
    flip_x: bool,
) -> ((f32, f32), (f32, f32)) {
    let k = width / SCALE_DIVISOR;
    let position = (
        size.0 * SPRITE_POSITION_FACTOR,
        size.1 * SPRITE_POSITION_FACTOR,
    );
    let scale = (if flip_x { -k } else { k }, -k);
    (position, scale)
}

#[cfg(feature = "gdext-bindings")]
use {
    crate::graphwar_game_client::GraphwarGameClient,
    crate::graphwar_obstacle_manager::GraphwarObstacleManager,
    godot::classes::image::Format,
    godot::classes::{Control, Image, ImageTexture, Sprite2D},
    godot::prelude::*,
};

#[cfg(feature = "gdext-bindings")]
pub const IMAGE_FORMAT: Format = Format::LA8;

#[cfg(feature = "gdext-bindings")]
/// Obstacle texture, `Sprite2D`, and backing `LA8` byte buffer embedded in `GraphwarPlane`.
pub struct ObstacleDrawer {
    pub(crate) texture: Option<Gd<ImageTexture>>,
    pub(crate) sprite: Option<Gd<Sprite2D>>,
    pub(crate) pixels: PackedByteArray,
    pub(crate) image: Gd<Image>,
}

#[cfg(feature = "gdext-bindings")]
impl ObstacleDrawer {
    #[allow(deprecated)] // Image::create matches the Godot 4 binding call used by the game.
    pub(crate) fn new() -> Self {
        let pixels = PackedByteArray::new();
        let image = Image::create(CANVAS_W as i32, CANVAS_H as i32, false, IMAGE_FORMAT)
            .unwrap();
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
        plane: Gd<Control>,
        client: &GraphwarGameClient,
        rect: &ObstacleUpdateData,
        flip_x: bool,
    ) {
        if self.texture.is_some() {
            if let Some(sprite) = self.sprite.as_mut() {
                let size = plane.get_size();
                let width = plane.get_size().x;
                let (position, scale) = sprite_transform((size.x, size.y), width, flip_x);
                sprite.set_position(Vector2::new(position.0, position.1));
                sprite.set_scale(Vector2::new(scale.0, scale.1));
            }
            let manager = client.get_module::<GraphwarObstacleManager>();
            let manager = manager.borrow();
            let Some(texture) = self.texture.as_mut() else {
                return;
            };
            let data = manager.get_data();
            let mask = data.lock().unwrap();
            update_alpha(&mask.cells, &mut self.pixels, rect);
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
            let mut parent = plane.clone();
            let manager = client.get_module::<GraphwarObstacleManager>();
            let manager = manager.borrow();
            let mask = manager.get_image();
            self.pixels = PackedByteArray::new();
            for cell in mask {
                self.pixels.push(OBSTACLE_LUMA);
                self.pixels.push(alpha_of(cell));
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
                return;
            };
            let sprite = self.sprite.insert(Sprite2D::new_alloc());
            sprite.set_texture(texture);
            parent.add_child(&*sprite);
        }
    }
}

#[cfg(all(feature = "gdext-bindings", test, not(feature = "player-build")))]
mod tests {
    include!("../re/scaffold/unit_tests/obstacle_drawer__d1_tests.rs");
}
