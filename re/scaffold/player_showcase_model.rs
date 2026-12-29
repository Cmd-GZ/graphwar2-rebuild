//! Offline Wave 1 pure-logic models extracted from `src/player_showcase.rs`.
//!
//! The live Godot control in `src/player_showcase.rs` directly tracks
//! `last_counter: u32`, draws `[skin, face, hat]` with Godot `Rect2`/`Color::WHITE`,
//! and forwards `on_text_change` to `GraphwarPlayerConfig::set_name`. These
//! offline value types are kept here for RE contract tests and diagnostics.

use crate::_scaffold::re_meta::player_showcase::TextureKind;

/// Redraw polling state tracking the last observed player config change counter.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq)]
pub struct Showcase {
    /// Last profile change counter value that triggered a redraw.
    pub last_counter: u32,
}

impl Showcase {
    /// Byte offset of `last_counter` within the `PlayerShowcase` instance.
    pub const LAST_COUNTER_OFFSET: usize = 0x18;

    /// Creates a new state initialized to counter `0`.
    pub const fn new() -> Self {
        Self { last_counter: 0 }
    }

    /// Returns whether `process` should inspect the profile counter.
    pub const fn gate(visible_in_tree: bool) -> bool {
        visible_in_tree
    }

    /// Returns whether the profile change counter differs from the last drawn value.
    pub const fn should_redraw(&self, counter: u32) -> bool {
        self.last_counter != counter
    }

    /// Records the counter value after requesting a redraw.
    pub fn note_redrawn(&mut self, counter: u32) {
        self.last_counter = counter;
    }

    /// Evaluates one `process` frame: checks tree visibility, polls the profile change
    /// counter, and requests a redraw only when the counter changes.
    pub fn tick(&mut self, visible_in_tree: bool, counter: u32) -> ProcessOutcome {
        if !Self::gate(visible_in_tree) {
            return ProcessOutcome::NotVisible;
        }
        if !self.should_redraw(counter) {
            return ProcessOutcome::Unchanged;
        }
        self.note_redrawn(counter);
        ProcessOutcome::QueueRedraw
    }
}

/// Outcome of a single `PlayerShowcase::process` frame.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ProcessOutcome {
    /// Control is not visible in the scene tree; profile state is not read.
    NotVisible,
    /// Profile change counter has not changed since the last redraw.
    Unchanged,
    /// Profile change counter changed; a redraw should be queued.
    QueueRedraw,
}

/// Axis-aligned rectangle matching Godot's `Rect2` layout.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Rect2 {
    pub x: f32,
    pub y: f32,
    pub w: f32,
    pub h: f32,
}

impl Rect2 {
    /// Builds a rectangle anchored at `(0, 0)` covering the control's full size.
    pub const fn from_size(w: f32, h: f32) -> Self {
        Self {
            x: 0.0,
            y: 0.0,
            w,
            h,
        }
    }
}

/// RGBA color components matching Godot's `Color`.
pub type Color = [f32; 4];

/// Opaque white modulate color used when drawing each avatar texture layer.
pub const WHITE: Color = [1.0, 1.0, 1.0, 1.0];

/// Parameters for a single `CanvasItem::draw_texture_rect` call.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct DrawCall {
    pub kind: TextureKind,
    pub rect: Rect2,
    pub tile: bool,
    pub modulate: Color,
    pub transpose: bool,
}

/// Layer draw order from back to front: skin, face, then hat.
pub const DRAW_ORDER: [TextureKind; 3] = [
    TextureKind::Skin,
    TextureKind::Face,
    TextureKind::Hat,
];

/// Computes the texture draw calls for a control of size `(w, h)` given which
/// layers resolved to a loaded texture in [`DRAW_ORDER`].
pub fn draw_plan(w: f32, h: f32, available: [bool; 3]) -> Vec<DrawCall> {
    let rect = Rect2::from_size(w, h);
    let mut out = Vec::new();
    let mut i = 0;
    while i < DRAW_ORDER.len() {
        if available[i] {
            out.push(DrawCall {
                kind: DRAW_ORDER[i],
                rect,
                tile: false,
                modulate: WHITE,
                transpose: false,
            });
        }
        i += 1;
    }
    out
}

/// Profile mutation produced by `on_text_change`.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TextChangeEffect {
    pub new_name: String,
    pub saved: bool,
    pub counter_delta: u32,
}

/// Computes the profile update for `on_text_change`: updates the name, saves
/// immediately, and increments the change counter by `1`.
pub fn on_text_change_effect(new_text: &str) -> TextChangeEffect {
    TextChangeEffect {
        new_name: new_text.to_string(),
        saved: true,
        counter_delta: 1,
    }
}
